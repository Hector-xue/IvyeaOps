"""自动化页：GET /api/automation/overview · /steps/{id} · 启停 / 立即跑 / 试运行与正常。

读：有「智能体会话」板块权限的人都能看（和原来的定时任务页同一道门）。
个人忽略、恢复只影响自己。系统配置修改只给管理员——这里的开关会改系统配置（领星自动建议、BI 同步、收信……）和别人建的任务。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.security import require_admin, require_user_info
from app.services import automation as auto

router = APIRouter()


def _who(info: Dict[str, Any]) -> tuple[str, bool]:
    # 和 routers/schedules 同一个身份口径：任务归属按 email（没有就 id）记
    return str(info.get("email") or info.get("id") or ""), info.get("role") == "admin"


class EnableBody(BaseModel):
    enabled: bool


class ModeBody(BaseModel):
    mode: str


@router.get("/overview")
def overview(force: bool = False, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    who, admin = _who(info)
    return auto.overview(principal=who, force=force, is_admin=admin)


class ReminderBody(BaseModel):
    keys: list[str]
    ignored: bool


@router.post("/reminders")
def reminders(body: ReminderBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    who, admin = _who(info)
    try:
        return auto.set_reminders(who, admin, body.keys, body.ignored)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/digest")
def digest(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """自动化首页：要处理的、接下来什么时候跑、跑得稳不稳、还没开的。"""
    who, admin = _who(info)
    return auto.digest(principal=who, is_admin=admin)


@router.get("/steps/{step_id}/insight")
def insight(step_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """一个环节跨多次运行的走势、问题台账、运行健康。"""
    who, admin = _who(info)
    try:
        return auto.step_insight(step_id, principal=who, is_admin=admin)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个环节") from exc


@router.get("/steps/{step_id}")
def step(step_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    who, admin = _who(info)
    try:
        return auto.step_detail(step_id, principal=who, is_admin=admin)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个环节") from exc


@router.post("/steps/{step_id}/enable")
def enable(step_id: str, body: EnableBody, _a: str = Depends(require_admin),
           info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    try:
        return auto.set_enabled(step_id, body.enabled, principal=str(info.get("email") or ""),
                                role=str(info.get("role") or "admin"))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个环节") from exc
    except (auto.StepError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/steps/{step_id}/mode")
def mode(step_id: str, body: ModeBody, _a: str = Depends(require_admin)) -> Dict[str, Any]:
    try:
        return auto.set_mode(step_id, body.mode)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个环节") from exc
    except auto.StepError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ConfigBody(BaseModel):
    at: str = ""
    weekday: Optional[int] = None
    params: Dict[str, Any] = {}


class MuteBody(BaseModel):
    item_id: str
    title: str = ""
    off: bool = False


class ActionBody(BaseModel):
    item_id: str
    index: int = 0
    check_task: str = ""


def _guard(fn):
    try:
        return fn()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这一项") from exc
    except (auto.StepError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/steps/{step_id}/live")
async def live(step_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    if info.get("role") != "admin" and step_id != "asin_alert":
        raise HTTPException(status_code=403, detail="只有管理员能看")
    return {"report": await auto.live_report(step_id)}


@router.get("/runs/{run_id}")
def run_detail(run_id: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    who, admin = _who(info)
    return _guard(lambda: auto.run_detail(run_id, principal=who, is_admin=admin))


@router.post("/runs/{run_id}/act")
async def act(run_id: str, body: ActionBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    try:
        return await auto.do_action(run_id, body.item_id, body.index, dict(info), check_task=body.check_task)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个按钮，刷新一下再试") from exc
    except auto.StepError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/steps/{step_id}/config")
def config(step_id: str, body: ConfigBody, _a: str = Depends(require_admin),
           info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return _guard(lambda: auto.configure(step_id, at=body.at, weekday=body.weekday, params=body.params,
                                         principal=str(info.get("email") or ""), role=str(info.get("role") or "admin")))


@router.post("/steps/{step_id}/mute")
def mute(step_id: str, body: MuteBody, _a: str = Depends(require_admin)) -> Dict[str, Any]:
    auto.mute(step_id, body.item_id, body.title, body.off)
    return {"ok": True}


@router.post("/steps/{step_id}/stop")
def stop(step_id: str, _a: str = Depends(require_admin)) -> Dict[str, Any]:
    return _guard(lambda: auto.stop(step_id))


@router.post("/steps/{step_id}/run")
async def run(step_id: str, _a: str = Depends(require_admin),
              info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    try:
        return await auto.run_now(step_id, principal=str(info.get("email") or ""), role=str(info.get("role") or "admin"))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个环节") from exc
    except auto.StepError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
