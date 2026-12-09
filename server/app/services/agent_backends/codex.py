"""Codex 适配器：``codex exec --json``。

实测（2026-12-09，codex-cli 0.142.5）：
- 事件：``thread.started`` → ``turn.started`` → ``item.completed``（item.type=agent_message 带 text）
  → ``turn.completed``；失败是 ``error`` / ``turn.failed``（登录过期时就是这么报的）。
- 提示词用 ``-`` 从 stdin 读（命令行参数有长度上限）。
- 看图：``-i 文件``，所以先把 data URI 落成临时文件。
- 带工具任务：用 ``-c`` 临时把 ``mcp_servers`` 整张表换成只有 ops 共享层一个，令牌走
  ``bearer_token_env_var`` 指向的环境变量 —— 不出现在命令行里（ps 看得见命令行）。
- Codex 没有「系统提示」参数，系统要求拼在提示词前面。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from . import catalog, locate, media
from .cli_stream import CliRun, build_env
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
)

logger = logging.getLogger("ivyea.services.agent_backends.codex")

_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=False,
                     questions=False, rewind=False, inject=False, native_skills=False)
_ALLOW_ENV = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_HOME", "CODEX_API_KEY", "AZURE_OPENAI_API_KEY")
_TOKEN_ENV = "IVYEA_OPS_MCP_TOKEN"
SHARED_SERVER = "ivyea-ops"


def codex_account() -> dict:
    """只看有没有凭据和是哪种，不取值。"""
    if (os.environ.get("OPENAI_API_KEY") or "").strip():
        return {"ok": True, "account": "API Key"}
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        d = json.loads((home / "auth.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "account": ""}
    if isinstance(d.get("tokens"), dict) and d["tokens"].get("access_token"):
        return {"ok": True, "account": "ChatGPT 账号"}
    if d.get("OPENAI_API_KEY"):
        return {"ok": True, "account": "API Key"}
    return {"ok": False, "account": ""}


def _model() -> str:
    from .settings import agent_model
    return agent_model("codex")


def _with_system(system: str, prompt: str) -> str:
    return f"【要求】\n{system}\n\n【任务】\n{prompt}" if system else prompt


class _Events:
    def __init__(self) -> None:
        self.messages: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.error = ""
        self.thread_id = ""
        self.completed = False

    def feed(self, line: str) -> Optional[str]:
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        et = ev.get("type")
        if et == "thread.started":
            self.thread_id = str(ev.get("thread_id") or "")
        elif et == "item.completed":
            item = ev.get("item") or {}
            kind = item.get("type") or item.get("item_type")
            if kind in ("agent_message", "assistant_message"):
                text = str(item.get("text") or "")
                if text.strip():
                    self.messages.append(text)
                    return text
            elif kind == "mcp_tool_call":
                self.events.append({"type": "tool_use", "name": f"{item.get('server')}.{item.get('tool')}",
                                    "input": item.get("arguments") or {}})
                self.events.append({"type": "tool_result", "is_error": item.get("status") == "failed",
                                    "content": str(item.get("result") or item.get("error") or "")[:2000]})
            elif kind == "command_execution":
                self.events.append({"type": "tool_use", "name": "shell", "input": {"command": item.get("command")}})
        elif et == "turn.completed":
            self.completed = True
        elif et in ("error", "turn.failed"):
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            self.error = str(ev.get("message") or err.get("message") or "未知错误")
        return None

    def raise_if_failed(self, run: CliRun) -> None:
        if self.error:
            low = self.error.lower()
            kind = "unavailable" if any(k in low for k in ("sign in", "log in", "login", "token", "api key")) else "failed"
            hint = "（在服务器终端运行 codex login 重新登录）" if kind == "unavailable" else ""
            raise AgentError("codex", f"Codex 出错：{self.error[:400]}{hint}", kind=kind)
        if not self.messages and run.returncode not in (0, None):
            raise AgentError("codex", f"Codex 退出码 {run.returncode}：{run.stderr.strip()[-400:]}")


class CodexBackend:
    id = "codex"
    label = catalog.label("codex")

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find("codex") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "npm install -g @openai/codex"
            return det
        det.version = locate.version(path)
        det.model = _model()
        acct = codex_account()
        # 凭据文件在 ≠ 登录有效（refresh token 会过期），这里只能判「肯定没登录」
        det.logged_in = True if acct["ok"] else False
        det.account = acct["account"]
        if not acct["ok"]:
            det.problem, det.fix = "装好了，还没登录", "在服务器终端运行 codex login"
        det.ready = not det.problem
        return det

    def _binary(self) -> str:
        binary = locate.find("codex")
        if not binary:
            raise AgentError("codex", "本机没装 Codex", kind="unavailable")
        return binary

    def _argv(self, binary: str, *, sandbox: str, extra: list[str], cwd: str) -> list[str]:
        argv = [binary, "exec", "--json", "--skip-git-repo-check", "--color", "never", "-s", sandbox, "-C", cwd]
        model = _model()
        if model:
            argv += ["-m", model]
        return [*argv, *extra, "-"]

    async def _run(self, argv: list[str], prompt: str, cwd: str, timeout: float,
                   env_extra: Optional[dict] = None) -> tuple[_Events, CliRun]:
        binary = argv[0]
        run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=_ALLOW_ENV, extra=env_extra),
                     cwd=cwd, stdin_data=prompt.encode("utf-8"), timeout=timeout)
        ev = _Events()
        async for line in run.lines():
            ev.feed(line)
        ev.raise_if_failed(run)
        return ev, run

    # ── 四种活 ─────────────────────────────────────────────────────────────
    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        from .context import with_knowledge
        binary = self._binary()
        prompt = _with_system(req.system or "你是文本生成引擎，直接输出成品，不要运行命令、不要改文件。",
                              await with_knowledge(req))
        with tempfile.TemporaryDirectory(prefix="ivyea-codex-") as cwd:
            # 纯生成不需要用户配的那些 MCP：清空，省掉每次起进程时挨个去连
            argv = self._argv(binary, sandbox="read-only", extra=["-c", "mcp_servers={}"], cwd=cwd)
            run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=_ALLOW_ENV), cwd=cwd,
                         stdin_data=prompt.encode("utf-8"), timeout=req.timeout)
            ev = _Events()
            async for line in run.lines():
                text = ev.feed(line)
                if text:
                    # 一条 agent_message 是一整段：多段之间补个空行
                    yield text if len(ev.messages) == 1 else "\n\n" + text
            ev.raise_if_failed(run)

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        binary = self._binary()
        with tempfile.TemporaryDirectory(prefix="ivyea-codex-") as cwd:
            paths = media.write_all(req.images, cwd)
            if not paths:
                raise AgentError("codex", "没有可识别的图片（只收 data:image/...;base64 格式）")
            extra = ["-c", "mcp_servers={}"]
            for p in paths:
                extra += ["-i", p]
            if observed is not None:
                observed.update({"tier": 1, "by": self.label})
            prompt = _with_system("你在为亚马逊运营工作台看图。只描述图里真实看到的东西，看不清就说看不清。不要运行命令。",
                                  req.prompt)
            ev, _run = await self._run(self._argv(binary, sandbox="read-only", extra=extra, cwd=cwd),
                                       prompt, cwd, req.timeout)
            text = "\n\n".join(ev.messages).strip()
            if text:
                yield text

    async def run_task(self, req: TaskRequest) -> TaskResult:
        from app.services.shared_layer.endpoint import local_url, token_for
        binary = self._binary()
        token = token_for(self.id, self.label)
        servers = f'mcp_servers={{{SHARED_SERVER}={{url="{local_url()}",bearer_token_env_var="{_TOKEN_ENV}"}}}}'
        own = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-codex-task-")
        cwd = req.cwd or own.name  # type: ignore[union-attr]
        try:
            argv = self._argv(binary, sandbox="workspace-write" if req.write else "read-only",
                              extra=["-c", servers], cwd=cwd)
            from app.services.shared_layer.guide import for_external
            ev, _run = await self._run(argv, _with_system(for_external(req.system), req.prompt), cwd, req.timeout,
                                       env_extra={_TOKEN_ENV: token})
        finally:
            if own is not None:
                own.cleanup()
        text = max(ev.messages or [""], key=len).strip()
        return TaskResult(text=text, session_id=ev.thread_id, events=ev.events)
