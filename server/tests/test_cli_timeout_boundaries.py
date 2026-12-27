"""The total budget applies to stdin backpressure and process exit after EOF."""
import asyncio
import os
import sys

import pytest

from app.services.agent_backends import cli_stream


@pytest.mark.parametrize("boundary", ["normal", "stdout_eof", "stdin_blocked"])
def test_timeout_beyond_readline(boundary, tmp_path, monkeypatch):
    # Finite, local Python children only. No keys, providers, home configuration or shell.
    monkeypatch.setattr(cli_stream, "_concurrency", lambda: 1)
    scripts = {
        "normal": "print('ok')",
        "stdout_eof": "import os,time; os.close(1); time.sleep(.65)",
        "stdin_blocked": "import time; time.sleep(.65)",
    }
    env = {"HOME": str(tmp_path)}
    if sys.platform == "win32":
        # A minimal Windows child still needs the OS root to load its runtime.
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    run = cli_stream.CliRun(
        "p5-review", "QA", [sys.executable, "-I", "-B", "-c", scripts[boundary]],
        cwd=str(tmp_path), env=env, timeout=.2 if boundary != "normal" else 2,
        stdin_data=b"x" * (2 * 1024 * 1024) if boundary == "stdin_blocked" else None,
    )

    async def collect():
        return [line async for line in run.lines()]

    if boundary == "normal":
        assert asyncio.run(collect()) == ["ok"] and run.returncode == 0
    else:
        with pytest.raises(cli_stream.AgentError) as failure:
            asyncio.run(collect())
        assert failure.value.kind == "timeout"
        assert run.returncode is not None


def test_cancellation_wins_when_io_completes_in_same_turn():
    async def collect():
        loop = asyncio.get_running_loop()
        completed = loop.create_future()
        consumer = asyncio.current_task()

        def release_and_cancel():
            completed.set_result("ready")
            consumer.cancel()

        loop.call_soon(release_and_cancel)
        await cli_stream._wait_io(completed, timeout=3)

    async def verify():
        task = asyncio.create_task(collect())
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled()

    asyncio.run(verify())


def test_expired_io_budget_does_not_start_pending_work():
    async def verify():
        started = []

        async def immediate():
            started.append(True)

        with pytest.raises(asyncio.TimeoutError):
            await cli_stream._wait_io(immediate(), timeout=0)
        assert not started

    asyncio.run(verify())
