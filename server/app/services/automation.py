"""自动化页：按业务线排的「环节」。

一个环节跑完要给出**结论和能点的动作**，不是一篇文章（结构见 auto_reports/model.py）：
  * 定时环节 —— 背后是 scheduled_tasks 里同名的任务，到点跑 auto_reports 里的引擎（数据由代码算，
    需要判断的地方才问模型）。用户改过提示词的，按他写的交给 Agent；
  * 内置开关（每周广告建议、收信、起草、BI 同步、看板预热）—— 原有的后台循环，这里现读它的真实状态；
  * 常驻监控（ASIN 异动）—— 只展示；
  * 「否词周清理」—— 唯一会写的环节：有店铺范围才建工单，没有就只列候选。

状态统一成五个词：正常 / 试运行 / 未启用 / 已停用 / 异常。
会写的环节启用后默认「试运行」：工单停在「等你确认」；升到「正常」后会尝试自动确认，但**仍然受领星
执行档位约束**，不另开一道可以绕过既有安全闸的口子。

定时任务在后台跑时永远是只读（schedules.run_task_now 写死的安全底线），这里不改它。报告里的按钮由人点，
执行的是存下来的动作，权限走 ivyea_ops_tools（对外动作不从这里执行，广告改动一律先建工单）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from app.core import hub_settings as _hs
from app.core.config import settings

logger = logging.getLogger("ivyea.services.automation")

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


# kind: schedule（定时跑的引擎）/ flag（内置开关）/ watch（常驻监控，只展示）/ neg（否词周清理）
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
     "desc": "监控的 ASIN 价格、排名、评分、评论数变了就记下来。", "requires": ["market"], "link": "/dashboard"},
    {"id": "ad_patrol", "lane": "ads", "kind": "schedule", "name": "每日广告巡检",
     "desc": "ACOS 破位、有花费零成交、预算见底的活动，和烧钱不出单的搜索词，直接建工单。", "requires": ["lingxing"],
     "template": _t("每日广告巡检", "0 9 * * *", "每天 09:00")},
    {"id": "lx_advisory", "lane": "ads", "kind": "flag", "name": "每周广告建议", "flag": "lingxing_auto_enabled",
     "desc": "AI 看一周的活动数据，给调预算、暂停的建议，一键转工单。", "requires": ["ai", "lingxing"],
     "when": "每周一 09:00", "link": "/store?tab=ads&seg=suggest"},
    {"id": "neg_cleanup", "lane": "ads", "kind": "neg", "name": "否词周清理", "writes": True,
     "desc": "规则引擎按 30 天数据找出点击够多却 0 单的词。", "requires": ["lingxing"],
     "when": "每周一 10:00", "link": "/store?tab=tickets"},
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


STATE_WORD = {"normal": "正常", "trial": "试运行", "off": "未启用", "stopped": "已停用", "error": "异常"}
_WINDOW_S = 7 * 86400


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


# ── 小工具 ────────────────────────────────────────────────────────────────────

def _ts(v: Any) -> float:
    """秒级时间戳；ISO 字符串 / 毫秒 / 秒都收。"""
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        x = float(v)
        return x / 1000 if x > 1e12 else x
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _today_start() -> float:
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def _safe(fn: Callable[[], Any], default: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001 —— 一处数据源坏了不拖垮整页
        logger.debug("自动化总览取数失败（旁路）", exc_info=True)
        return default


def _conn_states() -> Dict[str, str]:
    from app.services import connections
    return {i["id"]: i["state"] for i in connections.snapshot()["items"]}


# ── 各类环节的数据 ────────────────────────────────────────────────────────────

def _schedule_tasks(principal: str = "", is_admin: bool = True) -> List[Dict[str, Any]]:
    """和 /api/schedules 同一个口径：非管理员只看得到自己建的任务（任务描述、提示词、运行结果
    里可能有别人的店铺数据）。"""
    from app.services import schedules
    return schedules.list_tasks(principal, is_admin)


def _task_for(step: Dict[str, Any], tasks: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    name = step["template"]["name"]
    # 同名任务可能有好几个（不同用户各建了一个）：优先在跑的那个
    hits = [t for t in tasks if t.get("name") == name]
    hits.sort(key=lambda t: (not t.get("enabled"), -float(t.get("created") or 0)))
    return hits[0] if hits else None


def _run_view(r: Dict[str, Any], *, full: bool = False) -> Dict[str, Any]:
    """一次运行。列表里只给结论和计数，点开才给整份报告。"""
    rep = r.get("report") or None
    failed = r.get("status") == "error"
    text = str(r.get("output") or "")
    head = (rep or {}).get("headline") or (r.get("error") if failed or r.get("status") == "stopped" else _headline(text)) or ""
    v: Dict[str, Any] = {
        "id": r.get("id"), "at": float(r.get("started") or 0), "status": r.get("status"), "trigger": r.get("trigger") or "",
        "seconds": max(0, round(float(r.get("finished") or 0) - float(r.get("started") or 0))) if r.get("finished") else 0,
        "headline": str(head)[:200], "summary": str(head)[:300],
        "verdict": (rep or {}).get("verdict") or ("error" if failed else "ok"),
        "count": len((rep or {}).get("items") or []), "new": int((rep or {}).get("new_count") or 0),
        "session_id": r.get("session_id") or "",
    }
    if full:
        v["report"] = rep
        v["text"] = text if not rep or rep.get("body") is None else (rep.get("body") or ("" if rep.get("items") or rep.get("stats") else text))
        v["error"] = r.get("error") or ""
    return v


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


def _tickets(limit: int = 300) -> List[Dict[str, Any]]:
    from app.services import lingxing_operate
    return _safe(lambda: lingxing_operate.list_tickets(limit=limit), [])


def _runs(task_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    from app.services import schedules
    return _safe(lambda: schedules.list_runs(task_id, limit=limit), [])


def _lx_report(run: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """领星建议的一次运行 → 统一结论。"""
    from app.services.auto_reports import model as m
    if run.get("status") == "failed":
        return m.finish(m.report("error", str(run.get("error") or "跑失败了"), fix="到系统配置检查领星", fix_link="settings:conn:lingxing"), None, {})
    if run.get("status") != "done":
        return None
    items = []
    word = {"decrease_budget": "降预算", "increase_budget": "加预算", "pause": "暂停", "enable": "启用"}
    for n, p in enumerate(run.get("proposals") or []):
        if p.get("action") not in word:
            continue
        cur, new = p.get("current") or {}, p.get("proposed") or {}
        bud = p["action"] in ("decrease_budget", "increase_budget")
        intent = {"op_type": "campaign_budget", "sid": p.get("sid"), "target_id": str(p.get("campaign_id") or ""),
                  "target_name": p.get("campaign_name") or "", "rationale": str(p.get("rationale") or "")[:300]}
        if bud:
            intent.update(new_value=new.get("daily_budget"), cur_value=cur.get("daily_budget"))
        else:
            intent.update(new_state="paused" if p["action"] == "pause" else "enabled", cur_state=cur.get("state"))
        ok = bool(intent["sid"] and intent["target_id"] and (intent.get("new_value") or intent.get("new_state"))) and not p.get("guardrail_flag")
        mt = p.get("metric") or {}
        items.append(m.item(m.key_of("lx", p.get("sid"), p.get("campaign_id"), p["action"]),
                            f"{p.get('campaign_name') or p.get('campaign_id')} · {word[p['action']]}"
                            + (f" {cur.get('daily_budget')} → {new.get('daily_budget')}" if bud else ""),
                            level={"high": "low", "medium": "mid"}.get(str(p.get("risk")), "mid") if n else "high",
                            why=str(p.get("rationale") or "") + (f"　预期：{p['expected_impact']}" if p.get("expected_impact") else "")
                            + (f"　⚠ {p['guardrail_flag']}" if p.get("guardrail_flag") else ""), sort=100 - n,
                            facts=[("花费", m.money(mt.get("spend"))), ("销售额", m.money(mt.get("sales"))), ("ACOS", m.pct(mt.get("acos"), frac=True)),
                                   ("订单", mt.get("orders"))],
                            actions=[m.ticket("建工单", intent)] if ok else []))
    metrics = run.get("metrics") or []
    if not metrics:
        rep = m.report("nodata", f"{len((run.get('scope') or {}).get('sids') or [])} 家店近 7 天没有广告数据",
                       fix="到领星检查这个应用授权了哪些店铺；主力店不在里面，这里就永远是空的")
    else:
        import re
        say = re.sub(r"\s*\[K\d+\]", "", str(run.get("summary") or "")).strip()
        # 模型的总评常是一大段；结论只要一句，整段放全文里
        rep = m.report("act" if items else "ok", f"{len(items)} 个活动建议调整" if items else "看过的活动都不用动", items=items,
                       stats=[("看过活动", len(metrics)), ("建议", len(items))], body=say)
    rep["at"] = _ts(run.get("finished_at") or run.get("started_at"))
    return m.finish(rep, None, muted_of("lx_advisory"))


def _lx_runs(limit: int = 20, full: str = "") -> List[Dict[str, Any]]:
    from app.services import lingxing_automation as auto
    out = []
    for r in _safe(lambda: auto.list_runs(limit=limit), []):
        st = {"done": "done", "failed": "error"}.get(r.get("status"), "running")
        row = {"id": "lx:" + r["id"], "started": _ts(r.get("started_at")), "finished": _ts(r.get("finished_at")), "status": st,
               "trigger": r.get("trigger"), "output": r.get("summary"), "error": r.get("error"), "report": None}
        if full and full == row["id"] or not out:
            rep = _safe(lambda r=r: _lx_report(auto.get_run(r["id"]) or {}), None)
            if rep:
                _restore_done(row["id"], rep)
                row["report"] = rep
        out.append(row)
    return out


def _restore_done(run_id: str, rep: Dict[str, Any]) -> None:
    """不存在 scheduled_runs 里的报告，「点过哪些动作」记在状态文件里。"""
    done = (_load().get("acted") or {}).get(run_id) or {}
    for i in rep["items"]:
        for n, a in enumerate(i["actions"]):
            if f"{i['id']}:{n}" in done:
                a["done_at"] = done[f"{i['id']}:{n}"]


def _facts_report(step_id: str, cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """收信、同步这类没有「一次结论」的环节：现读它的真实状态，说清楚现在怎么样。"""
    from app.services.auto_reports import model as m
    if step_id == "bi_sync":
        from app.services.bi import sync as bi
        from app.services.bi import query
        st = _safe(bi.status, {})
        prog = st.get("progress") or {}
        if not cfg.get("bi_sync_enabled"):
            return None
        s, e = query.parse_range("", "")
        tot = _safe(lambda: query.totals(s, e, None), {})
        cov = st.get("coverage") or {}
        n = len(st.get("stores") or [])
        stats = [("店铺", n), ("最新到", cov.get("max_day") or cov.get("end") or "—"), ("近 30 天销售额", f"{tot.get('amount') or 0:,.0f}"),
                 ("待补", max(0, int(prog.get("total") or 0) - int(prog.get("done") or 0)) if prog.get("running") else 0)]
        if prog.get("last_error") and not prog.get("running"):
            return m.report("error", str(prog["last_error"]), stats=stats, fix="到系统配置检查领星", fix_link="settings:conn:lingxing")
        if n and not tot.get("amount"):
            return m.report("nodata", f"{n} 家店都同步了，但近 30 天一笔销售都没有", stats=stats,
                            fix="到领星检查这个应用授权了哪些店铺；主力店不在里面，这里就永远是空的")
        return m.report("ok", f"{n} 家店的数据都在本机", stats=stats)
    if step_id == "cockpit_sync":
        from app.services import cockpit_sync
        st = _safe(cockpit_sync.status, {})
        res = st.get("last_result") or {}
        if not st.get("enabled") or not res:
            return None
        if not res.get("ok"):
            return m.report("error", str(res.get("error") or "上次预热失败"))
        ads = next((x for x in res.get("steps") or [] if x.get("step") == "ads"), {})
        stats = [("店铺", ads.get("stores", 0)), ("有数据的活动", ads.get("campaigns", 0)), ("异常", ads.get("anomalies", 0)), ("用时", f"{res.get('seconds', 0)} 秒")]
        if not ads.get("campaigns"):
            return m.report("nodata", "预热正常，但这些店最近没有广告数据", stats=stats, notes=["没有在投的广告时可以停掉它，省下领星的接口配额。"])
        return m.report("ok", "广告看板打开就有数", stats=stats)
    if step_id in ("mail_sync", "mail_draft"):
        from app.services import mail_service as mail
        if not mail.is_configured() or not cfg.get("mail_enabled"):
            return None
        st = _safe(lambda: mail.stats(days=7), {})
        err = str((_safe(mail.last_error, {}) or {}).get("text") or "")
        rows = _safe(lambda: mail.list_messages(status="drafted" if step_id == "mail_draft" else "open", kind="buyer", limit=20), [])
        items = [m.item(m.key_of(r["id"]), f"{r.get('category') or '未分类'} · {r.get('summary') or r.get('subject')}"[:120],
                        level="high" if r.get("urgency") == "high" else "mid", why="草稿已写好，等你看过发送" if r.get("status") == "drafted" else "还没回",
                        actions=[m.link("去处理", f"/inbox?mail={r['id']}")], sort=-float(r.get("received_at") or 0)) for r in rows]
        stats = [("近 7 天来信", st.get("received", 0)), ("已分类", st.get("classified", 0)), ("待回", st.get("open", 0)), ("已回", st.get("replied", 0))]
        if err:
            return m.report("error", err, stats=stats, fix="到系统配置检查邮箱", fix_link="settings:conn:mail")
        if step_id == "mail_draft":
            head = f"{len(items)} 封草稿等你看" if items else "没有等你看的草稿"
        else:
            head = f"{st.get('open', 0)} 封没回" if st.get("open") else ("来信都回了" if st.get("received") else "近 7 天没有买家来信")
        return m.finish(m.report("act" if items else "ok", head, items=items, stats=stats), None, {})
    return None


def _cron_text(cron: str, fallback: str) -> str:
    f = (cron or "").split()
    if len(f) != 5 or not (f[0].isdigit() and f[1].isdigit()) or f[2] != "*" or f[3] != "*":
        return cron or fallback
    at = f"{int(f[1]):02d}:{int(f[0]):02d}"
    if f[4] == "*":
        return f"每天 {at}"
    days = "日一二三四五六"
    return "每周" + "、".join(days[int(d)] for d in f[4].split(",")) + f" {at}" if all(d.isdigit() and int(d) < 7 for d in f[4].split(",")) else cron


def _step_view(step: Dict[str, Any], ctx: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    from app.services import auto_reports, schedules
    cfg, conns, k, sid = ctx["cfg"], ctx["conns"], step["kind"], step["id"]
    v: Dict[str, Any] = {
        "id": sid, "lane": step["lane"], "kind": k, "name": step["name"], "desc": step["desc"], "writes": bool(step.get("writes")),
        "link": step.get("link", ""), "when": step.get("when") or (step.get("template") or {}).get("when", ""), "cron": "",
        "done": None, "pending": 0, "last_at": 0.0, "note": "", "blocked": "", "toggle": k in ("schedule", "flag", "neg"),
        "mode": None, "runs": [], "last": None, "running": False, "progress": "", "runnable": False, "task_id": "",
    }
    missing = [c for c in step.get("requires", []) if conns.get(c) == "off"]
    if missing:
        from app.services.connections import NAMES
        v["blocked"] = "先连" + "、".join(NAMES.get(c, c) for c in missing)
    stopped = set((ctx["state"].get("stopped") or {}).keys())
    # 开关类、否词的结论里是全店数据：和 /api/bi、/api/lingxing 一样只给管理员
    private = k in ("flag", "neg") and not ctx["admin"]
    runs: List[Dict[str, Any]] = []
    enabled = False
    if k == "schedule":
        t = _task_for(step, ctx["tasks"])
        if t:
            v["task_id"], v["cron"], enabled = t["id"], t.get("cron", ""), bool(t.get("enabled"))
            v["when"] = _cron_text(t.get("cron", ""), v["when"])
            runs = _runs(t["id"], 20 if detail else 8)
            if not engine_for(t):
                v["note"] = "你改过这个任务的提示词，按你写的交给 Agent 跑。想用内置的算法，停用后删掉这个任务再启用。"
                v["prompt"] = t.get("prompt", "")
        v["state"] = ("normal" if enabled else "stopped") if t else "off"
        v["runnable"] = not v["blocked"]          # 没启用也能先试跑一次，看看有没有用再决定
    elif k == "flag":
        enabled = bool(cfg.get(step["flag"]))
        v["state"] = "normal" if enabled else ("stopped" if sid in stopped else "off")
        v["runnable"] = not v["blocked"] and (sid == "lx_advisory" or (enabled and sid != "mail_draft"))
        if private:
            pass
        elif sid == "lx_advisory":
            runs = _lx_runs(20 if detail else 3)
            from app.services.lingxing_automation import advisory_time
            wd, hh, mm = advisory_time()
            v["when"] = f"每周{'一二三四五六日'[wd]} {hh:02d}:{mm:02d}"
            v["pending"] = sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human" and str(t.get("source") or "").startswith("run:"))
        else:
            rep = _safe(lambda: _facts_report(sid, cfg), None)
            if rep:
                v["last"] = {"id": "", "at": 0, "status": "error" if rep["verdict"] == "error" else "done", "headline": rep["headline"],
                             "verdict": rep["verdict"], "count": len(rep["items"]), "new": 0, "live": True, **({"report": rep} if detail else {})}
            if sid == "bi_sync":
                from app.services.bi import sync as bi
                p = (_safe(bi.status, {}) or {}).get("progress") or {}
                v["last_at"], v["running"] = float(p.get("started_at") or 0), bool(p.get("running"))
                if p.get("running") and p.get("total"):
                    v["progress"] = f"{p.get('done', 0)}/{p['total']}"
            elif sid == "cockpit_sync":
                from app.services import cockpit_sync
                st = _safe(cockpit_sync.status, {})
                v["last_at"], v["running"] = _ts(st.get("last_finished_at")), bool(st.get("running"))
                v["when"] = f"每 {st.get('interval_minutes') or 30} 分钟"
            else:
                from app.services import mail_service as mail
                st = _safe(lambda: mail.stats(days=7), {}) if enabled else {}
                v["pending"] = int(st.get("open") or 0)
                v["last_at"] = float(st.get("last_sync") or 0)
    elif k == "neg":
        enabled = bool((ctx["state"].get("enabled") or {}).get(sid))
        v["mode"] = mode_of(sid)
        v["state"] = (("trial" if v["mode"] == "trial" else "normal") if enabled else ("stopped" if sid in stopped else "off"))
        v["runnable"] = not v["blocked"]
        runs = [] if private else _runs("step:" + sid, 20 if detail else 8)
        v["pending"] = 0 if private else sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human"
                                             and str(t.get("source") or "").startswith("auto:neg_cleanup"))
        if v["mode"] == "normal" and bool(cfg.get("lingxing_operate_require_human", True)):
            v["note"] = ("领星执行档位是「逐项确认」，自动确认会被挡住，工单仍然等你点。"
                         "要真的自动执行，到 系统配置 → 领星 → 高级设置 把档位切到「自主执行」。")
    elif k == "watch":
        enabled = not missing
        v["state"] = "normal" if enabled else "off"
        n = len(ctx["alerts"])
        own = sum(1 for a in ctx["alerts"] if a.get("level") == "warn")
        v["last_at"] = max((float(a.get("ts") or 0) / 1000 for a in ctx["alerts"]), default=0.0)
        v["last"] = {"id": "", "at": v["last_at"], "status": "done", "verdict": "act" if own else "ok", "count": n, "new": 0, "live": True,
                     "headline": f"近 7 天 {n} 处异动" + (f"，{own} 处是自有" if own else "") if n else "近 7 天没有异动"}
    if runs:
        since = time.time() - _WINDOW_S
        v["done"] = sum(1 for r in runs if r.get("status") == "done" and float(r.get("started") or 0) >= since)
        done = [r for r in runs if r.get("status") != "running"]
        v["last"] = _run_view(done[0]) if done else None
        v["last_at"] = float(runs[0].get("started") or 0)
        key = "step:" + sid if k == "neg" else v["task_id"]
        lv = schedules.live(key) if key else None
        v["running"] = bool(lv) or (sid == "lx_advisory" and runs[0].get("status") == "running")
        v["progress"] = (lv or {}).get("progress", "")
        v["stoppable"] = bool(lv)
        if detail:
            v["runs"] = [_run_view(r) for r in runs]
    if detail:
        v["params"] = [{"key": pk, "label": s[0], "value": params_of(sid)[pk], "min": s[2], "max": s[3], "unit": s[4]}
                       for pk, s in (auto_reports.PARAMS.get(sid) or {}).items()]
        v["muted"] = [{"id": i, "title": t} for i, t in muted_of(sid).items()]
    bad = v["last"] and v["last"].get("verdict") == "error" and v["state"] in ("normal", "trial")
    if bad:
        v["state"], v["error"] = "error", v["last"]["headline"]
    if v["state"] == "off" and v["blocked"]:
        v["toggle"] = False
    v["state_word"] = STATE_WORD[v["state"]]
    return v


def _context(principal: str = "", is_admin: bool = True) -> Dict[str, Any]:
    from app.services import inbox_service
    return {
        "admin": is_admin,
        "cfg": {**_hs.load(), "lingxing_operate_require_human": _hs.get("lingxing_operate_require_human")},
        "conns": _safe(_conn_states, {}), "state": _load(), "tickets": _tickets(),
        "tasks": _safe(lambda: _schedule_tasks(principal, is_admin), []),
        "alerts": _safe(inbox_service._alerts, []),  # noqa: SLF001 —— 同一份 ASIN 异动口径
    }


def _custom_views(ctx: Dict[str, Any], detail: str = "") -> List[Dict[str, Any]]:
    """不是从模板建的定时任务：放进「自己写的」一条线，口径和环节一样。"""
    from app.services import schedules
    out = []
    for t in ctx["tasks"]:
        if t.get("name") in TEMPLATE_NAMES:
            continue
        runs = _runs(t["id"], 20 if detail == t["id"] else 5)
        done = [r for r in runs if r.get("status") != "running"]
        last = _run_view(done[0]) if done else None
        state = "normal" if t.get("enabled") else "stopped"
        if last and last["status"] == "error" and t.get("enabled"):
            state = "error"
        lv = schedules.live(t["id"])
        out.append({
            "id": "task:" + t["id"], "lane": "custom", "kind": "custom", "name": t.get("name") or "未命名", "writes": False, "link": "",
            "desc": (t.get("prompt") or "").strip().splitlines()[0][:80] if (t.get("prompt") or "").strip() else "",
            "when": _cron_text(t.get("cron", ""), ""), "cron": t.get("cron", ""), "pending": 0, "note": "", "blocked": "", "toggle": True, "mode": None,
            "done": sum(1 for r in runs if r.get("status") == "done" and float(r.get("started") or 0) >= time.time() - _WINDOW_S),
            "last_at": float(runs[0].get("started") or 0) if runs else 0.0, "last": last, "task_id": t["id"], "prompt": t.get("prompt") or "",
            "state": state, "state_word": STATE_WORD[state], "error": last["headline"] if state == "error" and last else "",
            "running": bool(lv), "progress": (lv or {}).get("progress", ""), "stoppable": bool(lv), "runnable": True,
            "runs": [_run_view(r) for r in runs] if detail == t["id"] else [], "params": [], "muted": [],
        })
    return out


# ── 总览 ────────────────────────────────────────────────────────────────────

def _header(ctx: Dict[str, Any], views: List[Dict[str, Any]], principal: str) -> Dict[str, Any]:
    from app.services import console_sessions
    from app.services import mail_service as mail
    today = _today_start()
    done = sum(1 for v in views if v.get("last") and not v["last"].get("live") and v["last"]["at"] >= today and v["last"]["status"] == "done")
    rows = _safe(lambda: mail.list_messages(kind="buyer", limit=300), [])
    pending_items = {
        "approvals": len(_safe(lambda: console_sessions.pending_approvals(principal, limit=100), [])),
        "tickets": sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human"),
        "mail": sum(1 for r in rows if r.get("status") in mail.OPEN_STATUSES),
    }
    return {
        "running": [{"label": v["name"], "link": "/automation?step=" + v["id"], "progress": v.get("progress") or ""} for v in views if v.get("running")],
        "running_count": sum(1 for v in views if v.get("running")),
        "enabled": sum(1 for v in views if v["state"] in ("normal", "trial", "error") and v["kind"] != "watch"), "done_today": done,
        "act": sum(1 for v in views if (v.get("last") or {}).get("verdict") == "act"),
        "pending": sum(pending_items.values()), "pending_by": pending_items,
    }


_cache: Dict[str, Any] = {"at": 0.0, "data": None, "who": ""}


def overview(principal: str = "", force: bool = False, is_admin: bool = True) -> Dict[str, Any]:
    who = f"{principal}|{int(is_admin)}"
    if not force and _cache["data"] is not None and time.time() - _cache["at"] < 10 and _cache["who"] == who:
        return _cache["data"]
    ctx = _context(principal, is_admin)
    views = [_step_view(s, ctx) for s in STEPS] + _custom_views(ctx)
    data = {
        "lanes": LANES, "steps": views,
        "header": _safe(lambda: _header(ctx, views, principal),
                        {"running": [], "running_count": 0, "enabled": 0, "done_today": 0, "act": 0, "pending": 0, "pending_by": {}}),
        "generated_at": time.time(),
    }
    _cache.update(at=time.time(), data=data, who=who)
    return data


def invalidate() -> None:
    _cache.update(at=0.0, data=None)


def step_detail(step_id: str, principal: str = "", is_admin: bool = True) -> Dict[str, Any]:
    ctx = _context(principal, is_admin)
    if step_id.startswith("task:"):
        tid = step_id[5:]
        for v in _custom_views(ctx, detail=tid):
            if v["task_id"] == tid:
                return v
        raise KeyError(step_id)
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    v = _step_view(step, ctx, detail=True)
    prefix = {"neg_cleanup": "auto:neg_cleanup", "lx_advisory": "run:"}.get(step_id)
    if prefix and is_admin:
        v["pending_items"] = [
            {"title": f"{(t.get('intent') or {}).get('op_label') or '工单'} · "
                      f"{(t.get('intent') or {}).get('target_name') or (t.get('intent') or {}).get('keyword_text') or ''}",
             "link": f"/store?tab=tickets&focus={t.get('id')}", "at": _ts(t.get("created_at"))}
            for t in ctx["tickets"]
            if t.get("status") == "awaiting_human" and str(t.get("source") or "").startswith(prefix)][:20]
    return v


async def live_report(step_id: str) -> Optional[Dict[str, Any]]:
    """常驻监控 / 同步类：打开就现读一份结论。"""
    from app.services import auto_reports
    if step_id in auto_reports.LIVE:
        return await auto_reports.run(step_id, auto_reports.Ctx(), muted_of(step_id))
    return _facts_report(step_id, _hs.load())


def _may_see(task_id: str, principal: str, is_admin: bool) -> bool:
    if is_admin:
        return True
    return any(t["id"] == task_id for t in _schedule_tasks(principal, False))


def run_detail(run_id: str, principal: str = "", is_admin: bool = True) -> Dict[str, Any]:
    from app.services import schedules
    if run_id.startswith("lx:"):
        if not is_admin:
            raise KeyError(run_id)
        row = next((r for r in _lx_runs(50, full=run_id) if r["id"] == run_id), None)
        if not row:
            raise KeyError(run_id)
        return _run_view(row, full=True)
    r = schedules.get_run(run_id)
    if not r or not _may_see(r["task_id"], principal, is_admin):
        raise KeyError(run_id)
    return _run_view(r, full=True)


# ── 动作 ──────────────────────────────────────────────────────────────────────

class StepError(RuntimeError):
    pass


def set_enabled(step_id: str, enabled: bool, principal: str, role: str = "admin") -> Dict[str, Any]:
    from app.services import schedules
    if step_id.startswith("task:"):
        t = schedules.update_task(step_id[5:], enabled=enabled)
        if not t:
            raise KeyError(step_id)
        invalidate()
        return step_detail(step_id)
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    if step["kind"] == "watch":
        raise StepError("这一项没有开关：市场看板里监控了 ASIN，它就一直在记")
    if enabled:
        _check_ready(step)
    if step["kind"] == "schedule":
        t = _task_for(step, _schedule_tasks())
        if t:
            schedules.update_task(t["id"], enabled=enabled)
        elif enabled:
            _ensure_task(step, principal, role, enabled=True)
    elif step["kind"] == "flag":
        _hs.save({step["flag"]: bool(enabled)})
    elif step["kind"] == "neg":
        def _f(d: Dict[str, Any]) -> None:
            d.setdefault("enabled", {})["neg_cleanup"] = bool(enabled)
            if enabled:                                    # 补跑只补启用之后错过的那次
                d.setdefault("enabled_at", {})["neg_cleanup"] = time.time()
            # 新启用默认试运行（维护者 2026-11-29 拍板）；以前升过「正常」的，停用再启用也回到试运行
            if enabled:
                d.setdefault("modes", {})["neg_cleanup"] = "trial"
        _update(_f)

    def _touch(d: Dict[str, Any]) -> None:
        stopped = d.setdefault("stopped", {})
        if enabled:
            stopped.pop(step_id, None)
        else:
            stopped[step_id] = time.time()
    _update(_touch)
    invalidate()
    return step_detail(step_id)


def _check_ready(step: Dict[str, Any]) -> None:
    conns = _safe(_conn_states, {})
    missing = [c for c in step.get("requires", []) if conns.get(c) == "off"]
    if missing:
        from app.services.connections import NAMES
        raise StepError("先在系统配置里连上：" + "、".join(NAMES.get(c, c) for c in missing))


def _ensure_task(step: Dict[str, Any], principal: str, role: str, *, enabled: bool) -> Dict[str, Any]:
    from app.services import schedules
    t = _task_for(step, _schedule_tasks())
    if t:
        return t
    tp = step["template"]
    return schedules.create_task(name=tp["name"], cron=tp["cron"], prompt=tp["prompt"], principal=principal, role=role, enabled=enabled)


def set_mode(step_id: str, mode: str) -> Dict[str, Any]:
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    if not step.get("writes"):
        raise StepError("这一项只读，不改任何数据，没有试运行 / 正常之分")
    if mode not in ("trial", "normal"):
        raise StepError("模式只能是 trial 或 normal")
    _update(lambda d: d.setdefault("modes", {}).__setitem__(step_id, mode))
    invalidate()
    return step_detail(step_id)


def configure(step_id: str, *, at: str = "", weekday: Optional[int] = None, params: Optional[Dict[str, Any]] = None,
              principal: str = "", role: str = "admin") -> Dict[str, Any]:
    """改时间和参数。weekday：0~6 = 周日~周六，None 或 -1 = 每天。"""
    from app.services import auto_reports, schedules
    step = STEP_BY_ID.get(step_id)
    if not step and not step_id.startswith("task:"):
        raise KeyError(step_id)
    if params:
        spec = auto_reports.PARAMS.get(step_id) or {}
        clean: Dict[str, int] = {}
        for k, v in params.items():
            if k not in spec:
                raise StepError(f"没有这个参数：{k}")
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise StepError(f"{spec[k][0]} 要填整数") from None
            if not spec[k][2] <= n <= spec[k][3]:
                raise StepError(f"{spec[k][0]} 要在 {spec[k][2]} 到 {spec[k][3]} 之间")
            clean[k] = n
        _update(lambda d: d.setdefault("params", {}).setdefault(step_id, {}).update(clean))
    if at:
        try:
            hh, mm = (int(x) for x in at.split(":"))
        except ValueError:
            raise StepError("时间写成 08:30 这样") from None
        if not (0 <= hh < 24 and 0 <= mm < 60):
            raise StepError("时间超出范围")
        dow = "*" if weekday is None or weekday < 0 else str(int(weekday) % 7)
        if step_id == "lx_advisory":
            # 页面按 cron 习惯传 0=周日 1=周一 … 6=周六；领星这边存的是 Python 的 0=周一 … 6=周日。
            # 注意 0（周日）是有效值，不能用 `weekday or 1` 当缺省。
            cron_dow = 1 if weekday is None or weekday < 0 else int(weekday) % 7
            _hs.save({"lingxing_auto_hour": hh, "lingxing_auto_minute": mm, "lingxing_auto_weekday": (cron_dow - 1) % 7})
        elif step_id.startswith("task:") or (step and step["kind"] == "schedule"):
            t = schedules.get_task(step_id[5:]) if step_id.startswith("task:") else _ensure_task(step, principal, role, enabled=False)
            if not t:
                raise KeyError(step_id)
            schedules.update_task(t["id"], cron=f"{mm} {hh} * * {dow}")
        else:
            raise StepError("这一项的时间不能改")
    invalidate()
    return step_detail(step_id)


def mute(step_id: str, item_id: str, title: str = "", off: bool = False) -> None:
    """「不再提醒」这一条；off=True 恢复。"""
    def _f(d: Dict[str, Any]) -> None:
        box = d.setdefault("muted", {}).setdefault(step_id, {})
        if off:
            box.pop(item_id, None)
        else:
            box[item_id] = title[:120]
            for k in list(box)[:-200]:
                box.pop(k)
    _update(_f)
    invalidate()


async def do_action(run_id: str, item_id: str, index: int, principal: Dict[str, Any]) -> Dict[str, Any]:
    """点了报告里的一个按钮。执行的是**存下来的**那个动作，不收前端传来的参数。"""
    from app.services import ivyea_ops_tools as tools
    from app.services import lingxing_operate as op
    from app.services import lingxing_service as gw
    from app.services import schedules
    admin = principal.get("role") == "admin"
    if run_id.startswith("lx:"):
        rep = run_detail(run_id, is_admin=admin).get("report")
    else:
        r = schedules.get_run(run_id)
        if not r or not _may_see(r["task_id"], str(principal.get("email") or principal.get("id") or ""), admin):
            raise KeyError(run_id)
        rep = r.get("report")
    it = next((i for i in (rep or {}).get("items") or [] if i["id"] == item_id), None)
    if not it or not 0 <= index < len(it["actions"]):
        raise KeyError(item_id)
    a = it["actions"][index]
    if a.get("done_at"):
        raise StepError("已经做过了")
    if a["type"] == "ticket":
        if not admin:
            raise StepError("建广告工单只有管理员能做")
        try:
            t = await op.create_manual_ticket(dict(a["intent"]), source="auto:report")
        except gw.LingXingError as exc:
            raise StepError(str(exc)) from exc
        done = {"ok": True, "message": "工单已建，过完复核会停在「等你确认」", "link": f"/store?tab=tickets&focus={t['id']}"}
    elif a["type"] == "call":
        res = await tools.call_tool(a["name"], dict(a["args"]), principal)
        if not res.get("ok"):
            raise StepError(str(res.get("detail") or res.get("error") or "没有成功"))
        done = {"ok": True, "message": "做好了"}
    else:
        raise StepError("这个按钮只是跳转")
    a["done_at"] = time.time()
    if run_id.startswith("lx:"):
        _update(lambda d: d.setdefault("acted", {}).setdefault(run_id, {}).__setitem__(f"{item_id}:{index}", a["done_at"]))
    else:
        schedules.save_report(run_id, rep)
    invalidate()
    return {**done, "done_at": a["done_at"]}


async def run_now(step_id: str, principal: str = "", role: str = "admin") -> Dict[str, Any]:
    """立即跑一次（后台），马上返回。没启用的也能先试跑，不会顺手把它启用。"""
    from app.services import schedules
    if step_id.startswith("task:"):
        t = schedules.get_task(step_id[5:])
        if not t:
            raise KeyError(step_id)
        _run_task(t)
        return {"ok": True, "started": True}
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    _check_ready(step)
    if step["kind"] == "schedule":
        _run_task(_ensure_task(step, principal, role, enabled=False))
    elif step_id == "lx_advisory":
        from app.services import lingxing_automation as auto
        if any(r["status"] == "running" and time.time() - r["started"] < 1800 for r in _lx_runs(1)):
            raise StepError("正在跑，等这次跑完")
        auto.start_background_run("manual")
    elif step_id == "mail_sync":
        from app.services import mail_service as mail
        _spawn(mail.run_once(), "auto-run-mail")
    elif step_id == "bi_sync":
        from app.services.bi import sync as bi
        _spawn(bi.sync_once(trigger="manual"), "auto-run-bi")
    elif step_id == "cockpit_sync":
        from app.services import cockpit_sync
        _spawn(cockpit_sync.sync_once(trigger="manual"), "auto-run-cockpit")
    elif step_id == "neg_cleanup":
        if schedules.live("step:neg_cleanup"):
            raise StepError("正在跑，等这次跑完")
        _spawn(asyncio.to_thread(run_neg_cleanup, "manual"), "auto-run-neg")
    else:
        raise StepError("这一项不能手动跑")
    invalidate()
    await asyncio.sleep(0.3)            # 让它真的开始，界面随后一读就是「在跑」
    return {"ok": True, "started": True}


def _run_task(task: Dict[str, Any]) -> None:
    from app.services import schedules
    if schedules.live(task["id"]):
        raise StepError("正在跑，等这次跑完")
    _spawn(asyncio.to_thread(schedules.run_task_now, task, "manual"), f"auto-run-{task['id']}")
    invalidate()


def stop(step_id: str) -> Dict[str, Any]:
    from app.services import schedules
    step = STEP_BY_ID.get(step_id)
    if step_id.startswith("task:"):
        key = step_id[5:]
    elif step and step["kind"] == "schedule":
        key = (_task_for(step, _schedule_tasks()) or {}).get("id", "")
    else:
        key = "step:" + step_id
    if not key or not schedules.stop(key):
        raise StepError("现在没有在跑")
    invalidate()
    return {"ok": True}


_tasks: set = set()


def _spawn(coro, name: str) -> None:
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ── 跑完之后 ─────────────────────────────────────────────────────────────────

def _task_name(step_id: str, task_id: str) -> str:
    from app.services import schedules
    if step_id in STEP_BY_ID:
        return STEP_BY_ID[step_id]["name"]
    return (schedules.get_task(task_id) or {}).get("name") or "定时任务"


def after_report(step_id: str, task_id: str, rep: Dict[str, Any], trigger: str) -> None:
    """定时跑出「有事要处理」才通知。手动跑的人就在屏幕前；没事也通知，三天就被静音了。"""
    invalidate()
    if trigger != "scheduled":
        return
    from app.services import notify
    if rep["verdict"] == "error":
        after_failure(step_id, task_id, rep["headline"], trigger)
    elif rep["verdict"] == "act" and (rep.get("new_count") or not rep.get("gone") and all(i.get("streak", 1) == 1 for i in rep["items"])):
        # 只有新情况才响；昨天那几条还没处理，不用天天重复
        notify.send_sync("automation.report", _task_name(step_id, task_id), rep["headline"], level="warn")


def after_failure(step_id: str, task_id: str, error: str, trigger: str) -> None:
    invalidate()
    if trigger == "scheduled":
        from app.services import notify
        notify.send_sync("job.failed", f"{_task_name(step_id, task_id)}没跑成", error[:200], level="error")


# ── 否词周清理 ────────────────────────────────────────────────────────────────

MAX_NEG_PER_STORE = 20


async def _neg_engine(ctx: Any, muted: Dict[str, Any]) -> Dict[str, Any]:
    """规则引擎找否词候选。

    有写白名单的店：建工单（试运行停在等你确认；正常则尝试自动确认，受领星执行档位约束）。
    没配白名单：只列候选，每条给一个「建工单」按钮 —— 白名单是空的不该等于这个环节跑不了。
    """
    from app.services import lingxing_operate as op
    from app.services.auto_reports import model as m
    from app.services.auto_reports import stores as store_engine
    try:
        store_engine._need_lingxing()      # noqa: SLF001
        scope = [int(s) for s in str(_hs.get("lingxing_scope_stores") or "").replace("，", ",").split(",") if s.strip().isdigit()]
        names = await store_engine.ad_sids()
        sids = scope or list(names)
        if not sids:
            return m.finish(m.report("nodata", "领星里没有开了广告的店"), ctx.prev, muted)
        res = await store_engine.neg_candidates(ctx, sids)
    except m.EngineError as exc:
        return m.report("error", str(exc), fix=exc.fix, fix_link=exc.link)
    negs, errors = res["negs"], list(res["errors"])
    if errors and len(errors) == len(sids):
        return m.report("error", f"{len(sids)} 家店都没跑成：{errors[0]}", fix="到系统配置检查领星", fix_link="settings:conn:lingxing")
    per: Dict[int, int] = {}
    items, payloads = [], []
    for c in negs:
        sid = int(c["sid"])
        per[sid] = per.get(sid, 0) + 1
        mt = c.get("metrics") or {}
        items.append(m.item(m.key_of("neg", sid, c["payload"]["campaign_id"], c["target_name"]), f"「{c['target_name']}」", group=names.get(sid) or f"店铺 {sid}",
                            level="high" if (mt.get("clicks") or 0) >= 30 else "mid", why=c.get("significance") or "", sort=mt.get("spend") or 0,
                            facts=[("点击", mt.get("clicks")), ("花费", m.money(mt.get("spend"))), ("活动", c["payload"]["campaign_id"])],
                            actions=[m.ticket("建否词工单", c["payload"])]))
        if scope and per[sid] <= MAX_NEG_PER_STORE:
            payloads.append(c["payload"])
    tickets: List[str] = []
    if payloads:
        ctx.progress(f"建 {len(payloads)} 张工单")
        r = await op.create_tickets_batch(payloads, source="auto:neg_cleanup")
        tickets = r.get("tickets") or []
        errors += [f"{e.get('target')}：{e.get('error')}" for e in r.get("errors") or []]
        made = {json.dumps(p, sort_keys=True, default=str) for p in payloads}
        for i in items:
            for a in i["actions"]:
                if json.dumps(a["intent"], sort_keys=True, default=str) in made:
                    a["done_at"] = time.time()
    head = f"{len(negs)} 个词点击够多却 0 单" if negs else "没有够格否定的词"
    if tickets:
        head += f"，建了 {len(tickets)} 张工单"
    harvest = [[names.get(int(c["sid"])) or str(c["sid"]), c["target_name"], str((c.get("metrics") or {}).get("orders") or ""),
                m.pct((c.get("metrics") or {}).get("acos"), frac=True), f"{(c.get('harvest') or {}).get('suggested_bid') or ''}"] for c in res["harvest"][:30]]
    rep = m.report("act" if negs else "ok", head, items=items, stats=[("店铺", len(sids)), ("候选", len(negs)), ("工单", len(tickets))],
                   notes=([] if scope else ["没有限定店铺范围，这次只列候选、不自动建工单。要自动建，到 系统配置 → 领星 → 高级设置 填店铺范围。"])
                   + ([f"{len(errors)} 处失败：{errors[0]}"] if errors else []),
                   tables=[{"title": "反过来，这些词出单好，可以加成精准词", "columns": ["店铺", "搜索词", "订单", "ACOS", "建议竞价"], "rows": harvest}] if harvest else [])
    if tickets and mode_of("neg_cleanup") == "normal":
        _spawn(_auto_confirm(tickets), "auto-confirm-neg")
    return m.finish(rep, ctx.prev, muted, limit=60)


def run_neg_cleanup(trigger: str = "scheduled") -> Dict[str, Any]:
    from app.services import schedules
    return schedules.run_engine("step:neg_cleanup", "neg_cleanup", trigger, engine=_neg_engine)


async def _auto_confirm(tids: List[str], timeout_s: int = 600) -> Dict[str, Any]:
    """等工单过完护栏 + 复核，再以「自动化」身份确认。领星档位不是「自主执行」时确认会被挡，
    工单原样留在「等你确认」——这正是要的行为。"""
    from app.services import lingxing_operate as op
    deadline = time.time() + timeout_s
    left = list(tids)
    confirmed, blocked = 0, ""
    while left and time.time() < deadline:
        await asyncio.sleep(10)
        for tid in list(left):
            t = op.get_ticket(tid) or {}
            st = t.get("status")
            if st == "reviewing":
                continue
            left.remove(tid)
            if st != "awaiting_human":
                continue
            try:
                await op.confirm_ticket(tid, decided_by="automation:neg_cleanup")
                confirmed += 1
            except Exception as exc:  # noqa: BLE001
                blocked = str(exc)[:200]
                left.clear()   # 档位挡住了：后面的也一样，不再逐个撞
                break
    invalidate()
    logger.info("否词自动确认 %d 张%s", confirmed, f"，被挡：{blocked}" if blocked else "")
    return {"confirmed": confirmed, "blocked": blocked}


NEG_HOUR = 10


def neg_due(now: datetime, last_fired: str, enabled_at: Optional[float]) -> Optional[str]:
    """本周一 10 点那次该不该跑；该跑返回那次的日期（记进 last_fired），否则 None。

    服务在那个小时停着、或者之后才启动，本周内补跑一次，不用等到下周一。
    已经跑过的（last_fired 不早于本周一）不再跑；本周一 10 点之后才启用的，也不补本周那次。
    """
    monday = (now - timedelta(days=now.weekday())).replace(hour=NEG_HOUR, minute=0, second=0, microsecond=0)
    if now < monday:
        return None
    slot = monday.strftime("%Y-%m-%d")
    if (last_fired or "") >= slot:
        return None
    if enabled_at and enabled_at > monday.timestamp():
        return None
    return slot


async def scheduler_loop() -> None:
    """否词周清理：每周一 10 点跑一次（启用时），错过了本周内补一次。每 20 分钟醒一次看到点没有。"""
    await asyncio.sleep(60)
    while True:
        try:
            st = _load()
            if (st.get("enabled") or {}).get("neg_cleanup"):
                slot = neg_due(datetime.now(), (st.get("last_fired") or {}).get("neg_cleanup") or "",
                               (st.get("enabled_at") or {}).get("neg_cleanup"))
                if slot:
                    _update(lambda d: d.setdefault("last_fired", {}).__setitem__("neg_cleanup", slot))
                    await asyncio.to_thread(run_neg_cleanup, "scheduled")
        except Exception:  # noqa: BLE001
            logger.warning("否词周清理调度出错", exc_info=True)
        await asyncio.sleep(1200)
