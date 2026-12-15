"""撞上限之后：换号还是等重置（登记给 agent_backends.limits，ADR-0074）。

两个入口：

* ops 自己跑的活（任务台、报告、审计、自动修复）—— 适配器抛 ``kind=limit``，limits 调到这里的 :func:`recover`。
* 用户在终端里开的会话 —— ops 在那一家的设置里装一个「撞上限」钩子（适配器的 hook_* 三件套）。
  钩子把请求写进 ``<账号库>/_hits/<id>.req``，这里的 :func:`hooks_loop` 读到后同样走 :func:`recover`，
  把结论写回 ``<id>.ans``；钩子据此叫醒那个会话接着做（换好号了马上、没号就等到重置）。
  走文件不走 HTTP：钩子不用拿 ops 的登录凭据，目录本身 0700 就是边界。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Dict, Optional

from app.services.agent_backends import limits

from . import registry, service, vault
from .terminal_hook import HOOK_FILE, hits_dir, hook_command

logger = logging.getLogger("ivyea.services.cli_accounts.resume")

HOOK_TICK_S = 2.0
#: 钩子写了请求多久没被处理就算作废（ops 当时没在跑）
STALE_S = 10 * 60


# ── 换号 / 等重置 ────────────────────────────────────────────────────────────

def _reset_from_quota(agent_id: str) -> Optional[float]:
    from ..quota import service as quota_service
    from . import policy
    return policy.reset_of(quota_service.snapshot(agent_id))


async def recover(agent_id: str, resets_at: Optional[float]) -> limits.Recovery:
    adapter = registry.get(agent_id)
    label = adapter.label if adapter else agent_id
    if not service.resume_on_limit():
        return limits.Recovery("none", f"{label} 额度用完了")
    if adapter is not None and not adapter.unsupported():
        rec = await service.switch_after_limit(adapter, resets_at)
        if rec is not None:
            return rec
    until = resets_at or _reset_from_quota(agent_id)
    if until and until > time.time():
        return limits.Recovery("wait", f"{label} 额度用完了，{limits.when(until)} 重置", until)
    return limits.Recovery("none", f"{label} 额度用完了，也没有别的账号可换")


def install() -> None:
    limits.register(recover)


# ── 终端会话的钩子 ───────────────────────────────────────────────────────────

async def handle_hit(req: Dict[str, Any]) -> Dict[str, Any]:
    """一次终端会话撞上限：回 {action, note, until}（钩子据此决定马上叫醒、等到点再叫醒还是不管）。"""
    provider = str(req.get("provider") or "")
    detail = str(req.get("detail") or "")
    # 撞的是一时的请求频率限制（Rate limit reached，过几秒就好）而不是额度见底：不动账号
    if detail and not limits.looks_like_limit(detail):
        return {"action": "none", "note": ""}
    rec = await recover(provider, None)
    return {"action": rec.action, "note": rec.note, "until": rec.until}


async def _process_hits() -> None:
    d = hits_dir()
    now = time.time()
    for req_path in sorted(d.glob("*.req")):
        ans_path = req_path.with_suffix(".ans")
        try:
            req = json.loads(req_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue                                  # 可能还没写完，下一轮再读
        req_path.unlink(missing_ok=True)
        if now - float(req.get("at") or 0) > STALE_S:
            continue
        try:
            ans = await handle_hit(req)
        except Exception:  # noqa: BLE001
            logger.exception("处理终端撞上限请求出错")
            ans = {"action": "none", "note": ""}
        vault.write_private(ans_path, json.dumps(ans, ensure_ascii=False).encode("utf-8"))
    for old in d.glob("*.ans"):
        try:
            if now - old.stat().st_mtime > STALE_S:
                old.unlink(missing_ok=True)
        except OSError:
            pass


def _any_hook_on() -> bool:
    for a in registry.ADAPTERS.values():
        try:
            if a.hook_state(HOOK_FILE) is True:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def refresh_installed() -> None:
    """装过钩子的：按当前的解释器 / 脚本路径重新登记一遍（升级 ops 后旧命令可能指向不存在的路径）。"""
    for a in registry.ADAPTERS.values():
        try:
            if a.hook_state(HOOK_FILE) is True:
                a.hook_install(hook_command(a.id), HOOK_FILE)
        except Exception:  # noqa: BLE001
            logger.warning("刷新 %s 的终端钩子失败", a.id, exc_info=True)


async def hooks_loop() -> None:
    """只在有人装了终端钩子时才每 2 秒看一眼（没装就隔一分钟确认一次）。"""
    refresh_installed()
    while True:
        try:
            on = _any_hook_on()
            if on:
                await _process_hits()
        except Exception:  # noqa: BLE001
            logger.warning("终端撞上限钩子轮询出错", exc_info=True)
            on = False
        await asyncio.sleep(HOOK_TICK_S if on else 60)
