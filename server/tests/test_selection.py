"""选品分析（SOP）——用 2026-12-02 实测的 Sorftime 返回（已匿名化）钉住：

  * 解析：百分比保留百分数、-1 是没数据、0 是真实值、金额字段按站点币种原样；
  * 衍生指标：低评论销量占比、新品占比、同比、季节性、价格带，全部按样本手算核对；
  * 利润模型：每一项的来源标注 + 一组手算数字；缺采购价 / 汇率时如实列缺项；
  * 评分：0 值照常计分、红线一票否决、关键维度缺失判「数据不足」；
  * 数据源适配：筛选项翻成 Sorftime 参数（百分数）、分页在不满一页时停、说明文字不当数据；
  * 任务：后台跑完落盘、AI 不在线报告照样成立、可取消、重启后中断任务标失败；
  * 接口：参数校验、前端回传的候选行重新解析；导出 Markdown / Excel。
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from app.services.selection import engine, export, fx, parse, sop, source_sorftime, sources
from app.core.errors import ServiceError

FIX = Path(__file__).parent / "fixtures" / "selection"


def _fx(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


# ── 解析 ─────────────────────────────────────────────────────────────────────

def test_candidate_row_keeps_percent_numbers_and_flattens_balanced_season():
    c = parse.candidates(_fx("candidates_name"))[0]
    assert c["node_id"] == "3736921" and c["name"] == "Baking Mats"
    assert c["top100_units"] == 212756 and c["avg_price"] == 12.13
    assert c["top3_product_share"] == 23.69 and c["new3m_share"] == 2.99 and c["amazon_share"] == 9.77
    assert c["peak_season"] == ""              # "均衡" = 没有旺季


def test_minus_one_is_no_data_but_zero_is_real():
    assert parse.val(-1) is None and parse.val("-1") is None
    assert parse.val(0) == 0.0 and parse.num("0.00%") == 0.0
    assert parse.num(-53.9) == -53.9           # 增长率的负数是真实值
    c = parse.candidate({"node_id": "1", "amazon_owned_sales_share": "0.00%", "average_price": "-1"})
    assert c["amazon_share"] == 0.0 and c["avg_price"] is None


def test_category_report_shape():
    r = parse.category_report(_fx("category_report"))
    assert r["top100_units"] == 220300 and r["return_rate"] == 2.85
    assert r["avg_price"] == 11.91 and r["min_price"] == 0.0 and r["max_price"] == 35.99
    assert r["ratings_bands"][0] == {"range": "0-50", "upper": 50.0, "products": 12.0, "share": 3.87}
    assert r["forecast"][0] == {"month": "2月", "change": -6.06}
    shares = [b["share"] for b in r["brands"]]
    assert shares == sorted(shares, reverse=True) and r["brands"][0]["share"] == 11.99


def test_low_review_share_and_new_listing_stats_by_hand():
    r = parse.category_report(_fx("category_report"))
    # 0-50 3.87 + 51-100 1.35 + 101-150 0.28 + 151-200 0.34 + 201-250 4.39 + 251-300 2.04
    assert sop.low_review_share(r["ratings_bands"]) == pytest.approx(12.27)
    ext = parse.extended_report(_fx("extended_report"))
    s = sop.new_listing_stats(ext, "new6m")
    assert s["share"] == pytest.approx(157883 / 744921 * 100, abs=0.01)
    assert s["avg_units"] == pytest.approx(157883 / 12, abs=0.1) and s["products"] == 12


def test_category_trend_reads_the_flat_shape_sorftime_switched_to():
    """2026-12 Sorftime 把 category_trend 从 ["2024-12=306590", …] 换成扁平数组 [202412, 113552, …]（doc 没改），
    旧解析一条都认不出 → 选品分析的类目走势 / 同比一直空着（每周试调报「类目走势解析为空」）。样本是 12/16 真调的。"""
    from datetime import date
    trend = parse.category_trend(_fx("category_trend_flat"), today=date(2026, 12, 16))
    assert trend[0] == ("2024-12", 113552.0) and trend[-1] == ("2026-11", 90860.0)
    assert len(trend) == 24                                   # 2026-12 只过了半个月，去掉
    assert sop.yoy(trend) == round(((86727 + 90860 + 70390) - (93324 + 116916 + 109434)) / (93324 + 116916 + 109434) * 100, 1)


def test_category_trend_keeps_reading_the_old_string_shapes_and_drops_the_current_month():
    from datetime import date
    old = {"doc": {}, "data": ["2026-10=10", "202611=20", "2026-12=3", "bad", "2026-09=-1"]}
    assert parse.category_trend(old, today=date(2026, 12, 16)) == [("2026-10", 10.0), ("2026-11", 20.0)]
    assert parse.category_trend({"doc": {}, "data": ["2026-12=3"]}, today=date(2027, 1, 2)) == [("2026-12", 3.0)]
    assert parse.category_trend({"doc": {}, "data": {}}) == []


def test_trend_yoy_and_seasonality():
    trend = parse.category_trend(_fx("category_trend"))
    assert len(trend) == 24 and trend[0] == ("2024-12", 306590.0)
    now = 153054 + 177850 + 206871
    before = 132096 + 159162 + 219014
    assert sop.yoy(trend) == round((now - before) / before * 100, 1)
    kw = parse.keyword_trend(_fx("keyword_trend"))
    assert kw[0] == ("2021-03", 29857.0) and kw[-1][0] == "2026-10"
    season = sop.seasonality(kw)
    assert 11 in season["peaks"] and 12 in season["peaks"]
    assert season["ratio"] is not None and 1.5 < season["ratio"] < 3 and season["strong"] is False


def test_products_and_price_bands():
    prods = parse.products(_fx("category_products"))
    assert len(prods) == 100 and prods[0]["fba_fee"] == 4.23 and prods[0]["units"] == 21487
    bands = sop.price_bands(prods)
    assert len(bands) == 5 and sum(b["count"] for b in bands) == len([p for p in prods if p["price"]])
    assert sum(b["share"] for b in bands) == pytest.approx(100, abs=0.5)
    assert all(b["lo"] <= b["hi"] for b in bands)
    band = sop.main_band(bands, sop.DEFAULT_PROFILE)
    assert band["share"] == max(b["share"] for b in bands)
    # 用户的售价区间把这一档排除后，选区间内销量最高的那档
    lo = band["hi"] + 0.01
    other = sop.main_band(bands, {**sop.DEFAULT_PROFILE, "price_min": lo})
    assert other is not band and other["hi"] >= lo


def test_fba_fee_zero_means_not_fba():
    assert parse.products({"doc": {}, "data": [{"asin": "B0X", "fba_fee": 0, "price": 9}]})[0]["fba_fee"] is None


def test_keywords_customers_say_sourcing_patents():
    kd = parse.keyword_detail(_fx("keyword_detail"))
    assert kd["keyword_cn"] == "硅胶烘焙垫" and kd["cpo"] == 6.03 and kd["acos"] == 28.34 and kd["cpc"] == 0.85
    kws = parse.category_keywords(_fx("category_keywords"))
    assert kws[0]["search_volume"] >= kws[-1]["search_volume"] and kws[0]["kind"]
    say = parse.customers_say(_fx("customers_say"))
    assert say["topics"][0]["topic"] == "quality" and say["topics"][0]["negative"] == 74
    items = parse.sourcing(_fx("ali1688"))
    assert items and all(i["price_cny"] > 0 for i in items)
    pats = parse.patents(_fx("patents"))
    assert [p["publication_no"] for p in pats] == ["US20250000001A1", "US0000002B2"]
    assert "photo" not in pats[0]               # 签名图片一小时就过期，不存


def test_product_detail_node():
    payload = {"doc": {}, "data": {"sub_category": [["Baking Mats", "3736921", 879, "20261031"]]}}
    assert parse.node_of_product_detail(payload) == ("3736921", "Baking Mats")
    assert parse.node_of_product_detail({"doc": {}, "data": {}}) == ("", "")
    # 实测返回从大类排到细类：要的是最后那个细分类目，不是上级大类
    two = {"doc": {}, "data": {"sub_category": [["Sports & Outdoors", "3375251", "3120", "20261202"],
                                                ["Yoga Mats", "3422301", "8", "20261202"]]}}
    assert parse.node_of_product_detail(two) == ("3422301", "Yoga Mats")


def test_voc_aggregate():
    says = [{"topics": [{"topic": "quality", "mention": 100, "positive": 60, "negative": 40, "content": "a"}]},
            {"topics": [{"topic": "quality", "mention": 50, "positive": 40, "negative": 10, "content": "b"},
                        {"topic": "size", "mention": 20, "positive": 20, "negative": 0, "content": ""}]},
            {"topics": []}]
    agg = sop.voc_aggregate(says)
    assert agg["products_covered"] == 2
    q = agg["pains"][0]
    assert q["topic"] == "quality" and q["negative"] == 50 and q["neg_rate"] == pytest.approx(33.3) and q["products"] == 2
    assert [d["topic"] for d in agg["drivers"]] == ["quality", "size"]
    assert all(p["negative"] > 0 for p in agg["pains"])


def test_trimmed_median_drops_outliers():
    assert sop.trimmed_median([9, 10, 11, 12, 300]) == 10.5
    assert sop.trimmed_median([]) is None and sop.trimmed_median([0, -1]) is None


# ── 利润模型 ─────────────────────────────────────────────────────────────────

def _band(price=20.0, fba=5.0):
    return {"lo": 15.0, "hi": 25.0, "median_price": price, "median_fba": fba, "share": 40}


def test_profit_model_by_hand():
    prods = [{"units": u, "fba_fee": 5.0, "price": 20.0} for u in range(100, 0, -1)]
    out = sop.profit_model(profile=dict(sop.DEFAULT_PROFILE), band=_band(), all_products=prods,
                           purchase_cny_market=33.4, fx_cny_per_unit=6.68,
                           keyword={"cpo": 6.0}, return_rate=3.0, new6m_avg_units=40.0)
    by = {l["key"]: l for l in out["lines"]}
    assert by["price"]["value"] == 20.0 and by["price"]["basis"] == "实测"
    assert by["referral"]["value"] == 3.0
    assert by["purchase"]["value"] == pytest.approx(5.0) and by["purchase"]["basis"] == "估算"
    assert by["freight"]["value"] == 2.0                     # 5 × 0.4
    assert by["ads"]["value"] == pytest.approx(2.4)          # 6 × 40%
    assert by["returns"]["value"] == pytest.approx(0.225, abs=0.006)    # 3% × (5 + 5 × 0.5)，展示保留两位
    assert out["unit_profit"] == pytest.approx(20 - 3 - 5 - 5 - 2 - 2.4 - 0.225, abs=0.01)
    assert out["margin"] == pytest.approx(11.9, abs=0.05)
    low, base, high = out["scenarios"]
    # 月销 100..1：第 75–100 名 = 26..1 → 13.5；第 50–100 名 = 51..1 → 26；第 25–50 名 = 76..51 → 63.5
    assert (low["units"], base["units"], high["units"]) == (14, 26, 64)
    assert "仅参考" in base["note"]                            # 新品均值 40 只作参考，不当基准
    assert base["monthly_profit"] == pytest.approx(26 * out["unit_profit"], abs=1)
    assert out["first_batch_capital"] == round(26 * 2 * 7.0)  # 2 个月 × (采购 5 + 头程 2)
    assert out["payback_months"] == round(out["first_batch_capital"] / base["monthly_profit"], 1)
    assert out["ok"] is True and out["missing"] == []


def test_scenarios_use_new_listing_median_and_stay_ordered():
    from datetime import date
    today = date(2026, 12, 2)
    prods = [{"units": u, "fba_fee": 5.0, "price": 20.0, "online_date": "2015-01-01"} for u in range(1000, 0, -10)]
    # 一个爆款新品 + 三个普通新品：中位数不被爆款拉高
    for i, u in enumerate((90000, 300, 280, 260)):
        prods[60 + i] = {"units": u, "fba_fee": 5.0, "price": 20.0, "online_date": "2026-06-0%d" % (i + 1)}
    out = sop.profit_model(profile=dict(sop.DEFAULT_PROFILE), band=_band(), all_products=prods,
                           purchase_cny_market=33.4, fx_cny_per_unit=6.68, keyword={"cpo": 6.0}, return_rate=3.0,
                           new6m_avg_units=13157.0, today=today)
    low, base, high = (s["units"] for s in out["scenarios"])
    assert base == 290 and "4 个新品" in out["scenarios"][1]["note"]
    assert low <= base <= high

    # 新品全是爆款：基准封顶到乐观档，不会出现「基准比乐观高」
    for i in range(4):
        prods[60 + i]["units"] = 90000
    out = sop.profit_model(profile=dict(sop.DEFAULT_PROFILE), band=_band(), all_products=prods,
                           purchase_cny_market=33.4, fx_cny_per_unit=6.68, keyword={}, return_rate=3.0,
                           new6m_avg_units=None, today=today)
    low, base, high = (s["units"] for s in out["scenarios"])
    assert base == high and "封顶" in out["scenarios"][1]["note"]


def test_profit_model_user_values_win_and_missing_is_explicit():
    prof = {**sop.DEFAULT_PROFILE, "price": 30.0, "purchase_cny": 66.8, "freight": 1.5}
    out = sop.profit_model(profile=prof, band=_band(), all_products=[], purchase_cny_market=10,
                           fx_cny_per_unit=6.68, keyword={"cpc": 1.0, "click_conversion": 10.0},
                           return_rate=None, new6m_avg_units=None)
    by = {l["key"]: l for l in out["lines"]}
    assert by["price"]["basis"] == "用户" and by["purchase"]["value"] == pytest.approx(10.0)
    assert by["freight"]["value"] == 1.5 and by["freight"]["basis"] == "用户"
    assert by["ads"]["value"] == pytest.approx(1.0 / 0.10 * 0.4)
    assert by["returns"]["value"] is None
    no_fx = sop.profit_model(profile=dict(sop.DEFAULT_PROFILE), band=_band(), all_products=[],
                             purchase_cny_market=30, fx_cny_per_unit=None, keyword={}, return_rate=2,
                             new6m_avg_units=None)
    assert no_fx["ok"] is False and any("汇率" in m for m in no_fx["missing"]) and no_fx["margin"] is None
    no_src = sop.profit_model(profile=dict(sop.DEFAULT_PROFILE), band=_band(), all_products=[],
                              purchase_cny_market=None, fx_cny_per_unit=7, keyword={}, return_rate=2,
                              new6m_avg_units=None)
    assert any("采购价" in m for m in no_src["missing"])


# ── 评分 ─────────────────────────────────────────────────────────────────────

GOOD = {"top100_units": 50000, "search_volume": 100000, "top3_product_share": 20, "amazon_share": 0,
        "avg_reviews": 300, "low_review_share": 25, "new6m_share": 15, "category_yoy": 20, "keyword_yoy": 30,
        "season_ratio": 1.5, "margin": 35, "return_rate": 3, "china_share": 50, "recent_patents": 0}


def test_zero_values_score_not_skip():
    s = sop.score_report(GOOD, dict(sop.DEFAULT_PROFILE))
    comp = next(d for d in s["dims"] if d["key"] == "competition")
    amazon = next(p for p in comp["parts"] if p["label"] == "亚马逊自营占比")
    assert amazon["score"] == 100 and amazon["value"] == "0.0%"
    risk = next(d for d in s["dims"] if d["key"] == "risk")
    assert next(p for p in risk["parts"] if "专利" in p["label"])["score"] == 100
    assert s["verdict"] == "go" and s["total"] >= 70 and s["red_lines"] == []
    assert sop.candidate_score({"new3m_share": 0.0}, sop.DEFAULT_PROFILE)["parts"]["newcomer"] == 0.0


def test_red_line_vetoes_and_insufficient_data():
    s = sop.score_report({**GOOD, "margin": 5}, dict(sop.DEFAULT_PROFILE))
    assert s["verdict"] == "no" and s["red_lines"][0]["label"] == "基准毛利率"
    s = sop.score_report({**GOOD, "amazon_share": 51}, dict(sop.DEFAULT_PROFILE))
    assert s["verdict"] == "no" and any(r["key"] == "amazon_share" for r in s["red_lines"])
    missing = dict.fromkeys(GOOD)
    missing.update(margin=30, return_rate=2)
    s = sop.score_report(missing, dict(sop.DEFAULT_PROFILE))
    assert s["verdict"] == "insufficient"
    assert sop.score_report({**GOOD, "top100_units": None, "search_volume": None},
                            dict(sop.DEFAULT_PROFILE))["verdict"] == "insufficient"


def test_score_scale_helpers():
    assert sop.lin(20, 20, 70) == 100 and sop.lin(70, 20, 70) == 0 and sop.lin(45, 20, 70) == 50
    assert sop.lin(None, 1, 2) is None
    assert sop.log_score(10000, 1000, 100000) == 50 and sop.log_score(0, 1000, 100000) == 0


def test_profile_and_filter_validation():
    p = sop.merge_profile({"target_margin": "25", "voc_top": 3, "patents": False, "price": None, "junk": 1})
    assert p["target_margin"] == 25.0 and p["voc_top"] == 3 and p["patents"] is False and "junk" not in p
    with pytest.raises(ValueError):
        sop.merge_profile({"target_margin": 200})
    with pytest.raises(ValueError):
        sop.merge_profile({"price_min": 50, "price_max": 10})
    with pytest.raises(ValueError):
        sop.merge_profile({"ad_share": "abc"})
    f = sop.clean_filters({"top3_max": "50", "x": 1, "price_min": ""})
    assert f == {"top3_max": 50.0}
    with pytest.raises(ValueError):
        sop.clean_filters({"units_min": 10, "units_max": 5})


# ── 数据源适配 ───────────────────────────────────────────────────────────────

def test_uk_is_sent_as_gb_to_sorftime():
    from app.services.sorftime_service import normalize_args
    assert normalize_args({"amzSite": "UK", "keyword": "UK"}) == {"amz_site": "GB", "keyword": "UK"}
    assert normalize_args({"keyword_support_site": "uk"})["keyword_support_site"] == "GB"
    assert normalize_args({"site": "US"})["site"] == "US"


def _fake_safe_call(responses, calls):
    async def fake(_client, tool, args, _id=1):
        calls.append((tool, dict(args)))
        out = responses(tool, args)
        if isinstance(out, Exception):
            return tool, None, str(out)
        return tool, out, None
    return fake


def test_discover_maps_filters_and_stops_on_short_page(monkeypatch):
    from app.services import sorftime_service as st
    calls = []
    page = _fx("candidates_broad")           # 4 行，不满 20 → 只翻一页
    monkeypatch.setattr(st, "_safe_call", _fake_safe_call(lambda t, a: page, calls))
    s = source_sorftime.SorftimeSelection(client=None)
    items, errors = asyncio.run(s.discover("filter", "", "UK", {"top3_max": 50.0, "price_min": 15.5}, pages=3))
    assert len(items) == 4 and errors == []
    tool, args = calls[0]
    assert tool == "search_categories_broadly" and len(calls) == 1
    assert args["top3_product_sales_share_max"] == 50 and args["price_min"] == 15.5 and args["amz_site"] == "UK"
    assert s.spent() == 1


def test_prose_answer_is_not_data(monkeypatch):
    from app.services import sorftime_service as st
    monkeypatch.setattr(st, "_safe_call", _fake_safe_call(lambda t, a: "# 操作说明 …", []))
    s = source_sorftime.SorftimeSelection(client=None)
    data, err = asyncio.run(s._call("product_financial_analysis", {}))
    assert data is None and "不是数据" in err and s.spent() == 0


def test_estimate_cost():
    assert sources.estimate_cost({"voc_top": 8, "patents": True}) == 23 + 8 + 60
    assert sources.estimate_cost({"voc_top": 0, "patents": False}) == 23


# ── 任务 ─────────────────────────────────────────────────────────────────────

class FakeSession:
    def __init__(self, slow: bool = False):
        self.slow = slow
        self.calls = []

    def spent(self):
        return 42

    async def candidate_for(self, node, name, site):
        return parse.candidates(_fx("candidates_name"))[0]

    async def market(self, node, site):
        if self.slow:
            await asyncio.sleep(30)
        return ({"report": parse.category_report(_fx("category_report")),
                 "trend": parse.category_trend(_fx("category_trend")),
                 "extended": parse.extended_report(_fx("extended_report"))}, [])

    async def competitors(self, node, site):
        return parse.products(_fx("category_products")), None

    async def category_keywords(self, node, site):
        return parse.category_keywords(_fx("category_keywords")), None

    async def keyword(self, kw, site):
        return parse.keyword_detail(_fx("keyword_detail")), parse.keyword_trend(_fx("keyword_trend")), []

    async def voc(self, asins, site):
        say = parse.customers_say(_fx("customers_say"))
        return [{"asin": a, **say} for a in asins], []

    async def sourcing(self, term):
        assert term == "硅胶烘焙垫"                     # 用关键词的中文名去 1688 搜
        return parse.sourcing(_fx("ali1688")), None

    async def patents(self, kw):
        return parse.patents(_fx("patents")), None


@pytest.fixture
def iso(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services import cross_source
    from app.services import ai_synthesis_service as ai
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(engine, "_sem", None)
    monkeypatch.setattr(cross_source, "configured", lambda surface="market": [])

    async def rate(cur):
        return {"rate": 6.68, "currency": cur, "updated": "test", "stale": False}
    monkeypatch.setattr(fx, "cny_per", rate)

    async def no_brain(prompt, agent_retrieval=True):
        raise RuntimeError("AI 没有回答：主脑离线")
    monkeypatch.setattr(ai, "run_text_chain", no_brain)
    return tmp_path


def _use_session(monkeypatch, session):
    @asynccontextmanager
    async def fake_open(source, picked=()):
        yield session
    monkeypatch.setattr(sources, "open_session", fake_open)
    monkeypatch.setattr(sources, "primary", lambda: "sorftime")


def test_job_cross_only_when_all_sources(iso, monkeypatch):
    """数据源选「全部已接的」（默认）才交叉验证，主数据源那家排第一；选了某一家就跳过、不去扣别家的额度（ADR-0072）。"""
    from app.services import cross_source
    _use_session(monkeypatch, FakeSession())
    monkeypatch.setattr(cross_source, "configured", lambda surface="market": [
        {"id": "custom:helium10", "label": "Helium 10", "modes": ["keyword"]},
        {"id": "sorftime", "label": "Sorftime", "modes": ["keyword", "asin"]}])
    asked = []

    async def collect(ids, mode, query, site, on_done=None):
        asked.append(ids)
        return [{"source": i, "label": i, "metrics": {"search_volume": 1000}} for i in ids]
    monkeypatch.setattr(cross_source, "collect", collect)

    async def go(cross):
        meta = engine.create(node_id="3736921", name="Baking Mats", keyword="silicone baking mat", site="US",
                             profile=sop.merge_profile({}), candidate=None, cross=cross)
        await engine._tasks[meta["id"]]
        return engine.get(meta["id"])

    one = asyncio.run(go(False))
    step = next(s for s in one["steps"] if s["key"] == "cross")
    assert step["status"] == "skipped" and "全部已接的" in step["note"] and asked == []
    both = asyncio.run(go(True))
    step = next(s for s in both["steps"] if s["key"] == "cross")
    assert step["status"] == "ok" and asked == [["sorftime", "custom:helium10"]]
    # 全量跑时任务目录可能被别的用例改到共用位置：建的两条删掉，别让后面数任务的用例多数出两条
    assert engine.delete(one["id"]) and engine.delete(both["id"])


def test_job_runs_end_to_end_without_ai(iso, monkeypatch):
    _use_session(monkeypatch, FakeSession())

    async def go():
        meta = engine.create(node_id="3736921", name="Baking Mats", keyword="silicone baking mat", site="US",
                             profile=sop.merge_profile({}), candidate=None)
        await engine._tasks[meta["id"]]
        return meta["id"]

    jid = asyncio.run(go())
    job = engine.get(jid)
    assert job["status"] == "done", job.get("error")
    steps = {s["key"]: s["status"] for s in job["steps"]}
    assert steps["market"] == "ok" and steps["competition"] == "ok" and steps["keywords"] == "ok"
    assert steps["voc"] == "ok" and steps["profit"] == "ok" and steps["risk"] == "ok"
    assert steps["cross"] == "skipped" and steps["score"] == "ok" and steps["ai"] == "error"
    r = job["result"]
    assert r["score"]["verdict"] in ("go", "caution", "no") and r["score"]["total"] is not None
    assert r["ai"]["text"] == "" and "主脑" in r["ai"]["error"]          # AI 不在线，报告照样成立
    assert r["competition"]["china_share"] == 84.507042                  # 从候选行补齐
    assert r["profit"]["ok"] is True and r["profit"]["margin"] is not None
    assert r["risk"]["recent_patents"] == 1
    assert job["spent"] == 42 and job["verdict"] == r["score"]["verdict"]
    md = job["report_md"]
    assert "# 选品评估：Baking Mats（US）" in md and "## ⑤ 利润测算" in md and "没写成" in md
    xlsx = export.to_xlsx(r)
    assert xlsx[:2] == b"PK" and len(xlsx) > 5000
    page = export.to_html(r)                                             # 离线 HTML：自带样式、不连外网
    assert page.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in page
    assert "选品评估：Baking Mats" in page and "利润测算" in page and "这次没写成" in page
    assert "<svg" in page and "http://" not in page.split("<body>")[0] and "<script" not in page
    from app.routers import selection as router
    resp = router.download(jid, fmt="html", _user="t")
    assert resp.media_type.startswith("text/html") and resp.body.decode("utf-8") == page
    assert "filename*=UTF-8''selection-Baking-Mats-US.html" in resp.headers["content-disposition"]
    assert [m["id"] for m in engine.list_jobs()] == [jid]
    assert engine.delete(jid) and engine.get(jid) is None


def test_job_can_be_cancelled(iso, monkeypatch):
    _use_session(monkeypatch, FakeSession(slow=True))

    async def go():
        meta = engine.create(node_id="1", name="X", keyword="x", site="US", profile=sop.merge_profile({}))
        await asyncio.sleep(0.05)
        assert engine.cancel(meta["id"]) is True
        with pytest.raises(asyncio.CancelledError):
            await engine._tasks[meta["id"]]
        return meta["id"]

    jid = asyncio.run(go())
    job = engine.get(jid)
    assert job["status"] == "cancelled"
    assert all(s["status"] in ("skipped", "running") or s["key"] == "market" for s in job["steps"])
    assert not any(s["status"] == "pending" for s in job["steps"])


def test_interrupted_jobs_are_marked_failed_on_boot(iso):
    for base in (iso / "selection" / "a1", iso / "users" / "7" / "selection" / "b2"):
        base.mkdir(parents=True)
        (base / "meta.json").write_text(json.dumps({"id": base.name, "status": "running", "created_at": "x",
                                                     "steps": [{"key": "market", "status": "running"}]}), encoding="utf-8")
    assert engine.sweep_interrupted() == 2
    meta = json.loads((iso / "users" / "7" / "selection" / "b2" / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "failed" and "重启" in meta["error"] and meta["steps"][0]["status"] == "skipped"


def test_job_without_market_and_competitors_fails_with_reason(iso, monkeypatch):
    class Empty(FakeSession):
        async def market(self, node, site):
            return {"report": {}, "trend": [], "extended": {}}, ["category_report: 超时"]

        async def competitors(self, node, site):
            return [], "category_products 超时"

    _use_session(monkeypatch, Empty())

    async def go():
        meta = engine.create(node_id="1", name="X", keyword="x", site="US", profile=sop.merge_profile({}))
        await engine._tasks[meta["id"]]
        return meta["id"]

    job = engine.get(asyncio.run(go()))
    assert job["status"] == "failed" and "没法评估" in job["error"] and "超时" in job["error"]


# ── 接口 ─────────────────────────────────────────────────────────────────────

def test_router_validation_and_candidate_cleaning(iso, monkeypatch):
    from fastapi import HTTPException
    from app.routers import selection as r
    from app.services.selection import service as selsvc

    with pytest.raises((HTTPException, ServiceError)) as e:
        asyncio.run(r.discover(r.DiscoverReq(mode="filter", filters={}), _user="t"))
    assert e.value.status_code == 400
    with pytest.raises((HTTPException, ServiceError)):
        asyncio.run(r.discover(r.DiscoverReq(mode="name", query=""), _user="t"))
    with pytest.raises((HTTPException, ServiceError)):
        selsvc._site("XX")
    assert selsvc._site("gb") == "UK"
    cleaned = selsvc._clean_candidate({"node_id": "9", "name": "N", "amazon_share": "0", "score": 99, "evil": "x",
                                  "top100_units": "1,234"}, "9")
    assert cleaned["amazon_share"] == 0.0 and cleaned["top100_units"] == 1234.0
    assert "score" not in cleaned and "evil" not in cleaned
    assert selsvc._clean_candidate({"node_id": "8"}, "9") is None
    monkeypatch.setattr(sources, "primary", lambda: None)
    with pytest.raises((HTTPException, ServiceError)) as e:
        asyncio.run(r.create_job(r.JobReq(node_id="9"), _user="t"))
    assert "Sorftime" in e.value.detail
    with pytest.raises((HTTPException, ServiceError)):
        asyncio.run(r.create_job(r.JobReq(node_id="../etc"), _user="t"))


# ── 汇率 ─────────────────────────────────────────────────────────────────────

def test_fx_cache_stale_and_missing(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(fx, "_mem", {})
    calls = []

    async def ok():
        calls.append(1)
        return {"rates": {"CNY": 6.68, "GBP": 0.8, "JPY": 160.0}, "fetched_at": int(__import__("time").time()),
                "updated": "today"}

    monkeypatch.setattr(fx, "_fetch", ok)
    usd = asyncio.run(fx.cny_per("USD"))
    gbp = asyncio.run(fx.cny_per("GBP"))
    assert usd["rate"] == 6.68 and gbp["rate"] == pytest.approx(8.35) and usd["stale"] is False
    assert len(calls) == 1                               # 第二次走缓存
    assert (tmp_path / "fx_rates_cache.json").is_file()
    assert asyncio.run(fx.cny_per("XYZ"))["rate"] is None

    # 缓存过期 + 接口挂了：用旧汇率并标 stale
    old = json.loads((tmp_path / "fx_rates_cache.json").read_text(encoding="utf-8"))
    old["fetched_at"] = 0
    monkeypatch.setattr(fx, "_mem", dict(old))

    async def down():
        return None

    monkeypatch.setattr(fx, "_fetch", down)
    stale = asyncio.run(fx.cny_per("USD"))
    assert stale["rate"] == 6.68 and stale["stale"] is True

    # 从来没取到过：返回 None，不拿猜的数顶上
    monkeypatch.setattr(fx, "_mem", {})
    (tmp_path / "fx_rates_cache.json").unlink()
    assert asyncio.run(fx.cny_per("USD"))["rate"] is None
    assert fx.currency_of("uk") == "GBP" and fx.currency_of("JP") == "JPY" and fx.currency_of("??") == "USD"


def test_job_keeps_ai_text_with_provider(iso, monkeypatch):
    from app.services import ai_synthesis_service as ai
    _use_session(monkeypatch, FakeSession())
    seen = {}

    async def brain(prompt, agent_retrieval=True):
        seen["prompt"], seen["retrieval"] = prompt, agent_retrieval
        return "deepseek", "  ## 一句话结论\n谨慎  "            # 真实契约：(provider, text)

    monkeypatch.setattr(ai, "run_text_chain", brain)

    async def go():
        meta = engine.create(node_id="3736921", name="Baking Mats", keyword="silicone baking mat", site="US",
                             profile=sop.merge_profile({}))
        await engine._tasks[meta["id"]]
        return meta["id"]

    job = engine.get(asyncio.run(go()))
    assert job["result"]["ai"] == {"text": "## 一句话结论\n谨慎", "provider": "deepseek", "error": None}
    assert {s["key"]: s["status"] for s in job["steps"]}["ai"] == "ok"
    assert seen["retrieval"] is False and "不许改判" in seen["prompt"] and '"结论"' in seen["prompt"]
