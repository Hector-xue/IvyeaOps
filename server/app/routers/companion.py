"""原登录管理设备。移动端只得读取通用状态和解绑自身，无权执行工作台操作。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.core.security import current_session, require_admin
from app.services import companion_access as access, companion_events as events


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(_private)])


def _browser(request: Request, _: str = Depends(require_admin)):
    # main._user_context 已核对标记和当前 Cookie，管理端拒绝没有绑定标记的请求。
    if not request.headers.get("X-Ops-Context") or not current_session.get():
        raise HTTPException(409, "请从当前登录页面管理设备")
    if "authorization" in request.headers:
        raise HTTPException(403, "请仅使用网页登录管理设备")


def _mobile(request: Request):
    if "cookie" in request.headers:
        raise HTTPException(403, "通知客户端请勿携带网页登录信息")


def _bearer(request: Request, _=Depends(_mobile)):
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or not headers[0].startswith("Bearer "):
        raise HTTPException(401, "请先配对通知设备")
    return headers[0][7:]


@router.get("/devices")
def devices(_=Depends(_browser)):
    return access.devices()


@router.post("/pair")
def pair(_=Depends(_browser)):
    return access.issue()


@router.delete("/pair")
def cancel_pair(_=Depends(_browser)):
    return access.cancel_pair()


@router.delete("/devices/{device_id}")
def remove(device_id: str, _=Depends(_browser)):
    return access.remove(device_id)


async def _exchange_body(request: Request, _=Depends(_mobile)):
    # 不把配对码交给会在校验错误中回显输入的自动校验器。
    if "authorization" in request.headers:
        raise HTTPException(403, "请只提交配对码和设备名")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(422, "请提交 JSON")
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > 2048:
            raise HTTPException(413, "请求过大")
        raw.extend(block)
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict) or set(body) != {"code", "name"}:
        raise HTTPException(422, "请提交配对码和设备名")
    return body


@router.post("/exchange")
def exchange(body=Depends(_exchange_body)):
    return access.exchange(body["code"], body["name"])


@router.get("/feed")
def feed(token: str = Depends(_bearer)):
    _, principal = access.identify(token)
    items = events.snapshot(principal)
    # 查询期间原登录或该手机均可能已撤销。缓存命中同样重新核对。
    device, _ = access.identify(token, touch=True)
    return {**device, "events": items}


@router.post("/disconnect")
def disconnect(token: str = Depends(_bearer)):
    access.identify(token, disconnect=True)
    return {"ok": True}
