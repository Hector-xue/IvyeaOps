"""写给外部 Agent（非 IvyeaAgent）的共享层用法说明，拼在带工具任务的系统要求后面。

IvyeaAgent 的提示词和工具是一起长出来的，不需要这段；别家拿到的是同一份提示词，
但工具叫法不一样（数据源走直通）、也不知道有共享记忆可查，所以补一段。
"""
from __future__ import annotations

from .datasources import tool_name_hint

_SHARED = ("你接入了 IvyeaOps 共享层（ivyea-ops 这组 MCP 工具）：开始前用 ivyea_memory_search 查一下用户的相关偏好和"
           "以前的结论；政策/规则类问题先查 ivyea_knowledge_search；做专业的事先看 ivyea_skills_list 有没有现成技能；"
           "仅当工具可用且用户明确要求时用 ivyea_memory_save 记下。这份记忆和知识库所有智能体共用。")


def for_external(system: str, *, skill: str = "") -> str:
    """原要求 + 共享层用法 + 数据源工具叫法（+ 这次对应的技能：点名让它先读）。"""
    from .business import allow_shared, handle, resolve, scheduled
    key = handle()
    row = resolve(key) if key else None

    def visible(name: str) -> bool:
        return key is None or bool(row and allow_shared(row, name))

    try:
        hint = tool_name_hint() if visible("ivyea_datasource_call") else ""
    except Exception:  # noqa: BLE001 —— 说明拼不出来也不能挡任务
        hint = ""
    skill_line = (f"这次任务有现成的技能 {skill}：开始前先用 ivyea_skill_read 读它，按它的流程和输出格式做。"
                  if skill and visible("ivyea_skill_read") and _shared_skill_exists(skill) else "")
    business = ("经营分析优先核对授权数据仓的来源、店铺、站点、币种、业务日与缺失字段。"
                "以工具实际返回的范围为准，先检查质量及分页，pending 用 ivyea_ops_task，"
                "truncated 用 ivyea_ops_read_result，未读完整不得推算合计。"
                "缺日先查 other_currency_coverage，区分报表币种未覆盖与没有记录。按店分别列出两期其他币种覆盖天数，不能拼接、补零或跨币求和。"
                "订单项不是去重订单，毛利金额和毛利率分开，广告归因不代表增量。缺少币种或归因证据时，不能据此提出调价、否词或暂停投放建议。"
                if handle() else "")
    if scheduled():
        limit = "定时任务只能读已授权的本地报表。没有数据时说明缺口，不补采。"
        if skill:
            limit += "此授权无法读取指定技能，请说明未使用该技能。"
        return "\n\n".join((system.strip(), business, limit))
    shared = _SHARED
    if key is not None:
        shared = "只用本轮实际列出的工具。只说明影响结论的缺口，用业务语言说明缺少什么证据，不列无关的内部工具名。"
        if visible("ivyea_memory_search"):
            shared += "按需用 ivyea_memory_search 查偏好，用 ivyea_knowledge_search 查知识。"
        if visible("ivyea_skills_list"):
            shared += "用 ivyea_skills_list 查适用技能。"
        if row and row["turn"].write and visible("ivyea_memory_save"):
            shared += "只有用户明确要求才用 ivyea_memory_save。"
    parts = [p for p in (system.strip(), shared, business, skill_line, hint) if p]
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
