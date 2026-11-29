"""我的店铺 · 利润 / 库存。和 /api/cockpit 一样挂 require_admin：都是自家店铺经营数据。"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import require_admin
from app.services import lingxing_service as _gw
from app.services import store_insights_service as _svc

logger = logging.getLogger("ivyea.routers.store_insights")
router = APIRouter(dependencies=[Depends(require_admin)])


def _sids(raw: Optional[str]) -> Optional[List[int]]:
    if not raw:
        return None
    out = [s.strip() for s in raw.replace("，", ",").split(",") if s.strip()]
    return [int(s) for s in out if s.lstrip("-").isdigit()] or None


@router.get("/inventory")
async def inventory(sids: str = "", target_days: int = 60, warn_days: int = 21,
                    force: bool = False) -> Dict[str, Any]:
    """FBA 库存 + 断货预警 + 补货建议（估算）。"""
    try:
        return await _svc.inventory(_sids(sids), target_days=target_days,
                                    warn_days=warn_days, force=force)
    except (_gw.LingXingError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/profit")
async def profit(sids: str = "", days: int = 7, force: bool = False) -> Dict[str, Any]:
    """按 ASIN 的毛利（领星利润报表口径），近 1~7 天。"""
    try:
        return await _svc.profit(_sids(sids), days=days, force=force)
    except (_gw.LingXingError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
