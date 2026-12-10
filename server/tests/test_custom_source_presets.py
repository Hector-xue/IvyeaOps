"""认得的数据源（Helium 10 / 西柚）的看板能力提示：拿真实返回（2026-12-10 录的，裁到 3 行）走一遍
「自动配置按提示试 → 生成映射 → 看板按映射取数」，守的是数字口径对：

- Helium 10 Niche 的价格是美分 → 类目大盘里得是 23.47 这种美元，不能是 2347；
- 西柚 ABA 是周搜索量 → 趋势里换成月量级（×52/12）；
- 字段名通用别名对不上的（phrase、amazon_standard_identification_number、reportToDate）要对上。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict

import pytest

from app.services import custom_source_autoconfig as A
from app.services import custom_source_presets as PR
from app.services import custom_source_provider as P

FIX = Path(__file__).parent / "fixtures" / "custom_source_presets"
URLS = {"helium10": "https://mcp.helium10.com/mcp", "xydc-mcp": "https://mcp.xydc.com/mcp"}


def _payload(sid: str, tool: str) -> Any:
    return json.loads((FIX / f"{sid}__{tool}.json").read_text(encoding="utf-8"))


def _configure(monkeypatch, sid: str, cap: str) -> Dict[str, Any]:
    async def _call(state, tool, args):
        return _payload(sid, tool)

    monkeypatch.setattr(A._mcp, "call_tool", _call)
    rule = next(r for r in A._CAP_RULES if r["id"] == cap)
    tools = [{"name": h["tool"]} for h in PR.candidates(URLS[sid], cap)]
    v = P.template_vars(keyword="yoga mat", query="yoga mat", marketplace="US", top_n=30)
    res = asyncio.run(A._try_hints({"cfg": {"url": URLS[sid]}}, rule, tools, v, ""))
    assert res and res["ok"], (sid, cap, res)
    return res["spec"]


def _provider(monkeypatch, sid: str, cap: str, spec: Dict[str, Any]) -> P.CustomProvider:
    prov = P.CustomProvider({"id": sid, "name": sid, "url": URLS[sid], "capabilities": {cap: spec}})

    async def _call(spec_, variables):
        return _payload(sid, spec_["tool"])

    monkeypatch.setattr(prov, "_call", _call)
    return prov


def test_helium10_niche_prices_are_dollars_not_cents(monkeypatch):
    spec = _configure(monkeypatch, "helium10", "home_category")
    cat = asyncio.run(_provider(monkeypatch, "helium10", "home_category", spec).home_category("yoga mat", "US", "keyword"))
    assert not cat["error"]
    top = cat["top"][0]
    assert top["asin"] == "B01LP0U5X0" and top["price"] == 23.47
    assert top["est_sales"] == 13545 and top["bsr"] == 83          # 子体月销、大类排名
    assert 5 < cat["summary"]["avg_price"] < 100


def test_helium10_keyword_trend_and_extends(monkeypatch):
    spec = _configure(monkeypatch, "helium10", "home_keyword_trend_series")
    series, err = asyncio.run(_provider(monkeypatch, "helium10", "home_keyword_trend_series", spec)
                              .home_keyword_trend_series("yoga mat", "US"))
    assert not err and series[0] == ("2025-12-13", 448813.0)
    spec = _configure(monkeypatch, "helium10", "home_keyword_extends")
    rows, err = asyncio.run(_provider(monkeypatch, "helium10", "home_keyword_extends", spec)
                            .home_keyword_extends("yoga mat", "US"))
    assert not err and rows[0]["keyword"] == "yoga mat under 10 dollars" and rows[0]["monthly_search"] == 12


def test_helium10_market_metrics_from_niche_summary(monkeypatch):
    spec = _configure(monkeypatch, "helium10", "home_market_metrics")
    m = asyncio.run(_provider(monkeypatch, "helium10", "home_market_metrics", spec).home_market_metrics("yoga mat", "US"))
    assert not m["error"] and m["avg_price"] == 43.41


def test_xiyou_weekly_aba_trend_becomes_monthly(monkeypatch):
    spec = _configure(monkeypatch, "xydc-mcp", "home_keyword_trend_series")
    series, err = asyncio.run(_provider(monkeypatch, "xydc-mcp", "home_keyword_trend_series", spec)
                              .home_keyword_trend_series("yoga mat", "US"))
    assert not err
    day, value = series[0]
    assert day == "2025-12-13" and value == pytest.approx(138950 * 52 / 12, rel=1e-3)


def test_xiyou_related_keywords_and_keyword_asins(monkeypatch):
    spec = _configure(monkeypatch, "xydc-mcp", "home_keyword_extends")
    rows, err = asyncio.run(_provider(monkeypatch, "xydc-mcp", "home_keyword_extends", spec)
                            .home_keyword_extends("yoga mat", "US"))
    assert not err and rows[0]["keyword"] == "yoga mats"
    assert rows[0]["cpc"] == 1.53 and rows[0]["monthly_search"] == pytest.approx(6827 * 52 / 12, rel=1e-3)
    spec = _configure(monkeypatch, "xydc-mcp", "home_category")
    cat = asyncio.run(_provider(monkeypatch, "xydc-mcp", "home_category", spec).home_category("yoga mat", "US", "keyword"))
    top = cat["top"][0]
    assert top["asin"] == "B01LP0U5X0" and top["price"] == 23.47 and top["est_sales"] == 10000
    assert str(top["image"]).startswith("https://m.media-amazon.com/")


def test_unknown_endpoints_get_no_hints():
    assert PR.candidates("https://mcp.example.com/mcp", "home_category") == []


def test_presets_only_name_real_capabilities_and_fields():
    from app.services import custom_source_registry as R
    for host, caps in PR.PRESETS.items():
        assert "." in host and "/" not in host                   # 按域名认
        for cap, cands in caps.items():
            assert cap in R.CAPABILITIES, (host, cap)
            rule = next(r for r in A._CAP_RULES if r["id"] == cap)
            targets = set(rule.get("fields") or ()) | set(rule.get("row_fields") or ())
            for c in cands:
                assert c["tool"] and isinstance(c["args"], dict)
                assert ("rows" in c) == (rule["kind"] != "record") or ("rows" not in c and "record" not in c)
                assert set(c.get("fields") or {}) <= targets, (host, cap, c.get("fields"))


def test_row_fields_that_index_into_a_list_are_rejected():
    """整包被当成一行时字段路径会带 [0]：只取到一个点，必须判成没对上（西柚 ASIN 月订单那次）。"""
    rule = next(r for r in A._CAP_RULES if r["id"] == "home_product_trend_series")
    payload = {"cost_credits": 2, "status": 200,      # 和西柚真实返回一样的外壳（通用拆信封认不出）
               "data": {"asin": "B0X", "trends": [{"date": "2025-12", "orders": 3}, {"date": "2026-01", "orders": 5}]}}
    built = A._build_spec(rule, payload, "t", {}, "")
    assert not built["enough"]
    built = A._build_spec(rule, payload, "t", {}, "", {"rows": "data.trends"})
    assert built["enough"] and built["spec"]["rows"] == "data.trends"


def test_helium10_keyword_pulse_gets_suggested_bid(monkeypatch):
    payload = {"data": {"keywords": [{"phrase": "trail camera", "search_volume": 115116, "competing_products": 10000,
                                      "suggested_bid_usd": 2.26}]}, "error": None}   # 2026-12-10 真实返回裁剪

    async def _call(state, tool, args):
        assert tool == "analyze_keywords"
        return payload

    monkeypatch.setattr(A._mcp, "call_tool", _call)
    rule = next(r for r in A._CAP_RULES if r["id"] == "home_keyword_pulse")
    v = P.template_vars(keyword="trail camera", marketplace="US")
    res = asyncio.run(A._try_hints({"cfg": {"url": URLS["helium10"]}}, rule, [{"name": "analyze_keywords"}], v, ""))
    assert res and res["ok"]
    fields = res["spec"]["fields"]
    assert fields["recommended_cpc_bid"] == "suggested_bid_usd"
    assert "competition_index" not in fields                     # 竞品个数不是竞争指数
