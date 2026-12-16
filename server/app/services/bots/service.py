"""给路由用的门面：归属检查 + 用户的每一个操作。调度细节在 scheduler。

归属：工作单记着建它的人（owner），只有他和管理员看得到、动得了。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from app.core.errors import ServiceError
from app.services import file_preview
from app.services.bots import assign, prompts, roster, runner, scheduler, store
from app.services.bots.model import (
    MAX_CARDS, MISSION_ACTIVE, TERMINAL, budget_for, card_by_id, clean_deps, estimate_runs,
    new_card, new_mission, now, progress, waiting_on_you,
)

#: 每个人同时进行中的工作单上限（防止一句话起十个把额度烧光）
MAX_ACTIVE_PER_USER = 3
EDITABLE = ("title", "goal", "accept", "deps", "assignee", "write")


def _who(principal: dict[str, Any]) -> str:
    return str(principal.get("email") or principal.get("id") or "")


def _owns(m: dict[str, Any], principal: dict[str, Any]) -> bool:
    return principal.get("role") == "admin" or _who(m.get("owner") or {}) == _who(principal)


def _get(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = store.load(mid)
    if m is None or not _owns(m, principal):
        raise ServiceError(status_code=404, detail="没有这个工作单")
    return m


def _card(m: dict[str, Any], cid: str) -> dict[str, Any]:
    c = card_by_id(m, cid)
    if c is None:
        raise ServiceError(status_code=404, detail="没有这张卡")
    return c


async def _upd(mid: str, fn) -> dict[str, Any]:
    try:
        m, _ = await scheduler._update(mid, fn)
    except KeyError as exc:
        raise ServiceError(status_code=404, detail="没有这个工作单") from exc
    return m


def summary(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": m["id"], "title": m["title"], "status": m["status"], "goal": m["goal"][:200],
        "progress": progress(m), "needs": len(waiting_on_you(m)) + (1 if m.get("needs") else 0),
        "created_at": m["created_at"], "updated_at": m["updated_at"], "error": m.get("error") or "",
        "owner": _who(m.get("owner") or {}),
    }


def view(m: dict[str, Any]) -> dict[str, Any]:
    out = dict(m)
    out["owner"] = _who(m.get("owner") or {})
    out["progress"] = progress(m)
    out["estimate"] = estimate_runs(m["cards"])
    out["live"] = scheduler.live(m["id"])
    out["looping"] = scheduler.is_looping(m["id"])
    out["seq"] = store.last_seq(m["id"])
    return out


# ── 名册 ─────────────────────────────────────────────────────────────────────

def get_roster(fresh: bool = False, principal: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """名册 + 每家此刻在做哪几张卡（只列你看得到的工作单：别人的卡标题不给）。"""
    rs = roster.build(fresh=fresh)
    busy = dict(scheduler._busy)
    doing: dict[str, list[dict[str, Any]]] = {}
    cache: dict[str, Optional[dict[str, Any]]] = {}
    for mid, cid in scheduler.running_cards():
        if mid not in cache:
            cache[mid] = store.load(mid)
        m = cache[mid]
        if not m or (principal is not None and not _owns(m, principal)):
            continue
        c = card_by_id(m, cid)
        if c:
            doing.setdefault(c.get("assignee") or "", []).append(
                {"mission": mid, "mission_title": m["title"], "card": cid, "card_title": c["title"], "status": c["status"]})
    for b in rs:
        b["busy"] = busy.get(b["id"], 0)
        b["doing"] = doing.get(b["id"], [])
    return {"bots": rs}


def set_roster(bot_id: str, role: Optional[str], enabled: Optional[bool]) -> dict[str, Any]:
    ids = {b["id"] for b in roster.build()}
    if bot_id not in ids:
        raise ServiceError(status_code=404, detail="名册里没有这一家")
    return roster.set_pref(bot_id, role=role, enabled=enabled)


# ── 工作单 ───────────────────────────────────────────────────────────────────

def list_missions(principal: dict[str, Any]) -> dict[str, Any]:
    items = [summary(m) for m in store.all_missions() if _owns(m, principal)]
    items.sort(key=lambda x: -x["updated_at"])
    return {"items": items}


async def create(goal: str, principal: dict[str, Any], *, auto_start: bool = False) -> dict[str, Any]:
    goal = (goal or "").strip()
    if len(goal) < 4:
        raise ServiceError(status_code=400, detail="目标写具体一点（至少一句话）")
    active = [m for m in store.all_missions() if _owns(m, principal) and _who(m["owner"]) == _who(principal)
              and m["status"] in MISSION_ACTIVE | {"planning"}]
    if len(active) >= MAX_ACTIVE_PER_USER:
        raise ServiceError(status_code=409, detail=f"你已经有 {len(active)} 个工作单在跑了，等它们做完或暂停一个再开新的")
    m = new_mission(goal, principal)
    m["auto_start"] = bool(auto_start)
    store.save(m)
    store.append_event(m["id"], "plan", "收到目标，准备拆任务")
    scheduler._spawn(_plan_then(m["id"]))
    return view(m)


async def _plan_then(mid: str) -> None:
    await scheduler.plan(mid)
    m = store.load(mid)
    if m and m.get("auto_start") and m["status"] == "draft":
        await _start(mid)


async def replan(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if m["status"] not in ("draft", "failed"):
        raise ServiceError(status_code=409, detail="开始以后就不能重新拆了（可以暂停后改卡片）")
    m = await _upd(mid, lambda x: x.update(status="planning", error="", cards=[]))
    scheduler._spawn(_plan_then(mid))
    return view(m)


def get(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    return view(_get(mid, principal))


async def events(mid: str, principal: dict[str, Any], after: int, wait: float, card: str = "") -> dict[str, Any]:
    _get(mid, principal)
    evs = store.events(mid, after=after, card=card)
    if not evs and wait > 0:
        await scheduler.wait_change(mid, min(wait, 25.0))
        evs = store.events(mid, after=after, card=card)
    return {"events": evs, "seq": store.last_seq(mid), "live": scheduler.live(mid)}


async def _start(mid: str) -> dict[str, Any]:
    def go(x: dict[str, Any]) -> None:
        if not x["cards"]:
            raise ServiceError(status_code=400, detail="白板上一张卡都没有")
        x["status"] = "running"
        x["error"] = ""
        x["needs"] = None
        x["started_at"] = x.get("started_at") or now()
        b = x["budget"]
        b["max_runs"] = max(int(b.get("max_runs") or 0), int(b.get("runs") or 0) + budget_for(
            [c for c in x["cards"] if c["status"] not in TERMINAL]))
    m = await _upd(mid, go)
    store.append_event(mid, "start", "开始干活")
    scheduler.ensure_loop(mid)
    return view(m)


async def start(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if m["status"] not in ("draft", "paused", "needs_you"):
        raise ServiceError(status_code=409, detail=f"现在是「{m['status']}」，不能开始")
    return await _start(mid)


async def pause(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if m["status"] not in ("running", "needs_you"):
        raise ServiceError(status_code=409, detail="没在跑")
    await _upd(mid, lambda x: x.update(status="paused"))
    await scheduler.stop_cards(mid)
    store.append_event(mid, "note", "暂停了：正在跑的卡停下，下次继续会重新开始它们")
    return view(store.load(mid))


async def cancel(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    _get(mid, principal)
    await _upd(mid, lambda x: x.update(status="cancelled"))
    await scheduler.stop_cards(mid)

    def skip(x: dict[str, Any]) -> None:
        for c in x["cards"]:
            if c["status"] not in TERMINAL:
                c["status"] = "skipped"
        x["finished_at"] = now()
    m = await _upd(mid, skip)
    store.append_event(mid, "note", "工作单取消了")
    return view(m)


async def delete(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if m["status"] in MISSION_ACTIVE | {"planning"}:
        raise ServiceError(status_code=409, detail="还在跑，先暂停或取消再删")
    store.delete(mid)
    return {"ok": True}


async def continue_budget(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    _get(mid, principal)

    def more(x: dict[str, Any]) -> None:
        x["needs"] = None
        x["budget"]["max_runs"] = int(x["budget"].get("runs") or 0) + budget_for(
            [c for c in x["cards"] if c["status"] not in TERMINAL])
    await _upd(mid, more)
    return await _start(mid)


async def _resume_if_waiting(mid: str) -> None:
    """用户处理了等他的事：在跑 / 在等人的工作单接着调度（不重复记「开始干活」）。"""
    m = store.load(mid)
    if m and m["status"] in ("running", "needs_you"):
        if m["status"] == "needs_you":
            await _upd(mid, lambda x: x.update(status="running"))
        scheduler.ensure_loop(mid)


# ── 卡片 ─────────────────────────────────────────────────────────────────────

def _clean_patch(patch: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in patch.items() if k in EDITABLE and v is not None}
    if "title" in out:
        out["title"] = str(out["title"]).strip()[:80] or "未命名任务"
    if "goal" in out:
        out["goal"] = str(out["goal"]).strip()[:4000]
    if "accept" in out:
        out["accept"] = [str(a).strip()[:300] for a in out["accept"] if str(a).strip()][:8]
    if "deps" in out:
        out["deps"] = [str(d) for d in out["deps"]]
    if "write" in out:
        out["write"] = bool(out["write"])
    return out


async def edit_card(mid: str, cid: str, patch: dict[str, Any], principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    if c["status"] in ("running", "review"):
        raise ServiceError(status_code=409, detail="这张卡正在跑，等它停下再改")
    p = _clean_patch(patch)
    if "assignee" in p:
        rs = roster.build()
        trial = {**c, **p}
        ok, why = next(((assign.can_do(b, trial)) for b in rs if b["id"] == p["assignee"]), (False, "名册里没有它"))
        if not ok:
            raise ServiceError(status_code=400, detail=f"不能派给它：{why}")
        p["assign_reason"] = "你指定的"

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        cc.update(p)
        if "write" in p and not p["write"]:
            cc["write_ok"] = False
        cc["updated_at"] = now()
        clean_deps(x["cards"])
    m = await _upd(mid, apply)
    return view(m)


async def add_card(mid: str, data: dict[str, Any], principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if len(m["cards"]) >= MAX_CARDS * 2:
        raise ServiceError(status_code=400, detail="卡片太多了")
    p = _clean_patch(data)
    c = new_card(p.get("title") or "", p.get("goal") or "", p.get("accept") or [], deps=p.get("deps") or [],
                 write=bool(p.get("write")))
    rs = roster.build()
    if p.get("assignee"):
        c["assignee"], c["assign_reason"] = p["assignee"], "你指定的"
    else:
        c["assignee"], c["assign_reason"] = assign.choose(c, rs)

    def apply(x: dict[str, Any]) -> None:
        x["cards"].append(c)
        clean_deps(x["cards"])
    m = await _upd(mid, apply)
    store.append_event(mid, "note", f"加了一张卡「{c['title']}」", card=c["id"])
    await _resume_if_waiting(mid)
    return view(store.load(mid))


async def delete_card(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    if c["status"] in ("running", "review"):
        raise ServiceError(status_code=409, detail="这张卡正在跑，先暂停")

    def apply(x: dict[str, Any]) -> None:
        x["cards"] = [cc for cc in x["cards"] if cc["id"] != cid]
        for cc in x["cards"]:
            cc["deps"] = [d for d in cc.get("deps") or [] if d != cid]
    m = await _upd(mid, apply)
    return view(m)


async def approve_write(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    if not c.get("write"):
        raise ServiceError(status_code=400, detail="这张卡不写文件，不用批准")

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        cc["write_ok"] = True
        if cc["status"] in ("needs_you", "ready"):
            cc["status"] = "ready"
            cc["needs"] = None
    await _upd(mid, apply)
    store.append_event(mid, "note", "你批准了它写文件", card=cid)
    await _resume_if_waiting(mid)
    return view(store.load(mid))


REPLY_ACTIONS = ("retry", "skip", "pass", "reassign")


async def reply(mid: str, cid: str, text: str, action: str, principal: dict[str, Any], bot: str = "") -> dict[str, Any]:
    """在卡上回一句 / 做决定：

    * ``retry``    带着这句话再做一次（返工用尽的再给一次机会；上游失败的不等上游）
    * ``skip``     跳过这张（下游会被告知它没做）
    * ``pass``     结果你看过了，人工判定通过
    * ``reassign`` 换一家做（``bot``）
    """
    if action not in REPLY_ACTIONS:
        raise ServiceError(status_code=400, detail="不认识的操作")
    m = _get(mid, principal)
    c = _card(m, cid)
    if c["status"] in ("running", "review"):
        raise ServiceError(status_code=409, detail="这张卡正在跑，等它停下")
    text = (text or "").strip()[:2000]
    if action == "reassign":
        rs = roster.build()
        ok, why = next((assign.can_do(b, c) for b in rs if b["id"] == bot), (False, "名册里没有它"))
        if not ok:
            raise ServiceError(status_code=400, detail=f"不能派给它：{why}")
    if action == "pass" and not (c.get("summary") or c.get("outputs")):
        raise ServiceError(status_code=400, detail="这张卡还没有结果，不能直接判通过")

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        if text:
            cc["notes"].append({"text": text, "at": now()})
        kind = (cc.get("needs") or {}).get("kind")
        cc["needs"] = None
        cc["updated_at"] = now()
        if action == "skip":
            cc["status"] = "skipped"
        elif action == "pass":
            cc["reviews"].append({"pass": True, "reason": "你看过结果，人工判定通过", "fix": "", "checks": [],
                                  "by": "you", "at": now()})
            cc["status"] = "done"
        else:
            if action == "reassign":
                cc["assignee"], cc["assign_reason"] = bot, "你指定的"
            if kind == "upstream_failed":
                dead = {u["id"] for u in x["cards"] if u["status"] == "failed"}
                cc["deps"] = [d for d in cc.get("deps") or [] if d not in dead]
            if kind == "approve_write":
                cc["write_ok"] = True
            if int(cc.get("attempts") or 0) >= 3:
                cc["attempts"] = 2                      # 再给一次机会
            cc["status"] = "ready"
    await _upd(mid, apply)
    verb = {"retry": "让它再做一次", "skip": "跳过了这张", "pass": "人工判定通过", "reassign": f"改派给 {runner.label(bot)}"}[action]
    store.append_event(mid, "note", f"你{verb}" + (f"：{text}" if text else ""), card=cid)
    await _resume_if_waiting(mid)
    return view(store.load(mid))


# ── 汇报 / 对齐 ──────────────────────────────────────────────────────────────

async def report_now(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    if not m["cards"]:
        raise ServiceError(status_code=400, detail="还没开始，没什么可汇报的")
    partial = m["status"] not in ("done", "cancelled")
    store.append_event(mid, "report", "正在写汇报…")
    await scheduler.write_report(mid, partial=partial)
    store.append_event(mid, "report", "汇报写好了")
    return view(store.load(mid))


async def followup(mid: str, text: str, principal: dict[str, Any]) -> dict[str, Any]:
    """汇报上的批注 → 追加任务卡（对齐）。做完的工作单回到「待确认」，进行中的直接接着跑。"""
    m = _get(mid, principal)
    text = (text or "").strip()
    if len(text) < 2:
        raise ServiceError(status_code=400, detail="写一句你的意见")
    if m["status"] == "planning":
        raise ServiceError(status_code=409, detail="还在拆任务")
    rs = await asyncio.to_thread(roster.build)
    tools = await asyncio.to_thread(runner.program_tools, m["owner"])
    who = scheduler._primary_ready(rs)
    if not who:
        raise ServiceError(status_code=503, detail="没有能用的智能体来拆追加任务")
    ids = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
    names = {t["name"] for t in tools}
    system, prompt = prompts.followup_prompt(m, text, rs, tools)
    try:
        raw = await runner.generate(who, system, prompt)
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(status_code=502, detail=f"拆追加任务失败：{exc}") from exc
    data = prompts.parse_plan(raw) or {}
    cards, problem = prompts.parse_cards(data.get("cards"), ids, names, existing=[c["id"] for c in m["cards"]])
    if not cards:
        raise ServiceError(status_code=502, detail=f"拆追加任务失败：{problem or '回答读不出来'}")
    for c in cards:
        c["assignee"], c["assign_reason"] = assign.choose(c, rs, suggested=c.pop("suggested", ""))
        if not c["accept"]:
            c["accept"] = ["交回的结果直接回应了你的意见"]

    def apply(x: dict[str, Any]) -> None:
        x["followups"].append({"text": text, "at": now(), "cards": [c["id"] for c in cards],
                               "note": str(data.get("note") or "")[:400]})
        x["cards"].extend(cards)
        clean_deps(x["cards"])
        x["budget"]["runs"] = x["budget"].get("runs", 0) + 1
        if x["status"] in ("done", "cancelled", "failed"):
            x["status"] = "draft"
    m = await _upd(mid, apply)
    store.append_event(mid, "plan", f"按你的意见加了 {len(cards)} 张卡" + ("，看一眼再点开始" if m["status"] == "draft" else ""))
    await _resume_if_waiting(mid)
    return view(store.load(mid))


# ── 产出文件 ─────────────────────────────────────────────────────────────────

def output_file(mid: str, cid: str, rel: str, principal: dict[str, Any]) -> Path:
    m = _get(mid, principal)
    _card(m, cid)
    try:
        return store.output_path(mid, cid, rel)
    except FileNotFoundError as exc:
        raise ServiceError(status_code=404, detail="文件已不在了") from exc
    except ValueError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


def output_preview(mid: str, cid: str, rel: str, principal: dict[str, Any]) -> dict[str, Any]:
    p = output_file(mid, cid, rel, principal)
    try:
        return {"ok": True, "name": p.name, "text": "", "truncated": False, **file_preview.payload(p, p.name)}
    except file_preview.PreviewError as exc:
        raise ServiceError(status_code=422, detail=str(exc)) from exc


def outputs(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    _card(m, cid)
    return {"files": store.list_outputs(mid, cid)}


# ── 收件箱 ───────────────────────────────────────────────────────────────────

def inbox_items(principal_email: str, is_admin: bool) -> list[dict[str, Any]]:
    """收件箱的一路来源：Bot 工作单里等你的卡（处理掉就自己消失）。"""
    out = []
    for m in store.all_missions():
        if not (is_admin or _who(m.get("owner") or {}) == principal_email):
            continue
        if m["status"] not in ("running", "needs_you"):
            continue
        if m.get("needs"):
            out.append({"id": f"bot:{m['id']}:budget", "kind": "bot", "level": "warn",
                        "title": f"Bot 工作单「{m['title']}」等你决定", "body": m["needs"].get("text", ""),
                        "ts": int(m["needs"].get("at", m["updated_at"]) * 1000), "link": f"/bots/{m['id']}", "sticky": True})
        for c in waiting_on_you(m):
            need = c.get("needs") or {}
            out.append({"id": f"bot:{m['id']}:{c['id']}", "kind": "bot", "level": "warn",
                        "title": f"「{c['title']}」需要你（{m['title']}）", "body": need.get("text", ""),
                        "ts": int(float(need.get("at") or c["updated_at"]) * 1000),
                        "link": f"/bots/{m['id']}?card={c['id']}", "sticky": True})
    return out

