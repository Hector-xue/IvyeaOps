"""已复核的项目成图。公开取图和桌面下载分开授权，内容变了立即失效。"""
from __future__ import annotations

import hashlib
import io
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from PIL import Image

from app.core.errors import ServiceError
from . import ledger


def origin():
    url = os.environ.get("IVYEA_OPS_PUBLIC_URL", "").rstrip("/")
    parts = urlsplit(url)
    if (parts.scheme == "https" and parts.hostname and not parts.username and not parts.query
            and not parts.fragment and not parts.path):
        return url
    return ""


def _read(pid, source):
    from app.services.listing import common
    from app.services.image_translate import WORKSPACE_DIR
    prefix = f"/api/listing/images/{pid}/"
    roots = {prefix: common.IMAGES_DIR / pid, "/api/image-translate/images/": WORKSPACE_DIR}
    for start, root in roots.items():
        if not source.startswith(start):
            continue
        name = source[len(start):]
        if (not re.fullmatch(r"[\w.-]+\.(?:png|jpe?g|webp)", name, re.I)
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", pid)):
            break
        path = root / name
        if root.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size > 15_000_000:
            break
        data = path.read_bytes()
        try:
            with Image.open(io.BytesIO(data)) as img:
                if img.format not in {"JPEG", "PNG", "WEBP"} or img.width * img.height > 40_000_000:
                    break
                media = Image.MIME[img.format]
                img.verify()
            return data, media
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            break
    raise ServiceError(422, "无法读取项目成图，请检查文件、格式与大小")


def issue(pid, item, *, public, main=False):
    if not (item.get("human_reviewed") and (item.get("render_qa") or {}).get("ready")):
        raise ServiceError(422, "请在套图步骤完成成图质检和人工核对")
    source = str(item.get("final_url") or "").split("?")[0]
    data, _ = _read(pid, source)
    if main:
        # Review the exact bytes about to be bound to this receipt. Older reviews
        # and the order of selections can differ from the current storyboard.
        from app.services.listing_image_compositor import technical_quality
        qa = technical_quality(data, str(item.get("size") or "1600x1600"), white_main=True)
        if not qa["ready"]:
            raise ServiceError(422, "主图质检失败，" + "，".join(i["message"] for i in qa["issues"]))
    key = secrets.token_urlsafe(32)
    owner = ("public:" if public else "desk:") + pid
    with ledger.db(True) as c:
        c.execute("INSERT INTO assets VALUES (?,?,?,?,?)",
                  (ledger.digest(key), source, hashlib.sha256(data).hexdigest(), time.time() + 86400, owner))
    return key


def load(key, *, public):
    with ledger.db() as c:
        row = c.execute("SELECT * FROM assets WHERE digest=? AND expires>?", (ledger.digest(key), time.time())).fetchone()
    if not row or not row["owner"].startswith("public:" if public else "desk:"):
        raise ServiceError(404, "取图链接不存在或已过期")
    from app.services.listing.common import project_row
    pid = row["owner"].split(":", 1)[1]
    if not project_row(pid, "id"):
        raise ServiceError(404)
    data, media = _read(pid, row["source"])
    if hashlib.sha256(data).hexdigest() != row["sha"]:
        raise ServiceError(410, "成图已变更，请重新预览")
    return data, media
