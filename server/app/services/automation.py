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
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from app.core import hub_settings as _hs

# 环节目录、状态文件、跑完之后的处理在 automation_steps（定时任务引擎也要用，放这里会绕成循环）。
from app.services.automation_steps import (
    LANES,
    STEPS,
    STEP_BY_ID,
    TEMPLATE_NAMES,
    _cache,
    _headline,
    _load,
    _update,
    engine_for,
    invalidate,
    mode_of,
    muted_of,
    params_of,
)

from app.services import automation_insight as _insight
from app.services import automation_reminders as _reminders

logger = logging.getLogger("ivyea.services.automation")

STATE_WORD = {"normal": "正常", "trial": "试运行", "off": "未启用", "stopped": "已停用", "error": "异常"}
_WINDOW_S = 7 * 86400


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
    failed = r.get("status") in ("error", "timeout", "unknown", "partial", "pending")
    text = str(r.get("output") or "")
    head = (rep or {}).get("headline") or (r.get("error") if failed or r.get("status") == "stopped" else _headline(text)) or ""
    v: Dict[str, Any] = {
        "id": r.get("id"), "at": float(r.get("started") or 0), "status": r.get("status"), "trigger": r.get("trigger") or "",
        "seconds": max(0, round(float(r.get("finished") or 0) - float(r.get("started") or 0))) if r.get("finished") else 0,
        "headline": str(head)[:200], "summary": str(head)[:300],
        "verdict": (rep or {}).get("verdict") or ("error" if failed else "ok" if r.get("status") == "done" else "nodata"),
        "count": len((rep or {}).get("items") or []), "new": int((rep or {}).get("new_count") or 0),
        "session_id": r.get("session_id") or "",
    }
    if full:
        v["report"] = rep
        v["text"] = text if not rep or rep.get("body") is None else (rep.get("body") or ("" if rep.get("items") or rep.get("stats") else text))
        v["error"] = r.get("error") or ""
    return v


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
    state = _load()
    done = (state.get("acted") or {}).get(run_id) or {}
    pending = (state.get("unconfirmed") or {}).get(run_id) or {}
    for i in rep["items"]:
        for n, a in enumerate(i["actions"]):
            if f"{i['id']}:{n}" in done:
                a["done_at"] = done[f"{i['id']}:{n}"]
            elif f"{i['id']}:{n}" in pending:
                a.update(pending[f"{i['id']}:{n}"])


def _facts_report(step_id: str, cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """收信、同步这类没有「一次结论」的环节：现读它的真实状态，说清楚现在怎么样。"""
    from app.services.auto_reports import model as m
    if step_id == "bi_sync":
        from app.services.bi import sync as bi
        from app.core.errors import ServiceError
        from datetime import timedelta
        from app.services.bi import business_time, query, warehouse
        if not cfg.get("bi_sync_enabled"):
            return None
        try:
            st = bi.status()
            prog = st["progress"]
            if not st["stores"]:
                return m.report("error", prog.get("last_error") or "暂无已核实的店铺，请检查授权并重新同步")
            yesterday = business_time.today(st["stores"]) - timedelta(days=1)
            s, e = query.parse_range("", "", business_end=yesterday.isoformat())
            with warehouse.read_snapshot(st["scope_id"]):
                days = query.series(s, e, None)
                complete = sum(row["complete"] for row in days)
                if complete != len(days):
                    error = prog.get("last_error") if not prog.get("running") else ""
                    return m.report("error" if error else "nodata",
                                    f"经营日表仅 {complete}/{len(days)} 天完整，暂停汇总" + (f"。{error}" if error else ""))
                tot = query.totals(s, e, None)
                if tot.get("amount") is None and tot.get("matched_rows"):
                    return m.report("nodata", "销售额字段未齐，暂停汇总")
                unit = query._currency()
        except ServiceError as exc:
            return m.report("error", exc.detail)
        cov = st.get("coverage") or {}
        n = len(st.get("stores") or [])
        stats = [("店铺", n), ("最新到", cov.get("max_day") or cov.get("end") or "—"), ("近 30 天销售额", f"{tot.get('amount') or 0:,}".removesuffix('.0')),
                 ("币种", unit), ("待补", max(0, int(prog.get("total") or 0) - int(prog.get("done") or 0)) if prog.get("running") else 0)]
        if prog.get("last_error") and not prog.get("running"):
            return m.report("error", str(prog["last_error"]), stats=stats, fix="到系统配置检查领星", fix_link="settings:conn:lingxing")
        if n and not tot.get("amount"):
            return m.report("nodata", f"{n} 家店都同步了，近 30 天销售额合计为零", stats=stats,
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
        "done": None, "pending": 0, "last_at": 0.0, "note": "", "blocked": "", "toggle": k in ("schedule", "flag", "neg", "watch"),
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
                ctx.setdefault("facts", {})[sid] = rep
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
        from app.services.watchlist import auto_record
        enabled = not missing and auto_record.enabled()
        v["state"] = "normal" if enabled else ("stopped" if not missing else "off")
        if v["state"] == "stopped":
            v["note"] = "后台每日记录关着：不再自动拉数，看板上点「全部刷新」「立即记录」照常能拉。"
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
        # 清单那一行的小走势：最近几次各几条（automation_insight.trend 的瘦身版）
        v["trend"] = [{"count": p["count"], "verdict": p["verdict"]} for p in _insight.trend(runs, 8)]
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
    from app.services.watchlist import asins
    return {
        "admin": is_admin,
        "cfg": {**_hs.load(), "lingxing_operate_require_human": _hs.get("lingxing_operate_require_human")},
        "conns": _safe(_conn_states, {}), "state": _load(), "tickets": _tickets(),
        "tasks": _safe(lambda: _schedule_tasks(principal, is_admin), []),
        "alerts": _safe(asins.recent_alert_items, []),  # 和收件箱同一份 ASIN 异动口径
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
        if last and last["verdict"] == "error" and t.get("enabled"):
            state = "error"
        lv = schedules.live(t["id"])
        out.append({
            "id": "task:" + t["id"], "lane": "custom", "kind": "custom", "name": t.get("name") or "未命名", "writes": False,
            # Bot 的定时触发器 / 巡视 / 任务来源也在这一条线上（同一个调度器），点过去是它在 Bot 中控台的页面
            "link": schedules.target_link(t), "target": t.get("target") or "",
            "desc": (t.get("prompt") or "").strip().splitlines()[0][:80] if (t.get("prompt") or "").strip() else "",
            "when": _cron_text(t.get("cron", ""), ""), "cron": t.get("cron", ""), "pending": 0, "note": "", "blocked": "", "toggle": True, "mode": None,
            "done": sum(1 for r in runs if r.get("status") == "done" and float(r.get("started") or 0) >= time.time() - _WINDOW_S),
            "last_at": float(runs[0].get("started") or 0) if runs else 0.0, "last": last, "task_id": t["id"], "prompt": t.get("prompt") or "",
            "state": state, "state_word": STATE_WORD[state], "error": last["headline"] if state == "error" and last else "",
            "running": bool(lv), "progress": (lv or {}).get("progress", ""), "stoppable": bool(lv), "runnable": True,
            "runs": [_run_view(r) for r in runs] if detail == t["id"] else [], "params": [], "muted": [],
            "trend": [{"count": p["count"], "verdict": p["verdict"]} for p in _insight.trend(runs, 8)],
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
    reminders = _reminders.collect(ctx, views, principal, _latest_report)
    return {
        "running": [{"label": v["name"], "link": "/automation?step=" + v["id"], "progress": v.get("progress") or ""} for v in views if v.get("running")],
        "running_count": sum(1 for v in views if v.get("running")),
        "enabled": sum(1 for v in views if v["state"] in ("normal", "trial", "error") and v["kind"] != "watch"), "done_today": done,
        "act": sum(1 for v in views if v.get("attention")), "reminders": reminders,
        "pending": sum(pending_items.values()), "pending_by": pending_items,
    }



def overview(principal: str = "", force: bool = False, is_admin: bool = True) -> Dict[str, Any]:
    who = f"{principal}|{int(is_admin)}"
    if is_admin and _hs.get("bi_sync_enabled"):
        from app.services.bi import warehouse
        scope = _safe(warehouse.scope_id, None)
        if scope is None:
            force = True
        who += f"|bi:{scope}"
    cached = _cache.copy()
    if not force and cached["data"] is not None and time.time() - cached["at"] < 10 and cached["who"] == who:
        return cached["data"]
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


def set_reminders(principal: str, is_admin: bool, keys: list[str], ignored: bool) -> dict:
    data = overview(principal, force=True, is_admin=is_admin)
    _reminders.change(principal, data["header"].get("reminders", []), keys, ignored)
    return overview(principal, force=True, is_admin=is_admin)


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
             "link": f"/store?tab=tickets&source=api&focus={t.get('id')}", "at": _ts(t.get("created_at"))}
            for t in ctx["tickets"]
            if t.get("status") == "awaiting_human" and str(t.get("source") or "").startswith(prefix)][:20]
    return v


async def live_report(step_id: str) -> Optional[Dict[str, Any]]:
    """常驻监控 / 同步类：打开就现读一份结论。"""
    from app.services import auto_reports
    if step_id in auto_reports.LIVE:
        return await auto_reports.run(step_id, auto_reports.Ctx(), muted_of(step_id))
    return _facts_report(step_id, _hs.load())


# ── 往深里看：一个环节跨多次运行的走势 / 台账 / 健康，和全板块的总览 ─────────────────

def _lx_runs_full(limit: int) -> List[Dict[str, Any]]:
    """每周广告建议的运行，每次都带上统一结论（_lx_runs 只给最近一次的，台账要每一次的）。"""
    from app.services import lingxing_automation as la
    out = []
    for r in _lx_runs(limit):
        if r.get("report") is None and r["status"] == "done":
            raw = _safe(lambda r=r: la.get_run(r["id"][3:]) or {}, {})
            r = {**r, "report": _safe(lambda raw=raw: _lx_report(raw), None)}
        out.append(r)
    return out


def _raw_runs(step_id: str, ctx: Dict[str, Any], limit: int) -> Optional[List[Dict[str, Any]]]:
    """这个环节的运行记录（带报告）。没有「运行」这回事的环节（常驻监控、同步开关）回 None。"""
    if step_id.startswith("task:"):
        tid = step_id[5:]
        return _runs(tid, limit) if any(t["id"] == tid for t in ctx["tasks"]) else None
    step = STEP_BY_ID.get(step_id)
    if not step:
        raise KeyError(step_id)
    if step["kind"] in ("flag", "neg") and not ctx["admin"]:
        return []                                  # 全店数据只给管理员（和 _step_view 同一道门）
    if step["kind"] == "schedule":
        t = _task_for(step, ctx["tasks"])
        return _runs(t["id"], limit) if t else []
    if step["kind"] == "neg":
        return _runs("step:" + step_id, limit)
    if step_id == "lx_advisory":
        return _lx_runs_full(limit)
    return None


def step_insight(step_id: str, principal: str = "", is_admin: bool = True, limit: int = 30) -> Dict[str, Any]:
    """一个环节的走势、问题台账、运行健康。"""
    ctx = _context(principal, is_admin)
    runs = _raw_runs(step_id, ctx, limit)
    if runs is None:
        return {"has_runs": False}
    return {"has_runs": True, "trend": _insight.trend(runs, limit), "health": _insight.health(runs),
            "ledger": _insight.ledger(runs, {} if step_id.startswith("task:") else muted_of(step_id))}


def _cron_of(v: Dict[str, Any]) -> str:
    """启用中的环节按什么节奏跑（cron）；持续在跑 / 没有固定时刻的回空。"""
    if v["state"] not in ("normal", "trial", "error"):
        return ""
    if v["kind"] in ("schedule", "custom"):
        return v.get("cron") or ""
    if v["id"] == "lx_advisory":
        from app.services.lingxing_automation import advisory_time
        wd, hh, mm = advisory_time()
        return f"{mm} {hh} * * {(wd + 1) % 7}"
    if v["kind"] == "neg":
        return f"0 {NEG_HOUR} * * 1"
    return ""


def _latest_report(v: Dict[str, Any], ctx: Dict[str, Any]) -> tuple[Optional[Dict[str, Any]], str]:
    last = v.get("last") or {}
    if last.get("live") or not last.get("id"):
        return ctx.get("facts", {}).get(v["id"]), ""
    if str(last["id"]).startswith("lx:"):
        rows = _lx_runs_full(1)
        return ((rows[0].get("report"), rows[0]["id"]) if rows else (None, ""))
    from app.services import schedules
    r = _safe(lambda: schedules.get_run(last["id"]), None)
    return ((r or {}).get("report"), last["id"])


def digest(principal: str = "", is_admin: bool = True) -> Dict[str, Any]:
    """自动化首页：现在要处理什么、接下来谁什么时候跑、各环节跑得稳不稳、还有哪些没开。"""
    from app.services import schedules
    data = overview(principal=principal, is_admin=is_admin)
    views = data["steps"]
    ctx = _context(principal, is_admin)
    groups = data["header"].get("reminders", [])
    todo = [i for g in groups for i in g["items"] if i.get("run_id") and not i["ignored"]]
    todo = sorted(todo, key=lambda i: (i["level"] != "high", -i["streak"], not i["is_new"]))[:12]
    live = [{"step": v["id"], "step_name": v["name"], "headline": v["last"]["headline"], "count": v["attention"]}
            for v in views if v.get("attention") and v["last"].get("live")]
    cron = [(v["id"], v["name"], c) for v in views for c in [_cron_of(v)] if c]
    rows = []
    for v in views:
        if v["state"] not in ("normal", "trial", "error") or v["kind"] in ("watch", "flag") and v["id"] != "lx_advisory":
            continue
        runs = _safe(lambda v=v: _raw_runs(v["id"], ctx, 14), None)
        if runs:
            rows.append({"step": v["id"], "name": v["name"], **_insight.health(runs),
                         "trend": [{"count": p["count"], "verdict": p["verdict"]} for p in _insight.trend(runs, 14)]})
    return {
        "todo": todo, "live": live,
        "upcoming": _insight.upcoming(cron, schedules.next_fire, time.time()),
        "continuous": [{"step": v["id"], "name": v["name"], "when": v["when"]} for v in views
                       if v["state"] in ("normal", "trial") and not _cron_of(v) and v["kind"] != "watch"],
        "health": rows,
        "idle": [{"step": v["id"], "name": v["name"], "desc": v["desc"], "lane": v["lane"], "blocked": v.get("blocked") or ""}
                 for v in views if v["state"] in ("off", "stopped") and v["kind"] != "custom"],
        "generated_at": time.time(),
    }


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
    if enabled:
        _check_ready(step)
    if step["kind"] == "watch":                    # 就是市场看板「异动」栏上那个开关
        from app.services.watchlist import auto_record
        auto_record.set_enabled(enabled)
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
    # 时间格式、范围或调度保存失败时，不能提前改写参数。
    if params:
        _update(lambda d: d.setdefault("params", {}).setdefault(step_id, {}).update(clean))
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


async def do_action(run_id: str, item_id: str, index: int, principal: Dict[str, Any],
                    check_task: str = "") -> Dict[str, Any]:
    """只执行持久化的动作。外部调用前先占用同一动作，断电也不能自动补发。"""
    from app.services import ivyea_ops_tools as tools
    from app.services import lingxing_operate as op
    from app.services import lingxing_service as gw
    from app.services import schedules
    from app.services.tool_outcome import HINTS, safe_detail
    admin = principal.get("role") == "admin"
    if run_id.startswith("lx:"):
        rep = run_detail(run_id, is_admin=admin).get("report")
    else:
        r = schedules.get_run(run_id)
        if not r or not _may_see(r["task_id"], str(principal.get("email") or principal.get("id") or ""), admin):
            raise KeyError(run_id)
        if r.get("status") != "done":
            raise StepError("本次运行未成功，不能执行后续操作")
        rep = r.get("report")
    it = next((i for i in (rep or {}).get("items") or [] if i["id"] == item_id), None)
    actions = (it or {}).get("actions") or []
    if check_task:
        if index != -1:
            raise StepError("查询回执不能同时执行动作")
        index = next((n for n, row in enumerate(actions)
                      if row.get("name") == "image_generate" and row.get("receipt_id") == check_task), -1)
    if not 0 <= index < len(actions):
        raise KeyError(item_id)
    a = actions[index]
    if a.get("done_at"):
        raise StepError("已经做过了")
    if a["type"] == "ticket" and not admin:
        raise StepError("建广告工单只有管理员能做")
    if a["type"] not in ("ticket", "call"):
        raise StepError("这个按钮只是跳转")
    if a.get("receipt_state") and not check_task:
        raise StepError(a["receipt_hint"])

    def record(receipt):
        if run_id.startswith("lx:"):
            key = f"{item_id}:{index}"

            def change(data):
                done = data.setdefault("acted", {}).setdefault(run_id, {})
                pending = data.setdefault("unconfirmed", {}).setdefault(run_id, {})
                if key in done or pending.get(key, {}).get("receipt_state") != a.get("receipt_state"):
                    raise StepError("操作已受理，请先查看回执")
                if receipt.get("done_at"):
                    done[key] = receipt["done_at"]
                    pending.pop(key, None)
                else:
                    pending[key] = receipt
            _update(change)
        elif not schedules.update_action(run_id, item_id, index, a, receipt):
            raise StepError("操作状态已更新，请刷新并核对回执")
        a.update(receipt)
        invalidate()

    if not check_task:
        record({"receipt_state": "unknown", "receipt_hint": "请求已登记，结果未确认，请先核对原任务"})
    if a["type"] == "ticket":
        try:
            t = await op.create_manual_ticket(dict(a["intent"]), source="auto:report")
        except gw.LingXingError as exc:
            raise StepError(safe_detail(str(exc)) + "，请核对工单列表") from exc
        done = {"ok": True, "message": "工单已建，过完复核会停在「等你确认」", "link": f"/store?tab=tickets&source=api&focus={t['id']}"}
    else:
        name = "image_status" if check_task else a["name"]
        args = {"task_id": check_task} if check_task else dict(a["args"])
        res = await tools.call_tool(name, args, principal)
        result = res.get("result") if isinstance(res.get("result"), dict) else {}
        state = str(res.get("state") or res.get("error") or "")
        if state in ("permission_denied", "approval_required", "not_allowed", "bad_arguments"):
            if not check_task:
                record({})
            raise StepError(str(safe_detail(res.get("detail") or HINTS.get(state) or "请检查授权及输入")))
        if res.get("pending"):
            state = "pending"
        if name == "image_generate" and state in ("", "ok"):
            state = "submitted" if result.get("task_id") else "unknown"
        if check_task and state in ("", "ok") and (result.get("status") != "completed" or not result.get("images")):
            state = "unknown"
        if res.get("ok") is not True or state not in ("", "ok"):
            receipt = {"receipt_state": state if state in HINTS else "unknown",
                       "receipt_hint": HINTS.get(state, HINTS["unknown"])}
            task_id = check_task or result.get("task_id")
            if task_id:
                receipt["receipt_id"] = str(task_id)
            record(receipt)
            return {"ok": False, "message": receipt["receipt_hint"], **receipt}
        done = {"ok": True, "message": "已核实作图完成" if check_task else "做好了"}
    complete = {"done_at": time.time(), **({"receipt_id": check_task} if check_task else {})}
    record(complete)
    return {**done, **complete}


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
        raise StepError("未确认停止，请检查任务状态与智能体连接")
    invalidate()
    return {"ok": True}


_tasks: set = set()


def _spawn(coro, name: str) -> None:
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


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
    items, payloads, attempts = [], [], []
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
            attempts.append(items[-1]["actions"][0])
    tickets: List[str] = []
    if payloads:
        ctx.progress(f"建 {len(payloads)} 张工单")
        r = await op.create_tickets_batch(payloads, source="auto:neg_cleanup")
        tickets = r.get("tickets") or []
        from app.services.tool_outcome import safe_detail
        failures = r.get("errors") or []
        errors += [safe_detail(f"{e.get('target')}：{e.get('error')}") for e in failures]
        # create_tickets_batch 最多接 50 项，错误索引对应原序号，tickets 仅按成功顺序返回。
        failed = {e.get("index") for e in failures}
        sent = min(50, len(attempts))
        if (failed <= set(range(sent)) and len(failed) == len(failures)
                and r.get("created") == len(tickets) == sent - len(failed) and all(tickets)):
            for n, action in enumerate(attempts[:sent]):
                if n not in failed:
                    action["done_at"] = time.time()
        else:
            errors.append("工单回执与提交数量不一致，请先核对工单列表")
        if sent < len(attempts):
            errors.append(f"另有 {len(attempts) - sent} 项超出单批上限，未提交")
    head = f"{len(negs)} 个词点击够多却 0 单" if negs else "没有够格否定的词"
    if tickets:
        head += f"，建了 {len(tickets)} 张工单"
    harvest = [[names.get(int(c["sid"])) or str(c["sid"]), c["target_name"], str((c.get("metrics") or {}).get("orders") or ""),
                m.pct((c.get("metrics") or {}).get("acos"), frac=True), f"{(c.get('harvest') or {}).get('suggested_bid') or ''}"] for c in res["harvest"][:30]]
    rep = m.report("act" if negs else "ok", head, items=items, stats=[("店铺", len(sids)), ("候选", len(negs)), ("工单", len(tickets))],
                   notes=([] if scope else ["没有限定店铺范围，这次只列候选、不自动建工单。要自动建，到 系统配置 → 领星 → 高级设置 填店铺范围。"])
                   + ([f"{len(errors)} 处失败：{errors[0]}"] if errors else []),
                   tables=[{"title": "反过来，这些词出单好，可以加成精准词", "columns": ["店铺", "搜索词", "订单", "ACOS", "建议竞价"], "rows": harvest}] if harvest else [])
    # 否词不属于有数据回查的数值规则，正常模式也只建待确认工单。
    if errors:
        rep.update(verdict="error", execution_status="partial" if tickets or not payloads else "error",
                   headline=("部分完成，" if tickets or not payloads else "未完成，") + head)
        for item in items:
            for action in item["actions"]:
                if not action.get("done_at"):
                    action.update(receipt_state="unknown", receipt_hint="未完成，请先核对工单列表")
    return m.finish(rep, ctx.prev, muted, limit=60)


def run_neg_cleanup(trigger: str = "scheduled") -> Dict[str, Any]:
    from app.services import schedules
    return schedules.run_engine("step:neg_cleanup", "neg_cleanup", trigger, engine=_neg_engine)


async def _auto_confirm(tids: List[str], timeout_s: int = 600) -> Dict[str, Any]:
    """旧版排队中的否词确认调用按逐项确认处理。"""
    confirmed, blocked = 0, "否词需要逐项确认"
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
