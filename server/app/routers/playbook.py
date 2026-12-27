"""Launch-playbook router — SSE streaming endpoint + history persistence.

只做 HTTP 这一层：参数校验、把生成事件编码成 SSE、历史的增删查。生成流程、报告、历史库
都在 ``app.services.playbook_report``（2026-12-08 解耦整改，见 docs/decisions/0062）。
The deliverable is a white-hat, on-site-only Amazon launch playbook.
"""
from __future__ import annotations

from typing import AsyncGenerator, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.security import require_user
from app.routers._report_history import delete_version, history_call
from app.routers._sse import encode as _encode, streaming_response
from app.services import playbook_report as svc

router = APIRouter()


# ── History ───────────────────────────────────────────────────────────────────

class HistoryEntryIn(BaseModel):
    id: str = ""
    expected_version: Optional[str] = None
    mode: str
    query: str
    marketplace: str
    price: str = ""
    cost: str = ""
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


# ── Generation (SSE) ──────────────────────────────────────────────────────────

class PlaybookReq(BaseModel):
    mode: str = "keyword"       # "keyword" | "asin"
    query: str
    marketplace: str = "US"
    price: str = ""             # target sale price (required by validation below)
    cost: str = ""              # optional unit cost estimate
    data_source: str = "sorftime"   # "sorftime" | "sellersprite"
    # 交叉验证：另外再比对哪几家（含不含主数据源都行，去重后不足两家就不做）
    cross_sources: List[str] = []
    agent: str = ""                 # 写报告的智能体；"" = 跟随全局（系统配置 → 智能体）


def _run(req: PlaybookReq) -> AsyncGenerator[str, None]:
    return _encode(svc.playbook_events(req.mode, req.query, req.marketplace, req.price, req.cost,
                                       req.data_source, req.cross_sources, agent=req.agent))


@router.post("/generate")
async def generate_playbook(
    req: PlaybookReq,
    _user: str = Depends(require_user),
) -> StreamingResponse:
    if not req.query.strip():
        raise HTTPException(400, "query cannot be empty")
    if req.mode not in ("keyword", "asin"):
        raise HTTPException(400, "mode must be keyword or asin")
    if not req.price.strip():
        raise HTTPException(400, "price cannot be empty")
    try:
        req.data_source = svc.normalize_data_source(req.data_source)
        from app.services.insight.jobs import clean_agent
        req.agent = clean_agent(req.agent)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return streaming_response(_run(req))
