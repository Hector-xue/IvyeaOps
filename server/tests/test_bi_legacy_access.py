"""DAT-01. An unbound pre-upgrade file is evidence, not a session entitlement."""
from contextlib import closing
import asyncio
from datetime import date, timedelta
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.core import audit, hub_settings
from app.core.config import settings
from app.core.security import issue_session
from app.services import ivyea_ops_tools as ops
from app.services.bi import warehouse

DAY = (date.today() - timedelta(days=3)).isoformat()
LEGACY = "B0DEMO0041"


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(audit, "_db_path", lambda: tmp_path / "audit.sqlite3")
    audit.init_db()
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_appid": "first",
                       "lingxing_openapi_secret": "sample", "bi_currency": "CNY"})
    old = tmp_path / "bi.sqlite3"
    with closing(sqlite3.connect(old)) as db, db:
        for ddl in warehouse._SCHEMA:
            db.execute(ddl)
        db.execute("INSERT INTO bi_stores(sid,name,country) VALUES (41,'old-shop','US')")
        db.execute("INSERT INTO bi_asin_daily(day,sid,asin,currency,amount) VALUES (?,41,?,'CNY',480)", (DAY, LEGACY))
        db.execute("INSERT INTO bi_sync_days(sid,day,currency,status,rows) VALUES (41,?,'CNY','ok',1)", (DAY,))
    before = old.read_bytes()
    # Clear both credentials before any new warehouse is opened, as can happen on a restored machine.
    hub_settings.save({"lingxing_enabled": False, "lingxing_openapi_appid": "", "lingxing_openapi_secret": ""})
    assert not (tmp_path / "bi-scoped.sqlite3").exists()
    yield old
    assert old.read_bytes() == before
    with closing(sqlite3.connect(old.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT asin,amount FROM bi_asin_daily").fetchall() == [(LEGACY, 480)]


@pytest.fixture
def admin(legacy):
    from app.main import app

    with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session("admin", "admin")})) as client:
        yield client


@pytest.mark.parametrize("endpoint", ["status", "table", "overview", "export"])
def test_legacy_only_operational_reads_are_denied(admin, endpoint):
    response = admin.get("/api/bi/" + endpoint, params={"start": DAY, "end": DAY})
    assert response.status_code == 403, (response.status_code, LEGACY in response.text, "480" in response.text)
    assert "归属" in response.json()["detail"]
    assert all(value not in response.text for value in ("480", LEGACY, "old-shop"))


@pytest.mark.parametrize("name", ["bi_query", "bi_margin_diagnosis"])
def test_legacy_only_agents_do_not_receive_data(legacy, name):
    args = {"source": "api", "sids": "41", "start": DAY, "end": DAY}
    with closing(asyncio.new_event_loop()) as loop:
        reply = loop.run_until_complete(ops.call_tool(name, args, principal={"role": "admin", "id": "admin"}))
    assert not reply["ok"] and reply["status_code"] == 403 and "归属" in reply["detail"]
    assert "result" not in reply


def test_reconnected_warehouse_never_adopts_retired_seller(admin):
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_appid": "second",
                       "lingxing_openapi_secret": "sample"})
    warehouse.save_stores([{"sid": 41, "name": "current", "country": "DE"}])
    warehouse.replace_day(41, DAY, "CNY", [{"asin": LEGACY, "amount": 37}])
    params = {"start": DAY, "end": DAY, "sids": "41"}
    reply = admin.get("/api/bi/table", params=params)
    assert reply.status_code == 200 and [r["amount"] for r in reply.json()["rows"]] == [37]
    hub_settings.save({"lingxing_enabled": False})
    hidden = admin.get("/api/bi/table", params={"start": DAY, "end": DAY})
    assert hidden.status_code == 200 and hidden.json()["rows"] == []
    assert not admin.get("/api/bi/status").json()["stores"]


def test_automation_cannot_compute_sales_from_unverified_rows(admin):
    hub_settings.save({"bi_sync_enabled": True})
    report = admin.get("/api/automation/steps/bi_sync/live").json()["report"]
    assert report["verdict"] == "error" and "归属" in report["headline"], report["stats"]
    assert not report["stats"] and "480" not in str(report)


def test_failed_sync_does_not_enable_or_queue(admin, monkeypatch):
    from app.routers import bi
    monkeypatch.setattr(bi, "_bg", None)
    hub_settings.save({"bi_sync_enabled": False})
    response = admin.post("/api/bi/sync", json={"enable": True})
    assert response.status_code == 403 and "归属" in response.json()["detail"]
    assert (hub_settings.get("bi_sync_enabled"), bi._bg is None) == (False, True)


def test_automation_rechecks_scope_before_calculating(admin, monkeypatch):
    from app.services.bi import business_time, sync
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_appid": "second",
                       "lingxing_openapi_secret": "sample", "bi_sync_enabled": True})
    warehouse.save_stores([{"sid": 41, "country": "DE"}])
    warehouse.replace_day(41, DAY, "CNY", [{"asin": LEGACY, "amount": 37}])
    end = business_time.today([{"country": "DE"}])
    for i in range(1, 31):
        day = (end - timedelta(days=i)).isoformat()
        if day != DAY:
            warehouse.replace_day(41, day, "CNY", [])
    url = "/api/automation/steps/bi_sync/live"
    first = admin.get(url).json()["report"]
    assert first["verdict"] == "ok"
    assert {s["label"]: s["value"] for s in first["stats"]}["近 30 天销售额"] == "37"
    original = sync.status

    def revoke():
        st = original()
        hub_settings.save({"lingxing_enabled": False})
        return st

    monkeypatch.setattr(sync, "status", revoke)
    changed = admin.get(url).json()["report"]
    assert changed["verdict"] == "error" and changed["stats"] == []


def test_unverified_data_requires_explicit_offline_review(legacy):
    from app.core.errors import ServiceError
    from app.services.bi import query
    from app.services.data_gateway import store_scope

    for read in (warehouse.stores, lambda: query.totals(DAY, DAY, None)):
        with pytest.raises(ServiceError) as blocked:
            read()
        assert blocked.value.status_code == 403
    assert store_scope.preferred({"id": "qa"}) == "api"
    with warehouse.review_legacy():
        assert warehouse.stores()[41]["name"] == "old-shop"
        view = query.overview(DAY, DAY, [41])
        assert view["quality"] != "complete" and view["totals"]["amount"] == 480
        with pytest.raises(ServiceError) as blocked:
            with warehouse.read_snapshot():
                pytest.fail("operational query opened a legacy snapshot")
        assert blocked.value.status_code == 403
        with warehouse.connect() as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM main.bi_asin_daily")
    with pytest.raises(ServiceError) as blocked:
        warehouse.stores()
    assert blocked.value.status_code == 403


def test_automation_does_not_claim_one_day_covers_the_month(admin):
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_appid": "second",
                       "lingxing_openapi_secret": "sample", "bi_sync_enabled": True})
    warehouse.save_stores([{"sid": 41, "country": "DE"}])
    warehouse.replace_day(41, DAY, "CNY", [{"asin": LEGACY, "amount": 37}])
    report = admin.get("/api/automation/steps/bi_sync/live").json()["report"]
    assert report["verdict"] == "nodata" and "1/30" in report["headline"], report
    assert "近 30 天销售额" not in {s["label"] for s in report["stats"]}
    assert "480" not in str(report)


def test_automation_summary_cache_does_not_survive_scope_change(legacy, monkeypatch):
    from app.services import automation as auto
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_appid": "second",
                       "lingxing_openapi_secret": "sample", "bi_sync_enabled": True})
    warehouse.save_stores([{"sid": 41, "country": "DE"}])
    warehouse.replace_day(41, DAY, "CNY", [{"asin": LEGACY, "amount": 37}])
    monkeypatch.setattr(auto, "_cache", {"at": 0, "data": None, "who": ""})
    monkeypatch.setattr(auto, "STEPS", [s for s in auto.STEPS if s["id"] == "bi_sync"])
    monkeypatch.setattr(auto, "_context", lambda *args: {"cfg": hub_settings.load(), "state": {},
                                                         "admin": True, "conns": {}})
    monkeypatch.setattr(auto, "_custom_views", lambda ctx: [])
    monkeypatch.setattr(auto, "_header", lambda *args: {})
    initial = auto.overview("qa")
    assert initial["steps"][0]["last"]["verdict"] != "error"
    assert auto.overview("qa") is initial
    hub_settings.save({"lingxing_enabled": False})
    hidden = auto.overview("qa")
    assert hidden is not initial and hidden["steps"][0]["last"]["verdict"] == "error"
