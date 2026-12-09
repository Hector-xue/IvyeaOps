"""图片在各家之间的搬运：data URI ↔ 字节 ↔ 临时文件。

codex 只认 ``-i 文件路径``，Antigravity 要自己去读文件，Claude 要 base64 块 —— 入口统一收
data URI（ops 里所有看图调用方本来就是这个格式），各家按需转换。
"""
from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Optional

DATA_URI = re.compile(r"^data:(image/[\w.+-]+);base64,(.+)$", re.DOTALL)
#: 一次最多几张：各家上下文都有限，ops 里的调用方本来就按 4 张一批
MAX_IMAGES = 4


def decode(uri: str) -> Optional[tuple[str, bytes]]:
    """data URI → (扩展名, 字节)；不是图片 data URI 返回 None。"""
    m = DATA_URI.match(str(uri or ""))
    if not m:
        return None
    ext = m.group(1).split("/", 1)[1].split("+", 1)[0].replace("jpeg", "jpg")
    try:
        return ext, base64.b64decode(m.group(2), validate=False)
    except (ValueError, TypeError):
        return None


def write_all(images: list[str], directory: str) -> list[str]:
    """把图写进目录，返回文件路径（按原顺序，解不开的跳过）。"""
    paths: list[str] = []
    for i, uri in enumerate(images[:MAX_IMAGES], start=1):
        decoded = decode(uri)
        if not decoded:
            continue
        ext, raw = decoded
        p = Path(directory) / f"image-{i}.{ext}"
        p.write_bytes(raw)
        paths.append(str(p))
    return paths
