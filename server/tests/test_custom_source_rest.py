"""自定义数据源的 REST 传输（custom_source_rest + custom_source_transport）。

请求行拼装 / 失败判定是纯函数单测；整条路（注册表 → provider → 真实 HTTP → 字段映射；共享层的列工具 / 调用）
真起一台本机 HTTP 服务器走一遍 —— 单段都过、连起来不通是这类东西最典型的坏法。
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from app.services import custom_source_mcp as _mcp
from app.services import custom_source_registry as registry
from app.services import custom_source_rest as rest
from app.services import custom_source_transport as tx


@pytest.fixture(autouse=True)
def _clean_registry():
    from app.core import hub_settings
    hub_settings.save({"custom_data_sources": "", "data_warehouse": "0"})
    yield
    hub_settings.save({"custom_data_sources": "", "data_warehouse": ""})


# ── 纯函数 ────────────────────────────────────────────────────────────────

def test_request_line_fills_path_and_keeps_the_rest_as_params():
    method, url, rest_args = rest.build("https://api.x.com/v1/", "GET /asin/{asin}", {"asin": "B0 1/X", "site": "US"})
    assert method == "GET"
    assert url == "https://api.x.com/v1/asin/B0%201%2FX"     # 路径参数要转义，斜杠不能把路径劈开
    assert rest_args == {"site": "US"}


def test_absolute_path_ignores_base_and_post_is_recognised():
    method, url, _ = rest.build("https://a.com", "post https://b.com/search", {"q": "x"})
    assert (method, url) == ("POST", "https://b.com/search")


@pytest.mark.parametrize("line", ["", "product_detail", "DELETE /x", "GET"])
def test_bad_request_line_is_rejected(line):
    with pytest.raises(rest.RestError):
        rest.parse_line(line)


def test_missing_path_param_is_an_error_not_a_request():
    with pytest.raises(rest.RestError, match="asin"):
        rest.build("https://a.com", "GET /asin/{asin}", {"site": "US"})


@pytest.mark.parametrize("status,text,match", [
    (500, "boom", "HTTP 500"),
    (200, json.dumps({"code": "ERR_AUTH", "message": "key 无效"}), "key 无效"),
    (200, json.dumps({"success": False, "msg": "额度用完"}), "额度用完"),
    (200, "invalid api key", "invalid api key"),
    (200, "", "为空"),
])
def test_failures_dressed_as_success_are_caught(status, text, match):
    with pytest.raises(rest.RestError, match=match):
        rest.check("GET /x", status, text)


def test_rate_limit_is_its_own_error_so_the_caller_can_wait():
    with pytest.raises(_mcp.RateLimited):
        rest.check("GET /x", 429, "slow down")


def test_ok_codes_pass_through():
    assert rest.check("GET /x", 200, json.dumps({"code": 0, "data": {"a": 1}})) == {"code": 0, "data": {"a": 1}}
    assert rest.check("GET /x", 200, json.dumps([{"a": 1}])) == [{"a": 1}]


def test_transport_dispatch():
    assert tx.module_for({"transport": "rest"}) is rest
    assert tx.module_for({}) is _mcp                       # 老配置没有 transport：照旧走 MCP
    assert tx.module_for({"transport": "sse"}) is _mcp


# ── 注册表 ────────────────────────────────────────────────────────────────

def _src(url: str, **over):
    base = {"id": "gw", "name": "自建网关", "transport": "rest", "url": url,
            "auth": {"mode": "header", "name": "X-API-Key", "value": "k1"},
            "capabilities": {"home_asin_pulse": {
                "tool": "GET /asin/{asin}", "args": {"asin": "{asin}", "site": "{marketplace}"},
                "record": "data", "fields": {"title": "name", "price": "price"}}}}
    base.update(over)
    return base


def test_registry_rejects_tool_names_on_a_rest_source():
    bad = _src("https://a.com")
    bad["capabilities"]["home_asin_pulse"]["tool"] = "product_detail"
    with pytest.raises(registry.RegistryError, match="GET /路径"):
        registry.validate(bad)


def test_registry_rejects_oauth_on_rest():
    with pytest.raises(registry.RegistryError, match="REST"):
        registry.validate(_src("https://a.com", auth={"mode": "oauth"}))


# ── 整条路：真起一台 HTTP 服务器 ───────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):
        return

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):                    # noqa: N802
        u = urlparse(self.path)
        _Handler.seen.append(("GET", u.path, parse_qs(u.query), self.headers.get("X-API-Key")))
        if self.headers.get("X-API-Key") != "k1":
            return self._send(401, {"error": "bad key"})
        if u.path.startswith("/asin/"):
            return self._send(200, {"code": 0, "data": {"name": "Kettle " + u.path.rsplit("/", 1)[1], "price": 24.99}})
        return self._send(200, {"ok": True})

    def do_POST(self):                   # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
        _Handler.seen.append(("POST", self.path, body, self.headers.get("X-API-Key")))
        return self._send(200, {"items": [{"kw": body.get("q"), "sv": 1200}]})


@pytest.fixture()
def server():
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _Handler.seen = []
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_provider_reads_a_rest_source_end_to_end(server):
    from app.services.custom_source_provider import CustomProvider
    saved = registry.save(_src(server))
    cfg = registry.get(registry.full_id(saved["id"]))
    out = asyncio.run(CustomProvider(cfg).home_asin_pulse("B0TEST", "US"))
    assert out["error"] is None
    assert (out["title"], out["price"]) == ("Kettle B0TEST", 24.99)
    method, path, query, key = _Handler.seen[-1]
    assert (method, path, key) == ("GET", "/asin/B0TEST", "k1")
    assert query == {"site": ["US"]}                       # asin 进了路径，不再重复进查询串


def test_wrong_key_surfaces_the_http_error(server):
    from app.services.custom_source_provider import CustomProvider
    saved = registry.save(_src(server, auth={"mode": "header", "name": "X-API-Key", "value": "nope"}))
    out = asyncio.run(CustomProvider(registry.get(registry.full_id(saved["id"]))).home_asin_pulse("B0TEST", "US"))
    assert "HTTP 401" in out["error"]


def test_agents_see_and_call_rest_requests_through_the_shared_layer(server):
    from app.services.shared_layer import datasources
    src = _src(server)
    src["capabilities"]["keyword_pipeline"] = {"steps": [{"label": "搜", "tool": "POST /search", "args": {"q": "{keyword}"}}]}
    sid = registry.full_id(registry.save(src)["id"])
    listed = asyncio.run(datasources.list_tools(sid))
    names = {t["name"]: t for t in listed["tools"]}
    assert set(names) == {"GET /asin/{asin}", "POST /search"}
    assert names["GET /asin/{asin}"]["params"][0] == "asin*"
    got = asyncio.run(datasources.call(sid, "POST /search", {"q": "kettle"}))
    assert got == {"items": [{"kw": "kettle", "sv": 1200}]}
    assert _Handler.seen[-1][:3] == ("POST", "/search", {"q": "kettle"})


def test_probe_only_checks_reachability(server):
    out = asyncio.run(tx.probe(_src(server)))
    assert out["ok"] and out["tools"] == [] and "REST" in out["note"]


def test_field_mapping_is_inferred_from_a_rest_request(server):
    """REST 没法「自动配置」，但填了请求行能按真实返回认字段（配置页「按这个请求认字段」）。"""
    from app.services import custom_source_autoconfig as auto
    cfg = _src(server)
    out = asyncio.run(auto.remap_capability(cfg, "home_asin_pulse", "GET /asin/{asin}", "kettle", "B0TEST"))
    assert out["spec"]["tool"] == "GET /asin/{asin}"
    assert out["spec"]["args"] == {"asin": "{asin}"}
    assert out["spec"]["fields"].get("title") and out["spec"]["fields"].get("price")


def test_autoconfigure_says_why_it_cannot_run_on_rest():
    from app.services import custom_source_autoconfig as auto
    with pytest.raises(_mcp.CustomSourceError, match="REST"):
        asyncio.run(auto.autoconfigure(_src("https://a.com"), "kettle", "B0TEST"))
