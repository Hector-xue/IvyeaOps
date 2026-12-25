"""数字员工名册与新品上市。所有控制动作限定管理员及工作单原创建人。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StrictBool

from app.core.security import require_admin
from app.services.digital import daily, launch, production

router = APIRouter()


@router.get("")
def overview(actor: str = Depends(require_admin)):
    return {**daily.overview(), "reports": production.reports(), "actor": actor}


@router.post("/team")
def install():
    return daily.install()


class Schedule(BaseModel):
    enabled: StrictBool


@router.post("/schedule")
def schedule(body: Schedule):
    return daily.schedule(body.enabled)


@router.post("/check")
def check():
    daily.run(force=True)
    return daily.overview()


@router.post("/launch")
async def create(body: launch.Launch, actor: str = Depends(require_admin)):
    return await launch.create(actor, body)


@router.post("/launch/{mid}")
async def advance(mid: str, body: launch.Action, actor: str = Depends(require_admin)):
    return await launch.act(mid, actor, body)
