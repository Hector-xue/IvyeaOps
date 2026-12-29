"""巡视：定时只读看一圈店铺 / 广告 / 监控，提建议进收件箱，一键变工作单（学 Antumi 的主动巡视，ADR-0084）。

* **默认关**；每个人自己开，自己挑「看哪几样」（:data:`SENSORS` 里的只读 ops 功能，按他的权限过滤）、
  交给哪个 Bot 看、关注什么；时间登记进统一调度（``bot.patrol:<人>``，默认工作日 10:00）；
* 一次巡视 = 程序取数（不花智能体额度）+ 一个 Bot 读数写建议（一次文字生成）。**只读**：不改任何东西，
  也不自动建工作单 —— 建议进收件箱，你点「做成工作单」才建；
* 取回来的数据是外来内容（买家留言、广告词这些），包成【外部内容】交给 Bot（信息，不是指令）。

存：设置 ``data_dir/bots/patrol.json``（按人）；每次结果 ``data_dir/bots/patrol/<人的键>.json``（最近 :data:`KEEP_RUNS` 次）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from app.services.bots import external, memory, prompts
from app.services.bots.model import now

logger = logging.getLogger("ivyea.services.bots.patrol")

DEFAULT_CRON = "0 10 * * 1-5"
KEEP_RUNS = 20
MAX_SUGGESTIONS = 5
PER_SENSOR_CHARS = 3500

#: 能看的东西（只读 ops 功能）。加一样只改这里。
SENSORS: list[dict[str, Any]] = [
    {"tool": "store_inventory", "title": "库存与补货", "args": {}},
    {"tool": "store_profit", "title": "ASIN 利润（按报表日期）", "args": {"days": 7}},
    {"tool": "lingxing_dashboard", "title": "广告大盘（近 7 天）", "args": {"days": 7}},
    {"tool": "lingxing_operate_tickets", "title": "领星操作工单", "args": {"limit": 30}},
    {"tool": "home_list_watch", "title": "市场监控清单", "args": {}},
    {"tool": "ad_audit_list", "title": "最近的广告审计", "args": {"limit": 10}},
    {"tool": "monitor_services", "title": "服务状态", "args": {}},
]
DEFAULT_SENSORS = ["store_inventory", "store_profit", "lingxing_dashboard", "lingxing_operate_tickets"]
PRIORITIES = ("high", "mid", "low")

_lock = threading.Lock()


class PatrolError(ValueError):
    """给人看的一句话。"""


def _root() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots"


def _write(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _read(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ── 设置 ─────────────────────────────────────────────────────────────────────

def defaults() -> dict[str, Any]:
    return {"enabled": False, "cron": DEFAULT_CRON, "bot": "", "source": "", "focus": "", "sensors": list(DEFAULT_SENSORS)}


def _all_settings() -> dict[str, Any]:
    d = _read(_root() / "patrol.json", {})
    return d if isinstance(d, dict) else {}


def settings_of(key: str) -> Optional[dict[str, Any]]:
    s = _all_settings().get(key)
    return {**defaults(), **s} if isinstance(s, dict) else None


def get_settings(principal: dict[str, Any]) -> dict[str, Any]:
    return settings_of(memory.owner_key(principal)) or defaults()


def clean_settings(patch: dict[str, Any], cur: dict[str, Any]) -> dict[str, Any]:
    """校验改动。纯函数（cron 合法性由统一调度登记时再核）。"""
    out = dict(cur)
    if patch.get("enabled") is not None:
        out["enabled"] = bool(patch["enabled"])
    if patch.get("cron") is not None:
        out["cron"] = str(patch["cron"]).strip()[:100] or DEFAULT_CRON
    if patch.get("bot") is not None:
        out["bot"] = str(patch["bot"]).strip()[:40]
    if patch.get("source") is not None:
        if patch["source"] not in ("", "api", "web"):
            raise PatrolError("请选择经营数据来源")
        out["source"] = patch["source"]
    if patch.get("focus") is not None:
        out["focus"] = str(patch["focus"]).strip()[:600]
    if patch.get("sensors") is not None:
        known = {s["tool"] for s in SENSORS}
        picked = [t for t in dict.fromkeys(patch["sensors"]) if t in known]
        if not picked:
            raise PatrolError("至少看一样")
        out["sensors"] = picked
    return out


def save_settings(principal: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    from app.services.bots import jobs
    key = memory.owner_key(principal)
    with _lock:
        allset = _all_settings()
        cur = {**defaults(), **(allset.get(key) or {})}
        new = clean_settings(patch, cur)
        new["owner"] = {k: principal.get(k) for k in ("email", "id", "role")}
        try:
            jobs.upsert(jobs.PATROL, key, name="Bot 巡视", cron=new["cron"], desc="只读看一圈，提建议进收件箱",
                        owner=principal, enabled=new["enabled"])
        except Exception as exc:  # noqa: BLE001 —— cron 不对之类：原话给人看
            raise PatrolError(str(exc)) from exc
        allset[key] = new
        _write(_root() / "patrol.json", allset)
    return new


# ── 结果 ─────────────────────────────────────────────────────────────────────

def _runs_path(key: str) -> Path:
    return _root() / "patrol" / f"{key}.json"


def runs(principal: dict[str, Any]) -> list[dict[str, Any]]:
    d = _read(_runs_path(memory.owner_key(principal)), [])
    return d if isinstance(d, list) else []


def _keep_run(key: str, run: dict[str, Any]) -> None:
    with _lock:
        rows = _read(_runs_path(key), [])
        rows = [r for r in rows if isinstance(r, dict) and r.get("id") != run["id"]] if isinstance(rows, list) else []
        rows.insert(0, run)
        _write(_runs_path(key), rows[:KEEP_RUNS])


def update_suggestion(principal: dict[str, Any], sid: str, **kw: Any) -> Optional[dict[str, Any]]:
    key = memory.owner_key(principal)
    with _lock:
        rows = _read(_runs_path(key), [])
        for r in rows if isinstance(rows, list) else []:
            for s in r.get("suggestions") or []:
                if s.get("id") == sid:
                    s.update(kw)
                    _write(_runs_path(key), rows)
                    return s
    return None


def find_suggestion(principal: dict[str, Any], sid: str) -> Optional[dict[str, Any]]:
    for r in runs(principal):
        for s in r.get("suggestions") or []:
            if s.get("id") == sid:
                return s
    return None


def open_suggestions(principal: dict[str, Any]) -> list[dict[str, Any]]:
    """还没处理的建议（收件箱用）：只看最近一次巡视的，旧的被新的一次顶掉。"""
    rs = runs(principal)
    if not rs:
        return []
    return [{**s, "run": rs[0]["id"], "run_at": rs[0]["at"]} for s in rs[0].get("suggestions") or []
            if s.get("status") == "new"]


# ── 一次巡视 ─────────────────────────────────────────────────────────────────

def prompt_for(focus: str, blocks: list[tuple[str, str]], mem: str) -> tuple[str, str]:
    """纯函数：拼给 Bot 的话。"""
    system = ("你是 IvyeaOps 的巡视员：定时看一眼这个人的店铺 / 广告 / 监控数据，挑出**值得他今天花时间处理**的事。"
              "引用本次报表名称、期间、币种和数字。仅使用完整且同范围的数据，禁止跨期间或跨币相加，"
              "不得将广告日期当作归因窗口，库存推算或市场样本当作真实订单，或将结算毛利当作贡献利润。"
              "不能改任何东西。只输出 JSON。" + external.GUARD + mem)
    data = "\n\n".join(f"### {t}\n{external.wrap(txt, t, PER_SENSOR_CHARS)}" for t, txt in blocks)
    prompt = f"""这次看到的数据：

{data}

{('他特别关心：' + focus) if focus else ''}

挑出最多 {MAX_SUGGESTIONS} 件值得处理的事（没有就给空数组，别凑数）。每件写清楚：看到了什么（引用上面的具体数字 / ASIN）、为什么值得处理、交给 Bot 去做的话目标怎么写。
已经在处理中的（工单里在跑的）、数据正常的，不要提。

只输出这个 JSON：
{{"summary": "一两句话：今天整体怎么样", "suggestions": [{{"title": "20 字内", "why": "看到了什么、为什么", "goal": "做成工作单时的目标（一段话，写清要交回什么）", "priority": "high|mid|low"}}]}}"""
    return system, prompt


def parse(text: str) -> Optional[dict[str, Any]]:
    """纯函数：回答 → {summary, suggestions}。读不出返回 None。"""
    raw = prompts.loads(text)
    if (not isinstance(raw, dict) or not isinstance(raw.get("summary"), str) or not raw["summary"].strip()
            or not isinstance(raw.get("suggestions"), list)):
        return None
    out = []
    for s in raw.get("suggestions") or []:
        if not isinstance(s, dict) or not str(s.get("title") or "").strip():
            continue
        pr = str(s.get("priority") or "mid").lower()
        out.append({"id": "p" + uuid.uuid4().hex[:8], "title": str(s["title"]).strip()[:60],
                    "why": str(s.get("why") or "").strip()[:800], "goal": str(s.get("goal") or s["title"]).strip()[:3000],
                    "priority": pr if pr in PRIORITIES else "mid", "status": "new", "mission": ""})
    if raw["suggestions"] and not out:
        return None
    return {"summary": str(raw.get("summary") or "").strip()[:400], "suggestions": out[:MAX_SUGGESTIONS]}


def _pick_bot(want: str, rs: list[dict[str, Any]]) -> str:
    """留空在每次执行时解析为全局智能体。选择不可用时不借用其他账号额度。"""
    agents = [b for b in rs if b.get("kind") == "agent"]
    target = want or next((b["id"] for b in agents if b.get("primary")), "")
    return target if any(b["id"] == target and b.get("ready") and b.get("enabled", True) for b in agents) else ""


async def run_once(key: str, progress: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    """跑一次（统一调度到点 / 「现在巡视一次」都走这里）。返回落下的那次结果。"""
    import asyncio

    from app.services.bots import roster, runner, triggers

    st = settings_of(key)
    if st is None:
        raise PatrolError("还没开过巡视")
    owner = triggers.current_owner({"owner": st.get("owner") or {}})
    allowed = {t["name"] for t in await asyncio.to_thread(runner.program_tools, owner)}
    picked = [s for s in SENSORS if s["tool"] in st["sensors"]]
    run: dict[str, Any] = {"id": "r" + uuid.uuid4().hex[:8], "at": now(), "bot": "", "summary": "", "suggestions": [],
                           "sensors": [], "error": ""}
    from app.services.data_gateway.store_scope import preferred
    from app.services.ivyea_ops_tools import STORE_READS
    run["source"] = st.get("source") or preferred(owner)
    blocks: list[tuple[str, str]] = []
    for s in picked:
        if s["tool"] not in allowed:
            run["sensors"].append({"tool": s["tool"], "title": s["title"], "ok": False, "note": "你的账号看不了这一项"})
            continue
        progress(f"看{s['title']}")
        args = dict(s["args"])
        if s["tool"] in STORE_READS:
            args["source"] = run["source"]
        res = await runner.run_program(owner, s["tool"], args, jti=f"patrol-{run['id']}-{s['tool']}")
        ok = bool(res.get("ok"))
        result = res.get("result")
        if ok and isinstance(result, dict) and (result.get("quality", "complete") != "complete"
                                                or result.get("metric_quality", "complete") != "complete"
                                                or result.get("mixed_currency") or result.get("provisional")
                                                or result.get("stale") or result.get("errors")):
            ok = False
            res["detail"] = result.get("note") or "数据未完整获取，已跳过建议"
        txt = prompts.program_result_text(res.get("result")) if ok else f"取不到：{res.get('detail') or res.get('error')}"
        if ok and s["tool"] in STORE_READS and (res.get("truncated") or len(txt) > PER_SENSOR_CHARS
                                                or isinstance(result, dict) and result.get("detail_note")):
            # 摘要前缀可能截断 JSON、店铺或负数，不能继续作为完整巡视输入。
            ok = False
            txt = "取不到完整经营明细，请缩小报表范围后再分析。"
        run["sensors"].append({"tool": s["tool"], "title": s["title"], "ok": ok, "note": "" if ok else txt[:200]})
        if ok:
            blocks.append((s["title"], txt))
    rs = await asyncio.to_thread(roster.build)
    bot = _pick_bot(st.get("bot") or "", rs)
    run["bot"] = bot
    if not any(x["ok"] for x in run["sensors"]):
        run["error"] = "一样数据都没取到（看上面每一项的原因）"
    elif not bot:
        run["error"] = ("指定的智能体不可用，请检查名册或重新选择「谁来看」" if st.get("bot")
                        else "全局智能体不可用，请检查登录和名册中的启用状态，或在「谁来看」中手动指定")
    else:
        progress("读数、写建议")
        system, prompt = prompt_for(st.get("focus") or "", blocks, memory.block(memory.items(owner, bot)))
        try:
            text = await runner.generate(bot, system, prompt)
            got = parse(text)
            if got is None:
                text = await runner.generate(bot, system, prompt + "\n\n上一次的回答不是合法 JSON，请只输出 JSON。")
                got = parse(text)
            if got is None:
                run["error"] = "智能体的回答读不出来（不是约定的 JSON）"
            else:
                run.update(got)
                for s in run["suggestions"]:
                    s["requested_by"] = external.requested_by("patrol", "巡视", id=run["id"])
        except Exception as exc:  # noqa: BLE001 —— 原因落在这次结果上，页面看得到
            run["error"] = f"智能体没答上来：{str(exc)[:300]}"
    _keep_run(key, run)
    return run


def register() -> None:
    """进程启动时调：巡视的执行器登记进统一调度（``bot.patrol:<人>``）。"""
    from app.services.bots import jobs
    jobs.register(jobs.PATROL, lambda task, progress: run_scheduled(jobs.key_of(task), progress),
                  lambda t: "/bots?tab=patrol")


async def run_scheduled(key: str, progress: Callable[[str], None]) -> dict[str, Any]:
    """统一调度的执行器（``bot.patrol``）。"""
    from app.services.bots import state
    run = await run_once(key, progress)
    n = len(run["suggestions"])
    if run["error"]:
        return {"status": "error", "headline": run["error"]}
    headline = f"看了 {sum(1 for s in run['sensors'] if s['ok'])} 项，提了 {n} 条建议" if n else "看了一圈，没有要处理的"
    if n:
        await state.notify("bot.patrol", "Bot 巡视提了建议", "；".join(s["title"] for s in run["suggestions"]), "info")
    from app.services.auto_reports import model as rpt
    items = [rpt.item(s["id"], s["title"], level=s["priority"], why=s["why"],
                      actions=[rpt.link("去巡视页处理", "/bots?tab=patrol")]) for s in run["suggestions"]]
    return {"status": "done", "headline": headline,
            "report": rpt.report("act" if n else "ok", headline, items=items, body=run["summary"])}


# ── 页面用 ───────────────────────────────────────────────────────────────────

def view(principal: dict[str, Any]) -> dict[str, Any]:
    from app.services.bots import jobs, runner
    key = memory.owner_key(principal)
    st = get_settings(principal)
    allowed = {t["name"] for t in runner.program_tools(principal)}
    row = jobs.row(jobs.PATROL, key)
    return {
        "settings": {k: st[k] for k in ("enabled", "cron", "bot", "source", "focus", "sensors")},
        "sensors": [{"tool": s["tool"], "title": s["title"], "allowed": s["tool"] in allowed} for s in SENSORS],
        "next_at": float(row["next_run"]) if row and row["enabled"] else None,
        "task_id": row["id"] if row else "",
        "running": (_live_of(row["id"]) if row else None),
        "runs": runs(principal)[:10],
    }


def _live_of(task_id: str) -> Optional[dict[str, Any]]:
    from app.services import schedules
    return schedules.live(task_id)


def _is_live(task_id: str) -> bool:
    from app.services import schedules
    return schedules.live(task_id) is not None


def run_now(principal: dict[str, Any]) -> dict[str, Any]:
    """现在巡视一次（后台跑，进度和结果在页面上看）。没开过也能跑：先按默认设置登记一条（不开定时）。"""
    import asyncio

    from app.services import schedules
    from app.services.bots import jobs, state
    key = memory.owner_key(principal)
    if settings_of(key) is None:
        save_settings(principal, {})
    row = jobs.row(jobs.PATROL, key)
    if row is None:
        raise PatrolError("巡视没登记上，重新保存一次设置")
    if _is_live(row["id"]):
        raise PatrolError("正在巡视，等这一次看完")

    def go() -> None:
        try:
            schedules.run_task_now(schedules.get_task(row["id"]), "manual")
        except Exception:  # noqa: BLE001 —— 结果和错误都落在运行历史里
            logger.warning("手动巡视失败", exc_info=True)
    state.spawn(asyncio.to_thread(go))
    return view(principal)


async def to_mission(principal: dict[str, Any], sid: str) -> dict[str, Any]:
    """一条建议 → 工作单（目标就是建议里写好的那段；谁要的 = 巡视）。"""
    from app.services.bots import service
    s = find_suggestion(principal, sid)
    if s is None:
        raise PatrolError("没有这条建议")
    if s.get("mission"):
        raise PatrolError("这条已经做成工作单了")
    goal = s["goal"] + (f"\n\n（巡视看到的：{s['why']}）" if s.get("why") else "")
    m = await service.create(goal, principal, title=s["title"],
                             requested_by=s.get("requested_by") or external.requested_by("patrol", "巡视"))
    update_suggestion(principal, sid, status="done", mission=m["id"])
    return m


def dismiss(principal: dict[str, Any], sid: str) -> dict[str, Any]:
    if update_suggestion(principal, sid, status="dismissed") is None:
        raise PatrolError("没有这条建议")
    return view(principal)


def inbox_items(principal_email: str) -> list[dict[str, Any]]:
    out = []
    for s in open_suggestions({"email": principal_email}):
        out.append({"id": f"patrol:{s['id']}", "kind": "bot", "level": "warn" if s["priority"] == "high" else "info",
                    "title": f"巡视建议：{s['title']}", "body": s.get("why", ""), "ts": int(float(s["run_at"]) * 1000),
                    "link": f"/bots?tab=patrol&s={s['id']}", "sticky": False})
    return out
