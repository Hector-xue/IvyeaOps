"""调度：拆解、挨个 / 并行执行、找人、汇报、重启恢复。一张卡怎么执行、验收、交互在 ``execution``。

* 每个「进行中」的工作单一个调度循环（``_loop``）：挑能开始的卡 → 派人 → 起执行任务 → 等任一张做完或有人操作 → 再挑；
* 同一家智能体（同一个登录）同时只跑一张卡：命令行订阅会互相挤；程序 Bot 同时两张；赛跑的卡占参赛的每一家；
* 状态全部落盘（store），进程重启后 ``recover()`` 把「执行中」的卡放回待执行、接着跑。

改工作单一律走 ``state.update(mid, fn)``；此刻的内存状态（在跑的卡、占用、尾巴）在 ``state``。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from app.services.agent_backends.protocol import AgentError
from app.services.bots import assign, execution, manager_steps, personas, prompts, references, roster, runner, state, store
from app.services.bots.model import (
    MAX_DEPTH, PROGRAM_BOT, blocked_by_write, budget_for, card_by_id, card_code, clean_deps,
    deps_dead, mission_settled, now, runnable, waiting_on_you,
)

logger = logging.getLogger("ivyea.services.bots")

#: 一个工作单同时最多跑几张卡
MISSION_PARALLEL = 3
#: 每家同时跑几张（程序 Bot 例外，见 _slots）
AGENT_SLOTS = 1
PROGRAM_SLOTS = 2
#: 调度循环没事时多久醒一次（兜底：正常是被事件叫醒）
TICK = 5.0

# 给 service / 路由用的此刻状态（同一份对象）
_busy = state.busy
_update = state.update
_spawn = state.spawn
live = state.live
running_cards = state.running_cards
is_looping = state.is_looping
wait_change = state.wait_change


def _slots(bot_id: str) -> int:
    return PROGRAM_SLOTS if bot_id == PROGRAM_BOT else AGENT_SLOTS


def _primary_ready(rs: list[dict[str, Any]]) -> str:
    # 拆任务 / 汇报由真智能体来：分身是给执行和验收分工用的
    agents = [b for b in rs if b["kind"] == "agent" and b["ready"] and b.get("enabled", True)
              and (b.get("caps") or {}).get("text") and not b.get("persona")]
    pick = next((b for b in agents if b.get("primary")), None) or (agents[0] if agents else None)
    return pick["id"] if pick else ""


def writers(rs: list[dict[str, Any]], limited: Callable[[str], bool] = lambda _: False) -> list[str]:
    """能拆任务的几家，按先后：全局智能体在前，其余照名册顺序；刚撞过上限的挪到最后。纯函数。

    拆任务只是一次写字，谁来写都行：全局那家撞上限了（比如 Grok 免费档短时限流），换下一家接着拆，
    不让整张工作单因为一家没额度就拆不了（2026-12-17）。
    """
    agents = [b for b in rs if b["kind"] == "agent" and b["ready"] and b.get("enabled", True)
              and (b.get("caps") or {}).get("text") and not b.get("persona")]
    order = sorted(range(len(agents)), key=lambda i: (bool(limited(agents[i]["id"])), not agents[i].get("primary"), i))
    return [agents[i]["id"] for i in order]


#: 这几种失败换一家接着拆（出错 / 回答读不出来不换：换了多半一样，照旧报给人看）
SWITCH_ON = ("limit", "unavailable")


def _limited(bot_id: str) -> bool:
    from app.services.agent_backends import limits
    return limits.recent_hit(bot_id) is not None


def _needs_line(m: dict[str, Any], cid: str, text: str) -> str:
    code = card_code(m, cid) if cid else ""
    return f"{text}（卡 {code}）" if code else text


# ── 拆解 ─────────────────────────────────────────────────────────────────────

async def plan(mid: str) -> None:
    """拆成白板（status: planning → draft / failed）。"""
    m = store.load(mid)
    if m is None:
        return
    rs = await asyncio.to_thread(roster.build)
    exploratory = not m.get("workspace") and references.exploring(m["goal"])
    tools = [] if exploratory else await asyncio.to_thread(runner.program_tools, m["owner"])
    order = writers(rs, _limited)
    if not order:
        await state.update(mid, lambda x: x.update(status="failed", error="没有能用的智能体来拆任务：到 系统配置 → 智能体 先接好一家"))
        return
    planner = order[0]
    primary = _primary_ready(rs)
    if planner != primary and primary:
        state.event(mid, "plan", f"{runner.label(primary)} 刚撞过额度上限，先让 {runner.label(planner)} 来拆")
    state.event(mid, "plan", f"{runner.label(planner)} 正在拆任务…")
    ids = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
    names = {t["name"] for t in tools}
    cards: list[dict[str, Any]] = []
    data: dict[str, Any] = {}
    complaint, error, used = "", "", 0
    # 只剩一家引擎能用：允许中控给自己建分身分工（ADR-0082）
    self_bots = personas.MAX_AUTO if not exploratory and prompts.engines_ready(rs) < 2 else 0
    made: dict[str, str] = {}
    tried = {planner}
    tries = 0
    while tries < 2:
        system, prompt = prompts.plan_prompt(m["goal"], rs, tools, complaint=complaint,
                                             attachments=m.get("attachments") or [], workspace=m.get("workspace") or "",
                                             self_bots=self_bots)
        try:
            text = await runner.generate(planner, system, prompt, mission=m, stage="拆解")
            used += 1
        except AgentError as exc:
            nxt = next((b for b in order if b not in tried), "") if exc.kind in SWITCH_ON else ""
            if not nxt:
                error = str(exc)
                break
            why = "额度用完了" if exc.kind == "limit" else "现在用不了"
            state.event(mid, "plan", f"{runner.label(planner)} {why}，换一家")
            state.event(mid, "plan", f"{runner.label(nxt)} 正在拆任务…")
            planner = nxt
            tried.add(nxt)
            continue
        tries += 1
        data = prompts.parse_plan(text) or {}
        wanted = prompts.declared_bots(data) if self_bots else []
        if wanted:
            made = await asyncio.to_thread(personas.ensure, wanted, created_by=planner)
            if made:
                rs = await asyncio.to_thread(roster.build)
                ids = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
        cards, complaint = prompts.parse_cards(prompts.bind_new_bots(data.get("cards"), made), ids, names)
        if not data:
            complaint = "回答不是合法的 JSON"
        elif exploratory and (len(cards) != 1 or cards[0]["write"] or cards[0]["program"]):
            cards, complaint = [], "探索性问题只拟一张只读方案卡，不调用程序或创建实现卡"
        if cards and not complaint:
            break
    if not cards:
        reason = error or f"拆出来的结果用不了（{complaint}）"

        def fail(x: dict[str, Any]) -> bool:
            x["budget"] = {**x["budget"], "runs": x["budget"]["runs"] + used}
            if x["status"] != "planning":          # 拆的时候被取消了：保持取消
                return False
            x.update(status="failed", error=reason)
            return True
        _, applied = await state.update(mid, fail)
        if applied:
            state.event(mid, "error", f"拆任务失败：{reason}")
        return
    clean_deps(cards)
    busy: dict[str, int] = {}
    for c in cards:
        c["assignee"], c["assign_reason"] = assign.choose(c, rs, busy, suggested=c.pop("suggested", ""))
        if complaint and not c["accept"]:
            c["accept"] = ["交回的结果直接完成了「要做什么」里写的事"]

    def apply(x: dict[str, Any]) -> bool:
        x["budget"] = {**x["budget"], "runs": x["budget"]["runs"] + used}
        if x["status"] != "planning":              # 拆的时候被取消了：拆好的白板不要了，状态保持取消
            return False
        x["cards"] = cards
        x["title"] = str(data.get("title") or x["title"])[:60]
        x["plan_note"] = str(data.get("note") or "")[:600]
        x["status"] = "draft"
        x["error"] = ""
        x["budget"]["max_runs"] = budget_for(cards)
        return True
    _, applied = await state.update(mid, apply)
    if not applied:
        state.event(mid, "note", "拆完的时候工作单已经取消了，拆好的卡没放上白板")
        return
    if made:
        state.event(mid, "plan", f"{runner.label(planner)} 给自己建了分身：" + "、".join(made) + "（能力市场 → 智能体 里能改、能删）")
    state.event(mid, "plan", f"拆成了 {len(cards)} 张卡，等你看一眼再开始")


# ── 调度循环 ─────────────────────────────────────────────────────────────────

def ensure_loop(mid: str) -> None:
    if is_looping(mid):
        state.poke(mid)
        return
    state.loops[mid] = state.spawn(_loop(mid))


async def _loop(mid: str) -> None:
    wake = state.wake.setdefault(mid, asyncio.Event())
    try:
        while True:
            wake.clear()
            m = store.load(mid)
            if m is None or m.get("workflow") or m["status"] != "running":
                return
            rs = await asyncio.to_thread(roster.build)
            if m.get("manager"):
                await manager_steps.advance(m, rs)
                continue
            started, queued = await _tick(mid, rs)
            mine = [k for k in state.card_tasks if k[0] == mid]
            if not mine and not started and not queued:
                m = store.load(mid)
                if m is None or m.get("workflow") or m["status"] != "running":
                    return
                if mission_settled(m):
                    await _finish(mid)
                    return
                await _park(mid)
                return
            try:
                await asyncio.wait_for(wake.wait(), TICK)
            except asyncio.TimeoutError:
                pass
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 调度自己出错要落在工作单上，不能静默停住
        logger.exception("Bot 调度出错 %s", mid)
        msg = f"调度出错，已暂停：{exc}"
        try:
            await state.update(mid, lambda x: x.update(status="paused", error=msg))
            state.event(mid, "error", msg)
        except KeyError:
            pass
    finally:
        if state.loops.get(mid) is asyncio.current_task():
            state.loops.pop(mid, None)
        for k in [k for k in state.queued if k[0] == mid]:      # 不调度了就不算在排队
            state.queued.pop(k, None)


def needs_prompt_check(m: dict[str, Any], c: dict[str, Any], racers: list[str]) -> bool:
    """工作单开了「派活前先给我看」：交给智能体的单家卡第一次派出前停下等人看（程序卡、赛跑卡不停）。纯函数。"""
    return bool(m.get("confirm_prompts")) and c.get("assignee") != PROGRAM_BOT and len(racers) < 2 \
        and not c.get("prompt_ok")


async def _tick(mid: str, rs: list[dict[str, Any]]) -> tuple[int, int]:
    """一轮：把该找人的放进「需要你」、预算检查、起能开始的卡、接上没人管的验收。

    返回 ``(这轮起了几张, 几张在排队等别的工作单让出引擎)``。排队的不算「没事可做」：调度循环
    接着等（别的工作单的卡做完会叫醒它），不把工作单挂成「需要你」。
    """
    to_start: list[str] = []
    to_review: list[str] = []
    notices: list[tuple[str, str]] = []
    waits: list[tuple[str, str]] = []

    def step(m: dict[str, Any]) -> None:
        # 验收做到一半被停下（暂停 / 服务重启）的卡：结果还在，只把验收补上，不重新执行
        for c in m["cards"]:
            if c["status"] == "review" and (mid, c["id"]) not in state.card_tasks:
                to_review.append(c["id"])
        for c in blocked_by_write(m):
            state.mark_needs(m, c, "approve_write", "这张卡要在磁盘上写文件（表格、网页、图片），你批准后才开始。")
            notices.append((c["id"], f"「{c['title']}」要写文件，等你批准"))
        for c in m["cards"]:
            if c["status"] == "ready" and deps_dead(m, c):
                dead = [card_by_id(m, d)["title"] for d in deps_dead(m, c)]
                state.mark_needs(m, c, "upstream_failed", f"它要用的「{'、'.join(dead)}」失败了。可以让它不等上游直接做，或者跳过。")
                notices.append((c["id"], f"「{c['title']}」的上游失败了"))
        b = m["budget"]
        if b.get("max_runs") and b.get("runs", 0) >= b["max_runs"] and runnable(m):
            if not m.get("needs"):
                m["needs"] = {"kind": "budget", "at": now(),
                              "text": f"已经调用智能体 {b['runs']} 次，到了这个工作单的上限（预估的两倍）。要继续就点「继续」。"}
                notices.append(("", "调用次数到上限了，等你决定要不要继续"))
            return
        running_here = sum(1 for k in state.card_tasks if k[0] == mid)
        busy = dict(state.busy)
        for c in runnable(m):
            if running_here >= MISSION_PARALLEL:
                break
            usable = {b["id"] for b in rs if assign.can_do(b, c)[0]}
            if c.get("assignee") not in usable:
                old = c.get("assignee")
                c["assignee"], c["assign_reason"] = assign.choose(c, rs, busy)
                if not c["assignee"]:
                    state.mark_needs(m, c, "no_bot", c["assign_reason"])
                    notices.append((c["id"], f"「{c['title']}」没人能接"))
                    continue
                if old:
                    state.event(mid, "assign", f"{roster.label_of(old, rs)} 现在用不了，改派给 {roster.label_of(c['assignee'], rs)}", card=c["id"])
            racers = execution.bots_of(c)
            if len(racers) >= 2:
                usable_all = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
                gone = [r for r in racers if r not in usable_all]
                if gone:
                    state.mark_needs(m, c, "no_bot", f"参赛的 {'、'.join(roster.label_of(r, rs) for r in gone)} 现在用不了：改一下参赛名单")
                    notices.append((c["id"], f"「{c['title']}」有参赛的智能体用不了"))
                    continue
            if needs_prompt_check(m, c, racers):
                draft = prompts.exec_prompt(m, {**c, "attempts": int(c.get("attempts") or 0) + 1},
                                            execution._upstream(m, c), workdir="")[1]
                state.mark_needs(m, c, "prompt", f"派给 {roster.label_of(c['assignee'], rs)} 之前先给你看要发的这段话："
                                 "可以直接放行，也可以改了再发。", draft=draft[:20000])
                notices.append((c["id"], f"「{c['title']}」等你看过要发给智能体的话"))
                continue
            seats = [roster.engine_of(r, rs) for r in racers]     # 占位按引擎算（分身和引擎共用一个登录）
            full = [e for e in seats if busy.get(e, 0) >= _slots(e)]
            if full:
                # 被占着：是被这个工作单自己的卡占的，等它做完就行；被别的工作单占的要说一声在排队
                if not to_start and not any(k[0] == mid for k in state.card_tasks):
                    waits.append((c["id"], "、".join(roster.label_of(e, rs) for e in full)))
                continue
            for e in seats:
                busy[e] = busy.get(e, 0) + 1
            c["status"] = "running"
            c["attempts"] = int(c.get("attempts") or 0) + 1
            c["runs"] = int(c.get("runs") or 0) + 1
            c["started_at"] = now()
            c["needs"] = None
            c["last_step"] = ""
            if c["assignee"] != PROGRAM_BOT:
                m["budget"]["runs"] = m["budget"].get("runs", 0) + len(execution.bots_of(c))
            to_start.append(c["id"])
            running_here += 1
    m, _ = await state.update(mid, step)
    for cid, who in waits:
        if (mid, cid) not in state.queued:
            state.event(mid, "wait", f"排队：{who} 正在做别的工作单的卡，空出来就接着做", card=cid)
        state.queued[(mid, cid)] = who
    for cid, text in notices:
        state.event(mid, "needs", text, card=cid)
    if notices:
        await state.notify("bot.needs_you", f"Bot 工作单「{m['title']}」需要你",
                           "；".join(_needs_line(m, cid, t) for cid, t in notices), "warn")
    for cid in to_start:
        c = card_by_id(m, cid)
        bots = execution.bots_of(c)
        seats = [roster.engine_of(b, rs) for b in bots]
        for e in seats:
            state.busy[e] = state.busy.get(e, 0) + 1
        state.card_bots[(mid, cid)] = seats
        nth = f"（第 {c['attempts']} 次）" if c["attempts"] > 1 else ""
        who = "、".join(roster.label_of(b, rs) for b in bots)
        state.queued.pop((mid, cid), None)
        state.event(mid, "start", f"{who} 开始做{nth}", card=cid, bot=bots[0])
        state.card_tasks[(mid, cid)] = state.spawn(execution.run_card(mid, cid, rs))
    for cid in to_review:
        if (mid, cid) in state.card_tasks:
            continue
        state.event(mid, "review", "接着验收（上次验收到一半停下了，结果还在，不重新做）", card=cid)
        state.card_tasks[(mid, cid)] = state.spawn(execution.review_card(mid, cid, rs))
    return len(to_start) + len(to_review), len(waits)


async def _park(mid: str) -> None:
    """没有能做的了、也没在跑的：有卡等人 → 工作单进「需要你」；什么都没有 → 也算等人（说清楚）。"""
    def park(m: dict[str, Any]) -> None:
        if m["status"] == "running":
            m["status"] = "needs_you"
    m, _ = await state.update(mid, park)
    if not waiting_on_you(m) and not m.get("needs"):
        state.event(mid, "needs", "没有能开始的卡了（依赖没满足或都在等你），看一下白板")


async def _finish(mid: str) -> None:
    await state.update(mid, lambda x: x.update(status="reporting"))
    state.event(mid, "report", "全部做完了，正在写汇报…")
    await write_report(mid, partial=False)

    def done(m: dict[str, Any]) -> None:
        m["status"] = "done"
        m["finished_at"] = now()
    m, _ = await state.update(mid, done)
    n = {s: sum(1 for c in m["cards"] if c["status"] == s) for s in ("done", "failed", "skipped")}
    body = f"完成 {n['done']} 张" + (f"，失败 {n['failed']} 张" if n["failed"] else "") + (f"，跳过 {n['skipped']} 张" if n["skipped"] else "")
    state.event(mid, "report", f"汇报写好了：{body}")
    await state.notify("bot.report", f"Bot 工作单「{m['title']}」做完了", body, "warn" if n["failed"] else "info")
    await state.fire_done(m)


# ── 拆细（用户点的）─────────────────────────────────────────────────────────

async def split_card(mid: str, cid: str) -> int:
    """中控把一张卡拆成子卡。返回拆出几张。失败抛 AgentError / ValueError（给人看的原因）。"""
    m = store.load(mid)
    c = card_by_id(m, cid) if m else None
    if c is None:
        raise ValueError("没有这张卡")
    if int(c.get("depth") or 0) >= MAX_DEPTH:
        raise ValueError(f"已经拆到第 {MAX_DEPTH} 层了，不能再拆")
    rs = await asyncio.to_thread(roster.build)
    tools = await asyncio.to_thread(runner.program_tools, m["owner"])
    who = _primary_ready(rs)
    if not who:
        raise ValueError("没有能用的智能体来拆")
    state.event(mid, "plan", f"{runner.label(who)} 正在把这张拆细…", card=cid)
    system, prompt = prompts.split_prompt(m, c, rs, tools)
    text = await runner.generate(who, system, prompt, mission=m, card=c, stage="拆细")
    await state.update(mid, lambda x: x["budget"].__setitem__("runs", x["budget"].get("runs", 0) + 1))
    data = prompts.parse_plan(text) or {}
    raw = data.get("cards") if isinstance(data.get("cards"), list) else []
    n = await execution.split_into(mid, cid, raw, rs, by="you")
    if not n:
        raise ValueError("拆出来的结果用不了（至少要两张有效的子卡）")
    return n


# ── 汇报 ─────────────────────────────────────────────────────────────────────

async def write_report(mid: str, *, partial: bool) -> None:
    m = store.load(mid)
    if m is None:
        return
    rs = await asyncio.to_thread(roster.build)
    facts = prompts.facts_table(m, lambda b: roster.label_of(b, rs))
    who = _primary_ready(rs)
    body, used = "", 0
    if who:
        system, prompt = prompts.report_prompt(m)
        try:
            body = await runner.generate(who, system, prompt, mission=m, stage="汇报")
            used = 1
        except AgentError as exc:
            body = f"> AI 没写出汇报：{exc}。上面这张表是记录里的事实。"
    else:
        body = "> 没有能写汇报的智能体。上面这张表是记录里的事实。"
    head = "> 这是进行到一半时的汇报，后面的卡还在跑。\n\n" if partial else ""
    text = f"{head}## 各任务状态（程序按记录生成）\n\n{facts}\n\n{body}"
    try:
        (store.mission_dir(mid) / "汇报.md").write_text(text, encoding="utf-8")
    except OSError:
        pass

    def apply(x: dict[str, Any]) -> None:
        x["report"] = {"text": text, "at": now(), "partial": partial, "by": who}
        x["budget"]["runs"] = x["budget"].get("runs", 0) + used
    await state.update(mid, apply)


# ── 停 / 取消 / 恢复 ─────────────────────────────────────────────────────────

async def stop_cards(mid: str) -> None:
    """停掉这个工作单正在跑的卡（等它们收完尾）。"""
    tasks = [t for (m, _), t in list(state.card_tasks.items()) if m == mid]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    loop = state.loops.get(mid)
    if loop and not loop.done():
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)


def recover() -> list[str]:
    """进程刚起来：上次没跑完的接着跑。返回要恢复调度的工作单 id（调用方决定要不要真的起循环）。"""
    resume: list[str] = []
    for m in store.all_missions():
        if m.get("workflow"):
            continue  # 新品流程只按实际任务与工单回执继续，不能被通用调度器重做
        if m.get("manager"):
            if manager_steps.restore(m):
                resume.append(m["id"])
            continue
        changed = False
        if m["status"] == "planning":
            m["status"] = "failed"
            m["error"] = "拆任务时服务重启了，点「重新拆」再来一次"
            changed = True
        if m["status"] in ("running", "reporting", "needs_you"):
            for c in m["cards"]:
                if c["status"] == "running":
                    c["status"] = "ready"
                    c["attempts"] = max(0, int(c.get("attempts") or 1) - 1)
                    changed = True
                    store.append_event(m["id"], "note", "服务重启了，这张卡重新开始", card=c["id"])
            # 验收中的卡：结果已经交回来了，留在「等验收」，调度起来后只补验收（_tick 的 to_review）
            reviewing = any(c["status"] == "review" for c in m["cards"])
            if m["status"] == "reporting" or (m["status"] == "needs_you" and reviewing):
                m["status"] = "running"
                changed = True
            if m["status"] == "running":
                resume.append(m["id"])
        if changed:
            store.save(m)
    return resume
