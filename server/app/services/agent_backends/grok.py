"""Grok 适配器：``grok --prompt-file … --output-format stream-json``（xAI 的 Grok Build 命令行）。

实测（2026-12-15，本机 grok 1.0.112，grok.com 订阅登录）：
- 事件：``{"type":"system","subtype":"init","session_id",…}`` → 若干 ``thinking`` 增量 →
  ``{"type":"assistant","message":{"content":[{"type":"text","text":…}]}}``（一轮里可能有好几条，
  先说「我先读一下」再给答案）；加 ``--include-partial-messages`` 时每条先逐字来一串 assistant 增量、
  再把整条原样回显一遍（同样的 type，靠「和攒下的增量相同」认出回显）→ ``tool_call``（``subtype`` started / completed，
  ``tool_call`` 里是 ``{"<名字>ToolCall": {args, result}}``）→ ``{"type":"result","subtype":"success",
  "is_error":false,"result":<所有 assistant 文字连起来>,"session_id"}``。
- 提示词用 ``--prompt-file`` 给（命令行参数有长度上限，ps 也看得见）；系统要求用 ``--rules``
  追加在它自己的系统提示后面（不覆盖，工具说明还在）。
- 看图：没有图片参数，但它会用读文件工具自己读图片（实测认出纯红图）：把图落成临时文件、提示词里给路径。
- 共享层：``grok mcp add --transport http <名> <地址> --header "Authorization: Bearer …"`` 写进
  ``~/.grok/config.toml``；``grok mcp list`` 一行一个「名: 地址」。
- 无人值守：``--always-approve``（不然一问权限就卡住）；只读任务另加 ``--sandbox enabled``。
- ``--no-memory``：ops 的活不往它的跨会话记忆里写（记忆走 ops 共享层）。
- **免费档的短时限流**（2026-12-17 实测）：计费接口（「AI 额度」读的那个）只报周额度（当时 3%，撞上之后也不变），
  但免费档另有一个读不到的限制：连着两次调用第二次就回
  「You’ve reached your free Grok Build usage limit for now」，轻度用时约 1.5 分钟放行，连着用狠了能挡将近 20 分钟（每次调用自带约 1.7 万 token 的
  系统提示，撞得很快；长提示词还会答到一半被掐断）。所以：纯写字 / 看图（没有副作用）撞上了就等一会儿整段重跑
  （:data:`BURST_WAITS`）；带工具的活只有还没干出任何东西才重跑（干到一半的可能已经改了文件，任务台也已经把半截话推出去了），
  照「撞上限」抛，带上约 2 分钟后的重置时间，Bot 会到点自动接着做。
- 它的报错前面常带一行「Hooks loaded with 2 errors…」（它自己的钩子配置），和失败原因无关，去掉再给人看。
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

from . import catalog, limits, locate, media, ops_port, steps, tuning
from .cli_stream import CliRun, build_env, check, run_sync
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

logger = logging.getLogger("ivyea.services.agent_backends.grok")

AGENT_ID = "grok"
def _legacy(name: str) -> str:
    """任务台过程块里的那一行（老写法，照旧）。"""
    return f"调用了 {name or '工具'}"


_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=False,
                     questions=False, rewind=False, inject=False, native_skills=False)
_ALLOW_ENV = ("XAI_API_KEY", "GROK_API_KEY")
_TEXT_RULES = "你是文本生成引擎。直接输出成品，不要创建文件、不要运行命令、不要写计划，也不要先说你打算怎么做。"

#: 免费档短时限流的原文（和周额度用完不是一回事：等一两分钟就放行）
_BURST = re.compile(r"usage limit for now", re.I)
#: 撞上短时限流后重跑前等几秒。只等一次：轻度用的时候约 1.5 分钟放行（等一次就过）；
#: 连着用狠了会一挡就是十几二十分钟（实测 01:57 挡到 02:16），再多等只是拖着 —— 不如早点抛出去，让 Bot 换一家、任务台到点续跑
BURST_WAITS = (60.0,)
#: 重跑也没过：告诉上层大约多久以后再来
BURST_RESET_S = 120.0
#: 和失败原因无关的噪音行（它自己的钩子配置报的）
_NOISE = re.compile(r"^\s*Hooks loaded with \d+ errors?.*$", re.I | re.M)


def _clean(detail: str) -> str:
    return _NOISE.sub("", detail or "").strip()


def _home() -> Path:
    return Path.home() / ".grok"


def _model() -> str:
    from .settings import agent_model
    return agent_model(AGENT_ID)


def own_default_model() -> str:
    """它自己默认用哪个模型（``~/.grok/config.toml`` 的 ``[models] default``）；读不到返回空。只用于显示。"""
    try:
        import tomllib                                     # 3.11+
    except ModuleNotFoundError:
        try:
            import tomli as tomllib                        # type: ignore[no-redef]
        except ModuleNotFoundError:
            return ""
    try:
        data = tomllib.loads((_home() / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    return str(models.get("default") or "").strip()


def _logged_in() -> Optional[bool]:
    """只看登录文件在不在（不读内容）；配了 API Key 环境变量也算。"""
    if any((os.environ.get(k) or "").strip() for k in _ALLOW_ENV):
        return True
    if not _home().is_dir():
        return False
    return True if (_home() / "auth.json").is_file() else None


class _Events:
    def __init__(self, partial: bool = False) -> None:
        #: 开了 --include-partial-messages（逐字增量 + 整条回显）；没开时每个 assistant 事件就是一整条
        self.partial = partial
        self.session_id = ""
        self.messages: list[str] = []
        self.result = ""
        self.ok: Optional[bool] = None
        self.error = ""
        self.events: list[dict[str, Any]] = []
        #: 这条消息到目前为止的正文（逐字增量攒起来的；不开增量时就是整条消息）
        self._pending = ""

    def _flush(self) -> None:
        """一条消息到头了（整条回显到了 / 开始调工具 / 收尾）：攒的正文记成一条消息。"""
        if self._pending.strip():
            self.messages.append(self._pending)
        self._pending = ""

    def feed(self, line: str) -> Optional[str]:
        """喂一行；返回这一行带来的正文增量（没有返回 None）。逐条消息之间补一个空行。"""
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.session_id = str(ev.get("session_id") or "")
        elif kind == "assistant":
            content = (ev.get("message") or {}).get("content") or []
            text = "".join(str(c.get("text") or "") for c in content
                           if isinstance(c, dict) and c.get("type") == "text")
            if not text:
                return None
            # --include-partial-messages 下先来一串增量、再把**整条消息原样再发一遍**，两种长得一模一样
            # （都是 {"type":"assistant"}，没有区分字段，2026-12-15 实测 grok 1.0.112）。
            # 判别：和上一个边界以来攒下的增量完全相同的，就是整条回显 —— 收进 messages，不再往外推。
            if self.partial and self._pending and text == self._pending:
                self._flush()
                return None
            sep = "\n\n" if not self._pending and self.messages else ""
            self._pending += text
            if not self.partial:
                self._flush()
            return sep + text
        elif kind == "tool_call" and ev.get("subtype") == "started":
            self._flush()
            call = ev.get("tool_call") or {}
            name = next((k for k in call if k.endswith("ToolCall")), "")
            body = call.get(name) if isinstance(call.get(name), dict) else {}
            self.events.append({"type": "tool_use", "name": name[:-len("ToolCall")] if name else "工具",
                                "input": body.get("args") or {}})
        elif kind == "result":
            self._flush()
            self.ok = not ev.get("is_error") and ev.get("subtype") == "success"
            self.result = str(ev.get("result") or "")
            self.session_id = str(ev.get("session_id") or self.session_id)
            if not self.ok:
                self.error = self.result or str(ev.get("subtype") or "")
        elif kind == "error":
            self.error = str(ev.get("message") or ev.get("error") or "未知错误")
        return None

    def detail(self, run: CliRun) -> str:
        return _clean(self.error) or _clean(run.stderr.strip()[-400:]) or f"退出码 {run.returncode}"

    def burst(self, run: CliRun) -> bool:
        """撞的是免费档的短时限流（不是周额度用完）。"""
        return not self.ok and bool(_BURST.search(self.detail(run)))

    def untouched(self) -> bool:
        """还什么都没干（没说话、没调工具）：整段重跑不会重复做事。"""
        return not self.events and not self.messages and not self._pending.strip()

    def raise_if_failed(self, run: CliRun) -> None:
        if self.ok:
            if run.returncode not in (0, None):
                raise AgentError("grok", f"Grok 回执与退出码 {run.returncode} 不一致，请先核对任务记录",
                                 kind="unconfirmed")
            return
        if run.returncode == 0 and not _clean(self.error) and not run.stderr.strip():
            raise AgentError("grok", "Grok 缺少完整的任务回执，请先核对任务记录", kind="unconfirmed")
        detail = self.detail(run)
        if self.burst(run):
            raise limits.limit_error(AGENT_ID, "Grok", "免费档一两分钟内只放一两次调用，和「AI 额度」里的周额度是两回事",
                                     resets_at=time.time() + BURST_RESET_S, what="免费档短时限流撞上了")
        if limits.looks_like_limit(detail) or "credits" in detail.lower():
            raise limits.limit_error(AGENT_ID, "Grok", detail[:200])
        low = detail.lower()
        kind = "unavailable" if any(k in low for k in ("login", "auth", "sign in", "unauthorized")) else "failed"
        raise AgentError(AGENT_ID, f"Grok 出错：{detail[:400]}", kind=kind)

    def answer(self) -> str:
        """一轮的最终答案：最后一条 assistant 文字（前面几条多是「我先读一下」这种过程话）。"""
        return (self.messages[-1] if self.messages else self.result).strip()

    def full(self) -> str:
        """整轮正文：逐条消息之间空一行（和任务台逐字推出去的样子一致）；result 把几条直接粘在一起，只作兜底。"""
        return ("\n\n".join(self.messages) or self.result).strip()


class GrokBackend:
    id = AGENT_ID
    label = catalog.label(AGENT_ID)

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        return tuning.Options(tuning.cli_levels(self.id, "--reasoning-effort", tuning.BASIC),
                              _model() or own_default_model())

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find(self.id) or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "按 xAI 官方说明安装 grok 命令行"
            return det
        det.version = locate.version(path)
        det.model = _model() or own_default_model()
        det.logged_in = _logged_in()
        if det.logged_in is False:
            det.problem, det.problem_kind = "装好了，还没登录", "auth"
            det.fix = "在服务器终端运行 grok login"
        det.ready = not det.problem
        return det

    def _binary(self) -> str:
        binary = locate.find(self.id)
        if not binary:
            raise AgentError(self.id, "本机没装 Grok（grok）", kind="unavailable")
        return binary

    async def _run(self, prompt: str, *, cwd: str, timeout: float, extra: list[str], rules: str = "",
                   on_progress: Optional[ProgressFn] = None, rerun_ok: bool = False) -> _Events:
        """跑一次；撞上免费档短时限流就等一会儿整段重跑（最多 :data:`BURST_WAITS` 次，不超过总时限）。

        ``rerun_ok``：这次活没有副作用（写字、看图），答到一半被掐断也能整段重来；否则只有还没干出东西才重跑。
        """
        deadline = time.monotonic() + timeout
        for wait in (*BURST_WAITS, None):
            left = deadline - time.monotonic()
            if left <= 0:
                raise AgentError(self.id, "Grok 任务已超时，未发起新的调用", kind="timeout")
            run, ev = await self._run_once(prompt, cwd=cwd, timeout=left, extra=extra, rules=rules,
                                           on_progress=on_progress)
            if ev.ok:
                ev.raise_if_failed(run)
                limits.clear_hit(AGENT_ID)
                return ev
            if (wait is None or not ev.burst(run) or not (rerun_ok or ev.untouched())
                    or deadline - time.monotonic() < wait + 60):
                break
            logger.info("Grok 免费档短时限流，%d 秒后重跑", int(wait))
            report_progress(on_progress, "step", f"Grok 免费档限流了，{int(wait)} 秒后自动再试…")
            await asyncio.sleep(wait)
        ev.raise_if_failed(run)
        return ev

    async def _run_once(self, prompt: str, *, cwd: str, timeout: float, extra: list[str], rules: str,
                        on_progress: Optional[ProgressFn]) -> tuple[CliRun, _Events]:
        binary = self._binary()
        brief = Path(cwd) / ".ivyea-prompt.md"
        brief.write_text(prompt, encoding="utf-8")
        argv = [binary, "--prompt-file", str(brief), "--output-format", "stream-json", "--no-memory", *extra]
        if on_progress is not None:
            argv.append("--include-partial-messages")      # 有人看着才要逐字增量（任务台）
        model = _model()
        if model:
            argv += ["--model", model]
        if rules:
            argv += ["--rules", rules]
        run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=_ALLOW_ENV), cwd=cwd, timeout=timeout)
        ev = _Events(partial=on_progress is not None)
        try:
            async for line in run.lines():
                seen = len(ev.events)
                report_progress(on_progress, "text", ev.feed(line) or "")
                steps.relay(on_progress, ev.events[seen:], cwd=cwd, legacy=_legacy)
        finally:
            brief.unlink(missing_ok=True)
        return run, ev

    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        from .context import with_knowledge
        prompt = await with_knowledge(req)
        rules = "\n".join(x for x in (_TEXT_RULES, req.system) if x)
        with tempfile.TemporaryDirectory(prefix="ivyea-grok-") as cwd:
            ev = await self._run(prompt, cwd=cwd, timeout=req.timeout, rules=rules, rerun_ok=True,
                                 extra=["--sandbox", "enabled", "--disable-web-search", "--no-subagents",
                                        *tuning.effort_args(req, "--reasoning-effort")])
        text = ev.answer()
        if text:
            yield text

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        with tempfile.TemporaryDirectory(prefix="ivyea-grok-") as cwd:
            paths = media.write_all(req.images, cwd)
            if not paths:
                raise AgentError(self.id, "没有可识别的图片（只收 data:image/...;base64 格式）")
            listing = "\n".join(f"- 图 {i}：{p}" for i, p in enumerate(paths, start=1))
            prompt = (f"下面 {len(paths)} 张图片已经放在本机文件里，用读取文件工具逐张查看后回答。"
                      "只描述图里真实看到的东西，看不清就说看不清。\n"
                      f"{listing}\n\n问题：{req.prompt}")
            if observed is not None:
                observed.update({"tier": 1, "by": self.label})
            ev = await self._run(prompt, cwd=cwd, timeout=req.timeout, rerun_ok=True,
                                 rules="不要创建或修改任何文件，最后只给答案。",
                                 extra=["--sandbox", "enabled", "--always-approve", "--disable-web-search"])
        text = ev.answer()
        if text:
            yield text

    async def run_task(self, req: TaskRequest) -> TaskResult:
        state = await ops_port.ensure_shared(self.id)
        if not state.get("connected"):
            raise AgentError(self.id, f"Grok 还没接上 ops 共享层，取不到数据：{state.get('error') or ''}",
                             kind="unavailable")
        own = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-grok-task-")
        cwd = req.cwd or own.name  # type: ignore[union-attr]
        try:
            # 无人值守：一问权限就卡死，全部放行；只读任务另加沙箱限制文件和命令
            extra = ["--always-approve", "--max-turns", str(max(1, req.max_steps)),
                     *tuning.effort_args(req, "--reasoning-effort")]
            if not req.write:
                extra += ["--sandbox", "enabled"]
            ev = await self._run(req.prompt, cwd=cwd, timeout=req.timeout, extra=extra,
                                 rules=ops_port.guide(req.system, skill=req.skill), on_progress=req.on_progress)
        finally:
            if own is not None:
                own.cleanup()
        return TaskResult(text=ev.full(), session_id=ev.session_id, events=ev.events)

    # ── 共享层写进它自己的配置（SharedConfigurable）────────────────────────
    def _mcp(self, args: list[str]):
        return run_sync(self.id, self.label, locate.find(self.id) or "", ["mcp", *args], allow=_ALLOW_ENV)

    def shared_status(self, server: SharedServer) -> dict:
        out = self._mcp(["list"]).stdout or ""
        return {"connected": any(ln.strip().startswith(f"{server.name}:") and server.url in ln
                                 for ln in out.splitlines())}

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]:
        """直接读 ``~/.grok/config.toml`` 看登记没有（不起命令行）；读不了回 None。"""
        try:
            text = (_home() / "config.toml").read_text(encoding="utf-8")
        except OSError:
            return None
        return f'[mcp_servers.{server.name}]' in text or f'[mcp_servers."{server.name}"]' in text

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict:
        self._mcp(["remove", server.name])
        check(self._mcp(["add", "--transport", "http", server.name, server.url,
                         "--header", f"Authorization: Bearer {server.token}"]), self.id, "grok mcp add ")
        return self.shared_status(server)

    def shared_disconnect(self, name: str) -> None:
        self._mcp(["remove", name])
