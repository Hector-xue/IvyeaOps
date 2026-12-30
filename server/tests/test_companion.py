"""隔离数据目录和真实 ASGI 管线。手机凭据不能变成登录会话，测试不连接外部智能体。"""
from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.core import hub_settings, security, users
from app.core.config import settings
from app.services import companion_access as access, companion_events as events
from app.services import console_sessions
from app.services.bots import store as missions
from app.services.console_bridge import store as conversations
from app.services.desk import service as desk, store

ORIGIN = "https://unit.example.test"
API = "/api/companion"


def client(app, session=""):
    browser = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    if session:
        browser.cookies.set(settings.session_cookie_name, session)
        context = browser.get("/api/auth/me").headers["x-ops-context"]
        browser.headers.update({"X-Ops-Context": context})
    return browser


@pytest.fixture()
def site(tmp_path, monkeypatch):
    try:
        if asyncio.get_event_loop().is_closed():
            raise RuntimeError
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(users, "_DB", tmp_path / "users.sqlite3")
    import app.main as main
    monkeypatch.setattr(main, "_ALLOWED", {ORIGIN})
    session = security.issue_session("admin", "admin")
    return client(main.app, session), client(main.app), session


def issue(admin):
    response = admin.post(API + "/pair")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    body = response.json()
    assert re.fullmatch("[A-Z0-9]{12}", body["code"])
    assert 0 < body["expires_at"] - time.time() <= 300
    return body


def exchange(phone, code):
    return phone.post(API + "/exchange", json={"name": "示例手机", "code": code})


def connect(site):
    admin, phone, _ = site
    response = exchange(phone, issue(admin)["code"])
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    data = response.json()
    assert re.fullmatch("ph_[0-9a-f]{24}", data["device_id"])
    assert re.fullmatch("ivphone_[A-Za-z0-9_-]{43}", data["token"])
    phone.headers.update({"Authorization": "Bearer " + data["token"]})
    return data


def test_web_management_is_admin_only_context_bound_and_csrf_protected(site):
    admin, phone, _ = site
    users.init_db()
    uid = users.create_user("reader@example.test", "example password")["id"]
    users.set_status(uid, "active")
    reader = client(admin.app, security.issue_session(uid, "user"))
    for method, path in [("GET", "/devices"), ("POST", "/pair"), ("DELETE", "/pair"), ("DELETE", "/devices/no")]:
        assert phone.request(method, API + path).status_code == 401
        assert reader.request(method, API + path).status_code == 403
        assert admin.request(method, API + path, headers={"X-Ops-Context": "stale"}).status_code == 409
    assert admin.post(API + "/pair", headers={"Origin": "https://other.invalid"}).status_code == 403
    assert admin.delete(API + "/pair", headers={"Origin": "https://other.invalid"}).status_code == 403
    del admin.headers["x-ops-context"]
    assert admin.post(API + "/pair").status_code == 409


def test_pair_replacement_cancellation_expiry_and_rate_limits(site):
    admin, phone, _ = site
    old, fresh = issue(admin), issue(admin)
    assert exchange(phone, old["code"]).status_code == 401
    assert admin.get(API + "/devices").json()["pair_expires_at"] == fresh["expires_at"]
    assert admin.delete(API + "/pair").json() == {"ok": True}
    assert exchange(phone, fresh["code"]).status_code == 401
    expiring = issue(admin)
    with closing(sqlite3.connect(access._path())) as db, db:
        db.execute("UPDATE pairing SET expires=1")
    assert exchange(phone, expiring["code"]).status_code == 401
    assert admin.get(API + "/devices").json() == {"devices": []}
    for _ in range(3):
        issue(admin)
    assert admin.post(API + "/pair").status_code == 429
    for _ in range(12):
        assert exchange(phone, "0" * 12).status_code == 401
    assert exchange(phone, "0" * 12).status_code == 429


def test_atomic_exchange_and_no_plaintext_or_echo(site):
    admin, phone, session = site
    code = issue(admin)["code"]
    assert code.encode() not in access._path().read_bytes()
    assert exchange(admin, code).status_code == 403
    bad = phone.post(API + "/exchange", json={"code": code, "name": "A\nB"})
    assert bad.status_code == 422 and code not in bad.text
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: exchange(client(admin.app), code), range(4)))
    assert sorted(r.status_code for r in responses) == [200, 401, 401, 401]
    device = next(r.json() for r in responses if r.status_code == 200)
    raw = access._path().read_bytes()
    assert session.encode() not in raw and device["token"].encode() not in raw
    listed = admin.get(API + "/devices").json()
    assert "pair_expires_at" not in listed and len(listed["devices"]) == 1
    row = listed["devices"][0]
    assert set(row) == {"id", "name", "created_at", "last_seen", "expires_at"}
    assert row["name"] == "示例手机" and row["id"] == device["device_id"]
    assert row["expires_at"] <= security.session_expiry(security.session_digest(session))


@pytest.mark.parametrize("how", ["admin", "phone", "logout", "rotation", "expired"])
def test_device_is_read_only_and_revocable(site, how):
    admin, phone, session = site
    data = connect(site)
    assert phone.get(API + "/feed").status_code == 200
    assert admin.get(API + "/feed").status_code == 403
    assert phone.get("/api/auth/me").status_code == 401
    assert phone.get("/api/desk").status_code == 401
    assert phone.post("/api/desk/tasks", json={"type": "desk.ping"}).status_code == 401
    assert phone.post("/api/desk-node/hello", json={}).status_code == 401
    assert phone.get(API + "/devices").status_code == 401
    assert not security.verify_session(data["token"])
    if how == "admin":
        assert admin.delete(API + "/devices/" + data["device_id"]).status_code == 200
    elif how == "phone":
        assert phone.post(API + "/disconnect").json() == {"ok": True}
    elif how == "rotation":
        hub_settings.save({"password_hash": security.hash_password("another password")})
    elif how == "expired":
        with closing(sqlite3.connect(access._path())) as db, db:
            db.execute("UPDATE devices SET expires=1")
    else:
        pending = issue(admin)
        security.revoke_session(session)
        assert exchange(client(admin.app), pending["code"]).status_code == 401
    assert phone.get(API + "/feed").status_code == 401


def test_feed_scoped_metadata_no_payload_and_single_use_decision(site):
    admin, phone, _ = site
    connect(site)
    node = store.add_node("隐私电脑")["node"]
    task = desk.create("desk.ping", {}, node_id=node["id"], title="隐私标题")
    tid = task["id"]
    assert desk._claim(node)["id"] == tid
    desk.report(node, tid, "start", {})
    cid = desk.report(node, tid, "confirm", {"summary": "隐私确认"})["confirm_id"]
    for _ in range(32):
        desk.create("desk.ping", {})
    console_sessions.init_db()
    console_sessions.record_approval_request("a1", "s1", settings.admin_user, "隐私待办")
    console_sessions.record_approval_request("a2", "s2", "other@example.test", "隐私待办")
    mid = "m1234567890"
    missions.save({"id": mid, "title": "隐私工作单", "cards": [], "status": "running"})
    sid = "ext-example-1"
    console_sessions.register_session(sid, settings.admin_user)
    conversations.ensure_session(sid, "example", "", settings.admin_user)
    turn = conversations.begin_turn(sid, "隐私问题")
    conversations.finish_turn(sid, turn, "隐私回答", [])
    first = phone.get(API + "/feed")
    assert first.status_code == 200 and "no-store" in first.headers["cache-control"]
    assert "隐私" not in first.text
    items = first.json()["events"]
    assert len(items) == 4
    assert items == phone.get(API + "/feed").json()["events"]
    assert len({e["id"] for e in items}) == len(items)
    assert all(set(e) == {"id", "label", "at", "kind", "href"} and re.fullmatch("[0-9a-f]{32}", e["id"])
               and e["kind"] in ("result", "attention", "progress") for e in items)
    href = f"/devices?node={node['id']}&task={tid}"
    assert {i["href"] for i in items} == {href, "/inbox", "/bots/" + mid, "/console?session=" + sid}
    desk.decide(cid, True, settings.admin_user)
    assert store.get_task(tid)["status"] == "waiting_confirm"
    console_sessions.record_approval_decision("a1", "deny")
    assert {i["href"] for i in phone.get(API + "/feed").json()["events"]} == {"/bots/" + mid, "/console?session=" + sid}
    assert desk._answer(node, tid, cid)["decision"] == "approve"
    desk.finish(node, tid, True, {"summary": "隐私结果"})
    last = phone.get(API + "/feed").json()["events"]
    assert any(e["href"] == href and e["kind"] == "result" for e in last)
    assert all("隐私" not in e["label"] for e in last)


def test_native_stream_abort_is_not_a_completion(site, monkeypatch):
    from app.services import agent_console
    monkeypatch.setattr(agent_console, "_auto_title_session", lambda sid: None)
    console_sessions.init_db()
    user = settings.admin_user
    first = b'event: start\ndata: {"session_id":"s1"}\n\n'
    last = b'event: final\ndata: {"text":"unused"}\n\n'
    assert list(agent_console._tee_session_events([first], user)) == [first]
    assert [e["kind"] for e in events._console(time.time())] == ["progress"]
    assert list(agent_console._tee_session_events([first,last], user)) == [first,last]
    assert [e["kind"] for e in events._console(time.time())] == ["result"]
    assert list(agent_console._tee_session_events([first], user, persist=False)) == [first]
    assert [e["kind"] for e in events._console(time.time())] == ["result"]


def test_notification_store_not_portable_or_downloadable(site, monkeypatch):
    from zipfile import ZipFile
    from app.agents import file_service
    from app.core import backup, companion_storage
    from app.core.errors import ServiceError
    from app.services import agent_console, agent_files, diagnostics

    connect(site)
    root = settings.data_dir
    db = access._path()
    assert db.name == companion_storage.NAME
    archive = backup.create(data_dir=root, include_media=True)
    with ZipFile(archive) as content:
        assert not any("companion.sqlite3" in name for name in content.namelist())
    assert backup._login_cache(("db", db.name))
    assert backup._login_cache(("files", db.name + "-wal"))
    assert db.name not in diagnostics._db_stats(root)
    monkeypatch.setattr(file_service, "actor_is_admin", lambda: True)
    console_sessions.init_db()
    console_sessions.register_session("s2", settings.admin_user)
    console_sessions.record_file("s2", settings.admin_user, str(db))
    file_id = console_sessions.session_files("s2")[0]["id"]
    with pytest.raises(ServiceError) as denied:
        agent_console._owned_file(file_id, {"role": "admin", "email": settings.admin_user})
    assert denied.value.status_code == 404
    files = [db, db.with_name(db.name + "-journal")]
    if os.name != "nt":
        assert db.stat().st_mode & 0o077 == 0
        alias = root / "alias.bin"
        alias.symlink_to(db)
        files.append(alias)
    for path in files:
        with pytest.raises(ServiceError) as blocked:
            file_service._resolve_in_project(str(root), path.name)
        assert blocked.value.status_code == 403
        with pytest.raises(ServiceError) as blocked:
            agent_files.download_path(str(path))
        assert blocked.value.status_code == 403
    plain = root / "example.txt"
    plain.write_text("example", encoding="utf-8")
    assert agent_files.download_path(str(plain)) == plain


def _actor(name=None):
    return {"role": "admin", "id": "admin", "email": name or settings.admin_user}


def test_missing_tables_empty_temporary_read_preserves_pending_and_actual_empty_clears(site, monkeypatch):
    # 旧版空文件无表，不应拖垮其他来源。
    with closing(sqlite3.connect(conversations._path())):
        pass
    console_sessions.init_db()
    console_sessions.record_approval_request("a1", "s1", settings.admin_user, "私密审批")
    first = events.snapshot(_actor())
    assert [e["href"] for e in first] == ["/inbox"]
    with monkeypatch.context() as m:
        def unavailable(_principal):
            raise sqlite3.OperationalError("database is locked")
        m.setattr(events.inbox_service, "_approvals", unavailable)
        assert events.snapshot(_actor()) == first
        # 一个来源临时失败时仍能读到其他来源的最新任务。
        node = store.add_node("临时电脑")["node"]
        task = desk.create("desk.ping", {}, node_id=node["id"])
        desk._claim(node)
        desk.report(node, task["id"], "start", {})
        merged = events.snapshot(_actor())
        assert len(merged) == 2 and first[0] in merged
        assert not any(e["href"] == "/inbox" for e in events.snapshot(_actor("other@example.test")))
    assert first[0] in events.snapshot(_actor())
    console_sessions.record_approval_decision("a1", "reject")
    assert not any(e["href"] == "/inbox" for e in events.snapshot(_actor()))


def test_cached_confirmation_never_survives_deadline(site, monkeypatch):
    from types import SimpleNamespace
    node = store.add_node("临时电脑")["node"]
    task = desk.create("desk.ping", {}, node_id=node["id"])
    desk._claim(node)
    desk.report(node, task["id"], "start", {})
    desk.report(node, task["id"], "confirm", {"summary": "测试", "timeout_s": 30})
    first = events.snapshot(_actor())
    assert [e["kind"] for e in first] == ["attention"]
    def unavailable(now):
        raise OSError("temporary")
    monkeypatch.setattr(events, "_computers", unavailable)
    assert events.snapshot(_actor()) == first
    monkeypatch.setattr(events, "time", SimpleNamespace(time=lambda: time.time() + 35))
    assert not events.snapshot(_actor())


def test_each_pending_ask_has_its_own_stable_id_and_a_damaged_mission_is_isolated(site, monkeypatch):
    mid = "m1234567890"
    now = time.time()
    mission = {"id": mid, "cards": [{"id": "card", "status": "running"}], "status": "running"}
    missions.save(mission)
    missions.save({"id": "m123456789a", "cards": [{"missing": "status"}], "status": "running"})
    asks = [{"id": "a1", "at": now, "title": "私密审批"}]
    monkeypatch.setattr(events.state, "live", lambda _: {"card": {"asks": asks}})
    def ids():
        entries = list(events._jobs(time.time()))
        assert all(e["kind"] == "attention" and e["href"] == "/bots/" + mid for e in entries)
        assert "私密" not in str(entries)
        return {e["id"] for e in entries}
    original = ids()
    assert len(original) == 1
    asks.append({"id": "a2", "at": now})
    both = ids()
    assert len(both) == 2 and original < both
    asks.reverse()
    assert ids() == both
    asks.pop()
    assert ids() == both - original
    asks.clear()
    card = mission["cards"][0]
    card.update(status="needs_you", needs={"kind": "prompt", "at": now})
    missions.save(mission)
    earlier = ids()
    card["needs"]["at"] += .01
    missions.save(mission)
    assert earlier and ids() and ids().isdisjoint(earlier)


def test_feed_limit_gives_priority_to_pending_items_and_keeps_reverse_time_order(site, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(events, "_jobs", lambda t, previous: [
        events._notice(str(i), "progress", "进行中", "/devices", now - i) for i in range(100)])
    monkeypatch.setattr(events, "_inbox", lambda t, who: [
        events._notice("pending", "attention", "待确认", "/inbox", now - 300)])
    items = events.snapshot(_actor())
    assert len(items) == 100 and items[-1]["href"] == "/inbox"
    assert [e["at"] for e in items] == sorted([e["at"] for e in items], reverse=True)


def test_broken_mission_preserves_only_its_own_snapshot_for_limited_time(site, monkeypatch):
    from types import SimpleNamespace
    start = time.time()
    good, broken = "m0000000001", "m0000000002"
    for mid in (good, broken):
        missions.save({"id": mid, "status": "running", "cards": []})
    first = events.snapshot(_actor())
    assert len(first) == 2
    (missions.mission_dir(broken) / "mission.json").write_text("{", encoding="utf-8")
    missions.save({"id": good, "status": "failed", "cards": []})
    monkeypatch.setattr(events, "time", SimpleNamespace(time=lambda: start + 20))
    mixed = events.snapshot(_actor())
    assert {i["href"]: i["kind"] for i in mixed} == {
        "/bots/" + good: "attention", "/bots/" + broken: "progress"}
    assert all(set(i) == {"id", "kind", "at", "href", "label"} for i in mixed)
    monkeypatch.setattr(events, "time", SimpleNamespace(time=lambda: start + 1900))
    assert [i["href"] for i in events.snapshot(_actor())] == ["/bots/" + good]
