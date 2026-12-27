"""Synthetic local grants. No browser, external service or real account."""
import asyncio
import json
import sqlite3
import threading
import time

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import member, performance, routing, shop_reports, state
from app.services.warehouse import store


LX = routing.LX
DAY = "2026-01-04"


def connect(prev=""):
    cookies = [{"domain": "erp.lingxing.com", "name": name, "value": str(n)}
               for n, name in enumerate(("uid", "company_id"), 1)]
    return member.connect_browser(LX, json.dumps({"storage": {"cookies": cookies}}),
                                  actor="admin", cap=None, on_demand=False, previous=prev)


@pytest.fixture
def grant(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(performance.bi_sync, "currency", lambda: "USD")
    connect()
    return member.permission(LX)


@pytest.mark.parametrize("kind", ["performance", "fba"])
def test_same_account_reconnect_before_publication_discards_late_result(grant, monkeypatch, kind):
    rev = grant["rev"]

    async def completed(*args, **kwargs):
        assert connect(rev) == rev
        assert grant["changed"] != member.permission(LX)["changed"]
        if kind == "performance":
            return [{"country": "US", "shop": "demo-US", "day": DAY, "asin": "B0DEMO0001", "amount": 80}]
        return [{"仓库": "A", "MSKU": "SKU", "FBA可售": 1}], 1, None

    monkeypatch.setattr(member, "listing_page", completed)
    with pytest.raises(ServiceError, match="授权"):
        if kind == "performance":
            asyncio.run(performance.sync(rev, (DAY, DAY), lambda *_: None))
        else:
            asyncio.run(shop_reports.sync(rev, kind))
    assert not performance.snapshot(rev, "USD")
    assert not shop_reports.snapshot(rev, "fba")["rows"]
    assert not store.stats()[0]["entries"]


@pytest.mark.parametrize("kind", ["performance", "fba"])
def test_report_commit_holds_member_write_lock_only_until_published(grant, monkeypatch, kind):
    rev = grant["rev"]
    put = store.put_many
    checked = []

    def check_locked(*args, **kwargs):
        other = sqlite3.connect(state.path(), timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
            checked.append(True)
        finally:
            other.close()
        return put(*args, **kwargs)

    monkeypatch.setattr(store, "put_many", check_locked)
    if kind == "performance":
        row = {"country": "US", "shop": "demo-US", "day": DAY, "asin": "B0DEMO0001", "amount": 80}
        performance.save(rev, "USD", DAY, DAY, [row])
    else:
        shop_reports.save(rev, kind, [{"仓库": "A", "MSKU": "SKU", "FBA可售": 1}])
    assert checked == [True]
    assert connect(rev) == rev


@pytest.mark.parametrize("cancel", [True, False])
def test_stalled_browser_cleanup_bound_and_late_result_discarded(grant, monkeypatch, cancel):
    monkeypatch.setattr(member, "CLEANUP_TIMEOUT", .05, raising=False)
    started, release, stopped = threading.Event(), threading.Event(), threading.Event()
    claim = member._reserve(LX, grant, time.time())
    with state.db() as c:
        session = c.execute("SELECT session FROM browser_grants").fetchone()[0]

    def stalled(original, check):
        started.set()
        try:
            release.wait(5)
            return {"late": True}, original
        finally:
            stopped.set()

    async def run():
        task = asyncio.create_task(member._browser(LX, grant, claim, stalled, timeout=3 if cancel else .5))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            if cancel:
                task.cancel()
            done, _ = await asyncio.wait({task}, timeout=1.5)
            assert done and not stopped.is_set()
            if cancel:
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(ServiceError) as err:
                    await task
                assert err.value.status_code == 504
            with state.db(True) as c:
                assert c.execute("SELECT status FROM dispatch WHERE id=?", (claim,)).fetchone()[0] == "failed"
                c.execute("UPDATE permissions SET next=0")
            with pytest.raises(ServiceError, match="清理"):
                member._reserve(LX, grant, time.time())
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        assert await asyncio.to_thread(stopped.wait, 1)
        for _ in range(100):
            if LX not in member._draining:
                break
            await asyncio.sleep(.01)
        assert LX not in member._draining

    asyncio.run(run())
    with state.db() as c:
        assert session == c.execute("SELECT session FROM browser_grants").fetchone()[0]
    assert member.shop_status()["last_read_at"] == 0
    next_claim = member._reserve(LX, grant, time.time())
    assert member._end(LX, grant, next_claim, "")
