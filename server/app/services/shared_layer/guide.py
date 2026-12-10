"""写给外部 Agent（非 IvyeaAgent）的共享层用法说明，拼在带工具任务的系统要求后面。

IvyeaAgent 的提示词和工具是一起长出来的，不需要这段；别家拿到的是同一份提示词，
但工具叫法不一样（数据源走直通）、也不知道有共享记忆可查，所以补一段。
"""
from __future__ import annotations

from .datasources import tool_name_hint

_SHARED = ("你接入了 IvyeaOps 共享层（ivyea-ops 这组 MCP 工具）：开始前用 ivyea_memory_search 查一下用户的相关偏好和"
           "以前的结论；政策/规则类问题先查 ivyea_knowledge_search；做专业的事先看 ivyea_skills_list 有没有现成技能；"
           "用户明确要你记住的事用 ivyea_memory_save 记下。这份记忆和知识库所有智能体共用。")


def for_external(system: str, *, skill: str = "") -> str:
    """原要求 + 共享层用法 + 数据源工具叫法（+ 这次对应的技能：点名让它先读）。"""
    try:
        hint = tool_name_hint()
    except Exception:  # noqa: BLE001 —— 说明拼不出来也不能挡任务
        hint = ""
    skill_line = (f"这次任务有现成的技能 {skill}：开始前先用 ivyea_skill_read 读它，按它的流程和输出格式做。"
                  if skill and _shared_skill_exists(skill) else "")
    parts = [p for p in (system.strip(), _SHARED, skill_line, hint) if p]
    return "\n\n".join(parts)


def _shared_skill_exists(name: str) -> bool:
    """只点名共享层真读得到的技能：点名一个不存在的，模型会先去调一次注定失败的工具。"""
    try:
        from app.services import skill_repo
        from app.services.agent_skills import EXPOSED_DOMAINS
        if name.split("/", 1)[0] not in EXPOSED_DOMAINS:
            return False
        skill_repo.get_skill(name)
        return True
    except Exception:  # noqa: BLE001 —— 不存在 / 读不了都按「没有」处理
        return False
