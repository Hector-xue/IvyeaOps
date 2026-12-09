"""服务器监控与 AI 用量的 HTTP 接口。

只做 HTTP 这一层；系统快照 / 服务 / 进程在 ``app.services.system_monitor``，
token 用量在 ``app.services.token_usage``（2026-12-08 解耦整改，见 docs/decisions/0062）。
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.security import require_user
from app.services import system_monitor, token_usage as token_usage_svc
from app.services.system_monitor import ProcessInfo, ServiceStatus, Snapshot

router = APIRouter()


@router.get("/snapshot", response_model=Snapshot)
def snapshot(_user: str = Depends(require_user)) -> Snapshot:
    return system_monitor.snapshot()


@router.get("/services", response_model=List[ServiceStatus])
def services(_user: str = Depends(require_user)) -> List[ServiceStatus]:
    return system_monitor.list_services()


@router.get("/logs")
def logs(_user: str = Depends(require_user), n: int = 20) -> dict:
    """Tail nginx access log (most recent N lines)."""
    return system_monitor.tail_access_log(n)


@router.get("/processes", response_model=List[ProcessInfo])
def get_processes(_user: str = Depends(require_user)) -> List[ProcessInfo]:
    """List all system processes with category/impact info."""
    return system_monitor.list_processes()


class ProcessAction(BaseModel):
    pid: Optional[int] = None
    service: Optional[str] = None


@router.post("/processes/stop")
def stop_process(body: ProcessAction, _user: str = Depends(require_user)) -> dict:
    """Stop a process by PID or a systemd service by name."""
    return system_monitor.stop_process(body.pid, body.service)


@router.post("/processes/start")
def start_process(body: ProcessAction, _user: str = Depends(require_user)) -> dict:
    """Start a systemd service by name."""
    return system_monitor.start_process(body.service)


@router.get("/token-usage")
def token_usage(_user: str = Depends(require_user)) -> dict:
    """Token usage stats from ALL sources on this server."""
    return token_usage_svc.summary()
