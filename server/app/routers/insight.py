"""统一报告任务（市场调研 / 打法推荐 / 深度分析工具，Sorftime 数据源）。

``POST /jobs`` 建任务（后台跑）→ ``GET /jobs/{id}`` 看进度和报告 → ``GET /jobs/{id}/download`` 导出
HTML / Markdown / Excel / JSON。四种导出都从同一份 doc 渲染，数字一致。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.core import security
from app.core.security import require_user_info
from app.services.insight import doc as D
from app.services.insight import fetch, jobs, kinds

router = APIRouter()
kinds.load()


def _enter(cu: Dict[str, Any]) -> Dict[str, Any]:
    """在 async 处理函数里重新设当前用户：同步依赖跑在线程池里，它设的上下文变量不会带回来，
    存储目录（按用户隔离）和后台任务都要靠这里设的值。"""
    security.current_user.set(cu)
    return cu


def _allowed(cu: Dict[str, Any], kind: jobs.Kind) -> bool:
    module = kind.extra.get("module")
    return (not module) or cu.get("role") == "admin" or module in (cu.get("permissions") or [])


def _kind_or_403(cu: Dict[str, Any], key: str) -> jobs.Kind:
    kind = jobs.KINDS.get(key)
    if not kind:
        raise HTTPException(400, f"不认识的报告类型：{key}")
    if not _allowed(cu, kind):
        raise HTTPException(403, "无该板块访问权限")
    return kind


@router.get("/kinds")
async def list_kinds(cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    return {"configured": fetch.configured(),
            "kinds": [{"key": k.key, "label": k.label, "group": k.group, "steps": [{"key": a, "title": b} for a, b in k.steps],
                       "sources": jobs.source_options(k)}
                      for k in jobs.KINDS.values() if _allowed(cu, k)]}


@router.get("/options")
async def options(cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """关键词策略表单的选项：主数据源、补充词源、谁来做分析（智能体）。普通用户也能读（不含路径、账号）。"""
    import asyncio

    from app.services import cross_source
    from app.services.agent_backends import registry
    from app.services.insight import keyword_sources, keywords
    _enter(cu)
    current = registry.current_id()
    dets = await asyncio.to_thread(registry.detect_all)
    agents = [{"id": d.id, "label": d.label, "ready": bool(d.ready), "note": "" if d.ready else (d.problem or "未就绪"),
               "current": d.id == current} for d in dets if d.installed]
    # cross_sources：「全部已接的」会拿哪几家核对数字（ADR-0072）；default_ready：选它时谁出报告
    cross = [{"id": s["id"], "label": s["label"]} for s in cross_source.configured("market") if "keyword" in s.get("modes", [])]
    return {"sources": keyword_sources.options(), "default_source": keyword_sources.DEFAULT,
            "default_ready": keyword_sources.default_ready(), "cross_sources": cross,
            "extra_sources": keywords.extra_source_options(), "agents": agents, "current_agent": current}


class JobReq(BaseModel):
    kind: str
    params: Dict[str, Any] = {}


@router.post("/estimate")
async def estimate(req: JobReq, cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    kind = _kind_or_403(cu, req.kind)
    try:
        params = jobs.clean_params(kind, req.params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"estimate": kind.estimate(params)}


@router.post("/jobs")
async def create_job(req: JobReq, cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    kind = _kind_or_403(cu, req.kind)
    try:
        params = jobs.clean_params(kind, req.params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    ok, why = jobs.ready_for(kind, params)
    if not ok:
        raise HTTPException(400, why)
    try:
        return jobs.create(req.kind, req.params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/jobs")
async def list_jobs(kind: Optional[str] = Query(None, description="逗号分隔"), group: Optional[str] = None,
                    cu: Dict[str, Any] = Depends(require_user_info)) -> List[Dict[str, Any]]:
    _enter(cu)
    wanted = [k for k in (kind or "").split(",") if k] or None
    return [m for m in jobs.list_jobs(kinds=wanted, group=group)
            if m.get("kind") in jobs.KINDS and _allowed(cu, jobs.KINDS[m["kind"]])]


def _job_or_404(cu: Dict[str, Any], job_id: str) -> Dict[str, Any]:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "没有这条报告记录")
    kind = jobs.KINDS.get(job.get("kind") or "")
    if not kind:
        raise HTTPException(409, "当前版本无法核实该报告的权限，记录已保留")
    if not _allowed(cu, kind):
        raise HTTPException(403, "无该板块访问权限")
    return job


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    return _job_or_404(cu, job_id)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    _job_or_404(cu, job_id)
    return {"ok": jobs.cancel(job_id)}


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, cu: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _enter(cu)
    _job_or_404(cu, job_id)
    return {"ok": jobs.delete(job_id)}


FORMATS = {
    "html": ("text/html; charset=utf-8", "html"),
    "md": ("text/markdown; charset=utf-8", "md"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "json": ("application/json; charset=utf-8", "json"),
}


@router.get("/jobs/{job_id}/download")
async def download(job_id: str, fmt: str = "html", cu: Dict[str, Any] = Depends(require_user_info)) -> Response:
    _enter(cu)
    if fmt not in FORMATS:
        raise HTTPException(400, "fmt 只能是 html / md / xlsx / json")
    job = _job_or_404(cu, job_id)
    result = job.get("result") or {}
    doc = result.get("doc")
    if not doc:
        raise HTTPException(404, "报告还没生成")
    if fmt == "html":
        body = D.to_html(doc).encode("utf-8")
    elif fmt == "md":
        body = (job.get("report_md") or D.to_markdown(doc)).encode("utf-8")
    elif fmt == "xlsx":
        body = D.to_xlsx(doc)
    else:
        body = json.dumps({k: v for k, v in result.items() if k != "ai"} | {"ai_text": (result.get("ai") or {}).get("text")},
                          ensure_ascii=False, indent=1).encode("utf-8")
    if security.current_session.get():
        fresh = security.session_principal(security.current_session.get())
        if not fresh or fresh.get("id") != cu.get("id"):
            raise HTTPException(401, "会话已失效")
        _kind_or_403(fresh, job["kind"])
    media, ext = FORMATS[fmt]
    base = re.sub(r"[^\w\-]+", "-", f"{job.get('kind')}-{job.get('title') or job_id}").strip("-")[:80] or job_id
    return Response(body, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{job_id}.{ext}\"; filename*=UTF-8''{quote(base)}.{ext}"})
