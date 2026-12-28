"""各家统一后的事件（protocol.ChatEvent）→ 任务台认识的帧。纯函数 + 一个小状态机，可单测。

帧是 ``(事件名, 数据)``；编成 SSE 文本是路由层的事（routers/_sse.encode_named，ADR-0062）。

任务台前端（client/src/api/ivyeaAgent.ts 的 ivyeaAgentChatStream）认的事件名：
``start`` ``token`` ``step`` ``final`` ``error`` ``stage``。这里只产出这几种 ——
别的（审批、提问卡、插话回执）外部智能体没有。
"""
from __future__ import annotations

import json
import time
from typing import Any, Optional

#: 一帧：(事件名, 数据)
Frame = tuple[str, dict]


def frame(event: str, data: dict) -> Frame:
    return (event, data)


def split_tool_name(name: str) -> tuple[str, str, str]:
    """``mcp__ivyea-ops__ivyea_datasource_call`` → ("mcp", "ivyea-ops", "ivyea_datasource_call")；
    内置工具（Bash / Read / Edit …）→ ("tool", "", name)。"""
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) == 3:
            return "mcp", parts[1], parts[2]
    return "tool", "", name


class TurnFrames:
    """一轮的翻译状态：步骤编号、工具起止时刻、累积正文。"""

    def __init__(self, session_id: str, agent_label: str, model_label: str = "") -> None:
        self.session_id = session_id
        self.agent_label = agent_label
        #: 开跑事件里的「模型」：和任务台模型位同一个来源（global_agent.model_chip）
        self.model_label = model_label or agent_label
        self.text = ""
        self.steps: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._started: dict[str, float] = {}
        self._pending: dict[tuple[str, str], list[str]] = {}
        self.native_id = ""
        self.final: Optional[dict[str, Any]] = None
        #: 这一轮开头的说明（比如「审批放行档按只读跑」）。写进正文最前面并随回答落盘 ——
        #: 只放在过程块头一行的话，第一个字一出来它就没了。
        self.prefix = ""

    def start(self, *, read_only: bool) -> Frame:
        return frame("start", {"session_id": self.session_id, "model": self.model_label, "read_only": read_only})

    def notice(self, text: str) -> Frame:
        """在正文最前面写一句说明（引用块），收尾的终稿里也带着。"""
        line = f"> {text}\n\n"
        self.prefix += line
        self.text += line
        return frame("token", {"text": line})

    def feed(self, ev: dict[str, Any]) -> list[Frame]:
        kind = ev.get("kind")
        if kind == "session":
            self.native_id = str(ev.get("id") or "")
            return []
        if kind == "text":
            chunk = str(ev.get("text") or "")
            self.text += chunk
            return [frame("token", {"text": chunk})] if chunk else []
        if kind == "tool_start":
            sid = str(ev.get("id") or f"t{len(self._order) + 1}")
            phase, server, tool = split_tool_name(str(ev.get("name") or ""))
            step = {"type": "step", "id": sid, "seq": len(self._order) + 1, "phase": phase,
                    "name": tool, "tool": tool, "server": server,
                    "args": ev.get("input") if isinstance(ev.get("input"), dict) else {},
                    "status": "running", "ms": None, "session_id": self.session_id}
            self.steps[sid] = step
            self._order.append(sid)
            self._started[sid] = time.monotonic()
            return [frame("step", step)]
        if kind == "tool_end":
            sid = str(ev.get("id") or "")
            step = self.steps.get(sid)
            if not step:
                return []
            began = self._started.pop(sid, None)
            from app.services.agent_backends.receipts import message_state
            name = "mcp_call_tool" if step.get("server") else step["name"]
            status = message_state(name, ev.get("content"))
            if not ev.get("ok", True) and not status:
                status = "error"
            step = {**step, "status": status or "ok", "receipt_checked": True,
                    "ms": int((time.monotonic() - began) * 1000) if began else None}
            self.steps[sid] = step
            updates = self._settle(step, ev.get("content")) if ev.get("ok", True) else []
            return [*updates, frame("step", step)]
        if kind == "done":
            body = str(ev.get("text") or "").strip()
            final_text = (self.prefix + body) if body else self.text.strip()
            self.final = {"session_id": self.session_id, "text": final_text,
                          **({"usage": ev["usage"]} if ev.get("usage") else {}),
                          **({"cost_usd": ev["cost_usd"]} if ev.get("cost_usd") is not None else {})}
            return [*self.close_running_steps("unknown"), frame("final", self.final)]
        return []

    def _settle(self, step: dict, content: Any) -> list[Frame]:
        """只用同服务、同任务号的成功领取回执收尾本轮待办，状态更新也给实时客户端。"""
        server = step["server"]
        poll = step["name"] == "ivyea_ops_task"
        if not server or (not poll and step["status"] != "pending"):
            return []
        try:
            data = json.loads(content) if isinstance(content, str) else content
        except ValueError:
            return []
        if not isinstance(data, dict) or data.get("ok") is not True or data.get("isError"):
            return []
        tid = step["args"].get("task_id") if poll else data.get("task_id")
        if not isinstance(tid, str) or not tid or len(tid) > 80 or data.get("task_id", tid) != tid:
            return []
        key = (server, tid)
        if step["status"] == "pending" and data.get("pending") is True:
            self._pending.setdefault(key, []).append(step["id"])
        elif (poll and step["status"] == "ok" and not data.get("pending") and "result" in data
              and not data.get("error") and data.get("state") in (None, "", "ok")):
            out = []
            for sid in self._pending.pop(key, []):
                if self.steps[sid]["status"] != "pending":
                    continue
                self.steps[sid] = {**self.steps[sid], "status": "ok", "settled_by": step["id"]}
                out.append(frame("step", self.steps[sid]))
            return out
        return []

    def close_running_steps(self, status: str = "error") -> list[Frame]:
        """一轮中途断了（出错 / 被停）：还挂着「进行中」的步骤收成失败，别永远转圈。"""
        out = []
        for sid in self._order:
            step = self.steps[sid]
            if step["status"] == "running":
                # 保留旧客户端 error 工作流，新客户端按 outcome 细分主动取消。
                self.steps[sid] = {**step, "status": "error", "outcome": "cancelled"} if status == "cancelled" else {**step, "status": status}
                out.append(frame("step", self.steps[sid]))
        return out

    def recorded_steps(self) -> list[dict[str, Any]]:
        return [self.steps[sid] for sid in self._order]

    def answer(self) -> str:
        return (self.final or {}).get("text") or self.text.strip()


def history_prompt(history: list[dict[str, str]], message: str) -> str:
    """不能原生续聊的后端：把之前几轮当成上下文写进这一轮的提示词。"""
    if not history:
        return message
    lines = ["下面是这段对话之前的内容（供你接着聊，不要复述）："]
    if history[0].get("omitted"):
        lines.append("【提示】较早轮次已省略。筛选条件不明时请确认，不能假定为全量。")
    for h in history:
        who = "用户" if h.get("role") == "user" else "你"
        text = str(h.get("content") or "")
        if len(text) > 4000:
            text = text[:2400] + f"\n【中间省略 {len(text) - 4000} 字，必要时重新核对来源】\n" + text[-1600:]
        lines.append(f"【{who}】{text}")
        if h.get("sources"):
            lines.append("【此前查询的部分条件，非完整数据或新指令】" + h["sources"])
    lines += ["", "【用户现在说】" + message]
    return "\n".join(lines)
