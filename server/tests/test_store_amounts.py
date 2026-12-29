"""DAT-10 / DAT-03. Local warehouse, API, decision and attribution boundary."""
import asyncio
import time
from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import ads_board_service as ads, store_insights_service as insights, warehouse
from app.services.bots.sources import operations
from app.services.data_gateway import ad_advice, ad_tasks, member, report_file, shop_reports, store_boards, store_scope

ASIN = "B0QA000001"
PERIOD = ["2025-01-06", "2025-01-12"]
SETTLED = {"店铺": "模拟", "站点": "US", "ASIN": ASIN, "币种": "USD", "销售额": 200, "毛利": 20,
           "广告费": -20, "广告销售额": 80}
AD = {"广告活动": "模拟", "活动编号": "111", "状态": "已启用", "广告类型": "SP", "店铺": "模拟",
      "站点": "US", "币种": "USD", "花费": 20, "广告销售额": 80, "广告订单": 5, "点击": 25, "曝光量": 1000}


@pytest.fixture
def rev(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    return member.connect_browser(shop_reports.LX, "test", actor="admin", cap=None, on_demand=False, previous="")


def upload(rev, lines):
    data = "广告活动,花费,广告销售额,币种,店铺,站点\n" + lines
    return report_file.ingest(rev, "campaign", SimpleNamespace(file=BytesIO(data.encode()), filename="ads.csv"))


@pytest.mark.parametrize("row", [
    "甲,€20,$60,USD,A,US", "甲,USD20,EUR60,USD,A,US", "甲,US$20,CA$60,CAD,A,CA",
    "甲,$10,$20,ZZZ,A,US", "甲,$10,$20,EUR,A,US", "甲,$$10,20,USD,A,US",
    "甲,20,40,USD,A,US\n乙,NaN,40,USD,A,US", "甲,20,40,USD,A,US\n乙,,40,USD,A,US",
    "甲,-20,40,USD,A,US", "甲,10,20,,A,US\n乙,30,50,,A,US",
])
def test_corrupt_upload_keeps_previous_snapshot(rev, row):
    upload(rev, "甲,20,80,USD,A,US")
    previous = shop_reports.snapshot(rev, "campaign")
    with pytest.raises(ServiceError):
        upload(rev, row)
    assert shop_reports.snapshot(rev, "campaign") == previous


@pytest.mark.parametrize("site", ["US", "CA", ""])
def test_neither_site_nor_symbols_can_prove_currency(rev, site):
    raw = [{**SETTLED, "站点": site, "币种": "", "销售额": "$50"},
           {**SETTLED, "站点": site, "币种": "", "销售额": "$100"}]
    shop_reports.save(rev, "settlement", raw, period=PERIOD)
    result = store_boards.read(rev, "profit")
    assert result["quality"] == "partial" and "币种" in result["note"]
    assert all(not r["currency"] and r["sales"] is None and r["margin"] is None for r in result["stores"])
    assert [r["sales"] for r in shop_reports.snapshot(rev, "settlement")["rows"]] == [50, 100]
    tool = asyncio.run(store_scope.board({"source": "web", "days": 7}, "profit"))
    assert tool["quality"] == "partial" and "币种" in tool["note"]


def test_single_unverified_settlement_retains_raw_but_withholds_totals(rev):
    shop_reports.save(rev, "settlement", [{**SETTLED, "币种": "", "毛利": -20}], period=PERIOD)
    snap = shop_reports.snapshot(rev, "settlement")
    assert snap["quality"] == "partial" and snap["missing_fields"]["currency"] == 1
    raw, = snap["rows"]
    assert (raw["sales"], raw["profit"], raw["ads_cost"]) == (200, -20, 20)
    tool = asyncio.run(store_scope.board({"source": "web", "days": 7}, "profit"))
    for board in (store_boards.read(rev, "profit"), tool):
        assert board["quality"] == "partial" and "币种" in board["note"]
        assert len(board["stores"]) == len(board["rows"]) == 1
        for row in board["stores"] + board["rows"]:
            assert all(row[k] is None for k in ("sales", "ads_cost", "profit", "margin", "tacos"))
        assert board["summary"]["losing"] == 0


def test_single_unverified_settlement_per_asin(rev):
    rows = [{**SETTLED, "币种": "", "ASIN": asin} for asin in (ASIN, "B0QA000002")]
    shop_reports.save(rev, "settlement", rows, period=PERIOD)
    board = store_boards.read(rev, "profit")
    assert len(board["stores"]) == 1 and len(board["rows"]) == 2
    assert all(row["sales"] is None for row in board["stores"] + board["rows"])


def test_single_verified_settlement_keeps_zero_and_loss(rev):
    shop_reports.save(rev, "settlement", [{**SETTLED, "广告费": 0, "毛利": -20}], period=PERIOD)
    board = store_boards.read(rev, "profit")
    assert board["summary"]["losing"] == 1
    for row in board["stores"] + board["rows"]:
        assert row["currency"] == "USD" and row["sales"] == 200 and row["profit"] == -20
        assert row["ads_cost"] == 0 and row["tacos"] == 0 and row["margin"] == -.1


def test_mixed_same_symbol_no_fx_or_conversion(rev):
    upload(rev, '甲,$20,$80,USD,A,US\n乙,$10,$20,CAD,A,US\n丙,"$1,000",$20,CAD,A,US')
    board = store_boards.read(rev, "ads")
    assert board["mixed_currency"] and board["totals"]["acos"] is None
    assert board["by_currency"]["USD"]["acos"] == .25
    assert board["by_currency"]["CAD"]["spend"] == 1010
    assert board["by_currency"]["CAD"]["roas"] == round(40 / 1010, 4)
    assert len(board["by_store"]) == 2


def test_campaign_aggregate_does_not_mix_coverage(rev):
    other = {**AD, "活动编号": "222", "花费": "--", "广告销售额": 200}
    shop_reports.save(rev, "campaign_7d", [AD, other], period=PERIOD)
    board = store_boards.read(rev, "ads")
    assert board["quality"] == "partial" and board["incomplete"] == 1
    for totals in (board["totals"], board["by_store"][0], board["by_currency"]["USD"]):
        assert totals["spend"] is totals["acos"] is totals["roas"] is totals["cpc"] is None
        assert totals["sales"] == 280 and totals["ctr"] == .025 and totals["cvr"] == .2


def test_changing_currency_no_prior_fallback(rev):
    # DATA-020 with affirmative currency evidence, repeated snapshot in a different currency.
    for currency in ("USD", "JPY", "USD"):
        raw = [{**AD, "币种": currency, "花费": 8.25, "广告销售额": 25.1, "点击": 13, "广告订单": 1, "曝光量": 800},
               {**AD, "币种": currency, "活动编号": "222", "花费": 11.75, "广告销售额": 74.9,
                "点击": 12, "广告订单": 4, "曝光量": 200}]
        shop_reports.save(rev, "campaign_7d", raw, period=PERIOD)
        board = store_boards.read(rev, "ads")
        assert set(board["by_currency"]) == {currency}
        assert board["totals"] == {"spend": 20, "sales": 100, "clicks": 25, "impressions": 1000, "orders": 5, "cpc": .8,
                                        "acos": .2, "roas": 5, "ctr": .025, "cvr": .2}


def test_legacy_currency_is_not_proven(monkeypatch):
    rows = [{"shop": "A", "site": "US", "currency": "USD", "ads_cost": 20, "ads_sales": 80, "acos": .25}]
    legacy = {"revision": 1, "data": {"kind": "campaign", "rows": rows}}
    monkeypatch.setattr(shop_reports, "check_grant", lambda _: {})
    monkeypatch.setattr(shop_reports.cache, "get", lambda *_: (legacy, time.time()))
    snap = shop_reports.snapshot("old", "campaign")
    assert snap["quality"] == "partial" and not snap["rows"][0].get("currency")
    assert not snap["rows"][0].get("acos") and rows[0]["currency"] == "USD"
    assert store_boards._ads(snap, None)["totals"]["acos"] is None


def test_unknown_currency_blocks_tasks_and_ai(rev, monkeypatch):
    row = {**AD, "币种": "", "花费": 60, "广告销售额": 0, "广告订单": 0}
    shop_reports.save(rev, "campaign_7d", [row], period=PERIOD)
    board = store_boards.read(rev, "ads")
    assert board["quality"] == "partial"
    jobs, skipped = operations.evaluate(operations.check({"rule": "ads"}), board["by_campaign"], "样例", date.today())
    assert not jobs and skipped == 1
    proposal = ad_advice.build(rev, "campaign_7d", 30)
    assert not proposal["items"] and "币种" in proposal["note"]
    monkeypatch.setattr(ad_advice.lingxing_ai, "_review_generate", lambda *_: pytest.fail("AI called"))
    with pytest.raises(ServiceError):
        asyncio.run(ad_advice.analyze(rev, "campaign_7d", 30, proposal["fingerprint"]))
    with pytest.raises(ServiceError):
        ad_tasks.create(rev, "campaign_7d", 30, proposal["fingerprint"], ["stale"], False, "admin")


def test_profit_adjustments_and_partial_fields(rev):
    rows = [SETTLED, {**SETTLED, "毛利": "", "广告费": "", "销售额": 0},
            {**SETTLED, "毛利": -2, "销售额": -30, "收入退款额": -15}]
    shop_reports.save(rev, "settlement", rows, period=PERIOD)
    result = store_boards.read(rev, "profit")
    assert result["quality"] == "partial" and result["incomplete"] == 1
    for r in (result["rows"][0], result["stores"][0]):
        assert r["sales"] == 170 and r["ads_cost"] is r["tacos"] is r["margin"] is r["profit"] is None
    assert shop_reports.snapshot(rev, "settlement")["rows"][-1]["refund"] == -15


def test_no_rounding_during_aggregation(rev):
    rows = [{**SETTLED, "销售额": "0.001", "毛利": "0.0001", "广告费": "-0.0001"}] * 1000
    shop_reports.save(rev, "settlement", rows, period=PERIOD)
    board = store_boards.read(rev, "profit")
    assert board["stores"][0]["sales"] == 1 and board["stores"][0]["margin"] == .1
    assert board["stores"][0]["ads_cost"] == .1 and board["stores"][0]["tacos"] == .1


def test_api_profit_mixed_rows_and_incomplete_coverage(monkeypatch):
    async def stores(*args, **kwargs):
        return {1: {"sid": 1, "name": "A", "currency": "USD"}}

    async def pages(*args, **kwargs):
        return [{"asin": ASIN, "currencyCode": "USD", "totalSalesAmount": 100, "grossProfit": 20},
                {"asin": ASIN, "currencyCode": "USD", "totalSalesAmount": 300, "grossRate": 20},
                {"asin": ASIN, "currencyCode": "EUR", "totalSalesAmount": 10, "grossProfit": -5}], ""

    monkeypatch.setattr(insights, "_stores", stores)
    monkeypatch.setattr(insights, "_pages", pages)
    result = asyncio.run(insights.profit())
    assert result["quality"] == "partial"
    by = {r["currency"]: r for r in result["stores"]}
    assert by["USD"]["sales"] == 400 and by["USD"]["margin"] is by["USD"]["profit"] is None
    assert by["EUR"]["sales"] == 10 and by["EUR"]["profit"] == -5
    assert all(r["profit"] is not None or r["margin"] is None for r in result["rows"])


@pytest.mark.parametrize("change", [{"cost": None}, {"cost": "NaN"}, {"orders": -.5}, {"currency_code": "EUR"}])
def test_api_ad_invalid_no_false_totals_or_action(monkeypatch, change):
    async def fetch(dataset, *args, **kwargs):
        if dataset == "sellers":
            return {"rows": [{"sid": 1, "has_ads_setting": 1, "country": "US"}]}
        if dataset == "sp_campaigns":
            return {"rows": [{"campaign_id": 111, "daily_budget": 20, "currency_code": "USD"}]}
        valid = {"campaign_id": 111, "cost": 20, "sales": 80, "orders": 5, "clicks": 25,
                 "impressions": 1000, "currency_code": "USD"}
        return {"rows": [valid, {**valid, "campaign_id": 222, **change}]}

    async def targets(*args):
        return {}
    monkeypatch.setattr(ads._data, "fetch_dataset", fetch)
    monkeypatch.setattr(ads._gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(ads, "_targets_for", targets)
    monkeypatch.setattr(ads, "_cfg", lambda: {})
    result = asyncio.run(ads.board(days=2))
    assert result["quality"] == "partial" and not result["anomalies"]
    assert result["totals"]["acos"] is None


def test_previous_partial_report_cannot_lose_more_coverage(rev):
    rows = [SETTLED, {**SETTLED, "毛利": None}]
    shop_reports.save(rev, "settlement", rows, period=PERIOD)
    before = shop_reports.snapshot(rev, "settlement")
    with pytest.raises(ServiceError):
        shop_reports.save(rev, "settlement", [rows[1], rows[1]], period=PERIOD)
    assert shop_reports.snapshot(rev, "settlement") == before


def test_ratio_recomputed_even_when_input_false():
    from app.services.data_gateway import store_fields
    row = {"currency": "USD", "ads_cost": 20, "ads_sales": 80, "acos": .01, "sales": 200, "profit": 0, "margin": .6}
    result = store_fields.ratios(row)
    assert result["acos"] == .25 and result["margin"] == 0


@pytest.mark.parametrize("change", [{"grossProfit": None}, {"currencyCode": ""}, {"currencyCode": "EUR"}, {}])
def test_ad_target_requires_same_currency_total_profit(monkeypatch, change):
    from app.services import lingxing_optimizer as optimizer

    async def fetch(dataset, *args, **kwargs):
        return {"rows": [
            {"currencyCode": "USD", "totalSalesAmount": 100, "grossProfit": -10, "grossRate": -.1},
            {"currencyCode": "USD", "totalSalesAmount": 300, "grossProfit": 90, "grossRate": .3, **change},
        ]}
    monkeypatch.setattr(optimizer._data, "fetch_dataset", fetch)
    assert asyncio.run(optimizer._store_margin(1)) == (None if change else .2)


@pytest.mark.parametrize("change", [{"currency": ""}, {"orders": None}, {"cost": "NaN"}, {"clicks": 1.2}])
def test_reconciliation_rejects_unknown_money(monkeypatch, change):
    from app.services.commerce import ad_sync

    async def fetch(dataset, *args, **kwargs):
        return {"rows": [{"campaign_id": 3, "currency": "USD", "clicks": 30, "orders": 0,
                          "cost": 30, "sales": 0, **change}]}
    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", fetch)
    with pytest.raises(ValueError):
        asyncio.run(ad_sync._day_rows(1, "sp_campaign_report", "campaign_id", PERIOD[0], False))


def test_incomplete_ads_never_generate_waste(monkeypatch):
    from app.services.auto_reports import stores

    async def fetch(dataset, *args, **kwargs):
        return {"rows": [{"query": "test", "campaign_id": 1, "clicks": 20, "cost": 15, "currency": "USD"}]}
    monkeypatch.setattr(ads._data, "fetch_dataset", fetch)
    errors = []
    terms = asyncio.run(stores._waste_terms({1: {"store": "S", "currency": "USD"}}, 1,
                                            SimpleNamespace(progress=lambda *_: None), errors))
    assert terms == [] and errors


@pytest.mark.parametrize("orders,sales", [(None, 0), (0, 10)])
def test_unknown_orders_or_conflict_cannot_suggest_pause(orders, sales):
    row = {"ads_cost": 50, "currency": "USD", "ads_sales": sales, "clicks": 80, "bid": 1, "state": "已启用", "ad_type": "SP"}
    if orders is not None:
        row["ads_orders"] = orders
    assert ad_advice.suggest("keywords_14d", row, 30, {}) is None


def test_not_final_day_cannot_use_as_evidence(rev):
    row = {**AD, "广告销售额": 0, "广告订单": 0}
    shop_reports.save(rev, "campaign_7d", [row], period=["2099-01-01", "2099-01-07"])
    data = ad_advice.build(rev, "campaign_7d", 30)
    assert not data["items"] and data["quality"] == "provisional"


@pytest.mark.parametrize("fault", [{"sid": 99}, {"report_date": "2020-01-01"}, {"total": 2}, {"stale": True}])
def test_reconcile_binds_scope_and_whole_report(monkeypatch, fault):
    from app.services.commerce import ad_sync
    from app.services import lingxing_optimizer as optimizer

    async def fetch(*args, **kwargs):
        row = {"campaign_id": 111, "orders": 0, "clicks": 30, "sales": 0, "cost": 50, "currency": "USD"}
        if "sid" in fault or "report_date" in fault:
            return {"rows": [{**row, **fault}]}
        return {"rows": [row], **fault}
    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", fetch)
    monkeypatch.setattr(optimizer, "_window_dates", lambda: [PERIOD[0]])
    with pytest.raises(ValueError):
        asyncio.run(ad_sync._day_rows(1, "sp_campaign_report", "campaign_id", PERIOD[0], False))
    with pytest.raises(optimizer._gw.LingXingError):
        asyncio.run(optimizer._agg(1, "sp_campaign_report", lambda r: r["campaign_id"], ()))


def test_threshold_not_rounded_into_increase(monkeypatch):
    monkeypatch.setattr(ads, "_cfg", lambda: {"lingxing_margin_override": .40006})
    assert asyncio.run(ads._targets_for(1))["target_acos"] == .280042


def test_cpc_alarm_uses_exact_growth():
    assert ads._pct_change(1.2996, 1) == pytest.approx(29.96)
    assert ads._pct_change(1.3, 1) == 30


def test_hourly_total_mismatch_never_plotted(monkeypatch):
    async def fetch(dataset, params, **kwargs):
        if dataset == "sellers":
            return {"rows": [{"sid": 1, "country": "UK", "has_ads_setting": 1}]}
        if dataset == "sp_campaigns":
            return {"rows": [{"campaign_id": 7, "currency": "GBP"}]}
        return {"total": 2, "rows": [{"hour": 1, "currency": "GBP", "clicks": 2, "impressions": 4,
                                       "cost": 2, "sales": 5, "orders": 1}]}
    monkeypatch.setattr(ads._data, "fetch_dataset", fetch)
    monkeypatch.setattr(ads._gw, "is_master_enabled", lambda: True)
    result = asyncio.run(ads.hourly(1, ["7"], date=PERIOD[0]))
    assert "行数" in result["errors"][0]["error"] and not result["series"]


@pytest.mark.parametrize("bad", ["conflict", "smaller", "missing"])
def test_ad_decisions_reject_changed_totals_and_inconsistent_orders(monkeypatch, bad):
    from app.services.commerce import ad_sync
    from app.services import lingxing_optimizer as opt

    async def fetch(dataset, params, **kwargs):
        if params["offset"]:
            return {"total": 300 if bad == "smaller" else None, "rows": []}
        rows = [{"campaign_id": i+1, "currency": "USD", "clicks": 80, "orders": 0, "cost": 10,
                 "sales": 200 if bad == "conflict" else 0} for i in range(300)]
        return {"rows": rows, "total": 300 if bad == "conflict" else 500}
    monkeypatch.setattr(opt._data, "fetch_dataset", fetch)
    monkeypatch.setattr(opt, "_window_dates", lambda: [PERIOD[0]])
    with pytest.raises(ValueError):
        asyncio.run(ad_sync._day_rows(1, "sp_campaign_report", "campaign_id", PERIOD[0], False))
    with pytest.raises(opt._gw.LingXingError):
        asyncio.run(opt._agg(1, "sp_campaign_report", lambda r: r["campaign_id"], ()))



def test_zero_orders_conflicting_with_sales_no_bot_job():
    row = {"store": "S", "campaign_id": "42", "currency": "USD", "spend": 100, "orders": 0, "sales": 200}
    jobs, skipped = operations.evaluate(operations.check({"rule": "ads"}), [row], "fixture", date(2026, 1, 1))
    assert not jobs and skipped == 1
