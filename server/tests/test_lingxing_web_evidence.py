"""Lingxing web report evidence. Isolated DOM fixtures, no supplier credentials or traffic."""
import asyncio
import os
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import ads_board_service, warehouse
from app.services.data_gateway import (
    ad_detail_grid, member, promotion_grid, routing, shop_reports, site_browser, state, store_scope,
)


@pytest.mark.parametrize("invalid", ["", None, " "])
def test_web_selection_never_enters_api_with_invalid_revision(tmp_path, monkeypatch, invalid):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    member.connect_browser(routing.LX, "fixture", actor="admin", cap=None, on_demand=False, previous="")
    with state.db(True) as db:
        db.execute("UPDATE permissions SET rev=? WHERE source=?", (invalid, routing.LX))
    api = AsyncMock(return_value={"quality": "complete", "by_store": []})
    monkeypatch.setattr(ads_board_service, "board", api)
    with pytest.raises(ServiceError, match="授权"):
        asyncio.run(store_scope.board({"source": "web"}, "ads"))
    api.assert_not_awaited()


def test_empty_cached_ad_board_cannot_be_promoted_to_complete(monkeypatch):
    monkeypatch.setattr(member, "permission", lambda source: {"rev": "fixture"})
    monkeypatch.setattr(shop_reports, "check_grant", lambda _: {})
    monkeypatch.setattr(shop_reports, "snapshot", lambda rev, name: {"kind": name, "rows": [], "fetched": 1})
    result = asyncio.run(store_scope.board({"source": "web"}, "ads"))
    assert result["quality"] == "missing" and result["note"]


browser = pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="isolated Chromium only")


@browser
def test_empty_ad_grid_requires_positive_evidence():
    html = """<div class="select-shop-contaign"><div class="shop-name">测试-US</div></div>
    <input class="campaign-report-date" value="2026-01-03 - 2026-01-09">
    <div class="dataTables_info">共 0 条</div><select name="contentTable_length"><option>20</option></select>
    <div class="dataTables_scrollBody"><table id="contentTable"><thead><tr>
    <th>用户搜索词</th><th>曝光量</th><th>点击</th><th>花费</th><th>广告销售额</th><th>广告订单</th>
    </tr></thead><tbody><tr><td class="dataTables_empty">没有匹配结果</td></tr></tbody></table></div>"""
    path = site_browser.TERM_PATH
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        page.context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
        page.goto(site_browser.ADS_ORIGIN + path)

        def read():
            return ad_detail_grid.read_shop(page, True, ("191", "测试-US", "测试-US"),
                                            path, ad_detail_grid.period(page), lambda: None)

        assert read() == ([], 1)
        for text in ("当前账号无权访问", "请求失败", "请重新登录", "unexpected text"):
            page.locator("td").evaluate("(e, t)=>e.innerText=t", text)
            with pytest.raises(ServiceError):
                read()
        page.locator("td").evaluate("e=>e.innerText='没有匹配结果'")
        page.evaluate("document.body.insertAdjacentHTML('beforeend','<div role=alert>请求失败</div>')")
        with pytest.raises(ServiceError):
            read()


@browser
def test_promotion_empty_errors_and_verification_never_replace_calendar():
    html = """<input class="el-range-input" value="2026-03-01"><input class="el-range-input" value="2026-03-07">
      <div class="vxe-table--main-wrapper"><table><thead><tr>
      <th>店铺</th><th>促销状态</th><th>活动时间</th><th>活动名称</th><th>活动ID</th>
      </tr></thead><tbody></tbody></table></div><div class="vxe-table--empty-content">暂无数据</div>"""
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}) as page:
        page.context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
        page.goto("https://erp.lingxing.com/erp/schedule")

        def read():
            return promotion_grid._read_table(page, lambda: None, "/erp/schedule", orders=False, progress=None)

        assert read() == ([], 1, ("2026-03-01", "2026-03-07"))
        for text in ("当前账号无权访问", "请求失败", "安全验证", "unexpected text"):
            page.locator(".vxe-table--empty-content").evaluate("(e, t)=>e.innerText=t", text)
            with pytest.raises(ServiceError):
                read()
        page.locator(".vxe-table--empty-content").evaluate("e=>e.innerText='暂无数据'")
        page.evaluate("document.body.insertAdjacentHTML('beforeend','<div role=alert>请先登录</div>')")
        with pytest.raises(ServiceError):
            read()



@pytest.mark.parametrize("site", ["US", "CA"])
def test_web_tool_store_alias_must_match_site(monkeypatch, site):
    from app.services.data_gateway import performance

    saved = {"2026-01-01": ([{"shop": "示例-US", "country": "US"}], 1)}
    sid = performance.stores_for(saved, "USD")["示例-US"]["sid"]
    monkeypatch.setattr(member, "permission", lambda source: {"rev": "fixture"})
    monkeypatch.setattr(shop_reports, "check_grant", lambda _: {})
    monkeypatch.setattr(performance.bi_sync, "currency", lambda: "USD")
    monkeypatch.setattr(performance, "snapshot", lambda rev, currency: saved)
    row = {"shop": "示例-US", "site": site, "currency": "USD", "campaign_id": "1", "ads_sales": 80, "ads_cost": 20}
    monkeypatch.setattr(shop_reports, "snapshot", lambda rev, name: {"kind": name, "rows": [row], "fetched": 1})
    job = store_scope.board({"source": "web", "sids": [sid]}, "ads")
    if site == "US":
        result = asyncio.run(job)
        assert result["by_store"][0]["sid"] == sid and result["totals"]["spend"] == 20
    else:
        with pytest.raises(ServiceError, match="店铺"):
            asyncio.run(job)


@browser
@pytest.mark.parametrize("drift", [False, True])
def test_ad_grid_after_shop_switch_waits_for_rows_and_rechecks_shop(drift):
    html = """<div class="select-shop-contaign"><button class="shop-name">原店-US</button></div>
      <div class="shop-list"><a data-profile_id="2" onclick="switchShop()">新店-US</a></div>
      <div class="dataTables_scrollBody"><table id="contentTable"><tbody></tbody></table></div>
      <script>function switchShop() {
        const name = document.querySelector('.shop-name');
        name.textContent = '新店-US';
        setTimeout(() => {
          if (window.drift) name.textContent = '原店-US';
          document.querySelector('tbody').innerHTML = '<tr><td>ready</td></tr>';
        }, window.drift ? 1400 : 14500);
      }</script>"""
    path = site_browser.SP_PRODUCTS
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        page.context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
        page.goto(site_browser.ADS_ORIGIN + path)
        page.set_default_timeout(12000)
        page.evaluate("d => { window.drift = d }", drift)
        profile = ("2", "新店-US", "新店-US")
        if drift:
            with pytest.raises(ServiceError, match="店铺切换未完成"):
                ad_detail_grid.select_shop(page, profile, lambda: None, path)
        else:
            ad_detail_grid.select_shop(page, profile, lambda: None, path)
            assert ad_detail_grid.selected(page) == "新店-US"
            assert page.locator(ad_detail_grid.ROW).all_inner_texts() == ["ready"]
