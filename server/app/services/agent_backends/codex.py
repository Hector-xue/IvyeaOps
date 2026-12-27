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
import re
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from . import catalog, limits, locate, media, ops_port, steps, tuning
from .cli_stream import CliRun, build_env, run_sync
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    ProgressFn,
    SharedServer,
    SkillMount,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
    report_progress,
)

logger = logging.getLogger("ivyea.services.agent_backends.codex")

_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=False, image_generation=True,
                     questions=False, rewind=False, inject=False, native_skills=False)
_ALLOW_ENV = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_HOME", "CODEX_API_KEY", "AZURE_OPENAI_API_KEY")
_TOKEN_ENV = "IVYEA_OPS_MCP_TOKEN"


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


def own_default_model() -> str:
    return str(_config().get("model") or "").strip()


def _config() -> dict:
    """它自己默认用哪个模型（``config.toml`` 顶层的 ``model``）；读不到返回空。"""
    try:
        import tomllib                                     # 3.11+
    except ModuleNotFoundError:
        try:
            import tomli as tomllib                        # type: ignore[no-redef]
        except ModuleNotFoundError:
            return {}
    try:
        data = tomllib.loads(_config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):   # tomllib.TOMLDecodeError 是 ValueError
        return {}
    return data


def _with_system(system: str, prompt: str) -> str:
    return f"【要求】\n{system}\n\n【任务】\n{prompt}" if system else prompt


def _config_file() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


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
                iid = str(item.get("id") or "")
                self.events.append({"type": "tool_use", "name": f"{item.get('server')}.{item.get('tool')}",
                                    "input": item.get("arguments") or {}, "id": iid})
                self.events.append({"type": "tool_result", "tool_use_id": iid, "is_error": item.get("status") == "failed",
                                    "content": str(item.get("result") or item.get("error") or "")[:2000]})
            elif kind == "command_execution":
                iid = str(item.get("id") or "")
                self.events.append({"type": "tool_use", "name": "shell", "input": {"command": item.get("command")}, "id": iid})
                code = item.get("exit_code")
                self.events.append({"type": "tool_result", "tool_use_id": iid,
                                    "is_error": item.get("status") == "failed" or (isinstance(code, int) and code != 0),
                                    "content": str(item.get("aggregated_output") or "")[-4000:]})
            elif kind == "file_change":
                iid = str(item.get("id") or "")
                self.events.append({"type": "tool_use", "name": "file_change", "input": {"changes": item.get("changes") or []}, "id": iid})
                self.events.append({"type": "tool_result", "tool_use_id": iid, "is_error": item.get("status") == "failed", "content": ""})
        elif et == "turn.completed":
            self.completed = True
        elif et in ("error", "turn.failed"):
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            self.error = str(ev.get("message") or err.get("message") or "未知错误")
        return None

    def raise_if_failed(self, run: CliRun) -> None:
        if self.error:
            if limits.looks_like_limit(self.error):
                raise limits.limit_error("codex", "Codex", self.error[:200])
            low = self.error.lower()
            kind = "unavailable" if any(k in low for k in ("sign in", "log in", "login", "token", "api key")) else "failed"
            hint = "（在服务器终端运行 codex login 重新登录）" if kind == "unavailable" else ""
            raise AgentError("codex", f"Codex 出错：{self.error[:400]}{hint}", kind=kind)
        # item.completed 只确认一条消息。即使已经收到正文，也要等整轮收尾。
        if run.returncode not in (0, None) or not self.completed:
            detail = run.stderr.strip()[-400:] or "缺少完整的任务回执"
            raise AgentError("codex", f"Codex 任务未确认（退出码 {run.returncode}）：{detail}。请先核对历史",
                             kind="unconfirmed")


class CodexBackend:
    id = "codex"
    label = catalog.label("codex")

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        """只读 CLI 公布给当前账号的模型和档位。用户指定的引擎模型优先于自动选型。"""
        cfg = _config()
        pinned = _model()
        current = pinned or str(cfg.get("model") or "")
        default = str(cfg.get("model_reasoning_effort") or "")
        try:
            catalog = json.loads(_config_file().with_name("models_cache.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            catalog = {}
        rows = catalog.get("models") if isinstance(catalog, dict) else []
        models: dict[str, tuple[str, ...]] = {}
        fast = standard = ""
        for row in (rows if isinstance(rows, list) else []):
            if not isinstance(row, dict) or row.get("visibility") != "list":
                continue
            slug = str(row.get("slug") or "")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./_:-]{0,149}", slug):
                continue
            choices = row.get("supported_reasoning_levels")
            levels = [v.get("effort") for v in choices if isinstance(v, dict)] if isinstance(choices, list) else []
            models[slug] = tuple(v for v in tuning.LEVELS if v in levels)
            # 未给定位的型号不猜，不根据名字/价格排序，不自动用隐藏或旧版模型。
            desc = str(row.get("description") or "").lower()
            if not pinned and not cfg.get("model_provider") and not re.search("legacy|previous|deprecated", desc):
                if "low" in levels and re.search("easier tasks|simple tasks|lightweight", desc):
                    fast = fast or slug
                if "medium" in levels and re.search("everyday|general.purpose", desc):
                    standard = standard or slug
        if cfg.get("model_provider") and cfg["model_provider"] != "openai":
            models = {}
        if current and current not in models:
            fast = standard = ""
        # 新安装的 CLI 可能尚无缓存，此时不猜第三方模型是否支持推理参数。
        levels = models.get(current, ())
        return tuning.Options(levels, current, models, fast, standard, default if default in tuning.LEVELS else "")

    def capabilities(self) -> Capabilities:
        return _CAPS

    def image_problem(self) -> str:
        from . import codex_images
        cfg = _config()
        if (cfg.get("model_provider", "openai") != "openai" or cfg.get("openai_base_url")
                or "openai" in (cfg.get("model_providers") or {})):
            return "当前 Codex 使用自定义服务，无法确认 ChatGPT 订阅。请核对命令行配置"
        return codex_images.problem(self._binary())

    async def generate_image(self, prompt: str, size: str, images: list[bytes]) -> bytes:
        from . import codex_images
        return await codex_images.generate(self._binary(), prompt, size, images, _model())

    def detect(self) -> Detection:
        path = locate.find("codex") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "npm install -g @openai/codex"
            return det
        det.version = locate.version(path)
        det.model = _model() or own_default_model()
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

    def _argv(self, binary: str, *, sandbox: str, extra: list[str], cwd: str,
              req: Optional[TaskRequest | TextRequest] = None) -> list[str]:
        argv = [binary, "exec", "--json", "--skip-git-repo-check", "--color", "never", "-s", sandbox, "-C", cwd]
        model = (req.model if req else "") or _model()
        if req and req.reasoning_effort:
            argv += ["-c", "model_reasoning_effort=" + json.dumps(req.reasoning_effort)]
        if model:
            argv += ["-m", model]
        return [*argv, *extra, "-"]

    async def _run(self, argv: list[str], prompt: str, cwd: str, timeout: float,
                   env_extra: Optional[dict] = None,
                   on_progress: Optional[ProgressFn] = None) -> tuple[_Events, CliRun]:
        binary = argv[0]
        run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=_ALLOW_ENV, extra=env_extra),
                     cwd=cwd, stdin_data=prompt.encode("utf-8"), timeout=timeout)
        ev = _Events()
        async for line in run.lines():
            seen = len(ev.events)
            text = ev.feed(line)
            if text:
                report_progress(on_progress, "text", text if len(ev.messages) == 1 else "\n\n" + text)
            steps.relay(on_progress, ev.events[seen:], cwd=cwd)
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
            argv = self._argv(binary, sandbox="read-only", extra=["-c", "mcp_servers={}"], cwd=cwd, req=req)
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
        binary = self._binary()
        server = ops_port.shared_server(self.id, self.label)
        # 整张 mcp_servers 表换成只有共享层一个（没有共享层时清空，不去连用户配的那一堆）
        servers = ("mcp_servers={}" if server is None else
                   f'mcp_servers={{{server.name}={{url="{server.url}",bearer_token_env_var="{_TOKEN_ENV}"}}}}')
        own = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-codex-task-")
        cwd = req.cwd or own.name  # type: ignore[union-attr]
        try:
            argv = self._argv(binary, sandbox="workspace-write" if req.write else "read-only",
                              extra=["-c", servers], cwd=cwd, req=req)
            ev, _run = await self._run(argv, _with_system(ops_port.guide(req.system, skill=req.skill), req.prompt),
                                       cwd, req.timeout,
                                       env_extra={_TOKEN_ENV: server.token} if server is not None else None,
                                       on_progress=req.on_progress)
        finally:
            if own is not None:
                own.cleanup()
        text = max(ev.messages or [""], key=len).strip()
        return TaskResult(text=text, session_id=ev.thread_id, events=ev.events)

    # ── 共享层写进它自己的配置（SharedConfigurable）────────────────────────
    def shared_status(self, server: SharedServer) -> dict:
        proc = run_sync(self.id, self.label, locate.find(self.id) or "", ["mcp", "list", "--json"], allow=_ALLOW_ENV)
        out = proc.stdout or ""
        try:
            rows = json.loads(out[out.find("["):]) if "[" in out else []
        except ValueError:
            rows = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("name") == server.name:
                t = row.get("transport") or {}
                auth = str((t.get("http_headers") or {}).get("Authorization") or "")
                return {"connected": t.get("url") == server.url and auth.startswith("Bearer ")
                        and row.get("enabled", True), "stale": t.get("url") != server.url}
        return {"connected": False}

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]:
        return None          # 要跑命令行才知道：交给详情接口单独查

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict:
        """``codex mcp add`` 不支持固定请求头：先用它自己的 remove 删旧的，再追加一段 TOML。"""
        binary = locate.find(self.id) or ""
        run_sync(self.id, self.label, binary, ["mcp", "remove", server.name], allow=_ALLOW_ENV)
        cfg = _config_file()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        existing = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
        block = (f'\n# IvyeaOps 共享层（知识库 / 记忆 / 技能 / 数据源）。在 IvyeaOps 系统配置 → 智能体 里断开\n'
                 f'[mcp_servers.{server.name}]\nurl = "{server.url}"\n'
                 f'http_headers = {{ Authorization = "Bearer {server.token}" }}\n')
        cfg.write_text(existing.rstrip("\n") + "\n" + block, encoding="utf-8")
        try:
            os.chmod(cfg, 0o600)
        except OSError:
            logger.debug("改 %s 权限失败（旁路）", cfg, exc_info=True)
        state = self.shared_status(server)
        if not state.get("connected"):
            raise AgentError(self.id, f"写进 {cfg} 了，但 codex mcp list 读不回来")
        return state

    def shared_disconnect(self, name: str) -> None:
        run_sync(self.id, self.label, locate.find(self.id) or "", ["mcp", "remove", name], allow=_ALLOW_ENV)
