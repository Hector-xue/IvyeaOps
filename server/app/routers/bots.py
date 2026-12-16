"""Bot 中控台接口。逻辑在 services/bots（见 ADR-0080）。门和自动化页一样：「智能体会话」板块。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.security import require_user_info
from app.services import file_preview
from app.services.bots import service as svc

router = APIRouter()


class MissionBody(BaseModel):
    goal: str = Field(min_length=1, max_length=6000)
    auto_start: bool = False


class CardBody(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    goal: Optional[str] = Field(default=None, max_length=6000)
    accept: Optional[List[str]] = Field(default=None, max_length=20)
    deps: Optional[List[str]] = Field(default=None, max_length=30)
    assignee: Optional[str] = Field(default=None, max_length=40)
    write: Optional[bool] = None


class ReplyBody(BaseModel):
    action: str = Field(max_length=20)
    text: str = Field(default="", max_length=2000)
    bot: str = Field(default="", max_length=40)


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class RosterBody(BaseModel):
    role: Optional[str] = Field(default=None, max_length=60)
    enabled: Optional[bool] = None


# ── 名册 ─────────────────────────────────────────────────────────────────────

@router.get("/roster")
def roster(fresh: int = Query(0), info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.get_roster(fresh=bool(fresh), principal=info)


@router.put("/roster/{bot_id}")
def roster_set(bot_id: str, body: RosterBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    if info.get("role") != "admin":
        from app.core.errors import ServiceError
        raise ServiceError(status_code=403, detail="只有管理员能改名册")
    return {"ok": True, "pref": svc.set_roster(bot_id, body.role, body.enabled)}


# ── 工作单 ───────────────────────────────────────────────────────────────────

@router.get("/missions")
def missions(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.list_missions(info)


@router.post("/missions")
async def mission_create(body: MissionBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.create(body.goal, info, auto_start=body.auto_start)


@router.get("/missions/{mid}")
def mission_get(mid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.get(mid, info)


@router.get("/missions/{mid}/events")
async def mission_events(mid: str, after: int = Query(0, ge=0), wait: float = Query(0, ge=0, le=25),
                         card: str = Query("", max_length=20),
                         info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.events(mid, info, after, wait, card)


@router.delete("/missions/{mid}")
async def mission_delete(mid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.delete(mid, info)


@router.post("/missions/{mid}/followup")
async def mission_followup(mid: str, body: TextBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.followup(mid, body.text, info)


# ── 卡片 ─────────────────────────────────────────────────────────────────────

@router.post("/missions/{mid}/cards")
async def card_add(mid: str, body: CardBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.add_card(mid, body.model_dump(exclude_none=True), info)


@router.patch("/missions/{mid}/cards/{cid}")
async def card_edit(mid: str, cid: str, body: CardBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.edit_card(mid, cid, body.model_dump(exclude_none=True), info)


@router.delete("/missions/{mid}/cards/{cid}")
async def card_delete(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.delete_card(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/approve")
async def card_approve(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.approve_write(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/reply")
async def card_reply(mid: str, cid: str, body: ReplyBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.reply(mid, cid, body.text, body.action, info, bot=body.bot)


@router.get("/missions/{mid}/cards/{cid}/files")
def card_files(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.outputs(mid, cid, info)


@router.get("/missions/{mid}/cards/{cid}/preview")
def card_file_preview(mid: str, cid: str, rel: str = Query(..., max_length=500),
                      info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.output_preview(mid, cid, rel, info)


@router.get("/missions/{mid}/cards/{cid}/raw")
def card_file_raw(mid: str, cid: str, rel: str = Query(..., max_length=500), download: int = Query(1),
                  info: Dict[str, Any] = Depends(require_user_info)) -> FileResponse:
    """产出文件本体。download=0 只对图片 / PDF / 音视频 inline（同任务台那条规矩：不在自己的域上打开 HTML）。"""
    path = svc.output_file(mid, cid, rel, info)
    mime = file_preview.inline_mime(path.name) if not download else None
    if mime:
        return FileResponse(path, media_type=mime, headers={
            **file_preview.INLINE_HEADERS, "Content-Disposition": f"inline; filename*=UTF-8''{quote(path.name)}"})
    return FileResponse(path, media_type="application/octet-stream", filename=path.name[:200])


# 放最后：通配的 /{action} 要排在 /followup、/cards 这些具体路径后面，否则会先被它截走
_ACTIONS = {"start": svc.start, "pause": svc.pause, "cancel": svc.cancel, "replan": svc.replan,
            "continue": svc.continue_budget, "report": svc.report_now}


@router.post("/missions/{mid}/{action}")
async def mission_action(mid: str, action: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    fn = _ACTIONS.get(action)
    if fn is None:
        from app.core.errors import ServiceError
        raise ServiceError(status_code=404, detail="不认识的操作")
    return await fn(mid, info)
