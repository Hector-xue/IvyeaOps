"""复核调用时身份及当前授权。异步任务继承发起人的 ContextVar。"""
from __future__ import annotations

from app.core import users
from app.core.errors import ServiceError
from app.core.security import ADMIN_ID, current_session, current_user, session_active


def permitted() -> bool:
    digest = current_session.get()
    if digest and not session_active(digest):
        return False
    actor = current_user.get()
    if actor is None:  # 内部工作流，不是 HTTP 或工具的身份认证入口。
        return True
    uid = actor.get("id")
    if uid == ADMIN_ID:
        return actor.get("role") == "admin"
    if not str(uid).isdigit() or "listing" not in (actor.get("permissions") or []):
        return False
    row = users.get_by_id(int(uid))
    return bool(row and row.get("status") == "active" and row.get("email") == actor.get("email")
                and "listing" in (row.get("permissions") or []))


def check() -> None:
    if not permitted():
        raise ServiceError(403, "Listing 授权已变化，已停止后续处理。已发送的操作请另行核对")
