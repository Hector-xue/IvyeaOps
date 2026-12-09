"""Listing 通用后台任务引擎。

所有长任务（采集 / AI 分析 / 文案 / 套图策划 / 生图 / 整套生成 / 整套复核）都
走这一个引擎：sqlite 持久化 + 内存 pub/sub 推 SSE 进度 + 轮询兜底。刷新页面、
切项目、关浏览器都不影响任务；服务重启时 running 任务被标记为失败并可重跑。
"""
from __future__ import annotations

import json
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from app.core.security import require_user
from app.services.listing.jobs import (
    get_job,
)


from app.services.listing import jobs as _svc

router = APIRouter()


# ─── 路由 ─────────────────────────────────────────────────────────────────────

@router.get("/jobs/{job_id}")
def read_job(job_id: str, _user: str = Depends(require_user)):
    return _svc.read_job(job_id=job_id)


@router.get("/projects/{project_id}/jobs")
def project_jobs(project_id: str, _user: str = Depends(require_user)):
    """项目最近任务 + 当前活动任务，前端进页面/切项目时用它恢复任务状态。"""
    return _svc.project_jobs(project_id=project_id)


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, _user: str = Depends(require_user)):
    """SSE 进度流；任务结束后自动关闭。前端断线时退回轮询 /jobs/{id}。"""
    if not get_job(job_id):
        raise HTTPException(404, "job not found")
    events = _svc.subscribe(job_id)

    async def stream():
        try:
            async for ev in events:
                yield ": keepalive\n\n" if ev is _svc.KEEPALIVE else f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            await events.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",  # 反代（nginx/Cloudflare）不缓冲 SSE
    })
