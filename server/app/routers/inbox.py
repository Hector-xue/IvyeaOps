"""收件箱：GET 聚合，POST 标记已读或管理个人提醒。见 services/inbox_service。"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool

from app.core.errors import ServiceError
from app.core.security import require_user_info
from app.services import inbox_service as _inbox

router = APIRouter()


def _who(info: Dict[str, Any]) -> tuple[str, bool]:
    return str(info.get("email") or info.get("id") or ""), (info.get("role") == "admin")


class ReminderChange(BaseModel):
    keys: List[str] = Field(min_length=1, max_length=200)
    ignored: StrictBool


class ReadBody(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=500)
    reminders: ReminderChange | None = None


@router.get("")
def inbox(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    principal, is_admin = _who(info)
    return _inbox.collect(principal, is_admin)


@router.post("/read")
def mark_read(body: ReadBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    if body.reminders is not None:
        if body.ids:
            raise ServiceError(422, "已读和个人提醒请分开更新")
        principal, is_admin = _who(info)
        change = body.reminders
        count = _inbox.set_reminders(principal, is_admin, change.keys, change.ignored)
        return {"ok": True, "changed": count, "ignored": change.ignored}
    return {"ok": True, "added": _inbox.mark_read(body.ids)}


@router.post("/read-all")
def mark_all_read(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    principal, is_admin = _who(info)
    ids = [it["id"] for it in _inbox.collect(principal, is_admin)["items"] if not it.get("sticky")]
    return {"ok": True, "added": _inbox.mark_read(ids)}
