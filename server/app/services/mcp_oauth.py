"""MCP 服务器的 OAuth 登录（MCP 授权规范：RFC 9728 → RFC 8414 → RFC 7591 → PKCE）。

为什么要有它
------------
有的 MCP 数据源不发 API key，只能用账号登录授权 —— Helium 10 就是（``https://mcp.helium10.com/mcp``）。
以前自定义数据源只认「把密钥粘进来」，这类源根本接不上。

流程（全部按对方返回的元数据走，不写死任何一家的地址）
------------------------------------------------------
1. 不带令牌调一次端点 → 401，``WWW-Authenticate`` 里的 ``resource_metadata`` 指向受保护资源元数据
   （没有就按 RFC 9728 的默认路径猜 ``/.well-known/oauth-protected-resource<path>``）。
2. 资源元数据的 ``authorization_servers[0]`` → 授权服务器元数据（RFC 8414：先试路径插入式，
   再试拼在后面的老写法，最后 openid-configuration）。
3. 有 ``registration_endpoint`` 就动态注册一个公共客户端（RFC 7591，``token_endpoint_auth_method=none``），
   同一个授权服务器 + 回调地址只注册一次，结果缓存。
4. PKCE S256 + 随机 state 拼出授权地址，前端开新窗口让人登录。
5. 回调拿 code 换令牌，令牌按端点地址加密落盘；之后每次建连自动带上，快过期就用 refresh_token 续。

令牌存哪
--------
``data/mcp_oauth.json``：``{"tokens": {端点: {...}}, "clients": {...}}``，access/refresh token 与
client_secret 逐个用 core/secrets 加密（和其它凭据同一把主密钥）。数据源配置里只记
``auth.mode = "oauth"``，不含任何令牌 —— 编辑、导出配置都不会把令牌带出去。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets as _rand
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlparse, urlunparse

import httpx

logger = logging.getLogger("ivyea.services.mcp_oauth")

_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_PENDING_TTL = 15 * 60
_REFRESH_SKEW = 90          # 离过期不到 90 秒就先续
_SECRET_FIELDS = ("access_token", "refresh_token", "client_secret")
_lock = threading.Lock()
_pending: Dict[str, Dict[str, Any]] = {}


class OAuthError(RuntimeError):
    """消息直接给用户看：写清楚是哪一步坏的。"""


# ── 存储 ────────────────────────────────────────────────────────────────────

def _path():
    from app.core.config import settings
    return settings.data_dir / "mcp_oauth.json"


def _crypt(d: Dict[str, Any], fn) -> Dict[str, Any]:
    out = dict(d)
    for k in _SECRET_FIELDS:
        if isinstance(out.get(k), str) and out[k]:
            out[k] = fn(out[k])
    return out


def _load() -> Dict[str, Any]:
    from app.core import secrets as _secrets
    try:
        raw = json.loads(_path().read_text("utf-8"))
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "tokens": {k: _crypt(v, _secrets.decrypt) for k, v in (raw.get("tokens") or {}).items() if isinstance(v, dict)},
        "clients": {k: _crypt(v, _secrets.decrypt) for k, v in (raw.get("clients") or {}).items() if isinstance(v, dict)},
    }


def _save(data: Dict[str, Any]) -> None:
    from app.core import secrets as _secrets
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    on_disk = {
        "tokens": {k: _crypt(v, _secrets.encrypt) for k, v in data.get("tokens", {}).items()},
        "clients": {k: _crypt(v, _secrets.encrypt) for k, v in data.get("clients", {}).items()},
    }
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(on_disk, ensure_ascii=False, indent=2), "utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(p)


def resource_key(url: str) -> str:
    """令牌按端点存：去掉查询串和末尾斜杠，大小写不敏感的部分统一小写。"""
    u = urlparse(str(url or "").strip())
    return urlunparse((u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/") or "/", "", "", ""))


# ── 发现 ────────────────────────────────────────────────────────────────────

_RM_RE = re.compile(r'resource_metadata="?([^",\s]+)"?', re.I)


def _wellknown(base: str, name: str, *, insert: bool) -> str:
    u = urlparse(base)
    path = u.path.rstrip("/")
    if insert:
        return f"{u.scheme}://{u.netloc}/.well-known/{name}{path}"
    return f"{u.scheme}://{u.netloc}{path}/.well-known/{name}"


async def _get_json(client: httpx.AsyncClient, url: str) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    try:
        body = r.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _https(url: Any, what: str) -> str:
    """对方元数据里给的每个地址都必须是 https：授权地址会在浏览器里打开（javascript: 就是 XSS），
    令牌 / 注册地址会被服务器请求（内网地址就是 SSRF），http 会把授权码明文送出去。"""
    u = str(url or "").strip()
    p = urlparse(u)
    if p.scheme != "https" or not p.netloc:
        raise OAuthError(f"对方给的{what}不是 https 地址（{u[:80] or '空'}），不安全，已停止登录")
    return u


async def _only_https(request: httpx.Request) -> None:
    # 每一跳（含重定向）都查：https 地址 302 到 http://内网 也要拦住
    if request.url.scheme != "https":
        raise OAuthError(f"对方把请求转到了非 https 地址（{str(request.url)[:80]}），已停止登录")


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True, event_hooks={"request": [_only_https]})


async def discover(url: str) -> Dict[str, Any]:
    """端点 → {resource, scopes, as_meta}。不需要 OAuth 的端点抛 OAuthError（消息说清楚）。"""
    async with _http() as client:
        meta_url = ""
        try:
            r = await client.post(url, headers={"Content-Type": "application/json",
                                                "Accept": "application/json, text/event-stream"},
                                  json={"jsonrpc": "2.0", "id": 0, "method": "initialize",
                                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                   "clientInfo": {"name": "IvyeaOps", "version": "1.0"}}})
            m = _RM_RE.search(r.headers.get("www-authenticate", ""))
            if m:
                meta_url = m.group(1)
            elif r.status_code < 400:
                raise OAuthError("这个端点不需要登录，直接点「自动配置」就行")
        except httpx.HTTPError as e:
            raise OAuthError(f"连不上端点：{e}") from e
        candidates = [_https(meta_url, "资源元数据地址")] if meta_url else []
        candidates += [_wellknown(url, "oauth-protected-resource", insert=True),
                       _wellknown(url, "oauth-protected-resource", insert=False)]
        rm = None
        for c in candidates:
            rm = await _get_json(client, c)
            if rm and rm.get("authorization_servers"):
                break
        if not rm or not rm.get("authorization_servers"):
            raise OAuthError("对方没有公布 OAuth 授权信息（找不到受保护资源元数据），这个源只能用密钥接")
        issuer = _https(rm["authorization_servers"][0], "授权服务器地址")
        as_meta = None
        for c in (_wellknown(issuer, "oauth-authorization-server", insert=True),
                  _wellknown(issuer, "oauth-authorization-server", insert=False),
                  _wellknown(issuer, "openid-configuration", insert=True),
                  _wellknown(issuer, "openid-configuration", insert=False)):
            as_meta = await _get_json(client, c)
            if as_meta and as_meta.get("authorization_endpoint") and as_meta.get("token_endpoint"):
                break
            as_meta = None
        if as_meta is None:
            raise OAuthError(f"读不到授权服务器 {issuer} 的元数据")
        _https(as_meta["authorization_endpoint"], "授权页地址")
        _https(as_meta["token_endpoint"], "令牌地址")
        if as_meta.get("registration_endpoint"):
            _https(as_meta["registration_endpoint"], "客户端注册地址")
        methods = as_meta.get("code_challenge_methods_supported")
        if isinstance(methods, list) and methods and "S256" not in methods:
            raise OAuthError("对方的授权服务器不支持 PKCE S256，没法安全登录")
    scopes = rm.get("scopes_supported") or as_meta.get("scopes_supported") or []
    return {"resource": str(rm.get("resource") or url), "issuer": issuer,
            "scopes": [s for s in scopes if isinstance(s, str)], "as": as_meta}


async def _client_for(as_meta: Dict[str, Any], issuer: str, redirect_uri: str) -> Dict[str, Any]:
    key = f"{issuer}|{redirect_uri}"
    with _lock:
        cached = _load()["clients"].get(key)
    if cached and cached.get("client_id"):
        return cached
    reg = as_meta.get("registration_endpoint")
    if not reg:
        raise OAuthError("对方不支持自动注册客户端（没有 registration_endpoint），暂时接不了")
    body = {"client_name": "IvyeaOps", "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"}
    async with _http() as client:
        try:
            r = await client.post(str(reg), json=body)
        except httpx.HTTPError as e:
            raise OAuthError(f"注册客户端失败：{e}") from e
    if r.status_code >= 400:
        raise OAuthError(f"注册客户端被拒（HTTP {r.status_code}）：{r.text[:200]}")
    try:
        got = r.json()
    except ValueError as e:
        raise OAuthError("注册客户端的响应不是 JSON") from e
    if not got.get("client_id"):
        raise OAuthError("注册客户端的响应里没有 client_id")
    client_rec = {"client_id": got["client_id"], "client_secret": got.get("client_secret") or "",
                  "auth_method": got.get("token_endpoint_auth_method") or "none", "registered_at": time.time()}
    with _lock:
        data = _load()
        data["clients"][key] = client_rec
        _save(data)
    return client_rec


def _pkce() -> tuple[str, str]:
    verifier = _rand.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


async def start(url: str, redirect_uri: str, user: str = "") -> Dict[str, Any]:
    """开始一次登录：返回授权地址（前端开新窗口）。"""
    if not str(url or "").startswith("https://"):
        raise OAuthError("OAuth 登录只支持 https 端点")
    info = await discover(url)
    client = await _client_for(info["as"], info["issuer"], redirect_uri)
    verifier, challenge = _pkce()
    state = _rand.token_urlsafe(24)
    q = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri,
         "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
         "resource": info["resource"]}
    if info["scopes"]:
        q["scope"] = " ".join(info["scopes"])
    now = time.time()
    with _lock:
        for k in [k for k, v in _pending.items() if now - v["at"] > _PENDING_TTL]:
            _pending.pop(k, None)
        _pending[state] = {"url": url, "verifier": verifier, "redirect_uri": redirect_uri, "user": user,
                           "client": client, "token_endpoint": info["as"]["token_endpoint"],
                           "resource": info["resource"], "issuer": info["issuer"], "at": now,
                           "revocation_endpoint": info["as"].get("revocation_endpoint") or ""}
    return {"authorize_url": f"{info['as']['authorization_endpoint']}?{urlencode(q)}", "state": state,
            "issuer": info["issuer"]}


async def _token_request(endpoint: str, form: Dict[str, str], client: Dict[str, Any]) -> Dict[str, Any]:
    auth = None
    if client.get("client_secret") and client.get("auth_method") == "client_secret_basic":
        auth = (client["client_id"], client["client_secret"])
    elif client.get("client_secret"):
        form = {**form, "client_secret": client["client_secret"]}
    async with _http() as http:
        try:
            r = await http.post(endpoint, data={**form, "client_id": client["client_id"]}, auth=auth,
                                headers={"Accept": "application/json"})
        except httpx.HTTPError as e:
            raise OAuthError(f"换令牌失败：{e}") from e
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or not body.get("access_token"):
        why = body.get("error_description") or body.get("error") or r.text[:200]
        raise OAuthError(f"换令牌被拒（HTTP {r.status_code}）：{why}")
    return body


def _store(key: str, body: Dict[str, Any], meta: Dict[str, Any], old: Optional[Dict[str, Any]] = None) -> None:
    exp = body.get("expires_in")
    rec = {**meta,
           "access_token": body["access_token"],
           "refresh_token": body.get("refresh_token") or (old or {}).get("refresh_token") or "",
           "token_type": body.get("token_type") or "Bearer",
           "scope": body.get("scope") or (old or {}).get("scope") or "",
           "expires_at": time.time() + float(exp) if exp else 0.0,
           "grant": (old.get("grant") or "v1") if old else _rand.token_hex(12),
           "updated_at": time.time()}
    with _lock:
        data = _load()
        data["tokens"][key] = rec
        _save(data)


async def finish(state: str, code: str, user: str = "") -> Dict[str, Any]:
    with _lock:
        pend = _pending.pop(state or "", None)
    if pend is None or time.time() - pend["at"] > _PENDING_TTL:
        raise OAuthError("登录链接已过期或已经用过，请回到数据源页面重新点登录")
    if pend.get("user") and user and pend["user"] != user:
        raise OAuthError("发起登录的不是当前用户，已拒绝")
    if not code:
        raise OAuthError("授权页没有返回 code（可能点了拒绝）")
    body = await _token_request(pend["token_endpoint"], {
        "grant_type": "authorization_code", "code": code, "redirect_uri": pend["redirect_uri"],
        "code_verifier": pend["verifier"], "resource": pend["resource"]}, pend["client"])
    key = resource_key(pend["url"])
    _store(key, body, {"client_id": pend["client"]["client_id"],
                       "client_secret": pend["client"].get("client_secret") or "",
                       "auth_method": pend["client"].get("auth_method") or "none",
                       "token_endpoint": pend["token_endpoint"], "resource": pend["resource"],
                       "issuer": pend["issuer"], "revocation_endpoint": pend.get("revocation_endpoint", "")})
    return {"ok": True, "url": pend["url"]}


def grant_revision(url: str) -> str:
    """区分换号和后台续期。旧授权沿用原有数据仓版本。"""
    with _lock:
        rec = _load()["tokens"].get(resource_key(url))
    if not rec or not rec.get("access_token"):
        return ""
    exp = float(rec.get("expires_at") or 0)
    if exp and exp < time.time() and not rec.get("refresh_token"):
        return ""
    return rec.get("grant") or "v1"


def status(url: str) -> Dict[str, Any]:
    with _lock:
        rec = _load()["tokens"].get(resource_key(url))
    if not rec or not rec.get("access_token"):
        return {"connected": False}
    exp = float(rec.get("expires_at") or 0)
    return {"connected": True, "issuer": rec.get("issuer") or "", "scope": rec.get("scope") or "",
            "expires_at": exp, "can_refresh": bool(rec.get("refresh_token")),
            "expired": bool(exp and exp < time.time() and not rec.get("refresh_token"))}


def logout(url: str) -> bool:
    with _lock:
        data = _load()
        hit = data["tokens"].pop(resource_key(url), None)
        if hit is not None:
            _save(data)
    return hit is not None


_refresh_locks: Dict[str, asyncio.Lock] = {}   # 惰性创建：同一端点同时只续一次


async def access_token(url: str) -> str:
    """建连前取令牌：没登录 / 续不上都抛 OAuthError，消息让人知道该去点「重新登录」。"""
    key = resource_key(url)
    lock = _refresh_locks.get(key)
    if lock is None:
        lock = _refresh_locks[key] = asyncio.Lock()
    async with lock:
        with _lock:
            rec = _load()["tokens"].get(key)
        if not rec or not rec.get("access_token"):
            raise OAuthError("这个数据源要先登录：到「系统配置 → 自定义数据源」点「登录授权」")
        exp = float(rec.get("expires_at") or 0)
        if not exp or exp - _REFRESH_SKEW > time.time():
            return rec["access_token"]
        if not rec.get("refresh_token"):
            raise OAuthError("登录已过期：到「系统配置 → 自定义数据源」重新登录")
        client = {"client_id": rec.get("client_id"), "client_secret": rec.get("client_secret") or "",
                  "auth_method": rec.get("auth_method") or "none"}
        try:
            body = await _token_request(rec["token_endpoint"], {
                "grant_type": "refresh_token", "refresh_token": rec["refresh_token"],
                "resource": rec.get("resource") or url}, client)
        except OAuthError as e:
            raise OAuthError(f"登录已过期且自动续期失败（{e}）：到「系统配置 → 自定义数据源」重新登录") from e
        _store(key, body, {k: rec.get(k) for k in ("client_id", "client_secret", "auth_method", "token_endpoint",
                                                     "resource", "issuer", "revocation_endpoint")}, old=rec)
        return body["access_token"]
