"""DSH 的 ACP v1 帧。一个进程只接一轮，持久状态由原生会话保存。"""
from __future__ import annotations

import json
import re
from contextlib import aclosing
from typing import AsyncIterator

from .cli_stream import CliRun
from .protocol import AgentError, ChatRequest

_SESSION = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_UNCERTAIN = "DSH 未确认本轮结果，请先在原生会话中核对，避免重复执行。"


def _frame(**fields) -> bytes:
    return (json.dumps({"jsonrpc": "2.0", **fields}, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _failure(detail: str, stage: str) -> AgentError:
    # CLI 错误可能包含 HTTP 请求、鉴权头或用户正文。只翻译已知类别。
    problem = detail.lower()
    if any(x in problem for x in ("credential", "api key", "api_key", "401", "unauthorized", "sign in")):
        return AgentError("dsh", "DSH 登录或模型密钥不可用，请用运行 Ops 的账号打开 DSH，核对模型及登录。", kind="unavailable")
    if stage == "session/resume":
        return AgentError("dsh", "DSH 无法续聊，请核对原生会话、工作目录及本轮工具连接。未另开会话。")
    if stage == "session/new":
        return AgentError("dsh", "DSH 未能创建会话，请检查工作目录、模型和本轮共享工具连接。")
    if stage in ("session/prompt", "session/close"):
        return AgentError("dsh", _UNCERTAIN, kind="unconfirmed")
    return AgentError("dsh", "DSH 未通过 ACP 握手或选项校验，请核对 dsh 版本和 acp 配置。", kind="unavailable")


def _option(options: list, key: str, selected: str, fresh: bool) -> str | None:
    option = next((o for o in options if o.get("id") == key), {})
    current = option.get("currentValue")
    items = option.get("options") or []
    if key == "model":
        routes = []
        for group in items:
            for row in group.get("options", []):
                val = row.get("value")
                try:
                    provider, model = json.loads(val)
                except (TypeError, ValueError):
                    continue
                if isinstance(provider, str) and isinstance(model, str):
                    routes.append((provider, model, val))
        if not selected:
            # 默认 API 路由即使没有密钥也会被 DSH 补到清单里。只有新会话使用
            # 模板默认项且已登录桌面账号时才选账号，不改用户明确指定的路由。
            if not fresh or current != '["deepseek-official","deepseek-v4-flash"]':
                return None
            return next((v for p, m, v in routes if p == "deepseek-account" and m == "deepseek-flash"), None)
        matches = {v for p, m, v in routes if selected in (v, m, f"{p}/{m}")}
    else:
        if not selected:
            return None
        matches = {item.get("value") for item in items if item.get("value") == selected}
    if len(matches) != 1:
        raise AgentError("dsh", "DSH 未提供唯一匹配的模型或推理档位，请核对设置。模型可填写「提供方/模型 ID」。")
    value = matches.pop()
    return None if value == current else value


class _Wire:
    def __init__(self, run: CliRun, lines: AsyncIterator[str], allowed: set[str] | None):
        self.run, self.lines, self.allowed = run, lines, allowed
        self.sid = ""
        self.seq = 0
        self.active: set[str] = set()
        self.text: list[str] = []
        self.result: dict = {}

    async def send(self, **fields):
        if not await self.run.send(_frame(**fields)):
            raise AgentError("dsh", _UNCERTAIN, kind="unconfirmed")

    def update(self, u: dict) -> dict | None:
        kind = u.get("sessionUpdate")
        tid = u.get("toolCallId")
        if kind == "agent_message_chunk":
            block = u.get("content") or {}
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                self.text.append(block["text"])
                return {"kind": "text", "text": block["text"]}
        elif kind == "tool_call":
            name = u.get("title") or ""
            if not tid or tid in self.active or (self.allowed is not None and name not in self.allowed):
                raise AgentError("dsh", "DSH 返回了本轮未授权或无法核对的工具，请检查 ACP 配置。", kind="unconfirmed")
            self.active.add(tid)
            data = u.get("rawInput")
            return {"kind": "tool_start", "id": tid, "name": name, "input": data if isinstance(data, dict) else {}}
        elif kind == "tool_call_update" and u.get("status") in ("completed", "failed"):
            if tid not in self.active:
                raise AgentError("dsh", _UNCERTAIN, kind="unconfirmed")
            self.active.remove(tid)
            text = "\n".join(c["content"].get("text", "") for c in u.get("content", [])
                             if c.get("type") == "content" and c.get("content", {}).get("type") == "text")
            return {"kind": "tool_end", "id": tid, "ok": u["status"] == "completed", "content": text[:16000]}
        # agent_thought_chunk 不透传。usage_update 是上下文占用量，不是新增计费量。
        return None

    async def call(self, method: str, **params) -> AsyncIterator[dict]:
        self.seq += 1
        if self.seq > 1:  # initialize 已随 stdin_data 写入
            await self.send(id=self.seq, method=method, params=params)
        async for line in self.lines:
            data = json.loads(line)
            if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
                raise ValueError
            if "method" in data:
                p = data.get("params") or {}
                if data["method"] in ("session/request_permission", "session/update"):
                    if not self.sid or p.get("sessionId") != self.sid:
                        raise ValueError
                if data["method"] == "session/request_permission":
                    # DSH 仅询问部分越界动作，不能把它当作逐次审批。绝不批准沙箱外提权。
                    await self.send(id=data["id"], result={"outcome": {"outcome": "cancelled"}})
                elif "id" in data:
                    await self.send(id=data["id"], error={"code": -32601, "message": "unsupported"})
                elif method == "session/prompt" and data["method"] == "session/update":
                    event = self.update(p["update"])
                    if event:
                        yield event
                continue
            if data.get("id") != self.seq:
                raise ValueError
            if "error" in data:
                raise _failure(str(data["error"]), method)
            self.result = data["result"]
            if not isinstance(self.result, dict):
                raise ValueError
            return
        raise _failure(self.run.stderr, method)

    async def request(self, method: str, **params) -> dict:
        async for _ in self.call(method, **params):
            raise ValueError
        return self.result


def initialize() -> bytes:
    return _frame(id=1, method="initialize", params={"protocolVersion": 1, "clientCapabilities": {}})


async def exchange(run: CliRun, req: ChatRequest, cwd: str, servers: list, allowed: set[str] | None,
                   model: str) -> AsyncIterator[dict]:
    if req.resume and (not req.persist or not _SESSION.fullmatch(req.resume)):
        raise AgentError("dsh", "原生会话编号无效，已停止续聊。")
    async with aclosing(run.lines()) as lines:
        wire = _Wire(run, lines, allowed)
        try:
            hello = await wire.request("initialize")
            caps = hello.get("agentCapabilities", {})
            session = caps.get("sessionCapabilities", {})
            if (hello.get("protocolVersion") != 1 or hello.get("agentInfo", {}).get("name") != "deepseek-harness-acp"
                    or not {"resume", "close"} <= session.keys()
                    or (servers and not caps.get("mcpCapabilities", {}).get("http"))):
                raise _failure("", "initialize")
            if req.resume:
                state = await wire.request("session/resume", sessionId=req.resume, cwd=cwd, mcpServers=servers)
                wire.sid = req.resume
            else:
                state = await wire.request("session/new", cwd=cwd, mcpServers=servers)
                wire.sid = state["sessionId"]
            if not _SESSION.fullmatch(wire.sid) or state.get("sessionId", wire.sid) != wire.sid:
                raise ValueError
            for key, choice in (("model", model), ("reasoning_effort", req.reasoning_effort)):
                value = _option(state.get("configOptions", []), key, choice, not req.resume)
                if value is not None:
                    state = await wire.request("session/set_config_option", sessionId=wire.sid, configId=key, value=value)
                    if not any(o["id"] == key and o["currentValue"] == value for o in state["configOptions"]):
                        raise ValueError
            if req.persist:
                yield {"kind": "session", "id": wire.sid}
            prompt = [{"type": "text", "text": req.message}]
            async for event in wire.call("session/prompt", sessionId=wire.sid, prompt=prompt):
                yield event
            stop = wire.result.get("stopReason")
            await wire.request("session/close", sessionId=wire.sid)
            run.close_stdin()
            async for extra in lines:
                if extra.strip():
                    raise ValueError
            text = "".join(wire.text)
            if run.returncode != 0 or wire.active or stop != "end_turn" or not text.strip():
                raise _failure(run.stderr, "session/prompt")
            yield {"kind": "done", "text": text}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise AgentError("dsh", _UNCERTAIN, kind="unconfirmed") from None
