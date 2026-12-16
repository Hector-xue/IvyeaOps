"""网页快照：智能体结果里给的网址，服务端用无头 Chrome 打开、截一张整屏图 + 取标题，在产物预览里看（ADR-0081）。

为什么在服务端截：页面在用户手机 / 电脑上不一定打得开（墙、登录、跨域），也看不到「智能体当时看到的样子」。

安全（这是服务器替用户去访问一个网址 = SSRF 面）：
* 只许 http / https；
* 非管理员：目标域名解析出来的每个地址都必须是公网地址；先用 httpx 逐跳跟一遍重定向，任何一跳落到
  内网 / 回环 / 链路本地就拒；Chrome 再用 ``--host-resolver-rules`` 把这个域名钉死在查过的地址上（防 DNS 重绑定）。
  页面里用脚本跳到内网这种残余风险挡不住 —— 所以只给登录用户、只回一张图，不回页面内容；
* 管理员可以截内网地址（看自己机器上起的服务），这是有意的。
* 每次一个临时 user-data-dir，用完删（本机磁盘吃紧过：Chrome scoped_dir 泄漏把盘写满）。
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

WIDTH, HEIGHT = 1280, 2000
TIMEOUT_S = 40
CACHE_S = 600
MAX_REDIRECTS = 6


class SnapshotError(RuntimeError):
    """给用户看的一句话。"""


def _cache_dir() -> Path:
    from app.core.config import settings

    p = Path(settings.data_dir) / "uploads" / "web-snapshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def check_url(url: str) -> tuple[str, str]:
    """(规范化的网址, 主机名)。不是 http(s) 抛 SnapshotError。纯函数。"""
    u = (url or "").strip()
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise SnapshotError("只能截 http / https 网址")
    return u, p.hostname


def is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved
                or a.is_unspecified or (a.version == 6 and a.ipv4_mapped and not is_public(str(a.ipv4_mapped))))


def resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SnapshotError(f"解析不了这个域名：{host}") from exc
    return sorted({i[4][0] for i in infos})


def _require_public(host: str) -> list[str]:
    ips = resolve(host)
    bad = [ip for ip in ips if not is_public(ip)]
    if bad:
        raise SnapshotError(f"{host} 指向内网地址，只有管理员能截")
    return ips


async def _preflight(url: str) -> None:
    """逐跳跟重定向，每一跳都要是公网（非管理员）。"""
    import httpx

    async def hook(request: httpx.Request) -> None:
        if request.url.scheme not in ("http", "https"):
            raise SnapshotError("跳到了不是网页的地址")
        await asyncio.to_thread(_require_public, request.url.host)

    async with httpx.AsyncClient(timeout=15, follow_redirects=True, max_redirects=MAX_REDIRECTS,
                                 event_hooks={"request": [hook]},
                                 headers={"User-Agent": "Mozilla/5.0 (IvyeaOps snapshot)"}) as client:
        try:
            r = await client.get(url)
            await r.aclose()
        except httpx.TooManyRedirects as exc:
            raise SnapshotError("重定向太多了") from exc
        except httpx.HTTPError as exc:
            raise SnapshotError(f"打不开：{type(exc).__name__}") from exc


_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _chrome() -> str:
    from app.services.deliverable import chrome_bin

    b = chrome_bin()
    if not b:
        raise SnapshotError("这台机器上没有 Chrome / Chromium，截不了网页")
    return b


def _shoot(url: str, host: str, ips: list[str], out: Path) -> str:
    binary = _chrome()
    tmp = tempfile.mkdtemp(prefix="ivyea-snap-")
    try:
        base = [binary, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                "--disable-extensions", "--mute-audio", "--no-first-run", f"--user-data-dir={tmp}/profile",
                f"--window-size={WIDTH},{HEIGHT}", "--virtual-time-budget=8000"]
        if ips:
            base.append(f"--host-resolver-rules=MAP {host} {ips[0]}")
        try:
            subprocess.run([*base, f"--screenshot={out}", url], capture_output=True, timeout=TIMEOUT_S)
            dom = subprocess.run([*base, "--dump-dom", url], capture_output=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            raise SnapshotError(f"{TIMEOUT_S} 秒没打开") from exc
        m = _TITLE.search((dom.stdout or b"").decode("utf-8", "replace")[:400_000])
        return re.sub(r"\s+", " ", m.group(1)).strip()[:200] if m else ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def snapshot(url: str, *, allow_private: bool) -> dict[str, Any]:
    """截一张。返回 {id, url, title, at}；图在 :func:`image_path`。同一网址 10 分钟内复用。"""
    url, host = check_url(url)
    sid = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    png = _cache_dir() / f"{sid}.png"
    meta = _cache_dir() / f"{sid}.txt"
    if png.exists() and time.time() - png.stat().st_mtime < CACHE_S and meta.exists():
        return {"id": sid, "url": url, "title": meta.read_text(encoding="utf-8"), "at": png.stat().st_mtime}
    ips: list[str] = []
    if not allow_private:
        ips = await asyncio.to_thread(_require_public, host)
        await _preflight(url)
    title = await asyncio.to_thread(_shoot, url, host, ips, png)
    if not png.exists() or png.stat().st_size == 0:
        raise SnapshotError("Chrome 没截出图（页面可能打不开）")
    meta.write_text(title, encoding="utf-8")
    _sweep()
    return {"id": sid, "url": url, "title": title, "at": time.time()}


def image_path(sid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{20}", sid or ""):
        raise SnapshotError("快照编号不对")
    p = _cache_dir() / f"{sid}.png"
    if not p.exists():
        raise SnapshotError("快照过期了，重新截一次")
    return p


def _sweep(keep_s: float = 86400) -> None:
    cut = time.time() - keep_s
    for p in _cache_dir().iterdir():
        try:
            if p.stat().st_mtime < cut:
                p.unlink()
        except OSError:
            continue
