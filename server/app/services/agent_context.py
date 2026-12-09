"""Agent 工具与能力调用共用的「调用者上下文」：当前是谁、他能碰哪些目录。

原来这两个函数写在 ivyea_ops_tools 里，capabilities.invoke 读附件时要回头 import
ivyea_ops_tools，两者绕成循环（2026-12-08 解耦整改，见 ADR-0062）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.config import settings


def current_principal() -> dict[str, Any]:
    """当前这一轮是谁在用：请求里登录的人；后台没有请求上下文时按管理员。"""
    from app.core.security import ADMIN_ID, current_user
    cu = current_user.get()
    if cu:
        return {
            "id": cu.get("id"),
            "role": cu.get("role", "user"),
            "email": cu.get("email", ""),
            "permissions": list(cu.get("permissions") or []),
            "position": cu.get("position", ""),
        }
    return {"id": ADMIN_ID, "role": "admin", "email": settings.admin_user, "permissions": []}


def bound_workspace_roots() -> list[Path]:
    """`show_image` 允许读取的目录。

    **就是"工作区绑的目录"，不另发明一套授权。** 给工作区绑目录本来就是这套系统里
    管 Agent 文件访问面的那个授权动作（仅限管理员，见 console_sessions.create_workspace
    的注释：和 MCP 的 stdio command 是同一类）。这里复用它，等于"Agent 能读写的地方
    就是它能给你看图的地方" —— 没有新增任何访问面。

    没绑目录的工作区（比如默认工作区）不在这里面：那种情况下 Agent 用的是自己的
    进程 cwd，而那是个 ops 无从知道、也从没被授权过的目录。宁可让工具报一句
    "去给工作区绑个目录"，也不能自己猜一个路径就放行。
    """
    from app.services import console_sessions
    principal = current_principal()
    email = str(principal.get("email") or principal.get("id") or "")
    roots: list[Path] = []
    for ws in console_sessions.list_workspaces(email, principal.get("role") == "admin"):
        raw = str(ws.get("path") or "").strip()
        if not raw:
            continue
        try:
            roots.append(Path(raw).expanduser().resolve())
        except OSError:
            continue
    return roots
