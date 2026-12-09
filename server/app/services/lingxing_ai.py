"""领星板块的 AI 出口：复核 / 建议用哪个模型生成，以及板块告警 webhook。

原来写在 lingxing_operate 里，lingxing_automation 生成建议时要回头借用它，而 operate
又要读 automation 的运行记录，两者绕成循环（2026-12-08 解耦整改，见 ADR-0062）。
现在依赖是单向的：automation → lingxing_ai ← operate → automation。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List

import httpx

from app.core import hub_settings as _hs
from app.services import ai_synthesis_service as _ai

logger = logging.getLogger("ivyea.services.lingxing_ai")


async def send_alert(text: str) -> None:
    url = (_hs.get("alert_webhook") or "").strip()
    if not url:
        return
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            await c.post(url, json={"msg_type": "text", "content": {"text": f"[领星操作] {text}"}})
    except Exception:
        logger.debug("c.post 失败（旁路，已忽略）", exc_info=True)


#: 「跟随全局智能体」。复核/分析默认就是它：系统配置里换了智能体，这里跟着换。
GLOBAL = "global"
#: 已经下线的几个槽，老配置里还写着它们（以前的默认值就是）：意思都是「主脑」，现在就是全局智能体
_LEGACY_REVIEWERS = {"assistant": GLOBAL, "deepseek": GLOBAL, "apimart": GLOBAL, "": GLOBAL}


def resolve(provider: str) -> str:
    """配置里的复核人 → 实际用哪家（智能体 id 或 custom:<id>）。"""
    from app.services.agent_backends import registry
    p = _LEGACY_REVIEWERS.get((provider or "").strip(), (provider or "").strip())
    if p == GLOBAL:
        return registry.current_id()
    if p.startswith("custom:"):
        return p
    return registry.normalize(p)


def _custom_models() -> Dict[str, Dict[str, Any]]:
    try:
        arr = json.loads(_hs.get("lingxing_custom_models") or "[]")
        return {str(m.get("id")): m for m in arr if m.get("id")}
    except Exception:
        return {}


def available_providers() -> List[Dict[str, Any]]:
    """可选的复核人（给配置页）：跟随全局 + 本机检测到的各家智能体 + 自定义模型。"""
    from app.services.agent_backends import registry
    current = registry.detect(registry.current_id())
    out = [{"id": GLOBAL, "label": f"跟随全局智能体（现在是 {current.label}）", "kind": "global", "ok": current.ready}]
    for det in registry.detect_all():
        if det.installed:
            out.append({"id": det.id, "label": det.label, "kind": "agent", "ok": det.ready})
    for cid, m in _custom_models().items():
        out.append({"id": f"custom:{cid}", "label": m.get("label") or cid, "kind": "custom",
                    "ok": bool(m.get("base_url") and m.get("model"))})
    return out


async def _review_generate(provider: str, prompt: str) -> str:
    """复核提示词交给对应的复核人：某家智能体（走注册表）/ 自定义模型。"""
    p = resolve(provider)
    if p.startswith("custom:"):
        m = _custom_models().get(p.split(":", 1)[1])
        if not m:
            raise RuntimeError(f"未找到自定义模型 {p}")
        return await _ai.generate_openai_compat(m.get("base_url"), m.get("api_key"), m.get("model"), prompt)
    return await _ai.generate_text_provider(p, prompt)
