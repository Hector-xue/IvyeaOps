"""工作树协议的合成 CLI 帧测试。没有联网或登录。"""
import asyncio
import json

import pytest

from app.services.agent_backends import codex
from app.services.agent_backends.protocol import AgentError, Capabilities, TaskRequest
from app.services.bots import runner


_COMMAND = {"id": "c", "type": "command_execution", "command": "python -m pytest",
            "aggregated_output": "3 passed", "exit_code": 0, "status": "completed"}
_PATCH = {"id": "p", "type": "file_change", "status": "completed",
          "changes": [{"kind": "update", "path": "demo.py"}]}
_FINAL = {"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": "已完成"}}
_END = {"type": "turn.completed"}


def _done(item):
    return {"type": "item.completed", "item": item}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    cli = tmp_path / ".codex"
    cli.mkdir()
    (cli / "config.toml").write_text('[mcp_servers.old]\ncommand="mock-secret"\n')
    monkeypatch.setenv("CODEX_HOME", str(cli))
    monkeypatch.setattr(codex, "_model", lambda: "")
    monkeypatch.setattr(codex.locate, "find", lambda _: str(tmp_path / "cli"))
    monkeypatch.setattr(codex.ops_port, "shared_server", lambda *_: pytest.fail("不得挂共享工具"))
    monkeypatch.setattr(runner.registry, "get", lambda _: codex.CodexBackend())
    cwd = tmp_path / "worktree"
    cwd.mkdir()
    return cwd


def _execute(monkeypatch, workspace, frames, rc=0):
    runs, progress = [], []

    async def stream(run):
        runs.append(run)
        for frame in frames:
            yield json.dumps(frame, ensure_ascii=False)
        run.returncode = rc

    monkeypatch.setattr(codex.CliRun, "lines", stream)
    try:
        outcome = asyncio.run(runner.run_workspace("codex", "约定", "修复", cwd=str(workspace),
                                                   on_progress=lambda k, v: progress.append((k, v))))
    finally:
        assert len(runs) == 1
    return outcome, runs[0], progress


def test_workspace_evidence_and_isolation(workspace, monkeypatch):
    failure = dict(_COMMAND, id="f", exit_code=1, status="failed", command="python x --token mock-secret",
                   aggregated_output="password=mock-secret\nAuthorization: Bearer mock-secret\n未保留零值")
    frames = [{"type": "thread.started", "thread_id": "s"}, {"type": "turn.started"},
              {"type": "item.started", "item": dict(failure, status="in_progress", exit_code=None)},
              _done(failure), _done(_PATCH), _done(_COMMAND), _FINAL, _END]
    outcome, run, progress = _execute(monkeypatch, workspace, frames)
    assert outcome.engine == "codex" and outcome.text == "已完成"
    first, last = outcome.checks
    assert first["before_edit"] and first["exit_code"] == 1 and "未保留零值" in first["output"]
    assert last == {"before_edit": False, "exit_code": 0, "command": "python -m pytest", "output": "3 passed"}
    assert "mock-secret" not in str((run.argv, progress, outcome))
    assert run.cwd == str(workspace.resolve()) and run.argv[run.argv.index("-s") + 1] == "workspace-write"
    assert codex._TOKEN_ENV not in run.env
    assert not {"--ignore-rules", "project_doc_max_bytes=0"}.intersection(run.argv)
    assert not any('"old"' in t for t in run.argv)
    assert {"--ephemeral", "--ignore-user-config", "mcp_servers={}",
            "sandbox_workspace_write.network_access=false", "sandbox_workspace_write.writable_roots=[]",
            "sandbox_workspace_write.exclude_slash_tmp=true", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
            "features.multi_agent=false", "features.hooks=false", "features.plugins=false",
            'web_search="disabled"', 'approval_policy="never"'} <= set(run.argv)


@pytest.mark.parametrize("end", ["tool_use", "closed", "final"])
def test_ivyea_isolated_requires_complete_receipt(monkeypatch, end):
    from app.services.agent_backends import ivyea
    from app.services.agent_backends.protocol import TextRequest
    backend = ivyea.IvyeaBackend()

    async def ready():
        return "http://127.0.0.1:1", {}

    async def stream(client, url, payload, headers):
        assert not payload["use_tools"] and not payload["persist"] and not payload["inject_retrieval"]
        yield "token", {"text": '{"pass":true}'}
        if end == "tool_use":
            yield end, {}
        if end != "closed":
            yield "final", {}

    async def case():
        req = TextRequest("review", retrieval=False, persist=False, isolated=True)
        return [p async for p in backend.generate(req)]

    monkeypatch.setattr(backend, "_ready", ready)
    monkeypatch.setattr(ivyea, "_sse", stream)
    if end == "final":
        assert asyncio.run(case()) == ['{"pass":true}']
    else:
        with pytest.raises(AgentError):
            asyncio.run(case())


def test_isolated_text_ignores_named_mcp_and_honors_model(workspace, monkeypatch):
    from app.services.agent_backends.protocol import TextRequest
    async def stream(run):
        assert "--ignore-user-config" in run.argv and "mcp_servers={}" in run.argv
        assert not any('"old"' in t or "mock-secret" in t for t in run.argv)
        assert "features.shell_tool=false" in run.argv and "read-only" in run.argv
        assert run.argv[run.argv.index("-m") + 1] == "review-model"
        for frame in (_FINAL, _END):
            yield json.dumps(frame)
        run.returncode = 0

    async def session(*_):
        return ["--ephemeral"]

    async def go():
        req = TextRequest("review", model="review-model", retrieval=False, persist=False, isolated=True)
        assert [x async for x in codex.CodexBackend().generate(req)] == ["已完成"]

    monkeypatch.setattr(codex, "_session_args", session)
    monkeypatch.setattr(codex.CliRun, "lines", stream)
    asyncio.run(go())


def test_exec_wrapper_requires_a_real_command_and_matching_end(workspace, monkeypatch):
    item = {"id": "e", "type": "tool_call", "tool": "exec"}
    start = {"type": "item.started", "item": item}
    outcome, _, _ = _execute(monkeypatch, workspace, [start, _done(_COMMAND), _done(item), _FINAL, _END])
    assert len(outcome.checks) == 1 and outcome.checks[0]["before_edit"] and outcome.checks[0]["no_patch"]
    for frames in ([start, _done(item)], [start, _done(_COMMAND)], [_done(_COMMAND), _done(item)],
                   [_done(_COMMAND), _done(dict(item, tool="other"))]):
        with pytest.raises(AgentError):
            _execute(monkeypatch, workspace, [*frames, _FINAL, _END])


def test_unconfigured_managed_service_blocks_write(workspace, monkeypatch):
    monkeypatch.setenv("IVYEA_OPS_MANAGED_ENV", "1")
    monkeypatch.delenv("IVYEA_OPS_CODEX_SANDBOX_BIN", raising=False)
    with pytest.raises(AgentError, match="沙箱程序"):
        asyncio.run(runner.run_workspace("codex", "", "任务", cwd=str(workspace)))


def test_workspace_receipts_are_bounded(workspace, monkeypatch):
    cmd = dict(_COMMAND, command="x" * 700, aggregated_output="a" * 3000 + "\n1 failed")
    outcome, _, _ = _execute(monkeypatch, workspace, [_done(cmd), _FINAL, _END])
    check = outcome.checks[0]
    assert len(check["command"]) <= 500
    assert len(check["output"]) <= 1800 and check["output"].endswith("1 failed")


@pytest.mark.parametrize("frames,rc", [
    ([_FINAL, _END], 0),
    ([_done(_COMMAND), _FINAL], 0),
    ([_done(_COMMAND), _FINAL, _END], 1),
    ([_done(_COMMAND), _FINAL, _END], None),
    ([_done(_COMMAND), _FINAL, _END, _done(_PATCH)], 0),
    ([_done(_COMMAND), _FINAL, _done(_PATCH), _END], 0),
    ([_done(dict(_COMMAND, exit_code=None)), _FINAL, _END], 0),
    ([_done(dict(_COMMAND, exit_code=True)), _FINAL, _END], 0),
    ([_done(dict(_COMMAND, status="declined")), _FINAL, _END], 0),
    ([_done(dict(_COMMAND, status="failed")), _FINAL, _END], 0),
    ([_done(_COMMAND), _done(dict(_PATCH, status="failed")), _FINAL, _END], 0),
    ([_done(_COMMAND), {"type": "item.started", "item": _PATCH}, _FINAL, _END], 0),
    ([_done(_COMMAND), _done({"type": "mcp_tool_call", "status": "completed"}), _FINAL, _END], 0),
    ([_done(_COMMAND), {"type": "error", "message": "token=mock-secret"}, _FINAL, _END], 0),
    ([_done(_COMMAND), _done(_COMMAND), _FINAL, _END], 0),
])
def test_unconfirmed_stops_without_replay(workspace, monkeypatch, frames, rc):
    with pytest.raises(AgentError) as error:
        _execute(monkeypatch, workspace, frames, rc)
    assert error.value.kind == "unconfirmed" and "mock-secret" not in str(error.value)


def test_reject_project_config_and_unapproved_role(workspace, monkeypatch):
    assert not Capabilities().workspace_write
    with pytest.raises(AgentError, match="重新选择"):
        asyncio.run(runner.run_workspace("another", "", "任务", cwd=str(workspace)))
    with pytest.raises(AgentError, match="权限未确认"):
        asyncio.run(codex.CodexBackend().run_workspace(TaskRequest("任务", cwd=str(workspace))))
    (workspace / ".codex").mkdir()
    with pytest.raises(AgentError, match="配置"):
        asyncio.run(runner.run_workspace("codex", "", "任务", cwd=str(workspace)))
