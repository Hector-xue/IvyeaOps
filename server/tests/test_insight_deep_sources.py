"""深度分析换数据源：竞品反查、Listing 改写能用关键词数据源协议里的任何一家；其余三项只能 Sorftime，
页面上要列出来、灰掉、写明为什么（不是不列）。

用假的 Helium 10 会话（协议字段）跑完整报告，守的是：报告只认 deep_inputs 交出来的统一字段，
数据声明 / 页脚写的是实际那家和它的单位，引擎把 source 收进参数（各报告的 validate 会丢它）。
"""
from __future__ import annotations

import asyncio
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


class FakeH10:
    id, label, unit, host = "helium10", "Helium 10", "次额度", "mcp.helium10.com"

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


def test_sorftime_only_kinds_list_the_others_greyed_with_a_reason():
    for key in ("deep_keyword", "deep_traffic", "deep_reviews"):
        kind = jobs.KINDS[key]
        assert not kind.sources and kind.source_note           # 只能用 Sorftime 的必须写明为什么
        opts = {o["id"]: o for o in jobs.source_options(kind)}
        assert set(opts) == set(keyword_sources.SOURCES)       # 每一家都列出来
        for sid in ("helium10", "xiyou"):
            assert opts[sid]["ready"] is False and kind.source_note in opts[sid]["note"]
    for key in ("deep_competitor", "deep_listing"):
        assert set(jobs.KINDS[key].sources) == set(DI.SOURCES) == set(keyword_sources.SOURCES)


def test_estimate_follows_the_chosen_source(h10):
    kind = jobs.KINDS["deep_competitor"]
    assert kind.estimate(jobs.clean_params(kind, {"asin": ASIN, "site": "US", "source": "helium10"})) == 4
    lk = jobs.KINDS["deep_listing"]
    assert lk.estimate(jobs.clean_params(lk, {"asins": [ASIN, "B0TEST0002"], "site": "US", "source": "helium10",
                                              "fields": ["title"]})) == 8
