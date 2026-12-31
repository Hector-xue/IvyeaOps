"""Public update sources. The client never supplies a URL or an unsigned digest."""

from __future__ import annotations

import base64
import http.client
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core import windows_update as desktop

BASE = "https://ivyea.com/updates/ivyeaops/"
FEED = BASE + "latest.json"
API = "https://api.github.com/repos/Hector-xue/IvyeaOps/releases/latest"
GITHUB = "https://github.com/Hector-xue/IvyeaOps/releases/download/"
PUBLIC_KEY = base64.b64decode("xnUnGb/KplnkwZbPKnxu1oj1cJ0zQ7EA+FT95XIpOMU=")
MAX_PACKAGE = 2 * 1024**3
_lock = threading.Lock()
_checked = None
_retry_at = 0


class Unavailable(RuntimeError):
    def __init__(self, code, detail, retry_at=0):
        self.code = code
        self.retry_at = retry_at
        super().__init__(detail)


def download_url(tag, official):
    desktop.number(tag)
    return (BASE if official else GITHUB) + f"{tag}/IvyeaOps-Windows-x64-{tag}.zip"


def _validate(size, digest):
    if (
        type(size) is not int
        or not 0 < size <= MAX_PACKAGE
        or not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        raise ValueError("Windows 包信息不完整")


def signed_manifest(raw: bytes):
    if len(raw) > 2048:
        raise ValueError("清单过大")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"tag", "size", "sha256", "signature"}:
            raise ValueError
        tag, size, digest = data["tag"], data["size"], data["sha256"]
        desktop.number(tag)
        _validate(size, digest)
        message = f"IvyeaOps-Windows-x64\n{tag}\n{size}\n{digest}\n".encode("ascii")
        signature = base64.b64decode(data["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(signature, message)
    except (InvalidSignature, RuntimeError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError("官网签名清单无效") from exc
    return {"tag_name": tag, "source": "ivyea", "size": size, "sha256": digest}


def windows_asset(release):
    tag = release["tag_name"]
    desktop.number(tag)
    if release.get("source") == "ivyea":
        size, digest = release["size"], release["sha256"]
        _validate(size, digest)
        return download_url(tag, True), size, digest
    name = f"IvyeaOps-Windows-x64-{tag}.zip"
    url = download_url(tag, False)
    matches = [a for a in release.get("assets", []) if isinstance(a, dict) and a.get("name") == name]
    if len(matches) != 1 or matches[0].get("browser_download_url") != url:
        raise ValueError("Windows 发行包尚未就绪")
    size, digest = matches[0].get("size"), matches[0].get("digest")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError("无法验证 Windows 发行包")
    _validate(size, digest[7:])
    return url, size, digest[7:]


def _github(raw):
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        raise ValueError("没有可用的稳定版本")
    if not isinstance(data.get("assets"), list):
        raise ValueError("发行包列表无效")
    result = {"tag_name": data["tag_name"], "source": "github", "assets": data["assets"]}
    windows_asset(result)
    return result


def _fetch(url, timeout):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json" if url == API else "application/json",
            "User-Agent": "IvyeaOps-update-check",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError("版本应答过大")
    return raw


def _number(value):
    return int(value) if isinstance(value, str) and re.fullmatch("[0-9]{1,11}", value) else 0


def _limited(error):
    global _retry_at
    headers = {k.lower(): v for k, v in (error.headers or {}).items()}
    if error.code not in (403, 429):
        return False
    delay = _number(headers.get("retry-after"))
    reset = _number(headers.get("x-ratelimit-reset"))
    if error.code == 403 and not delay and headers.get("x-ratelimit-remaining") != "0":
        try:
            if b"rate limit" not in error.read(4096).lower():
                return False
        except (OSError, http.client.HTTPException):
            return False
    now = int(time.time())
    _retry_at = now + delay if delay else reset if reset > now else now + 60
    return True


def _limit_error():
    return Unavailable("rate_limited", "官网更新源暂不可用，GitHub 已限制当前网络的查询次数。", _retry_at)


def _query():
    # Retry a transient failure once. Do not retry an invalid signature or a throttled request.
    for attempt in range(2):
        try:
            return signed_manifest(_fetch(FEED, 2.5))
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code < 500:
                break
        except (ValueError, ssl.SSLError):
            break
        except (OSError, http.client.HTTPException):
            pass
        if not attempt:
            time.sleep(0.15)
    if time.time() < _retry_at:
        raise _limit_error()
    try:
        return _github(_fetch(API, 5))
    except urllib.error.HTTPError as exc:
        with exc:
            if _limited(exc):
                raise _limit_error() from exc
        raise Unavailable("upstream", f"官网暂不可用，GitHub 查询失败（HTTP {exc.code}）。") from exc
    except (ValueError, RuntimeError, KeyError, TypeError, RecursionError) as exc:
        raise Unavailable("metadata", "未取得可验证的正式版信息，请稍后重试。") from exc
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLError):
            raise Unavailable("certificate", "更新源证书验证失败，请核对系统时间和代理设置。") from exc
        if isinstance(reason, TimeoutError):
            raise Unavailable("timeout", "访问更新源超时，请稍后重试。") from exc
        raise Unavailable("connection", "暂时无法连接官网和 GitHub 更新源。") from exc


def lookup(*, download=False, cached_only=False):
    """A button click refreshes metadata. Share concurrent checks and the following transfer."""
    global _checked
    # Two consecutive clicks can share a single clock tick on Windows.
    # Only a result published while waiting for the lock belongs to an overlapping request.
    before = _checked
    with _lock:
        if _checked:
            when, release = _checked
            if _checked is not before or ((download or cached_only) and time.monotonic() - when < 180):
                return release
        if cached_only:
            return None
        _checked = None
        release = _query()
        _checked = time.monotonic(), release
        return release
