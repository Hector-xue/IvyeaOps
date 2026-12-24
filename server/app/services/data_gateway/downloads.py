"""只提供部署者放入专用目录并登记摘要的两份静态文件。没有目录浏览和在线上传。"""

from __future__ import annotations

import hashlib
import re

from app.core.config import settings
from app.core.errors import ServiceError

_FILES = {
    "guide": ("Ivyea-Warehouse-Guide.pdf", "application/pdf", b"%PDF-"),
    "windows": ("Ivyea-Windows-Local.zip", "application/zip", b"PK\x03\x04"),
}
_LIMIT = 64 * 1024 * 1024


def _directory():
    return settings.data_dir / "warehouse-downloads"


def available():
    folder = _directory()
    manifest = folder / "SHA256SUMS.txt"
    out = {}
    try:
        if folder.is_symlink() or manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 4096:
            return {}
        rows = manifest.read_text(encoding="utf-8").splitlines()
        for kind, (name, _, _) in _FILES.items():
            path = folder / name
            hashes = [line[:64] for line in rows if re.fullmatch(r"[0-9a-f]{64}  " + re.escape(name), line)]
            if len(hashes) != 1 or path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            if 0 < size <= _LIMIT:
                out[kind] = {"bytes": size, "sha256": hashes[0]}
    except (OSError, ValueError):
        return {}
    return out


def read(kind):
    info = available().get(kind)
    if not info:
        raise ServiceError(404, "此服务器未提供对应文件，请联系部署人员")
    name, media, magic = _FILES[kind]
    try:
        with (_directory() / name).open("rb") as file:
            content = file.read(_LIMIT + 1)
    except OSError:
        raise ServiceError(404, "文件暂时无法读取") from None
    if (len(content) != info["bytes"] or not content.startswith(magic)
            or hashlib.sha256(content).hexdigest() != info["sha256"]):
        raise ServiceError(409, "下载文件与服务器清单不符，请联系部署人员核对后更新")
    return name, media, content
