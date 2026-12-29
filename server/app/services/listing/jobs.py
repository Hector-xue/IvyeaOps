"""Listing 通用后台任务引擎。

所有长任务（采集 / AI 分析 / 文案 / 套图策划 / 生图 / 整套生成 / 整套复核）都
走这一个引擎：sqlite 持久化 + 内存 pub/sub 推 SSE 进度 + 轮询兜底。刷新页面、
切项目、关浏览器都不影响任务；服务重启时 running 任务被标记为失败并可重跑。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, AsyncGenerator, Awaitable, Callable, Optional

from app.core.errors import ServiceError

from . import access
from .common import _db

logger = logging.getLogger("ivyea.services.listing.jobs")

# 每个 job 一组订阅队列；进程内即可（SSE 断线由前端轮询兜底）。
_SUBSCRIBERS: dict[str, set[asyncio.Queue]] = {}
_TASKS: dict[str, asyncio.Task] = {}

_TERMINAL = {"done", "failed"}


def _startup_cleanup() -> None:
    """服务重启后，孤儿 running 任务不能永远转圈。"""
    conn = _db()
    conn.execute(
        "UPDATE listing_jobs SET status='failed', error=?, updated_at=? WHERE status='running'",
        ("服务重启中断，请重新运行", time.time()),
    )
    conn.commit()
    conn.close()


_startup_cleanup()


def _row_to_job(row) -> dict:
    job = dict(row)
    for key in ("params", "result"):
        if job.get(key):
            try:
                job[key] = json.loads(job[key])
            except Exception:
                logger.debug("job 失败（旁路，已忽略）", exc_info=True)
    return job


def get_job(job_id: str) -> Optional[dict]:
    conn = _db()
    row = conn.execute("SELECT * FROM listing_jobs WHERE id=?", (job_id,)).fetchone()
    conn.close()
    return _row_to_job(row) if row else None


def active_job(project_id: str, kind: str) -> Optional[dict]:
    conn = _db()
    row = conn.execute(
        "SELECT * FROM listing_jobs WHERE project_id=? AND kind=? AND status='running' "
        "ORDER BY created_at DESC LIMIT 1",
        (project_id, kind),
    ).fetchone()
    conn.close()
    return _row_to_job(row) if row else None


def _publish(job_id: str, payload: dict) -> None:
    for queue in list(_SUBSCRIBERS.get(job_id, ())):
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            logger.debug("queue.put_nowait 失败（旁路，已忽略）", exc_info=True)


class JobHandle:
    """传给任务执行体的进度句柄：每次 update 都持久化并推送 SSE。"""

    def __init__(self, job_id: str, project_id: str, kind: str):
        self.job_id = job_id
        self.project_id = project_id
        self.kind = kind

    def update(self, stage: str = None, message: str = None, progress: float = None,
               total: int = None, done_count: int = None) -> None:
        access.check()
        fields: dict[str, Any] = {}
        if stage is not None:
            fields["stage"] = stage
        if message is not None:
            fields["message"] = message
        if progress is not None:
            fields["progress"] = max(0.0, min(1.0, float(progress)))
        if total is not None:
            fields["total"] = int(total)
        if done_count is not None:
            fields["done_count"] = int(done_count)
        if not fields:
            return
        sets = ", ".join(f"{key}=?" for key in fields)
        conn = _db()
        conn.execute(
            f"UPDATE listing_jobs SET {sets}, updated_at=? WHERE id=?",
            (*fields.values(), time.time(), self.job_id),
        )
        conn.commit()
        conn.close()
        _publish(self.job_id, {"event": "progress", **(get_job(self.job_id) or {})})


Runner = Callable[[JobHandle], Awaitable[Any]]


def start_job(kind: str, project_id: str, params: dict, runner: Runner,
              *, singleton: bool = True) -> dict:
    """创建并启动一个后台任务；singleton=True 时同项目同类型只允许一个在跑。"""
    access.check()
    if singleton:
        existing = active_job(project_id, kind)
        if existing:
            return existing
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    conn = _db()
    conn.execute(
        "INSERT INTO listing_jobs (id, project_id, kind, status, stage, message, progress, "
        "total, done_count, params, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, project_id, kind, "running", "queued", "任务已创建", 0.0, 0, 0,
         json.dumps(params or {}, ensure_ascii=False), now, now),
    )
    conn.commit()
    conn.close()
    handle = JobHandle(job_id, project_id, kind)

    async def _run() -> None:
        try:
            access.check()
            result = await runner(handle)
            access.check()
            conn = _db()
            conn.execute(
                "UPDATE listing_jobs SET status='done', progress=1.0, result=?, updated_at=? WHERE id=?",
                (json.dumps(result if result is not None else {}, ensure_ascii=False),
                 time.time(), job_id),
            )
            conn.commit()
            conn.close()
        except Exception as exc:  # noqa: BLE001
            detail = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
            conn = _db()
            conn.execute(
                "UPDATE listing_jobs SET status='failed', error=?, updated_at=? WHERE id=?",
                (str(detail)[:1000], time.time(), job_id),
            )
            conn.commit()
            conn.close()
        finally:
            _publish(job_id, {"event": "end", **(get_job(job_id) or {})})
            _TASKS.pop(job_id, None)

    _TASKS[job_id] = asyncio.create_task(_run())
    return get_job(job_id) or {"id": job_id, "kind": kind, "status": "running"}


# ── 对外业务入口（路由与 Agent 工具共用）──────────────────────────────────

def read_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise ServiceError(404, "job not found")
    return job


def project_jobs(project_id: str):
    """项目最近任务 + 当前活动任务，前端进页面/切项目时用它恢复任务状态。"""
    conn = _db()
    rows = conn.execute(
        "SELECT * FROM listing_jobs WHERE project_id=? ORDER BY created_at DESC LIMIT 20",
        (project_id,),
    ).fetchall()
    conn.close()
    jobs = [_row_to_job(row) for row in rows]
    return {"jobs": jobs, "active": [job for job in jobs if job["status"] == "running"]}


#: 进度流里「15 秒没有新事件」的标记。路由把它编码成 SSE 注释行 ``: keepalive``。
KEEPALIVE = object()


def subscribe(job_id: str) -> AsyncGenerator[Any, None]:
    """订阅一个任务的进度事件，任务结束后自动结束。

    **订阅在调用时就登记**（不是等第一次迭代）：调用方拿到生成器到真正开始读之间
    发生的进度也不会漏。先查一次 ``get_job`` 确认任务存在是调用方的事。
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    _SUBSCRIBERS.setdefault(job_id, set()).add(queue)

    async def stream() -> AsyncGenerator[Any, None]:
        try:
            current = get_job(job_id) or {}
            if not access.permitted():
                return
            yield {"event": "progress", **current}
            if current.get("status") in _TERMINAL:
                return
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    if not access.permitted():
                        return
                    yield KEEPALIVE
                    continue
                if not access.permitted():
                    return
                yield payload
                if payload.get("event") == "end" or payload.get("status") in _TERMINAL:
                    return
        finally:
            subs = _SUBSCRIBERS.get(job_id)
            if subs:
                subs.discard(queue)
                if not subs:
                    _SUBSCRIBERS.pop(job_id, None)

    return stream()
