"""Listing 工作台的 AI 入口：文本走全局智能体，看图走看图路由（ai_synthesis_service）。

全局智能体在 系统配置 → 智能体 里选；看图时它自己能看（Claude / Codex / Antigravity）就它看，
不能看的走看图模型槽。Apimart 只允许出现在生图提交里 —— 它的 /messages 端点对文本/视觉一律 403，
历史上把复核与文案兜底接到它上面造成了"复核永远失败"的系统性故障，禁止回退到那种写法。
"""
from __future__ import annotations

import logging

from app.core.errors import ServiceError

from . import access

logger = logging.getLogger("ivyea.services.listing.ai")


def text_chain_label() -> str:
    """进度条里写「谁在写」：全局智能体的名字。"""
    try:
        from app.services.agent_backends import registry
        return registry.current().label
    except Exception:  # noqa: BLE001
        return "AI"


async def _call_ai(prompt: str, web_search: bool = True) -> str:
    """Listing 的文案生成：纯文本、禁工具，走全局智能体。"""
    from app.services import ai_synthesis_service

    access.check()
    task_prompt = (
        "你正在作为 Listing 生成板块的纯文本生成引擎。"
        "禁止执行命令、禁止读写文件、禁止修改系统、禁止调用工具；只根据提示词内容返回最终文本。\n\n"
        + prompt
    )
    if not web_search:
        task_prompt = "不要联网搜索，不要调用工具，只基于下面提供的信息回答。\n\n" + task_prompt
    task_prompt = (
        f"{task_prompt}\n\n"
        "输出要求：直接输出最终内容，不要解释调用过程，不要添加 Markdown 代码块。"
    )

    try:
        _provider, text = await ai_synthesis_service.run_text_chain(task_prompt)
        return text
    except Exception as e:  # noqa: BLE001
        raise ServiceError(502, str(e))


def has_vision() -> bool:
    from app.services import ai_synthesis_service
    return ai_synthesis_service.has_vision_capability()


def vision_tier() -> int:
    """当前生效档位：1 主脑直读 / 2 第三方视觉旁路 / 3 本地 CV 量化 / 0 无。

    Listing 用它决定哪些分析做得了：T1/T2 是真的"看见了画面"；T3 只有度量读数
    （尺寸/白底/占比/配色/OCR 文字），语义类分析（版式逆向、审美判断）在 T3 下
    **必须跳过并明说**，不能拿读数硬编一个假结果出来。
    """
    from app.services import ai_synthesis_service
    return ai_synthesis_service.vision_tier()


def vision_tier_label() -> str:
    from app.services import ai_synthesis_service
    return ai_synthesis_service.vision_tier_label()


def has_semantic_vision() -> bool:
    """能不能真正"看懂画面"（而不只是量出读数）。T1/T2 为真，T3/无 为假。"""
    return vision_tier() in (1, 2)


async def _collect_vision(prompt: str, images_b64: list[str]) -> str:
    """看图，收集文字结果。看图失败抛 ServiceError（带原因）——以前静默返回空串，
    调用方把「看图坏了」当成「没东西可看」，分析结果里那一块就悄悄没了。"""
    from app.services import ai_synthesis_service
    access.check()
    parts: list[str] = []
    errors: list[str] = []
    async for prov, chunk in ai_synthesis_service.stream_vision(prompt, images_b64):
        (errors if prov == "error" else parts).append(chunk)
    text = "".join(parts).strip()
    if not text and errors:
        raise ServiceError(502, "；".join(errors)[:400])
    return text


def _load_skill_knowledge() -> str:
    """Load relevant skill knowledge for analysis prompts."""
    from app.services.skill_repo import get_skill
    parts = []
    try:
        creative = get_skill("amazon/amazon-listing-creative")
        parts.append(f"[LISTING CREATIVE STRATEGY]\n{creative.content_body[:3000]}")
    except Exception:
        logger.debug("get_skill 失败（旁路，已忽略）", exc_info=True)
    try:
        audit = get_skill("amazon/amazon-asin-cosmo-rufus-audit")
        parts.append(f"[ASIN AUDIT METHODOLOGY]\n{audit.content_body[:2000]}")
    except Exception:
        logger.debug("get_skill 失败（旁路，已忽略）", exc_info=True)
    return "\n\n".join(parts)
