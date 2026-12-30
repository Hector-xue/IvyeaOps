"""每次调用的模型和推理强度。自动选择只读本机目录，不调用模型、不改默认值。"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol, runtime_checkable

from . import locate
from .cli_stream import run_sync
from .protocol import AgentError

LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
BASIC = ("low", "medium", "high")
BOT_CHOICES = ("adaptive", "default", *BASIC, "xhigh", "max")


@dataclass(frozen=True)
class Options:
    """models 只列可在本次调用覆盖的同引擎模型，levels 对应当前默认模型。"""
    levels: tuple[str, ...] = ()
    current: str = ""
    models: dict[str, tuple[str, ...]] = field(default_factory=dict)
    fast: str = ""
    standard: str = ""
    default_effort: str = ""

    def public(self) -> dict[str, Any]:
        return {"levels": list(self.levels), "models": {k: list(v) for k, v in self.models.items()},
                "current": self.current, "default_effort": self.default_effort}


@runtime_checkable
class Tunable(Protocol):
    def tuning(self, selected: str = "", *, task: bool = False) -> Options: ...


def options(backend: Any, selected: str = "", *, task: bool = False) -> Options:
    if isinstance(backend, Tunable):
        return backend.tuning(selected, task=task)
    return Options()


@lru_cache(maxsize=48)
def _flags(agent: str, binary: str, stamp: int) -> str:
    result = run_sync(agent, agent, binary, ["--help"], timeout=5)
    return (result.stdout or "") + (result.stderr or "") if result.returncode == 0 else ""


def cli_levels(agent: str, flag: str, candidates: tuple[str, ...]) -> tuple[str, ...]:
    """旧版没有对应参数就不开放，升级可执行文件后重读。"""
    binary = locate.find(agent)
    if binary:
        try:
            help_text = _flags(agent, binary, os.stat(binary).st_mtime_ns)
            if re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text):
                return candidates
        except (AgentError, OSError):
            pass
    return ()


def effort_args(req: Any, flag: str = "--effort") -> list[str]:
    return [flag, req.reasoning_effort] if req.reasoning_effort else []


def difficulty(text: str, *, write: bool = False, retry: bool = False,
               dependencies: int = 0, checks: int = 0, material: bool = False) -> tuple[str, str]:
    """只判断用户的目标和卡片结构。系统提示、历史回放和工具说明不影响难度。"""
    text = text.strip().lower()
    if retry:
        return "high", "返工或再次尝试"
    if write or dependencies >= 2 or checks >= 4 or len(text) >= 600:
        return "high", "涉及写入、多项依赖或较多验收要求"
    if re.search(r"可行性|怎么实现|如何实现|如何设计|技术选型|多端|跨平台|多台电脑|多机协作|"
                 r"feasibility|cross.platform|how (?:does|would|can) .*?(?:work|implement)", text):
        return "high", "需要核实实现方式与可行性"
    if re.search(r"排查|诊断|根因|归因|审计|全面|重构|架构|复杂|交叉|多步|对账|策略|权衡|推导|修复|优化|深度|"
                 r"debug|audit|refactor|root cause|architect|multi.step|troubleshoot", text):
        return "high", "需要分析、推导或验证"
    if not material and not dependencies and checks <= 1 and len(text) <= 100 and re.search(
            r"翻译|改写|提取|摘录|转成|格式化|去重|一句话|列出|打招呼|^你好|^谢谢|^hi\b|^hello\b|translate|extract|reformat", text):
        return "low", "简短的查询或文字处理"
    return "medium", "常规任务"


def chat_signals(payload: dict[str, Any]) -> dict[str, bool]:
    return {"write": bool(payload.get("goal_mode")), "material": bool(payload.get("attachments"))}


def resolve(backend: Any, preference: str, text: str, *, model: str = "", bot: bool = False,
            task: bool = False, lead: bool = False, **signals: Any) -> dict[str, str]:
    """手选对话必须精确匹配。跨引擎工作单取可用的相邻档，并明确记录差异。"""
    choices = options(backend, task=task)
    if model and model not in choices.models:
        raise AgentError(backend.id, "该模型不在当前智能体的可选清单中，请重新选择。")
    target = preference
    reason = "手动指定"
    if preference == "adaptive":
        target, reason = difficulty(text, **signals)
        if lead and choices.current:
            # 主持讨论/拆解沿用用户选定的型号。自适应只调推理档，不把它换成目录里的轻量型号。
            if (target == "high" and choices.default_effort in choices.levels
                    and LEVELS.index(choices.default_effort) > LEVELS.index(target)):
                target = choices.default_effort
                reason += "，沿用已配置的更高档位"
        elif bot and not model:
            candidate = {"low": choices.fast, "medium": choices.standard}.get(target, "")
            if candidate in choices.models and target in choices.models[candidate]:
                model = candidate
    elif preference in ("", "default"):
        target, reason = "", "跟随智能体默认设置"
    if lead and not model and choices.current in choices.models:
        model = choices.current
    levels = choices.models[model] if model else choices.levels
    if lead and preference in ("", "default") and choices.default_effort in levels:
        target = choices.default_effort
    if target and target not in levels:
        if (not bot and preference != "adaptive") or target not in LEVELS:
            raise AgentError(backend.id, "当前模型不支持所选推理档位，请重新选择。")
        if not levels:
            if not bot:
                raise AgentError(backend.id, "当前模型不支持调整推理档位，请使用默认档。")
            target, reason = "", f"{reason}，该引擎未提供可调档位，沿用默认"
        else:
            nearest = min(levels, key=lambda level: abs(LEVELS.index(level) - LEVELS.index(target)))
            reason += f"，该模型不支持 {target}，使用 {nearest}"
            target = nearest
    return {"model": model, "reasoning_effort": target, "reason": reason,
            "display_model": model or choices.current or "默认模型"}
