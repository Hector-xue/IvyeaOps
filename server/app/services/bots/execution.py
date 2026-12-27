"""执行一张卡：执行 → 读标记（提问 / 拆细）→ 落产出（代码类提交改动）→ 验收 / 赛跑评选 → 过 / 返工 / 找人。

跑着的时候的交互也在这里收口（ADR-0081）：

* **插话** ``steer``：那一家支持 inject（有 chat() 且 caps.inject）就当场送进这一轮；不支持、或没接上，
  就**停下这一次、带着已经写出来的部分和这句话重跑**（不算一次返工）。按能力分，不按是哪一家。
* **逐步审批**：卡片开了 ``step_approve`` 且那一家支持（caps.permissions）时，每个改东西的操作停在卡片上等人点；
  不支持的照旧跑在隔离目录（代码类是独立 worktree），做完看改动再决定合不合并。
* **提问**：执行者整段只回 ``[[ASK]]{...}`` → 卡片进「需要你 · 它在问」，用户答了带着问答接着做。所有智能体一样。
* **拆细**：执行者回 ``[[SPLIT]]{...}`` → 拆出子卡，原卡变成「等子卡做完再汇总」。
* **赛跑**：``race`` 里几家同时做（各在自己的子目录 / worktree），一家不在赛跑里的评委挑最好的。
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from app.services import file_preview
from app.services.agent_backends.protocol import AgentError
from app.services.agent_backends import steps as tool_steps
from app.services.bots import (
    assign, external, gitwork, interact, memory, personas, prompts, roster, runner, state, store, trace, waits,
)
from app.services.bots.model import (
    MAX_ATTEMPTS, MAX_CARDS_NESTED, MAX_DEPTH, after_review, card_by_id, card_code, clean_deps, now,
)

logger = logging.getLogger("ivyea.services.bots")


def _upstream(m: dict[str, Any], c: dict[str, Any]) -> list[dict[str, Any]]:
    return [u for u in (card_by_id(m, d) for d in c.get("deps") or []) if u]


def bots_of(c: dict[str, Any]) -> list[str]:
    """这张卡跑起来要占哪几家：赛跑 = 全部参赛的；否则 = 执行者。"""
    race = [b for b in c.get("race") or [] if b]
    return race if len(race) >= 2 else [c.get("assignee") or ""]


async def run_card(mid: str, cid: str, rs: list[dict[str, Any]]) -> None:
    key = (mid, cid)
    state.live_tail[key] = {"text": "", "step": "", "trace": []}
    try:
        m = store.load(mid)
        c = card_by_id(m, cid) if m else None
        if c is None:
            return
        workdir = store.card_dir(mid, cid)
        if c.get("program"):
            ok = await _exec_program(mid, m, c, workdir)
        elif len(bots_of(c)) >= 2:
            ok = await _exec_race(mid, m, c, workdir, rs)
            if ok == "judged":
                return
        else:
            ok = await _exec_agent(mid, m, c, c["assignee"], workdir, rs)
        if ok:
            await _review(mid, cid, rs)
    except asyncio.CancelledError:
        restart = key in state.restarting
        state.restarting.discard(key)
        partial = (state.live_tail.get(key) or {}).get("text", "")

        def back(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            # 验收中（结果已交回）被暂停：留在「等验收」，继续时只补验收；插话 / 转派要带着新话重做，照旧放回
            back_from = ("running", "review") if restart else ("running",)
            if cc and cc["status"] in back_from:
                cc["status"] = "ready"
                cc["attempts"] = max(0, int(cc.get("attempts") or 1) - 1)
                if restart:
                    cc["partial"] = partial[-6000:]
        try:
            await asyncio.shield(state.update(mid, back))
            if restart:
                state.event(mid, "steer", "带着你的话重新开始", card=cid)
        except Exception:  # noqa: BLE001 —— 停的时候工作单已被删之类，不要紧
            logger.debug("停下卡片时没能放回待执行", exc_info=True)
        if not restart:
            raise
    except Exception as exc:  # noqa: BLE001 —— 一张卡出意外不能拖垮调度
        logger.exception("Bot 卡片执行出错 %s/%s", mid, cid)
        msg = f"执行出了意外：{exc}"
        await state.update(mid, lambda x: fail_or_retry(x, cid, msg))
        state.event(mid, "error", msg, card=cid)
    finally:
        tr = (state.live_tail.get(key) or {}).get("trace") or []
        if tr:
            try:
                await asyncio.shield(state.update(mid, lambda x: _keep_trace(x, cid, tr)))
            except Exception:  # noqa: BLE001 —— 工作单已被删之类：步骤记录丢了不要紧
                logger.debug("步骤记录没落上", exc_info=True)
        _release(mid, cid)


def _release(mid: str, cid: str) -> None:
    """一张卡的任务收尾：让出引擎、清掉内存状态，叫醒所有调度（别的工作单可能在排队等这一家）。"""
    key = (mid, cid)
    for b in state.card_bots.pop(key, []):
        state.busy[b] = max(0, state.busy.get(b, 1) - 1)
    state.card_tasks.pop(key, None)
    state.live_tail.pop(key, None)
    state.ix.close(key)
    state.poke(mid)
    state.poke_all()


async def review_card(mid: str, cid: str, rs: list[dict[str, Any]]) -> None:
    """只补验收：结果已经交回、验收做到一半被停下（暂停 / 服务重启）的卡。不占执行者的位置。"""
    key = (mid, cid)
    state.live_tail[key] = {"text": "", "step": "", "trace": []}
    try:
        await _review(mid, cid, rs)
    except asyncio.CancelledError:
        raise                                   # 又被暂停：卡还在「等验收」，下次继续再补
    except Exception as exc:  # noqa: BLE001 —— 验收出意外交给人看，不能拖垮调度
        logger.exception("Bot 补验收出错 %s/%s", mid, cid)
        msg = f"验收出了意外：{exc}"
        await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, cid), "review", f"{msg}：你看一下结果，满意就点「通过」"))
        state.event(mid, "error", msg, card=cid)
    finally:
        _release(mid, cid)


def _keep_trace(m: dict[str, Any], cid: str, tr: list[dict[str, Any]]) -> None:
    """这一次的步骤记录落进卡片。交回了结果 = 挂着的步骤都算做完；被停下 / 出错 = 标成没做完。"""
    c = card_by_id(m, cid)
    if c is None:
        return
    ok = c["status"] in ("review", "done") or bool(c.get("summary") and (c.get("finished_at") or 0) >= (c.get("started_at") or 0))
    c["trace"] = trace.finish(tr, ok)


def fail_or_retry(m: dict[str, Any], cid: str, reason: str) -> None:
    c = card_by_id(m, cid)
    if c is None:
        return
    c["updated_at"] = now()
    if int(c.get("attempts") or 0) < MAX_ATTEMPTS:
        c["status"] = "ready"
        c["last_step"] = reason
    else:
        state.mark_needs(m, c, "failed", f"试了 {c['attempts']} 次都没成：{reason}")


def progress(mid: str, cid: str, prefix: str = "", by: str = "") -> Callable[[str, str], None]:
    key = (mid, cid)
    last = {"at": 0.0}

    def on(kind: str, text: str) -> None:
        cur = state.live_tail.get(key)
        if cur is None:
            return
        if kind == "tool":
            cur["trace"] = trace.apply(cur.get("trace") or [], tool_steps.parse(text), by=by)
            state.poke(mid)
        elif kind == "text":
            if not prefix:
                cur["text"] = (cur["text"] + text)[-state.LIVE_TAIL:]
            state.poke(mid)
        elif kind == "step":
            cur["step"] = (prefix + text)[:200]
            t = now()
            if t - last["at"] >= state.STEP_EVERY:
                last["at"] = t
                store.append_event(mid, "step", (prefix + text)[:300], card=cid)
            state.poke(mid)
    return on


def _save_result(workdir: Path, text: str) -> None:
    (workdir / "结果.md").write_text(text or "（没有交回正文）", encoding="utf-8")


# ── 代码类：worktree ────────────────────────────────────────────────────────

async def _git_dir(mid: str, m: dict[str, Any], c: dict[str, Any], suffix: str = "") -> Optional[dict[str, Any]]:
    """代码类工作单里写文件的卡：开 / 复用这张卡的 worktree。不是代码类返回 None。"""
    if not (m.get("workspace") and c.get("write")):
        return None
    name = c["id"] + (f"-{suffix}" if suffix else "")
    return await asyncio.to_thread(gitwork.ensure, m["workspace"], store.mission_dir(mid), mid, name)


async def _git_commit(mid: str, c: dict[str, Any], g: dict[str, Any], workdir: Path) -> dict[str, Any]:
    m = store.load(mid) or {}
    msg = f"{c['title']}（IvyeaOps Bot 工作单 {mid}）{external.commit_suffix(m.get('requested_by'))}"
    res = await asyncio.to_thread(gitwork.commit, g["path"], g["base"], msg)
    try:
        (workdir / "改动.diff").write_text(res["diff"][:gitwork.DIFF_KEEP], encoding="utf-8")
    except OSError:
        pass
    return {"branch": g["branch"], "base": g["base"], "path": g["path"], "commit": res["commit"],
            "files": res["files"][:300], "changed": res["changed"], "merged": "", "pr": ""}


def card_diff(mid: str, c: dict[str, Any]) -> str:
    """这张卡的改动全文（赛跑的取胜出那一家的）。"""
    base = store.card_dir(mid, c["id"])
    p = base / f"race-{c['race_winner']}" / "改动.diff" if c.get("race_winner") else base / "改动.diff"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


# ── 一家执行 ─────────────────────────────────────────────────────────────────

async def _interaction(mid: str, c: dict[str, Any], bot: str) -> tuple[Optional[interact.CardAsks], Any]:
    """按这一家的能力开插话箱 / 逐步审批。"""
    key = (mid, c["id"])
    lc = runner.live_caps(bot)
    asks: Optional[interact.CardAsks] = None
    if c.get("step_approve") and c.get("write"):
        if lc["permissions"]:
            async def on_wait(p: interact.Pending) -> None:
                state.event(mid, "approve", f"等你批准：{p.title}", card=c["id"])
                m = store.load(mid)
                code = card_code(m, c["id"]) if m else ""
                await state.notify("bot.needs_you", f"Bot 等你批准一步操作（卡 {code}）", p.title, "warn")

            async def on_done(p: interact.Pending, d: str) -> None:
                verb = {"approve": "批准了", "session": "批准了（这张卡后面都不再问）", "deny": "拒绝了",
                        "abort": "拒绝并让它停下"}.get(d, d)
                state.event(mid, "approve", f"你{verb}：{p.title}", card=c["id"])
            asks = interact.CardAsks(on_wait=on_wait, on_done=on_done)
        else:
            state.event(mid, "note", f"{runner.label(bot)} 不支持逐步审批：它在隔离目录里做完，你看结果 / 改动再决定", card=c["id"])
    _, inbox = state.ix.open(key, asks, lc["inject"])
    return asks, inbox


async def _exec_agent(mid: str, m: dict[str, Any], c: dict[str, Any], bot: str, workdir: Path, rs) -> bool:
    g = await _git_dir(mid, m, c)
    cwd = Path(g["path"]) if g else workdir
    if g:
        c = {**c, "git": g}
    system, prompt = prompts.exec_prompt(m, c, _upstream(m, c), workdir=str(cwd))
    ov = c.get("prompt_override") or {}
    if ov.get("text") and int(ov.get("attempt") or 0) == int(c.get("attempts") or 0):
        prompt = ov["text"]                       # 派活前你看过、改过的那一版（只管那一次；返工按新情况重拼）
    owner = m.get("owner") or {}
    system += memory.for_prompt(owner, bot)      # 它之前记下的 + 怎么记（ADR-0084）
    asks, inbox = await _interaction(mid, c, bot)
    kw: dict[str, Any] = {}
    if asks is not None:
        kw.update(ask=asks.ask, approve_writes=True)
    if inbox is not None:
        kw["inbox"] = inbox
    try:
        out = await runner.run_agent(bot, system, prompt, mission=m, card=c, cwd=str(cwd), write=bool(c.get("write")),
                                     on_progress=progress(mid, c["id"]), goal_mode=c.get("goal_mode", True), **kw)
    except AgentError as exc:
        await _agent_failed(mid, c["id"], bot, exc, rs)
        return False
    finally:
        state.ix.close((mid, c["id"]))
    if asks is not None and asks.aborted:
        await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, c["id"]), "aborted",
                                                           "你让它停下了。可以补一句话让它再做一次，或者跳过。"))
        state.event(mid, "needs", "你让它停下了", card=c["id"])
        return False
    if await _handle_marks(mid, c["id"], bot, out.text, rs, cost=(out.cost_usd, out.cost_cny)):
        return False
    body, learned = await asyncio.to_thread(memory.absorb, owner, bot, out.text,
                                            {"kind": "card", "mission": mid, "card": c["id"]})
    engine = getattr(out, "engine", "") or roster.engine_of(bot, rs)
    out = runner.RunOutcome(text=body, cost_usd=out.cost_usd, cost_cny=out.cost_cny, engine=engine)
    if learned:
        state.event(mid, "note", f"{runner.label(bot)} 记下了 {len(learned)} 条：" + "；".join(x["text"][:40] for x in learned),
                    card=c["id"])
    _save_result(workdir, out.text)
    git = await _git_commit(mid, c, g, workdir) if g else None
    outputs = store.list_outputs(mid, c["id"])

    def done(x: dict[str, Any]) -> None:
        cc = card_by_id(x, c["id"])
        cc["summary"] = out.text[:20000]
        cc["executor_engine"] = engine
        cc["outputs"] = outputs
        cc["partial"] = ""
        _add_cost(cc, (out.cost_usd, out.cost_cny))
        if git:
            prev = cc.get("git") or {}
            # 再做一次（比如照 PR 检查日志修）：同一个分支，已经开的 PR 和盯检查的状态留着
            cc["git"] = {**git, **{k: prev[k] for k in ("pr", "ci") if prev.get(k)}}
        cc["status"] = "review"
        cc["finished_at"] = now()
        cc["updated_at"] = now()
    await state.update(mid, done)
    extra = f"，产出 {len(outputs)} 个文件" if len(outputs) > 1 else ""
    if git:
        extra += f"，改了 {len(git['files'])} 个文件" if git["changed"] else "，代码没有改动"
    state.event(mid, "result", f"交回了结果（{len(out.text)} 字{extra}），等验收", card=c["id"])
    return True


async def _handle_marks(mid: str, cid: str, bot: str, text: str, rs, *, cost: tuple[float, float]) -> bool:
    """执行者回的是提问 / 拆细：处理掉，返回 True（这次不进验收）。"""
    ask = prompts.parse_ask(text)
    if ask:
        def park(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            cc["qa"] = [*(cc.get("qa") or []), {"q": ask["question"], "options": ask["options"], "a": "", "at": now()}]
            cc["attempts"] = max(0, int(cc.get("attempts") or 1) - 1)     # 问话不算一次返工
            _add_cost(cc, cost)
            state.mark_needs(x, cc, "question", ask["question"], options=ask["options"])
        m, _ = await state.update(mid, park)
        state.event(mid, "needs", f"{runner.label(bot)} 在问：{ask['question']}", card=cid)
        await state.notify("bot.needs_you", f"Bot 在问你（卡 {card_code(m, cid)}）", ask["question"], "warn")
        return True
    raw = prompts.parse_split(text)
    if raw:
        made = await split_into(mid, cid, raw, rs, by=bot)
        if made:
            await state.update(mid, lambda x: _add_cost(card_by_id(x, cid), cost))
        return made > 0
    return False


def _add_cost(cc: Optional[dict[str, Any]], cost: tuple[float, float]) -> None:
    if cc is None:
        return
    cc["cost_usd"] = round(float(cc.get("cost_usd") or 0) + float(cost[0] or 0), 4)
    cc["cost_cny"] = round(float(cc.get("cost_cny") or 0) + float(cost[1] or 0), 4)


async def split_into(mid: str, cid: str, raw: list[Any], rs: list[dict[str, Any]], *, by: str) -> int:
    """把一张卡拆成子卡（执行者要求的，或用户点「拆细」中控拆的）。返回拆出几张；拆不了返回 0。"""
    ids = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
    names = {t["name"] for t in await asyncio.to_thread(runner.program_tools, (store.load(mid) or {}).get("owner") or {})}
    cards, _ = prompts.parse_cards(raw[:prompts.SPLIT_MAX], ids, names)
    if len(cards) < 2:
        return 0
    holder: dict[str, Any] = {}

    def apply(x: dict[str, Any]) -> None:
        parent = card_by_id(x, cid)
        if parent is None or int(parent.get("depth") or 0) >= MAX_DEPTH:
            return
        room = MAX_CARDS_NESTED - len(x["cards"])
        if room < 2:
            holder["full"] = True
            return
        kids = cards[:room]
        busy = dict(state.busy)
        for k in kids:
            k["parent"] = cid
            k["depth"] = int(parent.get("depth") or 0) + 1
            if parent.get("reasoning_effort") and not k.get("program"):
                k["reasoning_effort"] = parent["reasoning_effort"]
            if parent.get("write") and not k.get("program"):
                k["write"] = True
                k["write_ok"] = bool(parent.get("write_ok"))
            k["assignee"], k["assign_reason"] = assign.choose(k, rs, busy, suggested=k.pop("suggested", ""))
            if not k["accept"]:
                k["accept"] = ["交回的结果完成了「要做什么」里写的事"]
        at = x["cards"].index(parent) + 1
        x["cards"][at:at] = kids
        parent["deps"] = [*(parent.get("deps") or []), *(k["id"] for k in kids)]
        parent["integrator"] = True
        parent["status"] = "ready"
        parent["needs"] = None
        parent["attempts"] = max(0, int(parent.get("attempts") or 1) - 1)
        parent["updated_at"] = now()
        clean_deps(x["cards"])
        x["budget"]["max_runs"] = int(x["budget"].get("max_runs") or 0) + 4 * len(kids)
        holder["n"] = len(kids)
    await state.update(mid, apply)
    if holder.get("full"):
        state.event(mid, "note", f"想拆细，但白板已经 {MAX_CARDS_NESTED} 张卡了，这张照原样做", card=cid)
        return 0
    n = holder.get("n", 0)
    if n:
        who = "你让中控" if by == "you" else runner.label(by)
        state.event(mid, "plan", f"{who}把这张拆成了 {n} 张子卡，子卡做完它再汇总", card=cid)
    return n


async def _agent_failed(mid: str, cid: str, bot: str, exc: AgentError, rs: list[dict[str, Any]]) -> None:
    reason = str(exc)
    if exc.kind == "unconfirmed":
        await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, cid), "failed", reason))
        state.event(mid, "needs", reason, card=cid)
        return
    if exc.kind == "limit":
        holder: dict[str, Any] = {}

        def swap(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            # 额度是引擎的：同一个引擎上的分身也一起排除，不然改派过去还是撞
            dead = roster.engine_of(bot, rs)
            other, why = assign.choose(cc, rs, dict(state.busy), exclude=[b["id"] for b in rs if (b.get("engine") or b["id"]) == dead])
            cc["attempts"] = max(0, int(cc.get("attempts") or 1) - 1)    # 没干成不算一次
            if other:
                cc["assignee"], cc["assign_reason"] = other, f"{roster.label_of(bot, rs)} 额度用完了，改派"
                cc["status"] = "ready"
                holder["to"] = other
            else:
                at = waits.plan_resume(exc.resets_at or waits.reset_from_quota(dead))
                tail = (f"{waits.when(at)} 左右额度重置后自动接着做（不想等就改派 / 跳过）" if at
                        else f"别的智能体也接不了：{why}")
                state.mark_needs(x, cc, "limit", f"{reason}。{tail}", **({"resume_at": at} if at else {}))
                holder["at"] = at
        await state.update(mid, swap)
        if holder.get("to"):
            state.event(mid, "assign", f"{roster.label_of(bot, rs)} 额度用完了，改派给 {roster.label_of(holder['to'], rs)}", card=cid)
        elif holder.get("at"):
            state.event(mid, "wait", f"额度用完了，{waits.when(holder['at'])} 左右重置后自动接着做", card=cid)
        else:
            state.event(mid, "needs", f"额度用完了：{reason}", card=cid)
        return
    await state.update(mid, lambda x: fail_or_retry(x, cid, reason))
    state.event(mid, "error", f"没干成：{reason}", card=cid)


# ── 赛跑 ─────────────────────────────────────────────────────────────────────

async def _exec_race(mid: str, m: dict[str, Any], c: dict[str, Any], workdir: Path, rs) -> Any:
    racers = bots_of(c)
    up = _upstream(m, c)
    state.event(mid, "race", "几家同时做：" + "、".join(roster.label_of(b, rs) for b in racers), card=c["id"])

    async def one(bot: str) -> dict[str, Any]:
        g = await _git_dir(mid, m, c, suffix=bot)
        d = Path(g["path"]) if g else workdir / f"race-{bot}"
        d.mkdir(parents=True, exist_ok=True)
        cc = {**c, "git": g} if g else c
        system, prompt = prompts.exec_prompt(m, cc, up, workdir=str(d))
        try:
            out = await runner.run_agent(bot, system, prompt, mission=m, card=c, cwd=str(d), write=bool(c.get("write")),
                                         goal_mode=c.get("goal_mode", True),
                                         on_progress=progress(mid, c["id"], prefix=f"{roster.label_of(bot, rs)}：", by=bot))
        except AgentError as exc:
            return {"bot": bot, "ok": False, "error": str(exc), "text": ""}
        entry = {"bot": bot, "ok": True, "text": out.text[:20000], "error": "", "cost_usd": out.cost_usd,
                 "engine": getattr(out, "engine", "") or roster.engine_of(bot, rs),
                 "dir": "" if g else f"race-{bot}"}
        if g:
            rd = workdir / f"race-{bot}"          # 改动.diff 落在卡片目录下各家的子目录里
            rd.mkdir(parents=True, exist_ok=True)
            entry["git"] = await _git_commit(mid, c, g, rd)
        return entry

    entries = list(await asyncio.gather(*(one(b) for b in racers)))
    ok = [e for e in entries if e["ok"] and e["text"].strip()]

    def keep(x: dict[str, Any]) -> None:
        cc = card_by_id(x, c["id"])
        cc["race_entries"] = entries
        cc["cost_usd"] = round(float(cc.get("cost_usd") or 0) + sum(float(e.get("cost_usd") or 0) for e in entries), 4)
        cc["outputs"] = store.list_outputs(mid, c["id"])
        cc["updated_at"] = now()
    await state.update(mid, keep)
    for e in entries:
        if not e["ok"]:
            state.event(mid, "error", f"{roster.label_of(e['bot'], rs)} 没做成：{e['error']}", card=c["id"])
    if not ok:
        await state.update(mid, lambda x: fail_or_retry(x, c["id"], "参赛的几家都没做成"))
        return False
    if len(ok) == 1:
        await adopt_entry(mid, c["id"], ok[0]["bot"], note=f"只有 {roster.label_of(ok[0]['bot'], rs)} 做成了")
        return "judged"
    racer_engines = {roster.engine_of(r, rs) for r in racers} | {e.get("engine") for e in entries}
    judge, _ = assign.reviewer_for("", [b for b in rs if (b.get("engine") or b["id"]) not in racer_engines])
    if not judge:
        await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, c["id"]), "race_pick",
                                                           "几家都交回了结果，但没有不参赛的智能体来评。你挑一份。"))
        state.event(mid, "needs", "等你从几份结果里挑一份", card=c["id"])
        return "judged"
    state.live_tail.setdefault((mid, c["id"]), {"text": "", "step": ""})["step"] = f"{roster.label_of(judge, rs)} 正在评选…"
    state.event(mid, "review", f"{roster.label_of(judge, rs)} 在评选 {len(ok)} 份结果", card=c["id"], bot=judge)
    system, prompt = prompts.judge_prompt(m, c, ok, lambda b: roster.label_of(b, rs))
    verdict, used, reason = None, 0, ""
    for _ in range(2):
        try:
            text = await runner.generate(judge, system, prompt, mission=m, card=c, stage="评选")
            used += 1
        except AgentError as exc:
            reason = str(exc)
            break
        verdict = prompts.parse_judge(text, [e["bot"] for e in ok])
        if verdict:
            break
        reason = "评选的回答读不出来"
    if verdict is None:
        def pick(x: dict[str, Any]) -> None:
            x["budget"]["runs"] = x["budget"].get("runs", 0) + used
            state.mark_needs(x, card_by_id(x, c["id"]), "race_pick", f"{reason}：你从几份结果里挑一份")
        await state.update(mid, pick)
        state.event(mid, "needs", reason, card=c["id"])
        return "judged"
    await adopt_entry(mid, c["id"], verdict["winner"], verdict=verdict, judge=judge, used=used)
    return "judged"


async def adopt_entry(mid: str, cid: str, bot: str, *, verdict: Optional[dict[str, Any]] = None, judge: str = "",
                      used: int = 0, note: str = "", by_user: bool = False) -> None:
    """把赛跑里的一份定为这张卡的结果。有评选结论就照「验收」处理（过 / 返工 / 找人）；
    只有一份做成（note）就进普通验收；用户挑的直接通过。"""
    holder: dict[str, Any] = {}

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        e = next((e for e in cc.get("race_entries") or [] if e["bot"] == bot), None)
        if e is None:
            return
        cc["summary"] = e.get("text") or ""
        cc["race_winner"] = bot
        cc["executor_engine"] = e.get("engine") or ""
        if e.get("git"):
            cc["git"] = e["git"]
        x["budget"]["runs"] = x["budget"].get("runs", 0) + used
        cc["needs"] = None
        cc["finished_at"] = now()
        cc["updated_at"] = now()
        if by_user:
            cc["reviews"].append({"pass": True, "reason": f"你选了 {runner.label(bot)} 的结果", "fix": "",
                                  "checks": [], "by": "you", "at": now()})
            cc["status"] = "done"
        elif verdict is not None:
            cc["reviews"].append({"pass": verdict["pass"], "reason": verdict["reason"], "fix": verdict["fix"],
                                  "checks": [], "ranking": verdict["ranking"], "winner": bot, "by": judge, "at": now()})
            nxt = after_review(cc, verdict["pass"])
            holder["next"] = nxt
            if nxt == "needs_you":
                state.mark_needs(x, cc, "rework", f"返工 {cc['attempts']} 次还没通过：{verdict['reason']}")
            else:
                cc["status"] = nxt
        else:
            cc["status"] = "review"
    await state.update(mid, apply)
    try:
        _save_result(store.card_dir(mid, cid), (card_by_id(store.load(mid), cid) or {}).get("summary") or "")
    except (OSError, TypeError):
        pass
    label = runner.label(bot)
    if by_user:
        state.event(mid, "pass", f"你选了 {label} 的结果", card=cid)
    elif verdict is not None:
        state.event(mid, "pass" if verdict["pass"] else "rework",
                    f"评选：{label} 的最好。{verdict['reason']}" + ("" if verdict["pass"] else "（还要返工）"),
                    card=cid, bot=judge)
    else:
        state.event(mid, "result", f"{note}，用它的结果，等验收", card=cid)
        rs = await asyncio.to_thread(roster.build)
        await _review(mid, cid, rs)


# ── 程序 ─────────────────────────────────────────────────────────────────────

async def _exec_program(mid: str, m: dict[str, Any], c: dict[str, Any], workdir: Path) -> bool:
    prog = c["program"] or {}
    tool, args = prog.get("tool", ""), prog.get("args") or {}
    tail = state.live_tail[(mid, c["id"])]
    tail["step"] = f"正在调用 ops 功能 {tool}…"
    tail["trace"] = trace.apply(tail.get("trace") or [], {**tool_steps.describe(tool, args, sid="prog"),
                                                         "verb": "data", "label": tool_steps.VERBS["data"], "target": tool})
    state.event(mid, "step", f"调用 ops 功能 {tool}", card=c["id"])
    if tool == "image_generate" and c.get("image_task"):
        res = {"ok": True, "result": {"task_id": c["image_task"]}}
    else:
        res = await runner.run_program(m["owner"], tool, args, jti=f"bot-{mid}")
    if tool == "image_generate" and res.get("ok"):
        tid = str((res.get("result") or {}).get("task_id") or "")
        if tid:
            await state.update(mid, lambda x: card_by_id(x, c["id"]).update(image_task=tid))
            tail["step"] = "图片生成中，等待保存成图…"
            from app.core.security import current_user
            from app.services.tool_outcome import safe_detail
            token = current_user.set(m["owner"])
            try:
                result = await runner.collect_images(tid, workdir)
                res = {"ok": True, "result": result, "state": result.get("state")}
            except Exception as exc:
                if isinstance(exc, ValueError):
                    res = {"ok": False, "error": "image_failed", "detail": safe_detail(str(exc))}
                else:
                    res = {"ok": False, "state": "unknown", "result": {"task_id": tid}}
            finally:
                current_user.reset(token)
        else:
            res = {"ok": False, "state": "unknown"}
    receipt = res.get("state") or res.get("error")
    if receipt in ("unknown", "pending", "submitted", "timeout", "partial", "cancelled"):
        from app.services.tool_outcome import HINTS
        hint = HINTS[receipt]
        tail["trace"] = trace.apply(tail.get("trace") or [], {"result_of": "prog", "status": "error", "note": hint})

        def hold(x):
            card = card_by_id(x, c["id"])
            card["receipt_state"] = receipt
            card["summary"] = hint + "\n" + json.dumps(res.get("result"), ensure_ascii=False)[:19000]
            card["outputs"] = store.list_outputs(mid, c["id"])
            state.mark_needs(x, card, "failed", hint)
        await state.update(mid, hold)
        state.event(mid, "needs", hint, card=c["id"])
        return False
    tail["trace"] = trace.apply(tail.get("trace") or [], {"result_of": "prog", "status": "ok" if res.get("ok") else "error",
                                                         "note": "" if res.get("ok") else "出错了"})
    if not res.get("ok"):
        err, detail = res.get("error") or "failed", res.get("detail")
        detail_s = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)[:400]
        if err == "not_allowed":
            page = res.get("page") or ""
            await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, c["id"]), "denied",
                                                               f"这一步会改东西，Bot 不自动做：{detail_s}", page))
            state.event(mid, "needs", "这一步会改东西，要你自己去页面做", card=c["id"])
        elif err == "permission_denied":
            await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, c["id"]), "denied", "你的账号没有这个板块的权限"))
            state.event(mid, "needs", "没有这个板块的权限", card=c["id"])
        elif tool == "image_generate":
            def stopped(x):
                card = card_by_id(x, c["id"])
                card.pop("image_task", None)
                card["outputs"] = store.list_outputs(mid, c["id"])
                state.mark_needs(x, card, "failed", detail_s or "作图未完成，未自动重画")
            await state.update(mid, stopped)
            state.event(mid, "needs", detail_s or "作图未完成", card=c["id"])
        else:
            await state.update(mid, lambda x: fail_or_retry(x, c["id"], f"ops 功能 {tool} 出错：{detail_s or err}"))
            state.event(mid, "error", f"ops 功能 {tool} 出错：{detail_s or err}", card=c["id"])
        return False
    result = res.get("result")
    text = prompts.program_result_text(result)
    try:
        (workdir / "结果.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    except (TypeError, ValueError):
        pass
    _save_result(workdir, text)
    outputs = store.list_outputs(mid, c["id"])

    def done(x: dict[str, Any]) -> None:
        cc = card_by_id(x, c["id"])
        cc["summary"] = text[:20000]
        cc["outputs"] = outputs
        cc["status"] = "review"
        cc.pop("receipt_state", None)
        cc.pop("image_task", None)
        if tool == "image_generate":
            state.mark_needs(x, cc, "review", "成图已保存，请预览后确认。重新作图会再次使用额度。")
        cc["finished_at"] = now()
        cc["updated_at"] = now()
    await state.update(mid, done)
    state.event(mid, "result", f"程序跑完了（{len(text)} 字），等验收", card=c["id"])
    return tool != "image_generate"


# ── 验收 ─────────────────────────────────────────────────────────────────────

_TEXT_KINDS = {"markdown", "csv", "text", "html", "doc", "mermaid"}


def _file_heads(mid: str, cid: str, outputs: list[dict[str, Any]]) -> dict[str, str]:
    """给验收看的产出文件开头（文字类最多 3 个，结果.md 本身就是正文不重复给）。"""
    out: dict[str, str] = {}
    for o in outputs:
        if len(out) >= 3:
            break
        if o["rel"] in ("结果.md", "结果.json", "改动.diff") or o["kind"] not in _TEXT_KINDS:
            continue
        try:
            data = file_preview.payload(store.output_path(mid, cid, o["rel"]), o["name"])
            out[o["rel"]] = (data.get("text") or "")[:3000]
        except (file_preview.PreviewError, OSError, ValueError):
            continue
    return out


async def find_reviewer(mid: str, cid: str, executor: str, rs: list[dict[str, Any]]) -> tuple[str, str]:
    """验收找人；没有别人时建一个「审查员」分身（ADR-0082）。建不了才退回执行者自己复查。"""
    who, note = assign.reviewer_for(executor, rs)
    if note != assign.NEED_REVIEWER:
        return who, note
    engine = roster.engine_of(executor, rs)
    pid = await asyncio.to_thread(personas.ensure_reviewer, engine)
    if pid:
        state.event(mid, "plan", f"只有 {roster.label_of(engine, rs)} 能用：给它建了一个「审查员」分身来验收", card=cid)
        rs2 = await asyncio.to_thread(roster.build)
        who, note = assign.reviewer_for(executor, rs2)
        if who:
            return who, note
    return executor, "只有它一家能用，也建不了审查员分身，由它自己复查"


async def _review(mid: str, cid: str, rs: list[dict[str, Any]]) -> None:
    m = store.load(mid)
    c = card_by_id(m, cid)
    # 赛跑只有一家做成时，交结果的是胜出那家（不一定是 assignee）：验收要避开它
    executor = c.get("race_winner") or c.get("assignee") or ""
    # 验收时分身可能已经换过引擎。以交回结果时的实际引擎为准。
    actual = c.get("executor_engine") or roster.engine_of(executor, rs)
    stable = [b for b in rs if b["id"] != executor or (b.get("engine") or b["id"]) == actual]
    identity = executor if roster.engine_of(executor, rs) == actual else actual
    who, note = await find_reviewer(mid, cid, identity, stable)
    independent = who != executor and roster.engine_of(who, stable) != actual and not note
    if not who:
        await state.update(mid, lambda x: state.mark_needs(x, card_by_id(x, cid), "review", f"{note}：你看一下结果，满意就点「通过」"))
        state.event(mid, "needs", note, card=cid)
        return
    state.live_tail.setdefault((mid, cid), {"text": "", "step": ""})["step"] = f"{roster.label_of(who, rs)} 正在验收…"
    state.event(mid, "review", f"{roster.label_of(who, rs)} 正在验收" + (f"（{note}）" if note else ""), card=cid, bot=who)
    system, prompt = prompts.review_prompt(m, c, c.get("summary") or "", c.get("outputs") or [],
                                           _file_heads(mid, cid, c.get("outputs") or []),
                                           diff=card_diff(mid, c) if c.get("git") else "")
    rv = None
    used = 0
    reason = ""
    for _ in range(2):
        try:
            text = await runner.generate(who, system, prompt, mission=m, card=c, stage="验收")
            used += 1
        except AgentError as exc:
            reason = str(exc)
            break
        rv = prompts.parse_review(text)
        if rv:
            break
        # 读不出来时把它回的开头留下：不留的话只知道「读不出来」，查不出是回了大白话、截断了还是格式不对
        logger.warning("bots review unparsable mission=%s card=%s by=%s head=%r", mid, cid, who, text[:1500])
        reason = f"验收的回答读不出来（{roster.label_of(who, rs)} 回的开头：{prompts.snippet(text)}）"
    holder: dict[str, Any] = {}

    def apply(x: dict[str, Any]) -> None:
        x["budget"]["runs"] = x["budget"].get("runs", 0) + used
        cc = card_by_id(x, cid)
        if rv is None:
            state.mark_needs(x, cc, "review", f"{reason}：你看一下结果，满意就点「通过」")
            return
        if not independent:
            note_text = note or assign.SAME_ENGINE_NOTE
            cc["reviews"].append({**rv, "by": who, "at": now(), "note": note_text,
                                  "advisory": True, "independent": False})
            state.mark_needs(x, cc, "review", "缺少另一家引擎独立验收。同引擎复查仅供参考。"
                             "可以接入另一家后重新验收，或核对结果后人工判定。")
            return
        cc["reviews"].append({**rv, "by": who, "at": now(), "independent": True,
                              "engine": roster.engine_of(who, stable)})
        nxt = after_review(cc, rv["pass"])
        holder["next"] = nxt
        if nxt == "needs_you":
            state.mark_needs(x, cc, "rework", f"返工 {cc['attempts']} 次还没通过验收：{rv['reason']}")
        else:
            cc["status"] = nxt
            cc["updated_at"] = now()
    await state.update(mid, apply)
    if rv is None:
        state.event(mid, "needs", reason, card=cid)
    elif not independent:
        state.event(mid, "needs", "等待独立验收或人工判断。复查意见为" + rv["reason"], card=cid, bot=who)
    elif rv["pass"]:
        state.event(mid, "pass", f"验收通过：{rv['reason']}", card=cid, bot=who)
    elif holder.get("next") == "ready":
        state.event(mid, "rework", f"没通过，返工：{rv['reason']}", card=cid, bot=who)
    else:
        state.event(mid, "needs", f"返工用尽还没通过：{rv['reason']}", card=cid, bot=who)


# ── 插话 ─────────────────────────────────────────────────────────────────────

async def steer(mid: str, cid: str, text: str) -> str:
    """跑着的时候插一句。返回 ``injected``（当场送进去了）/ ``restarted``（停下带着这句重跑）/ ``noted``（没在跑，记在卡上）。"""
    key = (mid, cid)

    def note(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        if cc is not None:
            cc["notes"].append({"text": text, "at": now(), "steer": True})
    await state.update(mid, note)
    task = state.card_tasks.get(key)
    if task is None or task.done():
        state.event(mid, "steer", f"你补了一句：{text}", card=cid)
        return "noted"
    if await state.ix.inject(key, text):
        state.event(mid, "steer", f"你插了一句（已送进正在跑的这一轮）：{text}", card=cid)
        return "injected"
    state.restarting.add(key)
    state.event(mid, "steer", f"你插了一句：{text}。这一家跑着时接不了话，停下带着这句重新做", card=cid)
    task.cancel()
    return "restarted"


async def hand_off(mid: str, cid: str, text: str, bot: str, label: str) -> str:
    """插话开头 @ 了另一个 Bot：把这张卡转给它。在跑就停下（已写的部分留给接手的人），不算一次返工。"""
    key = (mid, cid)

    def apply(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        if cc is None:
            return
        cc["notes"].append({"text": text, "at": now(), "steer": True})
        cc["assignee"], cc["assign_reason"] = bot, "你在插话里点名"
        cc["race"] = []
        if cc["status"] == "needs_you" and (cc.get("needs") or {}).get("kind") != "approve_write":
            cc["status"], cc["needs"] = "ready", None
        cc["updated_at"] = now()
    await state.update(mid, apply)
    task = state.card_tasks.get(key)
    if task is not None and not task.done():
        state.restarting.add(key)
        state.event(mid, "assign", f"你把这张转给了 {label}：{text}。原来的停下，{label} 带着已写的部分接着做", card=cid)
        task.cancel()
    else:
        state.event(mid, "assign", f"你把这张转给了 {label}：{text}", card=cid)
    return "handed"


def resolve_ask(mid: str, cid: str, pid: str, decision: str) -> bool:
    a = state.ix.asks.get((mid, cid))
    return bool(a and decision in interact.DECISIONS and a.resolve(pid, decision))

