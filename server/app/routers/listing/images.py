"""生图执行层（后台 job 化）。

老架构：浏览器提交任务后自己每 5 秒轮询 8 分钟、批量生成是前端 for 循环 ——
刷新/断网/切页全部前功尽弃。新架构：提交 + 轮询 + 画布规范化 + 成图质检 +
按质检意见自动重画一次，全部在服务端 job 里跑完并逐张落库；前端只订阅进度。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from app.core.security import require_user
from app.services.listing.images import (
    RenderImageReq,
    RenderSetReq,
)


from app.services.listing import images as _svc

router = APIRouter()


@router.post("/projects/{project_id}/render-image")
async def render_image_endpoint(project_id: str, body: RenderImageReq,
                                _user: str = Depends(require_user)):
    """单张分镜后台渲染 job。singleton=False：不同分镜可以并行各自的 job。"""
    return await _svc.start_render_image(project_id=project_id, body=body)


@router.post("/projects/{project_id}/render-set")
async def render_set_endpoint(project_id: str, body: RenderSetReq,
                              _user: str = Depends(require_user)):
    return await _svc.start_render_set(project_id=project_id, body=body)
