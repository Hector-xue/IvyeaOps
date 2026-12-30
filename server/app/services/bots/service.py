"""给路由用的门面：归属检查 + 用户的每一个操作。调度细节在 scheduler。

归属：工作单记着建它的人（owner），只有他和管理员看得到、动得了。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

from app.core.errors import ServiceError
from app.services.agent_backends.protocol import AgentError
from app.services import file_preview
from app.services.bots import (
    assign, ci, execution, external, gitwork, home, manager, memory, personas, prompts, roster, runner, scheduler,
    state, store, waits,
)
from app.services.bots.model import (
    MAX_CARDS, MAX_RACERS, MISSION_ACTIVE, TERMINAL, budget_for, card_by_id, card_code, clean_deps,
    estimate_runs, mission_settled, new_card, new_mission, now, progress, waiting_on_you,
)

logger = logging.getLogger("ivyea.services.bots")

#: 每个人同时进行中的工作单上限（防止一句话起十个把额度烧光）
MAX_ACTIVE_PER_USER = 3
EDITABLE = ("title", "goal", "accept", "deps", "assignee", "write", "race", "step_approve", "reasoning_effort")
#: 工作单最多带几份材料、每份最多多少字
MAX_ATTACHMENTS = 6
ATTACHMENT_CHARS = 60_000


def _who(principal: dict[str, Any]) -> str:
    return str(principal.get("email") or principal.get("id") or "")


def _owns(m: dict[str, Any], principal: dict[str, Any]) -> bool:
    return principal.get("role") == "admin" or (_who(m.get("owner") or {}) == _who(principal)
            and (not m.get("manager") or m["owner"].get("id") == principal.get("id")))


def _get(mid: str, principal: dict[str, Any], *, readonly: bool = False, artifact: bool = False) -> dict[str, Any]:
    m = store.load(mid)
    if m is None or not _owns(m, principal):
        raise ServiceError(status_code=404, detail="没有这个工作单")
    if m.get("manager") and not (readonly or artifact):
        raise ServiceError(409, "请在总管对话中确认、暂停或调整方案")
    if m.get("workflow") and not readonly:
        raise ServiceError(409, "新品工作单请使用专用步骤。通用改卡、跳过、代批准或转派均不可用")
    return m


def _card(m: dict[str, Any], cid: str) -> dict[str, Any]:
    c = card_by_id(m, cid)
    if c is None:
        raise ServiceError(status_code=404, detail="没有这张卡")
    return c


def _working(m: dict[str, Any], c: dict[str, Any]) -> bool:
    """这张卡此刻有任务在跑（执行或验收）。暂停后留在「等验收」的卡没人在跑：可以改、可以人工判定通过。"""
    return c["status"] == "running" or (m["id"], c["id"]) in state.card_tasks


async def _upd(mid: str, fn) -> dict[str, Any]:
    try:
        m, _ = await scheduler._update(mid, fn)
    except KeyError as exc:
        raise ServiceError(status_code=404, detail="没有这个工作单") from exc
    return m


def _now_line(m: dict[str, Any]) -> str:
    """侧栏 / 总览上工作单的「此刻」一行：在跑的第一张卡做到哪一步；没在跑就是空。"""
    if m.get("workflow"):
        return m["workflow"].get("message", "")[:100]
    live = scheduler.live(m["id"])
    for c in m.get("cards", []):
        if c["status"] not in ("running", "review"):
            continue
        tail = live.get(c["id"]) or {}
        tr = tail.get("trace") or []
        if tr:
            return f"{tr[-1]['label']} {tr[-1]['target']}".strip()[:100]
        return str(tail.get("step") or c.get("last_step") or ("验收中" if c["status"] == "review" else "开始了…"))[:100]
    return ""


def summary(m: dict[str, Any]) -> dict[str, Any]:
    manager_info = m.get("manager") or {}
    return {
        "manager_busy": bool(manager_info.get("busy")),
        "manager_discussion": bool(manager_info and m["status"] == "draft" and not manager_info.get("proposal")),
        "id": m["id"], "title": m["title"], "status": m["status"], "goal": m["goal"][:200],
        "workflow": (m.get("workflow") or {}).get("kind", ""),
        "progress": progress(m), "needs": len(waiting_on_you(m)) + (1 if m.get("needs") else 0),
        "created_at": m["created_at"], "updated_at": m["updated_at"], "error": m.get("error") or "",
        "owner": _who(m.get("owner") or {}), "now": _now_line(m),
        "running": sum(1 for c in m.get("cards", []) if c["status"] in ("running", "review")),
        "workspace": (m.get("workspace") or "").rstrip("/").rsplit("/", 1)[-1],
    }


def view(m: dict[str, Any]) -> dict[str, Any]:
    out = dict(m)
    if m.get("manager"):
        out["manager"] = {k: v for k, v in m["manager"].items() if k not in ("history", "epoch", "turn")}
    out["owner"] = _who(m.get("owner") or {})
    out["progress"] = progress(m)
    out["estimate"] = 0 if m.get("workflow") else estimate_runs(m["cards"])
    out["live"] = scheduler.live(m["id"])
    out["looping"] = scheduler.is_looping(m["id"])
    out["seq"] = store.last_seq(m["id"])
    out["codes"] = {c["id"]: card_code(m, c["id"]) for c in m["cards"]}
    # 在排队等别的工作单让出引擎的卡：{卡 id: 在等哪几家}（卡片上写「排队 · 等 X」，不然看着像卡死了）
    out["queued"] = {cid: who for (mm, cid), who in state.queued.items()
                     if mm == m["id"] and (card_by_id(m, cid) or {}).get("status") == "ready"}
    # 每一家都给：卡片编辑里选「逐步审批 / 几家同时做」时要提前说清楚这一家支不支持，不只是已经分派到的
    out["live_caps"] = runner.all_live_caps()
    return out


# ── 名册 ─────────────────────────────────────────────────────────────────────

def get_roster(fresh: bool = False, principal: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """名册 + 每家此刻在做哪几张卡、做到哪一步（只列你看得到的工作单：别人的卡标题不给，只计数）。

    ``busy`` = 它自己手上几张（分身单独算）；``engine_busy`` = 它落到的那家引擎正在跑几张（分身和引擎共用）。
    """
    rs = roster.build(fresh=fresh)
    seats = dict(scheduler._busy)
    count: dict[str, int] = {}
    doing: dict[str, list[dict[str, Any]]] = {}
    cache: dict[str, Optional[dict[str, Any]]] = {}
    for mid, cid in scheduler.running_cards():
        if mid not in cache:
            cache[mid] = store.load(mid)
        m = cache[mid]
        c = card_by_id(m, cid) if m else None
        if not c:
            continue
        who = execution.bots_of(c)
        for b in who:
            count[b] = count.get(b, 0) + 1
        if principal is not None and not _owns(m, principal):
            continue
        tail = scheduler.live(mid).get(cid) or {}
        tr = tail.get("trace") or []
        last = tr[-1] if tr else None
        step = f"{last['label']} {last['target']}".strip() if last else (tail.get("step") or c.get("last_step") or "")
        for b in who:
            doing.setdefault(b, []).append({"mission": mid, "mission_title": m["title"], "card": cid,
                                            "card_title": c["title"], "status": c["status"], "step": step[:120],
                                            "since": c.get("started_at")})
    mem = memory.counts(principal, [b["id"] for b in rs]) if principal is not None else {}
    for b in rs:
        b["busy"] = count.get(b["id"], 0)
        b["engine_busy"] = seats.get(b.get("engine") or b["id"], 0)
        b["doing"] = doing.get(b["id"], [])
        b["memory"] = mem.get(b["id"], 0)
    return {"bots": rs}


# ── 记忆 / 家会话（ADR-0084）──────────────────────────────────────────────────

def _known_bot(bot: str) -> None:
    if bot not in {b["id"] for b in roster.build()}:
        raise ServiceError(status_code=404, detail="名册里没有这一家")


def memory_list(bot: str, principal: dict[str, Any]) -> dict[str, Any]:
    _known_bot(bot)
    rows = sorted(memory.items(principal, bot), key=lambda x: -float(x.get("at") or 0))
    return {"bot": bot, "items": rows, "max": memory.MAX_ITEMS}


def memory_add(bot: str, text: str, principal: dict[str, Any]) -> dict[str, Any]:
    _known_bot(bot)
    if not memory.clean(text):
        raise ServiceError(status_code=400, detail="写一句要它记住的话")
    memory.add(principal, bot, [text], {"kind": "manual"})
    return memory_list(bot, principal)


def memory_remove(bot: str, item_id: str, principal: dict[str, Any]) -> dict[str, Any]:
    if not memory.remove(principal, bot, item_id):
        raise ServiceError(status_code=404, detail="没有这一条")
    return memory_list(bot, principal)


def memory_clear(bot: str, principal: dict[str, Any]) -> dict[str, Any]:
    memory.clear(principal, bot)
    return memory_list(bot, principal)


def memory_tidy(bot: str, principal: dict[str, Any]) -> dict[str, Any]:
    before, after = memory.tidy(principal, bot)
    return {**memory_list(bot, principal), "removed": before - after}


def open_home(bot: str, principal: dict[str, Any]) -> dict[str, Any]:
    try:
        return home.open_home(bot, principal, roster.build())
    except home.HomeError as e:
        raise ServiceError(status_code=400, detail=str(e)) from e


def set_roster(bot_id: str, role: Optional[str], enabled: Optional[bool]) -> dict[str, Any]:
    ids = {b["id"] for b in roster.build()}
    if bot_id not in ids:
        raise ServiceError(status_code=404, detail="名册里没有这一家")
    if personas.is_persona(bot_id) and role is not None:
        personas.update(bot_id, role=role)          # 分身的角色存在分身自己身上，名册偏好只管停用
        role = None
    return roster.set_pref(bot_id, role=role, enabled=enabled)


# ── 自建 Bot（分身，ADR-0082）────────────────────────────────────────────────

def persona_templates() -> dict[str, Any]:
    return {"templates": personas.TEMPLATES, "max": personas.MAX_PERSONAS}


def _check_engine(engine: Optional[str]) -> None:
    from app.services.agent_backends import registry
    if engine and engine not in registry.ids():
        raise ServiceError(status_code=400, detail="没有这一家智能体")


def create_persona(name: str, role: str, brief: str, engine: str) -> dict[str, Any]:
    _check_engine(engine)
    try:
        p = personas.create(name, role, brief, engine=engine, created_by="you")
    except ValueError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc
    return {"persona": p}


def update_persona(pid: str, patch: dict[str, Any]) -> dict[str, Any]:
    _check_engine(patch.get("engine"))
    try:
        p = personas.update(pid, **{k: v for k, v in patch.items() if k in ("name", "role", "brief", "engine")})
    except KeyError as exc:
        raise ServiceError(status_code=404, detail="没有这个分身") from exc
    except ValueError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc
    return {"persona": p}


def delete_persona(pid: str) -> dict[str, Any]:
    """删掉分身。派给它的卡下一轮会被调度器改派（名册里没它了）；在跑的那张跑完为止。"""
    if (personas.get(pid) or {}).get("employee"):
        raise ServiceError(409, "内置员工请在名册停用。重新启用时会保留对话和设置")
    if not personas.delete(pid):
        raise ServiceError(status_code=404, detail="没有这个分身")
    return {"ok": True}


# ── 工作单 ───────────────────────────────────────────────────────────────────

def list_missions(principal: dict[str, Any]) -> dict[str, Any]:
    items = [summary(m) for m in store.all_missions() if _owns(m, principal)]
    items.sort(key=lambda x: -x["updated_at"])
    return {"items": items}


def _attachments(items: list[dict[str, Any]], principal: dict[str, Any]) -> list[dict[str, Any]]:
    """新工作单带的材料：视频按编号取「视频档案」（只认上传的人自己的），文档用前端抽好的正文。"""
    from app.services import video_digest as vd

    out = []
    for a in (items or [])[:MAX_ATTACHMENTS]:
        if a.get("kind") == "video":
            job = vd.load(str(a.get("video") or ""))
            if job is None or (principal.get("role") != "admin" and job.owner != _who(principal)):
                raise ServiceError(status_code=404, detail="附的视频找不到了（超过 7 天会自动清掉）")
            if job.status != "done":
                raise ServiceError(status_code=409, detail=f"视频「{job.name}」还没看完，等它处理好再建")
            out.append({"name": job.name, "kind": "video", "video": job.id,
                        "text": (job.meta or {}).get("dossier", "")[:ATTACHMENT_CHARS]})
        else:
            text = str(a.get("text") or "").strip()
            if text:
                out.append({"name": str(a.get("name") or "文档")[:160], "kind": "doc", "text": text[:ATTACHMENT_CHARS]})
    return out


def _workspace(path: str, principal: dict[str, Any]) -> str:
    """代码类工作单的工作区：只给管理员（它能在这台机器的仓库里开分支、改代码），而且必须是 git 仓库。"""
    path = (path or "").strip()
    if not path:
        return ""
    if principal.get("role") != "admin":
        raise ServiceError(status_code=403, detail="只有管理员能让 Bot 在本机代码仓库里干活")
    try:
        return gitwork.repo_root(path)
    except gitwork.GitError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc


async def create_manager(principal, *, goal, attachments, workspace, reasoning_effort, leader, executor, business=False,
                         public_research=False, public_query=""):
    with gitwork.local_only():
        repo = _workspace(workspace, principal)
    m = await manager.create(goal, principal, _attachments(attachments, principal), repo,
                             reasoning_effort, leader, executor, MAX_ACTIVE_PER_USER, business=business,
                             public_research=public_research, public_query=public_query)
    return view(m)


async def manager_command(mid, principal, *, action, revision, text, decision=""):
    return view(await manager.command(mid, principal, action, revision, text, MAX_ACTIVE_PER_USER, decision))


async def create(goal: str, principal: dict[str, Any], *, auto_start: bool = False,
                 attachments: Optional[list[dict[str, Any]]] = None, workspace: str = "",
                 trigger: Optional[dict[str, Any]] = None, requested_by: Optional[dict[str, Any]] = None,
                 confirm_prompts: bool = False, source: Optional[dict[str, Any]] = None,
                 title: str = "", reasoning_effort: str = "adaptive", prepared: bool = False) -> dict[str, Any]:
    if reasoning_effort not in runner.BOT_CHOICES:
        raise ServiceError(status_code=400, detail="未知推理档位")
    goal = (goal or "").strip()
    if len(goal) < 4:
        raise ServiceError(status_code=400, detail="目标写具体一点（至少一句话）")
    active = [m for m in store.all_missions() if _owns(m, principal) and _who(m["owner"]) == _who(principal)
              and not m.get("workflow") and m["status"] in MISSION_ACTIVE | {"planning"}]
    if len(active) >= MAX_ACTIVE_PER_USER:
        raise ServiceError(status_code=409, detail=f"你已经有 {len(active)} 个工作单在跑了，等它们做完或暂停一个再开新的")
    mats = _attachments(attachments or [], principal)
    ws = _workspace(workspace, principal)
    m = new_mission(goal, principal, title=title)
    m["reasoning_effort"] = reasoning_effort
    m["auto_start"] = bool(auto_start)
    m["attachments"] = mats
    m["workspace"] = ws
    m["trigger"] = trigger
    m["requested_by"] = requested_by
    m["external"] = external.has_external(goal) or any(external.has_external(a.get("text") or "") for a in mats)
    m["confirm_prompts"] = bool(confirm_prompts)
    m["source"] = source
    if prepared:
        # 确定性规则已经给出事实与交付要求，建草稿不调用模型。
        card = new_card(m["title"], goal, ["核对数据出处和范围", "列出证据、建议和待确认项"])
        m.update(status="draft", auto_start=False, cards=[card], plan_note="经营规则创建，点击开始后再分析")
        m["budget"]["max_runs"] = budget_for([card])
        store.save(m)
        store.append_event(m["id"], "plan", "已生成分析草稿，等待开始")
        return view(m)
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
    return view(_get(mid, principal, readonly=True))


async def events(mid: str, principal: dict[str, Any], after: int, wait: float, card: str = "") -> dict[str, Any]:
    _get(mid, principal, readonly=True)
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
    async with manager.control(mid):
        return await _delete(mid, principal)


async def _delete(mid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal, artifact=True)
    if m.get("manager") and (m["status"] not in ("cancelled", "done") or m["manager"]["busy"]
                             or m["owner"].get("id") != principal.get("id")):
        raise ServiceError(409, "请由创建者在停止总管后删除")
    if m["status"] in MISSION_ACTIVE | {"planning"}:
        raise ServiceError(status_code=409, detail="还在跑，先暂停或取消再删")
    if m.get("workspace"):
        if m.get("manager"):
            # 调整方案时旧卡连同代码副本一起保留，只有创建者删除整单时才一并清理。
            revisions = [*m["manager"].get("history", []), m]
            ids = dict.fromkeys(c["id"] for revision in revisions for c in revision["cards"] if c.get("write"))
            if not all(store.valid_id(cid) for cid in ids):
                raise ServiceError(409, "任务卡编号异常，未清理代码副本")
            with gitwork.local_only():
                for cid in ids:
                    await asyncio.to_thread(gitwork.remove_card, m["workspace"], store.code_dir(mid), mid, cid)
        else:
            await asyncio.to_thread(gitwork.cleanup, m["workspace"], store.mission_dir(mid), mid)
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
    if out.get("reasoning_effort") and out["reasoning_effort"] not in runner.BOT_CHOICES:
        raise ServiceError(status_code=400, detail="未知推理档位")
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
    if "step_approve" in out:
        out["step_approve"] = bool(out["step_approve"])
    if "race" in out:
        race = [str(b) for b in dict.fromkeys(out["race"] or []) if str(b)][:MAX_RACERS]
        out["race"] = race if len(race) >= 2 else []
        if out["race"]:
            out["assignee"] = race[0]
    return out


async def edit_card(mid: str, cid: str, patch: dict[str, Any], principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    if _working(m, c):
        raise ServiceError(status_code=409, detail="这张卡正在跑，等它停下再改")
    p = _clean_patch(patch)
    if c.get("program") and p.get("reasoning_effort"):
        raise ServiceError(status_code=400, detail="程序卡不用模型，不能设置推理档位")
    if p.get("race"):
        if c.get("program"):
            raise ServiceError(status_code=400, detail="程序卡不用赛跑：程序算的结果每次都一样")
        rs = roster.build()
        for b in p["race"]:
            ok, why = next(((assign.can_do(x, {**c, **p})) for x in rs if x["id"] == b), (False, "名册里没有它"))
            if not ok:
                raise ServiceError(status_code=400, detail=f"{runner.label(b)} 不能参赛：{why}")
        engines = [roster.engine_of(b, rs) for b in p["race"]]
        if len(set(engines)) < len(engines):
            raise ServiceError(status_code=400, detail="同一个引擎上的分身不能互相赛跑：它们共用一个登录，比的其实是同一家。换不同的智能体参赛")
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
    c["reasoning_effort"] = p.get("reasoning_effort", "")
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
    if _working(m, c):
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


async def approve_prompt(mid: str, cid: str, text: str, principal: dict[str, Any]) -> dict[str, Any]:
    """「派活前先给我看」：放行（``text`` 空 = 照原样发；不空 = 发你改过的这版）。"""
    m = _get(mid, principal)
    c = _card(m, cid)
    need = c.get("needs") or {}
    if need.get("kind") != "prompt":
        raise ServiceError(status_code=409, detail="这张卡现在不在等你看提示词")
    text = (text or "").strip()[:20000]
    edited = bool(text) and text != (need.get("draft") or "").strip()

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        cc["prompt_ok"] = True
        if edited:
            cc["prompt_override"] = {"attempt": int(cc.get("attempts") or 0) + 1, "text": text, "at": now()}
        cc["needs"] = None
        cc["status"] = "ready"
        cc["updated_at"] = now()
    await _upd(mid, apply)
    store.append_event(mid, "note", "你看过要发的话，" + ("改了再发" if edited else "照原样放行"), card=cid)
    await _resume_if_waiting(mid)
    return view(store.load(mid))


async def stop_waiting(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    """「别等了」：撞额度在等重置的卡，不自动接了，留给你改派 / 跳过。"""
    _get(mid, principal)
    hit: dict[str, bool] = {}
    await _upd(mid, lambda x: hit.update(ok=waits.stop_waiting(x, cid)))
    if not hit.get("ok"):
        raise ServiceError(status_code=409, detail="这张卡没在等额度重置")
    store.append_event(mid, "note", "你说别等额度重置了", card=cid)
    return view(store.load(mid))


async def ci_fix(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    """PR 检查没过：带着失败日志让它在同一个分支上改好再推。"""
    _get(mid, principal)
    try:
        await _upd(mid, lambda x: ci.apply_fix(x, cid))
    except ci.CiError as exc:
        raise ServiceError(status_code=409, detail=str(exc)) from exc
    store.append_event(mid, "note", "你让它照 PR 检查的失败日志改", card=cid)
    scheduler.ensure_loop(mid)
    return view(store.load(mid))


async def ci_stop(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    """别盯这个 PR 的检查了。"""
    _get(mid, principal)

    def f(x: dict[str, Any]) -> None:
        ci.stop(x, cid)
        if x["status"] == "needs_you" and mission_settled(x):
            x["status"] = "done"
    try:
        await _upd(mid, f)
    except ci.CiError as exc:
        raise ServiceError(status_code=409, detail=str(exc)) from exc
    store.append_event(mid, "note", "不盯 PR 检查了", card=cid)
    return view(store.load(mid))


REPLY_ACTIONS = ("retry", "skip", "pass", "reassign", "answer", "pick")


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
    if _working(m, c):
        raise ServiceError(status_code=409, detail="这张卡正在跑，等它停下")
    text = (text or "").strip()[:2000]
    if action == "pick":
        if not any(e["bot"] == bot and e.get("ok") for e in c.get("race_entries") or []):
            raise ServiceError(status_code=400, detail="这一家没有交回能用的结果")
        await execution.adopt_entry(mid, cid, bot, by_user=True)
        await _resume_if_waiting(mid)
        return view(store.load(mid))
    if action == "answer":
        if not text:
            raise ServiceError(status_code=400, detail="写一句回答（或点一个选项）")
        if (c.get("needs") or {}).get("kind") != "question":
            raise ServiceError(status_code=409, detail="它现在没在问你")

        def ans(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            if cc.get("qa"):
                cc["qa"][-1]["a"] = text
            cc["needs"] = None
            cc["status"] = "ready"
            cc["updated_at"] = now()
        await _upd(mid, ans)
        store.append_event(mid, "note", f"你回答了：{text}", card=cid)
        await _resume_if_waiting(mid)
        return view(store.load(mid))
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
        if action == "retry" and kind == "review" and not text and (cc.get("summary") or cc.get("outputs")):
            cc["status"] = "review"
        elif action == "skip":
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
    if action == "retry" and (c.get("needs") or {}).get("kind") == "review" and not text:
        verb = "要求重新验收，沿用已有结果"
    store.append_event(mid, "note", f"你{verb}" + (f"：{text}" if text else ""), card=cid)
    await _resume_if_waiting(mid)
    return view(store.load(mid))


# ── 跑着的时候：插话 / 逐步审批 / 拆细 ───────────────────────────────────────

async def steer(mid: str, cid: str, text: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    text = (text or "").strip()[:2000]
    if not text:
        raise ServiceError(status_code=400, detail="写一句要补充的话")
    if c["status"] in TERMINAL:
        raise ServiceError(status_code=409, detail="这张卡已经结束了。要接着改就在汇报上提意见（追加任务）")
    rs = await asyncio.to_thread(roster.build)
    target = prompts.leading_mention(text, rs)
    if target and target["id"] != c.get("assignee") and not (c.get("race") and target["id"] in c["race"]):
        ok, why = assign.can_do(target, c)
        if not ok:
            raise ServiceError(status_code=400, detail=f"不能转给 {target['label']}：{why}")
        how = await execution.hand_off(mid, cid, text, target["id"], target["label"])
        await _resume_if_waiting(mid)
        return {"how": how, "mission": view(store.load(mid))}
    how = await execution.steer(mid, cid, text)
    if how == "noted":
        await _resume_if_waiting(mid)
    return {"how": how, "mission": view(store.load(mid))}


def resolve_permission(mid: str, cid: str, pid: str, decision: str, principal: dict[str, Any]) -> dict[str, Any]:
    _card(_get(mid, principal), cid)
    if not execution.resolve_ask(mid, cid, pid, decision):
        raise ServiceError(status_code=409, detail="这一步已经处理过了（或者超时、卡片停了）")
    return {"ok": True}


async def split(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    if _working(m, c) or c["status"] in TERMINAL:
        raise ServiceError(status_code=409, detail="只能拆还没做 / 卡住的卡")
    if c.get("program"):
        raise ServiceError(status_code=400, detail="程序卡不用拆")
    try:
        n = await scheduler.split_card(mid, cid)
    except ValueError as exc:
        raise ServiceError(status_code=400, detail=str(exc)) from exc
    except AgentError as exc:
        raise ServiceError(status_code=502, detail=f"拆细失败：{exc}") from exc
    await _resume_if_waiting(mid)
    return {"n": n, "mission": view(store.load(mid))}


# ── 代码类：看改动 / 合并 / 开 PR ─────────────────────────────────────────────

def diff(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal, artifact=True)
    c = _card(m, cid)
    if not c.get("git"):
        raise ServiceError(status_code=404, detail="这张卡没有代码改动")
    return {"git": c["git"], "diff": execution.card_diff(mid, c), "review_version": 2}


async def merge(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    g = c.get("git") or {}
    if not g.get("branch"):
        raise ServiceError(status_code=404, detail="这张卡没有代码改动")
    if g.get("merged"):
        raise ServiceError(status_code=409, detail="已经合并过了")
    if _working(m, c):
        raise ServiceError(status_code=409, detail="还在跑，等它做完")
    try:
        head = await asyncio.to_thread(gitwork.merge, m["workspace"], g["branch"], f"合并 Bot 卡「{c['title']}」（{g['branch']}）")
    except gitwork.GitError as exc:
        raise ServiceError(status_code=409, detail=str(exc)) from exc
    await _upd(mid, lambda x: card_by_id(x, cid)["git"].update(merged=head))
    store.append_event(mid, "note", f"你把改动合进了工作区（{head[:8]}）", card=cid)
    return view(store.load(mid))


async def open_pr(mid: str, cid: str, principal: dict[str, Any]) -> dict[str, Any]:
    m = _get(mid, principal)
    c = _card(m, cid)
    g = c.get("git") or {}
    if not g.get("branch"):
        raise ServiceError(status_code=404, detail="这张卡没有代码改动")
    if g.get("pr"):
        return {"url": g["pr"], "mission": view(m)}
    who = external.label(m.get("requested_by"))
    body = (f"{c.get('goal') or c['title']}\n\n---\n{(c.get('summary') or '')[:4000]}\n\n（IvyeaOps Bot 工作单 {mid}"
            + (f"；应 {who} 要求" if who else "") + "）")
    try:
        url = await asyncio.to_thread(gitwork.push_pr, m["workspace"], g["branch"], c["title"], body)
    except gitwork.GitError as exc:
        raise ServiceError(status_code=409, detail=str(exc)) from exc
    await _upd(mid, lambda x: card_by_id(x, cid)["git"].update(pr=url, ci=ci.initial()))
    store.append_event(mid, "note", f"推上去开了 PR：{url}（盯着它的检查，没过会叫你）", card=cid)
    return {"url": url, "mission": view(store.load(mid))}


async def review_comments(mid: str, cid: str, comments: list[dict[str, Any]], text: str,
                          principal: dict[str, Any], *, expected_commit: str = "") -> dict[str, Any]:
    """按 API 原有的批量和字段上限完整保存。旧客户端没有版本，仍按原格式接受。"""
    _get(mid, principal)
    lines = []
    for row in comments:
        body = str(row.get("text") or "").strip()
        if not body:
            continue
        end = int(row.get("line") or 0)
        start = int(row.get("start_line") or end)
        if start > end or start < 0:
            raise ServiceError(400, "请核对批注的起止行号")
        where = "旧版" if row.get("side") == "old" else "新版"
        span = str(end) if start == end else f"{start}–{end}"
        lines.append(f"- {row.get('file') or ''} {where}第 {span} 行：{body}")
    if not lines and not (text or "").strip():
        raise ServiceError(400, "至少写一条意见")
    version = f"（基于提交 {expected_commit}）" if expected_commit else ""
    msg = f"对改动的意见{version}：\n" + "\n".join(lines) + (f"\n{text.strip()}" if (text or "").strip() else "")

    def back(x: dict[str, Any]) -> None:
        # 等待工作单写锁时，另一轮执行可能已完成。所有判定都以锁内的最新卡片为准。
        cc = _card(x, cid)
        git = cc.get("git") or {}
        if expected_commit and git.get("commit") != expected_commit:
            raise ServiceError(409, "代码版本已更新，请重新核对批注对应的行")
        if _working(x, cc):
            raise ServiceError(409, "还在跑，等它做完")
        if git.get("merged"):
            raise ServiceError(409, "已经合并了。要再改就加一张卡")
        cc["notes"].append({"text": msg, "at": now()})
        cc["needs"] = None
        if int(cc.get("attempts") or 0) >= 3:
            cc["attempts"] = 2
        cc["status"] = "ready"
        cc["updated_at"] = now()
    await _upd(mid, back)
    store.append_event(mid, "rework", f"你对改动提了 {len(lines) or 1} 条意见，让它照着改", card=cid)
    m = store.load(mid)
    if m["status"] in ("done", "cancelled", "failed"):
        await _upd(mid, lambda x: x.update(status="running", finished_at=None))
        scheduler.ensure_loop(mid)
    else:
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
        raw = await runner.generate(who, system, prompt, mission=m, stage="追加任务")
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
    m = _get(mid, principal, artifact=True)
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
    m = _get(mid, principal, artifact=True)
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
        for cid, lv in state.live(m["id"]).items():
            for a in lv.get("asks") or []:
                c = card_by_id(m, cid) or {"title": cid}
                out.append({"id": f"bot:{m['id']}:{cid}:ask:{a['id']}", "kind": "bot", "level": "warn",
                            "title": f"「{c['title']}」等你批准一步操作（{m['title']}）", "body": a["title"],
                            "ts": int(float(a["at"]) * 1000), "link": f"/bots/{m['id']}?card={cid}", "sticky": True})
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

