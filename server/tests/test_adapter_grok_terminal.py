"""短任务也要遵守调用方给的截止时间。"""
import asyncio

import pytest

from app.services.agent_backends import grok
from app.services.agent_backends.protocol import AgentError


@pytest.mark.parametrize("budget", [0.5, 0])
def test_no_floor_or_dispatch_after_deadline(tmp_path, monkeypatch, budget):
    seen = []

    async def run_once(self, prompt, *, timeout, **kw):
        seen.append(timeout)
        raise AgentError(self.id, "timeout", kind="timeout")

    monkeypatch.setattr(grok.GrokBackend, "_run_once", run_once)
    with pytest.raises(AgentError) as exc:
        asyncio.run(grok.GrokBackend()._run("对账", cwd=str(tmp_path), timeout=budget, extra=[]))
    assert exc.value.kind == "timeout"
    if budget:
        assert len(seen) == 1 and 0 < seen[0] <= budget
    else:
        assert seen == []
