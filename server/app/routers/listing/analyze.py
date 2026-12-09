"""AI 深度分析：全量图片视觉洞察 + 技能增强的结构化产品分析（后台 job）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from app.core.security import require_user


from app.services.listing import analyze as _svc

router = APIRouter()


@router.post("/projects/{project_id}/ai-analyze")
async def ai_analyze_endpoint(project_id: str, _user: str = Depends(require_user)):
    """启动 AI 分析后台任务，立即返回 job。"""
    return await _svc.start_ai_analyze(project_id=project_id)
