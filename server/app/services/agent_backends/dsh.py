"""DeepSeek Harness 本机适配器。使用 ACP 和原生持久化，不向网页索取登录态。"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from contextlib import aclosing
from functools import lru_cache
from pathlib import Path
from typing import AsyncIterator, Optional

from . import catalog, dsh_acp, locate, ops_port, settings, steps, tuning
from .cli_stream import CliRun, build_env, run_sync
from .context import with_knowledge
from .protocol import (
    AgentError, Capabilities, ChatRequest, Detection, TaskRequest, TaskResult,
    TextRequest, VisionRequest, report_progress,
)

_CAPS = Capabilities(tools=True, sessions=True, scoped_mcp=True, isolated_text=True,
                     native_text_chat=True, transient_shared=True)
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-(rc|alpha|beta)\.(\d+))?(?:\+[\w.-]+)?")
_UPGRADE = "请在运行 Ops 的账号下安装或更新 DeepSeek Harness CLI（支持 ACP 的 0.3.0-rc.2 及以上）。"


@lru_cache(maxsize=8)
def _version(path: str, stamp: int) -> tuple[str, bool]:
    result = run_sync("dsh", "DSH", path, ["--version"], timeout=4)
    version = (result.stdout or "").strip()
    m = _VERSION.fullmatch(version)
    if result.returncode or not m:
        raise AgentError("dsh", "无法识别 DeepSeek Harness 版本。" + _UPGRADE, kind="unavailable")
    base = tuple(map(int, m.group(1, 2, 3)))
    rc = int(m[5]) if m[4] == "rc" else (999 if m[4] is None else 0)
    if base < (0, 3, 0) or (base == (0, 3, 0) and rc < 2):
        raise AgentError("dsh", f"DSH {version} 缺少所需的工具隔离。" + _UPGRADE, kind="unavailable")
    return version, base == (0, 3, 0) and rc < 5


def _installed() -> tuple[str, str, bool]:
    path = locate.find("dsh")
    if not path:
        raise AgentError("dsh", _UPGRADE, kind="unavailable")
    try:
        return path, *_version(path, os.stat(path).st_mtime_ns)
    except OSError:
        raise AgentError("dsh", "无法访问 dsh，请检查可执行文件路径。", kind="unavailable") from None


# 0.3.0-rc.2 的 native 根会忽略 allow，改用它公开的注册表接口，同时过滤列举和执行。
# 只由本模块生成固定代码，名单作为结构化配置传入，不在用户目录安装任何插件。
_LEGACY_ROOT = """export const inject = ["tools"]
export function apply(ctx, config) {
  const allowed = new Set(config.allow)
  let source
  ctx.tools.setRoot({
    include(registry) {
      if (source) throw new Error("duplicate registry")
      source = registry
      return () => { source = undefined }
    },
    register() { throw new Error("unsupported direct registration") },
    get(name, scope) { return allowed.has(name) ? source.get(name, scope) : undefined },
    getAll(scope) { return source.getAll(scope).filter(tool => allowed.has(tool.name)) }
  })
  ctx.provide("opsDshToolRoot", {})
}"""


def _patch(root: Path, *, allowed: set[str] | None, legacy: bool, system: str, persist: bool) -> Path:
    rows: list[dict] = [{"id": "hmr", "disabled": True}, {"id": "session-log-deepseek", "disabled": True}]
    if system:
        rows.append({"id": "system-prompt", "config": {"personaPrefix": system}})
    if allowed is not None:
        rows.extend({"id": name, "disabled": True} for name in
                    ("tool-registry-ptc", "agent-instructions", "skill-filesystem"))
        config = {"allow": sorted(allowed)}
        if legacy:
            (root / "ops.mjs").write_text(_LEGACY_ROOT, encoding="utf-8")
            rows += [{"id": "tool-registry-native", "disabled": True},
                     {"insert": [{"id": "ops-tool-root", "name": "./ops.mjs", "config": config}]},
                     {"id": "acp", "inject": ["acpAppStartup", "opsDshToolRoot"]}]
        else:
            rows.append({"id": "tool-registry-native", "disabled": False, "config": config})
    if not persist:
        rows += [{"id": "session-persistence-jsonl", "config": {"root": str(root / "sessions")}},
                 {"id": "attachment-local", "config": {"dshHome": str(root)}},
                 {"id": "session-projection-cache", "disabled": True}]
        if not legacy:
            rows.append({"id": "session-search-sqlite", "disabled": True})
    target = root / "ops.yml"
    target.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return target


class DshBackend:
    id = "dsh"
    label = catalog.label("dsh")
    session_hint = "持久对话也会保存在这台电脑的 DSH 中。回复结束后，用同一系统账号和 DSH_HOME 打开 DSH，刷新后按编号搜索。"

    def capabilities(self) -> Capabilities:
        return _CAPS

    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        return tuning.Options(("low", "high", "max"), settings.agent_model(self.id))

    def detect(self) -> Detection:
        det = Detection(id=self.id, label=self.label, capabilities=_CAPS, session_hint=self.session_hint,
                        model=settings.agent_model(self.id))
        try:
            det.path, det.version, _ = _installed()
        except AgentError as exc:
            det.problem, det.fix, det.problem_kind = str(exc), "安装后重新检测，或在系统配置指定 dsh 路径。", "setup"
            return det
        det.installed = True
        # 不读取、复制密钥。登录也可能由系统凭据服务或自定义提供方管理。
        home = Path(os.getenv("DSH_HOME") or Path.home() / ".dsh")
        if not any((home / name).is_file() for name in (".credentials.yaml", ".env", "cordis.patch.yml")):
            det.problem, det.problem_kind = "尚未发现本机 DSH 模型配置", "setup"
            det.fix = "请用运行 Ops 的系统账号在 DSH 登录或配置模型，然后重新检测。"
            return det
        det.ready = True
        det.notice = "已检测到本机配置，登录有效性以模型实测为准。"
        return det

    async def chat(self, req: ChatRequest) -> AsyncIterator[dict]:
        if req.approve_writes or (req.write and (not req.use_tools or req.local_summary_only)):
            raise AgentError(self.id, "无法按本轮要求限制 DSH 写入，未发送内容。")
        if req.resume and not req.cwd:
            raise AgentError(self.id, "缺少 DSH 原生会话的工作目录，已停止续聊。")
        path, _, legacy = await asyncio.to_thread(_installed)
        servers = []
        allowed = None if req.write else set()
        system = req.system
        if req.use_tools:
            server = ops_port.shared_server(self.id, self.label)
            if not server or not server.token or not server.tool_names:
                raise AgentError(self.id, "未取得本轮 Ops 工具授权，请核对登录状态或关闭工具后再聊。", kind="unavailable")
            servers.append({"type": "http", "name": server.name, "url": server.url,
                            "headers": [{"name": "Authorization", "value": f"Bearer {server.token}"}]})
            if allowed is not None:
                allowed.update(f"mcp__{server.name}__{tool}" for tool in server.tool_names)
            system = ops_port.guide(system, skill=req.skill)
        elif req.retrieval:
            enriched = await with_knowledge(TextRequest(req.message))
            if enriched != req.message:
                system = (system + "\n" + enriched.removesuffix(req.message)).strip()
        model = req.model or ("" if req.resume else settings.agent_model(self.id))
        with tempfile.TemporaryDirectory(prefix="ops-dsh-") as name:
            root = Path(name)
            work = Path(req.cwd) if req.cwd else root / "work"
            if not req.cwd:
                work.mkdir()
            if not work.is_dir():
                raise AgentError(self.id, "DSH 工作目录已不可用，未发送内容。")
            cwd = str(work.resolve())
            patch = _patch(root, allowed=allowed, legacy=legacy, system=system, persist=req.persist)
            env = build_env(path, extra={
                "DSH_TELEMETRY_DISABLED": "1", "DSH_PERMISSION_MODE": "workspace-write" if req.write else "read-only"})
            run = CliRun(self.id, self.label, [path, "--profile", "acp", "--patch", str(patch)],
                         env=env, cwd=cwd, stdin_data=dsh_acp.initialize(), keep_stdin=True, timeout=req.timeout)
            async with aclosing(dsh_acp.exchange(run, req, cwd, servers, allowed, model)) as stream:
                async for event in stream:
                    yield event

    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        # 标题、压缩、结构化提取和讨论不向 DSH 的日常会话列表灌入后台记录。
        turn = ChatRequest(message=req.prompt, system=req.system, use_tools=False, persist=False,
                           retrieval=req.retrieval, timeout=req.timeout, model=req.model,
                           reasoning_effort=req.reasoning_effort)
        async with aclosing(self.chat(turn)) as stream:
            async for event in stream:
                if event["kind"] == "done":
                    yield event["text"]

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        raise AgentError(self.id, "DSH 的当前接入未启用直接看图。", kind="unavailable")
        yield ""  # pragma: no cover

    async def run_task(self, req: TaskRequest) -> TaskResult:
        turn = ChatRequest(message=req.prompt, system=req.system, cwd=req.cwd or "", skill=req.skill,
                           write=req.write, timeout=req.timeout, persist=req.persist, model=req.model,
                           reasoning_effort=req.reasoning_effort)
        result = TaskResult("")
        with ops_port.read_access():
            async with aclosing(self.chat(turn)) as stream:
                async for event in stream:
                    kind = event["kind"]
                    if kind == "session":
                        result.session_id = event["id"]
                    elif kind == "text":
                        report_progress(req.on_progress, "text", event["text"])
                    elif kind == "done":
                        result.text = event["text"]
                    else:
                        if kind == "tool_start":
                            record = {
                                "type": "tool_use", "name": event["name"], "id": event["id"], "input": event["input"],
                            }
                        else:
                            record = {
                                "type": "tool_result", "tool_use_id": event["id"],
                                "is_error": not event["ok"], "content": event["content"],
                            }
                        result.events.append(record)
                        steps.relay(req.on_progress, [record], cwd=turn.cwd)
        return result
