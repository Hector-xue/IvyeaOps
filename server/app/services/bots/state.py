"""调度器和卡片执行共用的「此刻」状态：在跑的卡、各家占用、实时尾巴、唤醒事件、逐步审批 / 插话箱。

都在内存里（进程重启后由 ``scheduler.recover`` 从磁盘重建该跑的）。改工作单一律走 :func:`update`：
同一个工作单的读改写串行，卡片任务和用户操作不会互相覆盖。

别处要换掉通知（测试）就换 ``state.notify``；本包里一律写 ``state.notify(...)`` 调用，不 from-import。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from app.services.bots import interact, store
from app.services.bots.model import now

logger = logging.getLogger("ivyea.services.bots")

#: 执行中的正文只在内存里留尾巴，给页面看「正在写什么」
LIVE_TAIL = 4000
#: 卡片动态里「正在调用 X」这类进度，同一张卡最快多久记一条
STEP_EVERY = 1.5

locks: dict[str, asyncio.Lock] = {}
loops: dict[str, asyncio.Task] = {}
card_tasks: dict[tuple[str, str], asyncio.Task] = {}
managed_cards: set[tuple[str, str]] = set()
#: 在跑的卡占着哪几个引擎（赛跑时一张卡占好几家；分身占它落到的那家引擎）
card_bots: dict[tuple[str, str], list[str]] = {}
#: 每个引擎正在跑几张（按引擎记，不按分身：同一个登录同时只能跑一张）
busy: dict[str, int] = {}
wake: dict[str, asyncio.Event] = {}
changed: dict[str, asyncio.Event] = {}
live_tail: dict[tuple[str, str], dict[str, Any]] = {}
bg: set[asyncio.Task] = set()
#: 用户插话没送进去、要「停下重来」的卡：取消时不当成暂停
restarting: set[tuple[str, str]] = set()
#: 在排队等别的工作单让出引擎的卡 → 在等哪几家（页面上卡片写「排队 · 等 X」；动态只写一次）
queued: dict[tuple[str, str], str] = {}
ix = interact.Registry()


def lock(mid: str) -> asyncio.Lock:
    return locks.setdefault(mid, asyncio.Lock())


def poke(mid: str) -> None:
    """有变化：叫醒调度循环，并让在等动态的页面立刻返回。"""
    wake.setdefault(mid, asyncio.Event()).set()
    ev = changed.pop(mid, None)
    if ev:
        ev.set()


async def wait_change(mid: str, timeout: float) -> None:
    ev = changed.setdefault(mid, asyncio.Event())
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass


def event(mid: str, kind: str, text: str, *, card: str = "", **extra: Any) -> None:
    store.append_event(mid, kind, text, card=card, **extra)
    poke(mid)


async def update(mid: str, fn: Callable[[dict[str, Any]], Any]) -> tuple[dict[str, Any], Any]:
    async with lock(mid):
        m = store.load(mid)
        if m is None:
            raise KeyError(mid)
        out = fn(m)
        store.save(m)
    poke(mid)
    return m, out


def spawn(coro: Awaitable[Any]) -> asyncio.Task:
    t = asyncio.ensure_future(coro)
    bg.add(t)
    t.add_done_callback(bg.discard)
    return t


def live(mid: str) -> dict[str, dict[str, Any]]:
    """执行中各卡的实时尾巴（不落盘）：{cid: {text, step, asks}}。asks = 等你批准的那几步。"""
    out = {}
    for (m, cid), v in live_tail.items():
        if m == mid:
            out[cid] = {**v, "asks": ix.pending((m, cid))}
    return out


def poke_all() -> None:
    """一张卡做完、让出了引擎：叫醒所有在调度的工作单（别的工作单可能有卡在排队等这一家）。"""
    for mid, t in list(loops.items()):
        if not t.done():
            poke(mid)


def running_cards() -> list[tuple[str, str]]:
    return [*card_tasks, *managed_cards]


def is_looping(mid: str) -> bool:
    t = loops.get(mid)
    return bool(t and not t.done())


#: 工作单做完（汇报写好、状态 done）后要叫的钩子：任务来源写回结果等（ADR-0084）。别的模块用 on_done 登记
done_hooks: list[Callable[[dict[str, Any]], Awaitable[None]]] = []


def on_done(fn: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
    if fn not in done_hooks:
        done_hooks.append(fn)


async def fire_done(m: dict[str, Any]) -> None:
    for fn in list(done_hooks):
        try:
            await fn(m)
        except Exception:  # noqa: BLE001 —— 一个钩子坏了不影响别的、也不影响工作单
            logger.warning("工作单做完的钩子出错", exc_info=True)


async def notify(event_name: str, title: str, body: str, level: str = "info") -> None:
    try:
        from app.services import notify as _notify
        await _notify.send(event_name, title, body, level=level)
    except Exception:  # noqa: BLE001 —— 通知失败不影响调度
        logger.debug("Bot 通知没发出去", exc_info=True)


def mark_needs(m: dict[str, Any], c: dict[str, Any], kind: str, text: str, link: str = "", **extra: Any) -> None:
    c["status"] = "needs_you"
    c["needs"] = {"kind": kind, "text": text, **({"link": link} if link else {}), "at": now(), **extra}
    c["updated_at"] = now()
