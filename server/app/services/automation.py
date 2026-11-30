"""自动化页：按业务线排的「环节」——每个环节是一样已经存在的自动化能力。

环节不是新造的执行引擎，而是把散在各处的东西收到一张图上：
  * 定时任务模板（每日广告巡检、库存预警……）—— 背后是 scheduled_tasks 里**同名**的任务；
  * 内置后台循环（领星自动建议、BI 同步、驾驶舱预热、买家来信收信 / 起草）—— 背后是一个开关；
  * 作业（Listing 套图）和常驻监控（ASIN 异动）—— 只展示，不在这里开关；
  * 「否词周清理」—— 唯一会改真实数据的环节：规则引擎出否词候选 → 建领星工单。

状态统一成五个词：正常 / 试运行 / 未启用 / 已停用 / 异常。
  * 只读的环节（报告、预警、同步、分类）启用即「正常」——它们不改任何东西，没有「试运行」可言；
  * 会写的环节（目前只有否词周清理）启用后默认「试运行」：工单停在「等你确认」；
    升到「正常」后会尝试自动确认，但**仍然受领星执行档位约束**——档位是「逐项确认」时
    自动确认会被挡住、工单照样等人点。不另开一道可以绕过既有安全闸的口子。

定时任务在后台跑时永远是只读（schedules.run_task_now 写死的安全底线），这里不改它。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from app.core import hub_settings as _hs
from app.core.config import settings

logger = logging.getLogger("ivyea.services.automation")

# 和定时任务页原来的模板一样：只读，prompt 里点名能用的板块工具——定时任务以计划模式跑，
# MCP 调用在计划模式下会被拒，取数只能走 IvyeaOps 自己的板块工具（ivyea_ops_call_tool）。
_TOOLS_HINT = "取数用 IvyeaOps 的板块工具（ivyea_ops_list_tools / ivyea_ops_call_tool），不要用 MCP。只读，不要改任何线上数据。"

LANES: List[Dict[str, str]] = [
    {"id": "research", "name": "选品调研"},
    {"id": "listing", "name": "上架 Listing"},
    {"id": "ads", "name": "广告"},
    {"id": "inventory", "name": "库存补货"},
    {"id": "service", "name": "售后客服"},
    {"id": "supply", "name": "采购发货"},
    {"id": "custom", "name": "自定义任务"},
    {"id": "sync", "name": "数据同步"},
]

# kind: schedule（定时任务模板）/ flag（内置开关）/ job（作业，只展示）/ watch（常驻监控，只展示）
#       / neg（否词周清理）
STEPS: List[Dict[str, Any]] = [
    # ── 选品调研 ──
    {"id": "category_scan", "lane": "research", "kind": "schedule", "name": "每日类目机会扫描",
     "desc": "在你监控的关键词里找搜索量涨、竞争还不高的细分词和新品。", "requires": ["ai", "market"],
     "template": {"name": "每日类目机会扫描", "cron": "0 8 * * *", "when": "每天 08:00", "prompt":
         "先用 home_list_watch 看我在市场看板里监控了哪些关键词和 ASIN；再对其中的关键词用 "
         "deep_keyword_competition 或 market_collect_data（data_source=sorftime）取竞争数据。找出：1）搜索量在涨、"
         "头部集中度和评论门槛不高的细分词；2）新进入前 100、评论还少的新品。列出最值得看的 5 个机会，"
         "每个写清依据的数字。" + _TOOLS_HINT}},
    {"id": "category_weekly", "lane": "research", "kind": "schedule", "name": "每周类目周报",
     "desc": "监控的关键词和竞品上周有什么变化。", "requires": ["ai", "market"],
     "template": {"name": "每周类目周报", "cron": "0 9 * * 1", "when": "每周一 09:00", "prompt":
         "根据市场看板里我监控的关键词和竞品 ASIN，总结上周的变化：搜索量和类目销量的走势、竞品的价格 / 排名 / "
         "评论数变动、新出现的机会词。最后给出这周值得关注的三件事。只读。"}},
    {"id": "keyword_trend", "lane": "research", "kind": "schedule", "name": "关键词趋势周报",
     "desc": "核心关键词的搜索量、点击集中度、广告竞价走势。", "requires": ["ai", "market"],
     "template": {"name": "关键词趋势周报", "cron": "30 9 * * 1", "when": "每周一 09:30", "prompt":
         "用 home_list_watch 找到我监控的关键词，逐个用 deep_keyword_competition 取最新数据，和上周对比：搜索量、"
         "前三 ASIN 点击占比、建议竞价的变化。标出涨得最快和跌得最快的各 3 个词，并说明对广告预算的含义。" + _TOOLS_HINT}},
    # ── 上架 ──
    {"id": "listing_jobs", "lane": "listing", "kind": "job", "name": "Listing 套图作业",
     "desc": "采集、文案、整套主图在后台跑，完成后在 Listing 工作台交付。", "requires": ["ai"], "link": "/listing"},
    {"id": "listing_watch", "lane": "listing", "kind": "schedule", "name": "自有 Listing 变动监控",
     "desc": "标题、主图、价格、Buy Box 被改或被跟卖时提醒。", "requires": ["ai", "market"],
     "template": {"name": "自有 Listing 变动监控", "cron": "0 10 * * *", "when": "每天 10:00", "prompt":
         "用 home_list_watch 找出我标为自有（own）的 ASIN，对每个用 market_collect_data（mode=asin）取最新的标题、"
         "主图、价格、评分、Buy Box 卖家，和市场看板里的上一次快照比。被改动、被跟卖、Buy Box 丢了的逐条列出，"
         "没有变化就只说一句「无变化」。" + _TOOLS_HINT}},
    # ── 广告 ──
    {"id": "ad_patrol", "lane": "ads", "kind": "schedule", "name": "每日广告巡检",
     "desc": "找出昨天花费高、没出单、超预算的活动和词。", "requires": ["ai", "lingxing"],
     "template": {"name": "每日广告巡检", "cron": "0 9 * * *", "when": "每天 09:00", "prompt":
         "拉一下我所有店铺昨天的 SP 广告数据，找出：1）花费高但 0 单的关键词和搜索词；2）ACOS 明显高于目标的活动；"
         "3）今天上午就快烧完预算的活动。每一条给出可执行的调整建议（否词 / 降竞价 / 调预算）和依据。只读，不要改任何线上数据。"}},
    {"id": "lx_advisory", "lane": "ads", "kind": "flag", "name": "领星自动建议", "flag": "lingxing_auto_enabled",
     "desc": "每周按广告数据出调预算 / 暂停建议，可一键转成工单。", "requires": ["ai", "lingxing"],
     "when": "每周一 09:00", "link": "/store?tab=ads"},
    {"id": "neg_cleanup", "lane": "ads", "kind": "neg", "name": "否词周清理", "writes": True,
     "desc": "规则引擎找出点击够多却 0 单的词，建否词工单。", "requires": ["lingxing"],
     "when": "每周一 10:00", "link": "/store?tab=tickets"},
    # ── 库存 ──
    {"id": "stock_alert", "lane": "inventory", "kind": "schedule", "name": "每日库存预警",
     "desc": "快断货、该补货、压库龄的 SKU。", "requires": ["ai", "lingxing"],
     "template": {"name": "每日库存预警", "cron": "30 8 * * *", "when": "每天 08:30", "prompt":
         "检查我所有店铺的 FBA 库存：列出可撑天数不足 21 天的 SKU 和建议补货量，以及库龄超过 180 天、下月仓储费较高的 SKU。"
         "按紧急程度排序，每条一句话说明。只读，不要改任何线上数据。"}},
    {"id": "restock", "lane": "inventory", "kind": "schedule", "name": "补货建议",
     "desc": "按库存和近 30 天销量算每个 SKU 该补多少、什么时候发。", "requires": ["ai", "lingxing"],
     "template": {"name": "补货建议", "cron": "0 9 * * 3", "when": "每周三 09:00", "prompt":
         "用 store_inventory 取我所有店铺的库存（含在途），用 bi_query 或 store_profit 取近 30 天日均销量。"
         "按「目标覆盖 60 天 + 头程 30 天」算每个 SKU 的建议补货量和最晚发货日，只列需要补的，按最晚发货日排序，"
         "写清计算用到的数字。" + _TOOLS_HINT}},
    # ── 售后 ──
    {"id": "mail_sync", "lane": "service", "kind": "flag", "name": "买家来信分类", "flag": "mail_enabled",
     "desc": "收亚马逊买家消息，按退换货 / 物流 / 产品问题 / 差评风险分类。", "requires": ["mail"],
     "when": "每 5 分钟", "link": "/inbox?filter=mail"},
    {"id": "mail_draft", "lane": "service", "kind": "flag", "name": "回复起草", "flag": "mail_auto_draft",
     "desc": "新的买家消息自动起草回复，等你改好点发送。", "requires": ["mail", "ai"],
     "when": "收到即起草", "link": "/inbox?filter=mail"},
    {"id": "asin_alert", "lane": "service", "kind": "watch", "name": "ASIN 异动",
     "desc": "监控的 ASIN 评分、排名、价格变了就提醒。", "requires": ["market"], "link": "/dashboard"},
    # ── 数据同步 ──
    {"id": "bi_sync", "lane": "sync", "kind": "flag", "name": "经营分析同步", "flag": "bi_sync_enabled",
     "desc": "每天把领星的销售、广告、利润存到本机。", "requires": ["lingxing"], "when": "每天", "link": "/bi"},
    {"id": "cockpit_sync", "lane": "sync", "kind": "flag", "name": "广告看板预热", "flag": "cockpit_sync_enabled",
     "desc": "后台提前取好广告报表，我的店铺打开就有数。", "requires": ["lingxing"], "when": "每 30 分钟", "link": "/store"},
]
STEP_BY_ID = {s["id"]: s for s in STEPS}
TEMPLATE_NAMES = {s["template"]["name"]: s["id"] for s in STEPS if s.get("template")}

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


def _runs_view(task_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    from app.services import schedules
    out = []
    for r in schedules.list_runs(task_id, limit=limit):
        out.append({"at": float(r.get("started") or 0), "status": r.get("status"),
                    "summary": (r.get("error") if r.get("status") == "error" else r.get("output") or "")[:300],
                    "trigger": r.get("trigger") or ""})
    return out


def _tickets(limit: int = 300) -> List[Dict[str, Any]]:
    from app.services import lingxing_operate
    return _safe(lambda: lingxing_operate.list_tickets(limit=limit), [])


def _neg_runs() -> List[Dict[str, Any]]:
    return list((_load().get("runs") or {}).get("neg_cleanup") or [])


def _step_view(step: Dict[str, Any], ctx: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    """一张卡要的全部东西：state / done / pending / last_at / note / when / blocked。"""
    now = time.time()
    since = now - _WINDOW_S
    cfg = ctx["cfg"]
    conns = ctx["conns"]
    v: Dict[str, Any] = {
        "id": step["id"], "lane": step["lane"], "kind": step["kind"], "name": step["name"],
        "desc": step["desc"], "writes": bool(step.get("writes")), "link": step.get("link", ""),
        "when": step.get("when") or (step.get("template") or {}).get("when", ""),
        "done": None, "pending": 0, "last_at": 0.0, "note": "", "blocked": "", "toggle": step["kind"] in ("schedule", "flag", "neg"),
        "mode": None, "runs": [],
    }
    missing = [c for c in step.get("requires", []) if conns.get(c) == "off"]
    if missing:
        from app.services.connections import NAMES
        v["blocked"] = "先连" + "、".join(NAMES.get(c, c) for c in missing)
    touched = set((ctx["state"].get("stopped") or {}).keys())

    enabled = False
    error = ""
    k = step["kind"]
    if k == "schedule":
        t = _task_for(step, ctx["tasks"])
        v["task_id"] = t["id"] if t else ""
        if t:
            enabled = bool(t.get("enabled"))
            runs = _runs_view(t["id"], limit=50)
            recent = [r for r in runs if r["at"] >= since]
            v["done"] = sum(1 for r in recent if r["status"] == "done")
            if runs:
                v["last_at"] = runs[0]["at"]
                if runs[0]["status"] == "error":
                    error = runs[0]["summary"]
                if runs[0]["status"] == "running":
                    v["running"] = True
            if detail:
                v["runs"] = runs[:10]
                v["prompt"] = t.get("prompt", "")
                v["cron"] = t.get("cron", "")
            v["state"] = "normal" if enabled else "stopped"
        else:
            v["state"] = "off"
    elif k == "flag":
        enabled = bool(cfg.get(step["flag"]))
        v["state"] = "normal" if enabled else ("stopped" if step["id"] in touched else "off")
        if step["id"] == "lx_advisory":
            from app.services import lingxing_automation as auto
            runs = _safe(lambda: auto.list_runs(limit=30), [])
            recent = [r for r in runs if _ts(r.get("started_at")) >= since]
            v["done"] = sum(1 for r in recent if r.get("status") == "done")
            if runs:
                v["last_at"] = _ts(runs[0].get("started_at"))
                if runs[0].get("status") == "failed":
                    error = str(runs[0].get("error") or "")
                if runs[0].get("status") in ("collecting", "analyzing"):
                    v["running"] = True
            v["pending"] = sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human"
                               and str(t.get("source") or "").startswith("run:"))
            if detail:
                v["runs"] = [{"at": _ts(r.get("started_at")), "status": "done" if r.get("status") == "done"
                              else "error" if r.get("status") == "failed" else "running",
                              "summary": (r.get("error") or r.get("summary") or "")[:300],
                              "trigger": r.get("trigger") or ""} for r in runs[:10]]
        elif step["id"] in ("mail_sync", "mail_draft"):
            from app.services import mail_service as mail
            st = _safe(lambda: mail.stats(days=7), {})
            if step["id"] == "mail_sync":
                v["done"] = st.get("classified")
                v["pending"] = int(st.get("open") or 0) + int(st.get("notices_high") or 0)
                v["last_at"] = float(st.get("last_sync") or 0)
                if enabled:
                    error = str((mail.last_error() or {}).get("text") or "")
            else:
                rows = _safe(lambda: mail.list_messages(kind="buyer", limit=300), [])
                v["done"] = sum(1 for r in rows if float(r.get("drafted_at") or 0) >= since)
                v["pending"] = sum(1 for r in rows if r.get("status") == "drafted")
                drafted = [float(r.get("drafted_at") or 0) for r in rows]
                v["last_at"] = max(drafted) if drafted else 0.0
        elif step["id"] == "bi_sync":
            from app.services.bi import sync as bi
            st = _safe(bi.status, {})
            prog = st.get("progress") or {}
            v["last_at"] = float(prog.get("started_at") or 0)
            v["running"] = bool(prog.get("running"))
            if enabled and prog.get("last_error") and not prog.get("running"):
                error = str(prog.get("last_error"))
        elif step["id"] == "cockpit_sync":
            from app.services import cockpit_sync
            st = _safe(cockpit_sync.status, {})
            v["last_at"] = _ts(st.get("last_finished_at"))
            v["running"] = bool(st.get("running"))
            res = st.get("last_result") or {}
            if enabled and res and res.get("ok") is False:
                error = str(res.get("error") or "上次预热失败")
    elif k == "neg":
        runs = _neg_runs()
        enabled = bool((ctx["state"].get("enabled") or {}).get("neg_cleanup"))
        v["mode"] = mode_of("neg_cleanup")
        v["state"] = (("trial" if v["mode"] == "trial" else "normal") if enabled
                      else ("stopped" if "neg_cleanup" in touched else "off"))
        recent = [r for r in runs if float(r.get("at") or 0) >= since]
        v["done"] = sum(int(r.get("created") or 0) for r in recent)
        v["pending"] = sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human"
                           and str(t.get("source") or "").startswith("auto:neg_cleanup"))
        if runs:
            v["last_at"] = float(runs[-1].get("at") or 0)
            if runs[-1].get("status") == "error":
                error = str(runs[-1].get("error") or "")
            v["note"] = str(runs[-1].get("note") or "")
            if runs[-1].get("status") == "running":
                v["running"] = True
        scope = str(cfg.get("lingxing_scope_stores") or "").strip()
        if enabled and not scope:
            error = "领星写白名单是空的，工单都会被护栏拦下：到 系统配置 → 领星 → 高级设置 → 优化参数 里加店铺 SID"
        if v["mode"] == "normal" and bool(cfg.get("lingxing_operate_require_human", True)):
            v["note"] = ("领星执行档位是「逐项确认」，自动确认会被挡住，工单仍然等你点。"
                         "要真的自动执行，到 系统配置 → 领星 → 高级设置 把档位切到「自主执行」。")
        if detail:
            v["runs"] = [{"at": float(r.get("at") or 0), "status": r.get("status"),
                          "summary": r.get("summary") or r.get("error") or "", "trigger": r.get("trigger", "")}
                         for r in reversed(runs[-10:])]
    elif k == "job":
        rows = ctx["listing_jobs"]
        recent = [r for r in rows if float(r.get("updated_at") or 0) >= since]
        v["done"] = sum(1 for r in recent if r.get("status") == "done")
        v["running"] = any(r.get("status") == "running" for r in rows)
        v["last_at"] = max((float(r.get("updated_at") or 0) for r in rows), default=0.0)
        failed = [r for r in recent if r.get("status") in ("failed", "error")]
        enabled = bool(rows)
        v["state"] = "normal" if rows else "off"
        if failed and failed[0] is recent[0]:
            error = str(failed[0].get("error") or "最近一次作业失败")[:200]
    elif k == "watch":
        alerts = ctx["alerts"]
        v["done"] = len(alerts)
        v["last_at"] = max((float(a.get("ts") or 0) / 1000 for a in alerts), default=0.0)
        enabled = not missing
        v["state"] = "normal" if enabled else "off"

    if error and v.get("state") in ("normal", "trial"):
        v["state"] = "error"
        v["error"] = error[:300]
    if v["state"] == "off" and v["blocked"]:
        v["toggle"] = False
    v["state_word"] = STATE_WORD[v["state"]]
    return v


def _listing_jobs() -> List[Dict[str, Any]]:
    import sqlite3
    p = settings.data_dir / "listing.sqlite3"
    if not p.exists():
        return []
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute(
            "SELECT id, kind, status, error, created_at, updated_at FROM listing_jobs "
            "WHERE updated_at >= ? ORDER BY updated_at DESC LIMIT 500", (time.time() - 30 * 86400,))]
    except sqlite3.Error:
        return []
    finally:
        c.close()


def _context(principal: str = "", is_admin: bool = True) -> Dict[str, Any]:
    from app.services import inbox_service
    return {
        "cfg": {**_hs.load(), "lingxing_operate_require_human": _hs.get("lingxing_operate_require_human")},
        "conns": _safe(_conn_states, {}),
        "state": _load(),
        "tasks": _safe(lambda: _schedule_tasks(principal, is_admin), []),
        "tickets": _tickets(),
        "listing_jobs": _safe(_listing_jobs, []),
        "alerts": _safe(inbox_service._alerts, []),  # noqa: SLF001 —— 同一份 ASIN 异动口径
    }


# ── 页头三个数 + 漏斗 ─────────────────────────────────────────────────────────

def _header(ctx: Dict[str, Any], views: List[Dict[str, Any]], principal: str) -> Dict[str, Any]:
    from app.services import console_sessions
    from app.services import mail_service as mail
    from app.services import ivyea_agent_service as agent
    running: List[Dict[str, Any]] = [{"label": v["name"], "link": "/automation?step=" + v["id"]}
                                     for v in views if v.get("running")]
    n_steps = len(running)
    live = _safe(agent.chat_live_sessions, {})
    n_live = len((live or {}).get("sessions") or []) if isinstance(live, dict) else 0
    if n_live:
        running.append({"label": f"任务台 {n_live} 个会话在跑", "link": "/console"})
    today = _today_start()
    done = 0
    for t in ctx["tasks"]:
        done += sum(1 for r in _safe(lambda t=t: _runs_view(t["id"], limit=30), [])
                    if r["status"] == "done" and r["at"] >= today)
    rows = _safe(lambda: mail.list_messages(kind="buyer", limit=300), [])
    done += sum(1 for r in rows if float(r.get("replied_at") or 0) >= today)
    done += sum(1 for r in ctx["listing_jobs"] if r.get("status") == "done" and float(r.get("updated_at") or 0) >= today)
    done += sum(1 for t in ctx["tickets"] if t.get("status") == "executed" and _ts(t.get("created_at")) >= today)
    pending_items = {
        "approvals": len(_safe(lambda: console_sessions.pending_approvals(principal, limit=100), [])),
        "tickets": sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human"),
        "mail": sum(1 for r in rows if r.get("status") in mail.OPEN_STATUSES),
    }
    return {"running": running, "running_count": n_steps + n_live,
            "done_today": done, "pending": sum(pending_items.values()), "pending_by": pending_items}


def _funnels(ctx: Dict[str, Any], views: Dict[str, Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    from app.services import mail_service as mail
    since = time.time() - _WINDOW_S
    out: Dict[str, List[Dict[str, Any]]] = {}
    tk = [t for t in ctx["tickets"] if _ts(t.get("created_at")) >= since]
    patrol = views.get("ad_patrol", {}).get("done") or 0
    ads = [
        {"label": "巡检", "value": patrol},
        {"label": "建议 / 候选", "value": (views.get("lx_advisory", {}).get("done") or 0)
            + (views.get("neg_cleanup", {}).get("done") or 0)},
        {"label": "待确认工单", "value": sum(1 for t in ctx["tickets"] if t.get("status") == "awaiting_human")},
        {"label": "已执行", "value": sum(1 for t in tk if t.get("status") == "executed")},
    ]
    if any(x["value"] for x in ads):
        out["ads"] = ads
    jobs = [r for r in ctx["listing_jobs"] if float(r.get("updated_at") or 0) >= since]
    listing = [
        {"label": "作业", "value": len(jobs)},
        {"label": "完成", "value": sum(1 for r in jobs if r.get("status") == "done")},
        {"label": "出图", "value": sum(1 for r in jobs if r.get("kind") in ("render_image", "render_set")
                                      and r.get("status") == "done")},
        {"label": "失败", "value": sum(1 for r in jobs if r.get("status") in ("failed", "error"))},
    ]
    if jobs:
        out["listing"] = listing
    st = _safe(lambda: mail.stats(days=7), {})
    if st.get("received"):
        out["service"] = [
            {"label": "来信", "value": st.get("received", 0)},
            {"label": "已分类", "value": st.get("classified", 0)},
            {"label": "待回复", "value": st.get("open", 0)},
            {"label": "已回复", "value": st.get("replied", 0)},
        ]
    return out


def _custom_views(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """不是从模板建的定时任务：放进「自定义任务」一条线，状态口径和环节一样。"""
    out = []
    for t in ctx["tasks"]:
        if t.get("name") in TEMPLATE_NAMES:
            continue
        runs = _safe(lambda t=t: _runs_view(t["id"], limit=30), [])
        recent = [r for r in runs if r["at"] >= time.time() - _WINDOW_S]
        state = "normal" if t.get("enabled") else "stopped"
        err = ""
        if runs and runs[0]["status"] == "error" and t.get("enabled"):
            state, err = "error", runs[0]["summary"]
        out.append({
            "id": "task:" + t["id"], "lane": "custom", "kind": "custom", "name": t.get("name") or "未命名",
            "desc": (t.get("prompt") or "")[:80], "writes": False, "link": "", "when": t.get("next_text") or t.get("cron", ""),
            "done": sum(1 for r in recent if r["status"] == "done"), "pending": 0,
            "last_at": runs[0]["at"] if runs else 0.0, "note": "", "blocked": "", "toggle": True,
            "mode": None, "runs": [], "state": state, "state_word": STATE_WORD[state], "error": err,
            "task_id": t["id"], "running": bool(runs and runs[0]["status"] == "running"),
        })
    return out


_cache: Dict[str, Any] = {"at": 0.0, "data": None, "who": ""}


def overview(principal: str = "", force: bool = False, is_admin: bool = True) -> Dict[str, Any]:
    who = f"{principal}|{int(is_admin)}"
    if not force and _cache["data"] is not None and time.time() - _cache["at"] < 30 and _cache["who"] == who:
        return _cache["data"]
    ctx = _context(principal, is_admin)
    views = [_step_view(s, ctx) for s in STEPS]
    by_id = {v["id"]: v for v in views}
    customs = _custom_views(ctx)
    all_views = views + customs
    data = {
        "lanes": LANES,
        "steps": all_views,
        "header": _safe(lambda: _header(ctx, all_views, principal),
                        {"running": [], "running_count": 0, "done_today": 0, "pending": 0, "pending_by": {}}),
        "funnels": _safe(lambda: _funnels(ctx, by_id), {}),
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
        for v in _custom_views(ctx):
            if v["task_id"] == tid:
                v["runs"] = _runs_view(tid, limit=10)
                return v
        raise KeyError(step_id)
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    v = _step_view(step, ctx, detail=True)
    if step_id == "neg_cleanup" or step_id == "lx_advisory":
        prefix = "auto:neg_cleanup" if step_id == "neg_cleanup" else "run:"
        v["pending_items"] = [
            {"title": f"{(t.get('intent') or {}).get('op_label') or '工单'} · "
                      f"{(t.get('intent') or {}).get('target_name') or (t.get('intent') or {}).get('keyword_text') or ''}",
             "link": f"/store?tab=tickets&focus={t.get('id')}", "at": _ts(t.get("created_at"))}
            for t in ctx["tickets"]
            if t.get("status") == "awaiting_human" and str(t.get("source") or "").startswith(prefix)][:20]
    elif step_id in ("mail_sync", "mail_draft"):
        from app.services import mail_service as mail
        status = "drafted" if step_id == "mail_draft" else "open"
        v["pending_items"] = [
            {"title": f"{r.get('category') or '未分类'} · {r.get('summary') or r.get('subject')}",
             "link": f"/inbox?mail={r['id']}", "at": float(r.get("received_at") or 0)}
            for r in _safe(lambda: mail.list_messages(status=status, kind="buyer", limit=20), [])]
    return v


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
    if step["kind"] in ("job", "watch"):
        raise StepError("这一项没有开关：它跟着你在对应板块里的使用自动运行")
    if enabled:
        conns = _safe(_conn_states, {})
        missing = [c for c in step.get("requires", []) if conns.get(c) == "off"]
        if missing:
            from app.services.connections import NAMES
            raise StepError("先在系统配置里连上：" + "、".join(NAMES.get(c, c) for c in missing))
    if step["kind"] == "schedule":
        t = _task_for(step, _schedule_tasks())
        if t:
            schedules.update_task(t["id"], enabled=enabled)
        elif enabled:
            tp = step["template"]
            schedules.create_task(name=tp["name"], cron=tp["cron"], prompt=tp["prompt"],
                                  principal=principal, role=role)
    elif step["kind"] == "flag":
        _hs.save({step["flag"]: bool(enabled)})
    elif step["kind"] == "neg":
        def _f(d: Dict[str, Any]) -> None:
            d.setdefault("enabled", {})["neg_cleanup"] = bool(enabled)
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


async def run_now(step_id: str, principal: str = "") -> Dict[str, Any]:
    """立即跑一次（后台），马上返回。"""
    from app.services import schedules
    if step_id.startswith("task:"):
        t = schedules.get_task(step_id[5:])
        if not t:
            raise KeyError(step_id)
        _spawn(asyncio.to_thread(schedules.run_task_now, t, "manual"), f"auto-run-{step_id}")
        return {"ok": True, "started": True}
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    k = step["kind"]
    if k == "schedule":
        t = _task_for(step, _schedule_tasks())
        if not t:
            raise StepError("还没启用：先点「启用」")
        _spawn(asyncio.to_thread(schedules.run_task_now, t, "manual"), f"auto-run-{step_id}")
    elif step_id == "lx_advisory":
        from app.services import lingxing_automation as auto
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
        _spawn(run_neg_cleanup("manual"), "auto-run-neg")
    else:
        raise StepError("这一项不能手动跑")
    invalidate()
    return {"ok": True, "started": True}


_tasks: set = set()


def _spawn(coro, name: str) -> None:
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ── 否词周清理 ────────────────────────────────────────────────────────────────

MAX_NEG_PER_STORE = 20


def _record_neg(run: Dict[str, Any]) -> None:
    def _f(d: Dict[str, Any]) -> None:
        runs = d.setdefault("runs", {}).setdefault("neg_cleanup", [])
        for i, r in enumerate(runs):
            if r.get("id") == run["id"]:
                runs[i] = run
                break
        else:
            runs.append(run)
        del runs[:-30]
    _update(_f)


async def run_neg_cleanup(trigger: str = "scheduled") -> Dict[str, Any]:
    """规则引擎找否词候选 → 建工单（试运行：停在等你确认；正常：尝试自动确认，受领星执行档位约束）。"""
    from app.services import lingxing_operate as op
    from app.services import lingxing_optimizer as opt
    from app.services import lingxing_service as lx
    run: Dict[str, Any] = {"id": f"neg-{int(time.time())}", "at": time.time(), "trigger": trigger,
                           "status": "running", "created": 0, "summary": "", "error": "", "note": ""}
    _record_neg(run)
    try:
        if not lx.is_master_enabled():
            raise StepError("领星数据开关没开")
        scope = [s.strip() for s in str(_hs.get("lingxing_scope_stores") or "").split(",") if s.strip()]
        if not scope:
            raise StepError("领星写白名单是空的：到 系统配置 → 领星 → 高级设置 → 优化参数 里加店铺 SID")
        tickets: List[str] = []
        errors: List[str] = []
        for sid in scope:
            try:
                res = await opt.run_store(int(sid))
            except Exception as exc:  # noqa: BLE001 —— 一家店失败不影响别家
                errors.append(f"店铺 {sid}：{exc}")
                continue
            negs = [c["payload"] for c in res.get("candidates") or []
                    if c.get("lever") == "否词" and c.get("payload")][:MAX_NEG_PER_STORE]
            if negs:
                r = await op.create_tickets_batch(negs, source="auto:neg_cleanup")
                tickets += r.get("tickets") or []
                errors += [f"{e.get('target')}：{e.get('error')}" for e in r.get("errors") or []]
        run.update(created=len(tickets), summary=f"建了 {len(tickets)} 张否词工单"
                   + (f"；{len(errors)} 处失败" if errors else ""), status="done",
                   error="；".join(errors)[:300] if errors and not tickets else "")
        if tickets and mode_of("neg_cleanup") == "normal":
            _spawn(_auto_confirm(tickets, run), "auto-confirm-neg")
    except Exception as exc:  # noqa: BLE001
        run.update(status="error", error=str(exc)[:300])
    _record_neg(run)
    invalidate()
    return run


async def _auto_confirm(tids: List[str], run: Dict[str, Any], timeout_s: int = 600) -> None:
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
    run["note"] = (f"自动确认了 {confirmed} 张" if confirmed else "") + (f"；{blocked}" if blocked else "")
    _record_neg(run)
    invalidate()


async def scheduler_loop() -> None:
    """否词周清理：每周一 10 点跑一次（启用时）。每 20 分钟醒一次看到点没有。"""
    await asyncio.sleep(60)
    while True:
        try:
            st = _load()
            if (st.get("enabled") or {}).get("neg_cleanup"):
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                if now.weekday() == 0 and now.hour == 10 and (st.get("last_fired") or {}).get("neg_cleanup") != today:
                    _update(lambda d: d.setdefault("last_fired", {}).__setitem__("neg_cleanup", today))
                    await run_neg_cleanup("scheduled")
        except Exception:  # noqa: BLE001
            logger.warning("否词周清理调度出错", exc_info=True)
        await asyncio.sleep(1200)
