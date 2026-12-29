"""SCH-01 · 真实 HTTP 调度入口、临时 SQLite、脚本 Agent 与运行回执。"""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import users
from app.core.security import require_user_info
from app.routers import schedules as api
from app.services import automation_steps, ivyea_agent_service as svc, schedules as sc

BODY = {"name": "Review", "prompt": "check", "cron": "0 9 * * *"}
OWNER = {"id": 12, "email": "qa@example.invalid", "role": "user", "permissions": ["agents"], "status": "active"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "_db_path", lambda: tmp_path / "schedules.sqlite3")
    sc.init_db()
    monkeypatch.setattr(users, "list_users", lambda: [dict(OWNER)])
    monkeypatch.setattr(svc, "ensure_available", lambda: {"available": True})
    monkeypatch.setattr(svc, "chat_stream", lambda p: pytest.fail("意外启动 Agent"))
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[require_user_info] = lambda: dict(OWNER)
    with TestClient(app) as c:
        yield c


def make(client):
    response = client.post("/schedules", json=BODY)
    assert response.status_code == 200
    return response.json()["task"]


@pytest.mark.parametrize("fields", [
    {"prompt": "   "}, {"prompt": ""}, {"prompt": None}, {"name": "　\n"},
    {"prompt": "\u200b\ufeff"}, {"prompt": "x\x00"}, {"prompt": 123},
    {"cron": "bad", "enabled": False}, {"name": None}, {"cron": None},
])
def test_invalid_create_and_patch_keeps_every_field(client, fields):
    task = make(client)
    result = client.patch("/schedules/" + task["id"], json={**fields, "skill": "changed"})
    assert result.status_code in (400, 422) and result.json()["detail"]
    assert sc.get_task(task["id"]) == task
    assert client.post("/schedules", json={**BODY, **fields}).status_code in (400, 422)
    assert sc.list_tasks("", True) == [task]


def test_creation_replay_same_actor_and_form(client):
    def submit():
        return client.post("/schedules", headers={"Idempotency-Key": "form1"}, json=BODY).json()["task"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len({f.result()["id"] for f in [pool.submit(submit), pool.submit(submit)]}) == 1
    assert len(sc.list_tasks("", True)) == 1


def stream(*events):
    wire = "".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in events).encode()
    return [wire[n:n + 3] for n in range(0, len(wire), 3)]


def test_tool_error_cannot_be_covered_by_final(client, monkeypatch):
    task = make(client)
    monkeypatch.setattr(svc, "chat_stream", lambda p: stream(
        ("start", {"session_id": "s1"}), ("step", {"id": "c1", "status": "error"}),
        ("final", {"ok": True, "text": "result"})))
    monkeypatch.setattr(automation_steps, "task_report", lambda *a: pytest.fail("不得生成成功报告"))
    response = client.post(f'/schedules/{task["id"]}/run')
    assert response.json()["ok"] is False
    run = sc.list_runs(task["id"])[0]
    assert run["status"] == "error" and run["session_id"] == "s1"
    assert run["error"] and run["report"] is None and run["output"] == "result"


def test_replay_does_not_overwrite_edits_or_cross_accounts(client):
    headers = {"Idempotency-Key": "same"}
    first = client.post("/schedules", headers=headers, json=BODY).json()["task"]
    assert client.post("/schedules", headers=headers, json={**BODY, "name": "new"}).status_code == 409
    assert sc.get_task(first["id"]) == first
    client.app.dependency_overrides[require_user_info] = lambda: {**OWNER, "email": "other@example.invalid"}
    second = client.post("/schedules", headers=headers, json=BODY).json()["task"]
    assert first["id"] != second["id"]
    for method, suffix in [("patch", ""), ("post", "/run"), ("delete", ""), ("get", "/runs")]:
        result = client.request(method, "/schedules/" + first["id"] + suffix, json={"name": "changed"})
        assert result.status_code == 403
    assert sc.get_task(first["id"]) == first


def test_partial_edit_parallel_and_restart(client):
    task = make(client)
    tid = task["id"]
    with sc._conn() as conn:
        conn.execute("UPDATE scheduled_tasks SET next_run=123 WHERE id=?", (tid,))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(sc.update_task, tid, **patch)
                for patch in ({"name": " next "}, {"prompt": "　updated "})]
        for job in jobs:
            job.result()
    updated = sc.get_task(tid)
    assert updated["name"] == "next" and updated["prompt"] == "updated" and updated["next_run"] == 123
    assert sc.update_task(tid, enabled=True) == updated
    url = "/schedules/" + tid
    cycle = client.patch(url, json={"cron": "5 2 * * *"}).json()["task"]
    assert cycle["next_run"] > 123 and cycle["prompt"] == "updated"
    paused = client.patch(url, json={"enabled": False}).json()["task"]
    assert paused["next_run"] == 0 and not paused["enabled"]
    sc.init_db()
    assert sc.get_task(tid) == paused
    resumed = client.patch(url, json={"enabled": True}).json()["task"]
    assert resumed["enabled"] and resumed["next_run"] > 123 and resumed["cron"] == "5 2 * * *"
    assert resumed["name"] == "next" and resumed["prompt"] == "updated"


def test_dispatch_claim_once_or_abandon_on_concurrent_edit(client):
    tid = make(client)["id"]
    with sc._conn() as conn:
        conn.execute("UPDATE scheduled_tasks SET next_run=10 WHERE id=?", (tid,))
    stale, = sc.due_tasks()
    sc.update_task(tid, prompt="changed")
    assert not sc.reschedule(tid, stale["cron"], due=stale)
    current, = sc.due_tasks()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(sc.reschedule, tid, current["cron"], due=current) for _ in range(2)]
        assert sum(bool(job.result()) for job in jobs) == 1
    assert not sc.due_tasks()
    sc.update_task(tid, enabled=False)
    assert not sc.reschedule(tid, current["cron"], due=current)
    assert sc.get_task(tid)["next_run"] == 0


def test_legacy_bad_prompt_cannot_execute_but_can_stop_repair_and_delete(client):
    task = make(client)
    tid = task["id"]
    url = "/schedules/" + tid
    with sc._conn() as conn:
        conn.execute("UPDATE scheduled_tasks SET prompt='   ' WHERE id=?", (tid,))
    run = client.post(url + "/run").json()["run"]
    assert run["status"] == "error" and "指令" in run["error"]
    assert client.patch(url, json={"enabled": False}).status_code == 200
    assert client.patch(url, json={"enabled": True}).status_code == 400
    assert client.patch(url, json={"prompt": " fixed "}).json()["task"]["prompt"] == "fixed"
    assert client.patch(url, json={"enabled": True}).json()["task"]["enabled"]
    assert client.delete(url).is_success
    assert not sc.get_task(tid) and not sc.list_runs(tid)


@pytest.mark.parametrize("owner", [[], [{**OWNER, "status": "suspended"}], [{**OWNER, "permissions": []}]])
def test_revoked_at_execution(client, monkeypatch, owner):
    task = make(client)
    monkeypatch.setattr(users, "list_users", lambda: owner)
    monkeypatch.setattr(svc, "ensure_available", lambda: pytest.fail("不得联系 Agent"))
    run = sc.run_task_now(task)
    assert run["status"] == "error" and "授权" in run["error"]


@pytest.mark.parametrize(("events", "status"), [
    ([("step", {"id": "1", "status": "running"}), ("final", {"text": "text"})], "unknown"),
    ([("step", {"id": "1", "status": "blocked"}), ("final", {"text": "blocked"})], "error"),
    ([("step", {"id": "1", "status": "ok"}), ("step", {"id": "2", "status": "error"}),
      ("final", {"text": "mixed"})], "partial"),
    ([("error", {"detail": "bad"}), ("final", {"text": "ok"})], "error"),
    ([("final", {"ok": False, "text": "bad"})], "error"),
    ([("final", {"text": ""})], "unknown"),
    ([("final", {"readonly_blocked": 1, "text": "blocked"})], "error"),
    ([("cancelled", {"text": "draft"})], "stopped"),
    ([("step", {"id": "1", "status": "running"})], "unknown"),
    ([("step", {"id": "1", "status": "ok"}), ("final", {"text": "valid"})], "done"),
])
def test_receipt_at_http_db_and_automation(client, monkeypatch, events, status):
    from app.services import automation
    task = make(client)
    monkeypatch.setattr(svc, "chat_stream", lambda p: stream(("start", {"session_id": "abc"}), *events))
    response = client.post(f'/schedules/{task["id"]}/run').json()
    run = response["run"]
    assert response["ok"] == (status == "done")
    assert sc.get_run(run["id"]) == run
    assert run["status"] == status and run["session_id"] == "abc"
    view = automation.run_detail(run["id"], principal=OWNER["email"], is_admin=False)
    assert view["status"] == status
    assert (view["verdict"] == "ok") == (status == "done")
    if status != "done":
        assert run["report"] is None and run["error"] and not sc.last_report(task["id"])


def test_unknown_target_does_not_produce_success(client, monkeypatch):
    task = sc.create_task(**BODY, principal=OWNER["email"], role="user", target="test:value")

    async def missing_receipt(task, progress):
        return {"headline": "accepted"}

    monkeypatch.setitem(sc._TARGETS, "test", (missing_receipt, lambda t: ""))
    run = sc.run_task_now(task)
    assert run["status"] == "unknown" and run["error"] and run["output"] == "accepted"


def test_stop_during_execution_reaches_executing_agent(client, monkeypatch):
    task = make(client)
    started = threading.Event()
    cancelled = threading.Event()

    def agent(payload):
        assert payload["approval"] == "none" and payload["plan_mode"]
        yield from stream(("start", {"session_id": "abc"}))
        started.set()
        assert cancelled.wait(4)
        yield from stream(("cancelled", {"session_id": "abc", "text": "partial"}))

    def stop(payload):
        assert payload == {"session_id": "abc"}
        cancelled.set()
        return {"cancelled": True}

    monkeypatch.setattr(svc, "chat_stream", agent)
    monkeypatch.setattr(svc, "chat_cancel", stop)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(sc.run_task_now, task)
        assert started.wait(4)
        tid = task["id"]
        assert sc.live(tid)
        assert sc.update_task(tid, enabled=False, prompt="tomorrow")["next_run"] == 0
        with pytest.raises(sc.AlreadyRunning):
            sc.run_task_now(task)
        assert sc.stop(tid)
        run = future.result(timeout=4)
    assert run["status"] == "stopped" and run["output"] == "partial"
    assert not sc.live(tid) and sc.get_task(tid)["prompt"] == "tomorrow"
    assert not sc.get_task(tid)["enabled"]


@pytest.mark.parametrize(("contents", "expected"), [
    ([{"ok": False, "error": "HTTP 403"}], "error"),
    ([{"ok": False, "error": "ops_bridge_error"}], "error"),
    ([{"ok": True, "pending": True, "task_id": "t"}], "pending"),
    ([{"ok": True, "state": "submitted"}], "pending"),
    ([{"ok": False, "tool": "one"}, {"ok": False, "tool": "two"}], "error"),
    ([{"ok": True}, {"ok": False, "tool": "two"}], "partial"),
    ([{"ok": False}] + [{"ok": True}] * 15, "unknown"),
    ([{"ok": True, "result": []}], "done"),
])
def test_public_messages_without_names_and_truncated_history(client, monkeypatch, contents, expected):
    from app.services import inbox_service
    task = make(client)
    events, rows = [], [{"role": "user", "content": "check"}]
    for i, item in enumerate(contents):
        events.extend(("step", {"id": str(i), "name": "ivyea_ops_call_tool", "status": status})
                      for status in ("running", "ok"))
        rows.extend([{"role": "assistant", "content": ""}, {"role": "tool", "content": json.dumps(item)}])
    rows.append({"role": "assistant", "content": "done"})
    events.append(("final", {"ok": True, "messages": rows[-30:], "text": "done"}))
    monkeypatch.setattr(svc, "chat_stream", lambda p: stream(*events))
    result = sc.run_task_now(task)
    assert result["status"] == expected
    row, = inbox_service._schedule_runs(OWNER["email"], False)
    assert row["level"] == ("info" if expected == "done" else "warn")
    assert row["id"] == "run:" + result["id"]
    assert not inbox_service._schedule_runs("other", False)


def test_cancel_waiting_for_session_and_duplicate_manual_run(client, monkeypatch):
    task = make(client)
    waiting, release = threading.Event(), threading.Event()
    received = []

    def chat(payload):
        waiting.set()
        assert release.wait(8)
        yield from stream(("start", {"session_id": "waiting"}))
        yield from stream(("cancelled", {"text": "draft"}))

    monkeypatch.setattr(svc, "chat_stream", chat)
    monkeypatch.setattr(svc, "chat_cancel", lambda p: received.append(p) or {"cancelled": True})
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(sc.run_task_now, task)
        assert waiting.wait(4)
        try:
            url = "/schedules/" + task["id"]
            assert client.delete(url).status_code == 409
            assert client.post(url + "/run").status_code == 409
            assert sc.stop(task["id"])
        finally:
            release.set()
        run = job.result(timeout=5)
    assert received == [{"session_id": "waiting"}]
    assert run["status"] == "stopped" and sc.list_runs(task["id"]) == [run]


def test_cancel_request_alone_does_not_prove_cancellation(client, monkeypatch):
    task = make(client)

    def chat(payload):
        yield from stream(("start", {"session_id": "s"}))
        assert not sc.stop(task["id"])
        yield from stream(("final", {"text": "already completed"}))

    monkeypatch.setattr(svc, "chat_stream", chat)
    monkeypatch.setattr(svc, "chat_cancel", lambda p: {"ok": True, "cancelled": False})
    assert sc.run_task_now(task)["status"] == "done"


def test_stop_async_target_waits_until_cleanup(client, monkeypatch):
    import asyncio

    task = sc.create_task(**BODY, principal=OWNER["email"], role="user", target="test:run")
    started, cleaned = threading.Event(), threading.Event()

    async def work(task, progress):
        started.set()
        try:
            await asyncio.sleep(10)
        finally:
            await asyncio.sleep(.03)
            cleaned.set()

    monkeypatch.setitem(sc._TARGETS, "test", (work, lambda t: ""))
    monkeypatch.setattr(sc, "_main_loop", None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(sc.run_task_now, task)
        assert started.wait(4) and sc.stop(task["id"])
        result = job.result(timeout=5)
        assert cleaned.is_set() and not sc.live(task["id"])
        assert result["status"] == "stopped"


@pytest.mark.parametrize(("error", "expected"), [
    (TimeoutError("token=private"), "timeout"),
    (ConnectionResetError("Authorization: private"), "unknown"),
    (RuntimeError("Bearer private"), "error"),
])
def test_loss_no_blind_retry_recover(client, monkeypatch, error, expected):
    task = make(client)
    sent = []

    def chat(payload):
        sent.append(1)
        yield from stream(("start", {"session_id": "xyz"}))
        if len(sent) == 1:
            raise error
        yield from stream(("final", {"text": "new receipt"}))

    monkeypatch.setattr(svc, "chat_stream", chat)
    run = sc.run_task_now(task)
    assert run["status"] == expected and "private" not in str(run)
    assert run["session_id"] == "xyz" and len(sent) == 1
    assert sc.run_task_now(task)["status"] == "done" and len(sent) == 2


@pytest.mark.parametrize("status", ["submitted", "unknown", "partial", "ok"])
def test_concurrent_action_claim_and_receipt_query(client, monkeypatch, status):
    import asyncio
    from app.services import automation, ivyea_ops_tools

    task = make(client)
    run_id = sc._start_run(task["id"], "manual")
    name = "home.add_watch" if status == "ok" else "image_generate"
    action = {"type": "call", "name": name, "args": {"prompt": "synthetic"}}
    sc._finish_run(run_id, task["id"], status="done", report={"items": [{"id": "i", "actions": [action]}]})
    seen = []

    async def invoke(name, args, principal):
        seen.append(name)
        await asyncio.sleep(.01)
        if name == "image_status":
            assert args == {"task_id": "synthetic"}
            return {"ok": True, "result": {"status": "completed", "images": ["ref"]}}
        return {"ok": status in ("ok", "submitted"), "result": {"task_id": "synthetic"}, "state": status}

    monkeypatch.setattr(ivyea_ops_tools, "call_tool", invoke)

    async def go():
        return await asyncio.gather(*[automation.do_action(run_id, "i", 0, OWNER) for _ in range(2)],
                                    return_exceptions=True)

    result = asyncio.run(go())
    assert seen == [name]
    assert sum(isinstance(r, automation.StepError) for r in result) == 1
    stored = sc.get_run(run_id)["report"]["items"][0]["actions"][0]
    assert bool(stored.get("done_at")) == (status == "ok")
    with pytest.raises(automation.StepError):
        asyncio.run(automation.do_action(run_id, "i", 0, OWNER))
    if status != "ok":
        assert stored["receipt_id"] == "synthetic" and stored["receipt_state"] == status
        with pytest.raises(KeyError):
            asyncio.run(automation.do_action(run_id, "i", -1, OWNER, check_task="another"))
        with pytest.raises(KeyError):
            asyncio.run(automation.do_action(run_id, "i", -1, {"email": "other"}, check_task="synthetic"))
        checked = asyncio.run(automation.do_action(run_id, "i", -1, OWNER, check_task="synthetic"))
        assert checked["ok"] and checked["done_at"]
        assert seen == ["image_generate", "image_status"]
        assert sc.get_run(run_id)["report"]["items"][0]["actions"][0]["done_at"] == checked["done_at"]


def test_partial_draft_keeps_long_body_redacts_error_lines(client, monkeypatch):
    task = make(client)
    output = "x" * 1000 + "\nhttps://example.invalid?token=private\n|sku|cost|\n|a|0|"
    monkeypatch.setattr(svc, "chat_stream", lambda p: stream(
        ("step", {"id": "x", "status": "ok"}), ("step", {"id": "y", "status": "error"}),
        ("final", {"text": output})))
    run = sc.run_task_now(task)
    assert run["status"] == "partial"
    assert run["output"].startswith("x" * 1000) and run["output"].endswith("|a|0|")
    assert "private" not in str(run)


def test_pending_receipt_survives_next_matching_report_not_different_args():
    from app.services.auto_reports import model

    def report(prompt):
        action = model.call("作图", "image_generate", prompt=prompt)
        return model.report("act", "summary", items=[model.item("id", "report", actions=[action])])

    first = report("A")
    first["items"][0]["actions"][0].update(receipt_state="submitted", receipt_hint="check", receipt_id="123")
    same = model.finish(report("A"), first, {})["items"][0]["actions"][0]
    other = model.finish(report("B"), first, {})["items"][0]["actions"][0]
    assert same["receipt_id"] == "123" and same["receipt_state"] == "submitted"
    assert "receipt_id" not in other and "receipt_state" not in other
