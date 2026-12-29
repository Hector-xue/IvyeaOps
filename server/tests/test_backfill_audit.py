"""Synthetic, isolated batches and receipts. No provider access."""
import asyncio
from contextlib import closing
import json
import sqlite3
import time

import pytest

from app.core import audit, risk_audit, writer
from app.core.config import settings
from app.core.errors import ServiceError
from app.services.data_gateway import backfill, member, performance, products, state
from test_lingxing_backfill import C, immediate, login, start, status, web as web


def events(job):
    return [e for e in reversed(audit.query(module="lingxing")) if e["target"] == job["id"]]


def test_receipt_creation_and_claim_are_mandatory(web, monkeypatch):
    backfill.status("admin", "web")
    with monkeypatch.context() as blocked:
        def refuse(*args, **kwargs):
            raise sqlite3.IntegrityError("synthetic")
        blocked.setattr(risk_audit, "stage", refuse)
        with pytest.raises(sqlite3.IntegrityError):
            start(web)
        assert not backfill.status("admin", "web")["jobs"]

    job = start(web)
    with state.db(True) as c:
        c.execute("CREATE TRIGGER bad BEFORE INSERT ON risk_pending BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(sqlite3.IntegrityError):
        backfill._claim(time.time())
    assert status(web, job["id"])["jobs"][0]["status"] == "queued"


def test_projection_is_recoverable_and_idempotent(web, monkeypatch, tmp_path):
    audit.init_db()
    with monkeypatch.context() as offline:
        def down(*args):
            raise sqlite3.OperationalError("offline")
        offline.setattr(audit, "_connect", down)
        job = start(web)
        asyncio.run(backfill.tick())
        assert status(web, job["id"])["jobs"][0]["status"] == "done"
        # 既有五条任务回执和下载中心的两条报表回执分别保留在自己的事务库。
        with state.db() as c:
            assert c.execute("SELECT count(*) FROM risk_pending").fetchone()[0] == 5
        with closing(sqlite3.connect(settings.data_dir / "lingxing_reports.sqlite3")) as c:
            assert c.execute("SELECT outcome FROM risk_events JOIN risk_pending USING(id) "
                             "ORDER BY risk_pending.rowid").fetchall() == [("pending",), ("imported",)]
        assert risk_audit.pending() == 7
        with pytest.raises(RuntimeError, match="审计"):
            risk_audit.check_projection(settings.data_dir)

    assert risk_audit.retry_projection() == 0
    first = events(job)
    projected = audit.query(module="warehouse")
    assert [(r["action"], r["outcome"]) for r in reversed(projected)] == [
        ("report.progress", "pending"), ("report.progress", "imported")]
    assert [e["action"] for e in first] == ["backfill." + k for k in ("start", "claim", "execute", "import", "done")]
    assert json.loads(first[3]["detail"])["imported"] == 3
    assert web["revision"] not in str(first) and "demo-US" not in str(first)
    with state.db(True) as c:
        c.execute("INSERT INTO risk_pending SELECT id FROM risk_events")
    assert risk_audit.retry_projection() == 0
    assert events(job) == first
    assert audit.query(module="warehouse") == projected
    risk_audit.check_projection(settings.data_dir)
    sealed = tmp_path / "prior"
    sealed.mkdir()
    with state.db() as c, closing(sqlite3.connect(sealed / "members.sqlite3")) as copy:
        c.backup(copy)
    with state.db(True) as c:
        c.execute("DELETE FROM risk_events WHERE action='backfill.done'")
    with pytest.raises(RuntimeError, match="已封存业务审计"):
        writer.check_history_progress(sealed, settings.data_dir)


def test_partial_snapshot_never_completes_mixed_job(web, monkeypatch):
    async def first_page(*args):
        return {"imported": 12, "skipped": 1}
    monkeypatch.setattr(products, "sync", first_page)
    job = start(web, kinds=["performance", "listing"])
    for _ in range(2):
        asyncio.run(backfill.tick())
    info = status(web, job["id"])
    summary = info["jobs"][0]
    assert (summary["status"], summary["done"], summary["rows"]) == ("partial", 3, 15)
    assert info["coverage"][0]["verified"] == 3
    assert events(job)[-1]["action"] == "backfill.partial"
    backfill.change("admin", **web, action="resume", id=job["id"])
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "partial"
    assert len(performance.snapshot(web["revision"], "USD")) == 3
    assert sum(e["action"] == "backfill.import" for e in events(job)) == 3


def test_actions_recovery_and_authorization_receipts(web):
    job = start(web)
    options = dict(web, id=job["id"])
    backfill.change("admin", **options, action="pause")
    backfill.change("admin", **options, action="resume")
    with state.db(True) as c:
        c.execute("UPDATE lx_backfills SET updated=?", (backfill._BOOT - 10,))
    asyncio.run(backfill.tick())
    backfill.change("admin", **options, action="resume")
    assert login(web["revision"]) == web["revision"]
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "login"
    backfill.change("admin", **options, action="cancel")
    actions = ("start", "pause", "resume", "restart", "resume", "claim", "authorization", "cancel")
    assert [e["action"] for e in events(job)] == ["backfill." + k for k in actions]


def test_retries_keep_only_failure_metadata(web, monkeypatch):
    async def fail(*args, **kwargs):
        raise ServiceError(503, "private-error")
    monkeypatch.setattr(member, "listing_page", fail)
    job = start(web, start=C)
    for _ in range(3):
        immediate()
        asyncio.run(backfill.tick())
    receipts = events(job)
    assert "private-error" not in str(receipts)
    assert [e["action"] for e in receipts].count("backfill.retry") == 2
    assert [e["action"] for e in receipts[-2:]] == ["backfill.failed", "backfill.partial"]


def test_missing_local_receipt_after_write_is_not_a_provider_failure(web, monkeypatch):
    job = start(web)
    original = risk_audit.stage

    def refuse(conn, module, action, *args, **kwargs):
        if action == "backfill.import":
            raise sqlite3.IntegrityError("synthetic")
        return original(conn, module, action, *args, **kwargs)

    monkeypatch.setattr(risk_audit, "stage", refuse)
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(backfill.tick())
    assert len(performance.snapshot(web["revision"], "USD")) == 3
    assert status(web, job["id"])["jobs"][0]["status"] == "running"
    assert events(job)[-1]["action"] == "backfill.execute"


def test_late_commit_after_cancel_requires_review(web, monkeypatch):
    job = start(web)
    reader = backfill._read

    async def cancel_after_save(claim):
        result = await reader(claim)
        backfill.change("admin", **web, id=job["id"], action="cancel")
        return result

    monkeypatch.setattr(backfill, "_read", cancel_after_save)
    asyncio.run(backfill.tick())
    assert status(web, job["id"])["jobs"][0]["status"] == "cancelled"
    assert len(performance.snapshot(web["revision"], "USD")) == 3
    late = events(job)[-1]
    assert late["action"] == "backfill.late" and late["outcome"] == "review"
    assert json.loads(late["detail"])["imported"] == 3


def test_cold_admission_and_v11_upgrade(web):
    with state.db(True) as db:
        db.execute("DROP TABLE web_history_grant")
        db.execute("PRAGMA user_version=11")
    risk_audit.check_projection(settings.data_dir)
    job = start(web)
    with state.db() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 12
        assert db.execute("SELECT rev FROM permissions").fetchone()[0] == web["revision"]
    with pytest.raises(RuntimeError, match="回补"):
        writer.check_cold_members(settings.data_dir)
    backfill.change("admin", **web, action="pause", id=job["id"])
    member.configure(performance.LX, enabled=False, node="", cap=None, approved=False, actor="admin")
    writer.check_cold_members(settings.data_dir)


def test_paged_api_retains_counts_on_short_result_then_retries(web, monkeypatch):
    from app.services import lingxing_service
    from app.services.bi import sync, warehouse as bi
    from app.services.data_gateway import backfill_reports

    monkeypatch.setattr(sync.ownership, "identities", lambda: {0: "test-scope"})
    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    stores = [{"sid": 1, "country": "US"}]
    bi.save_stores(stores)
    api = {"source": "api", "revision": bi.scope_id()}
    kind = "sp_campaign_report"
    monkeypatch.setattr(backfill_reports, "_PAGE", 1)
    monkeypatch.setattr(backfill_reports.data, "latest_cached", lambda key: {"rows": stores})
    short = True

    async def roster():
        return stores

    async def page(route, params, **kwargs):
        n = params["offset"]
        item = {"campaign_id": n+1, "sid": 1, "currency": "USD", "report_date": C, "cost": n+3,
                "sales": 11, "clicks": 2, "impressions": 200, "orders": 1}
        return {"data": {"total": 2, "list": [] if short and n else [item]}}

    monkeypatch.setattr(sync, "_store_list", roster)
    monkeypatch.setattr(lingxing_service, "call_openapi_read", page)
    job = start(api, start=C, kinds=[kind], sids=[1])
    asyncio.run(backfill.tick())
    failed = json.loads(events(job)[-1]["detail"])
    assert (failed["requested_pages"], failed["completed_pages"]) == (2, 1)
    with pytest.raises(ServiceError):
        backfill_reports.read(api["revision"], kind, 1, C, 0)
    short = False
    immediate()
    asyncio.run(backfill.tick())
    snapshot = status(api, job["id"])
    assert snapshot["jobs"][0]["status"] == "done"
    meta = json.loads(snapshot["intervals"][0]["evidence"])
    assert (meta["requested_pages"], meta["completed_pages"], len(meta["page_sha256"])) == (2, 2, 2)
    assert meta["total"] == 2 and meta["currency"] == "USD"


def test_future_member_version_is_read_only_for_old_writer(web):
    start(web)
    with state.db(True) as db:
        db.execute("INSERT INTO risk_pending SELECT id FROM risk_events")
        db.execute("PRAGMA user_version=13")
    assert risk_audit.retry_projection() is None
    assert risk_audit.pending() is None
    with closing(sqlite3.connect(state.path())) as db:
        assert db.execute("SELECT count(*) FROM risk_pending").fetchone()[0] == 1
    with pytest.raises(RuntimeError, match="会员库版本"):
        start(web)
    with pytest.raises(RuntimeError, match="会员库版本"):
        writer.check_cold_members(settings.data_dir)


def test_owner_can_cancel_after_permission_alert_without_restoring_access(web):
    job = start(web)
    target = dict(web, id=job["id"])
    backfill.change("admin", **target, action="pause")
    cfg = member.permission(performance.LX)
    claim = member._reserve(performance.LX, cfg, time.time())
    assert member._end(performance.LX, cfg, claim, "店铺授权异常提醒", revoke=False, pause=True)
    before = member.shop_status()
    assert before["grant_state"] == "paused" and not before["history_only"]
    with pytest.raises(ServiceError) as blocked:
        status(web, job["id"])
    assert blocked.value.status_code == 403
    for user, args in (("other", target), ("admin", dict(target, revision="wrong")),
                       ("admin", dict(target, source="api"))):
        with pytest.raises(ServiceError):
            backfill.change(user, **args, action="cancel")
    with pytest.raises(ServiceError):
        backfill.change("admin", **target, action="resume")
    assert backfill.change("admin", **target, action="cancel") == {"id": job["id"], "status": "cancelled"}
    with pytest.raises(ServiceError):
        backfill.change("admin", **target, action="cancel")
    with pytest.raises(ServiceError):
        status(web, job["id"])
    after = member.shop_status()
    assert (after["grant_state"], after["history_only"], after["changed"]) == ("paused", False, before["changed"])
    assert [x["action"] for x in events(job)] == ["backfill.start", "backfill.pause", "backfill.cancel"]
    assert risk_audit.pending() == 0
    with state.db() as c:
        row = c.execute("SELECT status,lease,until_ts FROM lx_backfills WHERE id=?", (job["id"],)).fetchone()
        assert tuple(row) == ("cancelled", "", 0)
    assert not backfill._claim(time.time())


def test_cancel_in_quarantine_or_without_receipt_keeps_job(web, monkeypatch):
    job = start(web)
    target = dict(web, id=job["id"], action="cancel")
    marker = settings.data_dir / ".restore-quarantine"
    marker.touch()
    with pytest.raises(ServiceError):
        backfill.change("admin", **target)
    marker.unlink()
    with monkeypatch.context() as blocked:
        def reject(*args, **kwargs):
            raise sqlite3.IntegrityError("no receipt")
        blocked.setattr(risk_audit, "stage", reject)
        with pytest.raises(sqlite3.IntegrityError):
            backfill.change("admin", **target)
    assert status(web, job["id"])["jobs"][0]["status"] == "queued"
    assert backfill.change("admin", **target)["jobs"][0]["status"] == "cancelled"
