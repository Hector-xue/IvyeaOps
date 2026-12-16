"""看图走哪条路。调用方只问这里，不用知道全局 Agent 是哪家。

规则（2026-12-09 用户定的）：
1. 全局 Agent 自带看图链（``vision_chain``，IvyeaAgent）→ 走它内部的三档链（主脑直读 / 看图模型旁路 /
   本地 CV+OCR 量化）；
2. 全局 Agent 自己能看图（``vision``：Claude / Codex / Antigravity）→ 直接用它看，不用另配第三方看图接口；
3. 全局 Agent 看不了图（Hermes）→ 用「看图模型」槽直连；
4. 没配看图模型 → 随 ops 打包的那一家有看图链就让它代看（至少有本地 CV 量化这一档，界面写清楚只能量化）；
5. 都没有 → 直说看不了、去哪配。

只按能力判断，不认名字（2026-12-09 解耦复查）。

档位（tier）沿用 Listing 已有的语义：1 真看见（模型直接看）/ 2 旁路看见（另一个模型代看）/
3 只能量化（本地 CV，不懂语义）/ 0 看不了。Listing 按它决定哪些分析做得了。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import AsyncIterator

from . import registry, vision_slot
from .protocol import AgentBackend, AgentError, VisionChain, VisionRequest

logger = logging.getLogger("ivyea.services.agent_backends.vision_router")

_TIER_TEXT = {1: "主脑直读", 2: "看图模型代看", 3: "本地 CV 度量", 0: "无视觉能力"}


@dataclass(frozen=True)
class Route:
    #: agent（全局 Agent 自己看）| chain（某家的多档看图链）| slot（看图模型直连）| none
    kind: str
    tier: int
    label: str
    #: 展示用的「谁在看」
    by: str = ""
    #: kind 是 agent / chain 时，由哪一家看（后端 id）
    agent: str = ""


def _has_chain(backend: AgentBackend) -> bool:
    return backend.capabilities().vision_chain and isinstance(backend, VisionChain)


def route() -> Route:
    backend = registry.current()
    if _has_chain(backend):
        return _chain_route(backend)
    if backend.capabilities().vision:
        return Route("agent", 1, f"{_TIER_TEXT[1]} · {backend.label}", backend.label, backend.id)
    cfg = vision_slot.config()
    if cfg:
        return Route("slot", 2, f"{_TIER_TEXT[2]} · {cfg['model']}", cfg["model"])
    fallback = registry.builtin()
    if _has_chain(fallback):
        return _chain_route(fallback, fallback=True)
    return Route("none", 0, _TIER_TEXT[0])


def _chain_route(backend, *, fallback: bool = False) -> Route:
    tier = backend.vision_tier()
    if tier <= 0:
        return Route("none", 0, _TIER_TEXT[0])
    detail = backend.vision_detail()
    base = _TIER_TEXT.get(tier, "未知")
    label = f"{base} · {detail}" if tier == 2 and detail else (f"{base}（{detail}）" if detail else base)
    if fallback:
        label += f" · 由 {backend.label} 代看"
    return Route("chain", tier, label, backend.label, backend.id)


def refresh() -> None:
    """「重新检测」用：顶掉全局 Agent 和兜底那一家看图链的缓存，接下来的 route() 是现测的。"""
    for backend in {registry.current().id: registry.current(), registry.builtin().id: registry.builtin()}.values():
        if _has_chain(backend):
            backend.vision_refresh()


def tier() -> int:
    return route().tier


def available() -> bool:
    return route().kind != "none"


async def see(prompt: str, images: list[str]) -> AsyncIterator[tuple[str, str]]:
    """yield (来源标签, 文字)；失败 yield ('error', 原因) —— 与老 stream_vision 的契约一致。

    来源标签格式 ``<agent id>/t<档位>``：ivyea 的档位以它这次请求实际上报的为准（旁路中途失败
    会就地降到 T3，只信 /health 快照会把做不了的报成真看见了）。
    """
    r = route()
    if r.kind == "none":
        yield "error", "现在看不了图：全局智能体不能看图，也没配看图模型。到 系统配置 → 更多设置 → 看图模型 配一个"
        return
    req = VisionRequest(prompt=prompt, images=list(images))
    got = False
    try:
        if r.kind == "slot":
            async for chunk in vision_slot.see(prompt, images):
                got = True
                yield "vision-slot/t2", chunk
        else:
            backend = registry.get(r.agent)
            observed: dict = {}
            async for chunk in backend.see(req, observed):
                got = True
                live = observed.get("tier")
                yield f"{backend.id}/t{live if isinstance(live, int) and live else r.tier}", chunk
    except AgentError as exc:
        logger.warning("看图失败（%s）：%s", r.kind, exc)
        yield "error", f"{exc}。到 系统配置 → 全局智能体 / 看图模型 检查"
        return
    if not got:
        yield "error", f"看图没有回答（{r.label}）"


def describe() -> dict:
    """给系统配置页：现在看图走哪、什么档位。"""
    r = route()
    return {"kind": r.kind, "tier": r.tier, "label": r.label, "by": r.by, "agent": r.agent}
