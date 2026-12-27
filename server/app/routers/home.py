"""Home dashboard router — competitor / own-ASIN watchlist + snapshots + alerts.

只做 HTTP 这一层：解析参数、鉴权、调业务层、回响应。建表、取数、比较、记录、
回填都在 ``app.services.watchlist``（2026-12-08 解耦整改，见 docs/decisions/0062）。
Agent 工具、自动化、收件箱直接调业务层，不经过这里。
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.security import require_user
from app.services.watchlist import asins, auto_record, category as category_svc, keywords, market

router = APIRouter()


# ── Watchlist CRUD ────────────────────────────────────────────────────────────

class WatchIn(BaseModel):
    asin: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    kind: str = "competitor"          # "competitor" | "own"
    label: str = ""


@router.get("/watch")
def list_watch(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    return asins.list_watch(data_source)


@router.post("/watch")
def add_watch(item: WatchIn, _user: str = Depends(require_user)) -> dict:
    return asins.add_watch(item.asin, item.marketplace, item.data_source, item.kind, item.label)


@router.delete("/watch/{wid}")
def delete_watch(wid: str, _user: str = Depends(require_user)) -> dict:
    return asins.delete_watch(wid)


class PulseReq(BaseModel):
    asin: str
    marketplace: str = "US"
    data_source: str = "sorftime"


@router.post("/pulse")
async def pulse(req: PulseReq, _user: str = Depends(require_user)) -> dict:
    return await asins.pulse(req.asin, req.marketplace, req.data_source)


@router.get("/watch-snapshots")
def watch_snapshots(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    return asins.watch_snapshots(data_source)


@router.get("/alerts")
def alerts(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    return asins.alerts(data_source)


# ── Category dashboard ────────────────────────────────────────────────────────

class CategoryReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    mode: str = "category"        # "category" | "keyword"


@router.post("/category")
async def category(req: CategoryReq, _user: str = Depends(require_user)) -> dict:
    return await category_svc.analyze(req.query, req.marketplace, req.data_source, req.mode)


@router.get("/category-result")
def category_result(
    query: str, marketplace: str = "US", mode: str = "category",
    data_source: str = "sorftime", _user: str = Depends(require_user),
) -> dict:
    return category_svc.cached_result(query, marketplace, mode, data_source)


# ── Market (大盘) traffic: watchlist + daily series + recording ───────────────

class MarketWatchIn(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    label: str = ""


@router.get("/market-watch")
def list_market_watch(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    return market.list_market_watch(data_source)


@router.post("/market-watch")
async def add_market_watch(item: MarketWatchIn, _user: str = Depends(require_user)) -> dict:
    return await market.add_market_watch(item.query, item.marketplace, item.data_source, item.label)


@router.delete("/market-watch/{mid:path}")
def delete_market_watch(mid: str, _user: str = Depends(require_user)) -> dict:
    return market.delete_market_watch(mid)


@router.get("/market-series")
def market_series(
    query: str, marketplace: str = "US", data_source: str = "sorftime",
    _user: str = Depends(require_user),
) -> dict:
    return market.market_series(query, marketplace, data_source)


class AutoRecordIn(BaseModel):
    enabled: bool


@router.get("/auto-record")
def get_auto_record(_user: str = Depends(require_user)) -> dict:
    """后台每日记录（ASIN 监控 + 大盘）开没开。"""
    return {"enabled": auto_record.enabled()}


@router.put("/auto-record")
def put_auto_record(body: AutoRecordIn, _user: str = Depends(require_user)) -> dict:
    """开 / 关后台每日记录。清单谁都能加，停不停它也一样谁都能点。"""
    from app.services import automation_steps
    automation_steps.invalidate()           # 自动化页「ASIN 异动」的状态跟着变
    return {"enabled": auto_record.set_enabled(body.enabled)}


@router.post("/market-record")
async def market_record(data_source: str = "sorftime", _user: str = Depends(require_user)) -> dict:
    """Manual 'record now' — also suitable for an external cron / systemd timer."""
    return await market.run_due_recordings(data_source)


class BackfillReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"


class DailyBackfillReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    category: str = ""          # ASIN / nodeId / category name to resolve the node
    days: int = 31


@router.post("/market-daily-backfill")
async def market_daily_backfill(req: DailyBackfillReq, _user: str = Depends(require_user)) -> dict:
    return await market.daily_backfill(req.query, req.marketplace, req.data_source, req.category, req.days)


@router.post("/market-backfill")
async def market_backfill(req: BackfillReq, _user: str = Depends(require_user)) -> dict:
    return await market.backfill_history(req.query, req.marketplace, req.data_source)


# ── Keyword watchlist (server-side, synced across devices, cache-first) ───────

class KeywordIn(BaseModel):
    keyword: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    label: str = ""


@router.get("/keywords")
def list_keywords(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    return keywords.list_keywords(data_source)


@router.post("/keyword")
def add_keyword(item: KeywordIn, _user: str = Depends(require_user)) -> dict:
    return keywords.add_keyword(item.keyword, item.marketplace, item.data_source, item.label)


@router.delete("/keyword/{kid:path}")
def delete_keyword(kid: str, _user: str = Depends(require_user)) -> dict:
    return keywords.delete_keyword(kid)


class KeywordPulseReq(BaseModel):
    keyword: str
    marketplace: str = "US"
    data_source: str = "sorftime"


@router.post("/keyword-pulse")
async def keyword_pulse(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    return await keywords.keyword_pulse(req.keyword, req.marketplace, req.data_source)


@router.post("/keyword-extends")
async def keyword_extends(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    return await keywords.refresh_extends(req.keyword, req.marketplace, req.data_source)


@router.get("/keyword-extends")
def keyword_extends_cached(
    keyword: str, marketplace: str = "US", data_source: str = "sorftime",
    _user: str = Depends(require_user),
) -> dict:
    return keywords.cached_extends(keyword, marketplace, data_source)


@router.post("/keyword-extends-sales")
async def keyword_extends_sales(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    return await keywords.extends_sales_evidence(req.keyword, req.marketplace, req.data_source)
