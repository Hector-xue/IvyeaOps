"""A partial stream cannot complete a skill or a saved run."""
import asyncio
from types import SimpleNamespace

import pytest

from app.services import ivyea_agent_service, skill_tools, skill_runs


@pytest.mark.parametrize(("tail", "done"), [
    ([], False),
    ([("cancelled", {})], False),
    ([("error", {"detail": "refused"})], False),
    ([("final", {"pending": True})], False),
    ([("final", {"ok": False})], False),
    ([("final", {"readonly_blocked": True})], False),
    ([("step", {"id": "1", "status": "error"}), ("final", {"text": "ok"})], False),
    ([("step", {"id": "1", "name": "mcp_call_tool", "status": "ok"}), ("final", {})], False),
    ([("step", {"id": "1", "status": "running"}), ("final", {})], False),
    ([("final", {"text": "part"}), ("cancelled", {})], False),
    ([("final", {}), ("final", {"text": "ok"})], False),
    ([("final", {})], True),
    ([("step", {"id": "1", "status": "running"}),
      ("step", {"id": "1", "status": "ok"}), ("final", {"text": "part"})], True),
])
def test_skill_terminal_and_saved_state(tmp_path, monkeypatch, tail, done):
    name = "custom/qa"
    monkeypatch.setattr(skill_runs, "STUDIO_ROOT", tmp_path)
    detail = SimpleNamespace(name=name, frontmatter={}, content_body="synthetic")
    monkeypatch.setattr(skill_tools.skill_repo, "get_skill", lambda *_: detail)
    monkeypatch.setattr(skill_tools.agent_skills, "skill_dir", lambda *_: "")
    monkeypatch.setattr(ivyea_agent_service, "ensure_available", lambda: {"available": True})
    calls = []

    def stream(payload):
        calls.append(payload)
        yield "token", {"text": "part"}
        yield from tail

    monkeypatch.setattr(ivyea_agent_service, "chat_stream_events", stream)

    async def run():
        return [ev async for ev in skill_tools.run_events(name, {}, "qa")]

    events = asyncio.run(run())
    row, = skill_tools.list_runs(name)
    assert len(calls) == 1 and calls[0]["plan_mode"] is True
    assert [e["type"] for e in events] == ["phase", "token", "done" if done else "error"]
    assert row["status"] == ("done" if done else "error")
    assert row["preview"] == "part" and bool(row["error"]) is not done
    if done:
        assert events[-1]["run_id"] == row["id"]
    else:
        assert row["error"] == events[-1]["detail"]


@pytest.mark.parametrize("case", [
    "default", "mcp", "no-receipt", "wrong-skill", "partial", "revoked", "unsupported",
    "not-shared", "sensitive", "no-login", "no-skill-permission", "static-key", "nested",
])
def test_global_skill_requires_current_read_grant_and_matching_receipt(tmp_path, monkeypatch, case):
    import json
    from app.core import security, users
    from app.core.errors import ServiceError
    from app.routers import skill_tools as router
    from app.services.agent_backends import ops_port, registry
    from app.services.agent_backends.protocol import Capabilities, SharedServer, TaskResult
    from app.services.shared_layer import business, port

    name = "custom/check" if case == "not-shared" else "amazon/check"
    params = {"task": "分析", "keyword": "lamp", "budget": 0, "auto": False}
    if case == "sensitive":
        params["nested"] = {"api_key": "private-value"}
    fm = {"tool": {"runtime": "mcp"}} if case == "mcp" else {}
    detail = SimpleNamespace(name=name, content_body="do-not-copy", frontmatter=fm)
    monkeypatch.setattr(skill_tools.skill_repo, "get_skill", lambda _: detail)
    monkeypatch.setattr(skill_tools.agent_skills, "skill_dir", lambda _: pytest.fail("不能读取本机路径"))
    monkeypatch.setattr(skill_runs, "STUDIO_ROOT", tmp_path)
    monkeypatch.setattr(ivyea_agent_service, "ensure_available", lambda: pytest.fail("不可回退到内置服务"))
    monkeypatch.setattr(ops_port, "_port", port.SharedLayerPort())
    if case == "static-key":
        monkeypatch.setattr(ops_port, "shared_server", lambda *_: SharedServer("ops", "", "static"))
    principal = {"id": 17, "status": "active", "role": "user", "email": "owner@example.invalid",
                 "permissions": ["agents", "tools"] + ([] if case == "no-skill-permission" else ["skill-hub"])}
    monkeypatch.setattr(users, "get_by_id", lambda uid: principal if uid == 17 else None)
    login = security.issue_session(17, "user")
    seen = []

    class Backend:
        id, label = "fixture", "Test engine"

        def capabilities(self):
            return Capabilities(tools=True, scoped_mcp=case != "unsupported")

        async def run_task(self, req):
            assert not req.persist and not req.write and req.skill == name
            assert req.cwd is None and "do-not-copy" not in req.system + req.prompt
            assert all(v in req.prompt for v in ("budget: 0", "auto: False", "keyword: lamp"))
            key = business.handle()
            assert key and ops_port.shared_server(self.id, self.label).token == key
            assert business.resolve(key)["scopes"] == "read"
            seen.append(key)
            req.on_progress("text", "草稿")
            events = [{"type": "tool_use", "id": "run", "name": "mcp__ivyea-ops-task__ivyea_skill_read",
                       "input": {"name": "amazon/wrong" if case == "wrong-skill" else name}}]
            if case != "no-receipt":
                events.append({"type": "tool_result", "tool_use_id": "run", "is_error": case == "partial",
                               "content": '{"isError":true,"state":"partial"}' if case == "partial" else "read"})
            if case == "revoked":
                security.revoke_session(login)
            return TaskResult(text="核对完毕", events=events)

    monkeypatch.setattr(registry, "current", lambda: Backend())

    async def run():
        security.current_user.set(principal)
        security.current_session.set("" if case == "no-login" else security.session_digest(login))
        async def invoke():
            stream = await router.run_tool(router.RunToolBody(skill_name=name, params=params), principal["email"])
            return [json.loads(s[5:]) async for s in stream.body_iterator if s.startswith("data:")]

        if case == "nested":
            with business.console_access(False):
                key = business.handle()
                response = await invoke()
                assert business.handle() == key and business.resolve(key)
                return response
        return await invoke()

    result = asyncio.run(run())
    ok = case in ("default", "mcp")
    called = ok or case in ("no-receipt", "wrong-skill", "partial", "revoked")
    assert len(seen) == int(called) and not any(business.resolve(k) for k in seen)
    assert [x["type"] for x in result] == (["phase", "token", "done"] if ok else ["phase", "error"]), result
    row, = router.list_runs(name, user=principal["email"])
    assert row["provider"] == "fixture" and row["status"] == ("done" if ok else "error")
    assert row["preview"] == ("核对完毕" if ok else "")
    assert "private-value" not in str(row) + str(result)
    assert router.list_runs(name, user="other") == []
    with pytest.raises(ServiceError):
        router.get_run(row["id"], name, user="other")
    with pytest.raises(ServiceError):
        router.delete_run(row["id"], name, user="other")
    assert router.get_run(row["id"], name, user=principal["email"])["id"] == row["id"]
