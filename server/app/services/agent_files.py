"""多 agent 中心的简易文件管理（/api/agent-files）：列目录、读写文本、上传下载、建目录、改名、删除。

原来整段写在 routers/agent_hub.py 里，「禁止碰系统目录」的同一段判断复制了九遍；
现在收成 ``_guard`` 一处（2026-12-08 解耦整改，见 ADR-0062）。2026-12-09 起系统目录名单按平台分三套
（Windows / macOS 原来拦不住），见 app/core/system_paths。
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from app.core import companion_storage, system_paths
from app.core.errors import ServiceError

# 不许经这个接口读写的系统目录（内核接口、系统本体、全机配置 —— 挪走 /etc/passwd 是这张表要防的那类事故）。
# 名单按平台分三套，见 app/core/system_paths；程序自己的目录（安装根、数据目录）不算。
def _allowed_roots() -> tuple[str, ...]:
    from app.core.config import _ROOT, settings
    return (str(_ROOT), str(settings.data_dir))


MAX_EDIT_BYTES = 1024 * 1024  # 1MB — files larger than this aren't editable inline


def _guard(p: Path) -> Path:
    if companion_storage.private(p):
        raise ServiceError(403, "通知授权文件不可访问")
    if system_paths.system_dir_hit(str(p), allow=_allowed_roots()):
        raise ServiceError(403, "禁止访问系统目录")
    return p


def _plain_name(name: str, what: str) -> None:
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise ServiceError(400, f"非法{what}")


def list_dir(path: str) -> dict[str, Any]:
    target = _guard(Path(path).resolve())
    if not target.is_dir():
        raise ServiceError(404, "目录不存在")
    items = []
    try:
        for entry in sorted(target.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
            try:
                if companion_storage.reserved(entry.name):
                    continue
                st = entry.stat()
                items.append({
                    "name": entry.name,
                    "is_dir": entry.is_dir(),
                    "size": st.st_size if not entry.is_dir() else None,
                    "mtime": st.st_mtime,
                })
            except (PermissionError, OSError):
                continue
    except PermissionError:
        raise ServiceError(403, "无权限读取目录")
    return {"path": str(target), "items": items}


def download_path(path: str) -> Path:
    """要下载的文件（校验过）。"""
    target = _guard(Path(path).resolve())
    if not target.is_file():
        raise ServiceError(404, "文件不存在")
    return target


def save_upload(dest: str, filename: str | None, content: bytes) -> dict[str, Any]:
    """Defaults to ~/saved-images when no dest given."""
    if not dest:
        target_dir = Path.home() / "saved-images"
        target_dir.mkdir(parents=True, exist_ok=True)
    else:
        target_dir = Path(dest).resolve()
    _guard(target_dir)
    if not target_dir.is_dir():
        raise ServiceError(404, "目标目录不存在")
    target_file = target_dir / (Path(filename).name if filename else "upload")
    _guard(target_file.resolve())
    target_file.write_bytes(content)
    return {"ok": True, "path": str(target_file), "size": len(content)}


def delete(path: str) -> dict[str, Any]:
    """Delete a file or directory (recursive)."""
    target = _guard(Path(path).resolve())
    if not target.exists():
        raise ServiceError(404, "文件不存在")
    if target.is_dir():
        shutil.rmtree(str(target))
    else:
        target.unlink()
    return {"ok": True}


def mkdir(path: str, name: str) -> dict[str, Any]:
    """Create ``path/name``. Refuses system prefixes, ../ trickery and existing entries."""
    _plain_name(name, "目录名")
    parent = _guard(Path(path).resolve())
    if not parent.is_dir():
        raise ServiceError(404, "父目录不存在")
    target = (parent / name).resolve()
    # Re-check resolved path to defeat ../ trickery.
    if not str(target).startswith(str(parent)):
        raise ServiceError(400, "路径越界")
    _guard(target)
    if target.exists():
        raise ServiceError(409, "同名条目已存在")
    target.mkdir(parents=False)
    return {"ok": True, "path": str(target)}


def rename(path: str, new_name: str) -> dict[str, Any]:
    """Rename within the parent directory; cross-directory moves are not allowed here."""
    _plain_name(new_name, "文件名")
    source = _guard(Path(path).resolve())
    if not source.exists():
        raise ServiceError(404, "源文件不存在")
    target = (source.parent / new_name).resolve()
    if not str(target).startswith(str(source.parent)):
        raise ServiceError(400, "路径越界")
    _guard(target)
    if target.exists():
        raise ServiceError(409, "同名条目已存在")
    source.rename(target)
    return {"ok": True, "path": str(target)}


def read_text(path: str) -> dict[str, Any]:
    """Text content for the inline editor; binary / oversized files return a flag instead."""
    target = _guard(Path(path).resolve())
    if not target.is_file():
        raise ServiceError(404, "文件不存在")
    size = target.stat().st_size
    if size > MAX_EDIT_BYTES:
        return {"path": str(target), "content": "", "size": size, "too_large": True}
    raw = target.read_bytes()
    if b"\x00" in raw[:8192]:
        return {"path": str(target), "content": "", "size": size, "binary": True}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"path": str(target), "content": "", "size": size, "binary": True}
    return {"path": str(target), "content": text, "size": size}


def write_text(path: str, content: str) -> dict[str, Any]:
    target = _guard(Path(path).resolve())
    if target.is_dir():
        raise ServiceError(400, "目标是目录")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(target), "size": len(content.encode("utf-8"))}
