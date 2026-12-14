"""切换账号：存回当前的 → 装上目标的 → 核对 → 不对就回滚。

顺序很要紧：
1. 先把当前生效的登录整份备份到 _backup（回滚用）；
2. 再存回它自己的副本 —— 用着用着登录会续期换新，不存回去，下次切回来用的是作废的旧登录；
   当前账号还不在库里（别处登录的）就顺手收进来，免得它的登录被覆盖后找不回来；
3. 装上目标账号的副本；
4. 核对：文件里认出来的账号得是目标账号，命令行自己也得说已登录。任何一步不对就把 _backup 装回去。

当前账号认定只看「生效的登录文件里是哪个账号」，不另记状态 —— 用户在终端里自己登录别的号，
或者正在跑的 Claude 进程把登录写回旧号，下次读到的就是实际情况。
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from app.core.errors import ServiceError

from . import vault
from .adapters.base import AccountAdapter
from .model import Account, Identity

logger = logging.getLogger("ivyea.services.cli_accounts")


def adopt_live(adapter: AccountAdapter) -> Optional[Account]:
    """把当前生效的账号存进库（已在库里就刷新它的副本）。没登录回 None。"""
    ident = adapter.live_identity()
    if ident is None:
        return None
    acct = vault.by_uid(adapter.id, ident.uid) or Account(id=vault.new_id(), provider=adapter.id, uid=ident.uid)
    adapter.capture(vault.slot(adapter.id, acct.id))
    if ident.email and acct.email != ident.email:
        acct.email = ident.email
    return vault.upsert(acct)


def _same(ident: Optional[Identity], acct: Account) -> bool:
    return ident is not None and ident.uid == acct.uid


async def switch(adapter: AccountAdapter, target: Account, binary: Optional[str], *, auto: bool = False,
                 reason: str = "") -> Account:
    why = adapter.unsupported()
    if why:
        raise ServiceError(400, why)
    before = adapter.live_identity()
    if _same(before, target):
        return target
    target_slot = vault.slot(adapter.id, target.id)
    if not _same(adapter.slot_identity(target_slot), target):
        raise ServiceError(409, "这个账号的登录副本不完整或对不上，重新登录它一次再切")

    backup = vault.backup_slot(adapter.id)
    had_live = before is not None
    try:
        if had_live:
            adapter.capture(backup)
            prev = adopt_live(adapter)
        else:
            prev = None
        adapter.install(target_slot)
    except (OSError, ValueError) as exc:
        if had_live:
            _rollback(adapter, backup)
        raise ServiceError(500, f"切换失败，已恢复原来的账号：{exc}") from exc

    problem = "" if _same(adapter.live_identity(), target) else f"装上后认出来的不是目标账号（可能有 {adapter.label} 进程同时在写登录文件）"
    if not problem and binary:
        problem = await adapter.verify_live(binary)
    if problem:
        if had_live:
            _rollback(adapter, backup)
        raise ServiceError(502, f"切换没成功，已恢复原来的账号：{problem}")

    vault.record_switch(adapter.id, {"from": prev.id if prev else "", "to": target.id, "at": time.time(),
                                     "auto": auto, "reason": reason})
    logger.info("%s 切换账号 %s → %s%s", adapter.id, prev.id if prev else "-", target.id, "（自动）" if auto else "")
    return target


def _rollback(adapter: AccountAdapter, backup) -> None:
    try:
        adapter.install(backup)
    except (OSError, ValueError):
        logger.exception("回滚 %s 的登录失败，备份在 %s", adapter.id, backup)
