"""外部智能体那一轮里「停下来等人」的那几步：写操作审批、提问卡。

后端（如 Claude 的 stdin 控制协议）调 ``ask(...)``，这里发一张卡到任务台、挂起等用户点；
用户的决定从路由（线程池里的同步函数）经 ``resolve_*`` 送回那个事件循环。

和 IvyeaAgent 那边的语义对齐：
- 审批：approve（这一步）/ session（这一轮里同一个工具都放行）/ deny / abort（拒绝并停掉这一轮）；
  到点没人点 = 拒绝（方向安全），发 ``permission_timeout``。
- 提问卡：到点没人选 = 让它按自己的判断继续，发 ``question_timeout``。
"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.services.agent_backends.claude_control import preview

from .frames import frame

PERMISSION_TIMEOUT_S = 600.0
QUESTION_TIMEOUT_S = 300.0

_OPTIONS = [{"key": "approve", "label": "批准这一步"}, {"key": "session", "label": "这一轮都批准"},
            {"key": "deny", "label": "拒绝"}, {"key": "abort", "label": "拒绝并停止"}]
#: 改东西的工具（审批卡标成有破坏性）
_WRITES = {"Bash", "Write", "Edit", "MultiEdit", "NotebookEdit"}


@dataclass
class _Pending:
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future
    session_id: str
    kind: str


_PENDING: dict[str, _Pending] = {}
_LOCK = threading.Lock()


@dataclass
class TurnAsks:
    """一轮的「问人」状态。emit 把帧送进这一轮的队列；on_permission 给调用方记账（归属/留痕/推送）。"""
    session_id: str
    emit: Callable[[Any], Awaitable[None]]
    on_permission: Callable[[str, str, str], None] = lambda rid, title, op: None
    on_decision: Callable[[str, str], None] = lambda rid, decision: None
    abort: Callable[[], None] = lambda: None
    approved_tools: set[str] = field(default_factory=set)

    async def ask(self, req: dict) -> dict:
        if req.get("kind") == "question":
            return await self._question(req)
        return await self._permission(req)

    def _wait(self, kind: str) -> tuple[str, asyncio.Future]:
        rid = f"ext-{kind[0]}-{uuid.uuid4().hex[:12]}"
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        with _LOCK:
            _PENDING[rid] = _Pending(loop, fut, self.session_id, kind)
        return rid, fut

    async def _permission(self, req: dict) -> dict:
        tool = str(req.get("tool") or "")
        if tool in self.approved_tools:
            return {"allow": True}
        rid, fut = self._wait("permission")
        title = f"{tool}：{req.get('title') or tool}" if req.get("title") and req.get("title") != tool else tool
        self.on_permission(rid, title, tool)
        await self.emit(frame("permission_request", {
            "request_id": rid, "session_id": self.session_id, "op_type": tool, "title": title,
            "preview": preview(tool, req.get("input") or {}), "options": _OPTIONS,
            "destructive": tool in _WRITES, "risk": "R2",
            "expires_at": time.time() + PERMISSION_TIMEOUT_S}))
        try:
            choice = await asyncio.wait_for(fut, PERMISSION_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.on_decision(rid, "timeout")
            await self.emit(frame("permission_timeout", {"request_id": rid, "session_id": self.session_id}))
            return {"allow": False, "message": "审批等待超时，这一步没有执行"}
        finally:
            with _LOCK:
                _PENDING.pop(rid, None)
        if choice == "session":
            self.approved_tools.add(tool)
        if choice in ("approve", "session"):
            return {"allow": True}
        if choice == "abort":
            self.abort()
            return {"allow": False, "message": "用户拒绝并停止了这一轮"}
        return {"allow": False, "message": "用户拒绝了这一步"}

    async def _question(self, req: dict) -> dict:
        rid, fut = self._wait("question")
        qs = []
        for q in (req.get("input") or {}).get("questions") or []:
            qs.append({"question": str(q.get("question") or ""), "header": str(q.get("header") or ""),
                       "multi_select": bool(q.get("multiSelect")),
                       "options": [{"label": str(o.get("label") or ""), "description": str(o.get("description") or "")}
                                   for o in q.get("options") or []]})
        await self.emit(frame("question_request", {
            "request_id": rid, "session_id": self.session_id, "questions": qs,
            "timeout_s": int(QUESTION_TIMEOUT_S), "expires_at": time.time() + QUESTION_TIMEOUT_S}))
        try:
            answers = await asyncio.wait_for(fut, QUESTION_TIMEOUT_S)
        except asyncio.TimeoutError:
            await self.emit(frame("question_timeout", {"request_id": rid, "session_id": self.session_id}))
            return {"answers": {}}
        finally:
            with _LOCK:
                _PENDING.pop(rid, None)
        return {"answers": dict(answers or {})}


def _resolve(request_id: str, session_id: str, kind: str, value: Any) -> bool:
    with _LOCK:
        p = _PENDING.get(request_id)
    if not p or p.kind != kind or (session_id and p.session_id != session_id):
        return False

    def settle() -> None:
        if not p.future.done():
            p.future.set_result(value)
    p.loop.call_soon_threadsafe(settle)
    return True


def resolve_permission(request_id: str, session_id: str, choice: str) -> bool:
    """用户点了审批卡。False = 这张卡不在等了（超时、轮次已结束、另一个页签点过）。"""
    return _resolve(request_id, session_id, "permission", choice)


def resolve_question(request_id: str, session_id: str, answers: dict[str, str]) -> bool:
    return _resolve(request_id, session_id, "question", dict(answers))


def is_external_request(request_id: str) -> bool:
    return str(request_id or "").startswith("ext-")
