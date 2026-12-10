"""审计的「停止」：真的停掉在跑的东西，状态记成 cancelled（不是 done / failed）。

审计只经 audit_runner 调适配器的 run_task；停止 = 取消那个协程，**由适配器负责让那一家真停**：
- 命令行那几家（CliRun）：杀掉起的那个进程树；
- IvyeaAgent（serve 的 HTTP 流）：叫 serve 的 /v1/chat/cancel —— serve 设计成调用方断开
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


class _SleepyCli:
    """假的一家命令行智能体：run_task 真起一个睡 60 秒的子进程（走真实的 CliRun，取消时杀进程树）。"""

    id = "fake"
    label = "假智能体"

    def __init__(self):
        self.pid = None
        self.req = None

    async def run_task(self, req):
        from app.services.agent_backends.cli_stream import CliRun
        self.req = req
        run = CliRun(self.id, self.label, [sys.executable, "-u", "-c",
                                           "import os,time; print(os.getpid(), flush=True); time.sleep(60)"],
                     env=dict(os.environ), timeout=120)
        async for line in run.lines():
            if self.pid is None and line.strip().isdigit():
                self.pid = int(line.strip())
        raise AssertionError("不该跑完")


def _use(monkeypatch, backend, agent_id="fake"):
    from app.services import audit_runner
    from app.services.agent_backends import catalog
    who = audit_runner.Resolved(agent_id, getattr(backend, "label", agent_id), catalog.runner_of(agent_id))
    monkeypatch.setattr(audit_runner, "resolve", lambda pref: (who, ""))
    if backend is not None:
        monkeypatch.setattr(audit_runner.registry, "get", lambda _id: backend)
    monkeypatch.setattr(audit_runner, "POLL_SECONDS", 0.05)


def test_ad_audit_cancel_kills_the_runner_and_records_cancelled(tmp_path, monkeypatch):
    from app.services import ad_audit

    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path / "ad-audits")
    job = ad_audit.upload_report("sp.xlsx", _sp_xlsx(), marketplace="US")
    monkeypatch.setitem(ad_audit._live_jobs, job.job_id, job)
    backend = _SleepyCli()
    _use(monkeypatch, backend)

    assert ad_audit.cancel_job(job.job_id) is False          # 还没跑：没东西可停

    async def scenario():
        task = asyncio.create_task(ad_audit._run_agent(job))
        assert await _wait(lambda: job.status == "running" and backend.pid)
        assert ad_audit.cancel_job(job.job_id) is True
        await asyncio.wait_for(task, timeout=15)

    asyncio.run(scenario())
    assert job.status == "cancelled" and "停止" in (job.error or "")
    assert not _alive(backend.pid)
    assert job.job_id not in ad_audit._cancel_requested
    assert ad_audit.cancel_job(job.job_id) is False          # 已经停了
    # 广告审计要读报告文件、xlsx 方案要写文件：许写，工作目录是任务目录
    assert backend.req.write is True and backend.req.cwd == str(ad_audit._job_dir(job.job_id))


def test_asin_audit_cancel_tells_ivyea_serve_to_stop(tmp_path, monkeypatch):
    """走真的 IvyeaAgent 适配器（serve 路径）：停止要调 serve 的停止接口，不只是断开连接。"""
    from app.services import asin_audit
    from app.services import ivyea_agent_service as svc
    from app.services.agent_backends import ivyea as ivyea_mod
    from app.services.agent_backends import registry

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path / "amazon-audits")
    _use(monkeypatch, None, agent_id="ivyea")
    stops, payloads = [], []
    monkeypatch.setattr(svc, "chat_cancel", lambda payload: stops.append(payload) or {"cancelled": True})

    async def ready():
        return "http://127.0.0.1:9/v1/chat/stream", {}
    monkeypatch.setattr(ivyea_mod.IvyeaBackend, "_ready", staticmethod(ready))

    async def sse(client, url, payload, headers):
        payloads.append(payload)
        yield "meta", {"session_id": "s-123"}
        yield "token", {"text": "# 报告\n"}
        while True:                     # serve 的心跳（真实是 15 秒一次）
            await asyncio.sleep(0.05)
            yield "ping", {}
    monkeypatch.setattr(ivyea_mod, "_sse", sse)
    assert isinstance(registry.get("ivyea"), ivyea_mod.IvyeaBackend)

    job = asin_audit.Job(job_id="cancel0001", asin="B000000001", marketplace="US", mode="full")
    monkeypatch.setitem(asin_audit._live_jobs, job.job_id, job)
    live = asin_audit._job_dir(job.job_id) / "stdout.log"

    async def scenario():
        task = asyncio.create_task(asin_audit._run_job(job))
        assert await _wait(lambda: live.is_file() and "# 报告" in live.read_text(encoding="utf-8"))
        assert asin_audit.cancel_job(job.job_id) is True
        await asyncio.wait_for(task, timeout=10)

    asyncio.run(scenario())
    assert job.status == "cancelled", (job.status, job.error)
    assert {"session_id": "s-123"} in stops                   # 叫了 serve 真停，不只是断开连接
    assert job.job_id not in asin_audit._cancel_requested
    # 审计要求：只读 + 内置技能 + 知识检索
    assert payloads[0]["skill"] == asin_audit.AUDIT_BUILTIN_SKILL and payloads[0]["inject_retrieval"] is True
    assert job.runner_used == "ivyea-agent"           # 存老执行器名：老任务和前端都认它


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
