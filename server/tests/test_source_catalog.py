"""数据源总清单 + IvyeaAgent 的数据源中转（2026-12-16）。

盯住的故障：
- 能力市场「授权」页写死四家，后来接的 Helium 10 / 西柚不出现；没填 Key 的 SIF 显示「已接入」；
- 「MCP」页、连接中心「市场数据」也只认内置几家；
- IvyeaAgent 的共享层算「内置」，却从没挂上 ops 的中转 —— 自定义源它根本调不到；
- 数据源工具清单一次 1MB（Helium 10 有 214 个工具），哪家智能体一调上下文就爆。
"""
from __future__ import annotations

import asyncio
import contextlib
import json

import pytest

from app.core import hub_settings
from app.services import connections, custom_source_registry, source_builtins, source_catalog

H10 = {"id": "helium10", "name": "Helium 10", "enabled": True, "url": "https://mcp.helium10.com/mcp",
       "auth": {"mode": "oauth", "value": "", "value_set": False}, "headers": {}, "headers_set": [],
       "capabilities": {"home_asin_pulse": {}, "keyword_pipeline": {}}}
XY = {"id": "xydc-mcp", "name": "西柚", "enabled": True, "url": "https://mcp.xydc.com/mcp",
      "auth": {"mode": "header", "value": "", "value_set": False}, "headers": {"X-Token": "***"}, "headers_set": ["X-Token"],
      "capabilities": {"home_category": {}}}
SIF_WIRED = {"id": "sif-mcp", "name": "SIF", "enabled": True, "url": "https://mcp.sif.com/mcp",
             "auth": {"mode": "bearer", "value": "***", "value_set": True}, "headers": {}, "headers_set": [], "capabilities": {"home_category": {}}}


@pytest.fixture
def world(monkeypatch):
    """可调的假环境：填了哪些 Key、有哪些自定义源、上次检查结果、智能体 MCP 里有哪几台。"""
    w = {"keys": {"sorftime_key": "sf"}, "customs": [H10, XY], "state": {}, "servers": ["sorftime"],
         "oauth": {"connected": True}}
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: w["keys"].get(k, d))
    monkeypatch.setattr(custom_source_registry, "list_all", lambda redact=True: [dict(c) for c in w["customs"]])
    monkeypatch.setattr(connections, "_load_state", lambda: w["state"])
    from app.services import agent_mcp, lingxing_openapi, mcp_oauth
    monkeypatch.setattr(agent_mcp, "list_servers", lambda: [{"name": n} for n in w["servers"]])
    monkeypatch.setattr(mcp_oauth, "status", lambda url: w["oauth"])
    monkeypatch.setattr(lingxing_openapi, "is_configured", lambda: False)
    return w


def _by_id(rows):
    return {r["id"]: r for r in rows}


def test_custom_sources_are_listed_with_what_they_can_do(world):
    rows = _by_id(source_catalog.catalog())
    assert "custom:helium10" in rows and "custom:xydc-mcp" in rows
    h10 = rows["custom:helium10"]
    assert h10["kind"] == "custom" and h10["auth"] == "账号登录授权" and h10["configured"] is True
    assert "ASIN 监控卡片" in h10["use"]          # 按接上的能力写，不是内部名
    assert rows["custom:xydc-mcp"]["auth"] == "请求头令牌"


def test_unfilled_key_is_not_shown_as_connected(world):
    rows = _by_id(source_catalog.catalog())
    assert rows["sif"]["status"] == "unset" and rows["sif"]["status_label"] == "未配置"
    assert rows["sorftime"]["status"] == "set"   # 填了但还没检查过：不冒充「可用」


def test_last_check_drives_the_status(world):
    world["state"] = {"market": {"checked_at": 1.0, "extra": {"sources": [
        {"key": "sorftime_key", "ok": True},
        {"key": "custom:helium10", "ok": False, "kind_label": "凭证错误", "detail": "401"}]}}}
    rows = _by_id(source_catalog.catalog())
    assert rows["sorftime"]["status_label"] == "可用"
    assert rows["custom:helium10"]["status"] == "bad" and rows["custom:helium10"]["detail"] == "401"


def test_oauth_source_not_logged_in_or_expired(world):
    world["oauth"] = {"connected": False}
    assert _by_id(source_catalog.catalog())["custom:helium10"]["status_label"] == "没登录授权"
    world["oauth"] = {"connected": True, "expired": True}
    assert _by_id(source_catalog.catalog())["custom:helium10"]["status_label"] == "登录已过期"


def test_sif_auto_wired_source_is_merged_not_listed_twice(world):
    world["keys"]["sif_key"] = "k"
    world["customs"] = [H10, SIF_WIRED]
    rows = source_catalog.catalog()
    assert [r["label"] for r in rows].count("SIF") == 1
    assert _by_id(rows)["sif"]["agent"]["others"] == "relay"     # 自动接成的那条让别家也能经中转用


def test_agent_routes(world):
    rows = _by_id(source_catalog.catalog())
    assert rows["sorftime"]["agent"]["ivyea"] == "direct:sorftime"
    assert rows["custom:helium10"]["agent"] == {"ivyea": "none", "others": "relay"}   # 中转还没挂
    world["servers"] = ["sorftime", "ivyea-ops"]
    assert _by_id(source_catalog.catalog())["custom:helium10"]["agent"]["ivyea"] == "relay"
    # 没填 Key 的不算直连，哪怕 MCP 文件里还留着以前同步的那台
    world["servers"] = ["sif_mcp"]
    assert _by_id(source_catalog.catalog())["sif"]["agent"]["ivyea"] == "none"


def test_disabled_custom_source(world):
    world["customs"] = [{**H10, "enabled": False}]
    row = _by_id(source_catalog.catalog())["custom:helium10"]
    assert row["status"] == "off" and row["agent"] == {"ivyea": "none", "others": "none"}


def test_registries_have_one_source():
    from app.services import agent_mcp, auto_wire_sources
    assert source_builtins.MANAGED_SERVERS <= agent_mcp.MANAGED_SERVERS and "ivyea-ops" in agent_mcp.MANAGED_SERVERS
    assert auto_wire_sources.SIF["id"] == source_builtins.BY_ID["sif"].custom_id
    assert set(source_builtins.MARKET_KEYS) == {"sorftime_key", "sellersprite_key", "sif_key"}


# ── IvyeaAgent 的数据源中转 ───────────────────────────────────────────────

@pytest.fixture
def relay(tmp_path, monkeypatch):
    from app.services import hermes_config_sync as sync
    from app.services.shared_layer import endpoint
    monkeypatch.setenv("IVYEA_HOME", str(tmp_path))
    st = {"customs": [H10], "issued": [], "forgot": []}
    monkeypatch.setattr(custom_source_registry, "list_all", lambda redact=True: list(st["customs"]))
    monkeypatch.setattr(endpoint, "token_for", lambda aid, label, scopes=("read", "write"): st["issued"].append((aid, scopes)) or "tok-1")
    monkeypatch.setattr(endpoint, "forget", lambda aid: st["forgot"].append(aid) or True)
    monkeypatch.setattr(endpoint, "local_url", lambda: "http://127.0.0.1:8001/api/mcp")
    st["read"] = lambda: json.loads((tmp_path / "mcp.json").read_text("utf-8"))["mcpServers"]
    st["write"] = lambda servers: (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": servers}), "utf-8")
    st["sync"] = sync.sync_agent_relay
    return st


def test_relay_is_mounted_read_only_when_custom_sources_exist(relay):
    assert relay["sync"]() is True
    entry = relay["read"]()["ivyea-ops"]
    assert entry["url"] == "http://127.0.0.1:8001/api/mcp" and entry["headers"]["Authorization"] == "Bearer tok-1"
    assert entry["trusted"] and entry["readOnly"] and entry["managedBy"] == "ivyea-ops"
    assert relay["issued"] == [("ivyea-relay", ("read",))]
    assert relay["sync"]() is False          # 幂等：没变就不写


def test_no_custom_sources_changes_nothing_for_old_users(relay):
    relay["customs"] = []
    relay["write"]({"sorftime": {"url": "x"}})
    assert relay["sync"]() is False
    assert set(relay["read"]()) == {"sorftime"} and relay["issued"] == []


def test_relay_is_removed_when_last_custom_source_goes(relay):
    relay["sync"]()
    relay["customs"] = []
    assert relay["sync"]() is True
    assert "ivyea-ops" not in relay["read"]() and relay["forgot"] == ["ivyea-relay"]


def test_users_own_ivyea_ops_entry_is_left_alone(relay):
    relay["write"]({"ivyea-ops": {"url": "http://mine"}})
    assert relay["sync"]() is False
    assert relay["read"]()["ivyea-ops"] == {"url": "http://mine"}
    relay["customs"] = []
    assert relay["sync"]() is False and "ivyea-ops" in relay["read"]()


# ── 连接中心「市场数据」把自己接的也探测了 ─────────────────────────────

def test_market_check_never_sends_mcp_to_query_url(monkeypatch):
    from app.services import custom_source_mcp
    monkeypatch.setattr(custom_source_mcp, "probe", lambda cfg: pytest.fail("REST should stay offline"))
    cfg = {"transport": "rest", "capabilities": {}}
    assert not asyncio.run(connections._probe_custom(cfg))["ok"]
    cfg["capabilities"]["home_asin_pulse"] = {"tool": "GET /item"}
    assert "未请求" in asyncio.run(connections._probe_custom(cfg))["detail"]


def test_market_check_probes_custom_sources(world, monkeypatch):
    from app.services import custom_source_mcp, settings_test
    world["customs"] = [H10, XY, SIF_WIRED]
    monkeypatch.setattr(custom_source_registry, "list_all", lambda redact=True: [dict(c) for c in world["customs"]])

    async def ok_sorftime(key):
        return {"ok": True, "detail": "密钥有效"}
    probed = []

    async def probe(cfg):
        probed.append(cfg["id"])
        return {"ok": True, "count": 62}
    monkeypatch.setattr(settings_test, "_probe_sorftime", ok_sorftime)
    monkeypatch.setattr(custom_source_mcp, "probe", probe)
    world["oauth"] = {"connected": False}

    r = asyncio.run(connections._check_market(False))
    by = {s["key"]: s for s in r["extra"]["sources"]}
    assert by["custom:xydc-mcp"]["ok"] and "62" in by["custom:xydc-mcp"]["detail"]
    assert not by["custom:helium10"]["ok"] and "登录" in by["custom:helium10"]["detail"]   # 没登录不去撞 401
    assert probed == ["xydc-mcp"]                                   # SIF 自动接成的那条不重复探测
    assert r["summary"] == "Sorftime · 西柚"
    assert connections.configured("market", {}) is True


# ── 数据源工具清单两段式 ──────────────────────────────────────────────

@pytest.fixture
def many_tools(monkeypatch):
    from app.services import custom_source_mcp
    from app.services.shared_layer import datasources

    @contextlib.asynccontextmanager
    async def session(cfg):
        yield {}

    async def list_tools(state):
        return [{"name": f"tool_{i}", "description": ("ASIN keyword " if i % 2 else "ads ") + "x" * 3000,
                 "inputSchema": {"type": "object", "properties": {"asin": {}, "site": {}}, "required": ["asin"]}}
                for i in range(214)] + [{"name": "unregistered", "description": "ASIN keyword"}]

    # 远端额外声明的工具不属于本机登记的 214 个取数步骤。
    steps = [{"tool": f"tool_{i}"} for i in range(214)]
    cfg = {"capabilities": {"keyword_pipeline": {"steps": steps}}}
    monkeypatch.setattr(custom_source_mcp, "session", session)
    monkeypatch.setattr(custom_source_mcp, "list_tools", list_tools)
    monkeypatch.setattr(datasources, "_config", lambda s: cfg)


def test_tool_listing_is_compact_and_filterable(many_tools):
    from app.services.shared_layer import tools
    res = asyncio.run(tools.call("ivyea_datasource_tools", {"source": "custom:helium10"}))
    text = res["content"][0]["text"]
    assert len(text) < 60_000                     # 以前一次 1MB
    out = json.loads(text)
    assert out["total"] == 214 and out["tools"][0]["params"] == ["asin*", "site"] and "inputSchema" not in out["tools"][0]
    assert [row["name"] for row in out["tools"]] == [f"tool_{i}" for i in range(214)]
    out = json.loads(asyncio.run(tools.call("ivyea_datasource_tools", {"source": "s", "query": "asin keyword"}))["content"][0]["text"])
    assert out["matched"] == 107
    assert [row["name"] for row in out["tools"]] == [f"tool_{i}" for i in range(1, 214, 2)]


def test_tool_listing_gives_full_schema_on_request(many_tools):
    from app.services.shared_layer import tools
    out = json.loads(asyncio.run(tools.call("ivyea_datasource_tools", {"source": "s", "tool": "tool_3, nope"}))["content"][0]["text"])
    assert [t["name"] for t in out["tools"]] == ["tool_3"] and out["tools"][0]["inputSchema"]["required"] == ["asin"]
    assert out["missing"] == ["nope"]
    assert out["error"] == "partial"


def test_custom_source_hides_unregistered_tools_before_cache_or_dispatch(many_tools, monkeypatch):
    from app.services import custom_source_mcp, warehouse
    from app.services.shared_layer import datasources, tools

    def unexpected(*args):
        pytest.fail("未登记的工具不能读取缓存或调用供应商")

    monkeypatch.setattr(warehouse, "for_source", unexpected)
    monkeypatch.setattr(custom_source_mcp, "call_tool", unexpected)
    for name in ("unregistered", "tool_3"):
        if name == "tool_3":
            # 同一数据源撤销全部能力后，原来可见的工具也必须立即失效。
            monkeypatch.setattr(datasources, "_config", lambda _: {})
        args = {"source": "custom:helium10", "tool": name}
        listing = asyncio.run(tools.call("ivyea_datasource_tools", args))
        data = json.loads(listing["content"][0]["text"])
        assert listing["isError"] and data["error"] == "not_found"
        assert data["tools"] == [] and data["missing"] == [name]
        denied = asyncio.run(tools.call("ivyea_datasource_call", args))
        assert denied["isError"] and json.loads(denied["content"][0]["text"])["error"] == "permission_denied"
