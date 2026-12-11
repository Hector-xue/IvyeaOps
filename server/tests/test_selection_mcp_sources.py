"""Helium 10 / 西柚 的选品适配器 + Top-N 算类目报告 + 市场看板的补数（2026-12-10）。

返回形状照实调抄的（字段名、单位、嵌套层级），数字和商品是编的。
"""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Dict, List, Optional, Tuple


from app.services.selection import category_insight as ci
from app.services.selection import engine, sop, sources
from app.services.selection import source_helium10 as h10
from app.services.selection import source_xiyou as xy
from app.services.selection import topn

TODAY = date(2026, 12, 10)


def _p(asin: str, units: float, price: float = 20.0, brand: str = "A", reviews: float = 100,
       online: str = "2025-01-01", seller: str = "", delivery: str = "FBA") -> Dict[str, Any]:
    return {"asin": asin, "units": units, "price": price, "revenue": units * price, "brand": brand,
            "reviews": reviews, "rating": 4.5, "online_date": online, "seller": seller, "delivery": delivery}


# ── topn：Top-N 商品 → 类目报告 ────────────────────────────────────────────────

def test_report_shares_add_up_from_units():
    rows = [_p("A1", 500, brand="X", seller="Amazon"), _p("A2", 300, brand="X"), _p("A3", 100, brand="Y"),
            _p("A4", 60, brand="Z", reviews=20), _p("A5", 40, brand="W", reviews=5000)]
    rep = topn.report(rows, product_total=320)
    assert rep["top100_units"] == 1000
    assert rep["top3_product_share"] == 90.0                      # (500+300+100)/1000
    assert rep["top3_brand_share"] == 96.0                        # X 80 + Y 10 + Z 6
    assert rep["brands"][0] == {"name": "X", "products": 2.0, "units": 800.0, "new6m_products": 0.0, "share": 80.0}
    assert rep["amazon_share"] == 50.0                            # 卖家写着 Amazon 的那一个
    assert rep["product_total"] == 320
    low = sum(b["share"] for b in rep["ratings_bands"] if b["upper"] is not None and b["upper"] <= 300)
    assert low == 96.0                                            # 评论 ≤300 的：除了 5000 那个都是
    assert rep["top_n"][0]["n"] == 3 and rep["top_n"][0]["product"] == 90.0


def test_report_without_sellers_does_not_claim_zero_amazon_share():
    rep = topn.report([_p("A1", 10), _p("A2", 5)])
    assert rep["amazon_share"] is None and rep["top3_seller_share"] is None and rep["sellers"] == []


def test_tiers_split_by_listing_age():
    rows = [_p("N1", 100, online="2026-10-01"), _p("N2", 50, online="2026-07-01"), _p("O1", 850, online="2020-01-01")]
    ext = topn.tiers(rows, today=TODAY)
    assert ext["units"] == 1000
    assert ext["new3m"]["units"] == 100 and ext["new6m"]["units"] == 150 and ext["old12m"]["units"] == 850
    assert ext["fba"]["units"] == 1000


def test_monthly_averages_weekly_points():
    pts = [("2026-10-04", 100), ("2026-10-11", 200), ("2026-11-01", 300), ("bad", 5), ("2026-11-08", None)]
    assert topn.monthly(pts) == [("2026-10", 150.0), ("2026-11", 300.0)]
    assert topn.monthly(pts, "last") == [("2026-10", 200.0), ("2026-11", 300.0)]
    assert topn.monthly([("2026-10-04", 12)], scale=52 / 12) == [("2026-10", 52.0)]


def test_group_candidates_by_subcategory():
    rows = [{**_p("A1", 500), "node_id": "1", "node_name": "Cams"}, {**_p("A2", 100), "node_id": "1", "node_name": "Cams"},
            {**_p("B1", 900), "node_id": "2", "node_name": "Mounts"}, {**_p("C1", 5), "node_id": ""}]
    got = topn.group_candidates(rows)
    assert [c["node_id"] for c in got] == ["2", "1"]              # 按月销从高到低；没有类目的不收
    assert got[1]["top100_units"] == 600 and got[1]["sample"] == 2 and got[1]["name"] == "Cams"
    assert got[1]["top3_product_share"] is None                   # 两个商品算不出 Top3 集中度，不硬算


def test_group_candidates_counts_brand_new_listings():
    """上架不满一个月（0 个月）也是新品：以前写成 ``age or 99`` 会把 0 当成「读不出」。"""
    rows = [{**_p("A1", 100, online=date.today().isoformat()), "node_id": "1"},
            {**_p("A2", 100, online="2020-01-01"), "node_id": "1"}]
    assert topn.group_candidates(rows)[0]["new3m_share"] == 50.0


# ── Helium 10 ────────────────────────────────────────────────────────────────

H10_PRODUCTS = {"products": [
    {"amazon_standard_identification_number": "b0test0001", "title": "Cam", "brand": "Acme", "image_url": "i",
     "price": 9900, "child_monthly_sales": 1000, "monthly_sales": 1800, "child_monthly_revenue": 9900000,
     "reviews_rating": "4.5", "review_count": 800, "age": 1753171201, "fulfilled_by_amazon_fee": 1651,
     "variation_count": 6, "number_of_sellers": 3, "number_of_videos": 2, "buy_box_seller": "Amazon",
     "subcategories": [{"node_id": "1065836", "node_name": "Desk Lamps"}]},
    {"amazon_standard_identification_number": "B0TEST0002", "title": "Cam 2", "brand": "Bolt", "price": 4999,
     "child_monthly_sales": None, "monthly_sales": 200, "child_monthly_revenue": None, "review_count": 50,
     "subcategories": []},
]}


def test_h10_takes_the_most_specific_subcategory():
    data = {"products": [{"amazon_standard_identification_number": "B0TEST0003", "child_monthly_sales": 5,
                          "subcategories": [{"node_id": "1063498", "node_name": "Lighting", "subcategory_best_sellers_rank": 219},
                                            {"node_id": "1065836", "node_name": "Desk Lamps",
                                             "subcategory_best_sellers_rank": 7}]}]}
    assert h10.product_rows(data)[0]["node_id"] == "1065836"


def test_h10_rows_convert_cents_and_use_child_sales():
    rows = h10.product_rows(H10_PRODUCTS)
    a, b = rows
    assert a["asin"] == "B0TEST0001" and a["price"] == 99.0 and a["fba_fee"] == 16.51 and a["revenue"] == 99000.0
    assert a["units"] == 1000                                     # 子体销量，不是父体 1800
    assert a["online_date"] == "2025-07-22" and a["seller"] == "Amazon" and a["video"] is True
    assert a["node_id"] == "1065836" and a["node_name"] == "Desk Lamps"
    assert b["units"] == 200 and b["node_id"] == ""               # 没有子体销量才退回父体


class _FakeSession:
    """McpSession 的替身：按工具名回固定数据，记下每次调用。"""

    def __init__(self, answers: Dict[str, Any]) -> None:
        self.answers, self.calls_made = answers, []
        self.calls: List[Dict[str, Any]] = []

    async def call(self, tool: str, args: Dict[str, Any], timeout: Optional[float] = None) -> Tuple[Any, Optional[str]]:
        self.calls_made.append((tool, args))
        self.timeouts = {**getattr(self, "timeouts", {}), tool: timeout}
        ans = self.answers.get(tool)
        return (ans, None) if ans is not None else (None, f"{tool} 没数据")

    async def many(self, jobs):
        return [await self.call(t, a) for t, a in jobs]

    def spent(self) -> int:
        return len(self.calls_made)


def test_h10_market_and_competitors_share_one_top100_call():
    fake = _FakeSession({"search_products": H10_PRODUCTS})
    s = h10.Helium10Selection(fake)
    market, errs = asyncio.run(s.market("1065836", "US"))
    comps, err = asyncio.run(s.competitors("1065836", "US"))
    assert [t for t, _ in fake.calls_made] == ["search_products"]
    args = fake.calls_made[0][1]
    assert args["filters"] == {"category": ["1065836"]} and args["sort_by"] == "-child_monthly_sales"
    assert market["report"]["top100_units"] == 1200 and market["trend"] == []
    assert any("没有类目销量的按月历史" in e for e in errs)          # 没有的照实说，不留空壳
    assert len(comps) == 2 and err is None


def test_h10_discover_maps_price_to_cents_and_filters_categories_after_grouping():
    fake = _FakeSession({"search_products": H10_PRODUCTS})
    s = h10.Helium10Selection(fake)
    items, notes = asyncio.run(s.discover("name", "desk lamp", "US", {"price_min": 15.5, "units_min": 500}))
    cond = fake.calls_made[0][1]["filters"]
    assert cond == {"price_from": 1550, "title_include_keyword": "desk lamp"}
    assert [c["node_id"] for c in items] == ["1065836"] and notes and "归并" in notes[0]
    items, _ = asyncio.run(s.discover("name", "desk lamp", "US", {"units_min": 5000}))
    assert items == []                                            # 类目级条件在归并后过滤


# ── 西柚 ─────────────────────────────────────────────────────────────────────

XY_CATEGORY = {"list": [{
    "categoryId": "us_202609_50P_test01", "categoryName": {"original": "Desk Lamps", "translated": "台灯"},
    "primaryAsinCount": 1359, "sales": {"value": 100000, "yoy": {"rate": "-0.3431"}},
    "salesRevenue": {"value": "9000000.00"},
    "salesTrend": {"trends": [{"localDate": "2026-10-01", "sales": {"value": 110000}},
                              {"localDate": "2026-11-01", "sales": {"value": 100000}}]},
}]}
XY_PRODUCTS = {"list": [
    {"primaryAsin": "b0xy000001", "title": "T", "brand": "Acme", "imageUrl": "i", "priceDistribution": {"value": "93.05"},
     "sales": {"value": 600}, "salesRevenue": {"value": "55830.00"}, "stars": "4.5", "ratings": 872,
     "streetDate": "2025-07-22", "fulfillmentType": "FBA"},
    {"primaryAsin": "B0XY000002", "title": "U", "brand": "Bolt", "priceDistribution": {"value": "79.00"},
     "sales": {"value": 400}, "salesRevenue": {"value": "31600.00"}, "ratings": 50, "streetDate": "2026-11-01"},
], "total": 620}


def test_xiyou_candidate_is_whole_category_and_derives_avg_price():
    c = xy.candidate_row(XY_CATEGORY["list"][0])
    assert c["node_id"] == "us_202609_50P_test01" and c["name"] == "Desk Lamps（台灯）"
    assert c["top100_units"] == 100000 and c["avg_price"] == 90.0 and c["units_yoy"] == -34.3
    assert c["top3_product_share"] is None                       # 类目搜索里没有，不编


def test_xiyou_market_uses_category_trend_and_top100_report():
    fake = _FakeSession({"search_market_insight_categories": XY_CATEGORY, "search_products": XY_PRODUCTS})
    s = xy.XiyouSelection(fake)
    market, errs = asyncio.run(s.market("us_202609_50P_test01", "US"))
    assert errs == []
    assert market["trend"] == [("2026-10", 110000.0), ("2026-11", 100000.0)]
    rep = market["report"]
    assert rep["top100_units"] == 1000 and rep["product_total"] == 1359 and rep["top3_product_share"] == 100.0
    assert rep["amazon_share"] is None                            # 西柚商品行没有卖家名
    cat_args = fake.calls_made[0][1]
    assert cat_args["filters"] == {"categoryIds": ["us_202609_50P_test01"]} and cat_args["pageSize"] == 1
    comps, _ = asyncio.run(s.competitors("us_202609_50P_test01", "US"))
    assert [c["asin"] for c in comps] == ["B0XY000001", "B0XY000002"] and comps[0]["delivery"] == "FBA"
    assert [t for t, _ in fake.calls_made].count("search_products") == 1


def test_xiyou_fills_fba_fee_for_top_sellers_only():
    info = {"entities": [{"asin": "B0XY000001", "fbaFee": "7.57"}, {"asin": "B0XY000002", "fbaFee": "0"}]}
    fake = _FakeSession({"search_products": XY_PRODUCTS, "get_asin_info": info})
    s = xy.XiyouSelection(fake)
    comps, _ = asyncio.run(s.competitors("us_202609_50P_test01", "US"))
    assert comps[0]["fba_fee"] == 7.57 and comps[1]["fba_fee"] is None      # 0 = 不走 FBA，不当成「FBA 费 0」
    asked = next(a for t, a in fake.calls_made if t == "get_asin_info")["asins"]
    assert asked == ["B0XY000001", "B0XY000002"] and len(asked) <= xy.FBA_TOP


def test_candidate_score_needs_more_than_demand():
    from app.services.selection import sop

    only_units = sop.candidate_score({"top100_units": 100000}, sop.DEFAULT_PROFILE)
    assert only_units["score"] is None and any("不打机会分" in n for n in only_units["notes"])
    two = sop.candidate_score({"top100_units": 100000, "top3_product_share": 30}, sop.DEFAULT_PROFILE)
    assert two["score"] is not None


def test_xiyou_discover_sends_sales_range_and_reports_unused_filters():
    fake = _FakeSession({"search_market_insight_categories": XY_CATEGORY})
    s = xy.XiyouSelection(fake)
    items, notes = asyncio.run(s.discover("filter", "", "US", {"units_min": 3000, "price_max": 50, "top3_max": 60}))
    args = fake.calls_made[0][1]
    assert args["rangeFilters"] == {"sales": [{"min": 3000}]} and args["query"] == ""
    assert items == []                                            # 均价 90 > 50：取回来再过滤
    assert notes and "没用上" in notes[0]


def test_xiyou_keyword_turns_weekly_volume_into_monthly():
    aba = {"entities": [{"searchTerm": "cam", "searchTermZh": "相机", "trends": [
        {"reportFromDate": "2026-11-01", "weeklySearchVolume": 1200, "searchFrequencyRank": 3000,
         "topAsins": [{"clickShare": "0.1", "conversionShare": "0.05"}, {"clickShare": "0.05", "conversionShare": "0.05"}]},
        {"reportFromDate": "2026-11-08", "weeklySearchVolume": 1200}]}]}
    info = {"list": [{"searchTerm": "cam", "abaReport": {"weeklySearchVolume": 1200}, "costPerClick": {"value": "1.5"}}]}
    fake = _FakeSession({"get_keyword_info": info, "get_keyword_aba_trends": aba})
    detail, trend, errs = asyncio.run(xy.XiyouSelection(fake).keyword("cam", "US"))
    assert trend[-1] == ("2026-11", 5200.0)                       # 周 1200 × 52/12
    assert detail["keyword_cn"] == "相机" and detail["cpc"] == 1.5
    assert sum(1 for t, _ in fake.calls_made if t == "get_keyword_aba_trends") == 2   # 一次最多 52 周，两年分两段


# ── 市场看板：提示表后来补的，已配好的源也用得上 ─────────────────────────────────

def test_runtime_spec_layers_new_keys_onto_stored_config():
    from app.services import custom_source_presets as presets

    stored = {"tool": "search_niche_by_keyword", "record": "data.summary", "args": {}, "fields": {"x": "y"}}
    got = presets.runtime_spec("https://mcp.helium10.com/mcp", "home_market_metrics", stored)
    assert got["fields"] == {"x": "y", "avg_price": "average_price"}   # 已存的映射不动，没映射的补上
    pinned = {**stored, "fields": {"avg_price": "my.own.path"}}
    assert presets.runtime_spec("https://mcp.helium10.com/mcp", "home_market_metrics",
                                pinned)["fields"] == {"avg_price": "my.own.path"}
    assert got["totals"]["sum"] == {"total_sales": "child_monthly_sales"} and got["also"]
    other = {"tool": "something_else", "fields": {}}
    assert presets.runtime_spec("https://mcp.helium10.com/mcp", "home_market_metrics", other) is other


def test_runtime_spec_fills_missing_capability_only_when_complete():
    from app.services import custom_source_presets as presets

    got = presets.runtime_spec("https://mcp.xydc.com/mcp", "home_market_sales_series", None)
    assert got["tool"] == "search_market_insight_categories" and got["row_fields"]["day"] == "localDate"
    assert presets.runtime_spec("https://mcp.helium10.com/mcp", "home_market_sales_series", None) is None


def test_provider_sums_rows_and_fills_gaps_from_extra_tools(monkeypatch):
    from app.services import custom_source_provider as cp

    niche = {"data": {"summary": {"average_price": 103.5},
                      "niche_products": [{"child_monthly_sales": 600}, {"child_monthly_sales": 400.4}, {}]}}
    kw = {"data": {"keywords": [{"search_volume": 115116}]}}
    cfg = {"id": "custom:h10", "url": "https://mcp.helium10.com/mcp", "capabilities": {"home_market_metrics": {
        "tool": "search_niche_by_keyword", "record": "data.summary", "args": {}, "fields": {}}}}
    p = cp.CustomProvider(cfg)

    async def fake_call(spec, variables):
        return niche if spec["tool"] == "search_niche_by_keyword" else kw
    monkeypatch.setattr(p, "_call", fake_call)
    m = asyncio.run(p.home_market_metrics("cam", "US"))
    assert m["total_sales"] == 1000.4 and m["avg_price"] == 103.5 and m["search_volume"] == 115116


def test_map_fields_per_divides_two_fields():
    from app.services.custom_source_provider import map_fields

    row = {"salesRevenue": {"value": "9000.00"}, "sales": {"value": 100}}
    assert map_fields(row, {"avg_price": {"path": "salesRevenue.value", "per": "sales.value"}}) == {"avg_price": 90.0}
    assert map_fields({"sales": {"value": 0}}, {"avg_price": {"path": "x", "per": "sales.value"}})["avg_price"] is None


def test_backfill_writes_category_sales_without_wiping_search_volume(monkeypatch, tmp_path):
    from app.services.watchlist import market, store

    monkeypatch.setattr(store, "db_path", lambda: str(tmp_path / "home.sqlite3"))

    class P:
        def has(self, cap):
            return cap == "home_market_sales_series"

        async def home_keyword_trend_series(self, q, m):
            return [("2026-10-01", 5000.0)], None

        async def home_market_sales_series(self, q, m):
            return [("2026-10-01", 90000.0), ("2026-11-01", 80000.0)], None

        async def home_product_trend_series(self, a, m):
            return [], None
    monkeypatch.setattr(market, "custom", lambda s: P())
    monkeypatch.setattr(market, "data_source", lambda v: "custom:xy")
    with store.connect() as conn:                                 # 先有一条当天采到的均价：导入历史不能把它清掉
        conn.execute("INSERT INTO home_market_snapshot (query_key,marketplace,data_source,day,ts,avg_price) "
                     "VALUES (?,?,?,?,?,?)", (store.source_key("custom:xy", "cam"), "US", "custom:xy",
                                              "2026-10-01", 1, 42.0))
    out = asyncio.run(market.backfill_history("cam", "US", "custom:xy"))
    assert out["market_points"] == 3
    with store.connect() as conn:
        rows = {r["day"]: (r["search_volume"], r["total_sales"], r["avg_price"]) for r in conn.execute(
            "SELECT day, search_volume, total_sales, avg_price FROM home_market_snapshot")}
    assert rows["2026-10-01"] == (5000.0, 90000.0, 42.0)          # 同一天三列都在，后写的没把先写的清掉
    assert rows["2026-11-01"] == (None, 80000.0, None)


# ── 西柚「类目洞察」附加项（2026-12-10；形状照实调抄，数字编的）──────────────────────

def _m(value, yoy_rate=None, yoy_amount=None):
    return {"value": value, "mom": None, "yoy": {"rate": yoy_rate, "amount": yoy_amount}}


XY_ASIN_COMP = {"summary": {"month": "2026-11", "activePrimaryAsinCount": _m(400, -0.25), "cr10": _m(0.3, None, 0.05),
                            "k80": _m(60), "k80Share": _m(0.15)}, "trends": []}
XY_BRAND_COMP = {"summary": {"month": "2026-11", "activeBrandCount": _m(80, 0.1), "cr5": _m(0.5, None, -0.02),
                             "k80": _m(10), "k80Share": _m(0.125)}, "trends": []}
XY_NEWREL = {"summary": {"asinCount": {"value": 20}, "asinCountRatio": {"value": "0.05"},
                         "salesRatio": {"value": "0.04", "mom": {"amount": "-0.01"}}},
             "list": [{"streetDate": "2026-06-01"}, {"streetDate": "2026-09-01"}, {"streetDate": ""}]}
XY_REVIEW = {"ratingsTrends": [
    {"ratings": {"min": 0, "max": 50}, "primaryAsinCount": {"ratio": "0.5"}, "sales": {"ratio": "0.2"}},
    {"ratings": {"min": 50, "max": 100}, "primaryAsinCount": {"ratio": "0.2"}, "sales": {"ratio": "0.1"}},
    {"ratings": {"min": 100, "max": None}, "primaryAsinCount": {"ratio": "0.3"}, "sales": {"ratio": "0.7"}}],
    "starsTrends": [{"stars": "3.9", "sales": {"ratio": "0.1"}}, {"stars": "4.4", "sales": {"ratio": "0.5"}},
                    {"stars": "4.5", "sales": {"ratio": "0.3"}}, {"stars": "5", "sales": {"ratio": "0.1"}}],
    "distribution": []}
XY_SEASON = {"isSeasonal": True, "avgMonthlySales": {"peakToOffRatio": "2.5"},
             "monthInfos": [{"month": 1, "seasonType": "off"}, {"month": 7, "seasonType": "shoulder"},
                            {"month": 11, "seasonType": "peak"}, {"month": 12, "seasonType": "peak"}]}
XY_CAT_KW = {"list": [{"searchTerm": {"original": "desk lamp", "translated": "台灯"}, "searchVolume": 9000,
                       "cpc": {"value": "1.20"}, "adjustedClickConversionRate": "0.1234"},
                      {"searchTerm": {"original": "led desk lamp for office", "translated": ""}, "searchVolume": 30000,
                       "cpc": {"value": "0.80"}, "adjustedClickConversionRate": None},
                      {"searchTerm": {"original": ""}}]}
XY_GEN = {"resourceId": "res01", "status": "success", "errorMessage": ""}


def test_xiyou_insight_parses_real_shapes():
    d = xy.insight_from(XY_ASIN_COMP, XY_BRAND_COMP, XY_NEWREL, XY_REVIEW, XY_SEASON, TODAY)
    assert d["month"] == "2026-11"
    assert d["product"] == {"count": 400, "count_yoy": -25.0, "cr10": 30.0, "cr10_yoy_pp": 5.0, "k80": 60, "k80_share": 15.0}
    assert d["brand"] == {"count": 80, "count_yoy": 10.0, "cr5": 50.0, "cr5_yoy_pp": -2.0, "k80": 10}
    nr = d["new_release"]
    assert nr["sales_share"] == 4.0 and nr["count_share"] == 5.0 and nr["sales_share_mom_pp"] == -1.0
    assert "3~6 个月" in nr["basis"]                              # 9-01→12-10 是 3 个月，6-01 是 6 个月；空日期不算
    assert d["ratings"][2] == {"lo": 100, "hi": None, "count_share": 30.0, "sales_share": 70.0}
    assert d["stars"] == {"ge45_sales_share": 40.0, "lt40_sales_share": 10.0}
    assert d["season"] == {"seasonal": True, "peak_months": [11, 12], "off_months": [1], "peak_off_ratio": 2.5}


def test_xiyou_insight_missing_parts_stay_empty_not_zero():
    d = xy.insight_from(None, {}, None, {"ratingsTrends": []}, {"error": "x"}, TODAY)
    assert d["product"] == {} and d["brand"] == {} and d["new_release"] == {} and d["stars"] == {} and d["season"] == {}
    assert ci.view(d)["rows"] == []


def test_insight_view_rows_and_rating_threshold():
    d = xy.insight_from(XY_ASIN_COMP, XY_BRAND_COMP, XY_NEWREL, XY_REVIEW, XY_SEASON, TODAY)
    rows = {r["label"]: r for r in ci.view(d)["rows"]}
    assert rows["前 5 品牌销量占比（CR5）"]["value"] == "50.0%" and "-2.0 个百分点" in rows["前 5 品牌销量占比（CR5）"]["note"]
    assert rows["评分数不到 100 的商品销量占比"]["value"] == "30.0%"     # 20% + 10%（分档上沿 ≤100 的两档）
    assert rows["旺季"]["value"] == "11 月、12 月" and rows["旺季 / 淡季月均销量"]["value"] == "2.5 倍"
    facts = ci.facts(ci.view(d))
    assert facts["统计月份"] == "2026-11" and facts["品牌·活跃品牌数"].startswith("80")
    # 分档里没有 100 这条线就不硬算
    assert ci.low_rating_sales_share([{"lo": 0, "hi": 300, "sales_share": 40.0}]) is None
    # 判不出季节性：照实写，不说成「全年平稳」
    flat = ci.view({"season": {"seasonal": False}})["rows"]
    assert flat[0]["value"] == "没判出明显季节性" and "不等于全年需求平稳" in flat[0]["note"]


def test_xiyou_category_keyword_rows():
    rows = xy.category_keyword_rows(XY_CAT_KW)
    assert [r["keyword"] for r in rows] == ["desk lamp", "led desk lamp for office"]
    assert rows[0]["keyword_cn"] == "台灯" and rows[0]["click_conversion"] == 12.34 and rows[0]["cpc"] == 1.2
    assert rows[1]["words"] == 5.0 and rows[1]["click_conversion"] is None


def _insight_fake(**over):
    return _FakeSession({"generate_category_insight_resource": XY_GEN, "get_category_asin_competition": XY_ASIN_COMP,
                         "get_category_brand_competition": XY_BRAND_COMP, "get_category_seasonality": XY_SEASON,
                         "get_category_new_release_opportunity_trends": XY_NEWREL,
                         "get_category_review_analysis": XY_REVIEW, "get_category_keywords": XY_CAT_KW, **over})


def test_xiyou_insight_generates_resource_once_and_reuses_it():
    fake = _insight_fake()
    s = xy.XiyouSelection(fake, (xy.OPT_INSIGHT,))
    data, errs = asyncio.run(s.category_insight("us_test01", "US"))
    kws, kerr = asyncio.run(s.category_keywords("us_test01", "US"))
    assert errs == [] and kerr is None and data["brand"]["cr5"] == 50.0
    tools = [t for t, _ in fake.calls_made]
    assert tools.count("generate_category_insight_resource") == 1          # 每次生成都扣 500：同一类目只生成一次
    assert fake.timeouts["generate_category_insight_resource"] == xy.INSIGHT_TIMEOUT_S   # 服务端最长等 5 分钟
    assert all(a.get("resourceId") == "res01" for t, a in fake.calls_made if t.startswith("get_category_"))
    review = next(a for t, a in fake.calls_made if t == "get_category_review_analysis")["cycleFilter"]
    assert review["startDate"][8:] == "01" and review["startDate"][:7] == review["endDate"][:7]   # 同一自然月
    assert "get_category_price_segment_trends" not in tools                # 价格带按月数收费且 Top100 能算，不取
    assert [k["keyword"] for k in kws] == ["led desk lamp for office", "desk lamp"]   # 按搜索量排
    assert "find_related_keywords" not in tools


def test_xiyou_insight_retries_previous_month_when_latest_not_ready():
    fake = _insight_fake(get_category_review_analysis=None)
    s = xy.XiyouSelection(fake, (xy.OPT_INSIGHT,))
    data, errs = asyncio.run(s.category_insight("us_test01", "US"))
    starts = [a["cycleFilter"]["startDate"] for t, a in fake.calls_made if t == "get_category_review_analysis"]
    assert len(starts) == 2 and starts[1] < starts[0]                      # 退一个月再试一次就停
    assert data["ratings"] == [] and data["brand"]["cr5"] == 50.0 and len(errs) == 1


def test_xiyou_without_option_never_spends_on_insight():
    fake = _insight_fake(find_related_keywords={"list": []})
    s = xy.XiyouSelection(fake)
    s._names["us_test01"] = "Desk Lamps"
    data, errs = asyncio.run(s.category_insight("us_test01", "US"))
    asyncio.run(s.category_keywords("us_test01", "US"))
    tools = [t for t, _ in fake.calls_made]
    assert data == {} and errs and "generate_category_insight_resource" not in tools
    assert "find_related_keywords" in tools


def test_xiyou_failed_resource_is_reported_and_keywords_fall_back():
    fake = _insight_fake(generate_category_insight_resource={"resourceId": "", "status": "failed",
                                                             "errorMessage": "类目不可用"},
                         find_related_keywords={"list": []})
    s = xy.XiyouSelection(fake, (xy.OPT_INSIGHT,))
    s._names["us_test01"] = "Desk Lamps"
    data, errs = asyncio.run(s.category_insight("us_test01", "US"))
    asyncio.run(s.category_keywords("us_test01", "US"))
    tools = [t for t, _ in fake.calls_made]
    assert data == {} and "类目不可用" in errs[0]
    assert tools.count("generate_category_insight_resource") == 1          # 失败也记住，不在同一次评估里重扣
    assert "find_related_keywords" in tools and "get_category_keywords" not in tools


# ── 附加项：注册表 / 估算 / 步骤 / 画像 ────────────────────────────────────────

def test_options_unlock_capability_and_cost_only_when_ticked():
    assert "category_insight" not in sources.capabilities_for("xiyou")
    assert "category_insight" in sources.capabilities_for("xiyou", ["category_insight"])
    # 别家没有这个附加项：勾了也不解锁、不加钱
    assert "category_insight" not in sources.capabilities_for("sorftime", ["category_insight"])
    base = sources.estimate_cost({}, "xiyou")
    assert sources.estimate_cost({"options": ["category_insight"]}, "xiyou") == base + 550
    assert sources.estimate_cost({"options": ["category_insight"]}, "sorftime") == sources.estimate_cost({}, "sorftime")
    d = sources.describe("xiyou")
    assert d["options"][0]["key"] == "category_insight" and d["options"][0]["cost"] == 550
    cap = next(c for c in d["capabilities"] if c["key"] == "category_insight")
    assert cap["ok"] is False and cap["option"] == "category_insight"
    assert not any("买家声音要" in n for n in d["notes"])                   # 西柚没有评论内容，别再写能花钱买到


def test_insight_step_only_when_capability_present():
    keys = [s["key"] for s in engine.steps_for(sources.capabilities_for("xiyou"))]
    assert "insight" not in keys and keys[0] == "market"
    keys = [s["key"] for s in engine.steps_for(sources.capabilities_for("xiyou", ["category_insight"]))]
    assert keys.index("insight") == keys.index("competition") + 1


def test_profile_options_are_sanitized():
    p = sop.merge_profile({"options": ["category_insight", "category_insight", 3, " ", "x" * 99]})
    assert p["options"] == ["category_insight", "x" * 40]
    assert sop.merge_profile({"options": "category_insight"})["options"] == []
    assert sop.merge_profile({})["options"] == []
