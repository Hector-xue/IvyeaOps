"""Codex 的 item.completed 只说明这条消息结束，整轮要等 turn.completed。"""
import asyncio
import json

import pytest

from app.services.agent_backends import codex, locate, ops_port
from app.services.agent_backends.protocol import AgentError, TaskRequest


def _task(tmp_path, monkeypatch, rc, end):
    monkeypatch.setattr(locate, "find", lambda _: str(tmp_path / "fixture"))
    monkeypatch.setattr(ops_port, "_port", None)
    monkeypatch.setattr(codex, "_model", lambda: "")

    async def frames(run):
        yield json.dumps({"type": "thread.started", "thread_id": "sid"})
        yield json.dumps({"type": "turn.started"})
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "销售额 0 EUR"}})
        if end:
            yield json.dumps(end)
        if rc:
            run._keep_stderr("transport interrupted")
        run.returncode = rc

    monkeypatch.setattr(codex.CliRun, "lines", frames)
    return asyncio.run(codex.CodexBackend().run_task(TaskRequest(prompt="对账", cwd=str(tmp_path))))


@pytest.mark.parametrize("rc,reason", [(7, "transport interrupted"), (0, "未确认")])
def test_partial_response_has_no_task_result(tmp_path, monkeypatch, rc, reason):
    with pytest.raises(AgentError, match=reason) as exc:
        _task(tmp_path, monkeypatch, rc, None)
    assert exc.value.kind == "unconfirmed"


def test_complete_turn_and_failure_reason(tmp_path, monkeypatch):
    result = _task(tmp_path, monkeypatch, 0, {"type": "turn.completed"})
    assert result.text == "销售额 0 EUR" and result.session_id == "sid"
    with pytest.raises(AgentError, match="invalid token") as exc:
        _task(tmp_path, monkeypatch, 1, {"type": "turn.failed", "error": {"message": "invalid token"}})
    assert exc.value.kind == "unavailable"


def test_isolate_preconfigured_servers_without_copying_headers(tmp_path, monkeypatch):
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib
    from app.services.agent_backends.protocol import SharedServer
    cfg = tmp_path / "config.toml"
    original = ('model="primary"\nmodel_reasoning_effort="max"\n'
                '[mcp_servers.ivyea-ops]\nurl="http://localhost:1"\n'
                'http_headers={Authorization="Bearer persisted"}\n'
                '[mcp_servers."old.server"]\ncommand="unrelated"\n')
    cfg.write_text(original, encoding="utf-8")
    monkeypatch.setattr(codex, "_config_file", lambda: cfg)
    project = tmp_path / "project" / ".codex"
    project.mkdir(parents=True)
    (project / "config.toml").write_text('[mcp_servers.ivyea-ops-task]\ncommand="old"\n', encoding="utf-8")
    server = SharedServer("ivyea-ops", "http://127.0.0.1:3210/api/mcp", "turn-secret")
    for active in (server, None):
        argv, name = codex._tool_config(active, str(project.parent), readonly=True)
        assert all("persisted" not in flag and "turn-secret" not in flag for flag in argv)
        config = tomllib.loads("\n".join(argv[1::2]))
        assert config["features"]["shell_tool"] is False and config["features"]["apps"] is False
        servers = config["mcp_servers"]
        for old in ("ivyea-ops", "old.server", "ivyea-ops-task"):
            assert servers.pop(old) == {"enabled": False}
        assert servers == ({name: {"url": active.url, "bearer_token_env_var": codex._TOKEN_ENV,
                                   "required": True, "startup_timeout_sec": 30}} if active else {})
    assert cfg.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("result,expected", [
    ({"content": [{"type": "text", "text": json.dumps({"rows": "x" * 5000, "tool": "bi_query",
                                                       "ok": False, "state": "partial"})}]}, "partial"),
    ({"structured_content": {"tool": "bi_query", "ok": False, "state": "timeout"}}, "timeout"),
    ({"isError": True, "content": []}, "error"),
    ({"content": [{"type": "text", "text": '{"ok":false,"error":"no_scope"}'}]}, "error"),
    ({"content": [{"type": "text", "text": '{"ok":true,"data":[0]}'}]}, "ok"),
    (None, "unknown"),
])
def test_codex_bridge_model_effort_skill_and_mcp_receipt(tmp_path, monkeypatch, result, expected):
    from app.services.agent_backends import registry
    from app.services.agent_backends.protocol import Detection, SharedServer
    from app.services.console_bridge import store, turns

    cfg = tmp_path / "config.toml"
    cfg.write_text('model="small"\n', encoding="utf-8")
    cfg.with_name("models_cache.json").write_text(json.dumps({"models": [
        {"visibility": "list", "slug": "primary", "supported_reasoning_levels": [{"effort": "max"}]}]}))
    monkeypatch.setattr(codex, "_config_file", lambda: cfg)
    monkeypatch.setattr(codex, "_model", lambda: "")
    monkeypatch.setattr(store, "_path", lambda: tmp_path / "ext.sqlite3")
    monkeypatch.setattr(turns, "_session_dir", lambda sid: str(tmp_path))
    monkeypatch.setattr(turns.later, "cancel", lambda sid: True)
    monkeypatch.setattr(registry, "selected", lambda: "codex")
    monkeypatch.setattr(registry, "detect", lambda key: Detection(id=key, label="Codex", installed=True, ready=True))
    monkeypatch.setattr(locate, "find", lambda _: str(tmp_path / "codex"))
    server = SharedServer("ivyea-ops", "http://127.0.0.1:3210/api/mcp", "turn-secret")
    monkeypatch.setattr(ops_port, "shared_server", lambda *_: server)
    monkeypatch.setattr(ops_port, "guide", lambda system, *, skill="": "skill=" + skill)
    calls = []

    async def frames(run):
        calls.append((run.argv, run.stdin_data, run.env.get(codex._TOKEN_ENV)))
        yield json.dumps({"type": "thread.started", "thread_id": "t1"})
        for item in ({"type": "agent_message", "text": "checking both comparison periods first"},
                     {"type": "mcp_tool_call", "server": "ivyea-ops", "tool": "bi_query", "status": "completed",
                      "id": "k0", "arguments": {"days": 7}, "result": result},
                     {"type": "agent_message", "text": "核对完毕"}):
            yield json.dumps({"type": "item.completed", "item": item})
        yield json.dumps({"type": "turn.completed"})
        run.returncode = 0

    monkeypatch.setattr(codex.CliRun, "lines", frames)
    assert turns.handles("")
    prep = turns.prepare({"message": "查销量", "model": "primary", "reasoning_effort": "max",
                          "skill": "amazon/sample"}, "owner")

    async def collect():
        return [chunk async for chunk in turns.stream(prep)]

    events = asyncio.run(collect())
    assert events[0][1]["model"] == "primary" and events[0][1]["reasoning_effort"] == "max"
    assert events[-1][0] == "final" and events[-1][1]["text"] == "核对完毕"
    [(argv, prompt, token)] = calls
    assert argv[argv.index("-m") + 1] == "primary" and 'model_reasoning_effort="max"' in argv
    assert b"skill=amazon/sample" in prompt and token == server.token and token not in " ".join(argv)
    detail = store.detail(prep.session_id)
    assert detail["messages"][-1]["content"] == "核对完毕"
    [step] = detail["steps"]
    assert (step["server"], step["tool"], step["args"], step["status"]) == (
        "ivyea-ops", "bi_query", {"days": 7}, expected)
    assert ("核对回执" in store.history(prep.session_id)[-1]["content"]) == (expected != "ok")


@pytest.mark.parametrize("supported", [False, True])
def test_ephemeral_probe_before_sending_task_or_text(tmp_path, monkeypatch, supported):
    from types import SimpleNamespace
    from app.services.agent_backends.protocol import TextRequest

    binary = tmp_path / "fixture"
    binary.touch()
    calls, probes = [], []
    monkeypatch.setattr(locate, "find", lambda _: str(binary))
    monkeypatch.setattr(codex, "_model", lambda: "")
    monkeypatch.setattr(ops_port, "_port", None)
    monkeypatch.setattr(codex, "_config_file", lambda: tmp_path / "no-config")

    def probe(agent, label, path, args, **kw):
        probes.append(args)
        return SimpleNamespace(returncode=0, stdout="  --ephemeral  " if supported else "--ephemeral-other")

    async def frames(run):
        calls.append(run.argv)
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "done"}})
        yield '{"type":"turn.completed"}'
        run.returncode = 0

    monkeypatch.setattr(codex, "run_sync", probe)
    monkeypatch.setattr(codex.CliRun, "lines", frames)
    backend = codex.CodexBackend()

    async def run():
        await backend.run_task(TaskRequest("normal"))
        assert probes == [] and "--ephemeral" not in calls[0]
        for text in (True, False):
            try:
                if text:
                    req = TextRequest("one-shot", retrieval=False, persist=False)
                    assert [t async for t in backend.generate(req)] == ["done"]
                else:
                    assert (await backend.run_task(TaskRequest("one-shot", persist=False))).text == "done"
            except AgentError as exc:
                assert not supported and "未发送" in str(exc)
            else:
                assert supported and "--ephemeral" in calls[-1]
    asyncio.run(run())
    assert len(calls) == (3 if supported else 1) and probes == [["exec", "--help"]]

@pytest.mark.parametrize("code,status,expected", [
    (0, "Logged in using ChatGPT", True),
    (1, "Logged in using ChatGPT", False),
    (0, "Not logged in", False),
    (0, "other account", False),
])
def test_cli_login_without_plaintext_file(monkeypatch, code, status, expected):
    from types import SimpleNamespace
    monkeypatch.setattr(codex, "codex_account", lambda: {"ok": False, "account": ""})
    monkeypatch.setattr(codex.locate, "find", lambda _: "isolated-codex")
    monkeypatch.setattr(codex.locate, "version", lambda _: "0.180.0")

    def probe(agent, label, path, args, **kw):
        assert args == ["login", "status"] and path == "isolated-codex"
        return SimpleNamespace(returncode=code, stderr=status, stdout="")

    monkeypatch.setattr(codex, "run_sync", probe)
    detected = codex.CodexBackend().detect()
    assert detected.ready is expected and detected.logged_in is expected
