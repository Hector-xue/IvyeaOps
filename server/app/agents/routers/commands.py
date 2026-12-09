"""Slash commands API (mounted at ``/commands``) — port of routes/commands.js.

``/list`` scans built-in commands + ``.claude/commands/**.md`` (project + user)
for the chat slash-command menu; ``/execute`` loads a custom command's markdown
and substitutes ``$ARGUMENTS`` / ``$1..`` (the load-bearing path), with minimal
built-in handlers.
"""
from __future__ import annotations

from fastapi import APIRouter
from app.agents.commands_service import (
    ListBody,
    ExecuteBody,
)


from app.agents import commands_service as _svc

router = APIRouter()


@router.post("/list")
async def list_commands(body: ListBody) -> dict:
    return await _svc.list_commands(body=body)


@router.post("/execute")
async def execute_command(body: ExecuteBody) -> dict:
    return await _svc.execute_command(body=body)
