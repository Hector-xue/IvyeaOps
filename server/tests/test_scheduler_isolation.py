"""The scheduler never writes backup packages. Manual export remains available."""
import asyncio
from datetime import datetime

import pytest

from app.core import backup, jobs
from app.core.config import settings
from app.services import schedules


@pytest.fixture
def at_three(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 12, 3, 15, tzinfo=tz)

    root = tmp_path / "synthetic"
    root.mkdir()
    monkeypatch.setattr(settings, "data_dir", root)
    monkeypatch.setattr(schedules, "datetime", Clock)
    monkeypatch.setattr(schedules, "_LAST_RECONCILIATION_DAY", "")
    monkeypatch.setattr(schedules, "_main_loop", None)
    assert jobs._db_path().parent == root
    return root


def test_skip_startup_never_ticks_backup_or_schedules(at_three, monkeypatch):
    from app.main import app, lifespan
    monkeypatch.setenv("IVYEA_OPS_SKIP_STARTUP_TASKS", "1")
    invoked = []

    async def once():
        invoked.append(asyncio.current_task())
        await schedules._daily_reconciliation_tick()

    monkeypatch.setattr(schedules, "scheduler_loop", once)

    async def check():
        async with lifespan(app):
            await asyncio.sleep(0)
            if invoked:
                await asyncio.wait_for(invoked[0], timeout=30)

    asyncio.run(check())
    evidence = {
        "started": len(invoked),
        "archives": len(list((at_three / "backups").glob("*.zip"))),
        "scoped": (at_three / "bi-scoped.sqlite3").exists(),
    }
    assert evidence == {"started": 0, "archives": 0, "scoped": False}
    assert schedules._LAST_RECONCILIATION_DAY == ""


def test_three_am_no_zip_or_rotation(at_three, monkeypatch):
    from app.services import data_health

    jobs.init_db()
    directory = at_three / "backups"
    directory.mkdir()
    old = directory / "ivyea-ops-backup-20261120-030000-000000.zip"
    old.write_bytes(b"existing")
    calls = []
    def check():
        calls.append("check")
        return {"api": {"check": "一致"}}
    monkeypatch.setattr(data_health, "daily_reconciliation", check)
    monkeypatch.setattr(backup, "create", lambda **kw: calls.append("backup"))
    monkeypatch.setattr(backup, "prune", lambda **kw: calls.append("prune"))
    monkeypatch.setattr(schedules, "_budget_paused", lambda: False)

    def end_tick():
        calls.append("schedule")
        raise asyncio.CancelledError
    monkeypatch.setattr(schedules, "due_tasks", end_tick)
    for _ in range(2):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(schedules.scheduler_loop())
    assert "backup" not in calls and "prune" not in calls
    assert calls == ["check", "schedule", "schedule"]
    assert list(directory.iterdir()) == [old] and old.read_bytes() == b"existing"
    assert not jobs.list_jobs(kind="backup.daily")
    schedules._LAST_RECONCILIATION_DAY = ""  # Same-hour restart.
    asyncio.run(schedules._daily_reconciliation_tick())
    assert calls.count("check") == 1
    job, = jobs.list_jobs(kind="data.reconciliation.daily")
    assert job["status"] == jobs.SUCCEEDED and job["result"]["reconciliation"] == {"api": {"check": "一致"}}


def test_current_day_legacy_check_is_reused(at_three, monkeypatch):
    from app.services import data_health

    jobs.init_db()
    jid = jobs.create("backup.daily", {"date": "2026-01-12"})
    asyncio.run(jobs.run(jid, lambda _: {"reconciliation": {"api": {"check": "一致"}}}))
    monkeypatch.setattr(data_health, "daily_reconciliation", lambda: pytest.fail("duplicate"))
    asyncio.run(schedules._daily_reconciliation_tick())
    assert not jobs.list_jobs(kind="data.reconciliation.daily")
    assert not (at_three / "backups").exists()


def test_legacy_zip_with_failed_check_does_not_skip_reconciliation(at_three, monkeypatch):
    from app.services import data_health

    jobs.init_db()
    jid = jobs.create("backup.daily", {"date": "2026-01-12"})
    asyncio.run(jobs.run(jid, lambda _: {"reconciliation": {"error": "未能执行经营数据核对"}}))
    monkeypatch.setattr(data_health, "daily_reconciliation", lambda: {"api": {"check": "一致"}})
    asyncio.run(schedules._daily_reconciliation_tick())
    job, = jobs.list_jobs(kind="data.reconciliation.daily")
    assert job["status"] == jobs.SUCCEEDED and "api" in job["result"]["reconciliation"]
    assert not (at_three / "backups").exists()


def test_explicit_export_still_works(at_three):
    jobs.init_db()
    package = backup.create()
    assert backup.inspect(package)["ok"]
    assert list((at_three / "backups").glob("*.zip")) == [package]
