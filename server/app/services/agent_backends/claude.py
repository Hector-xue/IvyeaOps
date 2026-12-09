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

import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from . import catalog, locate
from .cli_stream import CliRun, build_env
from .media import DATA_URI, MAX_IMAGES
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
)

logger = logging.getLogger("ivyea.services.agent_backends.claude")

_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=True,
                     questions=True, rewind=False, inject=True, native_skills=True)
#: claude 要用的凭据变量（child_env 默认会剥掉所有像凭据的名字）
_ALLOW_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
              "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK",
              "CLAUDE_CODE_USE_VERTEX", "AWS_PROFILE", "AWS_REGION", "AWS_ACCESS_KEY_ID",
              "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "ANTHROPIC_VERTEX_PROJECT_ID")

_TOOL_RESULT_KEEP = 2000
SHARED_SERVER = "ivyea-ops"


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


def _image_blocks(images: list[str]) -> list[dict]:
    blocks = []
    for uri in images[:MAX_IMAGES]:
        m = DATA_URI.match(str(uri or ""))
        if m:
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": m.group(1),
                                                        "data": m.group(2)}})
    return blocks


class _StreamJson:
    """claude stream-json 的增量解析：文字增量、整块文字、工具事件、最终结果。"""

    def __init__(self) -> None:
        self.deltas = False
        self.blocks: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.result: Optional[dict] = None
        self.session_id = ""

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
                                        "input": block.get("input") or {}})
        elif et == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    content = block.get("content")
                    if isinstance(content, list):
                        content = "".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
                    self.events.append({"type": "tool_result", "is_error": bool(block.get("is_error")),
                                        "content": str(content or "")[:_TOOL_RESULT_KEEP]})
        elif et == "result":
            self.result = ev
        return None

    def raise_if_failed(self, run: CliRun) -> None:
        res = self.result
        if res is None:
            tail = run.stderr.strip()[-400:]
            raise AgentError("claude", f"Claude Code 没给出结果（退出码 {run.returncode}）"
                                       + (f"：{tail}" if tail else ""))
        if res.get("is_error") or res.get("subtype") not in (None, "success"):
            detail = str(res.get("result") or res.get("subtype") or "未知错误")[:400]
            kind = "unavailable" if re.search(r"login|api key|auth|credit|quota", detail, re.I) else "failed"
            raise AgentError("claude", f"Claude Code 出错：{detail}", kind=kind)


class ClaudeBackend:
    id = "claude"
    label = catalog.label("claude")

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find("claude") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "npm install -g @anthropic-ai/claude-code"
            return det
        det.version = locate.version(path)
        det.model = _model()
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
    def _base(self, binary: str) -> list[str]:
        argv = [binary, "-p", "--output-format", "stream-json", "--verbose"]
        model = _model()
        if model:
            argv += ["--model", model]
        return argv

    def _bare(self, binary: str, system: str) -> list[str]:
        """不带工具、不带 MCP、不落会话：纯生成。"""
        return [*self._base(binary), "--include-partial-messages", "--tools", "",
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--no-session-persistence", "--system-prompt", system or "你是文本生成引擎，直接输出成品。"]

    def _env(self, binary: str, extra: Optional[dict] = None) -> dict:
        # 以 root 跑 bypassPermissions 时 claude 要求 IS_SANDBOX=1
        return build_env(binary, allow=_ALLOW_ENV, extra={"IS_SANDBOX": "1", **(extra or {})})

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
            run = CliRun(self.id, self.label, self._bare(binary, req.system), env=self._env(binary),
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

    async def run_task(self, req: TaskRequest) -> TaskResult:
        from app.services.shared_layer.endpoint import local_url, token_for
        binary = self._binary()
        token = token_for(self.id, self.label)
        mcp = {"mcpServers": {SHARED_SERVER: {"type": "http", "url": local_url(),
                                              "headers": {"Authorization": f"Bearer {token}"}}}}
        argv = [*self._base(binary), "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
                "--allowedTools", f"mcp__{SHARED_SERVER}"]
        if req.write:
            argv += ["--permission-mode", "bypassPermissions"]
        else:
            # 只开 ops 共享层这一组工具：取数、查知识库、读技能，碰不到本机文件和命令
            argv += ["--tools", "", "--permission-mode", "dontAsk", "--no-session-persistence"]
        from app.services.shared_layer.guide import for_external
        argv += ["--append-system-prompt", for_external(req.system)]
        own_dir = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-claude-task-")
        cwd = req.cwd or own_dir.name  # type: ignore[union-attr]
        try:
            run = CliRun(self.id, self.label, argv, env=self._env(binary), cwd=cwd,
                         stdin_data=req.prompt.encode("utf-8"), timeout=req.timeout)
            parser = _StreamJson()
            async for line in run.lines():
                parser.feed(line)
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

