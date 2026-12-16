"""「看图模型」槽直连：全局 Agent 自己看不了图（Hermes），且没交给 IvyeaAgent 代看时用。

配置项在 系统配置 → 更多设置 → 看图模型（hub_settings 的 vision_*），OpenAI 兼容的
``/chat/completions``，图片按 ``image_url`` 块传 data URI（硅基流动 Qwen-VL、DashScope、
智谱 GLM-4V、OpenRouter 都认这个格式）。
"""
from __future__ import annotations

import json
import logging
from typing import AsyncIterator, Optional

import httpx

from .media import MAX_IMAGES
from .protocol import AgentError

logger = logging.getLogger("ivyea.services.agent_backends.vision_slot")


def config() -> Optional[dict]:
    """{model, api_key, base_url}；没配齐返回 None。"""
    from app.core import hub_settings
    from app.services.model_endpoints import PROVIDER_BASE
    model = str(hub_settings.get("vision_model") or "").strip()
    key = str(hub_settings.get("vision_api_key") or "").strip()
    provider = str(hub_settings.get("vision_provider") or "").strip().lower()
    base = str(hub_settings.get("vision_base_url") or "").strip() or PROVIDER_BASE.get(provider, "")
    if not (model and key and base):
        return None
    return {"model": model, "api_key": key, "base_url": base.rstrip("/")}


async def see(prompt: str, images: list[str], *, timeout: float = 180.0) -> AsyncIterator[str]:
    cfg = config()
    if cfg is None:
        raise AgentError("vision", "没配看图模型", kind="unavailable")
    content = [{"type": "image_url", "image_url": {"url": u}} for u in images[:MAX_IMAGES]
               if str(u).startswith("data:image/")]
    if not content:
        raise AgentError("vision", "没有可识别的图片（只收 data:image/...;base64 格式）")
    payload = {"model": cfg["model"], "stream": True, "max_tokens": 4096,
               "messages": [{"role": "user", "content": [*content, {"type": "text", "text": prompt}]}]}
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=20)) as client:
            async with client.stream("POST", f"{cfg['base_url']}/chat/completions", json=payload,
                                     headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:300]
                    raise AgentError("vision", f"看图模型 {cfg['model']} 返回 HTTP {resp.status_code}：{body}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        continue
                    choices = event.get("choices") or []
                    text = ((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                    if text:
                        yield text
    except httpx.HTTPError as exc:
        raise AgentError("vision", f"连不上看图模型接口 {cfg['base_url']}：{type(exc).__name__}") from exc
