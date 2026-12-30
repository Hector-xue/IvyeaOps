"""系统配置 → 智能体：给路由用的业务入口（列出本机智能体、切全局、接共享层、实测一次、选模型）。

具体每家怎么调在 agent_backends，共享层怎么接在 shared_layer；这里只把它们拼成界面要的样子，
路由层只做参数校验和 HTTP 映射。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import struct
import time
import zlib
from typing import Any, Optional

from app.core.errors import ServiceError
from app.services.agent_backends import registry, tuning, vision_router
from app.services.agent_backends.protocol import AgentError, Detection, TextRequest, VisionRequest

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


def model_of(det: Detection) -> str:
    """这一家实际用的模型：在 ops 里单独指定过的优先，否则是探测到的它自己的默认；都没有返回空。"""
    from app.services.agent_backends.settings import agent_model
    return agent_model(det.id) or det.model


def model_chip(det: Detection) -> str:
    """任务台模型位上的字：模型名（和 IvyeaAgent 那枚一样只写模型，手机上才放得下），没有就写这家的名字。
    任务台简报、外部会话开跑事件都用这一个，免得发消息前后显示得不一样。"""
    return model_of(det) or det.label


def model_display(det: Detection) -> str:
    """完整的「谁 · 用什么模型」（悬停提示、悬浮球头部这种放得下的地方）。"""
    model = model_of(det)
    return f"{det.label} · {model}" if model else det.label


def console_brief(session_id: str = "", model: str = "", *, principal: str = "") -> dict[str, Any]:
    """任务台模型位：这条会话（没给 = 新开的任务）由谁跑、显示成什么、能不能逐轮选模型。

    会话在哪家就由哪家接着聊（见 console_bridge.turns.handles）：外部会话看它记下的那家，原生会话看
    说任务台原生协议的那家，新开的看全局智能体。

    per_turn_model 沿用原生主脑选择器语义。外部引擎可选的模型和推理档位由 tuning 给出。
    """
    from app.services.console_bridge import store
    agent_id = registry.current_id()
    row = None
    if session_id and store.is_external(session_id):
        row = store.session(session_id)
        agent_id = registry.normalize((row or {}).get("agent") or agent_id)
    elif session_id:
        agent_id = next((i for i in registry.ids() if registry.get(i).capabilities().native_console), agent_id)
    det = registry.detect(agent_id)
    backend = registry.get(agent_id)
    caps = backend.capabilities()
    opts = tuning.options(backend, model if caps.native_console else "")
    brief = {"agent": agent_id, "label": det.label, "tuning": opts.public(), "chip": model_chip(det),
             "display": model_display(det), "per_turn_model": bool(caps.native_console), "ready": det.ready,
             "capabilities": caps.to_dict(), "session_hint": det.session_hint or getattr(backend, "session_hint", "")}
    # 只展示适配器在本条会话中回传的原生编号。即使管理员能看别人的历史，也不能拿走其原生编号。
    if row and principal and principal == row["principal"] and caps.native_text_chat:
        from app.services import console_sessions
        native_id = str(row["native_id"] or "")
        if (row["agent"] and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", native_id, re.I)
                and console_sessions.can_access(session_id, principal, is_admin=False)):
            # 续聊使用原生会话已选的模型，不能把新设的全局默认模型当作它的当前值。
            brief.update(native_session_id=native_id, chip=det.label, display=det.label)
            brief["tuning"]["current"] = ""
    return brief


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
        raise ServiceError(400, f"{backend.label} 的模型不在这里设置（在它自己的设置卡里改）")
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
