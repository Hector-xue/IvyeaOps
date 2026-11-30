"""收件箱：GET 聚合，POST 标记已读。见 services/inbox_service。"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.security import require_user_info
from app.services import inbox_service as _inbox

router = APIRouter()


def _who(info: Dict[str, Any]) -> tuple[str, bool]:
    return str(info.get("email") or info.get("id") or ""), (info.get("role") == "admin")


class ReadBody(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=500)


@router.get("")
def inbox(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    principal, is_admin = _who(info)
    return _inbox.collect(principal, is_admin)


@router.post("/read")
def mark_read(body: ReadBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return {"ok": True, "added": _inbox.mark_read(body.ids)}


@router.post("/read-all")
def mark_all_read(info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    principal, is_admin = _who(info)
    ids = [it["id"] for it in _inbox.collect(principal, is_admin)["items"] if not it.get("sticky")]
    return {"ok": True, "added": _inbox.mark_read(ids)}
