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


class AttachmentBody(BaseModel):
    kind: str = Field(default="doc", max_length=10)
    name: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=80_000)
    video: str = Field(default="", max_length=20)


class MissionBody(BaseModel):
    reasoning_effort: str = Field(default="adaptive", max_length=16)
    goal: str = Field(min_length=1, max_length=6000)
    auto_start: bool = False
    attachments: List[AttachmentBody] = Field(default_factory=list, max_length=6)
    workspace: str = Field(default="", max_length=500)
    confirm_prompts: bool = False
    #: 从任务台的一段对话做成的：那条会话的 id（记成「谁要的 = 任务台」）
    from_session: str = Field(default="", max_length=120)
    from_console: bool = False


class CardBody(BaseModel):
    reasoning_effort: Optional[str] = Field(default=None, max_length=16)
    title: Optional[str] = Field(default=None, max_length=200)
    goal: Optional[str] = Field(default=None, max_length=6000)
    accept: Optional[List[str]] = Field(default=None, max_length=20)
    deps: Optional[List[str]] = Field(default=None, max_length=30)
    assignee: Optional[str] = Field(default=None, max_length=40)
    write: Optional[bool] = None
    race: Optional[List[str]] = Field(default=None, max_length=3)
    step_approve: Optional[bool] = None


class PermissionBody(BaseModel):
    id: str = Field(max_length=80)
    decision: str = Field(max_length=10)


class LineComment(BaseModel):
    file: str = Field(default="", max_length=400)
    line: int = Field(default=0, ge=0)
    start_line: Optional[int] = Field(default=None, ge=1)
    side: str = Field(default="new", pattern="^(old|new)$")
    text: str = Field(default="", max_length=1000)


class CommentsBody(BaseModel):
    expected_commit: str = Field(default="", max_length=80)
    comments: List[LineComment] = Field(default_factory=list, max_length=60)
    text: str = Field(default="", max_length=2000)


class TriggerBody(BaseModel):
    kind: str = Field(max_length=10)
    name: str = Field(default="", max_length=60)
    goal: str = Field(default="", max_length=6000)
    cron: str = Field(default="", max_length=100)
    auto_start: bool = True
    workspace: str = Field(default="", max_length=500)
    confirm_prompts: bool = False


class TriggerPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=60)
    goal: Optional[str] = Field(default=None, max_length=6000)
    cron: Optional[str] = Field(default=None, max_length=100)
    enabled: Optional[bool] = None
    auto_start: Optional[bool] = None
    confirm_prompts: Optional[bool] = None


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


class MemoryBody(BaseModel):
    text: str = Field(min_length=1, max_length=600)


@router.get("/roster/{bot_id}/memory")
def memory_list(bot_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.memory_list(bot_id, info)


@router.post("/roster/{bot_id}/memory")
def memory_add(bot_id: str, body: MemoryBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.memory_add(bot_id, body.text, info)


@router.post("/roster/{bot_id}/memory/tidy")
def memory_tidy(bot_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.memory_tidy(bot_id, info)


@router.delete("/roster/{bot_id}/memory")
def memory_clear(bot_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.memory_clear(bot_id, info)


@router.delete("/roster/{bot_id}/memory/{item_id}")
def memory_remove(bot_id: str, item_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.memory_remove(bot_id, item_id, info)


@router.post("/roster/{bot_id}/home")
def open_home(bot_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """这个人和这个 Bot 的固定对话（任务台里的一条会话）：没有就开一条。"""
    return svc.open_home(bot_id, info)


class PersonaBody(BaseModel):
    name: Optional[str] = Field(default=None, max_length=40)
    role: Optional[str] = Field(default=None, max_length=120)
    brief: Optional[str] = Field(default=None, max_length=1200)
    engine: Optional[str] = Field(default=None, max_length=40)


def _admin(info: Dict[str, Any]) -> None:
    if info.get("role") != "admin":
        from app.core.errors import ServiceError
        raise ServiceError(status_code=403, detail="只有管理员能改名册")


@router.get("/personas/templates")
def persona_templates(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.persona_templates()


@router.post("/personas")
def persona_create(body: PersonaBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _admin(info)
    return svc.create_persona(body.name or "", body.role or "", body.brief or "", body.engine or "")


@router.patch("/personas/{pid}")
def persona_update(pid: str, body: PersonaBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _admin(info)
    return svc.update_persona(pid, body.model_dump(exclude_none=True))


@router.delete("/personas/{pid}")
def persona_delete(pid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    _admin(info)
    return svc.delete_persona(pid)


# ── 工作单 ───────────────────────────────────────────────────────────────────

class ManagerBody(BaseModel):
    business: bool = Field(default=False, strict=True)
    public_research: bool = Field(default=False, strict=True)
    public_query: str = Field(default="", max_length=160, strict=True)
    goal: str = Field(min_length=1, max_length=6000)
    workspace: str = Field(default="", max_length=500)
    reasoning_effort: str = Field(default="adaptive", max_length=16)
    attachments: List[AttachmentBody] = Field(default_factory=list, max_length=6)
    leader: str = Field(default="", max_length=60)
    executor: str = Field(default="", max_length=60)


class ManagerAction(BaseModel):
    action: str = Field(max_length=16)
    revision: int = Field(ge=1, strict=True)
    decision: str = Field(default="", max_length=20)
    text: str = Field(default="", max_length=6000)


@router.post("/manager")
async def manager_create(body: ManagerBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.create_manager(info, **body.model_dump())


@router.post("/missions/{mid}/manager")
async def manager_command(mid: str, body: ManagerAction, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.manager_command(mid, info, **body.model_dump())


@router.get("/missions")
def missions(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.list_missions(info)


@router.post("/missions")
async def mission_create(body: MissionBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import external
    rb = external.requested_by("console", "任务台对话", id=body.from_session) if body.from_session or body.from_console else None
    return await svc.create(body.goal, info, auto_start=body.auto_start,
                            attachments=[a.model_dump() for a in body.attachments], workspace=body.workspace,
                            confirm_prompts=body.confirm_prompts, requested_by=rb, reasoning_effort=body.reasoning_effort)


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


class PromptBody(BaseModel):
    text: str = Field(default="", max_length=20000)


@router.post("/missions/{mid}/cards/{cid}/prompt")
async def card_prompt(mid: str, cid: str, body: PromptBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """派活前先给你看的那段话：放行（可带改过的版本）。"""
    return await svc.approve_prompt(mid, cid, body.text, info)


@router.post("/missions/{mid}/cards/{cid}/stop-waiting")
async def card_stop_waiting(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """撞额度在等重置的卡：别等了。"""
    return await svc.stop_waiting(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/ci-fix")
async def card_ci_fix(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """PR 检查没过：让它照失败日志改好再推。"""
    return await svc.ci_fix(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/ci-stop")
async def card_ci_stop(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.ci_stop(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/reply")
async def card_reply(mid: str, cid: str, body: ReplyBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.reply(mid, cid, body.text, body.action, info, bot=body.bot)


@router.post("/missions/{mid}/cards/{cid}/steer")
async def card_steer(mid: str, cid: str, body: TextBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """跑着的时候插一句：能当场送进去就送，不能就停下带着这句重做。"""
    return await svc.steer(mid, cid, body.text, info)


@router.post("/missions/{mid}/cards/{cid}/permission")
def card_permission(mid: str, cid: str, body: PermissionBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """逐步审批：approve / session（这张卡都批准）/ deny / abort（拒绝并停下）。"""
    return svc.resolve_permission(mid, cid, body.id, body.decision, info)


@router.post("/missions/{mid}/cards/{cid}/split")
async def card_split(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.split(mid, cid, info)


@router.get("/missions/{mid}/cards/{cid}/diff")
def card_diff(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return svc.diff(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/merge")
async def card_merge(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.merge(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/pr")
async def card_pr(mid: str, cid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """推分支并开 PR —— 外部动作，只在用户点按钮时调。"""
    return await svc.open_pr(mid, cid, info)


@router.post("/missions/{mid}/cards/{cid}/comments")
async def card_comments(mid: str, cid: str, body: CommentsBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return await svc.review_comments(mid, cid, [c.model_dump() for c in body.comments], body.text, info,
                                     expected_commit=body.expected_commit)


# ── 触发器（定时 / Webhook / 飞书）────────────────────────────────────────────

def _trig_call(fn, *a, **kw):
    from app.core.errors import ServiceError
    from app.services.bots import triggers
    try:
        return fn(*a, **kw)
    except triggers.TriggerError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


@router.get("/triggers")
def trigger_list(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import triggers
    return {"items": triggers.list_for(info), "hook_path": "/api/bot-hooks/"}


@router.post("/triggers")
def trigger_create(body: TriggerBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import triggers
    ws = svc._workspace(body.workspace, info) if body.workspace else ""
    t, token = _trig_call(triggers.create, info, kind=body.kind, name=body.name, goal=body.goal, cron=body.cron,
                          auto_start=body.auto_start, workspace=ws, confirm_prompts=body.confirm_prompts)
    return {"trigger": t, "token": token, "feishu": _push_feishu(t, token)}


def _push_feishu(t: Dict[str, Any], token: str) -> Dict[str, Any]:
    """「飞书」触发器：把带令牌的本机地址推给 IvyeaAgent 的飞书 relay（/bot 命令转到这里）。推不过去照实说。"""
    if t.get("kind") != "feishu" or not token:
        return {}
    from app.core.config import settings
    from app.services import ivyea_agent_service
    url = f"http://127.0.0.1:{settings.port}/api/bot-hooks/{token}"
    try:
        ivyea_agent_service.configure_feishu({"bot_hook": url})
    except Exception as exc:  # noqa: BLE001 —— 推不过去不影响触发器本身，页面上给出手动接的办法
        return {"pushed": False, "error": str(getattr(exc, "detail", exc))[:200]}
    return {"pushed": True}


@router.patch("/triggers/{tid}")
def trigger_edit(tid: str, body: TriggerPatch, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import triggers
    return {"trigger": _trig_call(triggers.update, tid, info, body.model_dump(exclude_none=True))}


@router.post("/triggers/{tid}/token")
def trigger_token(tid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import triggers
    t, token = _trig_call(triggers.reset_token, tid, info)
    return {"trigger": t, "token": token, "feishu": _push_feishu(t, token)}


@router.post("/triggers/{tid}/fire")
async def trigger_fire(tid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """「现在跑一次」：和定时到点一样建工作单。"""
    from app.core.errors import ServiceError
    from app.services.bots import triggers
    t = next((x for x in triggers._load() if x["id"] == tid and triggers._owns(x, info)), None)
    if t is None:
        raise ServiceError(status_code=404, detail="没有这个触发器")
    m = await triggers.fire(t)
    return {"mission": m["id"]}


@router.delete("/triggers/{tid}")
def trigger_delete(tid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import triggers
    _trig_call(triggers.delete, tid, info)
    return {"ok": True}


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


# ── 巡视（ADR-0084）──────────────────────────────────────────────────────────

class PatrolBody(BaseModel):
    source: Optional[str] = Field(default=None, max_length=3)
    enabled: Optional[bool] = None
    cron: Optional[str] = Field(default=None, max_length=100)
    bot: Optional[str] = Field(default=None, max_length=40)
    focus: Optional[str] = Field(default=None, max_length=600)
    sensors: Optional[List[str]] = Field(default=None, max_length=20)


async def _patrol_call(fn, *a):
    import inspect

    from app.core.errors import ServiceError
    from app.services.bots import patrol
    try:
        r = fn(*a)
        return await r if inspect.isawaitable(r) else r
    except patrol.PatrolError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


@router.get("/patrol")
async def patrol_view(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import patrol
    return await _patrol_call(patrol.view, info)


@router.put("/patrol")
async def patrol_save(body: PatrolBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import patrol
    await _patrol_call(patrol.save_settings, info, body.model_dump(exclude_none=True))
    return await _patrol_call(patrol.view, info)


@router.post("/patrol/run")
async def patrol_run(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import patrol
    return await _patrol_call(patrol.run_now, info)


@router.post("/patrol/suggestions/{sid}/mission")
async def patrol_to_mission(sid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import patrol
    return await _patrol_call(patrol.to_mission, info, sid)


@router.post("/patrol/suggestions/{sid}/dismiss")
async def patrol_dismiss(sid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import patrol
    return await _patrol_call(patrol.dismiss, info, sid)


# ── 任务来源（ADR-0084）──────────────────────────────────────────────────────

class SourceBody(BaseModel):
    kind: str = Field(max_length=20)
    name: str = Field(default="", max_length=40)
    cfg: Dict[str, Any] = Field(default_factory=dict)
    cron: str = Field(default="", max_length=100)
    auto_start: bool = False
    enabled: bool = True
    workspace: str = Field(default="", max_length=500)


class SourcePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=40)
    cfg: Optional[Dict[str, Any]] = None
    cron: Optional[str] = Field(default=None, max_length=100)
    auto_start: Optional[bool] = None
    enabled: Optional[bool] = None
    workspace: Optional[str] = Field(default=None, max_length=500)


async def _src_call(fn, *a, **kw):
    import inspect

    from app.core.errors import ServiceError
    from app.services.bots import sources
    try:
        r = fn(*a, **kw)
        return await r if inspect.isawaitable(r) else r
    except sources.SourceError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


@router.get("/sources")
def source_list(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import sources
    rules = sources.operations.catalog()
    if info.get("role") != "admin":
        rules = [r for r in rules if r["key"] == "listing" and "listing" in (info.get("permissions") or [])]
    return {"items": sources.list_for(info), "kinds": sources.registry.catalog(), "rules": rules}


@router.post("/sources/preview")
async def source_preview(body: SourceBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots.sources import operations
    if body.kind != operations.KIND:
        from app.core.errors import ServiceError
        raise ServiceError(400, "仅支持预览经营规则")
    cfg = await _src_call(operations.check, body.cfg)
    await _src_call(operations.authorize, info, cfg)
    items, note = await _src_call(operations.scan, cfg)
    return {"note": note, "count": len(items),
            "examples": [{"title": item.title, "detail": item.body} for item in items[:3]]}


@router.post("/sources")
async def source_create(body: SourceBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import sources
    ws = svc._workspace(body.workspace, info) if body.workspace else ""
    return await _src_call(sources.create, info, kind=body.kind, name=body.name, cfg=body.cfg, cron=body.cron,
                           auto_start=body.auto_start, enabled=body.enabled, workspace=ws)


@router.patch("/sources/{sid}")
async def source_update(sid: str, body: SourcePatch, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import sources
    patch = body.model_dump(exclude_none=True)
    if patch.get("workspace"):
        patch["workspace"] = svc._workspace(patch["workspace"], info)
    return await _src_call(sources.update, sid, info, patch)


@router.delete("/sources/{sid}")
async def source_delete(sid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import sources
    await _src_call(sources.delete, sid, info)
    return {"ok": True}


@router.post("/sources/{sid}/poll")
async def source_poll(sid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """现在拉一次。"""
    from app.services.bots import sources
    return await _src_call(sources.poll_now, sid, info)


@router.post("/sources/{sid}/writeback/{ref}")
async def source_writeback(sid: str, ref: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """写回失败的那条：再写一次。"""
    from app.services.bots import sources
    return await _src_call(sources.retry_writeback, sid, ref, info)


# ── 群聊讨论（ADR-0084）──────────────────────────────────────────────────────

class DiscussBody(BaseModel):
    topic: str = Field(min_length=1, max_length=3000)
    bots: List[str] = Field(default_factory=list, max_length=5)
    rounds: int = 2
    host: str = Field(default="", max_length=40)


class DiscussMissionBody(BaseModel):
    goal: str = Field(default="", max_length=6000)


async def _disc_call(fn, *a):
    import inspect

    from app.core.errors import ServiceError
    from app.services.bots import discuss
    try:
        r = fn(*a)
        r = await r if inspect.isawaitable(r) else r
    except discuss.DiscussError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc
    return r


@router.get("/discussions")
def discuss_list(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import discuss
    return {"items": discuss.list_for(info), "max_bots": discuss.MAX_BOTS, "max_rounds": discuss.MAX_ROUNDS}


@router.post("/discussions")
async def discuss_start(body: DiscussBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import discuss, roster
    return await _disc_call(discuss.start, info, body.topic, body.bots, body.rounds, body.host, roster.build())


@router.get("/discussions/{did}")
def discuss_get(did: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.core.errors import ServiceError
    from app.services.bots import discuss
    d = discuss.load(info, did)
    if d is None:
        raise ServiceError(status_code=404, detail="没有这场讨论")
    return d


@router.post("/discussions/{did}/cancel")
async def discuss_cancel(did: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import discuss
    return await _disc_call(discuss.cancel, info, did)


@router.delete("/discussions/{did}")
async def discuss_delete(did: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import discuss
    await _disc_call(discuss.delete, info, did)
    return {"ok": True}


@router.post("/discussions/{did}/mission")
async def discuss_mission(did: str, body: DiscussMissionBody,
                          info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    from app.services.bots import discuss
    return await _disc_call(discuss.to_mission, info, did, body.goal)


# ── 互转：存进知识库 / 对话存成 Bot（ADR-0084）────────────────────────────────

class KnowledgeBody(BaseModel):
    card: str = Field(default="", max_length=40)


class DistillBody(BaseModel):
    transcript: str = Field(min_length=1, max_length=200_000)
    bot: str = Field(default="", max_length=40)


class DraftBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    role: str = Field(default="", max_length=120)
    brief: str = Field(default="", max_length=1200)
    engine: str = Field(default="", max_length=40)
    memory: List[str] = Field(default_factory=list, max_length=10)


async def _conv_call(fn, *a):
    import inspect

    from app.core.errors import ServiceError
    from app.services.bots import convert
    try:
        r = fn(*a)
        return await r if inspect.isawaitable(r) else r
    except convert.ConvertError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


@router.post("/missions/{mid}/knowledge")
async def mission_knowledge(mid: str, body: KnowledgeBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """工作单的汇报（或一张卡的结果）存进知识库。"""
    from app.services.bots import convert
    return await _conv_call(convert.save_to_knowledge, svc.get(mid, info), body.card)


@router.post("/personas/distill")
async def persona_distill(body: DistillBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """任务台的一段对话 → Bot 草稿（不建，给你看、改）。"""
    _admin(info)
    from app.services.bots import convert
    return await _conv_call(convert.distill, body.transcript, body.bot)


@router.post("/personas/from-draft")
def persona_from_draft(body: DraftBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """确认草稿：建分身，草稿里的几条记忆记到你名下。"""
    _admin(info)
    out = svc.create_persona(body.name, body.role, body.brief, body.engine)
    if body.memory:
        from app.services.bots import memory
        memory.add(info, out["persona"]["id"], body.memory, {"kind": "distill"})
    return out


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
