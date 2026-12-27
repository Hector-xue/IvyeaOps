"""长任务：先给任务号，再来取结果。

以前一次调用占着一条 HTTP 连接直到跑完，绕公网那一跳的 nginx 300 秒就断，报告其实
还在后台跑、结果却丢了（63 次板块调用里 8 次是这么没的）。
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Optional

logger = logging.getLogger("ivyea.services.capabilities")

_TTL = 2 * 3600
_tasks: dict[str, "Entry"] = {}


@dataclass
class Entry:
    owner: str
    task: "asyncio.Task[Any]"
    created: float = field(default_factory=time.time)


def _prune() -> None:
    now = time.time()
    for k in [k for k, e in _tasks.items() if e.task.done() and now - e.created > _TTL]:
        _tasks.pop(k, None)


async def run(owner: str, coro: Awaitable[Any], wait: Optional[float]) -> Any:
    """跑一个协程。wait=None 一直等到完；否则等到点还没完就返回任务号。"""
    task = asyncio.ensure_future(coro)
    if wait is None:
        return await task
    done, _ = await asyncio.wait({task}, timeout=max(0.0, wait))
    if done:
        return task.result()
    _prune()
    tid = secrets.token_hex(10)
    _tasks[tid] = Entry(owner, task)
    return {"ok": True, "pending": True, "task_id": tid}


async def collect(owner: str, tid: str, wait: float) -> Any:
    entry = _tasks.get(tid or "")
    if entry is None or entry.owner != owner:
        return {"ok": False, "error": "task_not_found",
                "detail": "任务不存在：可能已取走结果，或 IvyeaOps 中途重启过。"
                          "报告类任务请先到对应板块的历史里找，别直接重跑。"}
    done, _ = await asyncio.wait({entry.task}, timeout=max(0.0, min(wait, 60.0)))
    if not done:
        return {"ok": True, "pending": True, "task_id": tid,
                "elapsed_s": round(time.time() - entry.created)}
    if _tasks.pop(tid, None) is not entry:
        return {"ok": False, "error": "task_not_found", "detail": "回执已被领取，请勿重复提交"}
    if entry.task.cancelled():
        return {"ok": False, "error": "cancelled", "detail": "执行已取消，请先核对操作回执"}
    try:
        return entry.task.result()
    except Exception as exc:
        logger.warning("后台工具任务异常退出 %s", type(exc).__name__)
        return {"ok": False, "error": "unknown", "detail": "后台任务异常退出，请先核对操作回执"}
