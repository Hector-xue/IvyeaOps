"""服务器监控与 AI 用量的 HTTP 接口。

只做 HTTP 这一层；系统快照 / 服务 / 进程在 ``app.services.system_monitor``，
token 用量在 ``app.services.token_usage``（2026-12-08 解耦整改，见 docs/decisions/0062），
AI 命令行额度在 ``app.services.quota``，多账号切换在 ``app.services.cli_accounts``。
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.security import require_admin, require_user
from app.services import system_monitor, token_report
from app.services.cli_accounts import service as accounts
from app.services.quota import service as quota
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
    return token_report.summary()


class QuotaSettings(BaseModel):
    auto: Optional[bool] = None
    alert_pct: Optional[List[int]] = None


@router.get("/quota")
def quota_view(_user: str = Depends(require_user)) -> dict:
    """各家 AI 命令行的订阅额度（读缓存，不起进程）。"""
    return quota.view()


@router.post("/quota/refresh")
async def quota_refresh(_user: str = Depends(require_user)) -> dict:
    """马上读一遍（10 秒冷却）。"""
    return await quota.refresh(manual=True)


@router.post("/quota/settings")
def quota_settings(body: QuotaSettings, _admin: str = Depends(require_admin)) -> dict:
    return quota.save_settings(auto=body.auto, alert_pct=body.alert_pct)



# ── AI 命令行多账号（ADR-0073）。登录文件在这台服务器上，所以全部只给管理员。──────────

class AccountSettings(BaseModel):
    auto: Optional[bool] = None
    at_left: Optional[int] = None


class LoginStep(BaseModel):
    """不带 code = 开始登录（回授权链接和 login_id）；带上 login_id + code = 贴验证码完成登录。"""
    login_id: str = ""
    code: str = ""
    name: str = ""


class AccountName(BaseModel):
    name: str = ""


@router.get("/accounts")
def accounts_view(_admin: str = Depends(require_admin)) -> dict:
    """各家命令行存了哪些账号、当前用的是哪个、各自的额度（读缓存，不起进程）。"""
    return accounts.view()


@router.post("/accounts/refresh")
async def accounts_refresh(_admin: str = Depends(require_admin)) -> dict:
    return await accounts.refresh()


@router.post("/accounts/settings")
def accounts_settings(body: AccountSettings, _admin: str = Depends(require_admin)) -> dict:
    return accounts.save_settings(auto=body.auto, at_left=body.at_left)


@router.delete("/accounts/login/{login_id}")
async def accounts_login_cancel(login_id: str, _admin: str = Depends(require_admin)) -> dict:
    return await accounts.login_cancel(login_id)


@router.post("/accounts/{provider}/login")
async def accounts_login(provider: str, body: Optional[LoginStep] = None, _admin: str = Depends(require_admin)) -> dict:
    step = body or LoginStep()
    if step.code.strip():
        return await accounts.login_finish(step.login_id, step.code, step.name, provider=provider)
    return await accounts.login_start(provider)


@router.post("/accounts/{provider}/{account_id}/switch")
async def accounts_switch(provider: str, account_id: str, _admin: str = Depends(require_admin)) -> dict:
    return await accounts.switch(provider, account_id)


@router.post("/accounts/{provider}/{account_id}/name")
def accounts_rename(provider: str, account_id: str, body: AccountName, _admin: str = Depends(require_admin)) -> dict:
    return accounts.rename(provider, account_id, body.name)


@router.delete("/accounts/{provider}/{account_id}")
def accounts_remove(provider: str, account_id: str, _admin: str = Depends(require_admin)) -> dict:
    return accounts.remove(provider, account_id)
