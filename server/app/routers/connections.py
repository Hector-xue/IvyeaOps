"""连接中心：GET /api/connections · POST /api/connections/{id}/check

读状态对所有登录用户开放（自动化页的页头要显示这排状态点，只有名称、状态和一句
摘要，不含任何密钥）；真去探测只给管理员 —— 深查会花模型调用费、占领星配额。
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.security import require_admin, require_user
from app.services import connections as conn

router = APIRouter()


@router.get("/connections")
async def list_connections(_u: str = Depends(require_user)) -> Dict[str, Any]:
    snap = conn.snapshot()
    # 不挡这次请求：过期的在后台浅查，前端看到 checking 里有谁就过几秒再拉一次。
    conn.start_background_refresh(snap["stale"])
    return {"items": snap["items"], "checking": conn.checking()}


@router.get("/connections/sources")
async def list_sources(_u: str = Depends(require_user)) -> Dict[str, Any]:
    """全部数据源（内置 + 自己接的）：填没填、上次检查好不好、智能体怎么用得到。不含密钥。"""
    import asyncio

    from app.services import source_catalog
    # 和 /connections 一样：检查结果过期了就在后台浅查（市场数据只列工具清单，不花点），前端过几秒再拉
    stale = [c for c in conn.snapshot()["stale"] if c in ("market", "lingxing", "amazon")]
    conn.start_background_refresh(stale)
    return {"items": await asyncio.to_thread(source_catalog.catalog), "checking": conn.checking()}


# ── 数据源健康（接口契约 / 实测 / 运行时漂移，见 services/source_health.py、source_canary.py）──

def _health_view() -> Dict[str, Any]:
    """状态 + 每条问题能不能单独重新检查（接口清单类重比清单；每周实测覆盖到的接口只调它一个）。"""
    from app.services import source_canary, source_health
    st = source_health.status("sorftime")
    tools = source_canary.check_tools()
    for p in st["problems"]:
        p["recheck"] = p.get("kind") == "contract" or p.get("tool") in tools
    return st


@router.get("/connections/source-health")
async def source_health_status(_u: str = Depends(require_user)) -> Dict[str, Any]:
    return _health_view()


@router.post("/connections/source-health/check")
async def source_health_check(canary: bool = False, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    """立刻比一次接口清单（不花点）；canary=true 时再跑一次每周实测（约 30 点）。"""
    from app.services import source_canary, source_health
    if not source_health.configured("sorftime"):
        raise HTTPException(status_code=400, detail="还没配 Sorftime Key")
    await source_canary.check_contract("sorftime")
    if canary:
        await source_canary.run_canary("sorftime")
    return _health_view()


class _ProblemKey(BaseModel):
    key: str


@router.post("/connections/source-health/recheck")
async def source_health_recheck(body: _ProblemKey, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    """只重新检查一条（修完确认用）：接口清单类不花点，其余只真调这一个接口。"""
    from app.services import source_canary, source_health
    if not source_health.configured("sorftime"):
        raise HTTPException(status_code=400, detail="还没配 Sorftime Key")
    try:
        res = await source_canary.recheck("sorftime", body.key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**_health_view(), "result": res}


@router.post("/connections/source-health/fix")
async def source_health_fix(body: _ProblemKey, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    """让全局智能体改解析：备齐接口的真实返回和调用点，交给自动修复（隔离副本里改，人看过再合并）。
    这是用户自己点的，不受「报错时自动弹出修复」那个开关管。"""
    from app.services import source_fix
    try:
        return await source_fix.start(body.key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/connections/{cid}/check")
async def check_connection(cid: str, deep: bool = True, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    if cid not in conn.IDS:
        raise HTTPException(status_code=404, detail=f"没有这个连接：{cid}")
    return await conn.check(cid, deep=deep)

