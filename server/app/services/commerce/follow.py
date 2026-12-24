"""只回查已由人提交的工单。进程恢复不补发写操作。"""
from __future__ import annotations

import asyncio
import logging

from . import ledger

logger = logging.getLogger(__name__)


def tick():
    from app.services.listing import publishing
    from app.services import lingxing_operate
    lingxing_operate.refresh_deliveries()
    for order in ledger.due():
        try:
            if order["kind"] == "listing":
                publishing.check(order["scope"], order["id"])
            elif order["status"] == "queued":
                from . import forms
                forms.check(order)
        except Exception:
            logger.warning("工单回查暂时不可用 %s", order["id"], exc_info=True)


async def loop():
    while True:
        await asyncio.sleep(30)
        try:
            await asyncio.to_thread(tick)
        except Exception:
            logger.warning("工单回查中断", exc_info=True)
