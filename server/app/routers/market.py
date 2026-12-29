"""Market research router — SSE streaming endpoint + history persistence.

只做 HTTP 这一层：参数校验、把调研事件编码成 SSE、历史的增删查。调研流程、数据源选择、
报告生成、历史库都在 ``app.services.market_research``（2026-12-08 解耦整改，见
docs/decisions/0062）。
"""
from __future__ import annotations

from typing import AsyncGenerator, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.security import require_user
from app.routers._report_history import delete_version, history_call
from app.routers._sse import encode as _encode, streaming_response
from app.services import market_research as svc

router = APIRouter()

# ── History ───────────────────────────────────────────────────────────────────

class HistoryEntryIn(BaseModel):
    id: str = ""
    expected_version: Optional[str] = None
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
    return history_call(svc.list_history)


@router.post("/history")
def add_history(entry: HistoryEntryIn, _user: str = Depends(require_user)) -> dict:
    return history_call(svc.write_history, **entry.model_dump())


@router.delete("/history/{entry_id}")
def delete_history_entry(entry_id: str, _user: str = Depends(require_user), request: Request = None) -> dict:
    return history_call(svc.delete_history, entry_id, delete_version(request))


@router.delete("/history")
def clear_history(_user: str = Depends(require_user), request: Request = None) -> dict:
    return history_call(svc.clear_history, delete_version(request))


# ── Research (SSE) ────────────────────────────────────────────────────────────

class ResearchReq(BaseModel):
    mode: str = "keyword"       # "keyword" | "asin"
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"   # "sorftime" | "sellersprite"
    # 交叉验证：另外再比对哪几家（含不含主数据源都行，去重后不足两家就不做）
    cross_sources: List[str] = []
    agent: str = ""                 # 写报告的智能体；"" = 跟随全局（系统配置 → 智能体）


def _run_research(req: ResearchReq) -> AsyncGenerator[str, None]:
    return _encode(svc.research_events(req.mode, req.query, req.marketplace, req.data_source, req.cross_sources,
                                           agent=req.agent))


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
        from app.services.insight.jobs import clean_agent
        req.agent = clean_agent(req.agent)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return streaming_response(_run_research(req))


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
