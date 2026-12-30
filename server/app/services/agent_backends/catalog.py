"""各家 Agent 的静态资料：id、显示名、可执行文件名、系统配置里的路径键。纯数据，不依赖任何模块。

为什么单独一个文件：locate（找可执行文件）、shared_layer.connect（接入共享层）、各适配器都要
用到「这家叫什么」，若从 registry 取就会绕成环（registry → 适配器 → connect → registry）。
"""
from __future__ import annotations

from typing import NamedTuple


class AgentInfo(NamedTuple):
    id: str
    label: str
    executable: str
    #: 系统配置里手填路径的键；空 = 不支持手填
    path_setting: str
    #: 随 ops 一起打包的那一家（只能有一个）：没选过全局智能体时用它，别家不能看图时由它代看
    builtin: bool = False
    #: 无人值守任务（审计「自动」）首选不可用时，按这个数从小到大找替补；0 = 不当替补
    #: （Hermes / Antigravity 只在用户选了它时用，免得一个没人维护的路径悄悄接手审计）
    fallback_rank: int = 0


AGENTS: dict[str, AgentInfo] = {a.id: a for a in (
    AgentInfo("ivyea", "IvyeaAgent", "ivyea", "", builtin=True, fallback_rank=1),
    AgentInfo("claude", "Claude Code", "claude", "claude_bin", fallback_rank=3),
    AgentInfo("codex", "Codex", "codex", "codex_bin", fallback_rank=2),
    AgentInfo("antigravity", "Antigravity", "agy", "antigravity_bin"),
    AgentInfo("hermes", "Hermes", "hermes", "hermes_bin"),
    AgentInfo("grok", "Grok", "grok", "grok_bin"),
    AgentInfo("dsh", "DeepSeek Harness (DSH)", "dsh", "dsh_bin"),
)}


def label(agent_id: str) -> str:
    info = AGENTS.get(agent_id)
    return info.label if info else agent_id


def builtin_id() -> str:
    """随 ops 打包的那一家的 id。"""
    return next(a.id for a in AGENTS.values() if a.builtin)


def fallback_order() -> list[str]:
    """无人值守任务找替补的顺序（只含肯当替补的那几家）。"""
    return [a.id for a in sorted(AGENTS.values(), key=lambda a: a.fallback_rank) if a.fallback_rank > 0]


# 审计（ASIN / 广告）沿用的老执行器名：只有 IvyeaAgent 叫法不同，存量任务和前端都认 ivyea-agent。
_RUNNER_NAMES = {"ivyea": "ivyea-agent"}


def runner_of(agent_id: str) -> str:
    return _RUNNER_NAMES.get(agent_id, agent_id)


def agent_of(runner: str) -> str:
    """执行器名 → Agent id；不是 Agent（kiro-cli 之类）原样返回。"""
    for agent_id, name in _RUNNER_NAMES.items():
        if name == runner:
            return agent_id
    return runner
