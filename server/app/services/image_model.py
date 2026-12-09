"""生图模型：只有一套账号（接口地址 + 密钥 + 模型名），任务台作图、图片翻译、Listing 出图全用它。

以前有一个「默认 Apimart」和一个「自定义接口」两层，三处消费方对「填了自定义就用它」的理解还不一样：
Listing 出图写死走 Apimart、写死 gpt-image-2，填了自定义接口对它毫无作用。
"""
from __future__ import annotations

import base64
import re
import secrets
from pathlib import Path
from typing import Any, Dict


from app.core.errors import ServiceError
from app.core import hub_settings as _hs
from app.core.config import settings

_SYNC = re.compile(r"^sync-[0-9a-f]{24}$")


def cfg() -> Dict[str, str]:
    c = _hs.load()
    return {"model": str(c.get("image_model") or "").strip() or "gpt-image-2",
            "api_key": str(c.get("image_api_key") or "").strip(),
            "base_url": str(c.get("image_base_url") or "").strip().rstrip("/")}


def ready() -> bool:
    c = cfg()
    return bool(c["api_key"] and c["base_url"])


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
