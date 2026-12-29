"""Independent ledger checks use only fictional shops, sessions and quotations."""
import asyncio
import csv
import io
import json
import time
import zipfile
from decimal import Decimal

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.routers import bi
from app.services.bi import fx, sync, warehouse
from app.services.data_gateway import member, performance, products, shop_reports, site_browser, store_scope

D1, D2 = "2024-02-29", "2024-03-01"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")


def login(prev="", uid="17"):
    jar = [{"domain": "erp.lingxing.com", "name": k, "value": v}
           for k, v in (("uid", uid), ("company_id", "29"))]
    return member.connect_browser(performance.LX, json.dumps({"storage": {"cookies": jar}}),
                                  actor="admin", cap=None, on_demand=False, previous=prev)


def expire():
    cfg = member.permission(performance.LX)
    claim = member._reserve(performance.LX, cfg, time.time())

    def read(*_):
        raise site_browser.LoginExpired(409, "过期")

    with pytest.raises(ServiceError, match="过期"):
        asyncio.run(member._browser(performance.LX, cfg, claim, read))


def test_local_after_expiry_but_never_after_disconnect():
    rev = login()
    data = {"shop": "fixture-US", "country": "US", "asin": "B000000001", "volume": 2, "amount": 28.75, "day": D1}
    performance.save(rev, "USD", D1, D1, [data])
    expire()
    assert products.snapshot()["account"]["history_only"]
    with pytest.raises(ServiceError):
        shop_reports.check_grant(rev)
    args = {"source": "web", "start": D1, "end": D2}
    status = asyncio.run(bi.status(source="web", revision=rev, actor="admin"))
    sid = status["stores"][0]["sid"]
    assert status["dates"] == [D1] and sid < 0
    ov = bi.overview(**args, revision=rev, sids=str(sid))
    assert ov["totals"]["amount"] == 28.75 and ov["missing_dates"] == [D2]
    assert ov["series"][1]["amount"] is None
    assert store_scope.bi(args)["totals"]["amount"] == 28.75
    assert "28.75" in bi.export(**args, revision=rev).body.decode()
    assert login(rev) == rev and not performance.missing(rev, f"{D1}/{D1}/0", False)
    with pytest.raises(ServiceError):
        performance.save(rev, "USD", D1, D2, [{**data, "day": D2}], verified_export=True)
    assert store_scope.bi(args)["totals"]["amount"] == 28.75
    other = login(rev, "31")
    assert other != rev and performance.snapshot(other, "USD") == {}
    with pytest.raises(ServiceError):
        bi.overview(**args, revision=rev)
    assert login(other) == rev
    member.configure(performance.LX, enabled=False, node="", cap=None, approved=False, actor="admin")
    for read in (lambda: store_scope.bi(args), lambda: bi.export(**args, revision=rev),
                 lambda: bi.table(**args, revision=rev)):
        with pytest.raises(ServiceError):
            read()


def test_expiry_then_revoke_and_unknown_pause_are_closed():
    rev = login()
    expire()
    assert member.history_permission()["rev"] == rev
    member.configure(performance.LX, enabled=False, node="", cap=None, approved=False, actor="admin")
    with pytest.raises(ServiceError):
        member.history_permission()


def test_agent_status_uses_same_local_grant_as_query_and_never_rebinds_explicit_revision():
    from app.main import app  # noqa: F401 - register real HTTP capabilities
    from app.services import ivyea_ops_tools as ops

    def status(**extra):
        return asyncio.run(ops.call_tool("bi.status", {"source": "web", **extra},
                                         principal={"role": "admin", "id": "admin"}))

    rev = login()
    performance.save(rev, "USD", D1, D1, [
        {"shop": "fixture-US", "country": "US", "asin": "B000000001", "volume": 2, "amount": 28.75, "day": D1}
    ])
    expire()
    active = status()
    assert active["ok"] and active["result"]["dates"] == [D1]
    assert active["result"]["source"] == "web" and rev not in json.dumps(active)
    stale = status(revision="old")
    assert not stale["ok"] and stale["status_code"] == 409
    member.configure(performance.LX, enabled=False, node="", cap=None, approved=False, actor="admin")
    denied = status()
    assert not denied["ok"] and denied["status_code"] == 403 and "result" not in denied


def rates():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("test.csv", "Date,USD,CNY,JPY,GBP,AUD,CAD,\n"
                   "2024-02-29,2,10,200,1,3,4,\n2024-03-01,2,8,180,1,3,4,\n")
    return fx.parse(buf.getvalue())


def test_mixed_native_fx_paging_agent_csv_and_missing(monkeypatch):
    warehouse.save_stores([{"sid": 1, "country": "DE", "name": "A"}, {"sid": 2, "country": "CA", "name": "B"}])
    for day in (D1, D2):
        for sid, code, sales, spend, profit in [(1, "USD", 100, 5, 30), (2, "CNY", 20, 4, -5)]:
            warehouse.replace_day(sid, day, code, [{"asin": "B000000001", "amount": sales, "spend": spend,
                "volume": 3, "ad_sales_amount": sales/2, "predict_gross_profit": profit, "return_count": 1,
                "afn_fulfillable_quantity": 17 if day == D1 else 19}])
    args = {"start": D1, "end": D2}
    unknown = bi.overview(**args, currency="EUR")
    assert unknown["fx"]["missing"] == 4 and unknown["totals"]["amount"] is None
    assert unknown["totals"]["volume"] == 12 and unknown["totals"]["acos"] is None
    monkeypatch.setattr(fx, "cache", lambda: {"rates": rates()})
    args.update(currency="CNY")
    result = bi.overview(**args)
    t = result["totals"]
    assert result["fx"]["missing"] == 0
    assert (t["amount"], t["volume"], t["return_count"]) == (940, 12, 4)
    assert (t["spend"], t["ad_sales_amount"], t["predict_gross_profit"]) == (53, 470, 260)
    assert [t[k] for k in ("acos", "roas", "tacos", "margin")] == pytest.approx([53/470, 470/53, 53/940, 260/940])
    assert [r["amount"] for r in result["series"]] == [520, 420]
    assert store_scope.bi(args)["totals"] == t
    assert bi.table(**args, limit=1)["rows"][0]["afn_fulfillable_quantity"] == 19
    assert bi.table(**args, limit=1, offset=1)["rows"][0]["amount"] == 40
    rows = list(csv.DictReader(io.StringIO(bi.export(**args).body.decode("utf-8-sig"))))
    assert sum(Decimal(r["销售额（CNY）"]) for r in rows) == 940 and rows[0]["汇率源"] == "ECB"
    assert bi.overview(D1, D2, report_currency="USD")["totals"]["amount"] == 200
    assert bi.overview(D1, D2, report_currency="CNY")["totals"]["amount"] == 40
    with pytest.raises(ServiceError):
        bi.overview(**args, sids="3")
    with pytest.raises(ServiceError):
        bi.overview(**args, report_currency="USD")


def test_two_web_exports_one_day_not_added_twice(monkeypatch):
    rev = login()
    monkeypatch.setattr(fx, "cache", lambda: {"rates": rates()})
    data = {"shop": "sample-US", "country": "US", "asin": "B000000001", "volume": 1, "day": D1}
    for code, amount in [("USD", 8), ("CNY", 40)]:
        performance.save(rev, code, D1, D1, [{**data, "amount": amount}])
    performance.save(rev, "CNY", D2, D2, [{**data, "amount": 16, "day": D2}])
    expire()
    args = {"source": "web", "start": D1, "end": D2, "currency": "USD"}
    result = store_scope.bi(args)
    assert result["totals"]["amount"] == 12 and result["totals"]["volume"] == 2
    assert bi.table(**args, revision=rev)["rows"][0]["amount"] == 12


@pytest.mark.parametrize("reason", ["Access denied", "permission denied", "店铺授权已被撤销", "无权访问该店铺"])
def test_explicit_source_denial_beats_success_and_unknown_code(reason):
    import httpx
    from app.services import lingxing_openapi as api
    for field in ("message", "msg"):
        with pytest.raises(api._CredentialDenied):
            api._unwrap_result(httpx.Response(200, json={"code": 999, "success": True, field: reason}))
    assert not api.denied("HTTP 429 timeout")
    assert not api.denied("店铺同步超时")


def test_validate_search_report_before_sid_remapping():
    from types import SimpleNamespace
    from app.services import lingxing_service as gateway
    with pytest.raises(gateway.LingXingError):
        gateway._verify_report_account("/pb/openapi/newad/queryWordReports", {"data": [{"sid": -1}]},
                                       SimpleNamespace(id="example"))


def test_missing_preferred_currency_and_same_day_source_archive(monkeypatch):
    warehouse.save_stores([{"sid": 1, "name": "Sample", "country": "CA"}])
    old = {"asin": "B000000001", "amount": 28, "currency": "CNY", "currency_evidence": "report"}
    args = {"start": D1, "end": D1}
    scopes = {0: "offline"}
    warehouse.replace_day(1, D1, "CNY", [old], scopes=scopes)
    assert bi.overview(**args)["totals"]["amount"] == store_scope.bi(args)["totals"]["amount"] == 28
    with pytest.raises(ValueError):
        warehouse.replace_day(1, D1, "USD", [old], scopes=scopes)
    assert not warehouse.query("SELECT * FROM bi_prior_reports")
    warehouse.replace_day(1, D1, "USD", [{**old, "currency": "USD", "amount": 4}], scopes=scopes)
    assert tuple(warehouse.query("SELECT owner,currency,amount FROM bi_prior_reports")[0]) == ("offline", "CNY", 28)
    assert bi.overview(**args)["totals"]["amount"] == 4


def test_stale_cache_is_not_a_weekday_quote(monkeypatch):
    monkeypatch.setattr(fx, "cache", lambda: {"rates": rates()})
    display = fx.Display("USD", "")
    assert display.quote("2024-03-03", "CNY")[1] == "2024-03-01"
    assert display.quote("2024-03-04", "CNY") == (None, None)


@pytest.mark.parametrize("start,end", [(D2, D1), ("2023-01-01", D2), ("2099-01-01", "2099-02-01")])
def test_invalid_custom_range_matches_agent_and_http(start, end):
    for reader in (lambda: bi.overview(start, end), lambda: store_scope.bi({"start": start, "end": end})):
        with pytest.raises(ServiceError) as err:
            reader()
        assert err.value.status_code == 422


def test_history_missing_product_preserves_both_ledgers():
    rev = login()
    item = {"asin": "B000000001", "amount": 28, "currency": "USD", "currency_evidence": "report"}
    new = {**item, "asin": "B000000002", "amount": 8}
    web = [{**r, "shop": "fixture-US", "country": "US", "day": D1} for r in (item, new)]
    performance.save(rev, "USD", D1, D1, web, verified_export=True)
    with pytest.raises(ServiceError, match="已有商品"):
        performance.save(rev, "USD", D1, D1, web[1:], verified_export=True)
    assert len(performance.snapshot(rev, "USD")[D1][0]) == 2
    scopes = {0: "offline"}
    warehouse.save_stores([{"sid": 1, "name": "Sample", "country": "US"}])
    warehouse.replace_day(1, D1, "USD", [item, new], scopes=scopes)
    with pytest.raises(ValueError, match="已有商品"):
        warehouse.replace_day(1, D1, "USD", [new], scopes=scopes)
    assert bi.overview(start=D1, end=D1)["totals"]["amount"] == 36
    warehouse.replace_day(1, D1, "USD", [{**item, "amount": 27}, new], scopes=scopes)
    assert bi.overview(start=D1, end=D1)["totals"]["amount"] == 35
