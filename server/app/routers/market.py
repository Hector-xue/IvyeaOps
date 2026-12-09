"""Market research router — SSE streaming endpoint + history persistence.

只做 HTTP 这一层：参数校验、把调研事件编码成 SSE、历史的增删查。调研流程、数据源选择、
报告生成、历史库都在 ``app.services.market_research``（2026-12-08 解耦整改，见
docs/decisions/0062）。
"""
from __future__ import annotations

import json
from typing import Any, AsyncGenerator, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.security import require_user
from app.services import market_research as svc

router = APIRouter()

# SSE comment line; clients ignore it but it keeps proxy/browser idle
# timers from killing the connection while we wait on slow CLI runners.
_SSE_HEARTBEAT = ":hb\n\n"


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def _encode(events: AsyncGenerator[Any, None]) -> AsyncGenerator[str, None]:
    """调研事件 → SSE 文本。

    **finally 里必须显式关掉内层**：外层生成器被关闭（用户点了停止 / 关了页面）时，
    Python 不会替你关它正在迭代的内层异步生成器 —— 内层要等垃圾回收才收尾，
    还在跑的采集和交叉验证就会继续烧接口额度。
    """
    try:
        async for ev in events:
            yield _SSE_HEARTBEAT if ev is svc.HEARTBEAT else _sse(ev)
    finally:
        await events.aclose()


# ── History ───────────────────────────────────────────────────────────────────

class HistoryEntryIn(BaseModel):
    id: str = ""
    mode: str
    query: str
    marketplace: str
    provider: str = ""
    data_source: str = "sorftime"
    elapsed_s: float = 0.0
    ts: int
    report: str = ""


@router.get("/history")
def get_history(_user: str = Depends(require_user)) -> List[dict]:
    return svc.list_history()


@router.post("/history")
def add_history(entry: HistoryEntryIn, _user: str = Depends(require_user)) -> dict:
    return {"id": svc.save_history(
        mode=entry.mode, query=entry.query, marketplace=entry.marketplace,
        provider=entry.provider, data_source=entry.data_source, elapsed_s=entry.elapsed_s, ts=entry.ts,
        report=entry.report, entry_id=entry.id)}


@router.delete("/history/{entry_id}")
def delete_history_entry(entry_id: str, _user: str = Depends(require_user)) -> dict:
    return svc.delete_history(entry_id)


@router.delete("/history")
def clear_history(_user: str = Depends(require_user)) -> dict:
    return svc.clear_history()


# ── Research (SSE) ────────────────────────────────────────────────────────────

class ResearchReq(BaseModel):
    mode: str = "keyword"       # "keyword" | "asin"
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"   # "sorftime" | "sellersprite"
    # 交叉验证：另外再比对哪几家（含不含主数据源都行，去重后不足两家就不做）
    cross_sources: List[str] = []


def _run_research(req: ResearchReq) -> AsyncGenerator[str, None]:
    return _encode(svc.research_events(req.mode, req.query, req.marketplace, req.data_source, req.cross_sources))


@router.post("/research")
async def market_research(
    req: ResearchReq,
    _user: str = Depends(require_user),
) -> StreamingResponse:
    if not req.query.strip():
        raise HTTPException(400, "query cannot be empty")
    if req.mode not in ("keyword", "asin"):
        raise HTTPException(400, "mode must be keyword or asin")
    try:
        req.data_source = svc.normalize_data_source(req.data_source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return StreamingResponse(
        _run_research(req),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── Pulse endpoint (lightweight: keyword_detail + keyword_trend only) ─────────

class PulseReq(BaseModel):
    keyword: str
    marketplace: str = "US"


@router.post("/pulse")
async def market_pulse(req: PulseReq, _user: str = Depends(require_user)) -> dict:
    """Fetch keyword_detail + keyword_trend for a single keyword.
    Returns a flat dict with the key metrics — fast (~2-4s, 2 concurrent calls).
    """
    if not req.keyword.strip():
        raise HTTPException(400, "keyword cannot be empty")
    return await svc.keyword_pulse(req.keyword, req.marketplace)
