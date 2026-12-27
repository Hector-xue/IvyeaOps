"""两种报告各自重放，始终操作独立库。故障仅注入当前测试连接。"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import threading

from fastapi import HTTPException
import pytest

from app.routers import market, playbook
from app.services import ivyea_ops_tools

TS = 1700000000000


@pytest.fixture(params=[playbook, market], ids=["playbook", "market"])
def api(request, tmp_path, monkeypatch):
    route = request.param
    svc = route.svc
    table = route.__name__.split(".")[-1] + "_history"
    path = tmp_path / (table + ".sqlite3")
    monkeypatch.setattr(svc, "history_db_path", lambda: str(path))
    svc.init_history_db()

    def post(key="abc", body="one", ts=TS, **extra):
        entry = route.HistoryEntryIn(id=key, mode="keyword", query="lamp", report=body,
                                     marketplace="US", ts=ts, **extra)
        return route.add_history(entry, _user="test")

    post.rows = lambda: route.get_history(_user="test")
    post.path, post.svc, post.route, post.table = path, svc, route, table
    return post


def race(*calls):
    gate = threading.Barrier(len(calls), timeout=15)

    def invoke(fn):
        gate.wait()
        try:
            return fn()
        except HTTPException as ex:
            return ex.status_code

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(invoke, calls))


@pytest.mark.parametrize("key", ["", str(TS)])
def test_legacy_collision_and_lost_receipt(api, key):
    a, b = race(lambda: api(key), lambda: api(key, "two"))
    assert a["id"] != b["id"] and a["id"] != str(TS)
    for body, result in [("one", a), ("two", b)]:
        assert api(key, body)["id"] == result["id"]
    assert {x["report"] for x in api.rows()} == {"one", "two"}


def test_distinct_creations_and_retries(api):
    first, second = race(api, api)
    assert first["id"] == second["id"] == "abc"
    assert {first["status"], second["status"]} == {"created", "replayed"}
    assert api("new")["id"] == "new"
    with pytest.raises(HTTPException) as err:
        api(body="two")
    assert err.value.status_code == 409
    assert [x["report"] for x in api.rows()] == ["one", "one"]


def test_two_editors_and_late_retries(api):
    ver = api()["version"]
    results = race(*(lambda b=b: api(body=b, expected_version=ver) for b in ("a", "b")))
    assert results.count(409) == 1
    row, = api.rows()
    assert row["version"] != ver
    assert api(body=row["report"], expected_version=ver)["status"] == "replayed"
    with pytest.raises(HTTPException):
        api()
    v3 = api(body="one", expected_version=row["version"])["version"]
    assert v3 != ver
    with pytest.raises(HTTPException):
        api(body="stale", expected_version=ver)
    assert api.rows()[0]["report"] == "one"


@pytest.mark.parametrize("key", ["abc", "", str(TS)])
@pytest.mark.parametrize("clear", [False, True])
def test_late_write_after_delete(api, key, clear):
    item = api(key)
    if clear:
        api.route.clear_history(_user="test")
    else:
        api.route.delete_history_entry(item["id"], _user="test")
    for send in (lambda: api(key), lambda: api(item["id"], "late", expected_version=item["version"])):
        with pytest.raises(HTTPException) as err:
            send()
        assert err.value.status_code in (409, 410)
    assert api.rows() == []


def test_retention_and_restart(api):
    for i in range(61):
        api(str(i))
        if i >= 58:
            assert [x["id"] for x in api.rows()] == [str(n) for n in range(i, max(-1, i-60), -1)]
    with pytest.raises(HTTPException):
        api("0")
    with pytest.raises(HTTPException):
        api("too-old", ts=TS-1)
    api.svc._INITED.discard(str(api.path))
    assert [x["id"] for x in api.rows()] == list(map(str, range(60, 0, -1)))


@pytest.mark.parametrize("op", ["INSERT", "DELETE"])
def test_write_and_prune_are_atomic(api, op):
    for i in range(60):
        api(str(i), ts=TS+i)
    before = api.rows()
    with closing(sqlite3.connect(str(api.path))) as db:
        db.execute(f"CREATE TRIGGER fail BEFORE {op} ON {api.table} BEGIN SELECT RAISE(ABORT,'fault'); END")
        with pytest.raises(HTTPException) as err:
            api("last", ts=TS+60)
        assert err.value.status_code == 503
        assert db.execute(f"SELECT count(*) FROM {api.table}").fetchone() == (60,)
        assert api.rows() == before
        db.execute("DROP TRIGGER fail")
    assert api("last", ts=TS+60)["status"] == "created"
    assert len(api.rows()) == 60


@pytest.mark.parametrize("fault", ["readonly", "full", "corrupt"])
def test_db_errors_are_visible(api, monkeypatch, fault):
    api()
    original = api.svc.history_connect

    def connect():
        db = original()
        if fault == "readonly":
            db.execute("PRAGMA query_only=ON")
        if fault == "full":
            pages, = db.execute("PRAGMA page_count").fetchone()
            db.execute(f"PRAGMA max_page_count={pages}")
        return db

    if fault == "corrupt":
        api.path.write_bytes(b"broken" * 1000)
    with monkeypatch.context() as mp:
        mp.setattr(api.svc, "history_connect", connect)
        with pytest.raises(HTTPException) as err:
            api("other", "x" * 128000)
        assert err.value.status_code == 503
    if fault == "corrupt":
        assert api.path.read_bytes() == b"broken" * 1000
    else:
        assert [x["id"] for x in api.rows()] == ["abc"]
        assert api("other", "x" * 128000)["status"] == "created"


def test_agent_reference(api):
    item = api()
    read = asyncio.run(ivyea_ops_tools.call_tool(api.table, {}))
    assert read["ok"]
    assert read["result"][0]["id"] == item["id"]
    assert read["result"][0]["report"] == "one"


@pytest.mark.parametrize("op", ["INSERT", "DELETE", "UPDATE"])
def test_no_false_success_on_ignored_mutation(api, op):
    row = api()
    with closing(sqlite3.connect(api.path)) as db:
        db.execute(f"CREATE TRIGGER skip BEFORE {op} ON {api.table} BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(HTTPException) as err:
        if op == "INSERT":
            api("other")
        elif op == "DELETE":
            api.route.delete_history_entry("abc", _user="test")
        else:
            api(body="changed", expected_version=row["version"])
    assert err.value.status_code == 503
    assert [(r["id"], r["version"]) for r in api.rows()] == [("abc", row["version"])]


def test_first_use_two_threads(api, monkeypatch, tmp_path):
    for i in range(3):
        path = str(tmp_path / f"cold{i}.sqlite3")
        monkeypatch.setattr(api.svc, "history_db_path", lambda: path)
        result = race(api, lambda: api("two"))
        assert len(api.rows()) == 2, result


def test_two_accounts_cannot_edit_each_other(api, monkeypatch, tmp_path):
    first = api()
    with monkeypatch.context() as mp:
        mp.setattr(api.svc, "history_db_path", lambda: str(tmp_path / "other.sqlite3"))
        with pytest.raises(HTTPException):
            api(body="changed", expected_version=first["version"])
        second = api(body="other")
        assert second["version"] != first["version"]
        with pytest.raises(HTTPException):
            api(body="changed", expected_version=first["version"])
        api.route.clear_history(_user="test")
    assert api.rows()[0]["report"] == "one"


def test_edited_timestamp_replay_does_not_resurrect(api):
    key = str(TS)
    with closing(sqlite3.connect(api.path)) as db, db:
        db.execute(f"INSERT INTO {api.table}(id,mode,query,marketplace,ts,report) "
                   "VALUES(?, 'keyword', 'lamp', 'US', ?, 'old')", (key, TS))
    version = api.rows()[0]["version"]
    assert api(key, "edited", expected_version=version)["id"] == key
    assert api(key, "edited")["id"] == key
    api.route.delete_history_entry(key, _user="test")
    for content in ["edited", "old"]:
        with pytest.raises(HTTPException) as err:
            api(key, content)
        assert err.value.status_code == 409
    assert not api.rows()


def test_edit_retry_after_source_normalization(api):
    version = api()["version"]
    params = {"body": "changed", "expected_version": version, "data_source": " SellerSprite "}
    updated = api(**params)
    assert updated["status"] == "updated"
    assert api(**params) == dict(updated, status="replayed")
    row, = api.rows()
    assert (row["report"], row["data_source"]) == ("changed", "sellersprite")


def test_deep_history_fences_preexisting_database_and_retries(tmp_path, monkeypatch):
    from app.services import deep_analysis as svc, report_history as history
    path = tmp_path / "deep_analysis_history.sqlite3"
    monkeypatch.setattr(svc, "history_db_path", lambda: str(path))
    with closing(svc.history_connect()) as old:
        old.execute("INSERT INTO deep_history(id,tool,query,ts) VALUES('old','keyword','book',1)")
        history.protect_existing(tmp_path)
        with pytest.raises(sqlite3.OperationalError, match="ivyea_history_v2"):
            old.execute("DELETE FROM deep_history")
        fields = {'tool': 'keyword', 'title': 'Title', 'query': 'lamp', 'ts': 100, 'entry_id': 'key'}
        for _ in range(2):
            assert svc.save_history(**fields, report="current") == "key"
        with pytest.raises(history.HistoryConflict):
            svc.save_history(**fields, report="late")
        assert [r["report"] for r in svc.list_history()] == ["current", ""]
        assert svc.delete_history("key") == {"ok": True}
        with pytest.raises(history.HistoryConflict):
            svc.save_history(**fields, report="current")
        assert [r["id"] for r in svc.list_history()] == ["old"]
