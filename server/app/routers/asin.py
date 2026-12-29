"""ASIN 详情：同一个 ASIN 散在各板块的东西收到一页。

体检时数过：一个 ASIN 的信息分散在 自有 ASIN / 竞品监控 / Listing 工作台 /
ASIN 深度审计 / 深度分析历史 五个地方，再加上领星那边的利润和库存。这里**只读
已有的存储**，不发起任何新的外部调用 —— 打开一个详情页不该替用户烧 Sorftime
或领星的配额。要最新数据，详情页上有「刷新」按钮，走的是原来那条按需拉取的接口。

各来源读失败互不影响：哪一块读不到就把那一块的错误放进 ``errors``，其余照常返回。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import current_user, require_user

logger = logging.getLogger("ivyea.routers.asin")
router = APIRouter()

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")

def _is_admin() -> bool:
    cu = current_user.get()
    return bool(cu and cu.get("role") == "admin")


def _monitor(asin: str, marketplace: str) -> Dict[str, Any]:
    from app.services.watchlist import asins
    return asins.asin_history(asin, marketplace)


def _listing(asin: str) -> List[Dict[str, Any]]:
    from app.services.listing import projects
    return projects.projects_for_asin(asin)


def _analyses(asin: str) -> List[Dict[str, Any]]:
    from app.services import deep_analysis
    return deep_analysis.history_mentioning(asin, limit=20)


def _audits(asin: str) -> List[Dict[str, Any]]:
    from app.services import asin_audit
    out = []
    for j in asin_audit.list_jobs(limit=10, asin=asin):
        if str(j.get("asin") or "").upper() != asin:
            continue
        out.append({k: j.get(k) for k in ("job_id", "asin", "marketplace", "status",
                                           "created_at", "finished_at", "mode")})
        if len(out) >= 10:
            break
    return out


@router.get("/{asin}")
def asin_detail(asin: str, marketplace: str = "", _user: Any = Depends(require_user),
                store_source: Literal["api", "web"] = "api") -> Dict[str, Any]:
    asin = (asin or "").strip().upper()
    if not ASIN_RE.match(asin):
        raise HTTPException(400, "ASIN 应为 10 位字母或数字，例如 B0CB3Y1C5J")
    marketplace = (marketplace or "").strip().upper()

    errors: Dict[str, str] = {}
    result: Dict[str, Any] = {"asin": asin, "marketplace": marketplace}

    def run(key: str, fn, default):
        try:
            result[key] = fn()
        except Exception as exc:   # 一块读不到不拖垮整页
            logger.warning("asin %s: %s 读取失败：%s", asin, key, exc)
            errors[key] = str(exc)
            result[key] = default

    run("monitor", lambda: _monitor(asin, marketplace),
        {"watch": [], "history": [], "latest": {}, "changes": []})
    # 聚合摘要和原始路由共用模块权限。撤销授权后也不能先读再隐藏。
    permissions = (current_user.get() or {}).get("permissions") or []
    for key, module, load in (("listing", "listing", _listing),
                              ("analyses", "tools", _analyses),
                              ("audits", "tools", _audits)):
        if _is_admin() or module in permissions:
            run(key, lambda read=load: read(asin), [])
        else:
            result[key] = []
            errors[key] = "无该板块访问权限"
    # 店铺经营数据（领星）只给管理员 —— 与 /api/cockpit、/api/store 同一道闸。
    if _is_admin():
        if store_source == "web":
            from app.services.data_gateway.store_boards import cached_for_asin
        else:
            from app.services.store_insights_service import cached_for_asin
        run("store", lambda: cached_for_asin(asin, marketplace),
            {"inventory": [], "profit": [], "inventory_synced_at": "", "profit_synced_at": ""})
        if result["store"].get("stale"):
            errors["store"] = result["store"]["stale"]
    result["errors"] = errors
    return result
