"""后台广告任务必须按前端收到的 ID 立即回读，取消时保留失败原因。"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services import lingxing_ai, lingxing_automation as auto, lingxing_console as console
from app.services import lingxing_data, lingxing_optimizer as opt, lingxing_service as gw


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    gw.init_db()
    monkeypatch.setattr(gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(auto, "_resolve_sids", AsyncMock(return_value=[41]))
    monkeypatch.setattr(lingxing_ai, "send_alert", AsyncMock())
    monkeypatch.setattr(lingxing_ai, "_review_generate", AsyncMock(side_effect=AssertionError("无数据不得调用模型")))
    monkeypatch.setattr(lingxing_data, "fetch_dataset", AsyncMock(side_effect=AssertionError("意外取数")))


def worker(rid):
    return next(t for t in asyncio.all_tasks() if t.get_name().endswith("-" + rid))


def test_advisory_request_keeps_identity_before_and_after_serial_execution(monkeypatch):
    async def check():
        lock = asyncio.Lock()
        monkeypatch.setattr(auto, "_run_lock", lock)
        monkeypatch.setattr(auto, "_collect", AsyncMock(return_value=[]))
        async with lock:
            first = (await console.auto_run_now())["run_id"]
            second = (await console.auto_run_now())["run_id"]
            jobs = [worker(first), worker(second)]
            assert first != second
            for rid in (first, second):
                run = await console.auto_run_detail(rid)
                assert run["id"] == rid and run["status"] == "collecting"
            await asyncio.sleep(0)
        await asyncio.gather(*jobs)
        assert {r["id"] for r in auto.list_runs()} == {first, second}
        for rid in (first, second):
            run = await console.auto_run_detail(rid)
            assert run["status"] == "done" and run["finished_at"] and run["proposals"] == []
        lingxing_ai._review_generate.assert_not_called()

    asyncio.run(check())


@pytest.mark.parametrize("kind,when", [
    ("advisory", "created"), ("advisory", "waiting"), ("advisory", "active"),
    ("optimizer", "created"), ("optimizer", "active"), ("scheduled", "active"),
])
def test_cancel_does_not_leave_running_ad_task(monkeypatch, kind, when):
    async def check():
        lock = asyncio.Lock()
        entered = asyncio.Event()
        monkeypatch.setattr(auto, "_run_lock", lock)

        async def blocked(*args, **kw):
            entered.set()
            await asyncio.Future()

        monkeypatch.setattr(auto, "_collect", blocked)
        monkeypatch.setattr(opt, "run_store", blocked)
        if when == "waiting":
            await lock.acquire()
        if kind == "scheduled":
            task = asyncio.create_task(auto.run_once(trigger="scheduled"))
        else:
            rid = opt.start_background_run(41)["id"] if kind == "optimizer" else auto.start_background_run()
            task = worker(rid)
        try:
            if when == "active":
                await asyncio.wait_for(entered.wait(), 3)
            elif when == "waiting":
                await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if when == "waiting":
                lock.release()
        if kind == "scheduled":
            rid = auto.list_runs()[0]["id"]
        row = opt.get_opt_run(rid) if kind == "optimizer" else auto.get_run(rid)
        assert row and row["finished_at"] and row["status"] == "failed"
        assert "取消" in row["error"] and not (row.get("result") or row.get("proposals"))
        lingxing_ai._review_generate.assert_not_called()

    asyncio.run(check())


def test_cancelling_after_commit_does_not_reverse_complete_run(monkeypatch):
    async def check():
        signal = asyncio.Event()

        async def notify(text):
            signal.set()
            await asyncio.Future()

        monkeypatch.setattr(auto, "_run_lock", asyncio.Lock())
        monkeypatch.setattr(auto, "_collect", AsyncMock(return_value=[]))
        monkeypatch.setattr(lingxing_ai, "send_alert", notify)
        rid = auto.start_background_run()
        task = worker(rid)
        await asyncio.wait_for(signal.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert auto.get_run(rid)["status"] == "done"

    asyncio.run(check())
