"""DAT-02/03. Test synthetic OpenAPI replies, verified XLSX rows and real SQLite."""
from contextlib import closing
import asyncio
import sqlite3

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.bi import source, sync, warehouse
from app.services.data_gateway import performance, performance_grid as grid

ORIGINAL_CURRENCY = sync.currency
DAY = "2025-01-12"
ASIN = "B0DEMO0001"
BASE = {"asin": ASIN, "sid": 1, "currency_code": "USD", "amount": "200", "spend": "20",
        "order_items": 2, "ad_sales_amount": 80, "predict_gross_profit": 0}
WEB = {"ASIN": ASIN, "日期": DAY, "店铺": "甲-US", "销售额": "$200", "订单量": 2, "销量": 3}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")


def fetch(mp, row, *, header=None, report=None):
    async def reply(*args, **kwargs):
        return {**(header or {}), "data": {**(report or {}), "list": [row], "total": 1}}
    mp.setattr(source._gw, "call_openapi_read", reply)
    return asyncio.run(source.fetch_store_day(1, DAY, "USD"))


@pytest.mark.parametrize("override", [
    {"currency_code": None}, {"currency_code": ""}, {"currency_code": " "}, {"currency": "CAD"},
    {"currency_code": "$"}, {"currency_code": "EUR"}, {"asins": [{"currency_code": "CNY"}]},
    {"currencyCode": "EUR"}, {"amount": "€1"}, {"spend": "CAD$20"},
])
def test_unknown_or_conflicting_currency(monkeypatch, override):
    with pytest.raises(ValueError):
        fetch(monkeypatch, {**BASE, **override})


@pytest.mark.parametrize("which", ["header", "report"])
def test_currency_evidence_is_not_the_setting(monkeypatch, which):
    row = dict(BASE)
    del row["currency_code"]
    with pytest.raises(ValueError, match="币种"):
        fetch(monkeypatch, row)
    with pytest.raises(ValueError, match="币种"):
        fetch(monkeypatch, BASE, **{which: {"currency_code": "CNY"}})
    rows = fetch(monkeypatch, row, **{which: {"currency_code": "USD"}})
    warehouse.replace_day(1, DAY, "USD", rows)
    with warehouse.connect() as db:
        r = db.execute("SELECT day,currency,currency_evidence,amount FROM bi_asin_daily").fetchone()
        assert tuple(r) == (DAY, "USD", "report", 200)
    with pytest.raises(ValueError, match="币种"):
        warehouse.replace_day(1, DAY, "CNY", rows)


@pytest.mark.parametrize("key,value", [
    ("spend", "NaN"), ("spend", "Infinity"), ("spend", float("-inf")), ("spend", True),
    ("spend", "-3.5"), ("spend", "1,00"), ("spend", 10**14), ("spend", "1_000"),
    ("order_items", -1), ("order_items", "1.5"), ("order_items", "1.0000000000000001"),
    ("order_items", False), ("volume", -1), ("sessions_total", 2.5), ("impressions", -1),
    ("ad_order_quantity", 1.5), ("return_count", -1), ("clicks", -1), ("return_goods_count", -1),
    ("avg_star", 5.1), ("buy_box_percentage", 101), ("afn_fulfillable_quantity", 3.4),
    ("ad_sales_amount", "1e309"), ("gross_profit", "bad"), ("amount", None),
])
def test_invalid_numbers_rejected_before_write(monkeypatch, key, value):
    with pytest.raises(ValueError):
        fetch(monkeypatch, {**BASE, key: value})


@pytest.mark.parametrize("value", [None, "", "  ", "--", 0, "0.00"])
def test_absence_is_null_and_negative_profit_is_real(monkeypatch, value):
    row = {**BASE, "spend": value, "net_amount": -40, "gross_profit": -3.25,
           "return_count": 2, "return_goods_count": 1, "promotion_discount": -2.5}
    warehouse.replace_day(1, DAY, "USD", fetch(monkeypatch, row))
    with warehouse.connect() as db:
        r = db.execute("""SELECT currency_evidence, amount, spend, net_amount, gross_profit,
                                 return_count, return_goods_count, promotion_discount,
                                 predict_gross_profit, sessions_total FROM bi_asin_daily""").fetchone()
        assert tuple(r) == ("row", 200, 0 if value in (0, "0.00") else None, -40, -3.25, 2, 1, -2.5, 0, None)


@pytest.mark.parametrize("override", [
    {"currency_code": "EUR"}, {"currency": "EUR"}, {"order_items": -1}, {"order_items": 1.5},
    {"spend": float("nan")}, {"spend": float("inf")}, {"amount": None},
])
def test_warehouse_rollback_on_second_row(override):
    warehouse.replace_day(1, DAY, "USD", [BASE])
    with pytest.raises(ValueError):
        warehouse.replace_day(1, DAY, "USD", [
            {**BASE, "amount": 111}, {**BASE, "asin": "B0DEMO0002", **override},
        ])
    assert [tuple(r) for r in warehouse.query("SELECT amount,spend FROM bi_asin_daily")] == [(200, 20)]


def test_partial_refresh_retains_snapshot_and_can_recover(monkeypatch):
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(sync._openapi, "connection_state", lambda: {"ok": True})
    monkeypatch.setattr(sync, "plan", lambda _: [(1, DAY)])
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))
    row = dict(BASE)

    async def roster():
        return [{"sid": 1, "country": "US"}]

    async def reply(*args, **kwargs):
        return {"data": {"list": [row], "total": 1}}

    monkeypatch.setattr(sync, "_store_list", roster)
    monkeypatch.setattr(sync._gw, "call_openapi_read", reply)

    def run():
        asyncio.run(sync.sync_once())
        data = warehouse.query("SELECT amount,spend FROM bi_asin_daily")
        return [tuple(r) for r in data], warehouse.sync_states([1], [DAY])[1, DAY]["error"]

    assert run() == ([(200, 20)], "")
    row.update(amount=250, spend=None)
    stored, error = run()
    assert stored == [(200, 20)] and "spend" in error
    row.update(spend=0)
    assert run() == ([(250, 0)], "")
    row.update(currency_code="", amount=300)
    stored, error = run()
    assert stored == [(250, 0)] and "币种" in error


@pytest.mark.parametrize("change", [
    {"订单量": 1.5}, {"订单量": "1.0000000000000001"}, {"销量": -1},
    {"广告订单量": -1}, {"退款量": -1}, {"FBA可售": 4.2}, {"广告花费": "NaN"},
    {"广告花费": "€2"}, {"广告销售额": "CAD$22"}, {"币种": "CNY"}, {"currency_code": "EUR"},
])
def test_web_invalid_measure_or_currency(change):
    with pytest.raises(ServiceError):
        grid.normalize({**WEB, **change}, DAY, DAY, currency="USD")


def test_web_verified_currency_and_number_format():
    result = grid.normalize({**WEB, "销售额": "US$1,200.35", "订单毛利润": "($0.40)",
                             "广告花费": 0, "结算毛利润": "--"}, DAY, DAY, currency="USD")
    assert (result["currency"], result["amount"], result["predict_gross_profit"],
            result["spend"], result.get("gross_profit")) == ("USD", 1200.35, -0.4, 0, None)


def test_web_cache_unverified_or_conflicting_currency(monkeypatch):
    key = performance.cache.address(performance.LX, "test", performance.METHOD, DAY, "USD")[0]
    args = {"site": "USD", "query": DAY, "revision": "test"}
    payload = {"channel": "daily-xlsx", "rows": [grid.normalize(WEB, DAY, DAY)]}
    monkeypatch.setattr(performance.shop_reports, "check_grant", lambda _: {})
    monkeypatch.setattr(performance.store, "gateway_rows", lambda *_: [(key, args, payload, 1)])
    assert not performance.snapshot("test", "USD")
    payload.update(currency="USD", currency_evidence="verified_export")
    payload["rows"][0].update(currency="CNY")
    with pytest.raises(ServiceError, match="币种"):
        performance.snapshot("test", "USD")


def test_old_scoped_tables_are_preserved_and_isolated(tmp_path):
    with closing(sqlite3.connect(warehouse.db_path())) as db, db:
        db.execute("CREATE TABLE bi_asin_daily (owner,day,sid,asin,currency,amount,spend REAL NOT NULL DEFAULT 0)")
        db.execute("INSERT INTO bi_asin_daily VALUES ('offline',?,1,?,'USD',987,0)", (DAY, ASIN))
        db.execute("CREATE TABLE bi_sync_days (owner,sid,day,currency,status)")
        db.execute("INSERT INTO bi_sync_days VALUES ('offline',1,?,'USD','ok')", (DAY,))
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    assert not warehouse.query("SELECT amount FROM bi_asin_daily")
    assert not warehouse.sync_states([1], [DAY])
    warehouse.replace_day(1, DAY, "USD", [{"asin": ASIN, "amount": 50}])
    assert [tuple(r) for r in warehouse.query("SELECT amount,spend FROM bi_asin_daily")] == [(50, None)]
    with warehouse.connect() as src, closing(sqlite3.connect(tmp_path / "copy.db")) as dst:
        src.backup(dst)
        assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert dst.execute("SELECT amount FROM bi_asin_daily").fetchall() == [(987,)]
        assert dst.execute("SELECT amount,spend FROM bi_asin_daily_v3").fetchall() == [(50, None)]


def test_query_scope_and_inflight_refresh_pin_currency(monkeypatch):
    from app.core import hub_settings
    from app.services.bi import query

    # Use the real configuration reader for this test.
    monkeypatch.setattr(sync, "currency", ORIGINAL_CURRENCY)
    hub_settings.save({"bi_currency": "USD"})
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    warehouse.replace_day(1, DAY, "USD", [BASE])
    scope = warehouse.scope_id()
    with pytest.raises(ServiceError) as conflict:
        with warehouse.read_snapshot(scope):
            hub_settings.save({"bi_currency": "CNY"})
            assert query.overview(DAY, DAY, [1])["currency"] == "USD"
    assert conflict.value.status_code == 409
    with pytest.raises(ServiceError):
        with warehouse.read_snapshot(scope):
            pytest.fail("stale scope accepted")

    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(sync, "plan", lambda _: [(1, DAY)])
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))

    async def roster():
        return [{"sid": 1, "country": "US"}]

    async def late_reply(*args, **kwargs):
        hub_settings.save({"bi_currency": "USD"})
        return {"data": {"list": [{**BASE, "currency_code": "CNY", "amount": 1000}], "total": 1}}

    monkeypatch.setattr(sync, "_store_list", roster)
    monkeypatch.setattr(sync._gw, "call_openapi_read", late_reply)
    asyncio.run(sync.sync_once())
    assert sync._progress["last_error"]
    assert [tuple(r) for r in warehouse.query("SELECT amount, currency FROM bi_asin_daily")] == [(200, "USD")]


@pytest.mark.parametrize("field", ["currency", "currency_code"])
def test_local_explicit_unknown_currency_is_not_a_declaration(field):
    with pytest.raises(ValueError, match="币种"):
        warehouse.replace_day(1, DAY, "USD", [{"asin": ASIN, "amount": 50, field: ""}])


def test_verified_web_refresh_preserves_previous_day_and_reports_staleness(monkeypatch):
    from app.services import warehouse as store
    from app.services.bi import query
    from app.services.data_gateway import member, routing, state

    monkeypatch.setattr(store, "enabled", lambda: True)
    rev = member.connect_browser(routing.LX, "fixture", actor="qa", cap=None, on_demand=False, previous="")
    row = grid.normalize({**WEB, "广告花费": 20, "广告销售额": 80}, DAY, DAY, currency="USD")
    performance.save(rev, "USD", DAY, DAY, [row], verified_export=True)
    old = performance.snapshot(rev, "USD")[DAY]
    with state.db(True) as db:
        performance.queue(db, rev, [DAY])
    with pytest.raises(ServiceError, match="spend"):
        performance.save(rev, "USD", DAY, DAY, [dict(row, spend=None, amount=333)], verified_export=True)
    assert performance.snapshot(rev, "USD")[DAY] == old
    with performance.source("web", rev, DAY, DAY):
        result = query.overview(DAY, DAY, None)
        assert result["quality"] == "stale" and result["totals"]["amount"] == 200
    performance.save(rev, "USD", DAY, DAY, [dict(row, spend=0, amount=333)], verified_export=True)
    with state.db(True) as db:
        db.execute("DELETE FROM web_bi_days WHERE rev=?", (rev,))
    with performance.source("web", rev, DAY, DAY):
        result = query.overview(DAY, DAY, None)
        assert result["quality"] == "complete" and result["totals"]["amount"] == 333
        assert result["totals"]["acos"] == 0


@pytest.mark.parametrize("code", [None, "", "EUR", "USD"])
def test_live_xlsx_needs_currency_column_not_export_setting(code):
    from io import BytesIO
    from openpyxl import Workbook
    columns = ["日期", *grid.FIELDS]
    if code is not None:
        columns.append("币种")
    data = {**WEB, "币种": code, "销售额": 0, "广告花费": 20}
    book = Workbook()
    book.active.append(columns)
    book.active.append([data.get(k) for k in columns])
    blob = BytesIO()
    book.save(blob)
    book.close()
    args = (blob.getvalue(), DAY, DAY, 1, {"销售额": 0, "订单量": 2, "销量": 3})
    if code == "USD":
        (item,) = grid.parse(*args, currency="USD")
        assert item["currency"] == "USD" and item["spend"] == 20
    else:
        with pytest.raises(ServiceError, match="币种"):
            grid.parse(*args, currency="USD")


@pytest.mark.parametrize("dataset", ["sp_campaign_report", "sp_campaigns", "sp_campaign_hour", "sp_keyword_report",
                                     "sp_target_report", "sp_search_term_report", "sp_keywords",
                                     "sp_product_ads", "sp_adgroups", "sp_targets"])
def test_ad_cache_bound_to_seller_roster(dataset, monkeypatch):
    from app.services import lingxing_data as data
    from app.services.bi import ownership
    monkeypatch.setattr(ownership, "identities", lambda: {0: "synthetic-owner"})
    row = {"sid": 4, "seller_id": "first", "country": "US"}
    monkeypatch.setattr(data, "latest_cached", lambda key: {"rows": [row]})
    previous = data._cache_scope(dataset)
    row["seller_id"] = "second"
    assert previous and previous != data._cache_scope(dataset)
