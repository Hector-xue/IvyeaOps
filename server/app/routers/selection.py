"""选品分析（分析工具 → 选品分析）。

流程：``/discover`` 出机会池（同步，几秒，每页扣 1 点）→ ``/jobs`` 对选中的细分市场发起深度评估
（后台跑，约 30~90 点）→ ``/jobs/{id}`` 看进度和报告 → ``/jobs/{id}/download`` 导出。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.security import require_user
from app.services.selection import engine, fx, sop, sources

logger = logging.getLogger("ivyea.routers.selection")

router = APIRouter(dependencies=[Depends(require_user)])

SITES = ["US", "UK", "DE", "FR", "IT", "ES", "CA", "JP", "MX", "AU", "AE", "BR", "SA", "IN"]
_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


def _site(value: str) -> str:
    site = (value or "US").strip().upper()
    if site == "GB":
        site = "UK"
    if site not in SITES:
        raise HTTPException(400, f"不支持的站点：{site}")
    return site


@router.get("/config")
async def config(_user: str = Depends(require_user)) -> Dict[str, Any]:
    """面板打开时取：主数据源在不在、能交叉验证的源、默认画像、海选预设、预计扣点、剩余额度。"""
    from app.services import cross_source
    primary = sources.primary()
    credit: Optional[int] = None
    if primary == "sorftime":
        try:
            import asyncio
            async with sources.open_session(primary) as s:
                credit = await asyncio.wait_for(s.credit_left(), 10)
        except Exception:  # noqa: BLE001 — 额度只是提示，查不到不影响用
            logger.info("Sorftime 额度查询失败（不影响使用）", exc_info=True)
    cross = [x for x in cross_source.configured("market") if "keyword" in x.get("modes", [])]
    return {
        "primary": primary,
        "primary_label": sources.LABELS.get(primary or "", ""),
        "capabilities": [{"key": k, "label": v, "ok": k in sources.CAPABILITIES.get(primary or "", ())}
                         for k, v in sources.CAPABILITY_LABELS.items()],
        "cross_sources": [{"id": x["id"], "label": x["label"]} for x in cross],
        "credit_left": credit,
        "profile": sop.DEFAULT_PROFILE,
        "estimate": sources.estimate_cost(sop.DEFAULT_PROFILE),
        "cost": sources.cost_rules(),
        "currencies": {site: fx.currency_of(site) for site in SITES},
        "presets": [{"key": k, **v} for k, v in sop.PRESETS.items()],
        "filter_fields": [{"key": k, "label": v[0]} for k, v in sop.FILTER_FIELDS.items()],
        "sites": SITES,
        "running": sum(1 for m in engine.list_jobs() if m.get("status") in ("queued", "running")),
    }


class DiscoverReq(BaseModel):
    mode: str = Field("name", description="name 品类词 / top 大类词 / filter 条件海选 / asin 从 ASIN 反查")
    query: str = ""
    site: str = "US"
    filters: Dict[str, Any] = {}
    pages: int = Field(1, ge=1, le=5)
    profile: Dict[str, Any] = {}


@router.post("/discover")
async def discover(req: DiscoverReq, _user: str = Depends(require_user)) -> Dict[str, Any]:
    site = _site(req.site)
    mode = (req.mode or "name").strip().lower()
    query = (req.query or "").strip()
    if mode not in ("name", "top", "filter", "asin"):
        raise HTTPException(400, "mode 只能是 name / top / filter / asin")
    if mode in ("name", "top", "asin") and not query:
        raise HTTPException(400, "请输入品类词、大类词或 ASIN")
    try:
        filters = sop.clean_filters(req.filters)
        profile = sop.merge_profile(req.profile)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if mode == "filter" and not filters:
        raise HTTPException(400, "条件海选至少要设一个筛选条件（或选一个预设）")
    primary = sources.primary()
    if not primary:
        raise HTTPException(400, "选品需要 Sorftime 的类目数据：到 系统配置 → 市场数据 填 Sorftime Key")

    warnings: List[str] = []
    async with sources.open_session(primary) as s:
        if mode == "asin":
            asin = query.upper()
            if not _ASIN_RE.fullmatch(asin):
                raise HTTPException(400, "ASIN 是 10 位字母数字")
            node, name, err = await s.resolve_asin(asin, site)
            if err:
                raise HTTPException(502, f"没能从 ASIN 找到类目：{err}")
            cand = await s.candidate_for(node, name, site)
            items = [cand] if cand else [{"node_id": node, "name": name}]
            if not cand:
                warnings.append("这个类目在类目搜索里没有统计行，只能直接深度评估")
        else:
            items, errors = await s.discover(mode, query, site, filters, req.pages)
            warnings += errors
            if not items and errors:
                raise HTTPException(502, f"{sources.LABELS[primary]} 没返回数据：{errors[0]}")
        spent = s.spent()

    out = []
    for c in items:
        scored = sop.candidate_score(c, profile)
        out.append({**c, **scored})
    out.sort(key=lambda c: (c.get("score") is None, -(c.get("score") or 0)))
    return {"items": out, "warnings": warnings, "spent": spent, "source": primary,
            "keyword": query if mode == "name" else ""}


_CANDIDATE_NUMS = ("top100_units", "top100_revenue", "avg_price", "avg_rating", "avg_reviews", "top3_product_share",
                   "top3_brand_share", "top3_seller_share", "new3m_share", "china_share", "amazon_share")


def _clean_candidate(raw: Any, node: str) -> Optional[Dict[str, Any]]:
    """机会池那一行是前端回传的：只留候选自己的字段、数字重新解析，打分结果不收。"""
    from app.services.selection import parse
    if not isinstance(raw, dict) or str(raw.get("node_id") or "") != node:
        return None
    out: Dict[str, Any] = {"node_id": node, "name": parse.text(raw.get("name"))[:120],
                           "peak_season": parse.text(raw.get("peak_season"))[:40]}
    for key in _CANDIDATE_NUMS:
        out[key] = parse.num(raw.get(key))
    return out


class JobReq(BaseModel):
    node_id: str
    name: str = ""
    keyword: str = ""
    site: str = "US"
    profile: Dict[str, Any] = {}
    candidate: Optional[Dict[str, Any]] = None


@router.post("/jobs")
async def create_job(req: JobReq, _user: str = Depends(require_user)) -> Dict[str, Any]:
    node = (req.node_id or "").strip()
    if not node or len(node) > 40 or not re.fullmatch(r"[A-Za-z0-9_\-]+", node):
        raise HTTPException(400, "类目节点不对")
    site = _site(req.site)
    try:
        profile = sop.merge_profile(req.profile)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    candidate = _clean_candidate(req.candidate, node)
    try:
        return engine.create(node_id=node, name=(req.name or "").strip()[:120], keyword=(req.keyword or "").strip()[:120],
                             site=site, profile=profile, candidate=candidate)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/jobs")
def list_jobs(_user: str = Depends(require_user)) -> List[Dict[str, Any]]:
    return engine.list_jobs()


@router.get("/jobs/{job_id}")
def get_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    job = engine.get(job_id)
    if not job:
        raise HTTPException(404, "没有这条选品记录")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    if not engine.job_dir(job_id):
        raise HTTPException(404, "没有这条选品记录")
    return {"ok": engine.cancel(job_id)}


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    if not engine.delete(job_id):
        raise HTTPException(404, "没有这条选品记录")
    return {"ok": True}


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
