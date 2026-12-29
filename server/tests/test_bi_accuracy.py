"""DAT-07/08/09: actual SQLite, public tool dispatch, decimal reference results."""
import asyncio
import csv
import io
from decimal import Decimal
from math import fsum

import pytest

from app.core.config import settings
from app.main import app
from app.services.bi import diagnose, query, sync, warehouse
from app.services import ivyea_ops_tools as ops

OLD, DAY = "2025-03-09", "2025-03-10"


@pytest.fixture(autouse=True)
def fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": 1, "name": "QA", "country": "US"}])


def row(i, amount, profit, **extra):
    return dict(asin=f"B0{i:08}", parent_asin="B0PARENT01", amount=amount, predict_gross_profit=profit, **extra)


def tool(name, **params):
    return asyncio.run(ops.call_tool(name, dict(start=DAY, end=DAY, source="api", **params),
                                     principal={"role": "admin", "id": "admin"}))


def test_partial_gross_profit_known_sales_across_consumers():
    warehouse.replace_day(1, DAY, "USD", [row(1, 100, 20, spend=20, ad_sales_amount=80), row(2, 300, None)])
    o = query.overview(DAY, DAY, None)
    parent = query.table("parent", DAY, DAY, None)
    result = tool("bi_query")["result"]
    for r in [o["totals"], o["series"][0], o["stores"][0], parent["rows"][0], result["totals"]]:
        assert r["amount"] == 400 and r["predict_gross_profit"] is r["margin"] is None
        assert r["spend"] is r["acos"] is r["tacos"] is None
        assert {"predict_gross_profit", "spend"} <= set(r["missing_fields"])
    assert result["metric_quality"] == "partial" and "建议" in result["note"]
    assert parent["metric_quality"] == "partial"
    (export,) = csv.DictReader(io.StringIO(query.export_csv("parent", DAY, DAY, None).lstrip("\ufeff")))
    assert float(export["销售额（USD）"]) == 400 and not export["毛利率"] and not export["广告花费（USD）"]
    assert "订单毛利" in export["缺失字段"]


@pytest.mark.parametrize("prior,current", [(None, None), (None, 0), (-4, None)])
def test_missing_profit_blocks_only_diagnosis(prior, current):
    for d, p in [(OLD, prior), (DAY, current)]:
        warehouse.replace_day(1, d, "USD", [row(1, 100, p)])
    result = tool("bi_margin_diagnosis")
    assert result["ok"] is False and result["status_code"] == 409 and "毛利" in result["detail"]
    assert ("本期" if current is None else "上期") in result["detail"]
    assert tool("bi_query")["result"]["totals"]["amount"] == 100


def test_accurate_3000_contributions():
    old = {(1, i): row(i, 100, 10) for i in range(3000)}
    new = {(1, i): row(i, 100, 11.2) for i in range(3000)}
    delta = (Decimal("11.2") - Decimal("10")) / 100 * 100
    r = diagnose._decompose(new, old)
    assert r["rate_pts"] == r["delta_pts"] == float(delta)
    assert r["mix_pts"] == 0
    assert fsum(x["contribution_pts"] for x in r["items"]) == pytest.approx(float(delta), abs=1e-13)


@pytest.mark.parametrize("n", [1, 100, 1000])
def test_offsetting_tiny_contributions_and_sort(n):
    for d, x in [(OLD, 0), (DAY, 1)]:
        warehouse.replace_day(1, d, "USD", [row(i, 1, x * (1 if i % 2 else -1) * 1e-6) for i in range(2*n)]
                              + [row(2*n, 1, x * 2e-6)])
    r = diagnose.margin_diagnosis(DAY, DAY)
    assert r["lifts"][0]["asin"] == f"B0{2*n:08}"
    assert r["drags"][0]["contribution_pts"] < 0
    assert r["delta_pts"] == pytest.approx(0.0002 / (2*n+1), rel=1e-12)
    assert abs(r["mix_pts"]) < 1e-14


def test_stock_date_and_missing_buybox():
    warehouse.replace_day(1, OLD, "USD", [row(1, 20, 0, afn_fulfillable_quantity=0, sessions_total=20)])
    warehouse.replace_day(1, DAY, "USD", [row(2, 30, -9, sessions_total=20, buy_box_percentage=1)])
    t = query.table("asin", OLD, DAY, None)
    assert [(r["stock_quality"], r["afn_fulfillable_quantity"]) for r in t["rows"]] == [
        ("missing", None), ("historical", 0)]
    assert query.totals(OLD, DAY, None)["buy_box"] is None
    r = tool("bi_margin_diagnosis")["result"]
    assert r["margin_prev"] == 0 and r["margin"] == -30
    assert r["delta_pts"] == r["rate_pts"] + r["mix_pts"] == -30
    assert all(x["change"] is None for x in r["co_movements"])


def test_no_denominator_no_inferred_effect():
    for day, amount in [(OLD, 0), (DAY, 100)]:
        warehouse.replace_day(1, day, "USD", [row(1, amount, -1)])
    assert query.totals(OLD, OLD, None)["margin"] is None
    res = tool("bi_margin_diagnosis")
    assert not res["ok"] and res["status_code"] == 409 and "销售额" in res["detail"]


def test_decimal_sum_and_sales_ordering():
    for i, d in enumerate(["2025-03-08", OLD, DAY]):
        warehouse.replace_day(1, d, "USD", [
            row(1, 10, [1e10, 0.000001, -1e10][i]), row(2, 10.000001, 0)])
    t = query.table("asin", "2025-03-08", DAY, None)["rows"]
    assert [r["asin"] for r in t] == ["B000000002", "B000000001"]
    assert t[1]["predict_gross_profit"] == 1e-6


@pytest.mark.parametrize("name", ["bi.overview", "bi.table", "bi.export"])
def test_native_scope_contract(name):
    from app.services.capabilities import registry
    assert app is not None
    params = registry.get(name).parameters
    assert "scope_id" in params["properties"] and "scope_id" not in params.get("required", [])
    warehouse.replace_day(1, DAY, "USD", [row(1, 123.45, -9)])
    scope = warehouse.scope_id()
    principal = {"role": "admin", "id": "admin", "email": "admin", "permissions": []}

    def call(**kw):
        return asyncio.run(ops.call_tool(name, dict(start=DAY, end=DAY, sids="1", **kw),
                                         principal=principal))

    for reply in (call(), call(scope_id=scope)):
        assert reply["ok"], reply
        if name == "bi.export":
            from fastapi.testclient import TestClient
            from app.core.security import issue_session
            from contextlib import closing
            with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session("admin", "admin")})) as http:
                response = http.get(reply["result"]["download"])
                assert response.status_code == 200 and "123.45" in response.text and "USD" in response.text
        else:
            assert "123.45" in str(reply["result"]) and "USD" in str(reply["result"])
    denied = call(scope_id="retired")
    assert not denied["ok"] and denied["status_code"] == 409 and "123.45" not in str(denied)


def test_card_ratio_units_and_currency_for_diagnosis():
    for day, p in [(OLD, 10), (DAY, 11)]:
        warehouse.replace_day(1, day, "USD", [row(1, 100, p), row(2, 100, p)])
    result = tool("bi_margin_diagnosis")
    assert result["result"]["margin"] == 11
    assert result["card"]["currency"] == "USD"
    assert result["card"]["rows"][0]["margin"] == pytest.approx(.11)
    assert result["result"]["units"]


def test_card_with_one_unverified_currency_never_inherits_another_rows_unit():
    from app.services.capabilities import cards
    result = cards.build("store_profit", "经营", "bi", "/bi", {"rows": [
        {"store": "one", "sales": 20, "currency": "USD"}, {"store": "two", "sales": 80}]})
    assert not result["currency"] and not result["chart"]
    assert result["rows"][0]["currency"] == "USD"
    assert result["rows"][1]["currency"] == "待核实"


@pytest.mark.parametrize("dataset", ["sp_campaign_report", "sp_campaign_hour", "sp_campaigns", "asin_profit",
                                     "product_performance", "sp_keyword_report", "sp_target_report",
                                     "sp_search_term_report"])
def test_report_currency_before_cache_and_after_read(dataset):
    from app.services import lingxing_data
    raw = {"currency_code": "USD", "data": {"list": [{"currency": "EUR", "cost": 20}]}}
    with pytest.raises(ValueError, match="币种"):
        lingxing_data._report_rows(dataset, raw)
    row0 = {"cost": 20}
    raw["data"]["list"] = [row0]
    assert lingxing_data._report_rows(dataset, raw)[0]["currency"] == "USD"
    assert row0 == {"cost": 20}
    raw["data"]["currencyCode"] = "EUR"
    with pytest.raises(ValueError, match="币种"):
        lingxing_data._report_rows(dataset, raw)


@pytest.mark.parametrize("where", ["payload", "data"])
def test_stale_reply_not_admitted_as_fresh(where, monkeypatch):
    from app.services.bi import source
    raw = {"data": {"list": [{"currency_code": "USD", "amount": 9, "asin": "B012345678", "sid": 1}], "total": 1}}
    (raw if where == "payload" else raw["data"])["stale"] = True

    async def stale(*args, **kwargs):
        return raw
    monkeypatch.setattr(source._gw, "call_openapi_read", stale)
    with pytest.raises(ValueError, match="部分"):
        asyncio.run(source.fetch_store_day(1, DAY, "USD"))


@pytest.mark.parametrize("field", ["afn_fulfillable_quantity", "afn_inbound_shipped_quantity",
                                   "afn_inbound_receiving_quantity", "afn_inbound_working_quantity"])
@pytest.mark.parametrize("value", [None, -1, .1, "bad", "NaN"])
def test_stock_missing_does_not_mean_no_inbound(field, value):
    from app.services import store_insights_service as inv
    meta = {"sid": 1, "name": "Sample", "currency": ""}
    row = {"afn_fulfillable_quantity": 18, "afn_inbound_shipped_quantity": 0,
           "afn_inbound_receiving_quantity": 0, "afn_inbound_working_quantity": 0, "historical_days_of_supply": 3}
    assert inv._inventory_row(row, meta, target_days=60, warn_days=21)["restock"] == 342
    row[field] = value
    item = inv._inventory_row(row, meta, target_days=60, warn_days=21)
    assert item["status"] == "unknown" and item["cover_days"] is item["restock"] is None
    assert item["fulfillable" if field == "afn_fulfillable_quantity" else "inbound"] is None
    result = inv.inventory_result([item], [meta], "", 60, 21, [])
    assert result["quality"] == "partial" and not result["summary"]["out"]


@pytest.mark.parametrize("unit,fee", [("USD", 110), ("EUR", None), ("", None)])
def test_estimated_storage_cost_currency(unit, fee):
    from app.services import store_insights_service as inv
    meta = {"sid": 1, "name": "Sample", "currency": ""}
    items = [inv._inventory_row({"currency": code, "estimated_storage_cost_next_month": cost,
                                 "afn_fulfillable_quantity": 10}, meta, target_days=60, warn_days=21)
             for code, cost in [("USD", 10), (unit, 100)]]
    store = inv.inventory_store(meta, items, "")
    assert store["storage_next_month"] == fee
    if fee:
        assert store["currency"] == "USD"


@pytest.mark.parametrize("table", ["bi_asin_daily", "bi_sync_days"])
def test_legacy_writes_cannot_create_authoritative_data(table):
    import sqlite3
    with warehouse.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            if table == "bi_asin_daily":
                conn.execute("INSERT INTO bi_asin_daily(owner,day,sid,asin,currency,amount) "
                             "VALUES ('offline',?,1,'B000000000','USD',55)", (DAY,))
            else:
                conn.execute("INSERT INTO bi_sync_days(owner,day,sid,currency,status) "
                             "VALUES ('offline',?,1,'USD','ok')", (DAY,))
    assert query.overview(DAY, DAY, [1])["quality"] == "missing"


@pytest.mark.parametrize("flag", ["partial", "stale", "errors"])
def test_nested_stale_report_never_cached(flag, monkeypatch):
    from app.services import lingxing_data as data

    async def remote(*args, **kwargs):
        return {"data": {flag: True, "list": [{"currency": "USD", "cost": 5}]}}

    monkeypatch.setattr(data._gw, "call_openapi_read", remote)
    monkeypatch.setattr(data, "_cache_put", lambda *a: pytest.fail("partial data was cached"))
    with pytest.raises(ValueError, match="不完整"):
        asyncio.run(data.fetch_dataset("sp_campaign_report", {"sid": 1, "report_date": DAY}, force=True))


@pytest.mark.parametrize("field,bad", [("sid", 2), ("report_date", OLD), ("campaign_id", "81"),
                                       ("total", -3), ("total", 1.5), ("total", True)])
@pytest.mark.parametrize("level", ["root", "data"])
def test_ad_header_checked_even_when_rows_omit_keys(field, bad, level):
    from app.services import lingxing_data as d
    params = {"sid": 1, "report_date": DAY, "campaign_id": 80}
    raw = {"data": {"list": [{"cost": 20}], "currency_code": "USD", "total": 1}}
    (raw if level == "root" else raw["data"])[field] = bad
    with pytest.raises(ValueError):
        d._check_store_rows("sp_campaign_hour", params, raw)


@pytest.mark.parametrize("shape", ["list", "nested"])
@pytest.mark.parametrize("second", ["USD", "EUR", None, "stale", "partial", "conflict"])
def test_account_envelopes_cannot_inherit_first_currency(monkeypatch, shape, second):
    from app.services import lingxing_data as d, lingxing_service as gw
    # 真实账号登记同时供路由、逐账号授权版本和合并前的身份核验使用。
    accounts = [
        gw._accts.Account(k, i, k, "lingxing", "https://example.invalid", k, "fake")
        for i, k in enumerate(["main", "test"])
    ]
    monkeypatch.setattr(gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(gw._accts, "all_accounts", lambda: accounts)
    monkeypatch.setattr(gw._accts, "rewrite_sids", lambda res, a: None)

    async def fake(route, params, method, caller, kind, acct):
        n = acct.index
        rows = [{"sid": 1 + n, "totalSalesAmount": (20, 80)[n]}]
        payload = {"data": rows if shape == "list" else {"list": rows, "total": 1}}
        header = payload if shape == "list" else payload["data"]
        header["currency_code"] = "USD" if n == 0 else second
        if n == 1 and second in ("stale", "partial", "conflict"):
            header["currency_code"] = "EUR"
            if second == "conflict":
                rows[0]["currency"] = "USD"
            else:
                header[second] = True
        return payload

    monkeypatch.setattr(gw, "_call_one", fake)
    req = gw.call_openapi_read(d.READ_DATASETS["asin_profit"]["route"])
    if second in ("stale", "partial", "conflict"):
        with pytest.raises(gw.LingXingError):
            asyncio.run(req)
        return
    result = d._report_rows("asin_profit", asyncio.run(req))
    assert [r.get("currency") for r in result] == ["USD", second]
    assert [r["totalSalesAmount"] for r in result] == [20, 80]


def test_account_totals_cannot_compensate():
    from app.services.report_currency import merge_reports
    with pytest.raises(ValueError, match="总数"):
        merge_reports([{"total": 0, "data": [{"sid": 1}]}, {"total": 2, "data": [{"sid": 2}]}])


@pytest.mark.parametrize("dataset,field,bad", [
    ("sp_campaign_report", "cost", "NaN"), ("sp_keyword_report", "orders", 1.5),
    ("asin_profit", "grossProfit", None), ("asin_profit", "currency", None),
    ("product_performance", "spend", "Infinity")])
def test_raw_report_damage_does_not_replace_cache(dataset, field, bad, monkeypatch):
    from app.services import lingxing_data as d
    d._gw.init_db()
    monkeypatch.setattr(d, "_cache_scope", lambda *a: "qa")
    monkeypatch.setattr(d, "latest_cached", lambda *a: None)
    good = {"currency": "USD", "sid": 1, "totalSalesAmount": 100, "totalAdsCost": 20, "grossProfit": -10,
            "cost": 20, "sales": 80, "orders": 2, "clicks": 10, "impressions": 100, "amount": 100,
            "order_items": 1, "spend": 20, "predict_gross_profit": -3}
    params = {"sid": 1, "report_date": DAY, "start_date": DAY, "end_date": DAY, "startDate": DAY, "endDate": DAY}

    async def raw(*args, **kwargs):
        return {"data": [dict(good)]}

    monkeypatch.setattr(d._gw, "call_openapi_read", raw)
    before = asyncio.run(d.fetch_dataset(dataset, params, force=True))
    good[field] = bad
    after = asyncio.run(d.fetch_dataset(dataset, params, force=True))
    assert after["metric_quality"] == "partial" and field in after["missing_or_invalid"]
    assert after["rows"][0]["sid"] == 1
    restored = asyncio.run(d.fetch_dataset(dataset, params))
    assert restored["cached"] and restored["rows"] == before["rows"]
    assert restored["synced_at"] == before["synced_at"]


def test_hour_partial_cache_marks_first_hit_and_strict_recovery(monkeypatch):
    from app.services import lingxing_data as d
    d._gw.init_db()
    monkeypatch.setattr(d, "_cache_scope", lambda *a: "qa")
    params = {"sid": 1, "report_date": DAY, "campaign_id": 71}
    row = {"currency": "USD", "sid": 1, "cost": "NaN", "sales": 80, "orders": 2, "clicks": 10}

    async def raw(route, resolved, **kwargs):
        assert resolved["sid"] == params["sid"]
        return {"data": [dict(row)]}

    monkeypatch.setattr(d._gw, "call_openapi_read", raw)

    def get(force):
        return asyncio.run(d.fetch_dataset("sp_campaign_hour", params, force=force))

    for value, gaps in (("NaN", ["cost", "impressions"]), (12, ["impressions"]), (0, [])):
        row["cost"] = value
        if not gaps:
            row["impressions"] = 100
        for force in [True, False]:
            result = get(force)
            assert result["cached"] != force
            assert result.get("missing_or_invalid", []) == gaps
            assert result["rows"][0]["cost"] == value
    params["sid"] = 2
    with pytest.raises(ValueError, match="店铺"):
        get(False)
