"""深度分析换数据源：竞品反查、Listing 改写能用关键词数据源协议里的任何一家；关键词竞争要会 keyword_trend 的、
流量异动要会 asin_daily 的（2026-12-15 接上 Helium 10 / 西柚）；评论聚类只能 Sorftime。
不能用的那家页面上要列出来、灰掉、写明为什么（不是不列）。

用假的 Helium 10 会话（协议字段）跑完整报告，守的是：报告只认 deep_inputs 交出来的统一字段，
数据声明 / 页脚写的是实际那家和它的单位，引擎把 source 收进参数（各报告的 validate 会丢它）。
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from contextlib import asynccontextmanager
from typing import Any, Dict, List

import pytest

from app.services.insight import ai, deep_inputs as DI, doc as D, jobs, keyword_sources, kinds

kinds.load()

ASIN = "B0TEST0001"


def _row(kw: str, sv: float, organic_page: int | None, ad_page: int | None) -> Dict[str, Any]:
    pos = (lambda pg: {"page": pg, "pos": 3, "of": None} if pg else None)     # 和 helium10._pos 一样
    return {"keyword": kw, "kind": "", "search_volume": sv, "bid": 1.2, "bid_range": "",
            "organic": pos(organic_page), "ad": pos(ad_page), "organic_time": "", "ad_time": "",
            "growth_12m": None, "growth_3m": None, "click_conversion": None, "acos": None}


class FakeH10Session:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def spent(self) -> int:
        return len(self.calls)

    def unreachable(self, *errors):
        return None

    async def product(self, asin, site):
        self.calls += [{"tool": "get_listing_details", "ok": True}] * 3
        return {"detail": {"title": "Fake Mat", "brand": "Acme", "price": 29.99, "review_count": 1200, "star_rating": 4.5},
                "content": {"title": "Fake Mat", "description": "THICK: soft\nGRIP: no slip"},
                "customers_say": {}, "category": "", "errors": {}}

    async def own_terms(self, asin, site):
        self.calls.append({"tool": "get_keywords_by_asin", "ok": True})
        return {"terms": [_row("yoga mat", 90000, 1, None), _row("thick yoga mat", 20000, None, 1)], "core": [], "error": None}

    async def rival_terms(self, asins, site):
        self.calls.append({"tool": "get_keywords_by_asin", "ok": True})
        return {a: [_row("yoga mat", 90000, 1, None), _row("thick yoga mat", 20000, None, 1),
                    _row("exercise mat", 30000, 3, None)] for a in asins}

    async def keyword(self, kw, site):
        self.calls += [{"tool": "analyze_keywords", "ok": True}] * 3
        serp = [{"rank": i + 1, "asin": f"B0SERP{i:04d}", "title": f"Mat {i}", "brand": "", "seller": "",
                 "price": 20.0 + i, "units": 1000 - i * 40, "share": None, "rating": 4.5, "reviews": 300 + i * 50}
                for i in range(20)]
        serp[4]["asin"] = ASIN
        return {"metrics": {"search_volume": 90000, "bid": 1.3, "click_conversion": None},
                "extends": [{"keyword": "thick yoga mat", "kind": "", "words": 3, "search_volume": 20000, "bid": 1.1,
                             "click_conversion": None, "acos": None, "growth_12m": None, "growth_3m": None, "peak": []}],
                "serp": serp, "errors": (None, None, None), "empty": False}

    async def keyword_trend(self, kw, site):
        self.calls.append({"tool": "get_keywords_search_volume_history", "ok": True})
        months = [f"{y}-{m:02d}" for y in (2025, 2026) for m in range(1, 13)]
        return {"series": [(m, 80000 + i * 500) for i, m in enumerate(months)], "error": None}

    async def asin_daily(self, asin, site):
        self.calls += [{"tool": "get_asin_traffic_trends", "ok": True}, {"tool": "get_asin_info_trends", "ok": True}]
        days = [(date(2026, 12, 14) - timedelta(days=89 - i)).isoformat() for i in range(90)]
        organic = [(d, 1000 if i < 76 else 600) for i, d in enumerate(days)]       # 最近 14 天里后 7 天自然流量掉了四成
        ad = [(d, 200) for d in days]
        return {"metric": {"label": "流量", "unit": "次", "what": "测试：自然 + 广告流量"},
                "series": [(d, o + a) for (d, o), (_d, a) in zip(organic, ad)], "organic": organic, "ad": ad,
                "prices": [(d, 19.99) for d in days], "bsr": [], "errors": [], "error": None}


class FakeH10:
    id, label, unit, host = "helium10", "Helium 10", "次额度", "mcp.helium10.com"
    CAPS = frozenset({"keyword_trend", "asin_daily"})

    def estimate_trend(self):
        return 1

    def estimate_daily(self):
        return 2

    def ready(self):
        return True, ""

    def estimate(self, mode, rivals, seeds):
        return 0

    def estimate_asin(self, products, terms):
        return 3 * products + terms

    @asynccontextmanager
    async def open(self, on_spent=None):
        yield FakeH10Session()


@pytest.fixture()
def h10(monkeypatch, tmp_path):
    monkeypatch.setitem(keyword_sources.SOURCES, "helium10", FakeH10())

    async def _interp(task, structure, facts, *, limit=900, agent=""):
        return {"text": "## 结论\n测试", "provider": "fake", "error": None}

    async def _struct(task, schema, payload, **kw):
        return {"data": {"title": "Fake Thick Yoga Mat Non Slip", "bullets": ["THICK: yoga mat"] * 5, "notes": "测试"},
                "provider": "fake", "error": None}

    monkeypatch.setattr(ai, "interpret", _interp)
    monkeypatch.setattr(ai, "structured", _struct)
    root = tmp_path / "insight"
    root.mkdir()
    monkeypatch.setattr(jobs, "root_dir", lambda: root)


def _run(key: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    async def go():
        meta = jobs.create(key, raw)
        return await jobs.wait(meta["id"])
    job = asyncio.run(go())
    assert job["status"] == "done", job.get("error")
    return job


def test_competitor_runs_on_helium10(h10):
    job = _run("deep_competitor", {"asin": ASIN, "site": "US", "source": "helium10"})
    assert job["params"]["source"] == "helium10"
    doc = job["result"]["doc"]
    md = D.to_markdown(doc)
    assert "数据来自 Helium 10" in md and "次额度" in doc["meta"]
    assert "Sorftime" not in doc["meta"]
    assert job["result"]["facts"]["流量词数"] == 3
    assert job["result"]["spent"] == 4                      # 详情 3 次 + 反查 1 次


def test_listing_runs_on_helium10(h10):
    job = _run("deep_listing", {"asins": [ASIN], "site": "US", "source": "helium10", "fields": ["title"], "style": "professional"})
    assert "数据来自 Helium 10" in D.to_markdown(job["result"]["doc"])


def test_source_defaults_to_sorftime_and_unsupported_ones_are_refused(h10):
    kind = jobs.KINDS["deep_competitor"]
    assert jobs.clean_params(kind, {"asin": ASIN, "site": "US"})["source"] == "sorftime"
    with pytest.raises(ValueError, match="不能用数据源"):
        jobs.clean_params(jobs.KINDS["deep_competitor"], {"asin": ASIN, "site": "US", "source": "no-such"})


def test_every_source_is_listed_and_the_unusable_ones_say_why():
    reviews = jobs.KINDS["deep_reviews"]
    assert not reviews.sources and reviews.source_note       # 只能用 Sorftime 的必须写明为什么
    for key in ("deep_keyword", "deep_traffic", "deep_reviews"):
        kind = jobs.KINDS[key]
        opts = {o["id"]: o for o in jobs.source_options(kind)}
        assert set(opts) == set(keyword_sources.SOURCES)       # 每一家都列出来
        for sid, o in opts.items():
            if sid not in (kind.sources or ("sorftime",)):
                assert o["ready"] is False and o["note"], (key, sid)
    for key in ("deep_competitor", "deep_listing"):
        assert set(jobs.KINDS[key].sources) == set(DI.SOURCES) == set(keyword_sources.SOURCES)


def test_capabilities_decide_who_can_run_keyword_and_traffic():
    """能不能跑按适配器声明的能力（CAPS）来，不按数据源 id 写死。"""
    assert set(jobs.KINDS["deep_keyword"].sources) == {"sorftime", "helium10", "xiyou", "web:sellersprite"}
    assert set(jobs.KINDS["deep_traffic"].sources) == {"sorftime", "xiyou", "web:sellersprite"}
    h10 = {o["id"]: o for o in jobs.source_options(jobs.KINDS["deep_traffic"])}["helium10"]
    assert "按天" in h10["note"]                              # 写的是 Helium 10 自己缺什么，不是笼统的「只能 Sorftime」
    for s in keyword_sources.SOURCES.values():
        for cap in s.CAPS:
            assert cap in ("keyword_trend", "asin_daily")
            sess = {"keyword_trend": "keyword_trend", "asin_daily": "asin_daily"}[cap]
            assert any(hasattr(c, sess) for c in vars(__import__(type(s).__module__, fromlist=["x"])).values()
                       if isinstance(c, type) and c.__name__.endswith("Session")), (s.id, cap)


def test_keyword_competition_runs_on_helium10(h10):
    job = _run("deep_keyword", {"keyword": "yoga mat", "site": "US", "asin": ASIN, "source": "helium10"})
    doc, facts = job["result"]["doc"], job["result"]["facts"]
    assert "数据来自 Helium 10" in D.to_markdown(doc) and "Sorftime" not in doc["meta"]
    assert facts["月搜索量"] == 90000
    assert facts["近3月同比%"] is not None                    # 月搜索量走势接上了，趋势信号灯有依据
    assert facts["首页统计"]["top3_listing_sales_volume_share"] is not None   # 首页统计由前 20 个商品算
    assert facts["你的商品在这个词下"]["首页前 20 名次"] == "第 5 名"
    assert job["result"]["spent"] == 3 + 1 + 1               # 词三样 + 走势 + 反查本品


def test_traffic_on_a_source_with_organic_and_ad_split(h10, monkeypatch):
    fake = FakeH10()
    fake.id, fake.label, fake.unit = "xiyou", "西柚", "积分"
    monkeypatch.setitem(keyword_sources.SOURCES, "xiyou", fake)
    job = _run("deep_traffic", {"asin": ASIN, "site": "US", "source": "xiyou"})
    doc, facts = job["result"]["doc"], job["result"]["facts"]
    md = D.to_markdown(doc)
    assert "数据来自 西柚" in md and "日流量" in md and "日销量" not in md
    assert facts["程序结论"] in ("明显下跌", "轻微下跌")
    assert any(c.startswith("自然流量在掉") for c in facts["程序找到的可能原因"])
    assert not any(c.startswith("广告流量减少") for c in facts["程序找到的可能原因"])    # 广告流量没动


def test_estimate_follows_the_chosen_source(h10):
    kk = jobs.KINDS["deep_keyword"]
    assert kk.estimate(jobs.clean_params(kk, {"keyword": "yoga mat", "site": "US", "source": "helium10"})) == 0 + 1
    assert kk.estimate(jobs.clean_params(kk, {"keyword": "yoga mat", "site": "US", "asin": ASIN, "source": "helium10"})) == 0 + 1 + 1
    kind = jobs.KINDS["deep_competitor"]
    assert kind.estimate(jobs.clean_params(kind, {"asin": ASIN, "site": "US", "source": "helium10"})) == 4
    lk = jobs.KINDS["deep_listing"]
    assert lk.estimate(jobs.clean_params(lk, {"asins": [ASIN, "B0TEST0002"], "site": "US", "source": "helium10",
                                              "fields": ["title"]})) == 8
