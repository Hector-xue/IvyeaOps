"""MCP OAuth 登录（services/mcp_oauth）。

模拟的服务器形状照 2026-12-03 实测的 Helium 10：
  POST /mcp 不带令牌 → 401 + ``WWW-Authenticate: Bearer resource_metadata="…/.well-known/oauth-protected-resource/mcp"``
  授权服务器 issuer 带路径，元数据在「路径插入式」地址；只支持 S256；动态注册返回公共客户端。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.services import custom_source_mcp as mcp
from app.services import mcp_oauth as oa

MCP = "https://mcp.example.com/mcp"
ISSUER = "https://auth.example.com/hub/mcp"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    oa._pending.clear()
    oa._refresh_locks.clear()
    yield tmp_path


@pytest.fixture
def server(monkeypatch):
    seen = {"register": 0, "token": [], "mcp_auth": []}

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(MCP):
            auth = req.headers.get("authorization", "")
            seen["mcp_auth"].append(auth)
            if not auth:
                return httpx.Response(401, headers={"www-authenticate":
                    'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'})
            body = json.loads(req.content or b"{}")
            if body.get("method") == "tools/list":
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": "kw"}]}})
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {}})
        if url == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={"resource": MCP, "authorization_servers": [ISSUER],
                                             "scopes_supported": ["mcp:tools"]})
        if url == "https://auth.example.com/.well-known/oauth-authorization-server/hub/mcp":
            return httpx.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "registration_endpoint": "https://auth.example.com/register",
                "code_challenge_methods_supported": ["S256"]})
        if url == "https://auth.example.com/register":
            seen["register"] += 1
            body = json.loads(req.content)
            assert body["token_endpoint_auth_method"] == "none"
            return httpx.Response(201, json={"client_id": "cid-1", "token_endpoint_auth_method": "none"})
        if url == "https://auth.example.com/token":
            form = parse_qs(req.content.decode())
            seen["token"].append(form)
            if form["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600})
            return httpx.Response(200, json={"access_token": "AT2", "expires_in": 3600})
        return httpx.Response(404)

    real = httpx.AsyncClient

    def factory(*a, **k):
        k["transport"] = httpx.MockTransport(handler)
        return real(*a, **k)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return seen


def _login(server):
    out = asyncio.run(oa.start(MCP, "https://ops.example.com/api/data-sources/oauth/callback", user="u"))
    q = parse_qs(urlparse(out["authorize_url"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["scope"] == ["mcp:tools"] and q["resource"] == [MCP]
    assert q["client_id"] == ["cid-1"]
    asyncio.run(oa.finish(out["state"], "the-code", user="u"))
    return q


def test_full_login_with_pkce(server):
    q = _login(server)
    tok = server["token"][0]
    verifier = tok["code_verifier"][0]
    expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [expect]
    assert tok["redirect_uri"] == ["https://ops.example.com/api/data-sources/oauth/callback"]
    st = oa.status(MCP)
    assert st["connected"] and st["can_refresh"]


def test_tokens_encrypted_on_disk(server, _isolated):
    _login(server)
    disk = (_isolated / "mcp_oauth.json").read_text("utf-8")
    assert "AT1" not in disk and "RT1" not in disk


def test_client_registered_once(server):
    _login(server)
    _login(server)
    assert server["register"] == 1


def test_state_is_single_use_and_user_bound(server):
    out = asyncio.run(oa.start(MCP, "https://ops.example.com/api/data-sources/oauth/callback", user="u"))
    with pytest.raises(oa.OAuthError, match="不是当前用户"):
        asyncio.run(oa.finish(out["state"], "c", user="someone-else"))
    with pytest.raises(oa.OAuthError, match="过期或已经用过"):
        asyncio.run(oa.finish(out["state"], "c", user="u"))


def test_refresh_when_near_expiry(server):
    _login(server)
    revision = oa.grant_revision(MCP)
    data = oa._load()
    data["tokens"][oa.resource_key(MCP)]["expires_at"] = 1.0
    oa._save(data)
    assert asyncio.run(oa.access_token(MCP)) == "AT2"
    assert server["token"][-1]["grant_type"] == ["refresh_token"]
    assert revision and oa.grant_revision(MCP) == revision
    # refresh 响应没给新的 refresh_token：沿用旧的，不能丢
    assert oa._load()["tokens"][oa.resource_key(MCP)]["refresh_token"] == "RT1"


def test_not_logged_in_message():
    with pytest.raises(oa.OAuthError, match="先登录"):
        asyncio.run(oa.access_token(MCP))


def test_session_uses_bearer_from_store(server):
    _login(server)
    cfg = {"url": MCP, "auth": {"mode": "oauth", "name": "", "value": ""}, "handshake": False}

    async def go():
        async with mcp.session(cfg) as st:
            return await mcp.list_tools(st)

    assert [t["name"] for t in asyncio.run(go())] == ["kw"]
    assert server["mcp_auth"][-1] == "Bearer AT1"


def test_session_without_login_is_a_readable_error():
    cfg = {"url": MCP, "auth": {"mode": "oauth"}, "handshake": False}

    async def go():
        async with mcp.session(cfg):
            pass

    with pytest.raises(mcp.CustomSourceError, match="先登录"):
        asyncio.run(go())


def test_registry_accepts_oauth_and_detect_auth_keeps_it():
    from app.services import custom_source_registry as reg
    item = reg.validate({"id": "helium10", "url": MCP, "auth": {"mode": "oauth"}})
    assert item["auth"]["mode"] == "oauth"
    assert asyncio.run(mcp.detect_auth({"auth": {"mode": "oauth"}}, "x", {})) == {"mode": "oauth", "name": ""}
    with pytest.raises(reg.RegistryError, match="https"):
        reg.validate({"id": "x", "url": "http://a/mcp", "auth": {"mode": "oauth"}})


def test_callback_page_cannot_be_used_for_xss():
    from app.routers import data_sources as ds
    evil = '</script><script>alert(1)</script> x'
    body = ds._callback_page(False, f"对方返回：{evil}").body.decode()
    script = body[body.index("<script>") + len("<script>"):body.rindex("</script>")]
    assert "</script>" not in script and "<script>" not in script
    assert " " not in script
    assert "&lt;/script&gt;" in body          # 页面上显示的那份是 HTML 转义的
    # JSON 仍能被解析回原文（只是换了转义写法）
    import json
    start = script.index("postMessage(") + len("postMessage(")
    obj, _ = json.JSONDecoder().raw_decode(script[start:])
    assert obj["message"].endswith(evil)


@pytest.mark.parametrize("bad", ["javascript:alert(1)//", "http://auth.example.com/authorize", "http://169.254.169.254/x"])
def test_discovered_endpoints_must_be_https(monkeypatch, bad):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(MCP):
            return httpx.Response(401, headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'})
        if url == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={"resource": MCP, "authorization_servers": [ISSUER]})
        if url == "https://auth.example.com/.well-known/oauth-authorization-server/hub/mcp":
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": bad,
                                             "token_endpoint": "https://auth.example.com/token",
                                             "registration_endpoint": "https://auth.example.com/register",
                                             "code_challenge_methods_supported": ["S256"]})
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    with pytest.raises(oa.OAuthError, match="https"):
        asyncio.run(oa.start(MCP, "https://ops.example.com/api/data-sources/oauth/callback", user="u"))


def test_redirect_to_plain_http_is_refused(monkeypatch):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(MCP):
            return httpx.Response(401, headers={"www-authenticate":
                'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'})
        if url == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(302, headers={"location": "http://10.0.0.5/meta"})
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    with pytest.raises(oa.OAuthError, match="非 https"):
        asyncio.run(oa.discover(MCP))


def test_helium_register_without_sample_queries_and_isolate_next_account():
    from app.core.errors import ServiceError
    from app.services import custom_source_registry as registry
    from app.services.data_gateway import providers

    url = "https://mcp.helium10.com/mcp"
    with pytest.raises(ServiceError, match="尚未收到"):
        providers.register_helium()
    oa._store(oa.resource_key(url), {"access_token": "sample-only"}, {})
    assert providers.register_helium() == providers.register_helium() == {"connected": True}
    assert len(registry.list_all()) == 1
    first = providers.registry("helium10")["helium10"]["rev"]
    assert first == oa.grant_revision(url)
    oa.logout(url)
    assert not providers.registry("helium10")
    oa._store(oa.resource_key(url), {"access_token": "second-only"}, {})
    assert providers.registry("helium10")["helium10"]["rev"] != first
