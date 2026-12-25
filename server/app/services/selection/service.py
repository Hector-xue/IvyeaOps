"""选品分析（分析工具 → 选品分析）。

流程：``/discover`` 出机会池（同步，几秒，每页扣 1 点）→ ``/jobs`` 对选中的细分市场发起深度评估
（后台跑，约 30~90 点）→ ``/jobs/{id}`` 看进度和报告 → ``/jobs/{id}/download`` 导出。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
from app.services.selection import engine, fx, source_choice, sop, sources
from app.core.errors import ServiceError

logger = logging.getLogger("ivyea.services.selection.service")

SITES = ["US", "UK", "DE", "FR", "IT", "ES", "CA", "JP", "MX", "AU", "AE", "BR", "SA", "IN"]
_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


def _site(value: str) -> str:
    site = (value or "US").strip().upper()
    if site == "GB":
        site = "UK"
    if site not in SITES:
        raise ServiceError(400, f"不支持的站点：{site}")
    return site


class DiscoverReq(BaseModel):
    mode: str = Field("name", description="name 品类词 / top 大类词 / filter 条件海选 / asin 从 ASIN 反查")
    query: str = ""
    site: str = "US"
    filters: Dict[str, Any] = {}
    pages: int = Field(1, ge=1, le=5)
    profile: Dict[str, Any] = {}
    source: Optional[str] = None     # 主数据源；"" / None = 默认那家（sources.primary）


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
    agent: Optional[str] = None      # 写解读的智能体；"" / None = 跟随全局
    source: Optional[str] = None     # 主数据源；"" / None = 默认那家（sources.primary）


# ── 路由用的业务入口（路由函数体原样下沉）──────────────────────────────

async def config(source: Optional[str] = None, *, allow_web: bool = True) -> Dict[str, Any]:
    """面板打开 / 换数据源时取：这家在不在、它的能力和口径、默认画像、海选预设、预计扣费、剩余额度。

    ``source`` = 页面选的那家（空 = 默认那家）；选了跑不了的，退回默认那家来描述，下拉里照样标着为什么不能选。"""
    import asyncio

    from app.services import cross_source
    try:
        primary: Optional[str] = source_choice.pick(source)
    except ValueError:
        primary = sources.primary()
    options = [r for r in source_choice.options() if allow_web or not r["id"].startswith("web:")]
    if not primary and allow_web and not source:
        primary = next((r["id"] for r in options if r["id"].startswith("web:") and r["ready"]), None)
    credit: Optional[int] = None
    if primary:
        try:
            async with sources.open_session(primary) as s:
                credit = await asyncio.wait_for(s.credit_left(), 10)
        except Exception:  # noqa: BLE001 — 额度只是提示，查不到不影响用
            logger.info("%s 额度查询失败（不影响使用）", primary, exc_info=True)
    cross = [x for x in cross_source.configured("market") if "keyword" in x.get("modes", [])]
    info = sources.describe(primary) if primary else None
    sites = SITES
    if primary == "web:sellersprite":
        from app.services.data_gateway import member
        sites = [site for site in SITES if site in member.SITES]
    return {
        "primary": primary,
        "primary_label": sources.LABELS.get(primary or "", ""),
        "capabilities": info["capabilities"] if info else [
            {"key": k, "label": v, "ok": False} for k, v in sources.CAPABILITY_LABELS.items()],
        "unit": info["unit"] if info else "点",
        "units_label": info["units_label"] if info else "Top100 月销",
        "notes": info["notes"] if info else [],
        "options": info["options"] if info else [],
        "cross_sources": [{"id": x["id"], "label": x["label"]} for x in cross],
        "sources": [source_choice.all_option()] + options,
        "credit_left": credit,
        "profile": sop.DEFAULT_PROFILE,
        "estimate": sources.estimate_cost(sop.DEFAULT_PROFILE, primary),
        "cost": sources.cost_rules(primary),
        "currencies": {site: fx.currency_of(site) for site in SITES},
        "presets": [{"key": k, **v} for k, v in sop.PRESETS.items()],
        "filter_fields": [{"key": k, "label": v[0]} for k, v in sop.FILTER_FIELDS.items()],
        "sites": sites,
        "running": sum(1 for m in engine.list_jobs() if m.get("status") in ("queued", "running")),
    }


async def discover(req: DiscoverReq) -> Dict[str, Any]:
    site = _site(req.site)
    mode = (req.mode or "name").strip().lower()
    query = (req.query or "").strip()
    if mode not in ("name", "top", "filter", "asin"):
        raise ServiceError(400, "mode 只能是 name / top / filter / asin")
    if mode in ("name", "top", "asin") and not query:
        raise ServiceError(400, "请输入品类词、大类词或 ASIN")
    try:
        filters = sop.clean_filters(req.filters)
        profile = sop.merge_profile(req.profile)
    except ValueError as exc:
        raise ServiceError(400, str(exc)) from exc
    if mode == "filter" and not filters:
        raise ServiceError(400, "条件海选至少要设一个筛选条件（或选一个预设）")
    try:
        primary = source_choice.pick(req.source)
    except ValueError as exc:
        raise ServiceError(400, str(exc)) from exc

    warnings: List[str] = []
    async with sources.open_session(primary) as s:
        if mode == "asin":
            asin = query.upper()
            if not _ASIN_RE.fullmatch(asin):
                raise ServiceError(400, "ASIN 是 10 位字母数字")
            node, name, err = await s.resolve_asin(asin, site)
            if err:
                raise ServiceError(502, f"没能从 ASIN 找到类目：{err}")
            cand = await s.candidate_for(node, name, site)
            if sources.REGISTRY[primary].explicit:
                warnings.append("当前为单品样本。需要分析同类竞品时，请按品类词筛选。")
            items = [cand] if cand else [{"node_id": node, "name": name}]
            if not cand:
                warnings.append("这个类目在类目搜索里没有统计行，只能直接深度评估")
        else:
            items, errors = await s.discover(mode, query, site, filters, req.pages)
            warnings += errors
            if not items and errors:
                raise ServiceError(502, f"{sources.LABELS[primary]} 没返回数据：{errors[0]}")
        spent = s.spent()

    out = []
    for c in items:
        scored = sop.candidate_score(c, profile)
        out.append({**c, **scored})
    out.sort(key=lambda c: (c.get("score") is None, -(c.get("score") or 0)))
    spec = sources.REGISTRY[primary]
    return {"items": out, "warnings": warnings, "spent": spent, "source": primary,
            "unit": spec.unit, "units_label": spec.units_label,
            "keyword": query if mode == "name" else ""}


async def create_job(req: JobReq) -> Dict[str, Any]:
    node = (req.node_id or "").strip()
    if not node or len(node) > 40 or not re.fullmatch(r"[A-Za-z0-9_\-]+", node):
        raise ServiceError(400, "类目节点不对")
    site = _site(req.site)
    try:
        profile = sop.merge_profile(req.profile)
    except ValueError as exc:
        raise ServiceError(400, str(exc)) from exc
    candidate = _clean_candidate(req.candidate, node)
    try:
        from app.services.insight.jobs import clean_agent
        agent = clean_agent(req.agent)
        source = source_choice.pick(req.source)
    except ValueError as exc:
        raise ServiceError(400, str(exc)) from exc
    try:
        return engine.create(node_id=node, name=(req.name or "").strip()[:120], keyword=(req.keyword or "").strip()[:120],
                             site=site, profile=profile, candidate=candidate, agent=agent, source=source,
                             cross=source_choice.cross_wanted(req.source))
    except RuntimeError as exc:
        raise ServiceError(400, str(exc)) from exc


def get_job(job_id: str) -> Dict[str, Any]:
    job = engine.get(job_id)
    if not job:
        raise ServiceError(404, "没有这条选品记录")
    return job


def cancel_job(job_id: str) -> Dict[str, Any]:
    if not engine.job_dir(job_id):
        raise ServiceError(404, "没有这条选品记录")
    return {"ok": engine.cancel(job_id)}


def delete_job(job_id: str) -> Dict[str, Any]:
    if not engine.delete(job_id):
        raise ServiceError(404, "没有这条选品记录")
    return {"ok": True}
