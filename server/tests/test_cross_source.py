"""多源交叉验证：比对规则、报告里那张表、只在真配了两家以上时才做。

钉住的是：
  * 相对差 ≤10% 一致、≤30% 有出入、更大差异大；排名阈值放宽；评分按分差；
  * 只有一家取到的指标标「只有一家」，不参与一致性计数；三家以上指出偏离最大的那家；
  * 一家失败不拖垮其它家，表里写明哪家没取到；
  * 主数据源排第一，未配置的源被剔掉，凑不够两家就不做；
  * 市场调研流：对比表作为报告开头的一段推给前端，再把用法交给写报告的 AI；
    不勾交叉验证时流程和以前一样。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services import cross_source as cs
from app.services import market_research


def _snap(src, label, error=None, **metrics):
    return {"source": src, "label": label, "metrics": metrics, "error": error}


def test_levels_by_relative_gap():
    r = cs.compare([
        _snap("sorftime", "Sorftime", search_volume=41200, total_sales=12000, avg_price=25.0, cpc=1.0, competitors=500),
        _snap("sellersprite", "卖家精灵", search_volume=39000, total_sales=9000, avg_price=40.0, cpc=None, competitors=None),
    ], "keyword")
    by = {row["key"]: row for row in r["rows"]}
    assert by["search_volume"]["level"] == "agree"          # 差 5.5%
    assert by["total_sales"]["level"] == "differ"           # 差 28.6%
    assert by["avg_price"]["level"] == "diverge"            # 差 46%
    assert by["cpc"]["level"] == "single"                   # 只有一家
    assert r["counts"] == {"agree": 1, "differ": 1, "diverge": 1} and r["compared"] == 3


def test_rating_uses_absolute_gap_and_rank_is_looser():
    r = cs.compare([
        _snap("a", "A", rating=4.3, bsr=1000, price=20.0),
        _snap("b", "B", rating=4.5, bsr=1140, price=20.0),
    ], "asin")
    by = {row["key"]: row for row in r["rows"]}
    assert by["rating"]["level"] == "differ" and abs(by["rating"]["gap"] - 0.2) < 1e-9
    assert by["bsr"]["level"] == "agree"                    # 13% 在排名的 15% 以内
    assert by["price"]["level"] == "agree"


def test_three_sources_name_the_outlier():
    r = cs.compare([
        _snap("a", "A", price=20.0), _snap("b", "B", price=21.0), _snap("c", "C", price=35.0),
    ], "asin")
    price = next(row for row in r["rows"] if row["key"] == "price")
    assert price["level"] == "diverge" and price["outlier"] == "c"


def test_markdown_lists_every_source_and_failures():
    r = cs.compare([
        _snap("sorftime", "Sorftime", search_volume=41200, total_sales=12000),
        _snap("sellersprite", "卖家精灵", error="secret-key 无效"),
    ], "keyword")
    md = cs.to_markdown(r)
    assert md.startswith("## 多源交叉验证")
    assert "| 指标 | Sorftime | 卖家精灵 | 一致性 |" in md
    assert "| 月搜索量 | 41,200 | — | 只有一家 |" in md
    assert "卖家精灵 这次没取到数据：secret-key 无效" in md
    assert "没法交叉比对" in md                             # 能对上的不足两家
    assert "都没取到" not in md                              # 两家都没有的指标不进表


def test_prompt_block_tells_the_ai_how_to_use_it():
    r = cs.compare([_snap("a", "A", price=20.0), _snap("b", "B", price=40.0)], "asin")
    block = cs.prompt_block(r, "A")
    assert "主体数据来自「A」" in block and "差异大」的必须把各家的数都写出来" in block
    assert "## 多源交叉验证" not in block                   # 表已经在报告开头了，别让它再画一遍


def test_snapshot_failure_is_contained(monkeypatch):
    async def boom(*_a, **_k):
        raise RuntimeError("连不上")
    monkeypatch.setattr(cs, "_sorftime_keyword", boom)
    snap = asyncio.run(cs.snapshot("sorftime", "keyword", "x", "US"))
    assert snap["error"] == "连不上" and snap["label"] == "Sorftime"


def test_configured_needs_a_key(monkeypatch):
    from app.core import hub_settings
    from app.services import custom_source_registry as registry
    keys = {"sorftime_key": "k", "sellersprite_key": ""}
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: keys.get(k, d))
    monkeypatch.setattr(registry, "list_all", lambda redact=True: [
        {"id": "erp", "name": "我的 ERP", "enabled": True, "surfaces": ["market"],
         "capabilities": {"keyword_pipeline": {}, "home_keyword_pulse": {}}},
        {"id": "off", "name": "停用的", "enabled": False, "surfaces": ["market"]},
        {"id": "home", "name": "只接首页", "enabled": True, "surfaces": ["home"]},
    ])
    assert cs.configured("market") == [{"id": "sorftime", "label": "Sorftime", "modes": ["keyword", "asin"]},
                                       {"id": "custom:erp", "label": "我的 ERP", "modes": ["keyword"]}]


@pytest.mark.parametrize("module_name, attr", [("app.services.market_research", "cross_list"),
                                               ("app.routers.playbook", "_cross_list")])
def test_cross_list_keeps_primary_first_and_drops_unconfigured(monkeypatch, module_name, attr):
    import importlib
    cross_list = getattr(importlib.import_module(module_name), attr)
    monkeypatch.setattr(cs, "configured", lambda surface="market": [{"id": "sorftime", "label": "S"},
                                                                   {"id": "sellersprite", "label": "卖家精灵"}])
    assert cross_list("sellersprite", ["sorftime", "sellersprite", "nope"]) == ["sellersprite", "sorftime"]
    assert cross_list("sorftime", []) == []
    assert cross_list("sorftime", ["sorftime"]) == []


def _events(gen):
    async def run():
        out = []
        async for chunk in gen:
            for line in chunk.splitlines():
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
        return out
    return asyncio.run(run())


def _fake_pipelines(monkeypatch):
    from app.services import sellersprite_service, sorftime_service

    async def kw(q, m, prog=None):
        return {"keyword_detail": {"monthly_search_volume": 1}}, []
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", kw)
    monkeypatch.setattr(sellersprite_service, "keyword_pipeline", kw)
    monkeypatch.setattr(cs, "configured", lambda surface="market": [{"id": "sorftime", "label": "Sorftime"},
                                                                   {"id": "sellersprite", "label": "卖家精灵"}])

    async def snap(source, mode, query, marketplace):
        v = {"sorftime": 41200, "sellersprite": 39000}[source]
        return _snap(source, cs.label_of(source), search_volume=v)
    monkeypatch.setattr(cs, "snapshot", snap)


def test_market_research_stream_puts_the_table_first(monkeypatch):
    from app.routers import market
    from app.services import ai_synthesis_service
    _fake_pipelines(monkeypatch)
    seen = {}

    async def synth(mode, q, m, data, source="Sorftime", extra=""):
        seen["extra"], seen["source"] = extra, source
        yield "ivyea-agent", "正文"
    monkeypatch.setattr(ai_synthesis_service, "synthesize", synth)

    req = market.ResearchReq(mode="keyword", query="yoga mat", marketplace="US", data_source="sorftime",
                             cross_sources=["sellersprite"])
    ev = _events(market._run_research(req))
    src = next(e for e in ev if e["type"] == "source")
    assert src["cross"] == ["sorftime", "sellersprite"] and "交叉验证 卖家精灵" in src["label"]
    tokens = [e for e in ev if e["type"] == "token"]
    assert tokens[0]["text"].startswith("## 多源交叉验证") and tokens[-1]["text"] == "正文"
    assert [e["source"] for e in ev if e["type"] == "crosscheck" and e["phase"] == "source"] == ["Sorftime", "卖家精灵"]
    assert seen["source"] == "Sorftime" and "主体数据来自「Sorftime」" in seen["extra"]
    assert next(e for e in ev if e["type"] == "done")["cross"] == ["sorftime", "sellersprite"]


def test_without_cross_the_stream_is_unchanged(monkeypatch):
    from app.routers import market
    from app.services import ai_synthesis_service
    _fake_pipelines(monkeypatch)

    async def synth(mode, q, m, data, source="Sorftime", extra=""):
        assert extra == ""
        yield "ivyea-agent", "正文"
    monkeypatch.setattr(ai_synthesis_service, "synthesize", synth)
    ev = _events(market._run_research(market.ResearchReq(mode="keyword", query="x", data_source="sorftime")))
    assert [e["text"] for e in ev if e["type"] == "token"] == ["正文"]
    assert not any(e["type"] == "crosscheck" for e in ev)


def test_playbook_stream_passes_crosscheck(monkeypatch):
    from app.routers import playbook
    from app.services import playbook_synthesis_service
    _fake_pipelines(monkeypatch)
    seen = {}

    async def synth(mode, q, m, price, cost, data, source="Sorftime", extra=""):
        seen["extra"] = extra
        yield "ivyea-agent", "手册"
    monkeypatch.setattr(playbook_synthesis_service, "synthesize", synth)
    req = playbook.PlaybookReq(mode="keyword", query="yoga mat", price="25", data_source="sellersprite",
                               cross_sources=["sorftime"])
    ev = _events(playbook._run(req))
    assert next(e for e in ev if e["type"] == "token")["text"].startswith("## 多源交叉验证")
    assert "主体数据来自「卖家精灵」" in seen["extra"]


def test_sorftime_keyword_reads_the_live_shape(monkeypatch):
    """Sorftime 真实返回是 {doc, data}，字段 snake_case、数字是字符串。"""
    from contextlib import asynccontextmanager

    from app.services import category_service, sorftime_service

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        return tool, {"doc": {}, "data": {"monthly_search_volume": "41,200", "recommended_cpc_bid": "1.25",
                                          "search_result_competitor_count": "3500"}}, None

    async def cat(q, m, *a, **k):
        return {"summary": {"total_sales": 120000, "avg_price": 26.4}}
    monkeypatch.setattr(sorftime_service, "_make_client", client)
    monkeypatch.setattr(sorftime_service, "_safe_call", call)
    monkeypatch.setattr(category_service, "fetch_category", cat)
    got = asyncio.run(cs._sorftime_keyword("yoga mat", "US"))
    assert got["error"] is None and got["metrics"] == {"search_volume": 41200.0, "cpc": 1.25, "competitors": 3500.0,
                                                       "total_sales": 120000.0, "avg_price": 26.4}


def test_sellersprite_keyword_reads_the_normalized_shape():
    class Fake:
        async def home_market_metrics(self, q, m):
            return {"search_volume": 39000.0, "total_sales": 98000.0, "avg_price": 24.9, "error": None}

        async def home_keyword_pulse(self, q, m):
            return {"detail": {"searchVolume": 39000.0, "averageCpc": 1.1, "products": 4100}, "detail_error": None}
    got = asyncio.run(cs._generic_keyword(Fake(), "yoga mat", "US"))
    assert got["metrics"] == {"search_volume": 39000.0, "total_sales": 98000.0, "avg_price": 24.9,
                              "cpc": 1.1, "competitors": 4100.0}


def test_generic_keyword_reports_why_when_nothing_came_back():
    class Down:
        async def home_market_metrics(self, q, m):
            raise RuntimeError("secret-key 无效")

        async def home_keyword_pulse(self, q, m):
            return {"detail": None, "detail_error": "卖家精灵 key 未配置"}
    got = asyncio.run(cs._generic_keyword(Down(), "x", "US"))
    assert "secret-key 无效" in got["error"] and "key 未配置" in got["error"]


def test_configured_lists_modes_and_skips_customs_without_snapshot_caps(monkeypatch):
    from app.core import hub_settings
    from app.services import custom_source_registry as registry
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: {"sorftime_key": "k"}.get(k, d))
    monkeypatch.setattr(registry, "list_all", lambda redact=True: [
        {"id": "kwonly", "name": "只有流水线", "enabled": True, "surfaces": ["market"], "capabilities": {"keyword_pipeline": {}}},
        {"id": "xy", "name": "西柚", "enabled": True, "surfaces": ["market"],
         "capabilities": {"keyword_pipeline": {}, "home_market_metrics": {}}},
        {"id": "full", "name": "全的", "enabled": True, "surfaces": ["market"],
         "capabilities": {"keyword_pipeline": {}, "home_keyword_pulse": {}, "home_asin_pulse": {}}},
    ])
    got = {s["id"]: s["modes"] for s in cs.configured("market")}
    assert got == {"sorftime": ["keyword", "asin"], "custom:xy": ["keyword"], "custom:full": ["keyword", "asin"]}


def test_cross_list_respects_mode(monkeypatch):
    from app.routers import market
    monkeypatch.setattr(cs, "configured", lambda surface="market": [
        {"id": "sorftime", "label": "S", "modes": ["keyword", "asin"]},
        {"id": "custom:xy", "label": "西柚", "modes": ["keyword"]}])
    monkeypatch.setattr(market_research, "normalize_data_source", lambda v: v)
    assert market_research.cross_list("sorftime", ["custom:xy"], "keyword") == ["sorftime", "custom:xy"]
    assert market_research.cross_list("sorftime", ["custom:xy"], "asin") == []


def test_slow_source_does_not_hold_the_report(monkeypatch):
    """主数据齐了以后只再等 GRACE 秒；没回的那家标出来，报告照常出。"""
    from app.routers import market
    from app.services import ai_synthesis_service
    _fake_pipelines(monkeypatch)
    monkeypatch.setattr(cs, "GRACE_AFTER_PRIMARY_S", 0.3)

    async def snap(source, mode, query, marketplace):
        if source == "sellersprite":
            await asyncio.sleep(30)
        return _snap(source, cs.label_of(source), search_volume=41200)
    monkeypatch.setattr(cs, "snapshot", snap)

    async def synth(mode, q, m, data, source="Sorftime", extra=""):
        yield "ivyea-agent", "正文"
    monkeypatch.setattr(ai_synthesis_service, "synthesize", synth)
    t0 = __import__("time").time()
    ev = _events(market._run_research(market.ResearchReq(query="x", data_source="sorftime", cross_sources=["sellersprite"])))
    assert __import__("time").time() - t0 < 5
    table = next(e for e in ev if e["type"] == "token")["text"]
    assert "卖家精灵 这次没取到数据：主报告的数据已经齐了" in table
    assert [e["text"] for e in ev if e["type"] == "token"][-1] == "正文"


def test_dropped_source_is_explained(monkeypatch):
    from app.routers import market
    from app.services import ai_synthesis_service
    _fake_pipelines(monkeypatch)
    monkeypatch.setattr(cs, "configured", lambda surface="market": [
        {"id": "sorftime", "label": "Sorftime", "modes": ["keyword", "asin"]},
        {"id": "sellersprite", "label": "卖家精灵", "modes": ["keyword"]}])

    async def synth(mode, q, m, data, source="Sorftime", extra=""):
        yield "ivyea-agent", "正文"
    monkeypatch.setattr(ai_synthesis_service, "synthesize", synth)

    async def apipe(q, m, prog=None):
        return {"product_detail": {"title": "x"}}, []
    from app.services import sorftime_service
    monkeypatch.setattr(sorftime_service, "asin_pipeline", apipe)
    ev = _events(market._run_research(market.ResearchReq(mode="asin", query="B0X", data_source="sorftime",
                                                          cross_sources=["sellersprite"])))
    assert any(e["type"] == "warn" and "不参与交叉验证" in e["detail"] for e in ev)
    assert not any(e["type"] == "crosscheck" for e in ev)


def test_empty_primary_cancels_cross_collection(monkeypatch):
    from app.routers import market
    from app.services import sorftime_service
    _fake_pipelines(monkeypatch)
    state = {"cancelled": False}

    async def empty(q, m, prog=None):
        return {}, ["接口没返回"]
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", empty)
    monkeypatch.setattr(cs, "GRACE_AFTER_PRIMARY_S", 0.2)

    async def snap(source, mode, query, marketplace):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise
        return _snap(source, source)
    monkeypatch.setattr(cs, "snapshot", snap)
    ev = _events(market._run_research(market.ResearchReq(query="x", data_source="sorftime", cross_sources=["sellersprite"])))
    assert ev[-1]["type"] == "error"
    assert state["cancelled"]


def test_aborted_stream_cancels_collection(monkeypatch):
    """点了停止 / 关了页面：生成流被关掉时，还在跑的主采集和交叉验证一起取消。"""
    from app.routers import market
    from app.services import sorftime_service
    _fake_pipelines(monkeypatch)
    state = {"primary": False, "cross": False}

    async def slow_kw(q, m, prog=None):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            state["primary"] = True
            raise
        return {}, []
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", slow_kw)

    async def snap(source, mode, query, marketplace):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            state["cross"] = True
            raise
        return _snap(source, source)
    monkeypatch.setattr(cs, "snapshot", snap)

    async def run():
        gen = market._run_research(market.ResearchReq(query="x", data_source="sorftime", cross_sources=["sellersprite"]))
        async for chunk in gen:
            if '"crosscheck"' in chunk:
                break
        await asyncio.sleep(0.1)          # 让两边都真正跑起来（在请求途中）再断开
        await gen.aclose()
        await asyncio.sleep(0.05)
    asyncio.run(run())
    assert state == {"primary": True, "cross": True}
