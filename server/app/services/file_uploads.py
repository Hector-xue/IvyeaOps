"""Private, byte-preserving uploads. Never extract archives or use a supplied path."""
from __future__ import annotations

import errno
import hashlib
import logging
import re
import secrets
import tempfile
from pathlib import Path
from typing import BinaryIO

from app.core.config import settings
from app.core.errors import ServiceError

MAX_BYTES = 300 * 1024 * 1024
_CHUNK = 1024 * 1024
_ROOT = Path.home() / ".ivyea-uploads"
_HANDLE = re.compile(r"u-[a-z0-9_]{8,64}(?:\.[a-z0-9]{1,12})?")
logger = logging.getLogger(__name__)


def display_name(name: str | None) -> str:
    leaf = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    leaf = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", leaf).strip(" .")
    return (leaf if len(leaf) <= 200 else leaf[:174] + "…" + leaf[-25:]) or "upload"


def folder(uid: object) -> Path:
    if uid is None or uid == "":
        raise ServiceError(403, "无法核实上传账号")
    scope = f"{settings.data_dir.resolve()}\0{uid}"
    return _ROOT / hashlib.sha256(scope.encode()).hexdigest()[:24]


def original(uid: object, handle: str) -> Path:
    directory = folder(uid)
    file = directory / handle
    if (not _HANDLE.fullmatch(handle) or _ROOT.is_symlink() or directory.is_symlink()
            or file.is_symlink() or not file.is_file()):
        raise ServiceError(404, "附件不存在或无权读取")
    return file


def store(stream: BinaryIO, filename: str | None, directory: Path, *,
          size: int | None = None, terminal: bool = False) -> dict:
    """Bound memory even for spooled uploads. Publish the path only after close."""
    if size is not None and size > MAX_BYTES:
        raise ServiceError(413, "单个文件最大 300 MB")
    name = display_name(filename)
    ext = Path(name).suffix.lower()
    suffix = ext if re.fullmatch(r"\.[a-z0-9]{1,12}", ext) else ""
    written = 0
    path = None
    try:
        if directory.is_symlink() or (not terminal and directory.parent.is_symlink()):
            raise ServiceError(403, "上传目录不可用")
        if not terminal:
            directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Exclusive creation and owner-only permissions, including simultaneous uploads.
        with tempfile.NamedTemporaryFile(dir=directory, suffix=suffix, delete=False,
                                         prefix=("t-" if terminal else "u-") + secrets.token_hex(10)) as dest:
            path = Path(dest.name)
            while chunk := stream.read(_CHUNK):
                written += len(chunk)
                if written > MAX_BYTES:
                    raise ServiceError(413, "单个文件最大 300 MB")
                dest.write(chunk)
            if size is not None and written != size:
                raise ServiceError(400, "上传不完整，请重新选择文件")
        return {"ok": True, "name": name, "size": written, "path": str(path)}
    except BaseException as exc:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.exception("无法清理本次未完成的上传")
        if isinstance(exc, OSError):
            if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
                raise ServiceError(507, "服务器存储空间不足，文件未保存") from exc
            raise ServiceError(500, "服务器无法保存文件，请检查上传目录的写入权限") from exc
        raise
