"""多账号的服务层：清单 + 各账号额度、网页登录、切换、移除、自动切换的后台循环。

不认是哪一家 —— 全经 registry 里的适配器。

* 没添加过账号时什么都不做：不复制任何登录文件、后台也不读（不做设置的老用户和以前一样）。
  页面上只显示「当前在用的是哪个账号」，这是从当前生效的登录里认出来的。
* 第一次添加账号时，当前在用的那个顺手收进库，这样马上就有两个可以来回切。
* 读额度：当前账号读生效的那份，其余的各用自己的副本目录跑官方命令行（顺带让它们的登录续期，
  长时间不用也不至于失效）。**绝不拿当前账号的副本跑命令行** —— 那会续期出新登录，
  把正在用的那份顶掉。
* 后台：库里有账号才跑。开了自动切换时 5 分钟读一次，否则随机 20–40 分钟一次。
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Dict, List, Optional

from app.core.errors import ServiceError

from ..quota.model import mask_account
from . import login, policy, registry, switcher, vault
from .adapters.base import AccountAdapter
from .model import Account

logger = logging.getLogger("ivyea.services.cli_accounts")

PER_ACCOUNT_TIMEOUT_S = 60
AUTO_INTERVAL_S = 5 * 60
IDLE_INTERVAL_MIN = (20, 40)
AUTO_COOLDOWN_S = 10 * 60          # 自动切换后至少隔这么久才会再自动切
NOTIFY_EVENT = "accounts.switched"
NAME_MAX = 40

_lock = asyncio.Lock()
_state: Dict[str, Any] = {"refreshed_at": 0.0, "next_at": 0.0}


# ── 设置 ─────────────────────────────────────────────────────────────────────

def auto_switch() -> bool:
    from app.core import hub_settings
    return bool(hub_settings.get("cli_accounts_auto_switch", False))


def switch_at() -> int:
    from app.core import hub_settings
    try:
        v = int(float(hub_settings.get("cli_accounts_switch_at", 5)))
    except (TypeError, ValueError):
        v = 5
    return min(max(v, 1), 50)


def save_settings(auto: Optional[bool] = None, at_left: Optional[int] = None) -> Dict[str, Any]:
    from app.core import hub_settings
    updates: Dict[str, Any] = {}
    if auto is not None:
        updates["cli_accounts_auto_switch"] = bool(auto)
    if at_left is not None:
        if not 1 <= int(at_left) <= 50:
            raise ServiceError(400, "自动切换的阈值填 1~50 之间的百分数")
        updates["cli_accounts_switch_at"] = int(at_left)
    if updates:
        hub_settings.save(updates)
    return view()


# ── 读 ───────────────────────────────────────────────────────────────────────

def _adapter(pid: str) -> AccountAdapter:
    a = registry.get(pid)
    if a is None:
        raise ServiceError(404, f"{pid} 不支持多账号")
    return a


def _display(acct: Account) -> str:
    return acct.name or mask_account(acct.email) or str((acct.quota or {}).get("account") or "") or f"账号 {acct.id}"


def _account_view(acct: Account, active: bool) -> Dict[str, Any]:
    return {
        "id": acct.id, "name": acct.name, "label": _display(acct), "email": mask_account(acct.email),
        "active": active, "quota": acct.quota, "quota_at": acct.quota_at,
        "usable_left": policy.usable_left(acct.quota), "added_at": acct.added_at,
    }


def _provider_view(adapter: AccountAdapter) -> Dict[str, Any]:
    why = adapter.unsupported()
    live = None if why else adapter.live_identity()
    accts = vault.accounts(adapter.id)
    active = next((a for a in accts if live and a.uid == live.uid), None)
    rows = [_account_view(a, a is active) for a in accts]
    rows.sort(key=lambda r: (not r["active"], r["added_at"]))
    last = vault.last_switch(adapter.id)
    if last:
        names = {a.id: _display(a) for a in accts}
        last = {**last, "from_label": names.get(last.get("from", ""), ""), "to_label": names.get(last.get("to", ""), ""),
                # 切过去之后又不是它了：多半是有 Claude 进程把旧登录写回来了，或者在终端里换了号
                "reverted": bool(active is None or active.id != last.get("to"))}
    suggest = None
    if active is not None:
        from ..quota import service as quota_service
        at = max(quota_service.thresholds())        # 跌到第一档提醒线就开始建议
        suggest = policy.pick(active.quota, [(a.id, a.quota) for a in accts if a is not active], at)
    return {
        "id": adapter.id, "label": adapter.label, "unsupported": why,
        "live": ({"label": mask_account(live.email) or "当前账号", "managed": active is not None} if live else None),
        "accounts": rows, "active": active.id if active else None, "last_switch": last, "suggest": suggest,
    }


def view() -> Dict[str, Any]:
    return {
        "providers": [_provider_view(a) for a in registry.ADAPTERS.values()],
        "auto_switch": auto_switch(), "switch_at": switch_at(),
        "refreshed_at": _state["refreshed_at"], "next_at": _state["next_at"],
        "logins_open": login.open_count(),
    }


# ── 读额度 ───────────────────────────────────────────────────────────────────

async def _fetch(adapter: AccountAdapter, binary: str, acct: Account, active: bool) -> None:
    from ..quota.model import failure
    try:
        slot = None if active else vault.slot(adapter.id, acct.id)
        snap = (await asyncio.wait_for(adapter.quota(binary, slot), PER_ACCOUNT_TIMEOUT_S)).to_dict()
    except asyncio.TimeoutError:
        snap = failure(adapter.id, adapter.label, "timeout").to_dict()
    except Exception as exc:  # noqa: BLE001 — 一个号读不到不拖垮别的号，原因照实给
        logger.warning("读 %s 账号 %s 的额度出错", adapter.id, acct.id, exc_info=True)
        snap = failure(adapter.id, adapter.label, "failed", raw=f"{type(exc).__name__}: {exc}").to_dict()
    if not active and snap.get("error_kind") == "not_logged_in":
        # 副本里的登录失效了：说清楚要重新登录这个号，别让用户去终端里跑命令
        snap["error"] = "这个账号的登录失效了"
        snap["next_step"] = "点「重新登录」再登一次"
    snap["fetched_at"] = time.time()
    vault.update(adapter.id, acct.id, quota=snap, quota_at=snap["fetched_at"])


def _sync_live(adapter: AccountAdapter) -> Optional[Account]:
    """当前生效的登录存回它的副本（续期换新后的那份）；库里没有就收进来。库是空的不碰。"""
    if adapter.unsupported() or not vault.accounts(adapter.id):
        return None
    try:
        return switcher.adopt_live(adapter)
    except (OSError, ValueError) as exc:
        logger.info("这次没存到 %s 当前账号的登录（下次再试）：%s", adapter.id, exc)
        ident = adapter.live_identity()
        return vault.by_uid(adapter.id, ident.uid) if ident else None


async def _refresh_provider(adapter: AccountAdapter) -> None:
    binary = registry.binary_of(adapter.id)
    if not binary or adapter.unsupported():
        return
    active = _sync_live(adapter)
    accts = vault.accounts(adapter.id)
    await asyncio.gather(*(_fetch(adapter, binary, a, active is not None and a.id == active.id) for a in accts))


async def refresh(pid: Optional[str] = None) -> Dict[str, Any]:
    async with _lock:
        for a in registry.ADAPTERS.values():
            if pid is None or a.id == pid:
                await _refresh_provider(a)
        _state["refreshed_at"] = time.time()
    return view()


# ── 登录新账号 ───────────────────────────────────────────────────────────────

async def login_start(pid: str) -> Dict[str, Any]:
    adapter = _adapter(pid)
    why = adapter.unsupported()
    if why:
        raise ServiceError(400, why)
    binary = registry.binary_of(pid)
    if not binary:
        raise ServiceError(400, f"本机没装 {adapter.label}")
    return await login.start(adapter, binary)


async def login_finish(token: str, code: str, name: str = "", *, provider: Optional[str] = None) -> Dict[str, Any]:
    pid = login.provider_of(token)
    if pid is None or (provider and provider != pid):
        raise ServiceError(410, "这次登录已经过期或结束了，重新获取登录链接")
    adapter = _adapter(pid)
    d = await login.submit(token, code)
    async with _lock:
        try:
            ident = adapter.slot_identity(d)
            if ident is None:
                raise ServiceError(502, "命令行说登录成功了，但没找到登录文件。重新获取登录链接再试一次")
            # 第一次添加：当前在用的那个先收进库，不然一会儿切走就找不回它了
            live = adapter.live_identity()
            if live is not None and live.uid != ident.uid:
                try:
                    switcher.adopt_live(adapter)
                except (OSError, ValueError) as exc:
                    raise ServiceError(500, f"没能先保存当前在用的账号（新账号没加进来）：{exc}") from exc
            acct = vault.by_uid(adapter.id, ident.uid) or Account(id=vault.new_id(), provider=adapter.id, uid=ident.uid)
            adapter.transfer(d, vault.slot(adapter.id, acct.id))
            acct.email = ident.email or acct.email
            clean = (name or "").strip()[:NAME_MAX]
            if clean:
                acct.name = clean
            acct = vault.upsert(acct)
            is_live = live is not None and live.uid == ident.uid
        finally:
            vault.remove_tree(d)
        binary = registry.binary_of(adapter.id)
        if binary:
            await _fetch(adapter, binary, acct, active=is_live)
    out = view()
    out["added"] = acct.id
    out["same_as_live"] = is_live
    return out


async def login_cancel(token: str) -> Dict[str, Any]:
    await login.cancel(token)
    return view()


# ── 切换 / 改名 / 移除 ───────────────────────────────────────────────────────

async def switch(pid: str, account_id: str, *, auto: bool = False, reason: str = "") -> Dict[str, Any]:
    adapter = _adapter(pid)
    async with _lock:
        target = vault.get(pid, account_id)
        if target is None:
            raise ServiceError(404, "没有这个账号")
        await switcher.switch(adapter, target, registry.binary_of(pid), auto=auto, reason=reason)
        binary = registry.binary_of(pid)
        if binary:
            await _fetch(adapter, binary, vault.get(pid, account_id) or target, active=True)
    _refresh_quota_panel(pid)
    return view()


def _refresh_quota_panel(pid: str) -> None:
    """额度面板里那张卡读的是当前生效的账号：切完让它马上重读，别继续显示上一个号的数。"""
    from ..quota import service as quota_service

    async def go() -> None:
        try:
            await quota_service.refresh([pid])
        except Exception:  # noqa: BLE001
            logger.warning("切换后刷新额度面板失败", exc_info=True)
    try:
        asyncio.get_running_loop().create_task(go())
    except RuntimeError:
        pass


def rename(pid: str, account_id: str, name: str) -> Dict[str, Any]:
    _adapter(pid)
    if vault.update(pid, account_id, name=(name or "").strip()[:NAME_MAX]) is None:
        raise ServiceError(404, "没有这个账号")
    return view()


def remove(pid: str, account_id: str) -> Dict[str, Any]:
    adapter = _adapter(pid)
    acct = vault.get(pid, account_id)
    if acct is None:
        raise ServiceError(404, "没有这个账号")
    live = adapter.live_identity()
    others = [a for a in vault.accounts(pid) if a.id != account_id]
    if live is not None and live.uid == acct.uid and others:
        raise ServiceError(409, "这是当前在用的账号：先切到别的账号再移除")
    vault.delete(pid, account_id)
    return view()


# ── 自动切换 + 后台 ──────────────────────────────────────────────────────────

async def auto_check() -> List[Dict[str, Any]]:
    """开了自动切换时：当前账号剩得不多了就切到剩得最多的号。回做了哪些切换。"""
    if not auto_switch():
        return []
    done = []
    at = switch_at()
    for adapter in registry.ADAPTERS.values():
        accts = vault.accounts(adapter.id)
        live = adapter.live_identity()
        active = next((a for a in accts if live and a.uid == live.uid), None)
        if active is None or len(accts) < 2:
            continue
        last = vault.last_switch(adapter.id)
        if last.get("auto") and time.time() - float(last.get("at") or 0) < AUTO_COOLDOWN_S:
            continue
        target_id = policy.pick(active.quota, [(a.id, a.quota) for a in accts if a.id != active.id], at)
        if not target_id:
            continue
        cur_left = policy.usable_left(active.quota)
        reason = f"{_display(active)} 只剩 {round(cur_left or 0)}%"
        try:
            await switch(adapter.id, target_id, auto=True, reason=reason)
        except ServiceError as exc:
            logger.warning("自动切换 %s 失败：%s", adapter.id, exc)
            await _notify(f"{adapter.label} 自动切换账号失败", f"{reason}，想切过去但没成功：{exc}", "error")
            continue
        target = vault.get(adapter.id, target_id)
        tl = policy.usable_left(target.quota if target else None)
        body = f"{reason}，已切到 {_display(target) if target else target_id}" + (f"（剩 {round(tl)}%）" if tl is not None else "") + "。" \
               f"正在跑的 {adapter.label} 会话下一条消息起用新账号，对话和记忆都在。"
        await _notify(f"{adapter.label} 已自动切换账号", body, "warn")
        done.append({"provider": adapter.id, "to": target_id})
    return done


async def _notify(title: str, body: str, level: str) -> None:
    from app.services import notify
    try:
        await notify.send(NOTIFY_EVENT, title, body, level=level, url="/servmon#quota")
    except Exception:  # noqa: BLE001
        logger.warning("账号切换通知发送失败", exc_info=True)


def next_delay_s(rnd: random.Random = random) -> float:  # type: ignore[assignment]
    return AUTO_INTERVAL_S if auto_switch() else rnd.uniform(*IDLE_INTERVAL_MIN) * 60


def _cleanup_logins() -> None:
    """上次进程退出时没走完的网页登录：临时目录清掉（进程早就不在了）。"""
    for a in registry.ADAPTERS.values():
        leftover = vault.root() / a.id / "_login"
        if leftover.exists():
            vault.remove_tree(leftover)


async def scheduler_loop() -> None:
    try:
        _cleanup_logins()
    except OSError:
        logger.warning("清理残留登录目录失败", exc_info=True)
    await asyncio.sleep(random.uniform(90, 180))
    while True:
        await login.sweep()
        if not vault.accounts():
            _state["next_at"] = 0
            await asyncio.sleep(300)
            continue
        try:
            await refresh()
            await auto_check()
        except Exception:  # noqa: BLE001
            logger.warning("多账号后台刷新出错", exc_info=True)
        delay = next_delay_s()
        _state["next_at"] = time.time() + delay
        await asyncio.sleep(delay)
