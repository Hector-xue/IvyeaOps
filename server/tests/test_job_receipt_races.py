"""同一临时库上的延迟回执、过期租约、重复通知与启动恢复竞争。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.core import jobs
from app.core.config import settings
from app.services import schedules


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    jobs.init_db()
    events = []
    monkeypatch.setattr(jobs, "_TERMINAL_LISTENERS", [lambda event, *args: events.append(event)])
    return events


@pytest.mark.asyncio
@pytest.mark.parametrize("late", ["success", "failure"])
async def test_cancel_beats_late_result(isolated, late):
    def work(jid):
        assert jobs.cancel(jid)
        if late == "failure":
            raise OSError("late")
        return "late"

    jid = jobs.create("fixture")
    response = await jobs.run(jid, work)
    assert jobs.get(jid)["status"] == jobs.CANCELLED
    assert not response["ok"] and not isolated


@pytest.mark.parametrize("retriable,attempts", [(False, 3), (True, 1)])
def test_no_unapproved_lease_takeover(retriable, attempts):
    jid = jobs.create("fixture", retriable=retriable, max_attempts=attempts)
    assert jobs.claim(jid, lease_seconds=-1)
    assert not jobs.claim(jid)
    assert jobs.recover_orphans()["orphaned"] == 1
    jobs.finish(jid, result="late")
    assert jobs.get(jid)["status"] == jobs.ORPHANED


@pytest.mark.asyncio
async def test_new_attempt_not_overwritten(isolated):
    async def expire(jid):
        with jobs._connect() as db:
            db.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (jid,))
        assert jobs.claim(jid)
        return "old"

    jid = jobs.create("fixture", max_attempts=2)
    stale = await jobs.run(jid, expire)
    assert not stale["ok"] and jobs.get(jid)["status"] == jobs.RUNNING
    jobs.finish(jid, result="new")
    jobs.fail(jid, "duplicate")
    assert jobs.get(jid)["result"] == "new" and jobs.get(jid)["status"] == jobs.SUCCEEDED
    assert isolated == ["job.succeeded"]


def test_competing_receipts(isolated):
    jid = jobs.create("fixture")
    gate = Barrier(5)

    def work(num):
        gate.wait(timeout=10)
        return jobs.claim(jid)

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert sum(pool.map(work, range(5))) == 1
        list(pool.map(lambda i: jobs.finish(jid, result=i), range(5)))
    assert jobs.get(jid)["status"] == jobs.SUCCEEDED
    assert isolated == ["job.succeeded"]


def test_schedule_restart_beats_late_result():
    schedules.init_db()
    task = schedules.create_task(name="qa", cron="0 7 * * *", prompt="test", principal="qa", role="user")
    rid = schedules._start_run(task["id"], "manual")
    assert schedules.recover_interrupted() == 1
    before = schedules.get_run(rid)
    schedules._finish_run(rid, task["id"], status="done", output="late")
    assert schedules.get_run(rid) == before and before["status"] == "error"
    assert schedules.recover_interrupted() == 0


@pytest.mark.asyncio
async def test_stale_handler_cannot_renew_new_worker_lease():
    async def stale(jid):
        with jobs._connect() as db:
            db.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (jid,))
        assert jobs.claim(jid)
        before = jobs.get(jid)
        jobs.heartbeat(jid, lease_seconds=8000)
        jobs.progress(jid, 99, "old worker")
        assert jobs.get(jid) == before
        return "late"

    jid = jobs.create("fixture", max_attempts=2)
    out = await jobs.run(jid, stale)
    assert not out["ok"] and "error" not in out
    assert not jobs.get(jid)["progress"]


def test_requeue_survives_cancel_of_old_worker(tmp_path, monkeypatch):
    import asyncio
    import sqlite3

    monkeypatch.setattr(settings,"data_dir",tmp_path)
    jobs.init_db()
    jid=jobs.create("qa5",max_attempts=2)

    def work(job):
        with sqlite3.connect(tmp_path/"jobs.sqlite3") as conn:
            conn.execute("UPDATE jobs SET lease_until=0 WHERE id=?",(job,))
        assert jobs.recover_orphans()["requeued"]==1
        assert jobs.get(job)["status"]==jobs.QUEUED
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(jobs.run(jid,work))
    assert jobs.get(jid)["status"]==jobs.QUEUED
    assert asyncio.run(jobs.run(jid,lambda job:"ok"))["ok"]
    assert jobs.get(jid)["attempt"]==2




def test_queued_user_cancel_still_applies():
    jid = jobs.create("qa5")
    assert jobs.cancel(jid)
    assert jobs.get(jid)["status"] == jobs.CANCELLED
