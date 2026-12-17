"""到点把「等额度重置」的卡放回待执行、工作单接着调度（:mod:`waits` 的巡检那一半，ADR-0084）。

单独一个模块：它要叫调度（scheduler），而 waits 的判断要给 execution 用 —— 放一起会成环。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from app.services.bots import scheduler, state, store, waits
from app.services.bots.model import card_by_id, now

logger = logging.getLogger("ivyea.services.bots.resume")

TICK_S = 30.0


async def sweep(at: Optional[float] = None) -> int:
    """到点的卡放回待执行、工作单接着调度。返回接了几张。"""
    at = time.time() if at is None else at
    hits = waits.due(await asyncio.to_thread(store.all_missions), at)
    for mid, cid in hits:
        def back(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            if cc is None or waits.resume_at(cc) is None:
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
