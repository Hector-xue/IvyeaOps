"""审计的「停止」：真的停掉在跑的东西，状态记成 cancelled（不是 done / failed）。

两条路径都要管：
- 子进程（广告审计 / ASIN 审计的 hermes·codex·claude）：SIGTERM 我们自己起的那个进程；
- ASIN 审计的 ivyea-agent（HTTP 流）：叫 serve 的 /v1/chat/cancel —— serve 设计成调用方断开
  不打断轮次，光断开连接它会接着跑、接着扣数据源的点。
"""
from __future__ import annotations

import asyncio
import os
import sys

import pytest
from openpyxl import Workbook


def _sp_xlsx() -> bytes:
    import io
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Campaign Name", "Ad Group Name", "Customer Search Term",
               "Match Type", "Impressions", "Clicks", "Spend", "Orders"])
    ws.append(["2026-01-01", "SP-Core", "AG1", "yoga mat", "exact", 1200, 40, 22.0, 3])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _alive(pid: int) -> bool:
    # 不用 os.kill(pid, 0)：Windows 上它不是「探测」而是 TerminateProcess，进程已退出时还抛 WinError 87
    import psutil
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def _wait(pred, seconds=10.0):
    for _ in range(int(seconds / 0.05)):
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


def test_ad_audit_cancel_kills_the_runner_and_records_cancelled(tmp_path, monkeypatch):
    from app.services import ad_audit

    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path / "ad-audits")
    job = ad_audit.upload_report("sp.xlsx", _sp_xlsx(), marketplace="US")
    monkeypatch.setitem(ad_audit._live_jobs, job.job_id, job)
    monkeypatch.setattr(ad_audit, "resolve_with_pref", lambda pref: ("claude", sys.executable, None))
    monkeypatch.setattr(ad_audit, "build_child_env", lambda b: dict(os.environ))
    monkeypatch.setattr(ad_audit, "_build_runner_cmd",
                        lambda r, b, p: [sys.executable, "-c", "import time; time.sleep(60)"])

    assert ad_audit.cancel_job(job.job_id) is False          # 还没跑：没东西可停

    async def scenario():
        task = asyncio.create_task(ad_audit._run_agent(job))
        assert await _wait(lambda: job.status == "running" and job.pid)
        pid = job.pid
        assert ad_audit.cancel_job(job.job_id) is True
        await asyncio.wait_for(task, timeout=15)
        return pid

    pid = asyncio.run(scenario())
    assert job.status == "cancelled" and "停止" in (job.error or "")
    assert not _alive(pid)
    assert job.job_id not in ad_audit._cancel_requested
    assert ad_audit.cancel_job(job.job_id) is False          # 已经停了


class _FakeResp:
    def __init__(self, lines):
        self._lines = lines

    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        async for line in self._lines():
            yield line


class _FakeStream:
    def __init__(self, lines):
        self._lines = lines

    async def __aenter__(self):
        return _FakeResp(self._lines)

    async def __aexit__(self, *a):
        return False


def test_asin_audit_cancel_tells_the_agent_to_stop(tmp_path, monkeypatch):
    from app.services import asin_audit

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path / "amazon-audits")
    monkeypatch.setattr(asin_audit, "_resolve_audit_runner",
                        lambda pref: (asin_audit.IVYEA_AGENT_RUNNER, None, ""))
    monkeypatch.setattr(asin_audit.ivyea_agent, "_token", lambda: "")
    monkeypatch.setattr(asin_audit.ivyea_agent, "base_url", lambda: "http://127.0.0.1:9")
    stops = []
    monkeypatch.setattr(asin_audit.ivyea_agent, "chat_cancel", lambda payload: stops.append(payload) or {"cancelled": True})

    async def lines():
        yield "event: meta"
        yield 'data: {"session_id": "s-123"}'
        yield ""
        while True:                     # serve 的心跳（真实是 15 秒一次）
            await asyncio.sleep(0.05)
            yield ": ping"

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, *a, **k):
            return _FakeStream(lines)

    monkeypatch.setattr(asin_audit.httpx, "AsyncClient", _Client)

    job = asin_audit.Job(job_id="cancel0001", asin="B000000001", marketplace="US", mode="full")
    monkeypatch.setitem(asin_audit._live_jobs, job.job_id, job)

    async def scenario():
        task = asyncio.create_task(asin_audit._run_claude(job))
        assert await _wait(lambda: asin_audit._live_sessions.get(job.job_id) == "s-123")
        assert asin_audit.cancel_job(job.job_id) is True
        await asyncio.wait_for(task, timeout=10)

    asyncio.run(scenario())
    assert job.status == "cancelled", (job.status, job.error)
    assert {"session_id": "s-123"} in stops                   # 叫了 serve 真停，不只是断开连接
    assert job.job_id not in asin_audit._live_sessions and job.job_id not in asin_audit._cancel_requested


def test_cancel_routes_say_when_nothing_is_running(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core import security as sec_mod
    from app.routers import ad_audit as ad_router
    from app.routers import amazon as amazon_router

    app = FastAPI()
    app.include_router(amazon_router.router, prefix="/api/amazon")
    app.include_router(ad_router.router, prefix="/api/ad-audit")
    for mod in (sec_mod, amazon_router, ad_router):
        if hasattr(mod, "require_user"):
            app.dependency_overrides[mod.require_user] = lambda: "tester"
    with TestClient(app) as c:
        for url in ("/api/amazon/audit/nope/cancel", "/api/ad-audit/nope/cancel"):
            r = c.post(url)
            assert r.status_code == 409 and "没有在跑" in r.json()["detail"]


@pytest.mark.parametrize("mod", ["asin_audit", "ad_audit"])
def test_cancel_unknown_job_is_false(mod):
    import importlib
    m = importlib.import_module(f"app.services.{mod}")
    assert m.cancel_job("does-not-exist") is False
