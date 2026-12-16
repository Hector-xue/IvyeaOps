"""通用「命令行智能体」适配器：本机装了的 opencode / Gemini CLI / Qwen Code / Cursor Agent / goose / Amp /
Crush / Droid / Kiro / Aider … 都能接进来（ADR-0081）。

* 一家 = 一条规格（:class:`Spec`）：可执行文件 + 一次性非交互的参数模板（``{prompt}`` 占位）+ 能改文件时额外加的参数
  + 一个「本机版本支持这个参数」的核对词（探测时跑 ``--help`` 看它在不在，**对不上就不算就绪、说清原因**，
  不拿过期的预设去硬跑）；
* :data:`PRESETS` 是常见几家的预设；用户也能在系统配置里自己填一条（命令模板），存 ``hub_settings.custom_agents``；
* 启用的那几条由 registry 注册成正式的智能体（id 前缀 ``x-``），名册 / Bot / 全局智能体都能用；
* 能力：写字 + 带工具（它们自己的工具）；不声明看图 / 续聊 / 逐步审批 / 插话（命令行一次性模式做不到）——
  调用方按能力分流，不按名字。

提示词很长时（Linux 单个参数上限 128KB）写进工作目录里的一个文件，参数里只放「先读这个文件」。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Optional

from app.core.proc import no_window_kwargs

from .cli_stream import CliRun, build_env
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
    report_progress,
)

logger = logging.getLogger("ivyea.services.agent_backends.custom_cli")

ID_PREFIX = "x-"
SETTING_KEY = "custom_agents"
#: 参数里直接放的提示词最多多少字节，再长就落文件
ARG_PROMPT_MAX = 60_000
PROMPT_FILE = ".ivyea-task.md"
_CAPS = Capabilities(text=True, vision=False, tools=True, sessions=False, permissions=False,
                     questions=False, rewind=False, inject=False, native_skills=False)


@dataclass(frozen=True)
class Spec:
    key: str                         # 预设键 / 用户起的名字（小写字母数字和 -）
    label: str
    bin: str
    args: tuple[str, ...]            # 含 {prompt}
    write_args: tuple[str, ...] = ()
    check: str = ""                  # --help 里必须出现的词（核对预设参数还对得上本机版本）
    home: str = ""                   # 官网 / 安装说明
    env_allow: tuple[str, ...] = field(default_factory=tuple)

    @property
    def id(self) -> str:
        return ID_PREFIX + self.key


#: 常见几家的一次性非交互用法（2026-12 各家官方文档里的写法；探测时按 check 核对本机版本）
PRESETS: dict[str, Spec] = {s.key: s for s in (
    Spec("gemini", "Gemini CLI", "gemini", ("-p", "{prompt}"), ("--yolo",), "--prompt",
         "https://github.com/google-gemini/gemini-cli", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    Spec("qwen", "Qwen Code", "qwen", ("-p", "{prompt}"), ("--yolo",), "--prompt",
         "https://github.com/QwenLM/qwen-code", ("DASHSCOPE_API_KEY", "OPENAI_API_KEY")),
    Spec("opencode", "opencode", "opencode", ("run", "{prompt}"), (), "run",
         "https://opencode.ai", ()),
    Spec("cursor", "Cursor Agent", "cursor-agent", ("-p", "{prompt}", "--output-format", "text"), ("--force",), "--print",
         "https://cursor.com/cli", ("CURSOR_API_KEY",)),
    Spec("goose", "goose", "goose", ("run", "-t", "{prompt}"), (), "run",
         "https://block.github.io/goose", ()),
    Spec("amp", "Amp", "amp", ("-x", "{prompt}"), ("--dangerously-allow-all",), "--execute",
         "https://ampcode.com", ("AMP_API_KEY",)),
    Spec("crush", "Crush", "crush", ("run", "{prompt}"), (), "run",
         "https://github.com/charmbracelet/crush", ()),
    Spec("droid", "Droid", "droid", ("exec", "{prompt}"), ("--auto", "high"), "exec",
         "https://factory.ai", ("FACTORY_API_KEY",)),
    Spec("kiro", "Kiro CLI", "kiro-cli", ("chat", "--no-interactive", "{prompt}"), ("--trust-all-tools",), "--no-interactive",
         "https://kiro.dev", ()),
    Spec("aider", "Aider", "aider", ("--message", "{prompt}", "--no-pretty"), ("--yes-always",), "--message",
         "https://aider.chat", ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")),
)}

_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")


def spec_from_dict(d: dict) -> Optional[Spec]:
    """配置里的一条 → Spec。预设只存 ``{preset, enabled}``；自定义存全量。读不成返回 None。"""
    if not isinstance(d, dict):
        return None
    preset = PRESETS.get(str(d.get("preset") or ""))
    if preset:
        return preset
    key = str(d.get("key") or "").strip().lower()
    args = [str(a) for a in d.get("args") or [] if str(a)]
    if not _KEY.match(key) or not d.get("bin") or "{prompt}" not in args:
        return None
    return Spec(key=key, label=str(d.get("label") or key)[:40], bin=str(d["bin"]).strip(), args=tuple(args),
                write_args=tuple(str(a) for a in d.get("write_args") or [] if str(a)), check=str(d.get("check") or ""))


def configured(raw: object) -> list[Spec]:
    """系统配置里**启用了**的几条（重复 key 只留第一条）。"""
    out: dict[str, Spec] = {}
    for d in raw if isinstance(raw, list) else []:
        if isinstance(d, dict) and d.get("enabled", True):
            s = spec_from_dict(d)
            if s and s.key not in out:
                out[s.key] = s
    return list(out.values())


def build_argv(spec: Spec, binary: str, prompt: str, *, write: bool) -> list[str]:
    """参数模板 → argv。纯函数。"""
    argv = [binary]
    for a in spec.args:
        argv.append(a.replace("{prompt}", prompt) if "{prompt}" in a else a)
    if write:
        argv += list(spec.write_args)
    return argv


def help_ok(spec: Spec, help_text: str) -> bool:
    return not spec.check or spec.check in (help_text or "")


def find(spec: Spec) -> Optional[str]:
    from .locate import find_executable
    p = Path(spec.bin).expanduser()
    if p.is_absolute():
        return str(p) if p.is_file() and os.access(p, os.X_OK) else None
    return find_executable(spec.bin)


def probe(spec: Spec) -> Detection:
    """装没装 + 版本 + 预设参数对不对得上。"""
    det = Detection(id=spec.id, label=spec.label, capabilities=_CAPS)
    binary = find(spec)
    if not binary:
        det.problem, det.problem_kind = f"本机没装 {spec.label}（找不到 {spec.bin}）", "setup"
        det.fix = f"装好后会自动出现：{spec.home}" if spec.home else "装好后会自动出现"
        return det
    det.installed, det.path = True, binary
    env = build_env(binary, allow=spec.env_allow)
    try:
        v = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=15, env=env,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", **no_window_kwargs())
        det.version = (v.stdout or v.stderr).strip().splitlines()[0][:60] if (v.stdout or v.stderr).strip() else ""
        h = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=15, env=env,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", **no_window_kwargs())
        help_text = (h.stdout or "") + (h.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        det.problem, det.problem_kind = f"{spec.label} 跑不起来：{exc}", "other"
        return det
    if not help_ok(spec, help_text):
        det.problem, det.problem_kind = (f"本机这个版本的 {spec.label} 没有 {spec.check} 参数，和预设对不上"
                                         "（升级一下，或者在「自己填命令」里按它现在的用法写）"), "other"
        return det
    det.ready = True
    return det


class CustomCliBackend:
    """一条规格对应的一家。"""

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        self.id = spec.id
        self.label = spec.label

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        return probe(self.spec)

    def _binary(self) -> str:
        b = find(self.spec)
        if not b:
            raise AgentError(self.id, f"本机没装 {self.label}", kind="unavailable")
        return b

    def _prompt_arg(self, prompt: str, cwd: Optional[str]) -> str:
        if len(prompt.encode("utf-8")) <= ARG_PROMPT_MAX or not cwd:
            return prompt[:ARG_PROMPT_MAX // 3] if not cwd and len(prompt.encode("utf-8")) > ARG_PROMPT_MAX else prompt
        p = Path(cwd) / PROMPT_FILE
        p.write_text(prompt, encoding="utf-8")
        return f"完整的任务说明在当前目录的 {PROMPT_FILE} 文件里，先完整读它，然后照着做。做完把结果作为最后的回答输出。"

    async def _run(self, prompt: str, *, cwd: Optional[str], write: bool, timeout: float,
                   on_progress=None) -> str:
        binary = self._binary()
        argv = build_argv(self.spec, binary, self._prompt_arg(prompt, cwd), write=write)
        run = CliRun(self.id, self.label, argv, env=build_env(binary, allow=self.spec.env_allow),
                     cwd=cwd or None, timeout=timeout)
        lines: list[str] = []
        async for line in run.lines():
            lines.append(line)
            report_progress(on_progress, "text", line + "\n")
        text = "\n".join(lines).strip()
        if run.returncode not in (0, None):
            from . import limits
            detail = (run.stderr or text).strip()[-400:]
            if limits.looks_like_limit(detail):
                raise limits.limit_error(self.id, self.label, detail)
            raise AgentError(self.id, f"{self.label} 出错（退出码 {run.returncode}）：{detail}")
        if not text:
            raise AgentError(self.id, f"{self.label} 没有输出任何内容：{run.stderr.strip()[-200:]}")
        return text

    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        prompt = f"{req.system}\n\n{req.prompt}" if req.system else req.prompt
        prompt += "\n\n直接输出成品，不要创建文件、不要运行命令。"
        yield await self._run(prompt, cwd=None, write=False, timeout=req.timeout or 300.0)

    async def run_task(self, req: TaskRequest) -> TaskResult:
        prompt = f"{req.system}\n\n{req.prompt}" if req.system else req.prompt
        text = await self._run(prompt, cwd=req.cwd, write=req.write, timeout=req.timeout or 1800.0,
                               on_progress=req.on_progress)
        return TaskResult(text=text)

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        raise AgentError(self.id, f"{self.label} 不支持看图", kind="unavailable")
        yield ""  # pragma: no cover


def which_installed() -> list[dict]:
    """系统配置页「能接的命令行智能体」：每个预设装没装（只看 PATH，不跑 --help，快）。"""
    return [{"key": s.key, "label": s.label, "bin": s.bin, "home": s.home, "installed": bool(shutil.which(s.bin) or find(s))}
            for s in PRESETS.values()]
