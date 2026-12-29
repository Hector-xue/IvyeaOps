"""Hermes 纯文本输出不能覆盖异常退出。"""
import asyncio

import pytest

from app.services.agent_backends import hermes, locate
from app.services.agent_backends.protocol import AgentError


@pytest.mark.parametrize("rc", [0, 7])
def test_plain_stdout_requires_clean_exit(tmp_path, monkeypatch, rc):
    monkeypatch.setattr(locate, "find", lambda _: str(tmp_path / "fixture"))
    monkeypatch.setattr(hermes, "_model", lambda: "")

    async def frames(run):
        yield "已找到 12 单"
        if rc:
            run._keep_stderr("transport interrupted")
        run.returncode = rc

    monkeypatch.setattr(hermes.CliRun, "lines", frames)
    task = hermes.HermesBackend()._run("对账", cwd=str(tmp_path), timeout=5, extra=[])
    if rc:
        with pytest.raises(AgentError, match="transport interrupted") as exc:
            asyncio.run(task)
        assert exc.value.kind == "unconfirmed"
    else:
        assert asyncio.run(task) == "已找到 12 单"
