"""卖家精灵网页。合成登录、隔离浏览器与独立数据仓，无出站请求。"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import json
import os
import sqlite3

import pytest
from ivyea_agent.desk.member import browser
from playwright.sync_api import sync_playwright

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import cache, member, routing, service, site_browser, sprite_rank, sprite_terms
from app.services.data_gateway.web_query import ReadUnavailable
from app.services.insight.keyword_source_warehouse import WarehouseSession
from app.services.warehouse import store

SOURCE = member.SPRITE
ASIN = "B0ABC01234"


@pytest.fixture
def grant(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(site_browser, "window", lambda *a, **k: nullcontext(None))
    monkeypatch.setattr(site_browser, "capture_session", lambda *a: {"cookies": []})
    member.connect_browser(SOURCE, json.dumps({"storage": {"cookies": []}}),
                           actor="admin", cap=None, on_demand=True, previous="")
    return member.permission(SOURCE)


def _sample(*args):
    row = sprite_terms.normalize({"term": "desk lamp", "volume": "12,345", "PPC竞价精准": "$0.64"})
    return {"rows": [row], "total": 18, "complete": False, "site": "US", "query": "desk lamp"}


def test_mining_one_fetch_two_projections_and_cached_report(grant, monkeypatch):
    monkeypatch.setattr(sprite_terms, "_read", _sample)
    session = WarehouseSession(grant, None)
    result = asyncio.run(session.keyword("desk lamp", "US"))
    assert result["metrics"]["search_volume"] == 12345
    assert "当前页" in result["errors"][1] and session.calls[0]["total"] == 18
    cached = asyncio.run(service.lookup("search_volume", source=SOURCE, keyword="Desk Lamp", site="US",
                                        cache_only=True, revision=grant["rev"]))
    assert cached["cached"] and cached["data"]["search_volume"] == 12345
    assert cached["source"] == SOURCE and cached["channel"] == "visible-grid"
    assert store.stats()[0]["fetches"] == 1
    assert len(store.observations(cache.address(SOURCE, grant["rev"], routing.KEYWORD, "desk lamp", "US")[0])) == 1
    assert asyncio.run(session.keyword_trend("desk lamp", "US"))["series"][0][1] == 12345
    with pytest.raises(ServiceError):
        asyncio.run(service.lookup("search_volume", source=SOURCE, keyword="desk lamp", site="CA", cache_only=True))


def test_mining_failure_cannot_publish_half_a_snapshot(grant, monkeypatch):
    monkeypatch.setattr(sprite_terms, "_read", _sample)
    store.stats()
    with sqlite3.connect(store.db_path()) as c:
        c.execute("""CREATE TRIGGER fail_terms BEFORE INSERT ON entries WHEN new.tool='web_mining'
                     BEGIN SELECT RAISE(ABORT, 'simulated storage failure'); END""")
    c.close()
    with pytest.raises(ServiceError) as err:
        asyncio.run(sprite_terms.get(grant, "desk lamp", "US"))
    assert err.value.status_code == 503
    for method in ("web_mining", routing.KEYWORD):
        key = cache.address(SOURCE, grant["rev"], method, "desk lamp", "US")[0]
        assert not store.get(key) and not store.observations(key)
    assert store.stats()[0]["fetches"] == 0


@pytest.mark.parametrize("reason", [browser.Halt("检测到登录页、验证码或账号警告，已停止，请在电脑上人工核对"),
                                    ServiceError(409, "卖家精灵未能恢复登录，请在「我的账号」重新登录并授权"),
                                    ReadUnavailable(409, "表格加载中断")])
def test_mining_login_failure_suspends_only_invalid_grants(grant, monkeypatch, reason):
    def fail(*args):
        raise reason

    monkeypatch.setattr(sprite_terms, "_read", fail)
    with pytest.raises(ServiceError):
        asyncio.run(sprite_terms.get(grant, "desk lamp", "US"))
    assert (SOURCE in member.configured()) == isinstance(reason, ReadUnavailable)
    assert not store.stats()[0]["entries"]


def test_rank_guard_does_not_preserve_invalid_login(grant, monkeypatch):
    def fail(*args, **kwargs):
        raise browser.Halt("会员页面已跳转或登录失效，已停止")

    monkeypatch.setattr(browser, "guard", fail)
    monkeypatch.setattr(sprite_rank, "collect",
                        lambda page, site, check, progress, **filters: sprite_rank._guard(page, site, check))
    with pytest.raises(ServiceError):
        asyncio.run(sprite_rank.fetch(grant, "US", lambda *args: None, path="1:2"))
    assert SOURCE not in member.configured()


class TestSpriteChrome:
    # Playwright 同步上下文占用当前线程的事件循环，只在这组页面测试期间保持。
    @pytest.fixture(scope="class")
    def local_browser(self):
        with sync_playwright() as pw:
            instance = pw.chromium.launch(channel="chrome")
            try:
                yield instance
            finally:
                instance.close()


    @pytest.mark.parametrize("mode", ["complete", "missing", "duplicate", "truncated", "changed", "page_error", "two_pagers"])
    @pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需专用本机 Chrome 浏览器")
    def test_reverse_pagination_contract(self, local_browser, mode):
        page = local_browser.new_page(service_workers="block")
        html = """
        <div class="el-select"><input value="US"></div>
        <input placeholder="单个ASIN">
        <button onclick="run()">立即查询</button>
        <div class="el-table">
          <div class="el-table__header-wrapper"><table><tr><th>关键词</th><th>月搜索量/增长率</th></tr></table></div>
          <div class="el-table__body-wrapper"><table><tbody id="rows"></tbody></table></div>
        </div>
        <div class="el-pagination"><span id="bounds"></span>
          <button class="btn-next" onclick="nextPage()">next</button>
        </div>
        <script>
        const mode="MODE";
        function run(){
            history.replaceState(null, "", "?q=B0ABC01234");
            rows.innerHTML="<tr><td>lamp</td><td>1,200</td></tr>";
            bounds.innerText="1-1 / 2";
            if(mode==="page_error") document.body.insertAdjacentHTML("beforeend",
                '<div role="alert" class="el-message el-message--error">查询失败</div>');
            if(mode==="two_pagers") document.body.insertAdjacentHTML("beforeend",
                '<div class="el-pagination">1-1 / 23</div>');
            if(mode==="truncated") document.querySelector(".btn-next").disabled=true;
        }
        function nextPage(){
            rows.innerHTML="<tr><td>"+(mode==="duplicate"?"Lamp":"desk lamp")+"</td><td>200</td></tr>";
            bounds.innerText=mode==="missing"?"":mode==="changed"?"2-2 / 3":"2-2 / 2";
        }
        </script>
        """.replace("MODE", mode)
        page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
        try:
            def read():
                return sprite_terms._read(page, ASIN, "US", True, lambda: None)

            if mode in {"page_error", "two_pagers"}:
                with pytest.raises(ReadUnavailable, match="网页|分页"):
                    read()
            elif mode in {"missing", "duplicate", "changed"}:
                with pytest.raises(ReadUnavailable, match="分页"):
                    read()
            else:
                result = read()
                assert result["complete"] == (mode == "complete") and result["total"] == 2
                assert [r["search_volume"] for r in result["rows"]] == ([1200, 200] if mode == "complete" else [1200])
        finally:
            page.close()


def test_switched_member_cannot_combine_report_evidence(grant, monkeypatch):
    from app.services.data_gateway import views

    adapter = views.Stored(SOURCE)
    original = adapter._read
    monkeypatch.setattr(sprite_terms, "_read", _sample)
    asyncio.run(sprite_terms.get(grant, "desk lamp", "US"))

    async def swap(*args, **kwargs):
        result = await original(*args, **kwargs)
        member.connect_browser(SOURCE, "other-synthetic", actor="admin", cap=None,
                               on_demand=False, previous=grant["rev"])
        return result

    monkeypatch.setattr(adapter, "_read", swap)
    with pytest.raises(ServiceError, match="账号"):
        asyncio.run(adapter.keyword_pipeline("desk lamp", "US"))


def test_agent_collection_states_partial_and_no_cross_site_fallback(grant, monkeypatch):
    from app.services import ivyea_ops_tools

    monkeypatch.setattr(sprite_terms, "_read", _sample)
    asyncio.run(sprite_terms.get(grant, "desk lamp", "US"))
    params = {"mode": "keyword", "query": "desk lamp", "data_source": SOURCE}
    report = asyncio.run(ivyea_ops_tools._market_collect(params))
    assert report["data_source"] == SOURCE
    terms = report["data"]["词表依据"]
    assert not terms["完整"] and terms["已入库"] == 1 and terms["网页总数"] == 18
    other = asyncio.run(ivyea_ops_tools._market_collect({**params, "marketplace": "CA"}))
    assert not other["data"] and other["warnings"] and other["data_source"] == SOURCE


@pytest.mark.parametrize("complete", [False, True])
def test_rank_observations_in_competitor_report_are_not_ad_attribution(grant, monkeypatch, complete):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.services.insight import ai, deep, doc, keyword_sources

    class Session(WarehouseSession):
        async def product(self, asin, site):
            return {"detail": {"title": "desk lamp", "monthly_sales_volume": 330}, "errors": {}}

    @asynccontextmanager
    async def open_session(on_spent=None):
        yield Session(grant, on_spent)

    async def reverse(*args, **kwargs):
        return {"rows": [
            sprite_terms.normalize({"term": "desk lamp", "volume": "10000", "广告排名": "第1页, 3 / 35"}),
            sprite_terms.normalize({"term": "warm lamp", "volume": "0", "自然排名": "第1页, 5 / 35"}),
            sprite_terms.normalize({"term": "blue lamp", "volume": "-", "自然排名": "第3页, 3 / 35"}),
        ], "fetched": 1, "cached": True, "total": 3 if complete else 9, "complete": complete}

    seen = []

    async def interpret(task, structure, facts, **kwargs):
        seen.append(facts)
        return {"text": "合成解读", "provider": "test"}

    monkeypatch.setattr(keyword_sources.get(SOURCE), "open", open_session)
    monkeypatch.setattr(sprite_terms, "get", reverse)
    monkeypatch.setattr(ai, "interpret", interpret)
    steps = []
    ctx = SimpleNamespace(step=lambda *args: steps.append(args), spent=lambda *_: None)
    result = asyncio.run(deep.run_competitor(ctx, {"asin": ASIN, "site": "US", "source": SOURCE}))
    facts, = seen
    assert facts["覆盖"]["完整"] is complete and facts["覆盖"]["读取"] == 3
    assert facts["观测到广告位词数"] == facts["自然位首页词数"] == 1
    assert facts["自然位未知词数"] == facts["月搜索量未知词数"] == 1
    assert facts["自然位首页占搜索量%"] is None
    assert steps[1][1] == ("ok" if complete else "partial")
    rendered = doc.to_markdown(result["doc"])
    assert "估算" in rendered and "排名" in rendered
    assert all(x not in rendered for x in ("靠广告撑", "前 60 个", "它在买的词", "全部流量词"))


@pytest.mark.parametrize("metric", ["keyword_trend", "asin_daily"])
def test_history_read_cannot_outlive_grant(grant, monkeypatch, metric):
    from app.services.insight import keyword_source_warehouse

    def replaced(*args):
        with member._db(True) as db:
            db.execute("UPDATE permissions SET changed=changed+1 WHERE source=?", (SOURCE,))
        return []

    session = WarehouseSession(grant, None)
    monkeypatch.setattr(keyword_source_warehouse, "observations", replaced)
    with pytest.raises(ServiceError, match="授权"):
        asyncio.run(getattr(session, metric)(ASIN, "US"))
