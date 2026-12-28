"""ops 共享层：任何智能体经 ops MCP 用到同一份数据源 / 记忆 / 知识。

盯住的故障：
- 换成 Claude/Codex 后深度分析的提示词还写着 mcp_sorftime_*，它手里没这些工具 → 编数字；
- 为了让别家能取数把 Sorftime key 抄进每家配置（密钥撒一地）；
- 参数规整（英国站 UK→GB、驼峰转下划线）只在 ops 自己的调用里生效，直通时漏了。
"""
from __future__ import annotations

import asyncio
import contextlib

import pytest


@pytest.fixture
def fake_mcp(monkeypatch):
    from app.services import custom_source_mcp, sorftime_service
    from app.services.shared_layer import datasources
    seen: dict = {}

    @contextlib.asynccontextmanager
    async def session(cfg):
        seen["cfg"] = cfg
        yield {"cfg": cfg}

    async def call_tool(state, tool, arguments):
        seen["tool"], seen["arguments"] = tool, arguments
        return seen.get("result", {"ok": True})

    async def list_tools(state):
        return [{"name": "keyword_detail", "description": "d" * 999, "inputSchema": {"type": "object"}}]

    monkeypatch.setattr(custom_source_mcp, "session", session)
    monkeypatch.setattr(custom_source_mcp, "call_tool", call_tool)
    monkeypatch.setattr(custom_source_mcp, "list_tools", list_tools)
    monkeypatch.setattr(sorftime_service, "api_key", lambda: "sf-key")
    monkeypatch.setattr(datasources, "_LABELS", {"sorftime": "Sorftime"})
    return seen


def test_datasource_call_uses_ops_key_and_normalizes_args(fake_mcp):
    from app.services.shared_layer import tools
    res = asyncio.run(tools.call("ivyea_datasource_call", {
        "source": "sorftime", "tool": "keyword_detail",
        "arguments": {"keyword": "yoga mat", "keywordSupportSite": "UK"}}))
    assert not res.get("isError"), res
    assert fake_mcp["tool"] == "keyword_detail"
    # 英国站 Sorftime 只认 GB；驼峰参数 Sorftime 会静默丢掉
    assert fake_mcp["arguments"] == {"keyword": "yoga mat", "keyword_support_site": "GB"}
    # 密钥由 ops 带上，智能体那边从头到尾没见过
    assert fake_mcp["cfg"]["auth"]["value"] == "sf-key"


def test_datasource_arguments_may_arrive_as_a_json_string(fake_mcp):
    from app.services.shared_layer import tools
    asyncio.run(tools.call("ivyea_datasource_call",
                           {"source": "sorftime", "tool": "keyword_detail", "arguments": '{"keyword": "x"}'}))
    assert fake_mcp["arguments"] == {"keyword": "x"}


def test_huge_results_are_cut_with_a_hint(fake_mcp):
    from app.services.shared_layer import datasources
    fake_mcp["result"] = {"rows": ["x" * 100] * 2000}
    out = asyncio.run(datasources.call("sorftime", "category_report", {}))
    assert out["truncated"] is True and len(out["head"]) <= datasources._RESULT_MAX and out["hint"]


def test_unknown_source_lists_what_is_available(fake_mcp):
    from app.services.shared_layer import tools
    res = asyncio.run(tools.call("ivyea_datasource_call", {"source": "helium10", "tool": "x"}))
    text = res["content"][0]["text"]
    assert res.get("isError") and "sorftime" in text


def test_datasource_tools_are_read_scope_and_listed(fake_mcp):
    from app.services.shared_layer import tools
    names = {t["name"] for t in tools.listed({"read"})}
    assert {"ivyea_datasource_list", "ivyea_datasource_tools", "ivyea_datasource_call"} <= names
    # 写记忆要 write 权限，只读令牌看不到
    assert "ivyea_memory_save" not in names
    listing = asyncio.run(tools.call("ivyea_datasource_tools", {"source": "sorftime"}))
    assert "keyword_detail" in listing["content"][0]["text"]


def test_external_guide_maps_old_tool_names(fake_mcp):
    from app.services.shared_layer.guide import for_external
    text = for_external("写一份报告")
    assert text.startswith("写一份报告")
    assert "ivyea_datasource_call" in text and "mcp_sorftime_" in text and "ivyea_memory_search" in text


def test_sync_text_entry_works_inside_a_running_loop(monkeypatch):
    """老的同步路径（会话压缩）有时就是在异步路由里被调用的：不能 asyncio.run 撞车。"""
    from app.services import ai_synthesis_service as ai

    async def fake(prompt, inject_retrieval=True):
        return f"摘要:{prompt}:{inject_retrieval}"
    monkeypatch.setattr(ai, "generate_text", fake)
    assert ai.generate_text_sync("a", inject_retrieval=False) == "摘要:a:False"

    async def inside():
        return ai.generate_text_sync("b")
    assert asyncio.run(inside()) == "摘要:b:True"


def test_read_projection_before_cache_and_dispatch(fake_mcp, monkeypatch):
    from app.services import custom_source_mcp, warehouse
    from app.services.shared_layer import datasources, tools

    async def list_tools(state):
        return [{"name": n} for n in ("keyword_detail", "favorite_keyword", "unknown_future_method")]

    monkeypatch.setattr(custom_source_mcp, "list_tools", list_tools)
    monkeypatch.setattr(warehouse, "for_source", lambda *a: pytest.fail("unauthorized cache lookup"))
    out = asyncio.run(datasources.list_tools("sorftime"))
    assert [v["name"] for v in out["tools"]] == ["keyword_detail"]
    for source, name in [("sorftime", "favorite_keyword"), ("sorftime", "unknown_future_method")]:
        result = asyncio.run(tools.call("ivyea_datasource_call", {"source": source, "tool": name}))
        assert result["isError"] and "tool" not in fake_mcp
    for result in ("积分不足，请升级您的套餐", {"_text": "积分不足，请升级您的套餐"}):
        with pytest.raises(custom_source_mcp.CustomSourceError, match="积分不足"):
            custom_source_mcp.checked_payload("keyword_detail", result)
