"""套图美术指导：产品画像 → 整套策划 → 提示词编译 → 质检门槛。

复核（单图/整套）走统一视觉链（stream_vision），不再直连 apimart /messages
（该端点恒 403，老实现导致复核永远"未返回"）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from app.core.security import require_user
from app.services.listing.visuals import (
    PlanImageSetReq,
    ReviewRenderReq,
    ReviewSetReq,
    review_render_core,
)


from app.services.listing import visuals as _svc

router = APIRouter()


@router.post("/projects/{project_id}/plan-image-set")
async def plan_image_set_endpoint(project_id: str, body: PlanImageSetReq,
                                  _user: str = Depends(require_user)):
    """启动整套策划后台任务，立即返回 job。"""
    return await _svc.start_plan_image_set(project_id=project_id, body=body)


@router.post("/projects/{project_id}/creative-set")
async def save_creative_set(project_id: str, body: dict, _user: str = Depends(require_user)):
    """Persist storyboard edits, generated URLs, versions and review state."""
    return await _svc.save_creative_set(project_id=project_id, body=body)


@router.post("/projects/{project_id}/review-render")
async def review_render(project_id: str, body: ReviewRenderReq, _user: str = Depends(require_user)):
    return await review_render_core(project_id, body)


@router.post("/projects/{project_id}/review-image-set")
async def review_image_set_endpoint(project_id: str, body: ReviewSetReq,
                                    _user: str = Depends(require_user)):
    """整套复核也走后台 job（视觉链可能要几十秒）。"""
    return await _svc.start_review_image_set(project_id=project_id, body=body)
