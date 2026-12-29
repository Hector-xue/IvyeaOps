"""统一选择内置生图或独立图片 API。每个任务只用选中的来源。"""
from __future__ import annotations

import asyncio
import base64
from contextvars import ContextVar
from functools import wraps
import io
import re
import secrets
from pathlib import Path
from typing import Any, Dict

from app.core.errors import ServiceError
from app.core import hub_settings as _hs
from app.core.config import settings
from app.services.agent_backends import registry
from app.services.agent_backends.protocol import AgentError, ImageGenerator

_SYNC = re.compile(r"^sync-[0-9a-f]{24}$")


def cfg() -> Dict[str, str]:
    c = _hs.load()
    return {"model": str(c.get("image_model") or "").strip() or "gpt-image-2",
            "api_key": str(c.get("image_api_key") or "").strip(),
            "base_url": str(c.get("image_base_url") or "").strip().rstrip("/")}


def source() -> str:
    choice = _hs.image_source(_hs.load())
    if choice not in ("agent", "api"):
        raise ServiceError(400, "作图来源无效，请在系统配置重新选择")
    return choice


def check_expected(expected: str):
    if expected and expected != source():
        raise ServiceError(409, "作图来源已变更，请刷新后重新确认")


def _problem(agent) -> str:
    if not agent.capabilities().image_generation or not isinstance(agent, ImageGenerator):
        return f"{agent.label} 暂不支持内置生图，请更换全局智能体或在生图模型中选择图片 API"
    try:
        return agent.image_problem()
    except AgentError as exc:
        return str(exc)


def status() -> dict:
    selected = source()
    agent = registry.current()
    problem = _problem(agent)
    c = cfg()
    api_ready = bool(c["api_key"] and c["base_url"])
    return {"image_source": selected, "image_ready": not problem if selected == "agent" else api_ready,
            "agent_label": agent.label, "agent_problem": problem,
            "agent_supported": bool(agent.capabilities().image_generation and isinstance(agent, ImageGenerator)), "api_ready": api_ready,
            "image_label": f"{agent.label} 内置生图" if selected == "agent" else "独立图片 API"}


def ready() -> bool:
    if source() == "agent":
        return not _problem(registry.current())
    c = cfg()
    return bool(c["api_key"] and c["base_url"])


_PIN = ContextVar("image_route", default=None)


def _choice():
    return source(), registry.current_id()


def fixed_source(fn):
    """套图、质检重画、翻译批次期间切换来源，只能停止，不能换计费方式。"""
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        token = _PIN.set(_PIN.get() or _choice())
        try:
            return await fn(*args, **kwargs)
        finally:
            _PIN.reset(token)
    return wrapped


def generator() -> ImageGenerator | None:
    selected = _choice()
    if _PIN.get() and selected != _PIN.get():
        raise ServiceError(409, "作图来源已变更，已停止后续出图")
    if selected[0] == "api":
        return None
    agent = registry.get(selected[1])
    problem = _problem(agent)
    if problem:
        raise ServiceError(409, problem)
    return agent


def _validate(raw: bytes) -> bytes:
    from PIL import Image
    try:
        if not raw or len(raw) > 12 * 1024 * 1024:
            raise ValueError
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in {"JPEG", "PNG", "WEBP"} or im.width * im.height > 40_000_000:
                raise ValueError
            im.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ServiceError(422, "图片无效或过大，请使用 12 MB 以内的 PNG、JPEG 或 WebP") from exc
    return raw


async def draw(agent: ImageGenerator, prompt: str, size: str, refs: list[bytes]) -> bytes:
    if len(refs) > 4:
        raise ServiceError(422, "一次最多传 4 张参考图")
    if not re.fullmatch(r"(?:[0-9]{2,5}x[0-9]{2,5}|auto)", size):
        raise ServiceError(422, "请填写图片尺寸，例如 1024x1024")
    images = [_validate(raw) for raw in refs]
    try:
        raw = await agent.generate_image(prompt, size, images)
    except AgentError as exc:
        raise ServiceError(429 if exc.kind == "limit" else 502, str(exc)) from exc
    return await asyncio.to_thread(_validate, raw)


def require() -> Dict[str, str]:
    c = cfg()
    if not c["base_url"] or not c["api_key"]:
        raise ServiceError(400, "还没配生图模型：到 系统配置 → 生图模型 填接口地址和密钥")
    return c


def headers(c: Dict[str, str]) -> Dict[str, str]:
    return {"Authorization": f"Bearer {c['api_key']}", "Content-Type": "application/json"}


def _dir() -> Path:
    p = settings.data_dir / "image_sync"
    p.mkdir(parents=True, exist_ok=True)
    return p


def task_of(payload: Any) -> str:
    """提交成功后的任务号。同步返回图片的平台没有任务号，就地存下来，给一个本地的号。

    这样上层只有一种流程：提交 → 等 → 取图，不用为两种平台各写一遍。
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    first = data[0] if isinstance(data, list) and data else data if isinstance(data, dict) else {}
    first = first if isinstance(first, dict) else {}
    tid = first.get("task_id") or first.get("id") or (payload.get("task_id") if isinstance(payload, dict) else "")
    if tid:
        return str(tid)
    b64, url = first.get("b64_json"), first.get("url")
    if isinstance(url, list):
        url = url[0] if url else ""
    if not b64 and not url:
        return ""
    sid = "sync-" + secrets.token_hex(12)
    if b64:
        (_dir() / f"{sid}.bin").write_bytes(base64.b64decode(str(b64).split(",")[-1]))
    else:
        (_dir() / f"{sid}.url").write_text(str(url), encoding="utf-8")
    for old in sorted(_dir().iterdir(), key=lambda f: f.stat().st_mtime)[:-80]:
        old.unlink(missing_ok=True)
    return sid


def sync_result(task_id: str) -> tuple[bytes, str] | None:
    """本地任务号 → (图片字节, 图片地址)，二者有一个。不是本地的返回 None。"""
    if not _SYNC.match(task_id or ""):
        return None
    b, u = _dir() / f"{task_id}.bin", _dir() / f"{task_id}.url"
    if b.exists():
        return b.read_bytes(), ""
    if u.exists():
        return b"", u.read_text("utf-8")
    raise ServiceError(404, "这次生成的图片已经清理了，重新生成一次")
