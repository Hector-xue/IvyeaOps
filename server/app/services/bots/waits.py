"""撞额度上限、又没有别家能接：**等重置后自动接着做**（学 Orca 的 wait-for-reset，ADR-0084）。

以前卡片进「需要你 · 额度用完了」就停在那，额度早重置了也要人回来点「再做一次」。现在：

* 知道重置时间（智能体报错里带的 ``resets_at``，没有就查「AI 额度」里这一家最紧那个窗口的重置时间）
  → 记在 ``needs.resume_at``，卡片上写「X 点左右自动接着做」；
* 一个 30 秒的巡检（:func:`loop`）到点把卡放回待执行、工作单接着调度。看的是落盘的状态，服务重启也不丢；
* 用户点「别等了」（:func:`stop_waiting`）：不自动接，留给他改派 / 跳过 / 再做一次。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable, Optional

from app.services.bots import state, store
from app.services.bots.model import card_by_id, now

logger = logging.getLogger("ivyea.services.bots.waits")

TICK_S = 30.0
#: 重置时间之后再等这么久才接（各家的重置时间是约数，早了会再撞一次）
GRACE_S = 120.0
#: 太远的重置时间（比如一周额度）也照样等，但最多等这么久就不自动了
MAX_WAIT_S = 8 * 86400


def resume_at(c: dict[str, Any]) -> Optional[float]:
    need = c.get("needs") or {}
    if c.get("status") != "needs_you" or need.get("kind") != "limit" or need.get("no_wait"):
        return None
    at = need.get("resume_at")
    return float(at) if at else None


def due(missions: Iterable[dict[str, Any]], at: float) -> list[tuple[str, str]]:
    """到点该接着做的卡。纯函数。"""
    out = []
    for m in missions:
        if m.get("status") not in ("running", "needs_you"):
            continue
        for c in m.get("cards") or []:
            r = resume_at(c)
            if r is not None and r <= at:
                out.append((m["id"], c["id"]))
    return out


def plan_resume(resets_at: Optional[float], at: Optional[float] = None) -> Optional[float]:
    """重置时间 → 什么时候接着做（加一点余量）。没有 / 已过太久 / 太远返回 None。纯函数。"""
    at = time.time() if at is None else at
    if not resets_at:
        return None
    r = float(resets_at) + GRACE_S
    if r - at > MAX_WAIT_S:
        return None
    return max(r, at + 5)


def reset_from_quota(engine: str) -> Optional[float]:
    """智能体报错里没带重置时间：看「AI 额度」里这一家用满的那个窗口什么时候重置。"""
    try:
        from app.services.quota import service as quota
        return quota.reset_at_for_agent(engine)
    except Exception:  # noqa: BLE001 —— 读不到就当不知道
        logger.debug("查额度重置时间失败", exc_info=True)
    return None


def when(ts: float) -> str:
    t = time.localtime(ts)
    today = time.localtime()
    day = "" if t.tm_yday == today.tm_yday and t.tm_year == today.tm_year else f"{t.tm_mon} 月 {t.tm_mday} 日 "
    return f"{day}{t.tm_hour:02d}:{t.tm_min:02d}"


async def sweep(at: Optional[float] = None) -> int:
    """到点的卡放回待执行、工作单接着调度。返回接了几张。"""
    from app.services.bots import scheduler
    at = time.time() if at is None else at
    hits = due(await asyncio.to_thread(store.all_missions), at)
    for mid, cid in hits:
        def back(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            if cc is None or resume_at(cc) is None:
                return
            cc["status"] = "ready"
            cc["needs"] = None
            cc["updated_at"] = now()
            if x["status"] == "needs_you":
                x["status"] = "running"
        try:
            await state.update(mid, back)
        except KeyError:
            continue
        state.event(mid, "note", "额度重置了，接着做", card=cid)
        scheduler.ensure_loop(mid)
    return len(hits)


async def loop() -> None:
    while True:
        try:
            await sweep()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 —— 巡检自己出错不能停
            logger.exception("等额度重置的巡检出错")
        await asyncio.sleep(TICK_S)


def stop_waiting(m: dict[str, Any], cid: str) -> bool:
    """「别等了」：不自动接（在 state.update 里调）。返回是不是真的在等。"""
    c = card_by_id(m, cid)
    if c is None or resume_at(c) is None:
        return False
    c["needs"] = {**c["needs"], "no_wait": True,
                  "text": "额度用完了。不等重置了：可以改派给别家、跳过，或者额度回来后点「再做一次」。"}
    c["updated_at"] = now()
    return True
