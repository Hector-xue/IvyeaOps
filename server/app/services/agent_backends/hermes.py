"""Hermes 适配器：``hermes -z 提示词``（一次性，回答打到 stdout，纯文本）。

- 输出是纯文本，出错也是纯文本（实测额度用完时 stdout 是一段 OpenRouter 的英文提示、退出码 0），
  所以要按内容认错误，沿用 /agents 驱动里那套标记词。
- 看图：没确认它的一次性模式能收图片，按不能处理 —— 看图走「看图模型」槽（vision_router）。
- 带工具任务：没有临时挂 MCP 的参数，共享层要先「接入」（写进 ~/.hermes/config.yaml）；
  仅显式写任务允许无人值守批准。只读任务保留客户端的审批要求。
- 提示词太长时写进文件让它读（命令行参数有长度上限）。
"""
from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path
from typing import AsyncIterator, Optional

from . import catalog, locate, ops_port, tuning
from .cli_stream import CliRun, build_env, check, run_sync
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    SharedServer,
    SkillMount,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
    report_progress,
)

logger = logging.getLogger("ivyea.services.agent_backends.hermes")

_CAPS = Capabilities(text=True, vision=False, tools=True, sessions=False, permissions=False,
                     questions=False, rewind=False, inject=False, native_skills=True)
_ARGV_PROMPT_MAX = 16_000
#: 退出码为 0 也可能是错误：这些开头/片段出现在输出里就当失败
_ERROR_PATTERNS = (
    re.compile(r"billing, credits, or account entitlement is exhausted", re.I),
    re.compile(r"^(error|traceback)\b", re.I | re.M),
    re.compile(r"no (api key|model) (configured|set)", re.I),
    re.compile(r"(authentication|unauthorized|invalid api key)", re.I),
    re.compile(r"rate limit(ed)? exceeded", re.I),
)
_ANSI = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")


def _model() -> str:
    from .settings import agent_model
    return agent_model("hermes")


def configured_models() -> list[str]:
    """Hermes 自己 ``~/.hermes/config.yaml`` 里配的模型：[主模型, 兜底…]，去重。读不了返回 []。

    /agents 页、外部智能体概览也用它 —— 全仓库只此一份（以前在 agent_registry 里，适配器反过来
    依赖那个老模块）。
    """
    try:
        import yaml
        cfg = yaml.safe_load((Path.home() / ".hermes" / "config.yaml").read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 —— 没装 / 没配 / 格式坏都按「没配模型」处理
        logger.debug("读 hermes 模型失败（旁路）", exc_info=True)
        return []
    if not isinstance(cfg, dict):
        return []
    models: list[str] = []
    block = cfg.get("model") or {}
    if isinstance(block, dict):
        m = str(block.get("default") or "").strip()
        if m:
            models.append(m)
    for fb in cfg.get("fallback_providers") or []:
        if isinstance(fb, dict):
            m = str(fb.get("model") or "").strip()
            if m and m not in models:
                models.append(m)
    return models


def _with_system(system: str, prompt: str) -> str:
    return f"【要求】\n{system}\n\n【任务】\n{prompt}" if system else prompt


def looks_like_error(text: str) -> bool:
    head = (text or "")[:1500]
    return any(p.search(head) for p in _ERROR_PATTERNS)


class HermesBackend:
    id = "hermes"
    label = catalog.label("hermes")

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        levels = tuning.cli_levels(self.id, "--reasoning", (*tuning.BASIC, "xhigh", "max", "ultra"))
        return tuning.Options(levels, _model() or next(iter(configured_models()), ""))

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find("hermes") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "按 Hermes 官方说明安装"
            return det
        det.version = locate.version(path)
        models = configured_models()
        det.model = _model() or (models[0] if models else "")
        det.logged_in = bool(models) or None
        if not models:
            det.problem, det.fix = "还没选模型", "在服务器终端运行 hermes model"
        det.ready = not det.problem
        return det

    def _binary(self) -> str:
        binary = locate.find("hermes")
        if not binary:
            raise AgentError("hermes", "本机没装 Hermes", kind="unavailable")
        return binary

    async def _run(self, prompt: str, *, cwd: str, timeout: float, extra: list[str]) -> str:
        binary = self._binary()
        if len(prompt) > _ARGV_PROMPT_MAX:
            brief = Path(cwd) / "TASK.md"
            brief.write_text(prompt, encoding="utf-8")
            prompt = f"完整任务说明在文件 {brief} 里。先完整读一遍，然后严格照做，最终只输出任务要的成品。"
        argv = [binary, "-z", prompt, *extra]
        model = _model()
        if model:
            argv += ["-m", model]
        # hermes 读自己 ~/.hermes/.env 里的 key，不需要从 ops 进程放行任何凭据变量
        run = CliRun(self.id, self.label, argv, env=build_env(binary), cwd=cwd, timeout=timeout)
        lines = [line async for line in run.lines()]
        text = _ANSI.sub("", "\n".join(lines)).strip()
        if looks_like_error(text):
            low = text.lower()
            kind = "unavailable" if any(k in low for k in ("billing", "credit", "api key", "auth")) else "failed"
            raise AgentError("hermes", f"Hermes 出错：{text[:400]}", kind=kind)
        if run.returncode not in (0, None):
            detail = run.stderr.strip()[-300:] or text[-300:]
            raise AgentError("hermes", f"Hermes 任务未确认（退出码 {run.returncode}）：{detail}。请先核对历史",
                             kind="unconfirmed")
        if not text:
            raise AgentError("hermes", f"Hermes 没有输出（退出码 {run.returncode}）：{run.stderr.strip()[-300:]}")
        return text

    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        from .context import with_knowledge
        prompt = _with_system(req.system or "你是文本生成引擎，直接输出成品。", await with_knowledge(req))
        with tempfile.TemporaryDirectory(prefix="ivyea-hermes-") as cwd:
            yield await self._run(prompt, cwd=cwd, timeout=req.timeout, extra=tuning.effort_args(req, "--reasoning"))

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        raise AgentError("hermes", "Hermes 的一次性模式不能看图", kind="unavailable")
        yield ""  # pragma: no cover —— 让它在类型上是异步生成器

    async def run_task(self, req: TaskRequest) -> TaskResult:
        state = await ops_port.ensure_shared(self.id)
        if not state.get("connected"):
            raise AgentError("hermes", f"Hermes 还没接上 ops 共享层，取不到数据：{state.get('error') or ''}",
                             kind="unavailable")
        own = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-hermes-task-")
        cwd = req.cwd or own.name  # type: ignore[union-attr]
        try:
            text = await self._run(_with_system(ops_port.guide(req.system, skill=req.skill), req.prompt), cwd=cwd,
                                   timeout=req.timeout, extra=(["--yolo"] if req.write else [])
                                   + tuning.effort_args(req, "--reasoning"))
        finally:
            if own is not None:
                own.cleanup()
        # 一次性模式只在最后打出整段：进度只能在收尾时给一次
        report_progress(req.on_progress, "text", text)
        return TaskResult(text=text)

    # ── 共享层写进它自己的配置（SharedConfigurable）────────────────────────
    def _cfg(self, args: list[str]):
        return run_sync(self.id, self.label, locate.find(self.id) or "", ["config", *args])

    def shared_status(self, server: SharedServer) -> dict:
        proc = self._cfg(["get", f"mcp_servers.{server.name}.url"])
        got = ((proc.stdout or "").strip().splitlines()[-1:] or [""])[0].strip()
        return {"connected": proc.returncode == 0 and got == server.url,
                "stale": proc.returncode == 0 and bool(got) and got != server.url}

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]:
        return None

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict:
        check(self._cfg(["set", "--force", f"mcp_servers.{server.name}.url", server.url]), self.id, "hermes config set ")
        check(self._cfg(["set", "--force", f"mcp_servers.{server.name}.headers.Authorization",
                         f"Bearer {server.token}"]), self.id, "hermes config set ")
        return self.shared_status(server)

    def shared_disconnect(self, name: str) -> None:
        self._cfg(["unset", f"mcp_servers.{name}"])
