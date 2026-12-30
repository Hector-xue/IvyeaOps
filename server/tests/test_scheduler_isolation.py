"""A quiescent QA or recovery startup must leave daily work stopped, even at 03:00."""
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
    monkeypatch.setattr(schedules, "_LAST_BACKUP_DAY", "")
    monkeypatch.setattr(schedules, "_main_loop", None)
    assert jobs._db_path().parent == root
    return root


def test_skip_startup_never_ticks_backup_or_schedules(at_three, monkeypatch):
    from app.main import app, lifespan
    monkeypatch.setenv("IVYEA_OPS_SKIP_STARTUP_TASKS", "1")
    invoked = []

    async def once():
        invoked.append(asyncio.current_task())
        await schedules._daily_backup_tick()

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
    assert schedules._LAST_BACKUP_DAY == ""


def test_explicit_daily_tick_still_backs_up_once(at_three):
    jobs.init_db()
    asyncio.run(schedules._daily_backup_tick())
    asyncio.run(schedules._daily_backup_tick())
    assert schedules._LAST_BACKUP_DAY == "2026-01-12"
    package, = (at_three / "backups").glob("*.zip")
    assert backup.inspect(package)["ok"]
    schedules._LAST_BACKUP_DAY = ""  # A fresh process at 03:15 uses the persisted result.
    asyncio.run(schedules._daily_backup_tick())
    assert list((at_three / "backups").glob("*.zip")) == [package]
    assert len(jobs.list_jobs(kind="backup.daily")) == 1
