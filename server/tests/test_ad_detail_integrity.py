"""领星广告的同表币种、主体、归因回补与日快照。全部为合成数据。"""
import asyncio
import os
from datetime import date, timedelta
from unittest.mock import Mock

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import (
    ad_advice, ad_catalog, ad_detail_grid, ad_followup, ad_report_facts, member,
    products, routing, shop_reports, site_browser, store_boards,
)
from app.services.warehouse import store


PERIOD = ["2026-01-02", "2026-01-08"]
PROFILE = ("7", "样本-US", "样本-US")
RAW = {"profile": "7", "活动编号": "1", "广告活动": "演示", "group": "甲", "group_id": "2",
       "id": "3", "类型": "SP", "状态": "已启用", "word": "B0DEMO0001", "msku": "S1",
       "曝光量": "100", "点击": "20", "广告订单": "1", "花费": "$7", "广告销售额": "$20",
       "bid": "1.1", "suggested": "$1.2"}
FACTS = {"profile": "7", "count": 1, "success": True, "date": " - ".join(PERIOD),
         "currency": "CAD", "reply_codes": ["CAD"], "reply_count": 2, "detail_profiles_match": True,
         "same_draw": True}


def grid(**changes):
    return {"facts": {**FACTS, **changes}, "total": 1, "rows": [dict(RAW)],
            "summary": {"点击": "20", "广告订单": "1", "花费": "$7", "广告销售额": "$20"}}


@pytest.mark.parametrize("mode", [False, "targets", "products", "queries", True])
def test_verified_detail_display_does_not_price_bids(mode):
    data = grid()
    ad_report_facts.apply(data, PERIOD, profile="7")
    row = ad_detail_grid.normalize(data["rows"][0], PROFILE, mode)
    assert row["currency"] == "CAD" and row["currency_source"] == "ad_detail_display"
    assert row["acos"] == .35 and row["cpc"] == .35 and row["roas"] == round(20 / 7, 6)
    assert row["ctr"] == .2 and row["conversion"] == .05
    assert "bid" not in row and "suggested" not in row
    if mode is False:
        assert row["original_bid"] == 1.1
        assert not ad_advice.suggest("keywords_7d", row, 30, {})["plan"]


@pytest.mark.parametrize("missing", [
    {"currency": None}, {"reply_codes": ["?"]}, {"same_draw": False},
    {"detail_profiles_match": False}, {"reply_count": 1},
])
def test_unverified_detail_does_not_inherit_summary_or_site(missing):
    data = grid(**missing)
    data["summary"]["币种"] = "CAD"
    ad_report_facts.apply(data, PERIOD, profile="7")
    row = ad_detail_grid.normalize(data["rows"][0], PROFILE, False)
    assert row["ads_cost"] == 7 and row["ads_sales"] == 20 and row["conversion"] == .05
    assert not {"currency", "acos", "roas", "cpc"} & row.keys()
    assert ad_advice.suggest("keywords_7d", row, 30, {}) is None


@pytest.mark.parametrize("options", [{"profile": "7"}, {"selected": "CAD"}])
def test_conflicting_draw_rejects_even_explicit_currency_and_matching_counts(options):
    data = grid(same_draw=False, draw_conflict=True)
    data["rows"][0]["币种"] = "CAD"
    with pytest.raises(ServiceError, match="请求序号"):
        ad_report_facts.apply(data, PERIOD, **options)


def test_display_currency_change_blocks_even_an_explicit_row_code():
    data = grid(currency=None, currency_conflict=True)
    data["rows"][0]["币种"] = "CAD"
    with pytest.raises(ServiceError, match="币种"):
        ad_report_facts.apply(data, PERIOD, profile="7")


@pytest.mark.parametrize("missing_request", [True, False])
def test_display_without_request_confirmation_never_prices_bids(missing_request):
    data = grid(currency=None, display_selected=True, display_code="CAD", missing_request=missing_request)
    data["rows"][0]["币种"] = "CAD"
    ad_report_facts.apply(data, PERIOD, profile="7")
    row = ad_detail_grid.normalize(data["rows"][0], PROFILE, False)
    assert row["currency"] == "CAD" and row["original_bid"] == 1.1
    assert "bid" not in row and "suggested" not in row
    assert not ad_advice.suggest("keywords_7d", row, 30, {})["plan"]


@pytest.mark.parametrize("change", ["summary", "symbol", "column", "response", "profile"])
def test_detail_currency_or_identity_conflict_keeps_previous_report(change):
    data = grid()
    if change == "summary":
        data["summary"]["币种"] = "USD"
    elif change == "symbol":
        data["summary"]["花费"] = "€7"
    elif change == "column":
        data["rows"][0]["币种"] = "USD"
    elif change == "response":
        data["facts"]["reply_codes"] = ["USD", "CAD"]
    else:
        data["facts"]["detail_profile_conflict"] = True
    with pytest.raises(ServiceError):
        ad_report_facts.apply(data, PERIOD, profile="7")


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="isolated Chromium only")
def test_detail_profile_and_currency_from_same_draw():
    html = """<select name="currency" id="ReportCurrency"><option value="CAD">CAD</option></select>
    <table id="sample"></table><script>
    window.dt={nTable:document.querySelector("table"),
      oAjaxData:{report_date:"2026-01-02 - 2026-01-08",profile_id:7,currency:"CAD",draw:2},
      json:{successful:true,recordsFiltered:1,draw:"2",data:[{cur_currency:"CAD"},{cur_currency:"CAD",profile_id:7}]}};
    window.jQuery={fn:{dataTable:{settings:[window.dt]}}};
    </script>"""
    with site_browser.window(routing.LX, storage={"origins": [], "cookies": []}, campaign=True) as page:
        page.set_content(html)
        script = "()=>{const grid=document.querySelector('#sample');" + ad_report_facts.FACTS + "return facts;}"
        facts = page.evaluate(script)
        assert facts["same_draw"] and facts["detail_profiles_match"] and not facts["detail_profile_conflict"]
        assert not facts["draw_conflict"]
        assert facts["display_selected"] and facts["display_code"] == "CAD" and not facts["currency_conflict"]
        page.evaluate("dt.oAjaxData.currency='USD'")
        changed = page.evaluate(script)
        assert changed["currency_conflict"] and not changed["currency"]
        page.evaluate("delete dt.oAjaxData.currency")
        incomplete = page.evaluate(script)
        assert not incomplete["currency_conflict"] and not incomplete["currency"] and incomplete["display_selected"]
        page.evaluate("dt.oAjaxData.currency='CAD'")
        page.evaluate("delete dt.json.draw")
        facts = page.evaluate(script)
        assert not facts["same_draw"] and not facts["draw_conflict"]
        page.evaluate("dt.json.draw=1;dt.json.data[1].profile_id=8")
        facts = page.evaluate(script)
        assert not facts["same_draw"] and not facts["detail_profiles_match"] and facts["detail_profile_conflict"]
        assert facts["draw_conflict"]


@pytest.fixture
def rev(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    return member.connect_browser(routing.LX, "test", actor="admin", cap=None, on_demand=False, previous="")


def test_fixed_report_rollback_keeps_current_and_day_history(rev):
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, False)
    scope = "keywords_7d"
    for orders in (1, 2, 2):
        shop_reports.save(rev, scope, [{**row, "ads_orders": orders}], period=PERIOD)
    before = shop_reports.snapshot(rev, scope)
    assert len(before["rows"]) == 1 and before["rows"][0]["ads_orders"] == 2
    for period in (["2026-01-01", "2026-01-07"], None, ["2026-01-03", "2026-01-08"]):
        with pytest.raises(ServiceError, match="日期"):
            shop_reports.save(rev, scope, [row], period=period)
    assert shop_reports.snapshot(rev, scope) == before
    history = store.observations(shop_reports._key(rev, scope)[0])
    assert len(history) == 1 and history[0][0]["data"]["rows"] == before["rows"]


def test_late_response_cannot_rollback_newer_attribution(rev, monkeypatch):
    scope = "queries_7d"
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, "queries")

    async def read(*args, **kwargs):
        shop_reports.save(rev, scope, [{**row, "ads_orders": 3}], period=PERIOD)
        return [row], 1, PERIOD

    monkeypatch.setattr(member, "listing_page", read)
    with pytest.raises(ServiceError, match="更新"):
        asyncio.run(shop_reports.sync(rev, scope))
    assert shop_reports.snapshot(rev, scope)["rows"][0]["ads_orders"] == 3


@pytest.mark.parametrize("field", ["clicks", "ads_orders", "impressions"])
def test_missing_count_cannot_replace_confirmed_zero(rev, field):
    scope = "targets_7d"
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, "targets")
    row[field] = 0
    shop_reports.save(rev, scope, [row], period=PERIOD)
    row.pop(field)
    with pytest.raises(ServiceError, match="缺少"):
        shop_reports.save(rev, scope, [row], period=PERIOD)
    assert shop_reports.snapshot(rev, scope)["rows"][0][field] == 0


def test_unverified_auxiliary_amounts_do_not_escape_to_campaign_tools(rev):
    raw = {**RAW, "店铺": "样本", "站点": "US", "直接销售额": "$20", "CPA": "$7", "广告笔单价": "$20", "预算": "10"}
    shop_reports.save(rev, "campaign_7d", [raw], period=PERIOD)
    report = shop_reports.snapshot(rev, "campaign_7d")
    assert report["rows"][0]["direct_sales"] == 20
    result = store_boards._ads(report, None)
    campaign, = result["by_campaign"]
    assert campaign["orders"] == 1 and campaign["clicks"] == 20
    assert all(campaign[k] is None for k in ("direct_sales", "daily_budget", "cpa", "avg_order", "spend", "sales"))


def test_product_join_and_daily_followup_require_same_ad_profile(monkeypatch):
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, False)
    product = {**row, "asin": RAW["word"], "msku": RAW["msku"]}
    mapped = {"rows": [product], "period": PERIOD, "fetched": 1}
    monkeypatch.setattr(products, "snapshot", lambda: {"rows": [product]})
    monkeypatch.setattr(member, "permission", Mock(side_effect=ServiceError(403, "无权限")))
    monkeypatch.setattr(shop_reports, "snapshot", lambda *args: {"rows": [], "fetched": 0})
    catalog = ad_catalog.Catalog("test", "7d", PERIOD, mapped=mapped)
    assert catalog.enrich(row)["asin"] == product["asin"]
    assert "asin" not in catalog.enrich({**row, "profile_id": None})
    other = {**row, "profile_id": "8"}
    day = date(2026, 1, 2)
    history = {day + timedelta(days=i): {ad_followup.key(other): other} for i in range(1, 4)}
    first = ad_followup.summarize(day, history, row)[0]
    assert first["coverage"] == 0 and not first["metrics"]


def test_empty_same_period_cannot_erase_full_detail(rev):
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, "products")
    scope = "products_7d"
    shop_reports.save(rev, scope, [row], period=PERIOD)
    with pytest.raises(ServiceError, match="空"):
        shop_reports.save(rev, scope, [], period=PERIOD)
    assert shop_reports.snapshot(rev, scope)["rows"] == [row]
    shop_reports.save(rev, scope, [], period=["2026-01-03", "2026-01-09"])
    assert shop_reports.snapshot(rev, scope)["rows"] == []


def test_summary_drift_rejected_even_when_last_total_reconciles(monkeypatch):
    page = Mock()
    for name, result in (("guard", None), ("wait_for_redraw", None), ("period", PERIOD), ("selected", PROFILE[2])):
        monkeypatch.setattr(ad_detail_grid, name, Mock(return_value=result))
    pages = [{"total": 2, "size": 1, "number": i, "rows": [{**RAW, "id": str(i)}],
              "summary": {"点击": "39" if i == 1 else "40"}} for i in (1, 2)]
    page.evaluate.side_effect = [pages[0], pages[0], pages[1], pages[1]]
    with pytest.raises(ServiceError, match="汇总"):
        ad_detail_grid.read_shop(page, True, PROFILE, "", PERIOD, lambda: None)


def test_followup_uses_store_calendar_and_excludes_open_day(monkeypatch):
    from datetime import datetime, timezone

    def stamp(day, hour):
        return datetime(2026, 1, day, hour, tzinfo=timezone.utc).timestamp()

    def observation(day, hour):
        period = [f"2026-01-0{day}"] * 2
        return {"revision": 2, "data": {"period": period, "rows": [row]}}, stamp(day + 1, hour)

    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, False)
    task = {"status": "done", "report": "keywords_7d", "candidate": {"row": row}, "updated": stamp(2, 1)}
    monkeypatch.setattr(shop_reports, "check_grant", lambda _: None)
    history = [observation(2, 9), observation(3, 9), observation(4, 1)]
    monkeypatch.setattr(store, "observations", lambda *args: history)

    def result():
        return ad_followup.attach("test", [task])[0]["follow"][0]

    assert result()["start"] == "2026-01-02"
    assert result()["coverage"] == 2 and not result()["metrics"]
    history[-1] = observation(4, 9)
    assert result()["coverage"] == 3 and result()["metrics"]["ads_cost"] == 21
