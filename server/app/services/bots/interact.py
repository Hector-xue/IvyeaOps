"""卡片跑着的时候和人的交互：逐步审批（停在卡上等你点）、插话（送进正在跑的那一轮）。

只放内存里的「此刻」状态（进程重启后正在跑的卡会被放回待执行，等着的审批自然作废）：

* ``Asks``：一张卡一个；执行层（``ChatRequest.ask``）问「能不能做这一步」→ 挂一个 future 等人回；
  30 分钟没人点 = 拒绝（无人值守不能卡死一个智能体的登录）。「这张卡都批准」之后同一张卡不再问。
* ``Inbox``：一张卡一个 ``asyncio.Queue``，执行层（支持 inject 的）从里面取插话；送没送进去由 ack 告诉调用方。

纯状态 + asyncio，不碰磁盘、不调智能体；调度器把它接到 runner 和页面上。
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

#: 逐步审批等人多久，过了就当拒绝
PERMISSION_TIMEOUT_S = 1800.0
#: 插话送进去等执行层确认多久
INJECT_ACK_S = 8.0
DECISIONS = ("approve", "session", "deny", "abort")


@dataclass
class Pending:
    id: str
    tool: str
    title: str
    input: Any
    at: float
    future: "asyncio.Future[dict]"

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "tool": self.tool, "title": self.title, "input": _short(self.input), "at": self.at}


def _short(v: Any, n: int = 1500) -> Any:
    import json
    try:
        s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1)
    except (TypeError, ValueError):
        s = str(v)
    return s if len(s) <= n else s[:n] + "…"


@dataclass
class CardAsks:
    """一张卡的逐步审批。``ask`` 交给执行层；``on_wait`` 在开始等人时回调（调度器发通知、记动态）。"""
    on_wait: Callable[[Pending], Awaitable[None]]
    on_done: Callable[[Pending, str], Awaitable[None]]
    pending: dict[str, Pending] = field(default_factory=dict)
    allow_all: bool = False
    aborted: bool = False

    async def ask(self, req: dict) -> dict:
        if req.get("kind") == "question":
            # 原生提问卡不走这里：Bot 用 [[ASK]] 标记协议（见 prompts），这里直接让它按假设往下做
            return {"answers": {}}
        if self.aborted:
            return {"allow": False, "message": "用户让这张卡停下了"}
        if self.allow_all:
            return {"allow": True, "message": ""}
        import time

        loop = asyncio.get_running_loop()
        p = Pending(id=str(req.get("id") or uuid.uuid4().hex[:8]), tool=str(req.get("tool") or ""),
                    title=str(req.get("title") or req.get("tool") or "要做一步改动")[:300],
                    input=req.get("input"), at=round(time.time(), 3), future=loop.create_future())
        self.pending[p.id] = p
        await self.on_wait(p)
        try:
            decision = await asyncio.wait_for(asyncio.shield(p.future), PERMISSION_TIMEOUT_S)
        except asyncio.TimeoutError:
            decision = {"decision": "deny", "message": f"{int(PERMISSION_TIMEOUT_S // 60)} 分钟没人批准，当作拒绝"}
        finally:
            self.pending.pop(p.id, None)
        d = decision.get("decision")
        await self.on_done(p, d)
        if d == "session":
            self.allow_all = True
        if d == "abort":
            self.aborted = True
        if d in ("approve", "session"):
            return {"allow": True, "message": ""}
        return {"allow": False, "message": decision.get("message") or ("用户让这张卡停下" if d == "abort" else "用户拒绝了这一步")}

    def resolve(self, pid: str, decision: str, message: str = "") -> bool:
        p = self.pending.get(pid)
        if p is None or p.future.done():
            return False
        p.future.set_result({"decision": decision, "message": message})
        return True

    def views(self) -> list[dict[str, Any]]:
        return [p.view() for p in self.pending.values()]


class Registry:
    """调度器持有的一份：(工作单, 卡) → 审批 / 插话箱。"""

    def __init__(self) -> None:
        self.asks: dict[tuple[str, str], CardAsks] = {}
        self.inboxes: dict[tuple[str, str], asyncio.Queue] = {}

    def open(self, key: tuple[str, str], asks: Optional[CardAsks], inbox: bool) -> tuple[Optional[CardAsks], Optional[asyncio.Queue]]:
        if asks is not None:
            self.asks[key] = asks
        q: Optional[asyncio.Queue] = asyncio.Queue() if inbox else None
        if q is not None:
            self.inboxes[key] = q
        return asks, q

    def close(self, key: tuple[str, str]) -> None:
        a = self.asks.pop(key, None)
        if a:
            for p in list(a.pending.values()):
                if not p.future.done():
                    p.future.set_result({"decision": "deny", "message": "这张卡停下了"})
        self.inboxes.pop(key, None)

    def pending(self, key: tuple[str, str]) -> list[dict[str, Any]]:
        a = self.asks.get(key)
        return a.views() if a else []

    async def inject(self, key: tuple[str, str], text: str) -> bool:
        """把一句话送进正在跑的那一轮。执行层确认收下了返回 True；没有插话箱 / 没接上返回 False。"""
        q = self.inboxes.get(key)
        if q is None:
            return False
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()

        def ack(ok: bool) -> None:
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_result, bool(ok))
        await q.put((text, ack))
        try:
            return await asyncio.wait_for(fut, INJECT_ACK_S)
        except asyncio.TimeoutError:
            return False
