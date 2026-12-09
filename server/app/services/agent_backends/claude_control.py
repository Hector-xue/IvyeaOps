"""Claude Code 的 stdin 控制协议（``--input-format stream-json --permission-prompt-tool stdio``）。纯函数。

协议（Claude Code 2.1.337 实测，见 docs/decisions/0063）：

- 先写一条 ``control_request{subtype:initialize}`` 握手，再写用户消息。握手之后，Claude 每用一个
  需要许可的工具就发 ``control_request{subtype:can_use_tool, tool_name, input, tool_use_id}``，
  停下来等 ``control_response``。
- ``AskUserQuestion`` 走同一条路（``requires_user_interaction``），答案放进
  ``updatedInput.answers``：``{问题原文: 选中的 label（多选用逗号连）}`` —— 正好是任务台提问卡
  发回来的格式。
- stdin 一直开着时再写一条用户消息 = 插话：并进**当前这一轮**（只出一个 ``result``）。所以第一个
  ``result`` 一到就关 stdin，这之后的插话算没接上。

``/agents`` 页面的 claude_driver 讲的是同一套协议，以后可以改用这里的函数。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Optional

#: 要停下来问人的工具：不是写操作，是要人做选择
QUESTION_TOOL = "AskUserQuestion"


def line(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def initialize() -> bytes:
    return line({"type": "control_request", "request_id": f"init-{uuid.uuid4().hex[:8]}",
                 "request": {"subtype": "initialize", "hooks": {}}})


def user_message(text: str) -> bytes:
    return line({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}})


def parse_can_use_tool(ev: dict) -> Optional[dict[str, Any]]:
    """``can_use_tool`` 控制请求 → {id, kind(permission|question), tool, input, tool_use_id, title}；
    不是这类请求返回 None。"""
    if ev.get("type") != "control_request":
        return None
    req = ev.get("request") or {}
    if req.get("subtype") != "can_use_tool":
        return None
    tool = str(req.get("tool_name") or "")
    inp = req.get("input") if isinstance(req.get("input"), dict) else {}
    return {"id": str(ev.get("request_id") or ""), "tool": tool, "input": inp,
            "tool_use_id": req.get("tool_use_id"),
            "kind": "question" if tool == QUESTION_TOOL else "permission",
            "title": str(req.get("description") or req.get("display_name") or tool)}


def allow(ask: dict, updated_input: Optional[dict] = None) -> bytes:
    return _response(ask["id"], {"behavior": "allow", "toolUseID": ask.get("tool_use_id"),
                                 "updatedInput": ask["input"] if updated_input is None else updated_input})


def deny(ask: dict, message: str) -> bytes:
    return _response(ask["id"], {"behavior": "deny", "toolUseID": ask.get("tool_use_id"), "message": message})


def answer(ask: dict, answers: dict[str, str]) -> bytes:
    """提问卡的答案。一个都没答 = 拒绝这次提问，让它按自己的判断继续（而不是傻等）。"""
    if not answers:
        return deny(ask, "用户没有选择，请按你的最佳判断继续，并在回答里说明你的假设。")
    return allow(ask, {**ask["input"], "answers": dict(answers)})


def unsupported(ev: dict) -> bytes:
    """不认识的控制请求：回 error，免得 Claude 一直等。"""
    return line({"type": "control_response", "response": {
        "subtype": "error", "request_id": ev.get("request_id"), "error": "unsupported"}})


def _response(request_id: str, body: dict) -> bytes:
    return line({"type": "control_response", "response": {
        "subtype": "success", "request_id": request_id, "response": body}})


def preview(tool: str, inp: dict) -> str:
    """审批卡上给人看的那一段：这一步具体要干什么。"""
    if tool == "Bash":
        return str(inp.get("command") or "")
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        body = str(inp.get("content") or inp.get("new_string") or "")
        return f"{path}\n\n{body[:1500]}" if body else path
    return json.dumps(inp, ensure_ascii=False, indent=2)[:2000]
