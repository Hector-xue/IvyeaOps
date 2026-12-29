"""自动化的「环节目录 + 运行时」：哪些环节、默认参数和静音、自己写的任务怎么收结论、跑完通知谁。

定时任务引擎（schedules）跑环节时要用这些；自动化页（automation）展示和开关环节时也要用。
原来都写在 automation 里，schedules 和 automation 互相 import 绕成循环（2026-12-08 解耦整改，
见 ADR-0062）。现在 schedules / automation 都只往下依赖本模块；本模块不认识它们俩。

跑完之后只拿到任务名，不回查任务表 —— 回查就又依赖 schedules 了，调用方手里本来就有任务。
"""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, List, Optional

from app.core.config import settings


LANES: List[Dict[str, str]] = [
    {"id": "market", "name": "市场与 Listing"},
    {"id": "ads", "name": "广告"},
    {"id": "inventory", "name": "库存"},
    {"id": "service", "name": "客服"},
    {"id": "custom", "name": "自己写的"},
    {"id": "sync", "name": "数据同步"},
]


def _t(name: str, cron: str, when: str) -> Dict[str, str]:
    return {"name": name, "cron": cron, "when": when, "prompt": f"（内置环节：{name}，由 IvyeaOps 取数计算，不用提示词）"}


# kind: schedule（定时跑的引擎）/ flag（内置开关）/ watch（常驻监控，开关是看板的后台每日记录）/ neg（否词周清理）
STEPS: List[Dict[str, Any]] = [
    {"id": "category_scan", "lane": "market", "kind": "schedule", "name": "每日类目机会扫描",
     "desc": "从监控关键词拓展，找搜索在涨、门槛不高的词，和评论很少却卖起来的新面孔。", "requires": ["ai", "market"],
     "template": _t("每日类目机会扫描", "0 8 * * *", "每天 08:00")},
    {"id": "category_weekly", "lane": "market", "kind": "schedule", "name": "每周类目周报",
     "desc": "关键词搜索量、集中度、竞价走势，和竞品、自有 ASIN 一周的变化。", "requires": ["ai", "market"],
     "template": _t("每周类目周报", "0 9 * * 1", "每周一 09:00")},
    {"id": "listing_watch", "lane": "market", "kind": "schedule", "name": "自有 Listing 变动监控",
     "desc": "自己的标题、主图、价格、评分、排名和上次比有没有变。", "requires": ["market"],
     "template": _t("自有 Listing 变动监控", "0 10 * * *", "每天 10:00")},
    {"id": "asin_alert", "lane": "market", "kind": "watch", "name": "ASIN 异动",
     "desc": "每天给市场看板里监控的 ASIN 和大盘记一笔，价格、排名、评分、评论数变了就提出来。不用 AI，每项每天花 1 次数据源调用。",
     "requires": ["market"], "link": "/dashboard", "when": "每天"},
    {"id": "ad_patrol", "lane": "ads", "kind": "schedule", "name": "每日广告巡检",
     "desc": "ACOS 破位、有花费零成交、预算见底的活动，和烧钱不出单的搜索词，直接建工单。", "requires": ["lingxing"],
     "template": _t("每日广告巡检", "0 9 * * *", "每天 09:00")},
    {"id": "lx_advisory", "lane": "ads", "kind": "flag", "name": "每周广告建议", "flag": "lingxing_auto_enabled",
     "desc": "AI 看一周的活动数据，给调预算、暂停的建议，一键转工单。", "requires": ["ai", "lingxing"],
     "when": "每周一 09:00", "link": "/store?tab=ads&seg=suggest"},
    {"id": "neg_cleanup", "lane": "ads", "kind": "neg", "name": "否词周清理", "writes": True,
     "desc": "规则引擎按 30 天数据找出点击够多却 0 单的词。", "requires": ["lingxing"],
     "when": "每周一 10:00", "link": "/store?tab=tickets&source=api"},
    {"id": "stock_alert", "lane": "inventory", "kind": "schedule", "name": "每日库存预警",
     "desc": "快断货、已断货、压库龄的 SKU。", "requires": ["lingxing"],
     "template": _t("每日库存预警", "30 8 * * *", "每天 08:30")},
    {"id": "restock", "lane": "inventory", "kind": "schedule", "name": "补货建议",
     "desc": "每个 SKU 该补多少、最晚哪天发，按头程和安全库存算。", "requires": ["lingxing"],
     "template": _t("补货建议", "0 9 * * 3", "每周三 09:00")},
    {"id": "mail_sync", "lane": "service", "kind": "flag", "name": "买家来信分类", "flag": "mail_enabled",
     "desc": "收亚马逊买家消息，按退换货 / 物流 / 产品问题 / 差评风险分类。", "requires": ["mail"],
     "when": "每 5 分钟", "link": "/inbox?filter=mail"},
    {"id": "mail_draft", "lane": "service", "kind": "flag", "name": "回复起草", "flag": "mail_auto_draft",
     "desc": "新的买家消息自动起草回复，等你改好点发送。", "requires": ["mail", "ai"],
     "when": "收到即起草", "link": "/inbox?filter=mail"},
    {"id": "bi_sync", "lane": "sync", "kind": "flag", "name": "经营分析同步", "flag": "bi_sync_enabled",
     "desc": "每天把领星的销售、广告、利润存到本机。", "requires": ["lingxing"], "when": "每天", "link": "/bi"},
    {"id": "cockpit_sync", "lane": "sync", "kind": "flag", "name": "广告看板预热", "flag": "cockpit_sync_enabled",
     "desc": "后台提前取好广告报表，我的店铺打开就有数。", "requires": ["lingxing"], "when": "每 30 分钟", "link": "/store"},
]
STEP_BY_ID = {s["id"]: s for s in STEPS}
TEMPLATE_NAMES = {s["template"]["name"]: s["id"] for s in STEPS if s.get("template")}

#: 以前模板自带的提示词的开头。老任务里存的是它们，没人改过就走引擎；
#: 改过一个字的说明用户要的是自己那版，原样交给 Agent。
_OLD_PROMPTS = {
    "每日类目机会扫描": "先用 home_list_watch 看我在市场看板里监控了哪些关键词和 ASIN；再对其中的关键词用 deep_keyword_competition 或 market_collect_data（data_source=sorftime）取竞争数据。找出：1）搜索量在涨、头部集中度和评论门槛不高的细分词；2）新进入前 100、评论还少的新品。列出最值得看的 5 个机会，每个写清依据的数字。",
    "每周类目周报": "根据市场看板里我监控的关键词和竞品 ASIN，总结上周的变化：搜索量和类目销量的走势、竞品的价格 / 排名 / 评论数变动、新出现的机会词。最后给出这周值得关注的三件事。只读。",
    "自有 Listing 变动监控": "用 home_list_watch 找出我标为自有（own）的 ASIN，对每个用 market_collect_data（mode=asin）取最新的标题、主图、价格、评分、Buy Box 卖家，和市场看板里的上一次快照比。被改动、被跟卖、Buy Box 丢了的逐条列出，没有变化就只说一句「无变化」。",
    "每日广告巡检": "拉一下我所有店铺昨天的 SP 广告数据，找出：1）花费高但 0 单的关键词和搜索词；2）ACOS 明显高于目标的活动；3）今天上午就快烧完预算的活动。每一条给出可执行的调整建议（否词 / 降竞价 / 调预算）和依据。只读，不要改任何线上数据。",
    "每日库存预警": "检查我所有店铺的 FBA 库存：列出可撑天数不足 21 天的 SKU 和建议补货量，以及库龄超过 180 天、下月仓储费较高的 SKU。按紧急程度排序，每条一句话说明。只读，不要改任何线上数据。",
    "补货建议": "用 store_inventory 取我所有店铺的库存（含在途），用 bi_query 或 store_profit 取近 30 天日均销量。按「目标覆盖 60 天 + 头程 30 天」算每个 SKU 的建议补货量和最晚发货日，只列需要补的，按最晚发货日排序，写清计算用到的数字。",
}
_OLD_TAIL = "取数用 IvyeaOps 的板块工具（ivyea_ops_list_tools / ivyea_ops_call_tool），不要用 MCP。只读，不要改任何线上数据。"


def engine_for(task: Dict[str, Any]) -> str:
    """这个任务走哪个引擎；空串 = 按提示词交给 Agent。"""
    sid = TEMPLATE_NAMES.get(task.get("name") or "", "")
    if not sid:
        return ""
    p = str(task.get("prompt") or "").strip()
    old = _OLD_PROMPTS.get(task["name"], "")
    if p == STEP_BY_ID[sid]["template"]["prompt"] or p in (old, old + _OLD_TAIL):
        return sid
    return ""


#: 自己写的任务：让 Agent 把结论放前面，把能落地的动作列成机器认得的一段
TASK_FORMAT = """

[这是定时任务，没人盯着屏幕。输出要求]
- 第一行就是结论，一句话、50 字以内，直接说有没有事、最要紧的是什么。不要写口径声明、不要复述任务。
- 正文先写要处理的，再写依据；没有要处理的就说没有，不要凑。
- 没取到数据就直说没取到和原因，不要用推测补。
- 需要改动工作台数据的（加监控、建项目、存草稿……），不要说「批准后我再做」，在最后附一段：
```ivyea-actions
[{"label": "按钮上的字，10 字以内", "name": "板块能力名", "args": {}}]
```
  只能写 ivyea_ops_list_tools 里真实存在的能力名和参数；没有就不附。"""


# ── 状态文件：模式 / 停用记录 / 否词周清理的运行记录 ──────────────────────────

_lock = threading.Lock()


def _state_path():
    return settings.data_dir / "automation_state.json"


def _load() -> Dict[str, Any]:
    try:
        d = json.loads(_state_path().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _update(fn: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    with _lock:
        d = _load()
        fn(d)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        p = _state_path()
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
        tmp.replace(p)
        return d


def params_of(step_id: str) -> Dict[str, Any]:
    from app.services import auto_reports
    spec = auto_reports.PARAMS.get(step_id) or {}
    saved = (_load().get("params") or {}).get(step_id) or {}
    return {k: saved.get(k, v[1]) for k, v in spec.items()}


def muted_of(step_id: str) -> Dict[str, Any]:
    return dict((_load().get("muted") or {}).get(step_id) or {})


def mode_of(step_id: str) -> str:
    return str((_load().get("modes") or {}).get(step_id) or "trial")


def _headline(text: str) -> str:
    """没有结构化结论的老记录：取正文第一句像结论的话，不拿「先说明口径」充数。"""
    import re
    for line in text.splitlines():
        t = re.sub(r"^[#>*\-\s\d.、|]+", "", line).replace("**", "").strip()
        if len(t) >= 6 and not t.startswith(("先说明", "说明", "口径", "引用", "---")) and "|" not in t:
            return t[:120]
    return ""


def task_report(text: str, prev: Optional[Dict[str, Any]]) -> tuple[str, Dict[str, Any]]:
    """Agent 写的任务结果 → (正文, 结构化结论)。动作段只认真实存在、允许点的能力。"""
    import re
    from app.services import ivyea_ops_tools as tools
    from app.services.auto_reports import model
    acts: List[Dict[str, Any]] = []
    for raw in re.findall(r"```ivyea-actions\s*(.*?)```", text, re.S):
        try:
            rows = json.loads(raw)
        except ValueError:
            continue
        for a in rows if isinstance(rows, list) else []:
            if not isinstance(a, dict) or not isinstance(a.get("args") or {}, dict):
                continue
            name = str(a.get("name") or "")
            if tools.risk_of(name) in ("R1", "R2") and len(acts) < 10:
                acts.append({**model.call(str(a.get("label") or name)[:20], name, **(a.get("args") or {})),
                             # 按钮上的字是模型写的，真正执行什么由这里说 —— 读过的邮件、网页可能教它写一个假标签
                             "detail": f"{(tools._describe(name) or (name,))[0]}：" + json.dumps(a.get("args") or {}, ensure_ascii=False)[:160]})
    body = re.sub(r"\n*```ivyea-actions.*?```\s*", "\n", text, flags=re.S).strip()
    items = [model.item(model.key_of(a["name"], json.dumps(a["args"], sort_keys=True, ensure_ascii=False)), a["label"], level="mid",
                        why=a["detail"], actions=[a]) for a in acts]
    rep = model.report("act" if items else "ok", _headline(body) or "跑完了", items=items, body=body)
    return body, model.finish(rep, prev, {})


# ── 自动化页总览的短缓存（跑完一次就作废）────────────────────────────────

_cache: Dict[str, Any] = {"at": 0.0, "data": None, "who": ""}

def invalidate() -> None:
    _cache.update(at=0.0, data=None)


# ── 跑完之后 ─────────────────────────────────────────────────────────────────

def _task_name(step_id: str, task_name: str) -> str:
    if step_id in STEP_BY_ID:
        return STEP_BY_ID[step_id]["name"]
    return task_name or "定时任务"


def after_report(step_id: str, task_name: str, rep: Dict[str, Any], trigger: str) -> None:
    """定时跑出「有事要处理」才通知。手动跑的人就在屏幕前；没事也通知，三天就被静音了。"""
    invalidate()
    if trigger != "scheduled":
        return
    from app.services import notify
    if rep["verdict"] == "error":
        after_failure(step_id, task_name, rep["headline"], trigger)
    elif rep["verdict"] == "act" and (rep.get("new_count") or not rep.get("gone") and all(i.get("streak", 1) == 1 for i in rep["items"])):
        # 只有新情况才响；昨天那几条还没处理，不用天天重复
        notify.send_sync("automation.report", _task_name(step_id, task_name), rep["headline"], level="warn")


def after_failure(step_id: str, task_name: str, error: str, trigger: str) -> None:
    invalidate()
    if trigger == "scheduled":
        from app.services import notify
        notify.send_sync("job.failed", f"{_task_name(step_id, task_name)}没跑成", error[:200], level="error")
