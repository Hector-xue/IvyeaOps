"""五家 Agent 的静态资料：id、显示名、可执行文件名、系统配置里的路径键。纯数据，不依赖任何模块。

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


AGENTS: dict[str, AgentInfo] = {a.id: a for a in (
    AgentInfo("ivyea", "IvyeaAgent", "ivyea", ""),
    AgentInfo("claude", "Claude Code", "claude", "claude_bin"),
    AgentInfo("codex", "Codex", "codex", "codex_bin"),
    AgentInfo("antigravity", "Antigravity", "agy", "antigravity_bin"),
    AgentInfo("hermes", "Hermes", "hermes", "hermes_bin"),
)}


def label(agent_id: str) -> str:
    info = AGENTS.get(agent_id)
    return info.label if info else agent_id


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
