"""选品分析（分析工具 → 选品分析）。

流程：``/discover`` 出机会池（同步，几秒，每页扣 1 点）→ ``/jobs`` 对选中的细分市场发起深度评估
（后台跑，约 30~90 点）→ ``/jobs/{id}`` 看进度和报告 → ``/jobs/{id}/download`` 导出。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from app.core.config import settings
from app.core.security import require_admin, require_user
from app.services.selection import engine
from app.services.selection.service import (
    DiscoverReq,
    JobReq,
)


from app.services.selection import service as _svc

router = APIRouter(dependencies=[Depends(require_user)])


def _web_access(request: Request, user: str, source: Optional[str]):
    if request is None:
        if (source or "").strip().lower().startswith("web:"):
            raise HTTPException(403, "网页取数需要工作台管理员")
        return False
    try:
        require_admin(user, request.cookies.get(settings.session_cookie_name))
        return True
    except HTTPException:
        if (source or "").strip().lower().startswith("web:"):
            raise
        return False


@router.get("/config")
async def config(source: Optional[str] = None, _user: str = Depends(require_user), request: Request = None) -> Dict[str, Any]:
    """面板打开 / 换数据源时取：这家的能力和口径、默认画像、海选预设、预计扣费、剩余额度。"""
    return await _svc.config(source, allow_web=_web_access(request, _user, source))


@router.post("/discover")
async def discover(req: DiscoverReq, _user: str = Depends(require_user), request: Request = None) -> Dict[str, Any]:
    _web_access(request, _user, req.source)
    return await _svc.discover(req=req)


@router.post("/jobs")
async def create_job(req: JobReq, _user: str = Depends(require_user), request: Request = None) -> Dict[str, Any]:
    _web_access(request, _user, req.source)
    return await _svc.create_job(req=req)


@router.get("/jobs")
def list_jobs(_user: str = Depends(require_user)) -> List[Dict[str, Any]]:
    return engine.list_jobs()


@router.get("/jobs/{job_id}")
def get_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    return _svc.get_job(job_id=job_id)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    return _svc.cancel_job(job_id=job_id)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    return _svc.delete_job(job_id=job_id)


@router.get("/jobs/{job_id}/download")
def download(job_id: str, fmt: str = "md", _user: str = Depends(require_user)) -> Response:
    job = engine.get(job_id)
    if not job or not job.get("result"):
        raise HTTPException(404, "报告还没生成")
    from app.services.selection import export
    from urllib.parse import quote
    base = re.sub(r"[^\w\-]+", "-", f"selection-{job.get('title') or job_id}-{job['input']['site']}").strip("-")
    if fmt == "md":
        body, media, ext = job["report_md"].encode("utf-8"), "text/markdown; charset=utf-8", "md"
    elif fmt == "json":
        import json
        body, media, ext = json.dumps(job["result"], ensure_ascii=False, indent=1).encode("utf-8"), \
            "application/json; charset=utf-8", "json"
    elif fmt == "xlsx":
        body, ext = export.to_xlsx(job["result"]), "xlsx"
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "html":
        body, media, ext = export.to_html(job["result"]).encode("utf-8"), "text/html; charset=utf-8", "html"
    else:
        raise HTTPException(400, "fmt 只能是 html / md / json / xlsx")
    name = f"{base}.{ext}"
    return Response(body, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"selection.{ext}\"; filename*=UTF-8''{quote(name)}"})
