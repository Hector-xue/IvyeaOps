"""回补只接临时账号、合成报表和模拟只读调用。"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import lingxing_service, warehouse
from app.services.bi import sync, warehouse as bi
from app.services.data_gateway import backfill, backfill_reports, member, performance, state

A, B, C = "2024-02-28", "2024-02-29", "2024-03-01"


def login(prev=""):
    cookies = [{"domain": "erp.lingxing.com", "name": k, "value": str(i)}
               for i, k in enumerate(("uid", "company_id"), 1)]
    return member.connect_browser(performance.LX, json.dumps({"storage": {"cookies": cookies}}),
                                  actor="admin", cap=None, on_demand=False, previous=prev)


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)

    async def read(grant, *args, **kwargs):
        return [point(A, 10), point(B, 0), point(C, 15)]
    monkeypatch.setattr(member, "listing_page", read)
    return {"source": "web", "revision": login()}


def point(day, amount):
    return {"day": day, "amount": amount, "shop": "demo-US", "country": "US", "asin": "TEST"}


def start(web, **args):
    return backfill.change("admin", **web, action="start",
                           **{"start": A, "end": C, "kinds": ["performance"], **args})["jobs"][0]


def status(web, id):
    return backfill.status("admin", web["source"], id)


def immediate():
    with state.db(True) as c:
        c.execute("UPDATE lx_intervals SET due=0")


def test_pause_restart_cancel_and_no_double_count(web):
    job = start(web)
    assert job["total"] == 3
    with pytest.raises(ServiceError):
        start(web)
    params = dict(**web, id=job["id"])
    backfill.change("admin", **params, action="pause")
    assert not backfill._claim(time.time())
    backfill.change("admin", **params, action="resume")
    claim = backfill._claim(time.time())
    assert not backfill._claim(time.time())
    with state.db(True) as c:
        c.execute("UPDATE lx_backfills SET until_ts=0")
    asyncio.run(backfill.tick())
    backfill._finish(claim, None, reason="late")
    result = status(web, job["id"])
    assert [(r["start"], r["rows"]) for r in result["intervals"]] == [(C, 1), (B, 1), (A, 1)]
    assert result["jobs"][0]["rows"] == 3 and result["jobs"][0]["status"] == "done"
    assert result["coverage"] == [{"kind": "performance", "requested": 3, "verified": 3, "failed": 0}]
    assert sum(r[0][0]["amount"] for r in performance.snapshot(web["revision"], "USD").values()) == 25
    assert start(web)["skipped"] == 3
    another = start(web, start="2024-02-27")
    assert another["skipped"] == 3 and another["total"] == 4
    backfill.change("admin", **web, id=another["id"], action="cancel")
    assert not backfill._claim(time.time())
    with pytest.raises(ServiceError):
        backfill.change("admin", **web, id=another["id"], action="resume")


def test_expired_resume_and_no_other_account(web):
    job = start(web)
    cfg = member.permission(performance.LX)
    claim = member._reserve(performance.LX, cfg, time.time())
    member._end(performance.LX, cfg, claim, "过期", revoke=False, pause=True, expired=True)
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "login"
    with pytest.raises(ServiceError):
        backfill.change("admin", **web, action="resume", id=job["id"])
    assert login(web["revision"]) == web["revision"]
    with pytest.raises(ServiceError):
        backfill.change("other", **web, action="resume", id=job["id"])
    assert backfill.status("other", "web")["jobs"] == []
    backfill.change("admin", **web, action="resume", id=job["id"])
    with state.db(True) as c:
        c.execute("UPDATE permissions SET next=0")
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "done"
    member.configure(performance.LX, enabled=False, node="", cap=None, approved=False, actor="admin")
    with pytest.raises(ServiceError):
        status(web, job["id"])


def test_retries_and_failure_dates(web, monkeypatch):
    async def fail(*args, **kwargs):
        raise ServiceError(503, "sensitive example")
    monkeypatch.setattr(member, "listing_page", fail)
    job = start(web, start=C)
    for n in range(3):
        immediate()
        asyncio.run(backfill.tick())
        result = status(web, job["id"])
        assert "sensitive" not in str(result)
        assert result["intervals"][0]["attempts"] == n + 1
        if n < 2:
            assert result["jobs"][0]["retry_at"] > time.time()+50
            assert not backfill._claim(time.time())
    assert result["jobs"][0]["status"] == "partial"
    assert result["intervals"][0]["status"] == "failed" and result["intervals"][0]["start"] == C


def test_empty_day_in_verified_batch_preserves_entire_previous_batch(web):
    rev = web["revision"]
    performance.save(rev, "USD", A, B, [point(A, 20), point(B, 34)], verified_export=True)
    old = performance.snapshot(rev, "USD")
    with pytest.raises(ServiceError):
        performance.save(rev, "USD", A, B, [point(A, 88)], verified_export=True)
    assert performance.snapshot(rev, "USD") == old
    bi.save_stores([{"sid": 1, "country": "US"}])
    bi.replace_day(1, B, "USD", [point(B, 25)])
    with pytest.raises(ValueError):
        bi.replace_day(1, B, "USD", [], scopes={0: "offline"})
    assert bi.sync_states([1], [B])[(1, B)]["rows"] == 1


def test_timeout_during_roster_does_not_revoke(web, monkeypatch):
    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))
    bi.save_stores([{"sid": 1, "country": "US"}])
    async def fail():
        raise lingxing_service.LingXingError("HTTP 503")
    monkeypatch.setattr(sync, "_store_list", fail)
    assert asyncio.run(sync.sync_once())["skipped"] == "store_list_failed"
    assert 1 in bi.stores()


def test_interval_paging_and_bad_requests(web):
    with pytest.raises(ServiceError):
        start(web, start="2023-12-31", end="2024-12-31")
    for changes in ({"sids": [1]}, {"kinds": ["unknown"]}, {"end": "2024-02-30"}):
        with pytest.raises(ServiceError):
            start(web, **changes)
    job = start(web, start="2024-01-01", end="2024-12-31")
    assert job["total"] == 366 and status(web, job["id"])["more"]
    last = backfill.status("admin", "web", job["id"], offset=350)
    assert len(last["intervals"]) == 16 and not last["more"]


def test_api_report_requires_complete_pages_and_unchanged_currency(web, monkeypatch):
    bi.save_stores([{"sid": 1, "country": "US"}])
    rev = bi.scope_id()
    kind = "sp_campaign_report"
    job = {"revision": rev, "kind": kind, "sid": 1, "first": B}
    monkeypatch.setattr(backfill_reports, "_PAGE", 1)
    monkeypatch.setattr(backfill_reports.data, "latest_cached", lambda key: {"rows": [{"sid": 1, "country": "US"}]})
    fault = ""
    async def api(route, params, **kwargs):
        n = params["offset"]
        item = {"campaign_id": n+1, "sid": 1, "currency": "USD", "report_date": B, "cost": n+3,
                    "sales": 11, "clicks": 2, "impressions": 200, "orders": 1}
        if n and fault == "wrong":
            item["currency"] = "CAD"
        if n and fault == "duplicate":
            item["campaign_id"] = 1
        if n and fault == "missing":
            item.pop("currency")
        if n and fault == "unbound":
            del item["sid"]
        if n and fault == "key":
            item["campaign_id"] = [2]
        page = {"total": 2, "list": [] if n and fault == "short" else [item]}
        if n and fault == "offset":
            page["offset"] = 0
        if n and fault == "ambiguous":
            page["rows"] = []
        if n and fault == "period":
            page["start_date"] = A
        return {"data": page, "success": not (n and fault == "unconfirmed")}
    monkeypatch.setattr(lingxing_service, "call_openapi_read", api)

    def run():
        return asyncio.run(backfill_reports.collect(job, lambda: None))

    assert run()["pages"] == 2
    assert run()["imported"] == 2
    good = backfill_reports.read(rev, kind, 1, B, 0)
    assert sum(r["cost"] for r in good["rows"]) == 7
    for fault in ("wrong", "short", "duplicate", "missing", "unbound", "key",
                  "offset", "ambiguous", "period", "unconfirmed"):
        with pytest.raises(ValueError):
            run()
        assert backfill_reports.read(rev, kind, 1, B, 0) == good
    bi.save_stores([], snapshot=True)
    with pytest.raises(ServiceError):
        backfill_reports.read(rev, kind, 1, B, 0)



def test_api_days_respect_store_scope_and_pause_during_paging(web, monkeypatch):
    monkeypatch.setattr(sync.ownership, "identities", lambda: {0: "test-scope"})
    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    stores = [{"sid": i, "country": "US"} for i in (1, 2)]
    bi.save_stores(stores)
    api = {"source": "api", "revision": bi.scope_id()}

    async def roster():
        return stores

    calls = []

    async def fetch(route, params, **kwargs):
        calls.append(params)
        assert params["sid"] == "1"
        item = {"sid": 1, "asin": "B0DEMO0012", "amount": 35, "currency": "USD"}
        if len(calls) == 1:
            backfill.change("admin", action="pause", id=job["id"], **api)
            return {"data": {"total": 2, "list": [item]}}
        return {"data": {"total": 1, "list": [item]}}

    monkeypatch.setattr(sync, "_store_list", roster)
    monkeypatch.setattr(lingxing_service, "call_openapi_read", fetch)
    with pytest.raises(ServiceError):
        start(api, sids=[1, 3])
    job = start(api, sids=[1], start=C)
    asyncio.run(backfill.tick())
    assert status(api, job["id"])["jobs"][0]["status"] == "paused"
    assert not bi.sync_states([1], [C]) and len(calls) == 1
    backfill.change("admin", action="resume", id=job["id"], **api)
    asyncio.run(backfill.tick())
    assert status(api, job["id"])["jobs"][0]["status"] == "done"
    assert bi.sync_states([1], [C])[(1, C)]["rows"] == 1
    assert start(api, sids=[1], start=C)["skipped"] == 1
    assert not bi.sync_states([2], [C])
    bi.save_stores([stores[1]], snapshot=True)
    with pytest.raises(ServiceError):
        status(api, job["id"])


def test_no_automatic_takeover_after_restart_or_restore(web):
    job = start(web)
    with state.db(True) as c:
        c.execute("UPDATE lx_backfills SET updated=?", (backfill._BOOT - 10,))
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "paused"
    (settings.data_dir / ".restore-quarantine").touch()
    with pytest.raises(ServiceError):
        backfill.change("admin", **web, action="resume", id=job["id"])


def test_same_account_reconnect_stops_stale_run(web):
    job = start(web)
    assert login(web["revision"]) == web["revision"]
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "login"
    assert not performance.snapshot(web["revision"], "USD")


def test_api_rejects_invalid_arguments():
    # Body format must not allow an implicit wildcard or bool masquerading as an id.
    from pydantic import ValidationError
    from app.routers.data_sources import BackfillCommand

    for invalid in ({"sids": [True]}, {"sids": ["1"]}, {"overlap": 91}, {"override": True}):
        with pytest.raises(ValidationError):
            BackfillCommand(source="api", action="start", revision="demo", **invalid)
