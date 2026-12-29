"""合成文件和本地账本，不连接供应商、真实用户或外部服务。"""
import asyncio
from contextlib import closing
from io import BytesIO
from pathlib import Path
import runpy
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from app.core import audit, risk_audit, writer
from app.core.config import settings
from app.services.data_gateway import performance, report_jobs, report_ledger
from test_report_jobs import CSV, rev as rev


def upload(rev):
    return report_jobs.upload("admin", rev, SimpleNamespace(filename="private.csv", file=BytesIO(CSV)))


def commit(rev, job):
    return asyncio.run(report_jobs.command(job["id"], "admin", rev, "commit", job["preview"]["proof"]))


def test_manual_import_requires_durable_intent_before_warehouse_write(rev, monkeypatch):
    job = upload(rev)
    assert job["status"] == "ready"
    with monkeypatch.context() as blocked:
        def refuse(*args, **kwargs):
            raise sqlite3.IntegrityError("synthetic")
        blocked.setattr(risk_audit, "stage", refuse)
        with pytest.raises(sqlite3.IntegrityError):
            commit(rev, job)
    assert not performance.snapshot(rev, "USD")
    assert report_ledger._get(rev, job["id"])["attempts"] == job["attempts"]
    assert report_jobs.original(job["id"])[0] == CSV
    assert commit(rev, job)["status"] == "imported"


def test_report_retry_projects_only_receipts_and_never_replays_import(rev, monkeypatch):
    audit.init_db()
    with monkeypatch.context() as blocked:
        def offline():
            raise sqlite3.OperationalError("synthetic")
        blocked.setattr(audit, "_connect", offline)
        job = upload(rev)
        assert commit(rev, job)["imported"] == 1
        assert risk_audit.pending() > 0
        with pytest.raises(RuntimeError, match="审计"):
            risk_audit.check_projection(settings.data_dir)
    assert risk_audit.retry_projection() == 0
    rows = audit.query(module="warehouse")
    assert [(r["target"], r["outcome"]) for r in rows if r["action"] == "report.commit"] == [
        (job["id"], "imported")]
    assert all(x not in str(rows) for x in ("private.csv", "示例-US", "B0TEST0001", rev, job["preview"]["proof"]))
    with report_ledger._db() as db:
        db.execute("INSERT INTO risk_pending SELECT id FROM risk_events")
    assert risk_audit.retry_projection() == 0 and audit.query(module="warehouse") == rows
    risk_audit.check_projection(settings.data_dir)


def test_reseal_requires_previous_original_and_idle_report_writer(rev, tmp_path):
    job = upload(rev)
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    path = settings.data_dir / "lingxing_reports.sqlite3"
    shutil.copyfile(path, sealed / path.name)
    writer.check_history_progress(sealed, settings.data_dir)
    with report_ledger.lease(rev), pytest.raises(RuntimeError, match="报表"):
        writer.check_history_progress(sealed, settings.data_dir)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM originals WHERE rev=? AND sha=?", (rev, job["sha256"]))
    with pytest.raises(RuntimeError, match="原件"):
        writer.check_history_progress(sealed, settings.data_dir)


def test_cold_progress_includes_every_receipt_database():
    script = Path(__file__).resolve().parents[2] / "scripts/stage_upgrade.py"
    selected = runpy.run_path(str(script))["AUDIT_FILES"]
    assert set(selected) == {"audit.sqlite3", *risk_audit.RECEIPT_DATABASES}
    assert {"members.sqlite3", "lingxing_reports.sqlite3"} <= set(selected)


@pytest.mark.parametrize("filename", [*risk_audit.RECEIPT_DATABASES, "audit.sqlite3"])
def test_future_schema_blocks_projection_without_acknowledging_pending(rev, filename):
    upload(rev)
    with report_ledger._db() as db:
        db.execute("INSERT INTO risk_pending SELECT id FROM risk_events")
    with closing(sqlite3.connect(settings.data_dir / filename)) as db:
        db.execute("PRAGMA user_version=98")
    assert risk_audit.pending() is None
    assert risk_audit.retry_projection() is None
    with pytest.raises(RuntimeError, match="版本"):
        risk_audit.check_projection(settings.data_dir)
    with closing(sqlite3.connect(settings.data_dir / "lingxing_reports.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM risk_pending").fetchone()[0] > 0


@pytest.mark.parametrize("change", [
    "DELETE FROM reports",
    "UPDATE reports SET rev='another'",
    "UPDATE reports SET id='another'",
    "UPDATE reports SET body=replace(body, 'imported', 'failed')",
])
def test_reseal_checks_catalogue_against_original_and_previous_receipt(rev, tmp_path, change):
    uploaded = upload(rev)
    assert commit(rev, uploaded)["status"] == "imported"
    sealed = tmp_path / "before"
    sealed.mkdir()
    path = settings.data_dir / "lingxing_reports.sqlite3"
    shutil.copyfile(path, sealed / path.name)
    writer.check_history_progress(sealed, settings.data_dir)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(change)
    with pytest.raises(RuntimeError, match="报表"):
        writer.check_history_progress(sealed, settings.data_dir)
