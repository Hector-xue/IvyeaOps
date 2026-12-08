"""自动配置按真实返回结构（西柚 MCP，2026-12 实测）验证：

  * 参数声明成数组就传数组（asins / keywords），否则对方回 must be a string array；
  * 类目 ID 不拿关键词去填，带类目 ID 必填参数的工具不进调研流程；
  * 字段：stars→评分、ratings→评论数、bigPicUrl→主图、costPerClick.value→CPC、
    competitiveDifficulty→竞争度、weeklySearchVolume 按 52/12 换算成月搜索量；
  * 调研流程按相关度挑、跳过查额度 / 翻译 / 上报这类工具；
  * 样例 ASIN 对方查不到时换一个再试。
"""
from __future__ import annotations

import asyncio

from app.services import custom_source_autoconfig as ac
from app.services import custom_source_provider as prov

ASIN_INFO = {"cost_credits": 2, "data": {"entities": [{
    "asin": "B0BDHWDR12", "bigPicUrl": "https://m.media-amazon.com/images/I/x.jpg", "brand": "Apple",
    "price": "266.01", "ratings": 57988, "stars": "4.7", "title": "Apple AirPods Pro (2nd Gen)",
    "internalCategoryTree": {"categoryName": {"original": "Earbud Headphones"}}}]}, "status": 200}
KW_INFO = {"cost_credits": 1, "data": {"list": [{
    "abaReport": {"weeklySearchVolume": 136999, "searchFrequencyRank": 435},
    "clickConversionRate": "0.106918", "competitiveDifficulty": 77,
    "costPerClick": {"maxSuggestedBid": "1.73", "minSuggestedBid": "1.09", "value": "1.43"},
    "searchTerm": "yoga mat"}], "total": 1}, "status": 200}


def _tool(name, props, required, desc=""):
    return {"name": name, "description": desc, "inputSchema": {"type": "object", "properties": props, "required": required}}


ARR = {"type": "array", "items": {"type": "string"}}
STR = {"type": "string"}


def test_array_params_become_arrays():
    args, missing = ac.build_args(_tool("get_asin_info", {"asins": ARR, "country": STR}, ["asins", "country"])["inputSchema"])
    assert missing == [] and args == {"asins": ["{asin}"], "country": "{marketplace}"}
    rendered = prov.render_args(args, {"asin": "B0BDHWDR12", "marketplace": "US"})
    assert rendered == {"asins": ["B0BDHWDR12"], "country": "US"}
    assert ac._inputs_of(args) == {"asin", "marketplace"}


def test_category_id_is_not_filled_with_the_keyword():
    _args, missing = ac.build_args(_tool("generate_category_insight_resource", {"categoryId": STR, "country": STR},
                                         ["categoryId", "country"])["inputSchema"])
    assert missing == ["categoryId"]


def test_fields_from_real_asin_and_keyword_shapes():
    m, _ = ac.match_fields(prov_record(ASIN_INFO), ("title", "brand", "image", "price", "rating", "review_count"))
    out = prov.map_fields(prov_record(ASIN_INFO), m)
    assert out == {"title": "Apple AirPods Pro (2nd Gen)", "brand": "Apple", "image": "https://m.media-amazon.com/images/I/x.jpg",
                   "price": 266.01, "rating": 4.7, "review_count": 57988.0}
    m, _ = ac.match_fields(prov_record(KW_INFO), ("monthly_search_volume", "recommended_cpc_bid", "competition_index"))
    assert m["monthly_search_volume"] == {"path": "list[0].abaReport.weeklySearchVolume", "scale": round(52 / 12, 4)}
    out = prov.map_fields(prov_record(KW_INFO), m)
    assert out["recommended_cpc_bid"] == 1.43 and out["competition_index"] == 77
    assert abs(out["monthly_search_volume"] - 136999 * 52 / 12) < 50       # 周量换成月量，不是原样当月量


def prov_record(payload):
    from app.services import custom_source_mcp as mcp
    return mcp.record(payload, "")


def test_pipeline_ranks_by_relevance_and_skips_noise():
    tools = [
        _tool("get_account_credit_quota", {}, []),
        _tool("translate_keywords", {"keywords": ARR}, ["keywords"]),
        _tool("get_asin_keyword_rank_hourly", {"asin": STR, "keyword": STR, "country": STR}, ["asin", "keyword", "country"]),
        _tool("find_related_keywords", {"keyword": STR, "country": STR}, ["keyword", "country"]),
        _tool("generate_category_insight_resource", {"categoryId": STR, "country": STR}, ["categoryId", "country"]),
        _tool("get_keyword_info", {"keywords": ARR, "country": STR}, ["keywords", "country"]),
    ]
    steps = ac._pipeline_steps(tools, "keyword")
    names = [s["tool"] for s in steps]
    assert names[0] == "get_keyword_info"
    assert "translate_keywords" not in names and "get_account_credit_quota" not in names
    assert "generate_category_insight_resource" not in names


def test_asin_capability_retries_with_another_sample(monkeypatch):
    calls = []

    async def call(state, name, args):
        calls.append(args["asins"][0])
        if args["asins"][0] != ac._ALT_SAMPLE_ASIN:
            return {"data": {"entities": []}, "status": 200}
        return ASIN_INFO
    monkeypatch.setattr(ac._mcp, "call_tool", call)
    rule = next(r for r in ac._CAP_RULES if r["id"] == "home_asin_pulse")
    tools = [_tool("get_asin_info", {"asins": ARR, "country": STR}, ["asins", "country"], "获取 ASIN 商品信息")]
    out = asyncio.run(ac._try_capability({}, rule, tools, {"asin": "B08N5WRWNW", "marketplace": "US"}, ""))
    assert out["ok"] and calls == ["B08N5WRWNW", ac._ALT_SAMPLE_ASIN]


def test_pipeline_keeps_only_steps_that_actually_work(monkeypatch):
    tools = [
        _tool("get_keyword_info", {"keywords": ARR, "country": STR}, ["keywords", "country"], "关键词基础指标"),
        _tool("find_related_keywords", {"keyword": STR, "country": STR}, ["keyword", "country"], "以词找词"),
    ]

    class Sess:
        async def __aenter__(self):
            return {}

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(ac._mcp, "session", lambda cfg: Sess())

    async def list_tools(state):
        return tools
    monkeypatch.setattr(ac._mcp, "list_tools", list_tools)

    async def call(state, name, args):
        if name == "find_related_keywords":
            raise ac._mcp.CustomSourceError("cycleFilter only supports last7days")
        return KW_INFO
    monkeypatch.setattr(ac._mcp, "call_tool", call)
    out = asyncio.run(ac.autoconfigure({"auth": {"mode": "query", "value": "k"}}, "yoga mat", "B0BDHWDR12", "US"))
    steps = out["source"]["capabilities"]["keyword_pipeline"]["steps"]
    assert [s["tool"] for s in steps] == ["get_keyword_info"]


def test_unknown_asin_says_so_instead_of_a_blank_card(monkeypatch):
    p = prov.CustomProvider({"id": "x", "name": "西柚", "url": "https://x", "capabilities": {
        "home_asin_pulse": {"tool": "get_asin_info", "args": {"asins": ["{asin}"]},
                            "fields": {"title": "entities[0].title", "price": "entities[0].price"}}}})

    async def call(spec, variables):
        return {"cost_credits": 0, "data": {"entities": []}, "status": 200}
    monkeypatch.setattr(p, "_call", call)
    out = asyncio.run(p.home_asin_pulse("B000000000", "US"))
    assert out["title"] is None and "查不到这个 ASIN" in out["error"]
