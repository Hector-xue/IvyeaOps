"""No external calls, no live credentials or databases."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import shutil
import sqlite3
from threading import Event

import pytest

from app.core import audit, history_heads, risk_audit, writer
from app.core.config import settings
from app.services import lingxing_operate as op, lingxing_service as gw, mcp_tokens, report_history
from app.services import market_research as market
from app.services.desk import store

FIELDS = {"id": "r", "mode": "keyword", "query": "fixture", "marketplace": "US", "ts": 10}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(settings, "data_dir", data)
    return data


@pytest.mark.parametrize("table", ["market_history", "deep_history", "playbook_history"])
def test_running_v2_writer_loses_dml_access(isolated, table):
    filename = "deep_analysis_history" if table == "deep_history" else table
    with closing(sqlite3.connect(isolated / (filename + ".sqlite3"), isolation_level=None)) as conn:
        conn.execute(f"CREATE TABLE {table}(id TEXT PRIMARY KEY,report TEXT)")
        conn.create_function("ivyea_history_v2", 0, lambda: 2)
        sql = f"INSERT OR REPLACE INTO {table} VALUES('f',?)"
        conn.execute(sql, ("original",))
        report_history.protect_existing(isolated)
        with pytest.raises(sqlite3.OperationalError, match="ivyea_history_v2_bound"):
            conn.execute(sql, ("late",))
        with pytest.raises(sqlite3.OperationalError, match="ivyea_history_v2_bound"):
            conn.execute("INSERT INTO history_receipts VALUES('f','old',NULL)")
        assert conn.execute(f"SELECT report FROM {table}").fetchall() == [("original",)]


def test_history_read_during_control_commit(isolated, monkeypatch):
    path = isolated / "market_history.sqlite3"
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))
    advanced, mismatch = Event(), Event()
    advance, check = history_heads.advance, history_heads.check

    def pause_before_commit(db, checkpoint):
        advance(db, checkpoint)
        advanced.set()
        assert mismatch.wait(5)

    def signal_mismatch(db):
        try:
            return check(db)
        except report_history.HistoryUnavailable:
            mismatch.set()
            raise

    with writer.lease(isolated):
        market.write_history(**FIELDS, report="first")
        monkeypatch.setattr(history_heads, "advance", pause_before_commit)
        monkeypatch.setattr(history_heads, "check", signal_mismatch)
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(market.write_history, **{**FIELDS, "id": "second"}, report="second")
            assert advanced.wait(5)
            # The independent head is durable but the writer still holds the main transaction.
            rows = market.list_history()
            assert pending.result(timeout=5)["status"] == "created"
            assert mismatch.is_set()
            assert {row["id"] for row in rows} == {"r", "second"}


def test_history_read_keeps_read_only_connections(isolated, monkeypatch):
    path = isolated / "market_history.sqlite3"
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))

    def read_only():
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        return db

    with writer.lease(isolated):
        market.write_history(**FIELDS, report="first")
        monkeypatch.setattr(market, "history_connect", read_only)
        assert [row["report"] for row in market.list_history()] == ["first"]


@pytest.mark.parametrize("fault", ["edit", "delete", "new", "foreign", "missing"])
def test_restore_one_file_without_control_advance_stops(tmp_path, isolated, fault, monkeypatch):
    directory = isolated / "users" / "sample"
    directory.mkdir(parents=True)
    path = directory / "market_history.sqlite3"
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))
    with writer.lease(isolated):
        version = market.write_history(**FIELDS, report="first")["version"]
        backup = tmp_path / "snapshot"
        with closing(sqlite3.connect(path)) as db, closing(sqlite3.connect(backup)) as copy:
            db.backup(copy)
        if fault == "edit":
            market.write_history(**FIELDS, report="second", expected_version=version)
        if fault == "new":
            market.write_history(**{**FIELDS, "id": "new"}, report="new")
        if fault == "delete":
            market.delete_history("r", version)
        if fault == "foreign":
            with closing(sqlite3.connect(backup)) as db:
                db.execute("UPDATE history_head SET token='another'")
                db.commit()
        if fault == "missing":
            path.rename(tmp_path / "removed")
            with pytest.raises(RuntimeError, match="历史库缺失"):
                report_history.protect_existing(isolated)
            return
        shutil.copyfile(backup, path)
        for attempt in (market.list_history, lambda: market.write_history(**FIELDS, report="first"),
                        lambda: report_history.protect_existing(isolated)):
            with pytest.raises(report_history.HistoryUnavailable, match="回退"):
                attempt()


def test_projection_failure_cannot_revive_token_or_repeat_business_action(isolated, monkeypatch):
    audit.init_db()
    mcp_tokens.init_db()
    with monkeypatch.context() as failure:
        def offline(*args):
            raise sqlite3.OperationalError("synthetic")

        failure.setattr(audit, "_connect", offline)
        issued = mcp_tokens.issue("private-name")
        assert mcp_tokens.revoke(issued["id"])
        assert not mcp_tokens.verify(issued["token"])
        assert not mcp_tokens.revoke(issued["id"])
        with closing(mcp_tokens._connect()) as db:
            assert db.execute("SELECT count(*) FROM risk_pending").fetchone()[0] == 2
    risk_audit.recover(isolated)
    with closing(mcp_tokens._connect()) as db:
        assert db.execute("SELECT count(*) FROM risk_pending").fetchone()[0] == 0
        db.execute("INSERT INTO risk_pending SELECT id FROM risk_events")
    risk_audit.recover(isolated)
    events = audit.query()
    assert {e["action"] for e in events} == {"token.issue", "token.revoke"}
    assert len(events) == 2
    assert issued["token"] not in str(events) and "private-name" not in str(events)


def test_local_receipt_is_mandatory_for_issuance_and_approval(isolated):
    mcp_tokens.init_db()
    mcp_tokens.issue("one")
    with closing(mcp_tokens._connect()) as db:
        db.execute("CREATE TRIGGER bad AFTER INSERT ON risk_events BEGIN DELETE FROM risk_events; END")
        with pytest.raises(sqlite3.IntegrityError):
            mcp_tokens.issue("two")
        assert len(mcp_tokens.listing()) == 1
    node = store.add_node("n")["node"]
    task = store.add_task("desk.ping", {}, node_id=node["id"])
    cid = store.add_confirm(task, {}, 30)
    with closing(sqlite3.connect(isolated / "desk.sqlite3")) as db:
        db.execute("CREATE TRIGGER bad BEFORE INSERT ON risk_events BEGIN SELECT RAISE(IGNORE); END")
        with pytest.raises(sqlite3.IntegrityError):
            store.decide(cid, "approve", "tester")
        assert store.get_confirm(cid)["decision"] is None


def test_receipt_acknowledgement_rolls_back_extra_writes(isolated, monkeypatch):
    audit.init_db()
    mcp_tokens.init_db()
    with monkeypatch.context() as blocked:
        blocked.setattr(risk_audit, "flush", lambda *_: None)
        mcp_tokens.issue("synthetic")
    with closing(mcp_tokens._connect()) as db:
        db.execute("CREATE TRIGGER bad AFTER DELETE ON risk_pending "
                   "BEGIN DELETE FROM risk_events WHERE id=old.id; END")
        risk_audit.flush(db)
        assert db.execute("SELECT count(*) FROM risk_events JOIN risk_pending USING(id)").fetchone()[0] == 1
        db.execute("DROP TRIGGER bad")
    assert risk_audit.retry_projection() == 0
    assert len(audit.query()) == 1
    risk_audit.check_projection(isolated)


def test_foreign_register_cannot_disable_fresh_history_heads(tmp_path, isolated, monkeypatch):
    path = isolated / "market_history.sqlite3"
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))
    with writer.lease(isolated):
        version = market.write_history(**FIELDS, report="first")["version"]
        register = tmp_path / ".ivyea-current"
        register.write_text("{}")
        with pytest.raises(report_history.HistoryUnavailable):
            market.delete_history("r", version)
        register.unlink()
        assert [row["version"] for row in market.list_history()] == [version]


def _ticket():
    gw.init_db()
    t = {"created_at": op._now(), "source": "manual", "id": "demo", "status": "awaiting_human",
         "snapshot": {}, "decided_by": "human",
         "intent": {"op_type": "keyword_bid", "target_id": "12", "delivery": {"channel": "erp"}}}
    op._save(t)
    return t


def test_ad_intent_precedes_dispatch(isolated, monkeypatch):
    t = _ticket()
    with closing(gw.connect()) as db:
        db.execute("CREATE TRIGGER bad BEFORE INSERT ON risk_pending BEGIN SELECT RAISE(IGNORE); END")
    monkeypatch.setattr(op.ad_delivery, "execute", lambda *args: pytest.fail("must not dispatch"))
    with pytest.raises(gw.LingXingError, match="未发送"):
        asyncio.run(op._submit(t, "", {}))
    assert op.get_ticket("demo")["status"] == "awaiting_human"


@pytest.mark.parametrize("response", [
    {}, {"data": {}}, {"data": {"success": [{"keywordId": 999}]}},
    {"success": False, "data": {"success": [{"keywordId": 12}]}},
    {"data": {"success": [{"keywordId": 12}], "failed": [{"keywordId": 13}]}},
    {"data": {"success": [{"keywordId": 12}, {"keywordId": 12}]}},
])
def test_ambiguous_erp_result_requires_reconciliation(isolated, monkeypatch, response):
    t = _ticket()
    dispatches = []

    async def dispatch(*args):
        dispatches.append(1)
        return response

    async def silent(message):
        pass

    monkeypatch.setattr(op.ad_delivery, "execute", dispatch)
    monkeypatch.setattr(op, "_notify", silent)
    monkeypatch.setattr(op, "disable_operate", lambda: None)
    with pytest.raises(gw.LingXingError, match="禁止重发"):
        asyncio.run(op._submit(t, "", {}))
    late = op.get_ticket("demo")
    assert late["status"] == "uncertain"
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket("demo"))
    asyncio.run(op.reconcile_ticket("demo", "tester", "demo", "checked"))
    with pytest.raises(gw.LingXingError):
        op._save({**late, "status": "executed"})
    assert op.get_ticket("demo")["status"] == "reconciled"
    assert {e["outcome"] for e in audit.query()} == {"awaiting_human", "executing", "uncertain", "reconciled"}
    assert dispatches == [1]


def test_cold_admission_rejects_unconfirmed_or_rewritten_projection(isolated, monkeypatch):
    mcp_tokens.init_db()
    issued = mcp_tokens.issue("sample")
    with monkeypatch.context() as failure:
        failure.setattr(risk_audit, "flush", lambda *args: None)
        assert mcp_tokens.revoke(issued["id"])
    assert risk_audit.pending() == 1
    with pytest.raises(RuntimeError, match="未核销"):
        writer.check_cold_writers(isolated)
    risk_audit.recover(isolated)
    writer.check_cold_writers(isolated)
    with closing(audit._connect()) as db:
        db.execute("UPDATE audit_log SET outcome='unknown' WHERE action='token.revoke'")
    with pytest.raises(RuntimeError, match="不一致"):
        writer.check_cold_writers(isolated)


def test_conflicting_central_claim_never_dispatches_again(isolated, monkeypatch):
    t = _ticket()
    with closing(audit._connect()) as db:
        db.execute("UPDATE audit_log SET request_id='risk/lingxing/ticket.executing/demo'")
    monkeypatch.setattr(op.ad_delivery, "execute", lambda *args: pytest.fail("must not dispatch"))
    with pytest.raises(gw.LingXingError, match="未能核销"):
        asyncio.run(op._submit(t, "", {}))
    assert op.get_ticket("demo")["status"] == "uncertain"
    assert risk_audit.pending() == 2


def test_disconnected_desktop_without_final_result_is_uncertain(monkeypatch):
    from app.services.commerce import ad_delivery
    monkeypatch.setattr(ad_delivery.desk, "detail", lambda tid: {"status": "done", "steps": []})
    result = ad_delivery.desktop_receipt({"result": {"task_id": "fixture"}})
    assert result["status"] == "uncertain"
