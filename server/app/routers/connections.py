"""连接中心：GET /api/connections · POST /api/connections/{id}/check

读状态对所有登录用户开放（自动化页的页头要显示这排状态点，只有名称、状态和一句
摘要，不含任何密钥）；真去探测只给管理员 —— 深查会花模型调用费、占领星配额。
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import require_admin, require_user
from app.services import connections as conn

router = APIRouter()


@router.get("/connections")
async def list_connections(_u: str = Depends(require_user)) -> Dict[str, Any]:
    snap = conn.snapshot()
    # 不挡这次请求：过期的在后台浅查，前端看到 checking 里有谁就过几秒再拉一次。
    conn.start_background_refresh(snap["stale"])
    return {"items": snap["items"], "checking": conn.checking()}


# ── 数据源健康（接口契约 / 金丝雀 / 运行时漂移，见 services/source_health.py、source_canary.py）──

@router.get("/connections/source-health")
async def source_health_status(_u: str = Depends(require_user)) -> Dict[str, Any]:
    from app.services import source_health
    return source_health.status("sorftime")


@router.post("/connections/source-health/check")
async def source_health_check(canary: bool = False, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    """立刻比一次接口清单（不花点）；canary=true 时再跑一次金丝雀（约 30 点）。"""
    from app.services import source_canary, source_health
    if not source_health.configured("sorftime"):
        raise HTTPException(status_code=400, detail="还没配 Sorftime Key")
    await source_canary.check_contract("sorftime")
    if canary:
        await source_canary.run_canary("sorftime")
    return source_health.status("sorftime")


@router.post("/connections/{cid}/check")
async def check_connection(cid: str, deep: bool = True, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    if cid not in conn.IDS:
        raise HTTPException(status_code=404, detail=f"没有这个连接：{cid}")
    return await conn.check(cid, deep=deep)

