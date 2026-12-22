"""管理员业务入口。外部取图仅凭项目中单张已核对成图的临时随机令牌。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.core.security import require_admin
from app.services.commerce import assets
from app.services.listing import publishing as service

router = APIRouter(prefix="/projects/{project_id}/publish", dependencies=[Depends(require_admin)])
media = APIRouter()


class Confirm(BaseModel):
    confirmation: str = Field(max_length=100)
    note: str = Field("", max_length=1000)


@router.get("")
def options(project_id: str, order_id: str = ""):
    return service.options(project_id, order_id)


@router.get("/fields")
def fields(project_id: str, sid: str, name: str = "", product_type: str = ""):
    return service.definition(project_id, sid, name, product_type)


@router.post("/preview")
def preview(project_id: str, body: service.Draft, actor: str = Depends(require_admin)):
    return service.preview(project_id, body, actor)


@router.post("/{order_id}/submit")
def submit(project_id: str, order_id: str, body: Confirm, actor: str = Depends(require_admin)):
    return service.submit(project_id, order_id, actor, body.confirmation)


@router.post("/{order_id}/check")
def check(project_id: str, order_id: str):
    return service.check(project_id, order_id)


@router.post("/{order_id}/restore-preview")
def restore_preview(project_id: str, order_id: str, actor: str = Depends(require_admin)):
    return service.restore_preview(project_id, order_id, actor)


@router.post("/{order_id}/reconcile")
def reconcile(project_id: str, order_id: str, body: Confirm, actor: str = Depends(require_admin)):
    return service.reconcile(project_id, order_id, actor, body.confirmation, body.note)


@media.get("/listing-media/{token}")
def image(token: str):
    data, media_type = assets.load(token, public=True)
    return Response(data, media_type=media_type, headers={"Cache-Control": "private, no-store",
                                                         "X-Content-Type-Options": "nosniff"})
