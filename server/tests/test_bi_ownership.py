"""DAT-01. Real gateway routing and SQLite, synthetic replies, no external calls."""
import asyncio
import sqlite3

import pytest

from app.core import hub_settings
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import lingxing_data as data, lingxing_openapi as api, lingxing_service as gateway
from app.services import store_accounts as accounts
from app.services.bi import source, query, sync, warehouse
from app.services.data_gateway import store_scope

ZERO_INBOUND = {"afn_inbound_shipped_quantity": 0, "afn_inbound_receiving_quantity": 0,
                "afn_inbound_working_quantity": 0}
DAY = "2025-01-12"
A = "B0DEMO0001"
B = "B0DEMO0002"
OTHER = accounts.SID_SPAN + 1


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)
    monkeypatch.setattr(sync, "plan", lambda ids: [(i, DAY) for i in ids])
    monkeypatch.setattr(gateway, "_audit", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_conn_states", {})
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))


def row(sid="1", asin=A, amount=120.25):
    return {"asins": [{"sid": sid, "asin": asin}], "amount": amount, "currency_code": "CNY"}


def seeded():
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    warehouse.replace_day(1, DAY, "CNY", [{"asin": A, "amount": 33}])


def configure(appid="app-one"):
    hub_settings.save({"lingxing_openapi_appid": appid, "lingxing_openapi_secret": "local-fixture",
                       "lingxing_enabled": True})


@pytest.mark.parametrize("fault", [
    "header", "data", "row", "second", "nested", "parent", "mskus", "invalid", "missing",
    "ambiguous", "malformed", "other_site", "other_day", "other_account", "masked",
])
def test_conflicting_refresh_is_atomic(monkeypatch, fault):
    configure()
    seeded()
    monkeypatch.setattr(source, "PAGE", 1)

    async def stores():
        return [{"sid": 1, "country": "US"}]

    async def reply(route, params, **kwargs):
        if not params["offset"]:
            return {"data": {"total": 2, "list": [row()]}}
        bad = row(asin=B)
        envelope = {"data": {"total": 2, "list": [bad]}}
        if fault == "header":
            envelope["sid"] = 2
        elif fault == "data":
            envelope["data"]["sid"] = 2
        elif fault == "row":
            bad["sid"] = 2
        elif fault == "second":
            bad["asins"][0]["sid"] = 2
        elif fault == "nested":
            bad["asins"].append({"asin": B, "sid": 2})
        elif fault == "parent":
            bad["parent_asins"] = [{"sid": 2, "parent_asin": "B0DEMO0000"}]
        elif fault == "mskus":
            bad["mskus"] = [{"sid": 2, "msku": "x"}]
        elif fault == "invalid":
            bad["asins"][0]["sid"] = True
        elif fault == "missing":
            bad["asins"][0].pop("sid")
        elif fault == "ambiguous":
            bad["asin"] = "B0DEMO0003"
        elif fault == "malformed":
            bad["asins"].append(None)
        elif fault == "other_site":
            bad["marketplace_id"] = "A1PA6795UKMFR9"
        elif fault == "other_day":
            bad["day"] = "2025-01-13"
        elif fault == "other_account":
            bad["erp_account"] = "another"
        elif fault == "masked":
            bad["sid"] = 1
            bad["asins"][0]["sid"] = 2
        return envelope

    monkeypatch.setattr(sync, "_store_list", stores)
    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    asyncio.run(sync.sync_once())
    with warehouse.connect() as db:
        assert [tuple(r) for r in db.execute("SELECT sid,asin,amount FROM bi_asin_daily")] == [(1, A, 33)]
    assert warehouse.sync_states([1], [DAY])[1, DAY]["error"]
    result = query.overview(DAY, DAY, [1])
    assert result["quality"] == "stale" and result["totals"]["amount"] == 33
    tool = store_scope.bi({"source": "api", "start": DAY, "end": DAY})
    assert tool["quality"] == "stale" and "暂停" in tool["note"]


def test_all_rows_checked_even_same_page(monkeypatch):
    async def reply(*args, **kwargs):
        return {"data": {"total": 2, "list": [row(), row("109", B)]}}
    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    with pytest.raises(ValueError):
        asyncio.run(source.fetch_store_day(1, DAY, "CNY"))


def test_overlapping_real_sids_and_revocation(monkeypatch):
    configure()
    extra = accounts.upsert({"appid": "app-two", "secret": "local-two", "name": "extra"})
    calls = []

    async def reply(route, params, *, acct, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US" if acct.primary else "DE"}]}
        calls.append((acct.index, params["sid"]))
        return {"data": {"total": 1, "list": [row(amount=9 if acct.primary else 25)]}}

    monkeypatch.setattr(api, "call", reply)
    for _ in range(2):
        asyncio.run(sync.sync_once())
        assert query.overview(DAY, DAY, None)["totals"]["amount"] == 34
    assert calls == [(0, "1"), (1, "1")] * 2
    assert query.table("asin", DAY, DAY, [OTHER])["rows"][0]["amount"] == 25
    assert query.table("asin", DAY, DAY, [1])["rows"][0]["country"] == "US"
    assert query.table("asin", DAY, DAY, [OTHER])["rows"][0]["country"] == "DE"
    accounts.remove(extra.id)
    assert query.overview(DAY, DAY, None)["totals"]["amount"] == 9
    assert warehouse.coverage()["rows"] == 1
    for ids in ([OTHER], [1, OTHER]):
        with pytest.raises(ServiceError):
            query.export_csv("asin", DAY, DAY, ids)
        with pytest.raises(ServiceError):
            store_scope.bi({"source": "api", "sids": ids, "start": DAY, "end": DAY})
    with warehouse.connect() as db:
        assert db.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 34


def test_current_scope_and_cache_on_primary_change(monkeypatch):
    configure()
    seeded()
    gateway.init_db()

    async def reply(*args, **kwargs):
        return {"data": [{"sid": 1, "country": "US"}]}

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    asyncio.run(data.fetch_dataset("sellers"))
    assert data.latest_cached("sellers")["rows"][0]["sid"] == 1
    for mode in ("off", "changed"):
        if mode == "off":
            hub_settings.save({"lingxing_enabled": False})
        else:
            configure("app-different")
        assert data.latest_cached("sellers") is None
        assert not warehouse.stores()
        assert query.overview(DAY, DAY, None)["totals"]["amount"] is None
        with pytest.raises(ServiceError):
            query.table("asin", DAY, DAY, [1])
    warehouse.save_stores([{"sid": 1, "country": "DE"}])
    assert not query.table("asin", DAY, DAY, [1])["rows"]
    assert query.overview(DAY, DAY, [1])["quality"] == "missing"
    assert not warehouse.sync_states([1], [DAY])
    configure()
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33


def test_late_reply_cannot_replace_or_mark_other_account(monkeypatch):
    configure()
    seeded()

    async def stores():
        return [{"sid": 1, "country": "US"}]

    async def reply(*args, **kwargs):
        configure("app-changed")
        return {"data": {"total": 1, "list": [row()]}}

    monkeypatch.setattr(sync, "_store_list", stores)
    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    asyncio.run(sync.sync_once())
    assert not warehouse.stores()
    configure()
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33
    assert not warehouse.sync_states([1], [DAY])[1, DAY]["error"]


def test_upgrade_without_provenance_preserves_raw_and_flags_unknown(tmp_path):
    db = sqlite3.connect(str(tmp_path / "bi.sqlite3"))
    with db:
        for ddl in warehouse._SCHEMA:
            db.execute(ddl)
        db.execute("INSERT INTO bi_stores(sid,country) VALUES (1,'US')")
        db.execute("INSERT INTO bi_asin_daily(day,sid,asin,currency,amount) VALUES (?,1,?,'CNY',33)", (DAY, A))
        db.execute("INSERT INTO bi_sync_days(sid,day,currency,status,rows,synced_at) "
                   "VALUES (1,?,'CNY','ok',1,1750000000)", (DAY,))
    db.close()
    with warehouse.review_legacy():
        result = query.overview(DAY, DAY, [1])
    assert result["totals"]["amount"] == 33 and result["quality"] != "complete"
    configure()
    assert not warehouse.stores()
    assert warehouse.db_path().name == "bi-scoped.sqlite3"
    with sqlite3.connect(str(tmp_path / "bi.sqlite3")) as conn:
        assert conn.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 33
        copy = sqlite3.connect(str(tmp_path / "backup.db"))
        conn.backup(copy)
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 33
        copy.close()


def test_same_slot_new_owner_and_backup_restore(tmp_path, monkeypatch):
    from contextlib import closing
    from app.routers import bi

    configure()
    seeded()
    first_scope = sync.status()["scope_id"]
    configure("second-app")
    warehouse.save_stores([{"sid": 1, "country": "DE"}], snapshot=True)
    warehouse.replace_day(1, DAY, "CNY", [{"asin": A, "amount": 44}])
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 44
    for action in (bi.overview, bi.table, bi.export):
        with pytest.raises(ServiceError) as err:
            action(start=DAY, end=DAY, sids="1", scope_id=first_scope)
        assert err.value.status_code == 409
    with warehouse.connect() as db, closing(sqlite3.connect(str(tmp_path / "copy.sqlite3"))) as dest:
        db.backup(dest)
        assert dest.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert dest.execute("SELECT COUNT(DISTINCT owner), SUM(amount) FROM bi_asin_daily").fetchone() == (2, 77)
    restored = tmp_path / "restored"
    restored.mkdir()
    (tmp_path / "copy.sqlite3").rename(restored / "bi-scoped.sqlite3")
    monkeypatch.setattr(settings, "data_dir", restored)
    warehouse._inited.clear()
    configure()
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33
    assert bi.table(start=DAY, end=DAY, sids="1", scope_id=first_scope)["rows"][0]["country"] == "US"
    configure("second-app")
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 44


def test_store_list_conflict_keeps_site_and_history():
    configure()
    seeded()
    with pytest.raises(ValueError):
        warehouse.save_stores([{"sid": 1, "country": "DE"}], snapshot=True)
    assert query.table("asin", DAY, DAY, [1])["rows"][0]["country"] == "US"
    assert warehouse.coverage()["rows"] == 1


def test_cache_change_and_corrupt_following_row(monkeypatch):
    configure()
    gateway.init_db()
    responses = []

    async def reply(route, params, **kwargs):
        return {"data": list(responses)}

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    responses.append({"sid": 1, "asin": A, "msku": "a", "afn_fulfillable_quantity": 18})
    asyncio.run(data.fetch_dataset("fba_stock", {"sid": 1}))
    responses.append({"sid": 2, "asin": B, "msku": "b", "afn_fulfillable_quantity": 6})
    with pytest.raises(ValueError):
        asyncio.run(data.fetch_dataset("fba_stock", {"sid": 1}, force=True))
    cached = asyncio.run(data.fetch_dataset("fba_stock", {"sid": 1}))
    assert cached["cached"] and cached["rows"] == responses[:1]
    configure("different-app")
    responses[:] = []
    fresh = asyncio.run(data.fetch_dataset("fba_stock", {"sid": 1}))
    assert not fresh["cached"] and fresh["rows"] == []


def test_revoked_range_never_sent_to_primary(monkeypatch):
    configure()

    async def unexpected(*args, **kwargs):
        pytest.fail("removed account request forwarded to primary")

    monkeypatch.setattr(api, "call", unexpected)
    with pytest.raises(gateway.LingXingError):
        asyncio.run(gateway.call_openapi_read(source.ROUTE, {"sid": str(OTHER)}))


@pytest.mark.parametrize("reply_kind", ["partial", "revoked", "conflicting"])
def test_incomplete_roster_never_reactivates_an_old_store(monkeypatch, reply_kind):
    configure()
    seeded()
    old = sync.status()

    async def update(*args, **kw):
        assert kw["force"]
        if reply_kind == "partial":
            return {"rows": [{"sid": 1, "country": "US"}], "partial": True}
        if reply_kind == "revoked":
            raise gateway.LingXingError("HTTP 403")
        return {"rows": [{"sid": 1, "country": "DE"}]}

    monkeypatch.setattr(data, "fetch_dataset", update)
    assert asyncio.run(sync.sync_once())["skipped"] == "store_list_failed"
    status = sync.status()
    assert status["account_id"] == old["account_id"] and status["scope_id"] != old["scope_id"]
    assert status["stores"] == [] and status["coverage"]["rows"] == 0
    assert status["progress"]["last_error"]
    with pytest.raises(ServiceError):
        query.table("asin", DAY, DAY, [1])
    with warehouse.connect() as db:
        assert db.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 33


def test_verified_roster_restores_only_confirmed_stores(monkeypatch):
    configure()
    seeded()
    warehouse.save_stores([{"sid": 2, "country": "US"}])
    warehouse.replace_day(2, DAY, "CNY", [{"asin": A, "amount": 22}])

    async def roster(*args, **kwargs):
        return {"rows": [{"sid": "2", "country": "US"}], "total": 1}

    monkeypatch.setattr(data, "fetch_dataset", roster)
    asyncio.run(sync._store_list())
    assert query.overview(DAY, DAY, None)["totals"]["amount"] == 22
    assert [s["sid"] for s in sync.status()["stores"]] == [2]


def test_web_save_rejects_invalid_records_without_overwriting(monkeypatch):
    from app.services import warehouse as store
    from app.services.data_gateway import member, performance, routing
    monkeypatch.setattr(store, "enabled", lambda: True)
    rev = member.connect_browser(routing.LX, "fixture", actor="qa", cap=None, on_demand=False, previous="")
    good = {"day": DAY, "shop": "Demo-US", "country": "US", "asin": A, "amount": 7}
    performance.save(rev, "CNY", DAY, DAY, [good])
    for rows in ([good, good], [{**good, "country": "DE"}], [{**good, "shop": ""}]):
        with pytest.raises(ServiceError):
            performance.save(rev, "CNY", DAY, DAY, rows)
        assert performance.snapshot(rev, "CNY")[DAY][0] == [good]


def test_old_and_new_databases_backup_and_restore(tmp_path, monkeypatch, tmp_path_factory):
    from app.core import backup

    old = tmp_path / "bi.sqlite3"
    with sqlite3.connect(str(old)) as db:
        db.execute("CREATE TABLE bi_stores (sid INTEGER PRIMARY KEY, name, country, updated, currency)")
        db.execute("CREATE TABLE bi_sync_days (sid,day,currency,status,rows,synced_at,error)")
        db.execute("CREATE TABLE bi_asin_daily (sid,asin,day,amount)")
        db.execute("INSERT INTO bi_stores VALUES (1,'Example','US',1,'CNY')")
        db.execute("INSERT INTO bi_asin_daily VALUES (1,?,?,123)", (A, DAY))
    db.close()
    old_bytes = old.read_bytes()
    with warehouse.review_legacy():
        assert warehouse.stores()[1]["country"] == "US"
    assert old.read_bytes() == old_bytes
    configure()
    seeded()
    archive = backup.create(data_dir=tmp_path, passphrase="temporary-device")
    fresh = tmp_path_factory.mktemp("offline") / "recover"
    fresh.mkdir()
    status = backup.restore(archive, passphrase="temporary-device", dry_run=False, data_dir=fresh)
    assert status["ok"] and (fresh / "bi.sqlite3").is_file() and (fresh / "bi-scoped.sqlite3").is_file()
    monkeypatch.setattr(settings, "data_dir", fresh)
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33
    with sqlite3.connect(str(fresh / "bi.sqlite3")) as db:
        assert db.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 123
    db.close()
    hub_settings.save({"lingxing_openapi_appid": "", "lingxing_openapi_secret": ""})
    assert not warehouse.stores()


def test_reused_sid_cannot_reassign_a_previous_seller():
    from app.core import marketplaces
    configure()

    def save(seller_id):
        warehouse.save_stores([marketplaces.store_meta({"seller_id": seller_id, "country": "US", "sid": 1})],
                              snapshot=True)

    save("owner-A")
    warehouse.replace_day(1, DAY, "CNY", [{"asin": A, "amount": 33}])
    with pytest.raises(ValueError):
        save("owner-B")
    assert warehouse.stores()[1]["group_key"] == "main:owner-A"
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33


@pytest.mark.parametrize("extra", [{}, {"sid": 1, "country": "DE"}, {"sid": 2}, {"sid": 1}])
def test_inventory_must_match_all_stores_and_known_sites(monkeypatch, extra):
    from app.services import store_insights_service as store
    configure()
    gateway.init_db()

    async def reply(route, params, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US"}]}
        return {"data": [{"asin": A, "msku": "AA", "afn_fulfillable_quantity": 18,
                          **ZERO_INBOUND, "historical_days_of_supply": 3, **extra}]}

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    result = asyncio.run(store.inventory([1], force=True))
    if extra == {"sid": 1}:
        assert result["quality"] == "complete" and result["rows"][0]["restock"] == 342
    else:
        assert result["quality"] != "complete" and not result["rows"]
        assert data.latest_cached("fba_stock") is None
    with pytest.raises(ServiceError):
        asyncio.run(store.inventory([1, 2], force=True))


@pytest.mark.parametrize("case", ["nested", "account", "repeat", "merchant", "two_warehouses"])
def test_inventory_pages_preserve_warehouse_and_merchant_boundaries(monkeypatch, case):
    from app.services import store_insights_service as store
    configure()
    gateway.init_db()
    merchant = "A"
    calls = []

    async def reply(route, params, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US", "seller_id": merchant, "name": merchant}]}
        calls.append(merchant)
        record = {"asin": A, "sid": 1, "msku": "AA", "afn_fulfillable_quantity": 18 if merchant == "A" else 6,
                  **ZERO_INBOUND, "historical_days_of_supply": 3}
        if case == "nested":
            record.update(nested=[{"sid": 1, "country": "DE"}])
        elif case == "account":
            record.update(erp_account="not-main")
        elif case == "two_warehouses":
            record.update(warehouse_id=params["offset"] + 1)
        return {"data": [record], "total": 2 if case in ("repeat", "two_warehouses") else 1}

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    result = asyncio.run(store.inventory([1], force=True))
    if case == "merchant":
        merchant = "B"
        asyncio.run(data.fetch_dataset("sellers", force=True))
        second = asyncio.run(store.inventory([1]))
        assert calls == ["A", "B"]
        assert [(x["store"], x["fulfillable"]) for x in second["rows"]] == [("B", 6)]
    elif case == "two_warehouses":
        assert result["quality"] == "complete" and len(result["rows"]) == 2
    else:
        assert result["quality"] != "complete" and not result["summary"]["restock_skus"]
        assert len(result["rows"]) <= 1


@pytest.mark.parametrize("sample", [{}, {"afn_fulfillable_quantity": 55}, {"asin": "--", "amount": "bad"},
                                   {"sid": 1, "asin": A, "amount": 11, "seller_id": "B"},
                                   {"asins": [{"sid": 1, "asin": A, "seller_id": "B"}], "amount": 11}])
def test_reject_unconfirmed_day_or_seller(sample, monkeypatch):
    sample = {**sample, "currency_code": "CNY"}
    configure()
    warehouse.save_stores([{"sid": 1, "seller_id": "A", "country": "US"}])

    async def reply(*args, **kw):
        return {"data": {"list": [sample], "total": 1}}

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    with pytest.raises(ValueError):
        asyncio.run(source.fetch_store_day(1, DAY, "CNY"))
    sample = {"sid": 1, "seller_id": "A", "asin": A, "amount": 11}
    with pytest.raises(ValueError, match="币种"):
        asyncio.run(source.fetch_store_day(1, DAY, "CNY"))
    sample["currency_code"] = "CNY"
    assert asyncio.run(source.fetch_store_day(1, DAY, "CNY"))[0]["amount"] == 11


def test_site_conflict_caught_before_normalization(monkeypatch):
    configure()

    async def reply(*args, **kw):
        return {"rows": [{"sid": 1, "site": "DE", "country": "US"}]}

    monkeypatch.setattr(data, "fetch_dataset", reply)
    with pytest.raises(ValueError):
        asyncio.run(sync._store_list())
    assert not warehouse.stores()


@pytest.mark.parametrize("source_name", ["api", "web"])
def test_asin_detail_filters_marketplace_and_preserves_warehouses(monkeypatch, source_name):
    from app.routers import asin
    from app.services import store_insights_service as store
    from app.services.data_gateway import member, shop_reports

    configure()
    gateway.init_db()

    async def two(route, params, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US", "name": "A"}, {"sid": 2, "country": "DE", "name": "D"}]}
        if "sids" in params:
            sid = int(params["sids"][0])
            return {"data": [{"asin": A, "sid": sid, "totalSalesAmount": 9 if sid == 1 else 25,
                              "currency": "USD" if sid == 1 else "EUR", "grossProfit": 2, "totalAdsCost": 1}]}
        sid = int(params["sid"])
        i = params["offset"]
        return {"total": 2 if sid == 1 else 1, "data": [
            {"sid": sid, "asin": A, "msku": "AA", "warehouse_id": i + 1,
             **ZERO_INBOUND, "afn_fulfillable_quantity": (18 if not i else 6) if sid == 1 else 52}]}

    def snapshot(revision, kind):
        if kind == "fba":
            rows = [{"site": site, "available": qty, "inbound": 0, "warehouse": name, "asin": A, "msku": "AA"}
                    for site, qty, name in [("US", 18, "X"), ("US", 6, "Y"), ("DE", 52, "Z"), ("", 7, "?")]]
        else:
            rows = [{"site": site, "asin": A, "sales": qty, "profit": 2, "ads_cost": 1, "currency": unit}
                    for site, qty, unit in [("US", 9, "USD"), ("DE", 25, "EUR")]]
        return {"rows": rows, "fetched": 10}

    monkeypatch.setattr(gateway, "call_openapi_read", two)
    monkeypatch.setattr(member, "permission", lambda source: {"rev": "fixture"})
    monkeypatch.setattr(shop_reports, "snapshot", snapshot)
    monkeypatch.setattr(shop_reports, "check_grant", lambda revision: None)
    monkeypatch.setattr(asin, "_is_admin", lambda: True)
    for fn in ("_monitor", "_listing", "_analyses", "_audits"):
        monkeypatch.setattr(asin, fn, lambda *args: [])
    if source_name == "api":
        assert len(asyncio.run(store.inventory([1, 2], force=True))["rows"]) == 3
        assert len(asyncio.run(store.profit([1, 2], force=True))["rows"]) == 2

    def detail(site):
        result = asin.asin_detail(A, site, store_source=source_name)
        assert not result["errors"]
        return result["store"]

    us = detail("us")
    assert sorted(x["fulfillable"] for x in us["inventory"]) == [6, 18]
    assert len({x["store"] for x in us["inventory"]}) == 2
    assert [x["sales"] for x in us["profit"]] == [9]
    assert [x["fulfillable"] for x in detail("DE")["inventory"]] == [52]
    assert not detail("CA")["inventory"]
    assert sorted(x["sales"] for x in detail("")["profit"]) == [9, 25]
    if source_name == "api":
        configure("other-account")
        assert not detail("US")["inventory"]


@pytest.mark.parametrize("change", ["shrink", "remove", "empty", "fail", "repeat", "drift", "missing"])
def test_detail_uses_only_latest_contiguous_stock_pages(monkeypatch, change):
    from app.services import store_insights_service as store
    configure()
    gateway.init_db()
    refresh = False

    async def stock(route, params, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US"}, {"sid": 2, "country": "DE"}]}
        sid, offset = int(params["sid"]), params["offset"]
        total = 2 if sid == 1 else 1
        asin = A
        if refresh and sid == 1:
            if change == "empty":
                return {"total": 0, "data": []}
            if change in ("shrink", "remove"):
                total = 1
                if change == "remove":
                    asin = B
            elif offset and change == "fail":
                raise gateway.LingXingError("offline fixture")
            elif offset and change == "repeat":
                offset = 0
            elif offset and change == "drift":
                total = 3
        qty = (18 if not offset else 6) if sid == 1 else 52
        return {"total": total, "data": [{"sid": sid, "asin": asin, "msku": "AA", "warehouse_id": offset + 1,
                                         "afn_fulfillable_quantity": qty, **ZERO_INBOUND, "historical_days_of_supply": 3}]}

    monkeypatch.setattr(gateway, "call_openapi_read", stock)

    def detail():
        return store.cached_for_asin(A, "US")

    assert len(asyncio.run(store.inventory([1, 2], force=True))["rows"]) == 3
    assert sorted(r["fulfillable"] for r in detail()["inventory"]) == [6, 18]
    refresh = True
    if change == "missing":
        from contextlib import closing
        with closing(gateway.connect()) as db, db:
            db.execute("DELETE FROM lingxing_cache WHERE dataset='fba_stock' AND params_hash=?",
                       (data._params_hash("fba_stock", {"sid": "1", "offset": 1, "length": 50}),))
    else:
        asyncio.run(store.inventory([1, 2], force=True))
    result = detail()
    assert [x["fulfillable"] for x in store.cached_for_asin(A, "DE")["inventory"]] == [52]
    if change in ("empty", "remove"):
        assert not result["inventory"] and not result.get("stale")
    elif change == "shrink":
        assert [(x["fulfillable"], x["restock"]) for x in result["inventory"]] == [(18, 342)]
    else:
        assert [(x["fulfillable"], x["restock"]) for x in result["inventory"]] == [(18, None)]
        assert "不完整" in result["stale"]
    if change == "missing":
        from app.routers import asin
        monkeypatch.setattr(asin, "_is_admin", lambda: True)
        for fn in ("_monitor", "_listing", "_analyses", "_audits"):
            monkeypatch.setattr(asin, fn, lambda *args: [])
        response = asin.asin_detail(A, "US")
        assert response["errors"]["store"] == result["stale"]
        assert response["store"]["inventory"][0]["restock"] is None


@pytest.mark.parametrize("case", ["site", "nested", "header", "parent", "unknown", "missing", "seller",
                                  "explicit", "mixed", "cached", "no_roster"])
def test_all_store_profit_matches_authorized_roster(monkeypatch, case):
    from app.services import store_insights_service as store
    configure()
    gateway.init_db()
    sellers = [{"sid": 1, "country": "US", "name": "One", "seller_id": "A"},
               {"sid": 2, "country": "DE", "name": "Two", "seller_id": "D"}]
    good = {"sid": 1, "asin": A, "country": "US", "totalSalesAmount": 9}
    payload = {"data": [good, {"storeName": "Two", "country": "DE", "asin": A, "totalSalesAmount": 25}]}

    async def reply(route, params, **kwargs):
        return {"data": sellers} if route.endswith("seller/lists") else payload

    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    if case != "no_roster":
        asyncio.run(data.fetch_dataset("sellers", {}, force=True))
    valid = asyncio.run(data.fetch_dataset("asin_profit", {}, force=True))
    assert valid["rows"][0]["totalSalesAmount"] == 9
    assert [r["sales"] for r in store.cached_for_asin(A, "US")["profit"]] == [9]
    assert [r["sales"] for r in store.cached_for_asin(A, "DE")["profit"]] == [25]
    params = {}
    bad = {**good, "totalSalesAmount": 915}
    payload = {"data": [bad]}
    if case in ("site", "explicit", "cached", "no_roster"):
        bad["country"] = "DE"
        if case == "explicit":
            params["sids"] = [1]
    elif case == "nested":
        bad["children"] = [{"sid": 2}]
    elif case == "header":
        payload["country"] = "DE"
    elif case == "parent":
        payload["data"] = {"sid": 2, "list": [bad]}
    elif case == "unknown":
        bad["sid"] = 3
    elif case == "missing":
        bad.pop("sid")
    elif case == "seller":
        bad["seller_id"] = "D"
    elif case == "mixed":
        params["sids"] = [1, 3]
    if case == "cached":
        key = data._params_hash("asin_profit", valid["params"])
        data._cache_put("asin_profit", key, valid["params"], {"scope": data._cache_scope("asin_profit"),
                                                             "payload": payload})
        assert data.latest_cached("asin_profit") is None
        result = store.cached_for_asin(A, "US")
        assert not result["profit"] and result["stale"]
    else:
        with pytest.raises(ValueError):
            asyncio.run(data.fetch_dataset("asin_profit", params, force=True))
        assert [r["sales"] for r in store.cached_for_asin(A, "US")["profit"]] == [9]


@pytest.mark.parametrize("dataset,params", [("fba_stock", {}), ("fba_stock", {"sid": " "}),
                                          ("product_performance", {}), ("asin_profit", {"sids": []})])
def test_empty_explicit_store_scope_cannot_expand(monkeypatch, dataset, params):
    configure()
    gateway.init_db()

    async def unexpected(*args, **kwargs):
        pytest.fail("invalid store filter sent to provider")

    monkeypatch.setattr(gateway, "call_openapi_read", unexpected)
    with pytest.raises((ValueError, ServiceError)):
        asyncio.run(data.fetch_dataset(dataset, params))


@pytest.mark.parametrize("case", ["outside", "negative", "name"])
def test_profit_must_belong_to_original_account_before_merge(case, monkeypatch):
    from app.services import store_insights_service as store
    configure()
    accounts.upsert({"appid": "app-two", "secret": "local-two", "name": "extra"})
    gateway.init_db()
    refresh = False

    async def reply(route, params, *, acct, **kwargs):
        if route.endswith("seller/lists"):
            return {"data": [{"sid": 1, "country": "US" if acct.primary else "DE",
                              "name": "A" if acct.primary else "D"}]}
        item = {"sid": 1, "asin": A, "totalSalesAmount": 9 if acct.primary else 25}
        if refresh:
            if case == "outside" and acct.primary:
                item.update(sid=OTHER, totalSalesAmount=915)
            if case == "negative" and not acct.primary:
                item.update(sid=1 - accounts.SID_SPAN, totalSalesAmount=915)
            if case == "name" and acct.primary:
                item = {"asin": A, "storeName": "D", "totalSalesAmount": 915}
        return {"data": [item], "total": 1}

    monkeypatch.setattr(api, "call", reply)
    asyncio.run(data.fetch_dataset("asin_profit", {}, force=True))
    assert sorted(r["sales"] for r in store.cached_for_asin(A)["profit"]) == [9, 25]
    refresh = True
    try:
        result = asyncio.run(data.fetch_dataset("asin_profit", {}, force=True))
    except (ValueError, gateway.LingXingError):
        pass
    else:
        assert result.get("partial") and all(r["totalSalesAmount"] != 915 for r in result["rows"])
    assert [r["sales"] for r in store.cached_for_asin(A, "US")["profit"]] == [9]
    assert [r["sales"] for r in store.cached_for_asin(A, "DE")["profit"]] == [25]
