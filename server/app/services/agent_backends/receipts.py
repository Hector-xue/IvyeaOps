"""根据协议事件和本轮工具消息核对最终执行状态，不读取业务配置。"""
from __future__ import annotations

import json
import re
from typing import Any


def message_state(name: str, content: Any) -> str:
    """兼容配套客户端文本包装。仅传入 role=tool 的内容，空串表示没发现失败。"""
    mcp = name == "mcp_call_tool" or name.startswith("mcp__")
    board = name in ("ivyea_ops_call_tool", "ivyea_ops_read_result")
    if name and not (mcp or board):
        return ""
    text = str(content or "").strip()
    marked = text.startswith("[工具返回错误]")
    if marked:
        text = text[len("[工具返回错误]"):].strip()
    if text.startswith(("未配置 MCP 服务器", "MCP 错误（", "MCP 调用出错（", "已拦截：", "已跳过：",
                        "计划模式（只读）", "需要 server 和 tool", "arguments 不是合法", "已取消：",
                        "用户终止", "用户已终止", "用户刚刚拒绝")) or re.match(r"^\S+ (缺必填参数|不认识参数|没有工具)", text):
        return "error"
    try:
        data = json.loads(text) if isinstance(content, str) else content
    except ValueError:
        data = None
    if isinstance(data, dict) and (marked or board or "tool" in data or data.get("isError") is True
                                   or (mcp and data.get("pending") is True and data.get("ok") is True)):
        state = str(data.get("state") or data.get("error") or "")
        if state in ("partial", "unknown", "timeout", "cancelled", "submitted", "pending"):
            return state
        if board and state and state != "ok":
            return "error"
        if data.get("pending"):
            return "pending"
        if data.get("ok") is False or data.get("isError") is True:
            return "error"
    if marked:
        return "error"
    if board and (not isinstance(data, dict) or data.get("ok") is not True):
        return "unknown"
    return ""


def final_state(frame: dict[str, Any], steps: dict[str, str], names: dict[str, str]) -> str:
    """模型写完正文只说明这一轮结束，不能覆盖工具错误。"""
    if frame.get("cancelled"):
        return "stopped"
    if frame.get("ok", True) is not True or frame.get("error"):
        return "error"
    if frame.get("pending"):
        return "pending"
    # 1.17.1 的 Agent 对并行调用也按原顺序写回，只投影末 30 条 role/content。
    # 数量对不上时不可按索引硬配，也不能接受工具桥、MCP 仅代表传输的 ok。
    messages = frame.get("messages")
    rows = []
    if isinstance(messages, list):
        for row in reversed(messages):
            if not isinstance(row, dict):
                continue
            if row.get("role") == "user":
                break
            if row.get("role") == "tool":
                rows.append(row)
    if len(steps) == len(rows):
        for key, row in zip(steps, reversed(rows)):
            name = names.get(key) or str(row.get("name") or "")
            if row.get("tool_call_id") not in (None, key):
                return "unknown"
            state = message_state(name, row.get("content"))
            if state and steps[key] == "ok":
                steps[key] = state
    else:
        for key, name in names.items():
            if steps[key] == "ok" and name.startswith(("ivyea_ops_", "mcp__", "mcp_call_tool")):
                return "unknown"
        if rows:
            return "unknown"
    states = set(steps.values())
    if frame.get("readonly_blocked"):
        states.add("blocked")
    if "timeout" in states:
        return "timeout"
    if states.intersection({"pending", "submitted"}):
        return "pending"
    if "unknown" in states or "running" in states:
        return "unknown"
    if "partial" in states:
        return "partial"
    if "cancelled" in states:
        return "stopped"
    if states - {"ok"}:
        return "partial" if len(steps) > 1 and "ok" in states else "error"
    return "done" if isinstance(frame.get("text"), str) and frame["text"].strip() else "unknown"
