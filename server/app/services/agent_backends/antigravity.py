"""Antigravity 适配器：``agy --output-format stream-json -p=…``。

实测（2026-12-09，本机 /root/.local/bin/agy）：
- ``-p`` 的值必须**贴着写**（``-p=内容``）：写成 ``-p 内容`` 且后面还有参数时，它会把下一个参数
  当成提示词，原提示词被丢掉（CLI 自己会报这条错）。
- 事件：``{"event":"init"}`` → 若干 ``step_update``（agent_response 带 text_delta、tool 带
  tool_name）→ ``{"event":"result","result":{"status":"SUCCESS","response":…}}``。
- ``--mode plan`` 会去写实施计划然后停下来等批准，纯生成不能用。
- 看图没有图片参数，但它会用 read_file 工具自己读图片文件（实测能正确认出纯红图）：
  把图落成临时文件、``--add-dir`` 放行、提示词里给路径。
- 没有「系统提示」参数、没有临时挂 MCP 的参数：系统要求拼进提示词；共享层要先「接入」
  （写进它自己的配置，见 shared_layer/connect）。
- 提示词太长时写进文件让它读（命令行参数有长度上限）。
"""
from __future__ import annotations

import json
import logging
import re
import time
import tempfile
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

logger = logging.getLogger("ivyea.services.agent_backends.antigravity")

def _legacy(name: str) -> str:
    """任务台过程块里的那一行（老写法，照旧）。"""
    return f"调用了 {name or '工具'}"


_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=False,
                     questions=False, rewind=False, inject=False, native_skills=False)
_ALLOW_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT")
#: 额度用完（2026-12-15 实测原文）：「Individual quota reached. Please upgrade your subscription to increase
#: your limits. Resets in 9h28m3s.」，同一行 AGY_ERROR 里 status=RESOURCE_EXHAUSTED、code 429
_QUOTA_HIT = re.compile(r"quota reached|usage limit|out of (?:extra )?usage", re.I)
_RESETS_IN = re.compile(r"resets? in\s+((?:\d+\s*[dhms]\s*)+)", re.I)


def resets_at(text: str, now: Optional[float] = None) -> Optional[float]:
    """「Resets in 9h28m3s」→ 重置时刻（秒级时间戳）；没写就 None。"""
    m = _RESETS_IN.search(text or "")
    if not m:
        return None
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    secs = sum(int(n) * unit[u.lower()] for n, u in re.findall(r"(\d+)\s*([dhms])", m.group(1), re.I))
    return (time.time() if now is None else now) + secs if secs else None


#: 超过这个长度就改成「读文件」：Windows 整条命令行 32K，留足余量
_ARGV_PROMPT_MAX = 16_000


def _model() -> str:
    from .settings import agent_model
    return agent_model("antigravity")


def own_default_model() -> str:
    """它自己默认用哪个模型（``~/.gemini/antigravity-cli/settings.json`` 的 ``model``）；读不到返回空。只用于显示。"""
    try:
        data = json.loads((Path.home() / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("model") or "").strip() if isinstance(data, dict) else ""


def _with_system(system: str, prompt: str) -> str:
    return f"【要求】\n{system}\n\n【任务】\n{prompt}" if system else prompt


def _logged_in() -> Optional[bool]:
    """有没有登录过：看它的状态目录里有没有账号文件。判断不了返回 None（界面显示「未知」）。"""
    home = Path.home() / ".gemini"
    if not home.is_dir():
        return False
    # 实测本机登录后的凭据文件是 antigravity-cli/antigravity-oauth-token；另两个是 Gemini CLI 的老位置
    for name in ("antigravity-cli/antigravity-oauth-token", "oauth_creds.json", "google_accounts.json"):
        if (home / name).is_file():
            return True
    return None


class _Events:
    def __init__(self) -> None:
        self.response = ""
        self.status = ""
        self.error = ""
        self.conversation_id = ""
        self.texts: dict[int, list[str]] = {}
        self.events: list[dict[str, Any]] = []

    def feed(self, line: str) -> Optional[str]:
        """喂一行；返回这一行带来的正文增量（没有返回 None）。"""
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        kind = ev.get("event")
        if kind == "init":
            self.conversation_id = str(ev.get("conversation_id") or "")
        elif kind == "step_update":
            st = ev.get("step_update") or {}
            if st.get("step_type") == "agent_response" and st.get("text_delta"):
                delta = str(st["text_delta"])
                idx = int(st.get("step_index") or 0)
                # 新的一段回答（中间隔着工具调用）：推给界面时前面补个空行，别和上一段粘成一句
                sep = "\n\n" if idx not in self.texts and self.texts else ""
                self.texts.setdefault(idx, []).append(delta)
                return sep + delta
            elif st.get("step_type") == "tool" and st.get("state") == "DONE":
                self.events.append({"type": "tool_use", "name": str(st.get("tool_name") or ""),
                                    "input": (st.get("tool_info") or {}).get("parameters") or {}})
        elif kind == "result":
            res = ev.get("result") or {}
            self.status = str(res.get("status") or "")
            self.response = str(res.get("response") or "")
            self.error = str(res.get("error") or "")
        elif kind == "error":
            self.error = str(ev.get("message") or ev.get("error") or "未知错误")
        return None

    def raise_if_failed(self, run: CliRun) -> None:
        if self.status == "SUCCESS":
            if run.returncode not in (0, None):
                raise AgentError("antigravity", f"Antigravity 回执与退出码 {run.returncode} 不一致，请先核对任务记录",
                                 kind="unconfirmed")
            return
        if run.returncode == 0 and not self.error and not self.status and not run.stderr.strip():
            raise AgentError("antigravity", "Antigravity 缺少完整的任务回执，请先核对任务记录", kind="unconfirmed")
        detail = self.error or self.status or (run.stderr.strip()[-400:]) or f"退出码 {run.returncode}"
        if _QUOTA_HIT.search(detail):
            raise limits.limit_error("antigravity", "Antigravity", detail[:200], resets_at=resets_at(detail))
        low = detail.lower()
        kind = "unavailable" if any(k in low for k in ("login", "auth", "sign in", "credential", "quota")) else "failed"
        raise AgentError("antigravity", f"Antigravity 出错：{detail[:400]}", kind=kind)

    def longest_reply(self) -> str:
        parts = ["".join(v) for v in self.texts.values()]
        return max([self.response, *parts], key=len).strip()


class AntigravityBackend:
    id = "antigravity"
    label = catalog.label("antigravity")

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        return tuning.Options(tuning.cli_levels(self.id, "--effort", (*tuning.BASIC, "xhigh", "max")),
                              _model() or own_default_model())

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        path = locate.find("antigravity") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        if not path:
            det.problem, det.fix = "没安装", "按 Antigravity 官方说明安装 agy 命令行"
            return det
        det.version = locate.version(path)
        det.model = _model() or own_default_model()
        det.logged_in = _logged_in()
        if det.logged_in is False:
            det.problem, det.fix = "装好了，还没登录", "在服务器终端运行 agy 按提示登录"
        det.ready = not det.problem
        return det

    def _binary(self) -> str:
        binary = locate.find("antigravity")
        if not binary:
            raise AgentError("antigravity", "本机没装 Antigravity（agy）", kind="unavailable")
        return binary

    async def _run(self, prompt: str, *, cwd: str, timeout: float, extra: list[str],
                   on_progress: Optional[ProgressFn] = None) -> _Events:
        binary = self._binary()
        argv = [binary, "--output-format", "stream-json", *extra]
        model = _model()
        if model:
            argv += ["--model", model]
        if len(prompt) > _ARGV_PROMPT_MAX:
            brief = Path(cwd) / "TASK.md"
            brief.write_text(prompt, encoding="utf-8")
            prompt = (f"完整任务说明在文件 {brief} 里。先用读取文件工具把它完整读一遍，然后严格照做；"
                      "最终只输出任务要的成品，不要另外创建或修改文件。")
        argv.append(f"-p={prompt}")
        run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=_ALLOW_ENV), cwd=cwd, timeout=timeout)
        ev = _Events()
        async for line in run.lines():
            seen = len(ev.events)
            report_progress(on_progress, "text", ev.feed(line) or "")
            steps.relay(on_progress, ev.events[seen:], cwd=cwd, legacy=_legacy)
        ev.raise_if_failed(run)
        return ev

    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        from .context import with_knowledge
        prompt = _with_system(req.system or "你是文本生成引擎。直接输出成品，不要创建文件、不要运行命令、不要写计划。",
                              await with_knowledge(req))
        with tempfile.TemporaryDirectory(prefix="ivyea-agy-") as cwd:
            ev = await self._run(prompt, cwd=cwd, timeout=req.timeout, extra=["--sandbox", *tuning.effort_args(req)])
        text = (ev.response or ev.longest_reply()).strip()
        if text:
            yield text

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        with tempfile.TemporaryDirectory(prefix="ivyea-agy-") as cwd:
            paths = media.write_all(req.images, cwd)
            if not paths:
                raise AgentError("antigravity", "没有可识别的图片（只收 data:image/...;base64 格式）")
            listing = "\n".join(f"- 图 {i}：{p}" for i, p in enumerate(paths, start=1))
            prompt = (f"下面 {len(paths)} 张图片已经放在本机文件里，用读取文件工具逐张查看后回答。"
                      "只描述图里真实看到的东西，看不清就说看不清；不要创建或修改任何文件。\n"
                      f"{listing}\n\n问题：{req.prompt}")
            if observed is not None:
                observed.update({"tier": 1, "by": self.label})
            ev = await self._run(prompt, cwd=cwd, timeout=req.timeout, extra=["--sandbox", "--add-dir", cwd])
        text = (ev.response or ev.longest_reply()).strip()
        if text:
            yield text

    async def run_task(self, req: TaskRequest) -> TaskResult:
        state = await ops_port.ensure_shared(self.id)
        if not state.get("connected"):
            raise AgentError("antigravity", f"Antigravity 还没接上 ops 共享层，取不到数据：{state.get('error') or ''}",
                             kind="unavailable")
        own = None if req.cwd else tempfile.TemporaryDirectory(prefix="ivyea-agy-task-")
        cwd = req.cwd or own.name  # type: ignore[union-attr]
        try:
            # 无人值守：-p 模式下一问权限就卡死。只读任务另加 --sandbox 限制终端命令
            extra = ["--dangerously-skip-permissions"] + ([] if req.write else ["--sandbox"])
            ev = await self._run(_with_system(ops_port.guide(req.system, skill=req.skill), req.prompt), cwd=cwd,
                                 timeout=req.timeout, extra=[*extra, *tuning.effort_args(req)], on_progress=req.on_progress)
        finally:
            if own is not None:
                own.cleanup()
        return TaskResult(text=ev.longest_reply(), session_id=ev.conversation_id, events=ev.events)

    # ── 共享层写进它自己的配置（SharedConfigurable）────────────────────────
    def _mcp(self, args: list[str]):
        return run_sync(self.id, self.label, locate.find(self.id) or "", ["mcp", *args], allow=_ALLOW_ENV)

    def shared_status(self, server: SharedServer) -> dict:
        out = self._mcp(["list"]).stdout or ""
        return {"connected": server.name in out and server.url in out}

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]:
        return None

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict:
        self._mcp(["remove", server.name])
        check(self._mcp(["add", "--type", "http", "--header", f"Authorization: Bearer {server.token}",
                         server.name, server.url]), self.id, "agy mcp add ")
        return self.shared_status(server)

    def shared_disconnect(self, name: str) -> None:
        self._mcp(["remove", name])
