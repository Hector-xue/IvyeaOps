"""本机账号共用的资料、预览与操作回执。只挂在管理员路由下。"""

from __future__ import annotations
import asyncio
import json
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StrictBool

from app.core.errors import ServiceError
from app.core.security import require_user
from app.services.data_gateway import (
    ad_catalog,
    ad_tasks,
    member,
    operation_orders as orders,
    operation_window,
    sprite_terms,
)


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/data-sources/operations", dependencies=[Depends(private)])


@router.get("/strategy/{job}")
def strategy(job: str):
    return orders.strategy(job)


@router.get("/profile")
def profile(revision: str, shop: str, site: str, asin: str, msku: str, days: int = 7):
    return ad_catalog.profile(revision, shop, site, asin, msku, days)


class Terms(orders.Strict):
    site: str
    query: str
    reverse: StrictBool
    refresh: StrictBool = False


@router.post("/terms")
async def terms(body: Terms):
    return await sprite_terms.get(
        member.permission(member.SPRITE), body.query, body.site, reverse=body.reverse, force=body.refresh
    )


@router.get("/orders")
def history(revision: str):
    return orders.history(revision)


@router.post("/orders")
def prepare(body: orders.Proposal, actor: str = Depends(require_user)):
    return orders.preview(body, actor)


@router.post("/task/{tid}")
def task(tid: str, revision: str, choice: str = "", actor: str = Depends(require_user)):
    return orders.from_task(revision, tid, actor, choice)


class Receipt(orders.Strict):
    revision: str
    submitted: StrictBool
    note: str = Field(min_length=1, max_length=500)


@router.post("/orders/{oid}/receipt")
async def receipt(oid: str, body: Receipt, actor: str = Depends(require_user)):
    order = orders.reconcile(body.revision, oid, actor, body.submitted, body.note)
    if body.submitted and (tid := order["payload"].get("ticket")):
        await ad_tasks.change(body.revision, tid, "done", body.note, actor)
    return order


@router.post("/orders/{oid}/window")
async def window(oid: str, request: Request, actor: str = Depends(require_user)):
    origin = request.headers.get("origin", "")
    try:
        same = urlsplit(origin).netloc.lower() == request.headers.get("host", "").lower()
    except ValueError:
        same = False
    if not origin or (not same and origin not in request.app.state.allowed_origins):
        raise ServiceError(403, "请从工作台打开操作窗口")
    try:
        raw = await request.body()
        if len(raw) > 196608 or request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise ValueError
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise ServiceError(422, "无效的网页操作") from None
    return await asyncio.to_thread(operation_window.command, oid, actor, origin, payload)
