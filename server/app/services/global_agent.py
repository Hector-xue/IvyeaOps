"""系统配置 → 智能体：给路由用的业务入口（列出本机智能体、切全局、接共享层、实测一次、选模型）。

具体每家怎么调在 agent_backends，共享层怎么接在 shared_layer；这里只把它们拼成界面要的样子，
路由层只做参数校验和 HTTP 映射。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
import zlib
from typing import Any, Optional

from app.core.errors import ServiceError
from app.services.agent_backends import registry, vision_router
from app.services.agent_backends.protocol import AgentError, TextRequest, VisionRequest

logger = logging.getLogger("ivyea.services.global_agent")


def overview(*, fresh: bool = False) -> dict[str, Any]:
    from app.services.agent_backends.settings import models
    from app.services.shared_layer import connect
    current = registry.current_id()
    chosen_models = models()
    items = []
    for det in registry.detect_all(fresh=fresh):
        row = det.to_dict()
        row["selected"] = det.id == current
        row["model_override"] = chosen_models.get(det.id, "")
        row["shared_layer"] = connect.is_connected_quick(det.id) if det.installed else False
        items.append(row)
    return {"current": current, "items": items, "vision": vision_router.describe()}


def shared_status(agent_id: str) -> dict[str, Any]:
    from app.services.shared_layer import connect
    return connect.status(_known(agent_id))


def select(agent_id: str) -> dict[str, Any]:
    """换全局智能体；共享层不是它自己一部分的，顺手接入一次（失败不挡选择，原因照实带回去）。"""
    from app.services.shared_layer import connect
    key = _known(agent_id)
    try:
        result = registry.select(key)
    except AgentError as exc:
        raise ServiceError(400, str(exc)) from exc
    shared: Optional[dict[str, Any]] = None
    if not registry.get(key).capabilities().builtin_shared:
        try:
            shared = connect.connect(key)
        except Exception as exc:  # noqa: BLE001 —— 那家命令行的原话正是要给用户看的
            logger.warning("切到 %s 时接入共享层失败", key, exc_info=True)
            shared = {"connected": False, "error": str(exc)[:300]}
    result["shared_layer"] = shared
    result["overview"] = overview()
    return result


def connect_shared(agent_id: str) -> dict[str, Any]:
    from app.services.shared_layer import connect
    key = _known(agent_id)
    try:
        return connect.connect(key)
    except Exception as exc:  # noqa: BLE001 —— 各家命令行的原话正是要给用户看的
        raise ServiceError(400, f"接入共享层失败：{str(exc)[:300]}") from exc


def disconnect_shared(agent_id: str) -> dict[str, Any]:
    from app.services.shared_layer import connect
    key = _known(agent_id)
    try:
        return connect.disconnect(key)
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(400, f"断开失败：{str(exc)[:300]}") from exc


def set_model(agent_id: str, model: str) -> dict[str, Any]:
    from app.core import hub_settings
    from app.services.agent_backends.settings import models
    key = _known(agent_id)
    backend = registry.get(key)
    if not backend.capabilities().model_override:
        raise ServiceError(400, f"{backend.label} 的模型不在这里设置（到 系统配置 → AI 模型 改）")
    data = models()
    model = (model or "").strip()
    if model:
        data[key] = model
    else:
        data.pop(key, None)
    hub_settings.save({"agent_models": json.dumps(data, ensure_ascii=False) if data else ""})
    registry.invalidate()
    return {"agent": key, "model": model}


async def probe(agent_id: str, *, vision: bool = False) -> dict[str, Any]:
    """真让它答一句（看图就给它一张纯红小图问颜色）：探测说「装了、登录了」不等于真能用。"""
    key = _known(agent_id)
    backend = registry.get(key)
    out: dict[str, Any] = {"agent": key, "label": backend.label}
    t0 = time.monotonic()
    try:
        parts = [c async for c in backend.generate(
            TextRequest(prompt="只回复两个字：可用", retrieval=False, timeout=180))]
        out["text"] = {"ok": bool("".join(parts).strip()), "reply": "".join(parts).strip()[:200],
                       "seconds": round(time.monotonic() - t0, 1)}
    except AgentError as exc:
        out["text"] = {"ok": False, "error": str(exc), "kind": exc.kind, "seconds": round(time.monotonic() - t0, 1)}
    if vision:
        out["vision"] = await _probe_vision(backend)
    return out


async def _probe_vision(backend) -> dict[str, Any]:
    if not backend.capabilities().vision:
        return {"ok": False, "skipped": True, "error": f"{backend.label} 不能看图，看图会走：{vision_router.route().label}"}
    t0 = time.monotonic()
    try:
        parts = [c async for c in backend.see(VisionRequest(
            prompt="这张图是什么颜色？只回答颜色。", images=[_red_png()], timeout=180))]
        reply = "".join(parts).strip()
        return {"ok": "红" in reply or "red" in reply.lower(), "reply": reply[:200],
                "seconds": round(time.monotonic() - t0, 1)}
    except AgentError as exc:
        return {"ok": False, "error": str(exc), "kind": exc.kind, "seconds": round(time.monotonic() - t0, 1)}


def _red_png(size: int = 16) -> str:
    """纯红 PNG 的 data URI（不依赖图像库）。"""
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * size for _ in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _known(agent_id: str) -> str:
    key = registry.normalize(agent_id)
    if key not in registry.ids():
        raise ServiceError(404, f"不认识的智能体：{agent_id}")
    return key


async def overview_async(*, fresh: bool = False) -> dict[str, Any]:
    """探测要跑好几次 --version，放线程里，不卡事件循环。"""
    return await asyncio.to_thread(lambda: overview(fresh=fresh))
