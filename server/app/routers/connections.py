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


@router.post("/connections/{cid}/check")
async def check_connection(cid: str, deep: bool = True, _u: str = Depends(require_admin)) -> Dict[str, Any]:
    if cid not in conn.IDS:
        raise HTTPException(status_code=404, detail=f"没有这个连接：{cid}")
    return await conn.check(cid, deep=deep)
