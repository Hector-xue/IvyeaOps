"""看图路由：首选那条路一个字没回就失败时往下接（看图模型槽 → 打包那一家的看图链）。

生产实测（2026-12-16）：全局智能体是 Grok、免费额度用完，视频档案「没看成画面」，但看图模型和 IvyeaAgent 的链都能用。
成功时走哪条路不变；回了一半再失败不换（换了会拼出两份描述）。
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

from app.services.agent_backends import registry, vision_router, vision_slot
from app.services.agent_backends.protocol import AgentError, Capabilities


class _Agent:
    def __init__(self, bid: str, behaviour: str, chain: bool = False):
        self.id = bid
        self.label = bid.title()
        self.behaviour = behaviour
        self.chain = chain
        self.calls = 0

    def capabilities(self) -> Capabilities:
        return replace(Capabilities(), vision=not self.chain, vision_chain=self.chain)

    def vision_tier(self) -> int:
        return 2

    def vision_detail(self) -> str:
        return "旁路"

    def vision_refresh(self) -> None:
        return None

    async def see(self, req, observed):
        self.calls += 1
        if self.behaviour == "limit":
            raise AgentError(self.id, "额度用完了", kind="limit")
        if self.behaviour == "half":
            yield "前半段"
            raise AgentError(self.id, "断了")
        yield f"{self.id} 看到了"


def _setup(monkeypatch, current: _Agent, builtin: _Agent, slot: str = ""):
    agents = {current.id: current, builtin.id: builtin}
    monkeypatch.setattr(registry, "current", lambda: current)
    monkeypatch.setattr(registry, "builtin", lambda: builtin)
    monkeypatch.setattr(registry, "get", lambda bid: agents[bid])
    monkeypatch.setattr(vision_slot, "config", lambda: {"model": slot} if slot else None)

    async def slot_see(prompt, images, **kw):
        yield f"槽 {slot} 看到了"
    monkeypatch.setattr(vision_slot, "see", slot_see)


def _run() -> list[tuple[str, str]]:
    async def go():
        return [x async for x in vision_router.see("看看", ["data:image/jpeg;base64,AA=="])]
    return asyncio.run(go())


def test_success_keeps_the_preferred_route(monkeypatch):
    grok, ivyea = _Agent("grok", "ok"), _Agent("ivyea", "ok", chain=True)
    _setup(monkeypatch, grok, ivyea, slot="qwen-vl")
    assert _run() == [("grok/t1", "grok 看到了")]
    assert ivyea.calls == 0


def test_limit_falls_back_to_slot_then_chain(monkeypatch):
    grok, ivyea = _Agent("grok", "limit"), _Agent("ivyea", "ok", chain=True)
    _setup(monkeypatch, grok, ivyea, slot="qwen-vl")
    assert _run() == [("vision-slot/t2", "槽 qwen-vl 看到了")]
    _setup(monkeypatch, grok, ivyea, slot="")
    assert _run() == [("ivyea/t2", "ivyea 看到了")]


def test_all_failing_lists_every_reason(monkeypatch):
    grok, ivyea = _Agent("grok", "limit"), _Agent("ivyea", "limit", chain=True)
    _setup(monkeypatch, grok, ivyea)
    out = _run()
    assert out[-1][0] == "error" and "Grok：额度用完了" in out[-1][1] and "Ivyea：额度用完了" in out[-1][1]


def test_half_answer_then_failure_does_not_switch(monkeypatch):
    grok, ivyea = _Agent("grok", "half"), _Agent("ivyea", "ok", chain=True)
    _setup(monkeypatch, grok, ivyea, slot="qwen-vl")
    out = _run()
    assert out[0] == ("grok/t1", "前半段") and out[-1][0] == "error" and ivyea.calls == 0
