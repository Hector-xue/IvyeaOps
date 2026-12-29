"""执行器回执和身份变更。所有副作用用本地函数替身。"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.core import audit, users
from app.services import ivyea_ops_tools as ops
from app.services.capabilities import grants, tasks


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "_DB", tmp_path / "users.sqlite")
    monkeypatch.setattr(audit, "_db_path", lambda: tmp_path / "audit.sqlite")
    users.init_db()
    audit.init_db()
    with users._connect() as c:
        c.execute("INSERT INTO users(id,email,password_hash,status,created_at) VALUES(1,?,'','active',1)",
                  ("fixture@example.invalid",))
    return users.set_permissions(1, "", ["tools"])


@pytest.mark.asyncio
@pytest.mark.parametrize("tool,key", [("image_status", "task_id"), ("show_image", "path"), ("image_generate", "prompt")])
async def test_revoked_before_dispatch_and_result_scope(isolated, tool, key, monkeypatch):
    calls = []
    old = ops._TOOL_BY_NAME[tool]
    monkeypatch.setitem(ops._TOOL_BY_NAME, tool, replace(old, handler=lambda a: calls.append(tool) or
                                                       {"task_id": "draw_x", "status": "completed", "images": ["x"]}))
    token = ops.issue_bridge_token("auto", isolated)
    ctx = ops.bridge_context(token)
    reply = await ops.call_tool(tool, {key: "x"}, ctx=ctx)
    assert reply["ok"] and calls == [tool]
    users.set_permissions(1, "", [])
    denied = await ops.call_tool(tool, {key: "x"}, ctx=ctx)
    assert denied["error"] == "permission_denied" and calls == [tool]
    assert not ops.prepare_call(tool, {key: "x"}, ctx)["ok"]
    assert ops.bridge_context(token).principal["permissions"] == []
    users.set_permissions(1, "", ["tools", "listing"])
    assert ops.bridge_context(token).principal["permissions"] == ["tools"]
    grants.revoke(ctx.jti)
    assert (await ops.call_tool(tool, {key: "x"}, ctx=ctx))["error"] == "permission_denied"
    assert calls == [tool]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["market_collect_data", "market_generate_report", "playbook_generate_report"])
async def test_inactive_base_module(isolated, name, monkeypatch):
    ctx = ops.BridgeContext(isolated, "auto", "revoked")
    users.set_status(1, "suspended")
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=lambda a: pytest.fail("called")))
    assert (await ops.call_tool(name, {"query": "sample"}, ctx=ctx))["error"] == "permission_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,result,state", [
    ("image_generate", {"task_id": "draw_x"}, "submitted"),
    ("image_generate", {}, "unknown"),
    ("image_status", {"status": "processing"}, "pending"),
    ("image_status", {"status": "completed", "images": []}, "unknown"),
    ("image_status", {"status": "failed", "error": "api_key=private"}, "failed"),
    ("image_status", {"status": "cancelled"}, "cancelled"),
    ("image_status", {"status": "completed", "images": ["x"]}, ""),
    ("lingxing_optimizer", {"error": "missing"}, "failed"),
    ("market_collect_data", {"data": {"amount": 0}, "warnings": ["second"]}, "partial"),
    ("market_collect_data", {"data": {}, "warnings": ["unavailable"]}, "failed"),
    ("launch_check", {"status": "failed", "job_id": "1"}, "failed"),
    ("keyword_strategy", {"job_id": "2", "status": "running"}, "pending"),
    ("lingxing_operate", {"executed": False, "id": "1", "status": "desktop_pending"}, "submitted"),
    ("lingxing_operate", {"executed": False, "id": "1", "status": "uncertain"}, "unknown"),
    ("home_add_watch", {"ok": False, "error": "refused"}, "failed"),
])
async def test_results_at_dispatch(monkeypatch, name, result, state):
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=lambda a: result))
    reply = await ops.call_tool(name, {"prompt": "p", "task_id": "mock", "query": "desk"})
    assert reply.get("state", "") == state, reply
    assert reply["ok"] is (state in ("", "submitted", "pending"))
    assert "private" not in str(reply)
    if state == "partial":
        assert reply["result"] == result
    if state:
        assert "card" not in reply


@pytest.mark.asyncio
async def test_cancelled_background_task_is_a_receipt():
    async def cancel():
        raise asyncio.CancelledError()
    async def slow_cancel():
        await asyncio.sleep(.01)
        return await cancel()
    first = await tasks.run("one", slow_cancel(), 0)
    assert first["pending"]
    assert (await tasks.collect("two", first["task_id"], 0))["error"] == "task_not_found"
    reply = await tasks.collect("one", first["task_id"], 1)
    assert not reply["ok"] and reply["error"] == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,payload,state", [
    ("assistant.image", {"task_id": "x"}, "submitted"),
    ("assistant.image_status", {"status": "failed", "images": [], "error": "token=private"}, "failed"),
    ("lingxing.confirm_ticket", {"status": "awaiting_human", "result": {"dry_run": True}}, ""),
    ("lingxing.confirm_ticket", {"status": "desktop_pending"}, "submitted"),
    ("lingxing.confirm_ticket", {"status": "executed"}, ""),
    ("lingxing.batch_decide", {"done": 1, "total": 3, "results": [{"ok": True}, {"ok": False}]}, "partial"),
])
async def test_aliases_and_ticket_receipts(monkeypatch, name, payload, state):
    from app.main import app
    from app.services.capabilities import registry
    registry.set_app(app)
    async def fake(cap, args, principal):
        assert cap.name == name
        return payload
    monkeypatch.setattr(ops, "invoke", fake)
    ctx = ops.BridgeContext({"id": "admin", "role": "admin"}, "auto", grants.new_jti())
    prep = ops.prepare_call(name, {}, ctx)
    grant = prep.get("grant_id", "")
    if name.startswith("lingxing."):
        assert grant and not prep["allow_session"]
        assert grants.decide(grant, ctx.owner, "session") and not grants.session_allowed(ctx.jti, name)
    reply = await ops.call_tool(name, {}, ctx=ctx, grant=grant)
    assert reply.get("state", "") == state and "private" not in str(reply)
    if grant:
        assert (await ops.call_tool(name, {}, ctx=ctx, grant=grant))["error"] == "approval_required"


@pytest.mark.asyncio
async def test_actor_restored_and_results_scoped(monkeypatch, isolated):
    from app.core.security import current_user
    from app.services.bots import runner
    from app.services import agent_context
    actors = []
    def capture(args):
        actors.append(agent_context.current_principal()["id"])
        return {"url": "mock"}
    monkeypatch.setitem(ops._TOOL_BY_NAME, "show_image", replace(ops._TOOL_BY_NAME["show_image"], handler=capture))
    other = {"id": 9, "role": "user"}
    before = current_user.set(other)
    try:
        reply = await runner.run_program(isolated, "show_image", {"path": "image"}, jti="bot1")
        assert reply["ok"] and actors == [1] and current_user.get() is other
        token = ops.issue_bridge_token("auto", isolated)
        first = ops.result_owner(ops.bridge_context(token).principal)
        users.set_permissions(1, "", [])
        assert first != ops.result_owner(ops.bridge_context(token).principal)
    finally:
        current_user.reset(before)


@pytest.mark.parametrize("name", ["keyword_strategy", "launch_check"])
@pytest.mark.asyncio
async def test_missing_job_is_not_running(name, monkeypatch):
    from app.services.insight import jobs
    from app.services.selection import engine
    monkeypatch.setattr(jobs, "get", lambda key: None)
    monkeypatch.setattr(engine, "get", lambda key: None)
    monkeypatch.setattr(ops, "_WAIT_S", 0)
    res = await ops.call_tool(name, {"job_id": "missing"}, {"id": "admin", "role": "admin"})
    assert res["ok"] is False and res["error"] == "not_found"


def test_p4_bridge_release_seen_by_peer_and_restart(tmp_path, monkeypatch):
    import subprocess
    import sys
    from app.core import config, security
    monkeypatch.setenv("IVYEA_OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    monkeypatch.setattr(security.settings, "data_dir", tmp_path)
    token = ops.issue_bridge_token("auto", {"id": "admin", "role": "admin"})
    ctx = ops.bridge_context(token)
    script = """
import sys
from app.services.capabilities import grants
jti = sys.stdin.readline().strip()
if sys.argv[1] == "live":
    assert not grants.is_revoked(jti)
    print("ready", flush=True)
    input()
assert grants.is_revoked(jti)
"""
    args = [sys.executable, "-B", "-c", script]
    with subprocess.Popen([*args, "live"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            proc.stdin.write(ctx.jti + "\n")
            proc.stdin.flush()
            assert proc.stdout.readline().strip() == "ready"
            grants.revoke(ctx.jti)
            proc.communicate("\n", timeout=20)
            assert proc.returncode == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    subprocess.run([*args, "cold"], input=ctx.jti + "\n", text=True, timeout=20, check=True)


def test_p4_bridge_bound_to_logged_out_session(tmp_path, monkeypatch):
    from app.core import security
    from app.core.errors import ServiceError

    monkeypatch.setattr(security.settings, "data_dir", tmp_path)
    cookie = security.issue_session("admin", "admin")
    current = security.current_session.set(security.session_digest(cookie))
    try:
        token = ops.issue_bridge_token("auto", {"id": "admin", "role": "admin"})
        ctx = ops.bridge_context(token)
        assert not ctx.revoked()
        security.revoke_session(cookie)
        assert ctx.revoked()
        with pytest.raises(ServiceError):
            ops.bridge_context(token)
    finally:
        security.current_session.reset(current)


@pytest.mark.asyncio
@pytest.mark.parametrize("name,payload,state", [
    ("home_pulse", {"current": {"error": "token=private"}}, "failed"),
    ("home.pulse", {"current": {"error": "token=private"}}, "failed"),
    ("home.pulse", {"current": {"price": 0, "error": None}}, ""),
    ("home_pulse", {"current": {"price": 0, "error": ""}}, ""),
    ("home.keyword_pulse", {"detail_error": "token=private", "trend_error": "offline"}, "failed"),
    ("home.keyword_pulse", {"detail_error": "token=private", "trend": [{"n": 0}]}, "partial"),
    ("home.keyword_pulse", {"detail": {"count": 0}, "trend_error": "token=private"}, "partial"),
    ("home.keyword_pulse", {"detail": {}, "trend": [], "trend_error": None}, ""),
    ("market.pulse", {"detail_error": "token=private", "trend_error": "offline"}, "failed"),
    ("market.pulse", {"detail_error": "token=private", "trend": [{"n": 0}]}, "partial"),
    ("market.pulse", {"detail": {"count": 0}, "trend_error": "token=private"}, "partial"),
    ("market.pulse", {"detail": {}, "trend": [], "trend_error": None}, ""),
    ("home.keyword_extends_refresh", {"items": [], "error": "token=private"}, "failed"),
    ("home.keyword_extends_refresh", {"items": [], "error": "无拓展词"}, ""),
    ("home.category", {"error": "token=private"}, "failed"),
    ("home.market_daily_backfill", {"error": "unsupported", "filled": 0}, "failed"),
    ("home.market_daily_backfill", {"warnings": ["no node"], "filled": 1}, "partial"),
    ("home.market_backfill", {"sales_error": "token=private", "market_points": 1}, "partial"),
    ("home.market_backfill", {"sales_error": "token=private", "market_points": 0}, "failed"),
    ("home.market_backfill", {"sv_error": "token=private", "asin_points": 2}, "partial"),
    ("home.market_backfill", {"sv_error": "token=private", "asin_points": 0}, "failed"),
    ("home.market_backfill", {"market_points": 0, "asin_points": 0, "sv_error": None}, ""),
    ("home.market_backfill", {"market_points": 1, "asin_errors": 1}, "partial"),
    ("home.market_backfill", {"market_points": 0, "asin_errors": 1}, "unknown"),
])
async def test_watch_refresh_receipts(monkeypatch, name, payload, state):
    from app.main import app
    from app.services.capabilities import registry
    registry.set_app(app)

    async def fake(cap, args, principal):
        assert cap.name == name
        return payload

    monkeypatch.setattr(ops, "invoke", fake)
    if name == "home_pulse":
        monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=lambda a: payload))
    ctx = ops.BridgeContext({"id": "admin", "role": "admin"}, "auto", grants.new_jti())
    reply = await ops.call_tool(name, {"asin": "B0QA000077", "keyword": "lamp"}, ctx=ctx)
    assert reply.get("state", "") == state and reply["ok"] is (not state), reply
    assert "private" not in str(reply)
    if state:
        assert "card" not in reply
    else:
        assert reply["result"] == payload


@pytest.mark.asyncio
@pytest.mark.parametrize("codes,expected", [
    ("good", ""), ("good good", ""), ("bad", "failed"), ("good bad", "partial"),
    ("missing", "unknown"), ("good missing", "partial"), ("", "unknown"),
])
async def test_translation_checks_saved_outputs(monkeypatch, codes, expected):
    from app.main import app
    from app.services.capabilities import registry
    registry.set_app(app)
    items = {"good": {"id": "translation", "url": "/fixture.png"},
             "bad": {"error": "token=private"}, "missing": {"id": "no-file"}}

    async def fake(cap, args, principal):
        return {"results": [items[k] for k in codes.split()]}

    monkeypatch.setattr(ops, "invoke", fake)
    ctx = ops.BridgeContext({"id": "admin", "role": "admin"}, "auto", grants.new_jti())
    reply = await ops.call_tool("image_translate.translate", {"image_id": "qa", "target_langs": ["en"]}, ctx=ctx)
    assert reply.get("state", "") == expected and reply["ok"] is (not expected)
    assert len(reply["result"]["results"]) == len(codes.split()) and "private" not in str(reply)
    if expected:
        assert "card" not in reply
