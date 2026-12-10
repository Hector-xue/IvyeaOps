"""报告「谁来写解读」：任务引擎统一收 agent 参数，经 ai.job_agent 下发到这份报告里的每一次 AI 调用。

守的是：各报告自己的 validate 会丢掉不认识的键 —— 以前只有关键词策略自己收 agent，市场调研 / 打法推荐 /
深度分析选不了、也传不进去；并发的两份报告选了不同的智能体，互相不能串。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.services import ai_synthesis_service as syn
from app.services.agent_backends import registry
from app.services.insight import ai, jobs


@pytest.fixture()
def calls(monkeypatch, tmp_path: Path) -> List[str]:
    got: List[str] = []

    async def _provider(agent: str, prompt: str) -> str:
        got.append(agent)
        return f"写好了（{agent}）"

    async def _chain(prompt: str, agent_retrieval: bool = True):
        got.append("<全局>")
        return "global", "写好了（全局）"

    monkeypatch.setattr(syn, "generate_text_provider", _provider)
    monkeypatch.setattr(syn, "run_text_chain", _chain)
    root = tmp_path / "insight"
    root.mkdir()
    monkeypatch.setattr(jobs, "root_dir", lambda: root)

    async def _run(_ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
        await asyncio.sleep(0.01)                    # 让两份报告真的交错着跑
        res = await ai.interpret("任务", "## 结构", {"x": 1})
        return {"doc": {"title": "t", "sections": []}, "facts": {}, "ai": res, "calls": [], "spent": 0}

    def _validate(p: Dict[str, Any]) -> Dict[str, Any]:
        return {"q": str(p.get("q") or "x")}         # 和真实报告一样：只留自己认识的键

    monkeypatch.setitem(jobs.KINDS, "t_agent", jobs.Kind(
        key="t_agent", label="测试", group="t", steps=[("ai", "AI")], run=_run,
        estimate=lambda _p: 0, title=lambda p: p["q"], validate=_validate))
    return got


def _two_agents() -> List[str]:
    ids = list(registry.ids())
    assert len(ids) >= 2
    return ids[:2]


def test_agent_survives_kind_validate_and_reaches_the_ai_call(calls):
    a, _ = _two_agents()

    async def go():
        meta = jobs.create("t_agent", {"q": "k", "agent": a})
        assert meta["params"]["agent"] == a          # validate 丢了也要补回来
        return await jobs.wait(meta["id"])

    job = asyncio.run(go())
    assert job["status"] == "done", job.get("error")
    assert calls == [a]
    assert job["result"]["ai"]["provider"] == a


def test_empty_agent_follows_the_global_one(calls):
    async def go():
        return await jobs.wait(jobs.create("t_agent", {"q": "k"})["id"])

    job = asyncio.run(go())
    assert calls == ["<全局>"]
    assert job["params"]["agent"] == ""


def test_concurrent_reports_do_not_share_their_agent(calls):
    a, b = _two_agents()

    async def go():
        m1 = jobs.create("t_agent", {"q": "1", "agent": a})
        m2 = jobs.create("t_agent", {"q": "2"})
        m3 = jobs.create("t_agent", {"q": "3", "agent": b})
        return [await jobs.wait(m["id"]) for m in (m1, m2, m3)]

    j1, j2, j3 = asyncio.run(go())
    assert j1["result"]["ai"]["provider"] == a
    assert j2["result"]["ai"]["provider"] == "global"
    assert j3["result"]["ai"]["provider"] == b
    assert ai.job_agent.get() == ""                  # 外面的上下文没被任务改掉


def test_unknown_agent_is_rejected_not_silently_swapped(calls):
    async def go():
        jobs.create("t_agent", {"q": "k", "agent": "no-such-agent"})

    with pytest.raises(ValueError, match="不认识的智能体"):
        asyncio.run(go())


def test_explicit_agent_argument_still_wins(calls):
    a, b = _two_agents()

    async def go():
        token = ai.job_agent.set(a)
        try:
            return await ai.interpret("任务", "## 结构", {}, agent=b)
        finally:
            ai.job_agent.reset(token)

    assert asyncio.run(go())["provider"] == b
