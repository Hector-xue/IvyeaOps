"""超时反馈应保留调用方设置的小数秒。"""
import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from app.services.agent_backends import cli_stream
from app.services.agent_backends.protocol import AgentError


@pytest.mark.parametrize("seconds", [0.5, 5])
def test_sync_timeout_text(monkeypatch, seconds):
    def timed_out(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timed_out)
    with pytest.raises(AgentError) as exc:
        cli_stream.run_sync("fixture", "本地测试", "fixture", ["probe"], timeout=seconds)
    assert exc.value.kind == "timeout" and f"{seconds} 秒" in str(exc.value)


@pytest.mark.parametrize("seconds", [0.5, 5])
def test_stream_timeout_text(monkeypatch, seconds):
    async def timeout():
        raise asyncio.TimeoutError()

    async def finished(size):
        return b""

    async def fake(*args, **kwargs):
        return SimpleNamespace(stdout=SimpleNamespace(readline=timeout), stderr=SimpleNamespace(read=finished),
                               returncode=-9)

    async def drain():
        task = cli_stream.CliRun("fixture", "本地测试", ["fixture"], env={}, timeout=seconds)
        return [line async for line in task.lines()]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    with pytest.raises(AgentError) as exc:
        asyncio.run(drain())
    assert exc.value.kind == "timeout" and f"{seconds} 秒" in str(exc.value)
