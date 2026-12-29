"""网页广告按实际报表日期对账，网页夹具不联网。"""

import os
from unittest.mock import Mock

import pytest

from app.core.errors import ServiceError
from app.services.data_gateway import ad_catalog, ad_detail_grid, ads_grid, member, products, routing, shop_reports, site_browser


DATES = ["2026-04-02", "2026-04-08"]


@pytest.mark.parametrize("window", [None, ["2026-04-04", "2026-04-10"], DATES])
def test_profit_must_be_for_the_same_period(monkeypatch, window):
    item = {"shop": "演示", "site": "US", "campaign_id": "1", "group_id": "2", "profile_id": "3",
            "ad_type": "SP", "currency": "CAD", "asin": "B000000000", "msku": "example"}

    def snapshot(rev, kind):
        if kind == "settlement":
            return {"fetched": 1, "period": window, "rows": [{**item, "profit": 17}]}
        return {"fetched": 1, "period": DATES, "rows": [item]}

    monkeypatch.setattr(shop_reports, "snapshot", snapshot)
    monkeypatch.setattr(products, "snapshot", lambda: {"rows": []})
    monkeypatch.setattr(member, "permission", Mock(side_effect=ServiceError(403, "未授权")))
    catalog = ad_catalog.Catalog("fixture", "7d", DATES)
    assert catalog.enrich(item).get("profit") == (17 if window == DATES else None)


@pytest.mark.parametrize("failed", [True, False])
def test_old_grid_handles_are_released_even_on_failure(failed):
    page = Mock()
    handle = page.locator.return_value.first.element_handle.return_value
    complete = page.wait_for_function.return_value
    action = Mock()
    if failed:
        action.side_effect = ValueError("cancel")
        with pytest.raises(ValueError, match="cancel"):
            ads_grid.wait_for_redraw(page, action)
    else:
        ads_grid.wait_for_redraw(page, action)
        complete.dispose.assert_called_once_with()
    handle.dispose.assert_called_once_with()


browser = pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="isolated Chromium only")


@browser
def test_switch_waits_for_old_results_to_disappear():
    html = """<div class="select-shop-contaign"><button class="shop-name">演示-US</button></div>
      <div class="shop-list"><a data-profile_id="2" onclick="switchShop()">示例-US</a></div>
      <div class="dataTables_scrollBody"><table id="contentTable">
      <tbody><tr><td>旧表</td></tr></tbody></table></div>
      <script>function switchShop() {
        document.querySelector('.shop-name').textContent = '示例-US';
        setTimeout(() => {
          document.querySelector('tbody').innerHTML = '<tr><td>已切换</td></tr>';
        }, 1900);
      }</script>"""
    path = site_browser.SP_PRODUCTS
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        page.context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
        page.goto(site_browser.ADS_ORIGIN + path)
        ad_detail_grid.select_shop(page, ("2", "示例-US", "示例-US"), lambda: None, path)
        assert page.locator(ad_detail_grid.ROW).all_inner_texts() == ["已切换"]


@browser
def test_real_navigation_during_shop_switch():
    html = """<div class="select-shop-contaign"><button class="shop-name">演示-US</button></div>
      <div class="shop-list"><a data-profile_id="2" href="?profile_id=2">示例-US</a></div>
      <div class="dataTables_scrollBody"><table id="contentTable">
      <tbody><tr><td>旧表</td></tr></tbody></table></div>"""
    path = site_browser.SP_PRODUCTS
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        def serve(route):
            body = html.replace("演示", "示例").replace("旧表", "新表") if "profile_id=2" in route.request.url else html
            route.fulfill(content_type="text/html; charset=utf-8", body=body)

        page.context.route("**/*", serve)
        page.goto(site_browser.ADS_ORIGIN + path)
        ad_detail_grid.select_shop(page, ("2", "示例-US", "示例-US"), lambda: None, path)
        assert page.locator(ad_detail_grid.ROW).all_inner_texts() == ["新表"]


@pytest.mark.parametrize("change", ["", "date", "profile", "success", "count", "currency", "row", "mixed", "missing"])
def test_grid_request_and_amount_contract(change):
    from app.services.data_gateway import ad_report_facts as facts, store_fields

    response = {"date":" - ".join(DATES), "count":1, "success":True, "profile":"7", "currency":"CAD",
                "reply_codes":["CAD"], "reply_count":2}
    raw = {"店铺":"演示", "站点":"US", "广告活动":"示例", "活动编号":"99", "花费":"$4", "广告销售额":"$20", "预算":"13"}
    data = {"facts":response, "total":1, "rows":[raw]}
    if change == "row":
        raw["币种"] = "USD"
    elif change in ("mixed", "missing"):
        response["reply_codes"] = ["CAD", "USD"] if change == "mixed" else ["?"]
    elif change:
        response[change] = {"date":"2026-04-04 - 2026-04-10", "profile":"99", "success":False,
                            "count":2, "currency":"USD"}[change]
    if change:
        with pytest.raises(ServiceError):
            facts.apply(data, DATES, profile="7", selected="CAD")
        return
    facts.apply(data, DATES, profile="7", selected="CAD")
    item = store_fields.normalize("campaign", raw, web_campaign=True)
    assert item["currency"] == "CAD" and item["currency_source"] == "ad_report_display"
    assert item["acos"] == .2 and item["roas"] == 5
    assert "budget" not in item and item["original_budget"] == 13


@browser
def test_queried_date_and_display_currency(monkeypatch):
    from app.services.bi import sync
    from app.services.data_gateway import ad_report_facts as facts

    monkeypatch.setattr(sync, "currency", lambda: "CAD")
    html = """<select name="currency" id="ReportCurrency"><option value="">原币</option>
        <option value="CAD">CAD</option></select><table id="sample"></table>
        <script>
        const table={nTable:document.querySelector('#sample'),
          oAjaxData:{report_date:'2026-04-02 - 2026-04-08',profile_id:'7',currency:''},
          json:{successful:true,recordsFiltered:1,data:[{cur_currency:"CAD"},{cur_currency:"CAD"}]}};
        window.jQuery={fn:{dataTable:{settings:[table]}}};
        document.querySelector('select').onchange=e=>table.oAjaxData.currency=e.target.value;
        </script>"""
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        page.set_content(html)
        assert facts.choose_currency(page, lambda:None) == "CAD"
        snapshot = page.evaluate("()=>{const grid=document.querySelector('#sample');" + facts.FACTS + "return facts;}")
        assert snapshot["reply_codes"] == ["CAD"] and snapshot["reply_count"] == 2
        assert snapshot["currency"] == "CAD" and snapshot["date"] == " - ".join(DATES)


@pytest.mark.parametrize("display, delta, mismatch", [
    (True, "0.67", False), (True, "0.68", True), (False, "0.67", True),
])
def test_displayed_amount_rounding_has_a_per_nonzero_row_bound(display, delta, mismatch):
    rows = [{"广告活动":"样品", "站点":"US", "活动编号":str(i), "币种":"CNY", "店铺":"示例",
             "花费":v, "点击":1} for i, v in enumerate(["0.33", "0.33", "0", "0", "--"], 1)]
    if display:
        for row in rows:
            row["_currency_source"] = "ad_report_display"
    if mismatch:
        with pytest.raises(ServiceError, match="汇总"):
            ads_grid.verify_summary(rows, {"花费":delta})
    else:
        ads_grid.verify_summary(rows, {"花费":delta})
    with pytest.raises(ServiceError, match="汇总"):
        ads_grid.verify_summary(rows, {"点击":6})
    for row in rows:
        row["花费"] = 0
    with pytest.raises(ServiceError, match="汇总"):
        ads_grid.verify_summary(rows, {"花费":"0.01"})


@pytest.mark.parametrize("origin", ["campaign", "summary", "detail", "request"])
def test_amount_errors_are_not_login_failures(origin):
    from app.services.data_gateway import ad_report_facts as facts
    from app.services.data_gateway.web_query import ReadUnavailable

    row = {"店铺": "演示", "站点": "US", "币种": "USD", "广告活动": "样品", "活动编号": "9", "花费": "¥10"}
    with pytest.raises(ReadUnavailable):
        if origin == "campaign":
            ads_grid.verify_summary([row], {"花费": 10})
        elif origin == "summary":
            ads_grid.verify_summary([{**row, "花费": "$10"}], {"花费": "¥10"})
        elif origin == "detail":
            ad_detail_grid.normalize(row, ("1", "演示-US", "演示"), True)
        else:
            snapshot = {"date": " - ".join(DATES), "count": 1, "success": True, "currency": "USD",
                        "reply_codes": ["USD"], "reply_count": 2}
            facts.apply({"facts": snapshot, "rows": [row], "total": 1}, DATES, selected="USD")


@pytest.mark.parametrize("mode", ["missing", "stale", "different", "empty", "matched"])
def test_profile_identifies_unmatched_period_and_confirmed_empty(monkeypatch, mode):
    item = {"shop": "演示", "site": "US", "asin": "B000000000", "msku": "sample",
            "campaign_id": "1", "group_id": "2", "profile_id": "3", "ad_type": "SP"}

    def snapshot(rev, kind):
        if kind == "products_7d":
            return {"fetched": 1, "period": DATES, "rows": [item]}
        return {"fetched": 0 if mode == "missing" else 1, "stale": mode == "stale",
                "period": ["2026-04-04", "2026-04-10"] if mode == "different" else DATES,
                "rows": [] if mode in ("empty", "missing") else [item]}

    monkeypatch.setattr(shop_reports, "snapshot", snapshot)
    monkeypatch.setattr(shop_reports, "check_grant", lambda _: None)
    monkeypatch.setattr(products, "snapshot", lambda: {"rows": [item]})
    monkeypatch.setattr(member, "permission", Mock(side_effect=ServiceError(403, "未授权")))
    result = ad_catalog.profile("fixture", "演示", "US", item["asin"], item["msku"], 7)
    assert bool(result["keywords"]) == (mode == "matched")
    assert ("keywords" in result["ad_notes"]) == (mode not in ("matched", "empty"))
    if mode == "different":
        assert "日期不同" in result["ad_notes"]["keywords"]


def test_web_ordered_terms_only_combine_counts():
    from app.services.insight import keywords

    single = {"word": "lamp", "sku_count": 1, "clicks": 3, "ads_orders": 2, "ads_cost": 8, "ads_sales": 20}
    assert keywords._web_ordered_terms([
        single,
        {**single, "currency": "CAD", "clicks": 2, "ads_orders": 1},
        {**single, "currency": "USD", "ads_orders": None},
        {**single, "word": "no orders", "ads_orders": 0},
        {**single, "sku_count": 2},
        {**single, "word": "B000000000"},
    ]) == {"lamp": {"clicks": 5, "orders": 3}}
