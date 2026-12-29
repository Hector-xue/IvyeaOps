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
    from .business import allow_shared, catalog, handle, resolve, scheduled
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
    available = catalog(row) if row else {}
    if row and row["turn"].summary_only:
        return ("本轮仅可使用已列出的本机 API 历史脱敏汇总。按问题自主选择所需数据，不访问其他来源。"
                "使用真实回执里的起止日期、币种和覆盖天数，未覆盖不等于零。"
                "仅比较日期完整且同口径的指标，注意 source_warning 和 missing_fields，订单项不可当成去重订单。"
                "不从相关性推断因果。无法核实的店铺、商品、库存或收入变化请说明证据不足。"
                "已获汇总无需重查，日趋势按 truncated.paths 选路径并用 next_read 续读，不能与合计重复相加。"
                "任务未结束用 ivyea_ops_task 取原回执。拒绝或无数据时不要换源或重试。")
    business = ("分析本机经营历史按问题选择工具。销售与经营指标用 bi_query，核对来源、店铺、站点、币种和业务日。"
                "沿用追问中已确定的筛选条件。已有可用结果不要重复调用，同一查询的多份回执不能累加。"
                "指定的开始日和结束日用 start、end，sids 用编号字符串，单品用 view=asin 和 q。"
                "用户指定范围不可放宽，拒绝授权或缺数据时不得切换来源、重采或重复试探。"
                "按实际返回的范围、质量、source_warning 和缺失字段回答，只对完整可比的两期做环比。"
                "要解释预计订单毛利率变化时用 bi_margin_diagnosis 分开结构和单品影响，不能把同期变化认定为原因。"
                "pending 用 ivyea_ops_task。明细有 next_query 时原样传回 bi_query，"
                "需看存档时用 ivyea_ops_read_result，按 truncated.paths 选路径，用 next_read 续读。"
                "不可把预览或单页当全量，不重复叠加存档与查询页。"
                "缺日先查 other_currency_coverage，区分报表币种未覆盖与没有记录。按店分别列出两期其他币种覆盖天数，不能拼接、补零或跨币求和。"
                "订单项不是去重订单，毛利金额和毛利率分开，广告归因不代表增量。缺少币种或归因证据时，不能据此提出调价、否词或暂停投放建议。"
                if "bi_query" in available else "")
    if "bi_status" in available:
        business += "仅需核对店铺编号或覆盖时用 bi_status 指定来源，无需传授权版本。"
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
