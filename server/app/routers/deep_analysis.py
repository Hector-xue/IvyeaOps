"""Deep Analysis router — 5 diagnostic tools backed by Sorftime（Sorftime 配好时走 insight 统一报告引擎）.

只做 HTTP 这一层；业务逻辑和历史库在 ``app.services.deep_analysis``（2026-12-08 解耦整改，
见 docs/decisions/0062）。
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.security import require_user
from app.routers._report_history import history_call
from app.routers._sse import encode, streaming_response
from app.services import deep_analysis as svc

router = APIRouter(dependencies=[Depends(require_user)])


@router.get("/history")
def get_history(_user: str = Depends(require_user)) -> List[dict]:
    return history_call(svc.list_history)


@router.delete("/history/{entry_id}")
def delete_history_entry(entry_id: str, _user: str = Depends(require_user)) -> dict:
    return history_call(svc.delete_history, entry_id)


# ── Request / Response models ─────────────────────────────────────────────

class KeywordReq(BaseModel):
    keyword: str = Field(..., min_length=1, description="关键词")
    country: str = Field("US", description="站点代码")
    asin: str = Field("", description="可选：对标 ASIN")


class CompetitorReq(BaseModel):
    asin: str = Field(..., min_length=1, description="目标 ASIN")
    country: str = Field("US", description="站点代码")
    time_type: str = Field("lately", description="时间类型: lately/week/month")
    time_value: str = Field("7", description="时间值")


class TrafficReq(BaseModel):
    asin: str = Field(..., min_length=1, description="目标 ASIN")
    country: str = Field("US", description="站点代码")


class ReviewsReq(BaseModel):
    asin: str = Field(..., min_length=1, description="目标 ASIN")
    country: str = Field("US", description="站点代码")
    marketplace: str = Field("US", description="站点（兼容字段）")


class ListingRewriteReq(BaseModel):
    asins: list[str] = Field(..., min_length=1, description="ASIN 列表")
    marketplace: str = Field("US", description="站点")
    fields: list[str] = Field(
        default=["title", "bullets"],
        description="要改写的字段: title, bullets, description, qa"
    )
    style: str = Field("professional", description="改写风格")


# ── 1~3. 结构化工具 ──────────────────────────────────────────────────────

@router.post("/keyword")
async def keyword_competition(req: KeywordReq) -> dict:
    """关键词竞争格局分析，返回 Top ASIN、集中度、可进入性评估。"""
    return await svc.keyword_competition(req.keyword, req.country, req.asin)


@router.post("/competitor")
async def competitor_lookup(req: CompetitorReq) -> dict:
    """竞品 ASIN 流量词反查，返回关键词信号、排名演变、健康分级。"""
    return await svc.competitor_lookup(req.asin, req.country, req.time_type, req.time_value)


@router.post("/traffic")
async def traffic_diagnosis(req: TrafficReq) -> dict:
    """ASIN 流量下跌根因分析，自动识别异常窗口并逐层拆因。"""
    return await svc.traffic_diagnosis(req.asin, req.country)


# ── 4~5. 流式工具（SSE）──────────────────────────────────────────────────

@router.post("/reviews")
async def review_clustering(req: ReviewsReq) -> StreamingResponse:
    """评论聚类分析 — 差评差异化成因识别与修复建议。SSE 流式返回。"""
    return streaming_response(encode(svc.review_events(req.asin, req.country)))


@router.post("/listing-rewrite")
async def listing_rewrite(req: ListingRewriteReq) -> StreamingResponse:
    """批量 Listing 改写 — 多 ASIN 标题/五点/QA 批量生成。SSE 流式返回。"""
    return streaming_response(encode(svc.listing_rewrite_events(req.asins, req.marketplace, req.fields, req.style)))
