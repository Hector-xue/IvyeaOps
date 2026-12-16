"""统一报告引擎（insight）：纯函数口径、各报告离线端到端、任务生命周期、路由与智能体桥接。

数据：tests/fixtures/insight 是 2026-12-02 真调 Sorftime 录下来的（关键词 yoga mat、ASIN B07H9PZGSP、US 站），
评论只留 40 条且抹掉了买家名。假会话按「工具名 + 区分参数」回放，AI 用假的，日期固定在 2026-12-02。
"""
from __future__ import annotations

import asyncio
import os
import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.services import sorftime_service as st
from app.services.insight import ai, bridge, doc as D, fetch, jobs, kinds, metrics as M

kinds.load()
from app.services.insight import deep, playbook  # noqa: E402  (load 之后再拿模块)

FIX = Path(__file__).parent / "fixtures" / "insight"
TODAY = date(2026, 12, 2)


def fixture_key(tool: str, args: Dict[str, Any]) -> str:
    parts = [tool]
    if tool == "product_trend":
        parts.append(("daily_" if args.get("period") == "Daily" else "") + str(args.get("type") or "SalesVolume"))
    if args.get("review_type") and args["review_type"] != "Both":
        parts.append(args["review_type"])
    if int(args.get("page") or 1) > 1:
        parts.append(f"p{args['page']}")
    return "__".join(parts)


class FakeSession(fetch.Session):
    log: List[Dict[str, Any]] = []

    def __init__(self) -> None:
        super().__init__(None)

    async def call(self, tool: str, args: Dict[str, Any]):
        FakeSession.log.append({"tool": tool, "args": args})
        path = FIX / f"{fixture_key(tool, args)}.json"
        ok = path.exists()
        self.calls.append({"tool": tool, "ok": ok, "cost": fetch.COST.get(tool, 0) if ok else 0,
                           "error": None if ok else "no fixture"})
        if not ok:
            return None, f"{tool}: no fixture"
        return st.unwrap(json.loads(path.read_text(encoding="utf-8"))), None


async def fake_interpret(task, structure, facts, *, limit=900, agent=""):
    return {"text": "## 一句话结论\n测试解读", "provider": "fake", "error": None}


async def fake_structured(task, schema, payload, **kw):
    if "reviews" in payload:
        rv = payload["reviews"]
        neg = rv[0]["id"].startswith("n")
        topics = ["耐用性", "异味", "太滑"] if neg else ["厚实舒适", "性价比"]
        tags = {r["id"]: [topics[i % len(topics)]] for i, r in enumerate(rv)}
        tags[rv[0]["id"]] = [topics[0], "AI 编出来的主题"]      # 不在 topics 里：必须丢掉
        tags["n999" if neg else "p999"] = [topics[0]]           # 不存在的编号：必须丢掉
        return {"data": {"topics": topics, "tags": tags}, "provider": "fake", "error": None}
    return {"data": {"title": "Gaiam Thick Yoga Mat Non Slip Exercise Mat for Pilates & Workout, 72 x 24 x 2/5 Inch",
                     "bullets": ["EXTRA THICK: cushions knees for yoga mat workouts"] * 5, "notes": "测试"},
            "provider": "fake", "error": None}


@pytest.fixture()
def offline(monkeypatch, tmp_path):
    """假会话 + 假 AI + 固定日期 + 独立的任务目录。"""
    FakeSession.log = []

    @asynccontextmanager
    async def _open(cls=None, on_spent=None):
        yield FakeSession()

    monkeypatch.setattr(fetch.Session, "open", classmethod(lambda cls, on_spent=None: _open()))
    monkeypatch.setattr(fetch, "configured", lambda: True)
    monkeypatch.setattr(ai, "interpret", fake_interpret)
    monkeypatch.setattr(ai, "structured", fake_structured)
    monkeypatch.setattr(M, "beijing_today", lambda: TODAY)
    monkeypatch.setattr(jobs, "root_dir", lambda: _mk(tmp_path / "insight"))

    async def _fx(cur):
        return {"rate": 6.675, "currency": cur, "updated": "2026-12-02", "stale": False}

    from app.services.selection import fx
    monkeypatch.setattr(fx, "cny_per", _fx)
    return tmp_path


def _mk(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


class _Ctx(jobs.Ctx):
    def __init__(self) -> None:
        self.meta = {"steps": []}
        self.warnings = []
        self.steps: Dict[str, str] = {}

    def step(self, key, status, note=""):
        self.steps[key] = status

    def spent(self, points):
        pass


def run_kind(key: str, params: Dict[str, Any]) -> Dict[str, Any]:
    kind = jobs.KINDS[key]
    return asyncio.run(kind.run(_Ctx(), kind.validate(params)))


def section(doc: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next(s for s in doc["sections"] if s.get("key") == key)


def all_renders(doc: Dict[str, Any]) -> str:
    md = D.to_markdown(doc)
    html = D.to_html(doc)
    xlsx = D.to_xlsx(doc)
    assert "<script" not in html and html.startswith("<!DOCTYPE html>")
    assert xlsx[:2] == b"PK"
    return md


# ── 测试环境本身：不许碰真的付费数据源 ────────────────────────────────────────

def test_tests_never_reach_real_sorftime():
    """conftest 第八件：开发机 .env 里有真 Key，测试里读不到；地址指到没人听的端口。

    不断言「没配置」：别的测试会往（沙箱里的）系统配置写一个假 key，全量跑时 configured() 为真是正常的。
    要守的是「就算配置了，也打不到真 Sorftime、用不上真 Key」。"""
    assert st._SORFTIME_BASE.startswith("http://127.0.0.1:9")
    assert not str(st._secret_env.get("SORFTIME_KEY", "") or "").strip()


def test_reloading_config_does_not_pull_the_real_env_file(monkeypatch):
    """conftest 第九件。2026-12-02 实测的漏法：harvest 把置空的变量摘走 → 别的测试 reload(config)
    → load_dotenv 发现变量不在，把开发机 server/.env 里的真 Key 灌回来。"""
    import dotenv

    from app.core import config
    monkeypatch.delenv("SORFTIME_KEY", raising=False)
    dotenv.load_dotenv(config._ROOT / "server" / ".env")
    assert "SORFTIME_KEY" not in os.environ


# ── 取数失败要分清是哪一种 ─────────────────────────────────────────────────

def _session_with(monkeypatch, behave):
    import httpx

    async def fake_call_tool(client, tool, args, call_id=1):
        return behave(tool, httpx)
    monkeypatch.setattr(st, "_call_tool", fake_call_tool)
    return fetch.Session(None)


def test_session_tells_unreachable_from_no_data(monkeypatch):
    def behave(tool, httpx):
        if tool == "keyword_detail":
            raise httpx.ConnectError("All connection attempts failed")
        if tool == "keyword_trend":
            raise RuntimeError("MCP error: 积分不足")
        if tool == "keyword_extends":
            return "未查询到相关数据"
        return {"ok": 1}
    s = _session_with(monkeypatch, behave)
    (d1, e1), (d2, e2), (d3, e3), (d4, e4) = asyncio.run(s.many(
        [("keyword_detail", {}), ("keyword_trend", {}), ("keyword_extends", {}), ("keyword_search_results", {})]))
    assert [c["kind"] for c in s.calls] == ["transport", "service", "nodata", None]
    assert d4 == {"ok": 1} and e4 is None
    assert s.unreachable(e1).startswith("连不上 Sorftime")
    assert s.unreachable(e2, e3) is None           # 数据源报错 / 真没数据：交给调用方说「查不到」
    assert s.spent() == fetch.COST["keyword_search_results"]


def test_unreachable_sorftime_is_not_reported_as_no_data(offline, monkeypatch):
    """连不上时说「没有这个词的数据，换个说法」是在误导人（2026-12-02 全量测试里看到的真实报错）。"""
    @asynccontextmanager
    async def _open(cls=None, on_spent=None):
        yield fetch.Session(None)
    monkeypatch.setattr(fetch.Session, "open", classmethod(lambda cls, on_spent=None: _open()))
    _session_with(monkeypatch, lambda tool, httpx: (_ for _ in ()).throw(httpx.ConnectError("All connection attempts failed")))
    with pytest.raises(RuntimeError) as ei:
        run_kind("market_keyword", {"keyword": "yoga mat", "site": "US"})
    assert "连不上 Sorftime" in str(ei.value) and "换一个" not in str(ei.value)


# ── 纯函数口径 ───────────────────────────────────────────────────────────────

def test_zero_price_means_no_price():
    """2026-12-03 生产实跑：潜力商品里两个缺货商品价格显示成 0.00。0 / -1 都是没有价格，不能进均价和价格带。"""
    from app.services.selection.parse import sale_price
    assert sale_price(0) is None and sale_price("-1") is None and sale_price("0.00") is None
    assert sale_price("24.99") == 24.99
    rows = M.search_rows([{"asin": "B0TEST0001", "price": 0, "monthly_sales_volume": 5}])
    assert rows[0]["price"] is None


def test_click_conversion_is_undefined_without_clicks():
    assert M.click_conversion(80407, 968500) == 8.3
    assert M.click_conversion(0, 0) is None          # 点击为 0：没有定义，不是 0%
    assert M.click_conversion(5, -1) is None         # -1 = 没公布
    assert M.click_conversion(0, 100) == 0.0         # 有点击没成交：真实的 0%


def test_complete_months_drops_the_running_month():
    s = [("2026-10", 1.0), ("2026-11", 2.0), ("2026-12", 3.0)]
    assert M.complete_months(s, TODAY) == s[:2]
    assert M.complete_months([("2026-12-01", 5.0)], TODAY) == [("2026-12-01", 5.0)]   # 日序列不动


def test_review_span_flags_stale_reviews():
    rows = [{"date": "2025-10-11"}, {"date": "2025-08-08"}, {"date": ""}]
    span = M.review_span(rows, TODAY)
    assert span["first"] == "2025-08-08" and span["last"] == "2025-10-11" and span["age_days"] == 417 and span["stale"]
    assert M.review_span([], TODAY)["stale"] is False


def test_traffic_summary_counts_all_gaps_not_the_truncated_list():
    rows = [{"keyword": f"k{i}", "search_volume": 20000 + i, "organic": {"page": 2, "pos": 1, "of": 48}, "ad": None}
            for i in range(21)]
    ts = M.traffic_summary(rows)
    assert ts["gap_count"] == 21 and len(ts["gaps"]) == 10


def test_bsr_daily_and_bullets_and_zero_days():
    data = [{"node_id": "1", "name": "Mats", "rank": [{"date": "2026-06-06", "value": 2}, {"date": "2026-06-07", "value": -1}]}]
    assert M.bsr_daily(data) == [{"node": "1", "name": "Mats", "series": [("2026-06-06", 2.0)]}]
    assert M.bullets_of("A : x<br>B : y<br/><b>C</b><br>") == ["A : x", "B : y", "C"]
    assert M.zero_days([("d1", 0.0), ("d2", 3.0), ("d3", 0.0)]) == 2


def test_weighted_growth_and_keyword_coverage():
    rows = [{"search_volume": 100, "growth_3m": -20.0}, {"search_volume": 300, "growth_3m": 0.0},
            {"search_volume": 50, "growth_3m": None}]
    assert M.weighted_growth(rows) == -5.0
    cov = M.keyword_coverage("Thick Yoga Mats for workout", ["yoga mat", "thick yoga mat", "pilates"])
    assert cov["hit"] == ["yoga mat", "thick yoga mat"] and cov["miss"] == ["pilates"]


def test_pit_competition_parses_the_documented_format():
    assert M.pit_competition(["总坑位,1384,266,5.20", "坏数据"]) == [{"type": "总坑位", "asins": 1384.0, "slots": 266.0, "ratio": 5.2}]


# ── 打法推荐的算术 ───────────────────────────────────────────────────────────

def test_economics_hand_checked():
    products = [{"price": 30.0 + i * 0.1, "fba_fee": 6.0} for i in range(6)]
    e = playbook.economics(price=30.0, price_basis="用户", price_note="", products=products, cost=8.0, sourcing={},
                           return_rate=None, conversion=10.0)
    # 30 − 4.5（15%）− 6 − 8 = 11.5；11.5 / 30 = 38.3%；×0.7 = 26.8%；CPC 上限 30 × 10% × 26.8% = 0.80
    assert e["pre_ad_profit"] == 11.5 and e["breakeven_acos"] == 38.3 and e["target_acos"] == 26.8 and e["max_cpc"] == 0.8
    assert not e["conversion_assumed"]


def test_economics_missing_cost_is_reported_not_guessed():
    e = playbook.economics(price=30.0, price_basis="用户", price_note="", products=[], cost=None, sourcing={},
                           return_rate=None, conversion=None)
    assert e["ok"] is False and e["pre_ad_profit"] is None and e["conversion_assumed"]
    assert any("FBA" in m for m in e["missing"]) and any("采购" in m for m in e["missing"])


def test_bids_do_not_borrow_main_conversion_for_a_real_zero():
    rows = [{"keyword": "a", "bid": 1.0, "click_conversion": 0.0}, {"keyword": "b", "bid": 1.0, "click_conversion": None}]
    out = playbook.bids(rows, 30.0, 30.0, 10.0)
    assert out[0]["conv_used"] == 0.0 and out[0]["cap"] == 0.0 and out[0]["suggest"] is None and not out[0]["conv_from_main"]
    assert out[1]["conv_used"] == 10.0 and out[1]["cap"] == 0.9 and out[1]["conv_from_main"]


def test_main_keyword_prefers_organic_page_one():
    rows = [{"keyword": "mat", "search_volume": 222158, "organic": {"page": 1, "pos": 27}},
            {"keyword": "yoga mat", "search_volume": 792588, "organic": {"page": 1, "pos": 2}},
            {"keyword": "fitness", "search_volume": 999999, "organic": {"page": 3, "pos": 1}}]
    assert playbook.main_keyword(rows) == "yoga mat"


def test_review_tally_drops_invented_topics_and_ids():
    rows = [{"star": 1.0, "title": "t", "content": "c" * 50}, {"star": 2.0, "title": "t2", "content": "d" * 50}]
    data = {"topics": ["耐用性"], "tags": {"n0": ["耐用性", "编的"], "n1": "耐用性", "n7": ["耐用性"], "x": ["耐用性"]}}
    out = deep.tally(rows, "n", data)
    assert out == [{"topic": "耐用性", "count": 2, "share": 100.0, "avg_star": 1.5, "sample": out[0]["sample"]}]
    assert deep.tally(rows, "n", "不是 JSON") == []


# ── 各报告离线端到端（真实录制的数据）───────────────────────────────────────

def test_market_keyword_report(offline):
    res = run_kind("market_keyword", {"keyword": "yoga mat", "site": "US"})
    doc = res["doc"]
    assert doc["verdict"]["label"] == "进入难度高"
    md = all_renders(doc)
    assert "8.3%" in md                                   # 点击转化 80407 / 968500
    assert "| mat yoga | 场景词 | 2,650 | 0.90 | — |" in md   # 没点击的词显示 —，不是 0%
    assert "数据源标注 5月" in md
    assert res["spent"] == fetch.cost_of(["keyword_detail", "keyword_trend", "keyword_extends", "keyword_search_results",
                                          "category_search_from_product_name", "similar_product_feature", "potential_product",
                                          "category_report", "category_products"])


def test_market_asin_report(offline):
    res = run_kind("market_asin", {"asin": "B07H9PZGSP", "site": "US"})
    doc = res["doc"]
    # 完整月：10 月 49,078 + 11 月 36,963 + 9 月 27,032 vs 6~8 月，当月（12 月，其实是近 30 天）不算
    assert doc["verdict"]["label"] == "在涨" and "+60.5%" in doc["verdict_text"]
    md = all_renders(doc)
    assert "| 大词自然位不在首页 | 21 个 |" in md
    assert "距今 417 天" in md                              # 评论偏旧要写出来
    assert "近一个月购买（页面标的 x+）" in md
    assert "所在类目：Mats" in md                          # 细分类目取最后一级


def test_playbook_keyword_numbers_are_consistent(offline):
    res = run_kind("playbook", {"query": "yoga mat", "site": "US", "price": "29.99"})
    f, doc = res["facts"], res["doc"]
    lines = {k: float(v.split("（")[0].replace(",", "")) for k, v in f["单件经济"].items()}
    pre = round(lines["售价"] - lines["佣金"] - lines["FBA 配送费"] - lines["采购 + 头程"] - lines["退货损失"], 2)
    assert abs(pre - f["广告前利润"]) <= 0.02
    assert f["盈亏平衡ACoS%"] == round(f["广告前利润"] / 29.99 * 100, 1)
    # 主词 ACoS 按用户售价算：1.51 ÷ (29.99 × 8.3%)
    assert f["主词ACoS%（按用户售价）"] == round(1.51 / (29.99 * 0.083) * 100, 1)
    bids = section(doc, "bids")["blocks"][1]["rows"]
    main = next(r for r in bids if r[0] == "yoga mat")
    if main[-1]["v"] == "太贵，先不投":                        # 结论不能和出价表打架
        assert doc["verdict"]["label"] != "利润撑得起广告"
    all_renders(doc)


def _cell_text(c):
    return str(c.get("v")) if isinstance(c, dict) else str(c)


def test_playbook_without_site_conversion_uses_one_labelled_assumption(offline, monkeypatch):
    """2026-12-03 日本站实跑：没有转化率数据时，结论按假设 10% 判成绿色「撑得起广告」、不标假设；
    出价表却不用假设值，整张「缺转化率」，日预算「—」。现在三处用同一个假设值，并且处处标出来。"""
    from app.services.insight import playbook as PB
    monkeypatch.setattr(PB.M, "click_conversion", lambda *a, **k: None)
    real_extend = M.extend_rows
    monkeypatch.setattr(PB.M, "extend_rows", lambda ext: [dict(r, click_conversion=None) for r in real_extend(ext)])
    res = run_kind("playbook", {"query": "yoga mat", "site": "US", "price": "60", "cost": "5"})
    doc = res["doc"]
    assert doc["verdict"]["label"].endswith("（估）") and doc["verdict"]["tone"] == "warn"
    verdict_note = section(doc, "verdict")["blocks"][-1]["text"]
    assert "转化率按 10% 假设" in verdict_note
    bids_sec = section(doc, "bids")
    assert any(b.get("t") == "note" and "假设转化率" in b["text"] for b in bids_sec["blocks"])
    rows = next(b for b in bids_sec["blocks"] if b.get("t") == "table")["rows"]
    assert all(_cell_text(r[7]) != "缺转化率" for r in rows)
    assert all(_cell_text(r[4]).endswith("假设") for r in rows)
    budget = next(b for b in section(doc, "budget")["blocks"] if b.get("t") == "table")["rows"]
    assert _cell_text(budget[-1 if len(budget) == 5 else 4][1]) != "—"           # 日预算算得出来了
    assert "（假设）" in _cell_text(budget[2][2])


def test_season_ignores_data_before_a_gap():
    from app.services.selection import sop
    # 日本站真实形状：2021-03~2022-12 一段，断档，2025-09~2026-10 一段
    old = [(f"{y}-{m:02d}", 8000.0 + m * 900) for y in (2021, 2022) for m in range(1, 13) if (y, m) >= (2021, 3)]
    new = [("2025-09", 12902.0), ("2025-10", 17244.0), ("2025-11", 5257.0), ("2025-12", 9048.0)] + \
          [(f"2026-{m:02d}", v) for m, v in zip(range(1, 11), [133133, 123969, 154929, 177183, 5868, 4695, 2669, 145578, 145759, 130263])]
    s = sop.seasonality(old + new)
    assert s["ratio"] is None and s["peaks"] == [] and "断档" in s["reason"] and "14 个月" in s["reason"]
    assert M.last_n(old + new, 24)[0][0] == "2025-09"                          # 不把断档前的拼进来
    assert len(M.last_n([("2026-01-30", 1.0), ("2026-02-02", 2.0)], 2)) == 1     # 按天也按日历算


def test_launch_targets_the_next_season_that_can_still_be_hit():
    assert M.season_starts([1, 2, 3, 4, 8]) == [1, 8]
    assert M.season_starts([11, 12, 1]) == [11]
    assert M.season_starts(list(range(1, 13))) == []
    today = date(2026, 12, 3)
    target, missed = M.catchable_peak([1, 2, 3, 4, 8], today)
    assert missed == date(2027, 1, 1) and target == date(2027, 8, 1)
    assert target - timedelta(days=M.LEAD_DAYS) >= today
    target, missed = M.catchable_peak([11, 12], date(2026, 3, 1))
    assert target == date(2026, 11, 1) and missed is None
    # 赶不上最近的旺季：按今天下单往后排，旺季放最后作参照（不让人干等到明年再下单）
    tl = M.launch_timeline(date(2027, 8, 1), today, from_today=True)
    assert [t["key"] for t in tl] == ["order", "ship", "live", "peak"]
    assert tl[0]["date"] == "2026-12-03" and not any(t["late"] for t in tl)
    assert tl[2]["date"] == (today + timedelta(days=30 + 45 + 14)).isoformat()
    assert f"比旺季早 {(date(2027, 8, 1) - (today + timedelta(days=89))).days} 天" in tl[2]["note"]   # 152


def test_playbook_timeline_when_the_nearest_season_is_missed(offline):
    res = run_kind("playbook", {"mode": "asin", "query": "B07H9PZGSP", "site": "US"})
    rows = next(b for b in section(res["doc"], "timeline")["blocks"] if b.get("t") == "table")["rows"]
    notes = [b["text"] for b in section(res["doc"], "timeline")["blocks"] if b.get("t") == "note"]
    assert _cell_text(rows[0][1]) == TODAY.isoformat()                 # 今天下单
    assert any(n.startswith("赶不上 2027 年 1 月开始的旺季") and "还有" in n for n in notes)


def test_playbook_asin_mode_uses_the_competitor(offline):
    res = run_kind("playbook", {"mode": "asin", "query": "B07H9PZGSP", "site": "US"})
    f = res["facts"]
    assert f["主关键词"] == "yoga mat"
    assert f["单件经济"]["售价"].startswith("26.13（实测：对标竞品现价")
    assert f["单件经济"]["FBA 配送费"].startswith("14.69（实测：对标竞品自己的")
    assert "12.2%" in f["单件经济"]["佣金"]


def test_source_growth_rates_are_single_month_comparisons():
    """数据源的「3/6/12 个月复合增长率」= 最新一个月 ÷ 2/5/11 个月前那一个月 − 1（2026-12-03 用录制数据反推，三个都对上）。
    所以不能当趋势用，也不能叫「复合增长」。"""
    trend = dict(fetch.series(fetch.rec(st.unwrap(json.loads((FIX / f"{fixture_key('keyword_trend', {'keyword': 'yoga mat', 'keyword_support_site': 'US'})}.json").read_text(encoding="utf-8")))).get("search_volume_trend")))
    detail = fetch.rec(st.unwrap(json.loads((FIX / f"{fixture_key('keyword_detail', {'keyword': 'yoga mat', 'keyword_support_site': 'US'})}.json").read_text(encoding="utf-8"))))
    last = trend["2026-10"]
    for key, then in (("3m", "2026-08"), ("6m", "2026-05"), ("12m", "2025-11")):
        assert round((last / trend[then] - 1) * 100, 1) == round(fetch.val(detail[f"search_volume_growth_rate_{key}"]), 1)
    assert M.trend_signal(None)["tone"] == "muted"                         # 没有同比就不判，不拿单月比兜底


def test_same_keyword_same_verdict_in_market_and_deep_keyword(offline):
    a = run_kind("market_keyword", {"keyword": "yoga mat", "site": "US"})["doc"]["verdict"]
    b = run_kind("deep_keyword", {"keyword": "yoga mat", "site": "US"})["doc"]["verdict"]
    assert a == b


def test_deep_keyword(offline):
    res = run_kind("deep_keyword", {"keyword": "yoga mat", "site": "US", "asin": "B07H9PZGSP"})
    keys = [s.get("key") for s in res["doc"]["sections"]]
    assert "trend" in keys and "category" not in keys and "mine" in keys
    assert "第 1 页第 2 位" in all_renders(res["doc"])


def test_deep_competitor(offline):
    res = run_kind("deep_competitor", {"asin": "B07H9PZGSP", "site": "US"})
    assert res["doc"]["verdict"]["label"] == "自然流量为主"
    assert res["facts"]["流量词数"] == 60
    all_renders(res["doc"])


def test_deep_traffic_detects_rebound_after_a_spike(offline):
    res = run_kind("deep_traffic", {"asin": "B07H9PZGSP", "site": "US"})
    doc = res["doc"]
    assert doc["verdict"]["label"] == "冲高后回落"
    causes = section(doc, "causes")["blocks"][0]["rows"]
    assert causes[0][0]["v"] == "对比基数偏高（前一段冲高）"
    assert not any("子类排名" in r[0]["v"] for r in causes)   # 1 → 1.5 名不算排名下滑
    assert [c for c in FakeSession.log if c["tool"] == "product_trend" and c["args"].get("type") == "ReviewCount"] == []
    all_renders(doc)


def test_deep_traffic_aligns_daily_series_to_last_sales_day(offline):
    """Sorftime 按天趋势多给一个「明天」：销量那天是 -1，价格 / 排名却顺延了当天值。
    价格、排名必须截到销量最后一个有效日，窗口才是同一段日子；价格涨跌不着色。"""
    res = run_kind("deep_traffic", {"asin": "B07H9PZGSP", "site": "US"})
    doc = res["doc"]
    charts = [b for s in doc["sections"] for b in s["blocks"] if b["t"] == "columns"]
    sales, price = charts[0]["points"], charts[1]["points"]
    assert sales[-1][0] == "2026-12-02" and price[-1][0] == "2026-12-02"    # 原始价格到 12-03
    assert price[0][0] == sales[0][0] and charts[1].get("line") is True and not charts[0].get("line")
    win = section(doc, "windows")["blocks"][0]
    price_row = next(r for r in win["rows"] if str(r[0]).startswith("价格"))
    assert "tone" not in price_row[3] and "tone" not in price_row[6]
    assert M.clip_to([("2026-12-01", 1.0), ("2026-12-03", 2.0)], "2026-12-02") == [("2026-12-01", 1.0)]
    assert M.clip_to([("2026-12-01", 1.0)], None) == [("2026-12-01", 1.0)]


def test_deep_reviews_counts_by_program(offline):
    res = run_kind("deep_reviews", {"asin": "B07H9PZGSP", "site": "US"})
    neg = section(res["doc"], "neg")["blocks"][0]["rows"]
    assert sum(r[1]["n"] for r in neg) == 40                    # 40 条差评，编号外和编造的主题都没算进去
    assert "AI 编出来的主题" not in all_renders(res["doc"])


def test_deep_listing_flags_lost_keywords(offline):
    res = run_kind("deep_listing", {"asins": "B07H9PZGSP", "site": "US"})
    row = section(res["doc"], "verdict")["blocks"][0]["rows"][0]
    # 假改写标题 84 字符：按 2026-07-27 新规（≤75）同时被标出来
    assert "丢了原来覆盖的词" in row[-1]["v"] and "超过 75" in row[-1]["v"]
    assert res["doc"]["verdict"]["label"] == "1 个要人工看"


def test_new_numbers_in_a_rewrite_are_listed_for_checking():
    src = 'Gaiam Yoga Mat 72"L x 24"W, 2/5 Inch Thick, Item Weight 3.1 pounds, 1,000 reviews'
    assert M.new_numbers('72" x 24" mat, 3.1 lb, 1000+ buyers', src) == []          # 千分位、原样出现的都不算
    assert M.new_numbers("10mm thick, SGS certified No. 8841, 3.10 lb", src) == ["10", "8841"]


def test_deep_listing_lists_numbers_the_source_does_not_have(offline, monkeypatch):
    async def structured(task, schema, payload):
        return {"data": {"title": payload["current_title"],
                         "bullets": list(payload["current_bullets"][:4]) + ["CERTIFIED: passes SGS test 8841 for 9999 hours"],
                         "notes": "测试"}, "provider": "fake", "error": None}
    monkeypatch.setattr(ai, "structured", structured)
    res = run_kind("deep_listing", {"asins": "B07H9PZGSP", "site": "US"})
    row = section(res["doc"], "verdict")["blocks"][0]["rows"][0]
    assert "待核对数字 8841、9999" in row[-1]["v"] and res["doc"]["verdict"]["tone"] == "warn"


def test_listing_validation():
    with pytest.raises(ValueError):
        deep._validate_listing({"asins": []})
    with pytest.raises(ValueError):
        deep._validate_listing({"asins": ["B07H9PZGSP"] * 1 + [f"B0000000{i:02d}" for i in range(5)]})
    p = deep._validate_listing({"asins": "b07h9pzgsp, B07H9PZGSP", "fields": ["title", "nope"]})
    assert p["asins"] == ["B07H9PZGSP"] and p["fields"] == ["title"] and p["site"] == "US"


# ── 任务生命周期 ─────────────────────────────────────────────────────────────

def test_job_lifecycle(offline):
    async def main():
        meta = jobs.create("deep_competitor", {"asin": "B07H9PZGSP", "site": "US"})
        assert meta["status"] == "queued" and meta["estimate"] == 5      # 详情 1 + 流量词 3 页 + 核心词 1
        done = await jobs.wait(meta["id"])
        assert done["status"] == "done" and done["result"]["doc"] and done["report_md"].startswith("# 竞品反查")
        assert done["verdict"]["label"] == "自然流量为主" and done["spent"] == 5
        assert [m["id"] for m in jobs.list_jobs(group="deep")] == [meta["id"]]
        assert jobs.list_jobs(group="market") == []
        assert jobs.delete(meta["id"]) and jobs.get(meta["id"]) is None
        assert jobs.get("../etc") is None

    asyncio.run(main())


def test_job_failure_is_recorded(offline, monkeypatch):
    async def no_data(self, tool, args):
        return None, "nope"
    monkeypatch.setattr(FakeSession, "call", no_data)

    async def main():
        meta = jobs.create("market_asin", {"asin": "B07H9PZGSP", "site": "US"})
        done = await jobs.wait(meta["id"])
        assert done["status"] == "failed" and "查不到这个 ASIN" in done["error"]
        assert done["result"] is None

    asyncio.run(main())


def test_sweep_marks_interrupted_jobs_failed(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    jd = tmp_path / "users" / "7" / "insight" / "abc123abc123"
    jd.mkdir(parents=True)
    (jd / "meta.json").write_text(json.dumps({"id": "abc123abc123", "status": "running",
                                              "steps": [{"key": "a", "status": "running"}]}), encoding="utf-8")
    assert jobs.sweep_interrupted() == 1
    meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "failed" and meta["steps"][0]["status"] == "skipped"


def test_validation_errors():
    with pytest.raises(ValueError):
        jobs.create("nope", {})
    with pytest.raises(ValueError):
        jobs.KINDS["market_asin"].validate({"asin": "123"})
    with pytest.raises(ValueError):
        jobs.KINDS["playbook"].validate({"query": "x", "price": "abc"})
    with pytest.raises(ValueError):
        jobs.KINDS["playbook"].validate({"query": "x", "price": "0"})        # 售价 0 不合法
    p = jobs.KINDS["playbook"].validate({"query": "x", "cost": "0", "marketplace": "gb"})
    assert p["cost"] == 0.0 and p["price"] is None and p["site"] == "UK"     # 成本 0 是真实的 0，不能被吞


# ── 路由：权限、下载 ─────────────────────────────────────────────────────────

def _client(user: Dict[str, Any]):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers import insight as router_mod
    app = FastAPI()
    app.include_router(router_mod.router, prefix="/api/insight")
    # 用路由模块自己握着的那个函数当键：别的测试会 reload(app.core.security)，那之后从 security 现取的
    # require_user_info 已经是另一个对象，覆盖落空 → 401（全量跑才出现，见 test_cockpit_routes 同款注释）
    app.dependency_overrides[router_mod.require_user_info] = lambda: user
    return TestClient(app)


def test_router_requires_sorftime(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "root_dir", lambda: _mk(tmp_path / "insight"))
    # 显式造出「没配 Sorftime」：全量跑时别的测试会往系统配置里写假 key，不能指望全局状态是空的
    from app.core import hub_settings, secret_env
    real_get = hub_settings.get
    monkeypatch.setattr(hub_settings, "get", lambda k, *a, **kw: "" if k == "sorftime_key" else real_get(k, *a, **kw))
    real_secret = secret_env.get
    monkeypatch.setattr(secret_env, "get", lambda k, d="": "" if k == "SORFTIME_KEY" else real_secret(k, d))
    with _client({"role": "admin", "email": "a"}) as c:
        r = c.post("/api/insight/jobs", json={"kind": "market_keyword", "params": {"keyword": "yoga mat"}})
        assert r.status_code == 400 and "Sorftime" in r.json()["detail"]
        assert c.get("/api/insight/kinds").json()["configured"] is False


def test_router_end_to_end_and_downloads(offline):
    with _client({"role": "admin", "email": "a"}) as c:
        r = c.post("/api/insight/estimate", json={"kind": "deep_traffic", "params": {"asin": "B07H9PZGSP"}})
        assert r.json() == {"estimate": 32}          # product_trend 3 × 10 + detail + 流量词
        r = c.post("/api/insight/jobs", json={"kind": "deep_traffic", "params": {"asin": "B07H9PZGSP", "site": "US"}})
        assert r.status_code == 200, r.text
        jid = r.json()["id"]
        for _ in range(200):
            job = c.get(f"/api/insight/jobs/{jid}").json()
            if job["status"] in ("done", "failed"):
                break
            asyncio.run(asyncio.sleep(0.02))
        assert job["status"] == "done", job.get("error")
        for fmt, ctype in (("html", "text/html"), ("md", "text/markdown"), ("xlsx", "spreadsheetml"), ("json", "application/json")):
            d = c.get(f"/api/insight/jobs/{jid}/download", params={"fmt": fmt})
            assert d.status_code == 200 and ctype in d.headers["content-type"], fmt
            assert "filename*=UTF-8''" in d.headers["content-disposition"]
        assert c.get(f"/api/insight/jobs/{jid}/download", params={"fmt": "pdf"}).status_code == 400
        assert c.get("/api/insight/jobs/zzzzzzzzzzzz").status_code == 404
        assert c.get("/api/insight/jobs", params={"group": "deep"}).json()[0]["id"] == jid
        assert c.post("/api/insight/jobs", json={"kind": "market_asin", "params": {"asin": "bad"}}).status_code == 400


def test_router_deep_tools_need_the_tools_module(offline):
    with _client({"role": "user", "email": "u", "permissions": []}) as c:
        kinds_ = {k["key"] for k in c.get("/api/insight/kinds").json()["kinds"]}
        assert "market_keyword" in kinds_ and "playbook" in kinds_ and "deep_traffic" not in kinds_
        r = c.post("/api/insight/jobs", json={"kind": "deep_traffic", "params": {"asin": "B07H9PZGSP"}})
        assert r.status_code == 403
    with _client({"role": "user", "email": "u", "permissions": ["tools"]}) as c:
        assert "deep_traffic" in {k["key"] for k in c.get("/api/insight/kinds").json()["kinds"]}


# ── 智能体桥接：老接口返回的字段一个不少 ─────────────────────────────────────

def test_bridge_keeps_the_old_contract(offline):
    from app.services import deep_analysis
    from app.services import market_research as market
    from app.services import playbook_report as pb_router
    m = asyncio.run(market.generate_report("keyword", "yoga mat", "US", "sorftime"))
    assert {"id", "mode", "query", "marketplace", "provider", "data_source", "data_source_label", "elapsed_s",
            "warnings", "report"} <= set(m) and m["saved_to"] == "insight_jobs" and m["report"].startswith("# 市场调研")
    p = asyncio.run(pb_router.generate_report("asin", "B07H9PZGSP", "US", "", "", "sorftime"))
    assert {"id", "price", "cost", "report", "provider"} <= set(p) and p["report"].startswith("# 打法推荐")
    d = asyncio.run(deep_analysis.generate_report("reviews", "B07H9PZGSP", "US"))
    assert d["saved_to"] == "insight_jobs" and d["title"] == "评论聚类" and d["report"]


def test_bridge_raises_with_the_job_error(offline, monkeypatch):
    async def boom(self, tool, args):
        return None, "nope"
    monkeypatch.setattr(FakeSession, "call", boom)
    with pytest.raises(RuntimeError, match="查不到这个 ASIN"):
        asyncio.run(bridge.run("deep_traffic", {"asin": "B07H9PZGSP"}))


def test_yen_amounts_have_no_decimals():
    """2026-12-03 日本站实跑：售价「2,980.00 JPY」、CPC「62.00」、出价表「102.00」—— 日元没有辅币。"""
    from app.services.insight import common as C
    assert C.money(2980, "JPY") == "2,980 JPY" and C.money(29.99, "USD") == "29.99 USD"
    assert C.money(1234567, "JPY", 0) == "1,234,567 JPY"                      # 显式位数照旧
    assert C.amt(62.0, "JPY") == "62" and C.amt(1.5, "USD") == "1.50" and C.amt(None, "JPY") == "—"
    assert C.c_amt(102.0, "JPY")["v"] == "102" and C.c_amt(102.0, "JPY")["n"] == 102.0


def test_jp_playbook_report_shows_whole_yen(offline):
    import re
    res = run_kind("playbook", {"query": "yoga mat", "site": "JP", "price": "2980", "cost": "900"})
    text = json.dumps(res["doc"], ensure_ascii=False)
    assert "JPY" in text
    assert not re.search(r"\d\.\d\d JPY", text), re.findall(r".{20}\d\.\d\d JPY", text)[:3]
    bids_rows = next(b for b in section(res["doc"], "bids")["blocks"] if b.get("t") == "table")["rows"]
    assert all("." not in _cell_text(r[3]) for r in bids_rows)                  # 推荐出价
    us = run_kind("playbook", {"query": "yoga mat", "site": "US", "price": "29.99", "cost": "6.5"})
    assert "29.99 USD" in json.dumps(us["doc"], ensure_ascii=False)             # 美元不受影响


# ── 评论聚类三种模式（2026-12-16）────────────────────────────────────────────

def test_reviews_mode_is_inferred_from_old_and_agent_params():
    from app.services.insight import reviews as RV
    assert RV.validate({"asin": "B07H9PZGSP", "site": "US"})["mode"] == "single"          # 老参数照旧
    assert RV.validate({"query": "B07H9PZGSP, b08xyz1234"}) == {"mode": "multi", "asins": ["B07H9PZGSP", "B08XYZ1234"], "site": "US"}
    assert RV.validate({"query": "yoga mat", "site": "uk"}) == {"mode": "category", "query": "yoga mat", "top": 8, "site": "UK"}
    assert RV.validate({"mode": "category", "query": "3413551", "top": "5"})["top"] == 5
    assert RV.validate({"mode": "category", "query": "3413551", "top": 7})["top"] == 8    # 只认 5 / 8 / 10
    with pytest.raises(ValueError, match="至少填 2 个"):
        RV.validate({"mode": "multi", "asins": ["B07H9PZGSP"]})
    with pytest.raises(ValueError, match="最多对比 5 个"):
        RV.validate({"mode": "multi", "asins": [f"B0000000{i:02d}" for i in range(6)]})
    with pytest.raises(ValueError, match="品类词"):
        RV.validate({"mode": "category", "query": "  "})


def test_reviews_estimate_per_mode():
    from app.services.insight import reviews as RV
    assert RV.estimate({"asin": "B07H9PZGSP"}) == 1 + 5 + 5 + 1
    assert RV.estimate({"asin": "B07H9PZGSP", "site": "IN"}) == 1 + 5 + 5                  # 印度站没有买家声音
    assert RV.estimate({"mode": "multi", "asins": ["B07H9PZGSP", "B08XYZ1234", "B09XYZ1234"]}) == 3 * 12
    assert RV.estimate({"mode": "category", "query": "yoga mat", "top": 8}) == 1 + 10 + 8 * (5 + 1)
    assert RV.estimate({"mode": "category", "query": "3413551", "top": 5}) == 10 + 5 * 6     # nodeId 不用找类目


def test_reviews_spread_samples_every_product():
    from app.services.insight import reviews as RV
    owners = ["a"] * 5 + ["b"] + ["c"] * 2
    got = RV.spread(owners, 4)
    assert len(got) == 4 and {owners[i] for i in got} == {"a", "b", "c"}
    assert RV.spread(owners, 99) == list(range(8))


def test_reviews_matrix_counts_per_product_and_width():
    from app.services.insight import reviews as RV
    rows = [{"star": 1.0, "title": "", "content": ""}] * 6
    owners = ["A", "A", "A", "B", "B", "C"]
    data = {"topics": ["滑", "味"], "tags": {"n0": ["滑"], "n1": ["滑"], "n2": ["味"], "n3": ["滑"], "n4": ["滑", "味"], "n5": ["编的"]}}
    mx = RV.matrix(rows, owners, "n", data, ["A", "B", "C"])
    slide = next(t for t in mx if t["topic"] == "滑")
    assert slide["count"] == 4 and slide["wide"] == 2                                   # A、B 各 2 条，C 没有
    assert slide["per"]["A"] == {"count": 2, "share": 66.7} and slide["per"]["C"] == {"count": 0, "share": 0.0}
    assert mx[0]["topic"] == "滑"                                                        # 波及广的排前面


def test_deep_reviews_multi_compares_on_one_topic_set(offline):
    res = run_kind("deep_reviews", {"mode": "multi", "asins": ["B07H9PZGSP", "B08XYZ1234", "B09XYZ1234"], "site": "US"})
    doc = res["doc"]
    rows = section(doc, "neg")["blocks"][0]["rows"]
    # 3 × 40 条 > 一批：先归纳主题再分批标；每个 ASIN 一列，每列条数加起来就是它的 40 条差评
    def count(c):                                         # 格子下面写着「N 条」，没有就是 0
        return int(c["sub"].split()[0]) if c.get("sub") else 0
    for col in (2, 3, 4):                                 # 0 主题、1 波及、2~4 三个 ASIN
        assert sum(count(r[col]) for r in rows) == 40
    assert doc["verdict"]["label"].startswith("共性差评") and res["spent"] == 36
    assert "AI 编出来的主题" not in all_renders(doc)
    assert sum(1 for x in FakeSession.log if x["tool"] == "product_reviews") == 6


def test_deep_reviews_category_maps_pain_points_across_top_products(offline):
    res = run_kind("deep_reviews", {"mode": "category", "query": "yoga mat", "top": 5, "site": "US"})
    doc = res["doc"]
    goods = section(doc, "goods")["blocks"][0]["rows"]
    assert 2 <= len(goods) <= 5
    tools = [x["tool"] for x in FakeSession.log]
    assert tools.count("category_products") == 1 and tools.count("category_search_from_product_name") == 1
    assert sum(1 for x in FakeSession.log if x["tool"] == "product_reviews" and x["args"]["review_type"] == "Negative") == len(goods)
    assert all(x["args"].get("review_type") != "Positive" for x in FakeSession.log if x["tool"] == "product_reviews")
    pain = section(doc, "pain")["blocks"][0]["rows"]
    assert pain and all(r[1]["v"].endswith(f"/{len(goods)}") for r in pain)
    assert doc["title"].startswith("类目痛点：") and "AI 编出来的主题" not in all_renders(doc)
