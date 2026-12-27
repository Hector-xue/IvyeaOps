"""The total budget applies to stdin backpressure and process exit after EOF."""
import asyncio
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
    run = cli_stream.CliRun(
        "p5-review", "QA", [sys.executable, "-I", "-B", "-c", scripts[boundary]],
        cwd=str(tmp_path), env={"HOME": str(tmp_path)}, timeout=.2 if boundary != "normal" else 2,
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
