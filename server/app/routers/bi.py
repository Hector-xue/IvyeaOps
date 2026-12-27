"""经营分析（BI）。挂 require_admin：和 /api/cockpit、/api/store 一样是自家店铺经营数据。

经营报表只读所选来源的本地快照。网页日表的补齐与刷新由工作台任务处理。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.core import hub_settings as _hs
from app.core.security import require_admin
from app.services.data_gateway import performance
from app.services.bi import ownership, query as _q
from app.services.bi import sync as _sync

logger = logging.getLogger("ivyea.routers.bi")


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(require_admin), Depends(_private)])

_bg: "asyncio.Task | None" = None


def _sids(raw: Optional[str]) -> Optional[List[int]]:
    return _q.parse_sids(raw)


@router.get("/status")
async def status(source: Literal["api", "web"] = "api", revision: str = "",
                 actor: str = Depends(require_admin)) -> Dict[str, Any]:
    # 仅用于隔离客户端筛选偏好，避免在存储键中留下明文用户标识。服务端授权仍由依赖检查。
    actor_id = ownership.digest(["bi", actor])
    if source == "web":
        return {**await asyncio.to_thread(performance.status, revision), "actor_id": actor_id}
    if revision:
        raise HTTPException(422, "请核对经营数据来源")
    # 服务刚重启时连接状态是「未知」：页面会把「领星连不上」误当成「还没开启」。
    # 未知时就地探测一次（只换令牌，有缓存就不发请求），最多等 6 秒。
    from app.services import lingxing_openapi as lo
    from app.services import lingxing_service as lx

    if lo.is_configured() and lx.is_master_enabled() and lo.connection_state().get("ok") is None:
        try:
            await asyncio.wait_for(lo.check_connection(), timeout=6)
        except asyncio.TimeoutError:
            pass
    return {**_sync.status(), "actor_id": actor_id}


class SyncBody(BaseModel):
    #: true = 顺便把自动同步打开（页面上「开启自动同步」那个按钮）
    enable: bool = False


@router.post("/sync")
async def sync_now(body: SyncBody) -> Dict[str, Any]:
    """立刻跑一轮（后台跑，接口马上返回；页面轮询 /status 看进度）。"""
    global _bg
    current = _sync.status()  # 核实归属后才能修改同步设置或启动后台任务
    if body.enable:
        _hs.save({"bi_sync_enabled": True})
        current["enabled"] = True
    if _bg is None or _bg.done():
        _bg = asyncio.create_task(_sync.sync_once(trigger="manual"))
    return {"ok": True, "status": current}


def _range(start, end, source, revision, raw_ids):
    business_end = ""
    if not start or not end:
        from datetime import timedelta
        from app.services.bi import business_time, warehouse
        stores = (performance.status(revision)["stores"] if source == "web" else warehouse.stores().values())
        ids = _sids(raw_ids)
        selected = [s for s in stores if not ids or s["sid"] in ids]
        business_end = (business_time.today(selected) - timedelta(days=1)).isoformat()
    return _q.parse_range(start, end, business_end=business_end)


@router.get("/overview")
def overview(
    start: str = "",
    end: str = "",
    sids: str = "",
    compare: bool = True,
    source: Literal["api", "web"] = "api",
    revision: str = "",
    scope_id: str = "",
) -> Dict[str, Any]:
    s, e = _range(start, end, source, revision, sids)
    with performance.source(source, revision, s, e, scope_id=scope_id):
        return _q.overview(s, e, _sids(sids), compare=compare)


@router.get("/table")
def table(
    dim: str = "asin",
    start: str = "",
    end: str = "",
    sids: str = "",
    sort: str = "amount",
    desc: bool = True,
    limit: int = 200,
    offset: int = 0,
    q: str = "",
    compare: bool = True,
    source: Literal["api", "web"] = "api",
    revision: str = "",
    scope_id: str = "",
) -> Dict[str, Any]:
    if dim not in _q.DIMS:
        raise HTTPException(400, f"dim 只能是 {', '.join(sorted(_q.DIMS))}")
    s, e = _range(start, end, source, revision, sids)
    with performance.source(source, revision, s, e, scope_id=scope_id):
        return _q.table(dim, s, e, _sids(sids), sort=sort, desc=desc, limit=limit, offset=offset, q=q, compare=compare)


@router.get("/export")
def export(
    dim: str = "asin",
    start: str = "",
    end: str = "",
    sids: str = "",
    sort: str = "amount",
    q: str = "",
    compare: bool = True,
    source: Literal["api", "web"] = "api",
    revision: str = "",
    scope_id: str = "",
    desc: bool = True,
) -> Response:
    if dim not in _q.DIMS:
        raise HTTPException(400, f"dim 只能是 {', '.join(sorted(_q.DIMS))}")
    s, e = _range(start, end, source, revision, sids)
    with performance.source(source, revision, s, e, scope_id=scope_id):
        body = _q.export_csv(dim, s, e, _sids(sids), sort=sort, desc=desc, q=q, compare=compare)
    name = f"bi-{dim}-{s}_{e}.csv"
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Cache-Control": "private, no-store", "Content-Disposition": f'attachment; filename="{name}"'},
    )
