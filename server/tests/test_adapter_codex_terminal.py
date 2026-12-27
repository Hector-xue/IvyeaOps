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
