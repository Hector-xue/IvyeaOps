"""agents 路由的调用者身份依赖。身份上下文本身（为什么要单独绑、为什么必须是 async 依赖）
见 app/agents/actor.py —— 业务层只读那里，不认识 FastAPI（2026-12-08 解耦整改，见 ADR-0062）。
"""
from __future__ import annotations

from fastapi import Depends

from app.agents.actor import _actor_is_admin, actor_is_admin, require_admin_actor, set_actor  # noqa: F401 —— 原名再导出
from app.core.security import require_user_info


async def bind_actor(info: dict = Depends(require_user_info)) -> None:
    """挂在 router 上的依赖：把调用者是否管理员绑进当前请求上下文。

    **必须是 async 依赖**：它跑在事件循环上，与路由同一个上下文，写进去的值路由一定读得到。"""
    set_actor(str(info.get("role") or "") == "admin")
