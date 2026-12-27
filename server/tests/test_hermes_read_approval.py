"""Read-only requests must not opt in to unattended tool approval."""
import asyncio

import pytest

from app.services.agent_backends import hermes, locate, ops_port
from app.services.agent_backends.protocol import TaskRequest


@pytest.mark.parametrize("write", [False, True])
def test_unattended_approval_requires_write(tmp_path, monkeypatch, write):
    async def connected(_):
        return {"connected": True}

    calls = []

    async def capture(run):
        calls.append(run.argv)
        yield "local check"
        run.returncode = 0

    monkeypatch.setattr(locate, "find", lambda _: str(tmp_path / "fixture"))
    monkeypatch.setattr(hermes, "_model", lambda: "")
    monkeypatch.setattr(ops_port, "ensure_shared", connected)
    monkeypatch.setattr(ops_port, "guide", lambda *a, **kw: "test")
    monkeypatch.setattr(hermes.CliRun, "lines", capture)
    req = TaskRequest(prompt="QA", cwd=str(tmp_path), write=write)
    assert asyncio.run(hermes.HermesBackend().run_task(req)).text == "local check"
    assert len(calls) == 1 and ("--yolo" in calls[0]) == write
