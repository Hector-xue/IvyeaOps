"""Claude Code 适配器：``claude -p`` + stream-json。

实测（2026-12-09，Claude Code 2.1.337）：
- 纯文本：``--tools ""`` + ``--strict-mcp-config --mcp-config '{"mcpServers":{}}'`` +
  ``--system-prompt`` + ``--no-session-persistence``。不关工具时一次两个字的回答要 0.11 美元
  （默认系统提示和工具清单就两万多 token），关掉后 0.005 美元。
- 看图：``--input-format stream-json``，stdin 一行 user 消息，content 里放 base64 图片块。
- 带工具任务：``--mcp-config`` 只挂 ops 共享层，``--allowedTools mcp__ivyea-ops`` 放行这一个
  服务的全部工具，``--permission-mode dontAsk``（没放行的一律拒，不会卡在等审批上）。
- 提示词走 stdin 不走命令行参数：Linux 单个参数上限 128KB、Windows 整条命令行 32KB，
  带数据的报告提示词常常超。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from . import catalog, claude_control, limits, locate, ops_port, skill_mount, steps, tuning
from .cli_stream import CliRun, build_env, check, run_sync
from .media import DATA_URI, MAX_IMAGES
from .protocol import (
    AgentError,
    Capabilities,
    ChatRequest,
    Detection,
    SharedServer,
    SkillMount,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
    report_progress,
)

logger = logging.getLogger("ivyea.services.agent_backends.claude")

# 只声明 ops 里**真的接通了**的：续聊（--resume）、逐步审批 / 提问卡（stdin 控制协议）、
# 跑着时插话都接上了（claude_control）。按轮回退没有：Claude 不记文件快照。
_CAPS = Capabilities(isolated_text=True, scoped_mcp=True, text=True, vision=True, tools=True, sessions=True, permissions=True,
                     questions=True, rewind=False, inject=True, native_skills=True)
#: claude 要用的凭据变量（child_env 默认会剥掉所有像凭据的名字）
_ALLOW_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
              "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK",
              "CLAUDE_CODE_USE_VERTEX", "AWS_PROFILE", "AWS_REGION", "AWS_ACCESS_KEY_ID",
              "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "ANTHROPIC_VERTEX_PROJECT_ID")

_TOOL_RESULT_KEEP = 2000
#: 任务台只读档追加的说明
READONLY_NOTE = ("\n\n这一轮是只读模式：你只能用 ivyea-ops 的工具（取数、知识库、技能），没有读写文件、"
                 "执行命令的工具。用户要你改文件或跑命令时，不要写出工具调用的样子，直接告诉用户："
                 "需要在任务台把权限切到「完全放行」再发一次。")


def claude_credentials() -> dict:
    """按 Claude Code 自己的优先级看有没有凭据（只看有没有，不取值）。"""
    if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        return {"authenticated": True, "email": "API Key Auth", "method": "api_key"}
    try:
        settings = json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8"))
        env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
        if (env.get("ANTHROPIC_API_KEY") or "").strip():
            return {"authenticated": True, "email": "API Key Auth", "method": "api_key"}
        if (env.get("ANTHROPIC_AUTH_TOKEN") or "").strip():
            return {"authenticated": True, "email": "Configured via settings.json", "method": "api_key"}
    except (OSError, ValueError):
        logger.debug("读 ~/.claude/settings.json 失败（旁路）", exc_info=True)
    try:
        creds = json.loads((Path.home() / ".claude" / ".credentials.json").read_text(encoding="utf-8"))
        oauth = creds.get("claudeAiOauth") if isinstance(creds.get("claudeAiOauth"), dict) else {}
        token = (oauth.get("accessToken") or "").strip()
        if token:
            expires_at = oauth.get("expiresAt")
            email = creds.get("email") or creds.get("user")
            # 有 refreshToken 时过期了 CLI 会自己续，不能据此判「没登录」
            if (not isinstance(expires_at, (int, float)) or time.time() * 1000 < expires_at
                    or (oauth.get("refreshToken") or "").strip()):
                return {"authenticated": True, "email": email, "method": "credentials_file"}
            return {"authenticated": False, "email": None, "method": None,
                    "error": "Claude login has expired. Run claude /login again."}
    except FileNotFoundError:
        logger.debug("没有 ~/.claude/.credentials.json（旁路）")
    except ValueError:
        return {"authenticated": False, "email": None, "method": None,
                "error": "Claude credentials are unreadable. Run claude /login again."}
    except OSError:
        logger.debug("读 ~/.claude/.credentials.json 失败（旁路）", exc_info=True)
    return {"authenticated": False, "email": None, "method": None,
            "error": "Claude CLI is not authenticated. Run claude /login or configure ANTHROPIC_API_KEY."}


def _model() -> str:
    from .settings import agent_model
    return agent_model("claude")


def own_default_model() -> str:
    """它自己默认用哪个模型（``settings.json`` 的 ``model``，如 opus）；读不到返回空。只用于显示。"""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    path = (Path(base) if base else Path.home() / ".claude") / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("model") or "").strip() if isinstance(data, dict) else ""


def _config_dir() -> Path:
    """Claude Code 的配置根（``CLAUDE_CONFIG_DIR`` 优先，否则家目录）。"""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home())


def _skills_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "skills"


def _mcp_args(server: Optional[SharedServer]) -> list[str]:
    """只挂 ops 共享层这一个 MCP（没有共享层可挂时一个都不挂）。"""
    servers = {} if server is None else {server.name: {
        "type": "http", "url": server.url, "headers": {"Authorization": f"Bearer {server.token}"}}}
    return ["--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": servers})]


def _shared_tools(server: Optional[SharedServer]) -> str:
    """``--allowedTools`` 里放行共享层整组工具的写法；没共享层时放行一个不存在的名字（= 什么都不放行）。"""
    return f"mcp__{server.name}" if server is not None else "mcp__none"


def _image_blocks(images: list[str]) -> list[dict]:
    blocks = []
    for uri in images[:MAX_IMAGES]:
        m = DATA_URI.match(str(uri or ""))
        if m:
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": m.group(1),
                                                        "data": m.group(2)}})
    return blocks


def _receipt_text(content: Any) -> str:
    """大表不进步骤，但保留完整回执状态和是否收到了结果，供本轮任务号核对。"""
    if isinstance(content, list):
        content = "".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    text = str(content or "")
    if len(text) <= _TOOL_RESULT_KEEP:
        return text
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if not isinstance(body, dict) or "ok" not in body:
        return text[:_TOOL_RESULT_KEEP]
    summary = {k: body[k] for k in ("ok", "isError", "state", "error", "pending", "task_id") if k in body}
    if "tool" in body:
        summary["tool"] = True
    if "result" in body:
        summary["result"] = None
    brief = json.dumps(summary)
    return brief if len(brief) <= _TOOL_RESULT_KEEP else '{"isError":true,"state":"unknown"}'


class _StreamJson:
    """claude stream-json 的增量解析：文字增量、整块文字、工具事件、最终结果。"""

    def __init__(self) -> None:
        self.deltas = False
        self.blocks: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.result: Optional[dict] = None
        self.session_id = ""
        #: 那一家说额度见底了（rate_limit_event 的 status=rejected）：几点重置；没撞上是 None
        self.limited = False
        self.resets_at: Optional[float] = None

    def feed(self, line: str) -> Optional[str]:
        """喂一行，返回这一行带来的新文字（增量）；没有返回 None。"""
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        et = ev.get("type")
        if et == "system" and ev.get("subtype") == "init":
            self.session_id = str(ev.get("session_id") or "")
        elif et == "stream_event":
            inner = ev.get("event") or {}
            delta = inner.get("delta") or {}
            if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                text = str(delta.get("text") or "")
                if text:
                    self.deltas = True
                    return text
        elif et == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and (block.get("text") or "").strip():
                    self.blocks.append(block["text"])
                elif block.get("type") == "tool_use":
                    self.events.append({"type": "tool_use", "name": block.get("name") or "",
                                        "input": block.get("input") or {}, "id": str(block.get("id") or "")})
        elif et == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self.events.append({"type": "tool_result", "is_error": bool(block.get("is_error")),
                                        "content": _receipt_text(block.get("content")),
                                        "tool_use_id": str(block.get("tool_use_id") or "")})
        elif et == "rate_limit_event":
            info = ev.get("rate_limit_info") or {}
            if isinstance(info, dict) and info.get("status") == "rejected":
                self.limited = True
                at = info.get("resetsAt")
                self.resets_at = float(at) if isinstance(at, (int, float)) and at > 0 else self.resets_at
        elif et == "result":
            self.result = ev
        return None

    def raise_if_failed(self, run: CliRun) -> None:
        res = self.result
        failed = res is None or res.get("is_error") or res.get("subtype") not in (None, "success")
        if failed:
            if any(e.get("type") == "tool_use" for e in self.events):
                raise AgentError("claude", "本轮已调用工具，结果未确认，请核对回执后再决定是否重试", kind="unconfirmed")
            detail = str((res or {}).get("result") or run.stderr.strip()[-400:] or "")
            if self.limited or limits.looks_like_limit(detail):
                raise limits.limit_error("claude", "Claude Code", "" if self.limited else detail[:200],
                                         resets_at=self.resets_at)
        if not failed and run.returncode not in (0, None):
            raise AgentError("claude", f"Claude Code 回执与退出码 {run.returncode} 不一致，请先核对任务记录",
                             kind="unconfirmed")
        if res is None:
            tail = run.stderr.strip()[-400:]
            raise AgentError("claude", f"Claude Code 没给出结果（退出码 {run.returncode}）"
                                       + (f"：{tail}" if tail else ""))
        if res.get("is_error") or res.get("subtype") not in (None, "success"):
            detail = str(res.get("result") or res.get("subtype") or "未知错误")[:400]
            kind = "unavailable" if re.search(r"login|api key|auth|credit|quota", detail, re.I) else "failed"
            raise AgentError("claude", f"Claude Code 出错：{detail}", kind=kind)


def chat_events(ev: dict) -> list[dict[str, Any]]:
    """claude stream-json 的一个事件 → 任务台通用事件（protocol.ChatEvent）。纯函数，可单测。"""
    et = ev.get("type")
    if et == "system" and ev.get("subtype") == "init" and ev.get("session_id"):
        return [{"kind": "session", "id": str(ev["session_id"])}]
    if et == "stream_event":
        inner = ev.get("event") or {}
        delta = inner.get("delta") or {}
        if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
            return [{"kind": "text", "text": str(delta["text"])}]
        return []
    out: list[dict[str, Any]] = []
    if et == "assistant":
        for block in (ev.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                out.append({"kind": "tool_start", "id": str(block.get("id") or ""),
                            "name": str(block.get("name") or ""), "input": block.get("input") or {}})
    elif et == "user":
        for block in (ev.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                out.append({"kind": "tool_end", "id": str(block.get("tool_use_id") or ""),
                            "ok": not block.get("is_error"), "content": _receipt_text(block.get("content"))})
    return out


class ClaudeBackend:
    id = "claude"
    label = catalog.label("claude")

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        current = _model() or own_default_model()
        levels = tuning.cli_levels(self.id, "--effort", (*tuning.BASIC, "xhigh", "max"))
        return tuning.Options(() if "haiku" in current.lower() else levels, current)

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find("claude") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "npm install -g @anthropic-ai/claude-code"
            return det
        det.version = locate.version(path)
        det.model = _model() or own_default_model()
        c = claude_credentials()
        det.logged_in = bool(c.get("authenticated"))
        if det.logged_in:
            det.account = "API Key" if c.get("method") == "api_key" else str(c.get("email") or "Claude 账号")
        else:
            expired = "expired" in str(c.get("error") or "")
            det.problem = "登录已过期" if expired else "装好了，还没登录"
            det.fix = "在服务器终端运行 claude，然后输入 /login"
        det.ready = not det.problem
        return det

    # ── 参数 ───────────────────────────────────────────────────────────────
    def _base(self, binary: str, req: Optional[ChatRequest | TextRequest | TaskRequest] = None) -> list[str]:
        argv = [binary, "-p", "--output-format", "stream-json", "--verbose"]
        model = (req.model if req else "") or _model()
        if req:
            argv += tuning.effort_args(req)
        if model:
            argv += ["--model", model]
        return argv

    def _bare(self, binary: str, system: str, req: Optional[TextRequest] = None) -> list[str]:
        """不带工具、不带 MCP、不落会话：纯生成。"""
        return [*self._base(binary, req), "--include-partial-messages", "--tools", "",
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--no-session-persistence", "--system-prompt", system or "你是文本生成引擎，直接输出成品。"]

    def _env(self, binary: str, extra: Optional[dict] = None) -> dict:
        # 以 root 跑 bypassPermissions 时 claude 要求 IS_SANDBOX=1
        # IVYEA_OPS_TASK：告诉用户装的「终端撞上限自动续」钩子这一轮由 ops 自己管（limits.py），别重复处理
        return build_env(binary, allow=_ALLOW_ENV, extra={"IS_SANDBOX": "1", "IVYEA_OPS_TASK": "1", **(extra or {})})

    def _binary(self) -> str:
        binary = locate.find("claude")
        if not binary:
            raise AgentError("claude", "本机没装 Claude Code", kind="unavailable")
        return binary

    # ── 四种活 ─────────────────────────────────────────────────────────────
    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        from .context import with_knowledge
        binary = self._binary()
        prompt = await with_knowledge(req)
        with tempfile.TemporaryDirectory(prefix="ivyea-claude-") as cwd:
            run = CliRun(self.id, self.label, self._bare(binary, req.system, req), env=self._env(binary),
                         cwd=cwd, stdin_data=prompt.encode("utf-8"), timeout=req.timeout)
            parser = _StreamJson()
            async for line in run.lines():
                text = parser.feed(line)
                if text:
                    yield text
            parser.raise_if_failed(run)
            if not parser.deltas:
                final = str((parser.result or {}).get("result") or "\n".join(parser.blocks))
                if final:
                    yield final

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        binary = self._binary()
        blocks = _image_blocks(req.images)
        if not blocks:
            raise AgentError("claude", "没有可识别的图片（只收 data:image/...;base64 格式）")
        message = {"type": "user", "message": {"role": "user",
                                               "content": [*blocks, {"type": "text", "text": req.prompt}]}}
        argv = [*self._bare(binary, "你在为亚马逊运营工作台看图。只描述图里真实看到的东西，看不清就说看不清。"),
                "--input-format", "stream-json"]
        if observed is not None:
            observed.update({"tier": 1, "by": self.label})
        with tempfile.TemporaryDirectory(prefix="ivyea-claude-") as cwd:
            run = CliRun(self.id, self.label, argv, env=self._env(binary), cwd=cwd,
                         stdin_data=(json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"),
                         timeout=req.timeout)
            parser = _StreamJson()
            async for line in run.lines():
                text = parser.feed(line)
                if text:
                    yield text
            parser.raise_if_failed(run)
            if not parser.deltas:
                final = str((parser.result or {}).get("result") or "\n".join(parser.blocks))
                if final:
                    yield final

    @staticmethod
    def chat_mode_args(req: ChatRequest, shared: str = "mcp__ivyea-ops") -> tuple[list[str], bool]:
        """任务台三档 → (权限参数, 要不要走 stdin 控制协议)。纯函数，可单测。

        - 只读：只开共享层（取数/知识库/技能），碰不到本机文件；开了提问卡就额外留
          AskUserQuestion（它不是写操作，是停下来问人）。
        - 审批放行（write + ask）：工具全开，但改文件、跑命令前都发 can_use_tool 等人批。
        - 完全放行（write，无 ask）：bypassPermissions，直接做。
        """
        asks = req.ask is not None
        questions = asks and req.questions
        if not req.write:
            if questions:
                return (["--tools", claude_control.QUESTION_TOOL, "--allowedTools", shared,
                         "--permission-mode", "default", "--permission-prompt-tool", "stdio"], True)
            return ["--tools", "", "--allowedTools", shared, "--permission-mode", "dontAsk"], False
        no_q = [] if questions else ["--disallowedTools", claude_control.QUESTION_TOOL]
        if asks and req.approve_writes:
            return (["--allowedTools", shared, "--permission-mode", "default",
                     "--permission-prompt-tool", "stdio", *no_q], True)
        if questions:
            # 完全放行但开了提问卡：写操作不问，只为 AskUserQuestion 开控制协议
            return ["--permission-mode", "bypassPermissions", "--permission-prompt-tool", "stdio"], True
        return ["--permission-mode", "bypassPermissions", *no_q], False

    async def chat(self, req: ChatRequest) -> AsyncIterator[dict[str, Any]]:
        """任务台一轮：流式出字、工具事件、逐步审批 / 提问卡、跑着时插话、原生续聊（--resume，同一个 cwd）。

        stdin 全程开着（``--input-format stream-json``）：控制协议的回复、插话都从这里写进去；
        第一个 ``result`` 到了就关（插话会并进当前这一轮，不会另起一轮 —— 实测，见 claude_control）。
        """
        binary = self._binary()
        server = ops_port.shared_server(self.id, self.label)
        mode_args, controlled = self.chat_mode_args(req, _shared_tools(server))
        argv = [*self._base(binary, req), "--input-format", "stream-json", "--include-partial-messages",
                *_mcp_args(server), *mode_args]
        if req.resume:
            argv += ["--resume", req.resume]
        system = ops_port.guide(req.system, skill=req.skill)
        if not req.write:
            # 不说清楚的话，模型会在正文里「演」一段工具调用的文本（实测），界面上就是一坨假代码
            system += READONLY_NOTE
        argv += ["--append-system-prompt", system]
        first = (claude_control.initialize() if controlled else b"") + claude_control.user_message(req.message)
        run = CliRun(self.id, self.label, argv, env=self._env(binary), cwd=req.cwd or None,
                     stdin_data=first, timeout=req.timeout, keep_stdin=True)
        closed = asyncio.Event()

        async def pump_inbox() -> None:
            """插话：这一轮还开着就写进去，否则告诉调用方没接上（它会排到下一轮）。"""
            assert req.inbox is not None
            while True:
                text, ack = await req.inbox.get()
                ok = (not closed.is_set()) and await run.send(claude_control.user_message(text))
                ack(bool(ok))

        pump = asyncio.create_task(pump_inbox()) if req.inbox is not None else None
        parser = _StreamJson()          # 收尾判定（成没成、终稿、花费）沿用同一份解析
        try:
            async for line in run.lines():
                parser.feed(line)
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if ev.get("type") == "control_request":
                    await run.send(await self._answer_control(ev, req))
                    continue
                if ev.get("type") == "result":
                    closed.set()
                    run.close_stdin()
                for out in chat_events(ev):
                    yield out
        finally:
            closed.set()
            if pump is not None:
                pump.cancel()
                while req.inbox is not None and not req.inbox.empty():
                    _, ack = req.inbox.get_nowait()
                    ack(False)
        parser.raise_if_failed(run)
        res = parser.result or {}
        cost = res.get("total_cost_usd")
        yield {"kind": "done", "text": str(res.get("result") or "\n\n".join(parser.blocks)).strip(),
               "cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
               "usage": res.get("usage") if isinstance(res.get("usage"), dict) else None}

    @staticmethod
    async def _answer_control(ev: dict, req: ChatRequest) -> bytes:
        """一条控制请求 → 要写回 stdin 的回复。问人走 req.ask；没人可问就拒（方向安全）。"""
        ask = claude_control.parse_can_use_tool(ev)
        if ask is None:
            return claude_control.unsupported(ev)
        if ask["kind"] == "permission" and req.write and not req.approve_writes:
            return claude_control.allow(ask)            # 完全放行档：不问
        if req.ask is None or (ask["kind"] == "permission" and not req.write):
            return claude_control.deny(ask, "这一档不允许这一步")
        decision = await req.ask({"kind": ask["kind"], "id": ask["id"], "tool": ask["tool"],
                                  "input": ask["input"], "title": ask["title"]})
        if ask["kind"] == "question":
            return claude_control.answer(ask, dict(decision.get("answers") or {}))
        if decision.get("allow"):
            return claude_control.allow(ask)
        return claude_control.deny(ask, str(decision.get("message") or "用户拒绝了这一步"))

    async def run_task(self, req: TaskRequest) -> TaskResult:
        binary = self._binary()
        server = ops_port.shared_server(self.id, self.label)
        argv = [*self._base(binary, req), *_mcp_args(server), "--allowedTools", _shared_tools(server)]
        if req.on_progress is not None:
            argv.append("--include-partial-messages")     # 有人看进度才要逐字增量
        if req.write:
            argv += ["--permission-mode", "bypassPermissions"]
            if not req.persist:
                argv.append("--no-session-persistence")
        else:
            # 只开 ops 共享层这一组工具：取数、查知识库、读技能，碰不到本机文件和命令
            argv += ["--tools", "", "--permission-mode", "dontAsk", "--no-session-persistence"]
        argv += ["--append-system-prompt", ops_port.guide(req.system, skill=req.skill)]
        own_dir = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-claude-task-")
        cwd = req.cwd or own_dir.name  # type: ignore[union-attr]
        try:
            run = CliRun(self.id, self.label, argv, env=self._env(binary), cwd=cwd,
                         stdin_data=req.prompt.encode("utf-8"), timeout=req.timeout)
            parser = _StreamJson()
            async for line in run.lines():
                seen = len(parser.events)
                report_progress(req.on_progress, "text", parser.feed(line) or "")
                steps.relay(req.on_progress, parser.events[seen:], cwd=cwd)
            parser.raise_if_failed(run)
        finally:
            if own_dir is not None:
                own_dir.cleanup()
        res = parser.result or {}
        # 多轮任务里最后一条常是「报告已输出完毕」的收尾句，正文在更早一轮：取最长的那段
        text = max([str(res.get("result") or ""), *parser.blocks], key=len).strip()
        cost = res.get("total_cost_usd")
        return TaskResult(text=text, session_id=parser.session_id or str(res.get("session_id") or ""),
                          cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
                          events=parser.events)

    # ── 共享层写进它自己的配置（SharedConfigurable）────────────────────────
    def shared_status(self, server: SharedServer) -> dict:
        """读 ``~/.claude.json`` 判断（不起进程）。"""
        try:
            data = json.loads((_config_dir() / ".claude.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"connected": False}
        srv = ((data.get("mcpServers") or {}).get(server.name)) if isinstance(data, dict) else None
        if not isinstance(srv, dict):
            return {"connected": False}
        auth = str((srv.get("headers") or {}).get("Authorization") or "")
        return {"connected": srv.get("url") == server.url and auth.startswith("Bearer "),
                "stale": srv.get("url") != server.url}

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]:
        return bool(self.shared_status(server).get("connected"))

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict:
        binary = locate.find(self.id) or ""
        run_sync(self.id, self.label, binary, ["mcp", "remove", server.name, "-s", "user"], allow=_ALLOW_ENV)
        check(run_sync(self.id, self.label, binary,
                       ["mcp", "add", "-s", "user", "--transport", "http", server.name, server.url,
                        "--header", f"Authorization: Bearer {server.token}"], allow=_ALLOW_ENV),
              self.id, "claude mcp add ")
        # 原生技能目录：Skill 中心的技能挂进 ~/.claude/skills，用户自己开的会话里也能直接用
        return {**self.shared_status(server), "skills": skill_mount.mount(_skills_dir(), skills)}

    def shared_disconnect(self, name: str) -> None:
        binary = locate.find(self.id) or ""
        run_sync(self.id, self.label, binary, ["mcp", "remove", name, "-s", "user"], allow=_ALLOW_ENV)
        skill_mount.unmount(_skills_dir())
