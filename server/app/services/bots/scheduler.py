"""调度：拆解、挨个 / 并行执行、验收、返工、找人、汇报、重启恢复。

* 每个「进行中」的工作单一个调度循环（``_loop``）：挑能开始的卡 → 派人 → 起执行任务 → 等任一张做完或有人操作 → 再挑；
* 每张卡一个执行任务（``_run_card``）：执行 → 落产出 → 换一家验收 → 过 / 返工 / 找人；
* 同一家智能体（同一个登录）同时只跑一张卡：命令行订阅会互相挤；程序 Bot 同时两张；
* 状态全部落盘（store），进程重启后 ``recover()`` 把「执行中」的卡放回待执行、接着跑。

改工作单一律走 ``_update(mid, fn)``：同一个工作单的读改写串行，卡片任务和用户操作不会互相覆盖。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

from app.services import file_preview
from app.services.agent_backends.protocol import AgentError
from app.services.bots import assign, prompts, roster, runner, store
from app.services.bots.model import (
    MAX_ATTEMPTS, PROGRAM_BOT, after_review, blocked_by_write, budget_for, card_by_id, clean_deps,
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
#: 执行中的正文只在内存里留尾巴，给页面看「正在写什么」
LIVE_TAIL = 4000
#: 卡片动态里「正在调用 X」这类进度，同一张卡最快多久记一条
STEP_EVERY = 1.5

_locks: dict[str, asyncio.Lock] = {}
_loops: dict[str, asyncio.Task] = {}
_card_tasks: dict[tuple[str, str], asyncio.Task] = {}
_busy: dict[str, int] = {}
_wake: dict[str, asyncio.Event] = {}
_changed: dict[str, asyncio.Event] = {}
_live: dict[tuple[str, str], dict[str, Any]] = {}
_bg: set[asyncio.Task] = set()


def _lock(mid: str) -> asyncio.Lock:
    return _locks.setdefault(mid, asyncio.Lock())


def _poke(mid: str) -> None:
    """有变化：叫醒调度循环，并让在等动态的页面立刻返回。"""
    _wake.setdefault(mid, asyncio.Event()).set()
    ev = _changed.pop(mid, None)
    if ev:
        ev.set()


async def wait_change(mid: str, timeout: float) -> None:
    """长轮询：等到这个工作单有任何变化，或超时。"""
    ev = _changed.setdefault(mid, asyncio.Event())
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass


def _event(mid: str, kind: str, text: str, *, card: str = "", **extra: Any) -> None:
    store.append_event(mid, kind, text, card=card, **extra)
    _poke(mid)


async def _update(mid: str, fn: Callable[[dict[str, Any]], Any]) -> tuple[dict[str, Any], Any]:
    async with _lock(mid):
        m = store.load(mid)
        if m is None:
            raise KeyError(mid)
        out = fn(m)
        store.save(m)
    _poke(mid)
    return m, out


def _spawn(coro: Awaitable[Any]) -> asyncio.Task:
    t = asyncio.ensure_future(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)
    return t


def live(mid: str) -> dict[str, dict[str, Any]]:
    """执行中各卡的实时尾巴（不落盘）：{cid: {text, step}}。"""
    return {cid: dict(v) for (m, cid), v in _live.items() if m == mid}


def running_cards() -> list[tuple[str, str]]:
    """此刻在跑的 (工作单, 卡)。"""
    return list(_card_tasks.keys())


def is_looping(mid: str) -> bool:
    t = _loops.get(mid)
    return bool(t and not t.done())


def _slots(bot_id: str) -> int:
    return PROGRAM_SLOTS if bot_id == PROGRAM_BOT else AGENT_SLOTS


def _primary_ready(rs: list[dict[str, Any]]) -> str:
    agents = [b for b in rs if b["kind"] == "agent" and b["ready"] and b.get("enabled", True)
              and (b.get("caps") or {}).get("text")]
    pick = next((b for b in agents if b.get("primary")), None) or (agents[0] if agents else None)
    return pick["id"] if pick else ""


async def _notify(event: str, title: str, body: str, level: str = "info") -> None:
    try:
        from app.services import notify
        await notify.send(event, title, body, level=level)
    except Exception:  # noqa: BLE001 —— 通知失败不影响调度
        logger.debug("Bot 通知没发出去", exc_info=True)


def _mark_needs(m: dict[str, Any], c: dict[str, Any], kind: str, text: str, link: str = "") -> None:
    c["status"] = "needs_you"
    c["needs"] = {"kind": kind, "text": text, **({"link": link} if link else {}), "at": now()}
    c["updated_at"] = now()


# ── 拆解 ─────────────────────────────────────────────────────────────────────

async def plan(mid: str) -> None:
    """拆成白板（status: planning → draft / failed）。"""
    m = store.load(mid)
    if m is None:
        return
    rs = await asyncio.to_thread(roster.build)
    tools = await asyncio.to_thread(runner.program_tools, m["owner"])
    planner = _primary_ready(rs)
    if not planner:
        await _update(mid, lambda x: x.update(status="failed", error="没有能用的智能体来拆任务：到 系统配置 → 智能体 先接好一家"))
        return
    _event(mid, "plan", f"{runner.label(planner)} 正在拆任务…")
    ids = {b["id"] for b in rs if b.get("ready") and b.get("enabled", True)}
    names = {t["name"] for t in tools}
    cards: list[dict[str, Any]] = []
    data: dict[str, Any] = {}
    complaint, error, used = "", "", 0
    for _ in range(2):
        system, prompt = prompts.plan_prompt(m["goal"], rs, tools, complaint=complaint)
        try:
            text = await runner.generate(planner, system, prompt)
            used += 1
        except AgentError as exc:
            error = str(exc)
            break
        data = prompts.parse_plan(text) or {}
        cards, complaint = prompts.parse_cards(data.get("cards"), ids, names)
        if not data:
            complaint = "回答不是合法的 JSON"
        if cards and not complaint:
            break
    if not cards:
        reason = error or f"拆出来的结果用不了（{complaint}）"
        await _update(mid, lambda x: x.update(status="failed", error=reason, budget={**x["budget"], "runs": x["budget"]["runs"] + used}))
        _event(mid, "error", f"拆任务失败：{reason}")
        return
    clean_deps(cards)
    busy: dict[str, int] = {}
    for c in cards:
        c["assignee"], c["assign_reason"] = assign.choose(c, rs, busy, suggested=c.pop("suggested", ""))
        if complaint and not c["accept"]:
            c["accept"] = ["交回的结果直接完成了「要做什么」里写的事"]

    def apply(x: dict[str, Any]) -> None:
        x["cards"] = cards
        x["title"] = str(data.get("title") or x["title"])[:60]
        x["plan_note"] = str(data.get("note") or "")[:600]
        x["status"] = "draft"
        x["error"] = ""
        x["budget"] = {"max_runs": budget_for(cards), "runs": x["budget"]["runs"] + used}
    await _update(mid, apply)
    _event(mid, "plan", f"拆成了 {len(cards)} 张卡，等你看一眼再开始")


# ── 调度循环 ─────────────────────────────────────────────────────────────────

def ensure_loop(mid: str) -> None:
    if is_looping(mid):
        _poke(mid)
        return
    _loops[mid] = _spawn(_loop(mid))


async def _loop(mid: str) -> None:
    wake = _wake.setdefault(mid, asyncio.Event())
    try:
        while True:
            wake.clear()
            m = store.load(mid)
            if m is None or m["status"] != "running":
                return
            rs = await asyncio.to_thread(roster.build)
            started = await _tick(mid, rs)
            mine = [k for k in _card_tasks if k[0] == mid]
            if not mine and not started:
                m = store.load(mid)
                if m is None or m["status"] != "running":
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
            await _update(mid, lambda x: x.update(status="paused", error=msg))
            _event(mid, "error", msg)
        except KeyError:
            pass
    finally:
        if _loops.get(mid) is asyncio.current_task():
            _loops.pop(mid, None)


async def _tick(mid: str, rs: list[dict[str, Any]]) -> int:
    """一轮：把该找人的放进「需要你」、预算检查、起能开始的卡。返回这轮起了几张。"""
    to_start: list[str] = []
    notices: list[tuple[str, str]] = []

    def step(m: dict[str, Any]) -> None:
        for c in blocked_by_write(m):
            _mark_needs(m, c, "approve_write", "这张卡要在磁盘上写文件（表格、网页、图片），你批准后才开始。")
            notices.append((c["id"], f"「{c['title']}」要写文件，等你批准"))
        for c in m["cards"]:
            if c["status"] == "ready" and deps_dead(m, c):
                dead = [card_by_id(m, d)["title"] for d in deps_dead(m, c)]
                _mark_needs(m, c, "upstream_failed", f"它要用的「{'、'.join(dead)}」失败了。可以让它不等上游直接做，或者跳过。")
                notices.append((c["id"], f"「{c['title']}」的上游失败了"))
        b = m["budget"]
        if b.get("max_runs") and b.get("runs", 0) >= b["max_runs"] and runnable(m):
            if not m.get("needs"):
                m["needs"] = {"kind": "budget", "at": now(),
                              "text": f"已经调用智能体 {b['runs']} 次，到了这个工作单的上限（预估的两倍）。要继续就点「继续」。"}
                notices.append(("", "调用次数到上限了，等你决定要不要继续"))
            return
        running_here = sum(1 for k in _card_tasks if k[0] == mid)
        busy = dict(_busy)
        for c in runnable(m):
            if running_here >= MISSION_PARALLEL:
                break
            usable = {b["id"] for b in rs if assign.can_do(b, c)[0]}
            if c.get("assignee") not in usable:
                old = c.get("assignee")
                c["assignee"], c["assign_reason"] = assign.choose(c, rs, busy)
                if not c["assignee"]:
                    _mark_needs(m, c, "no_bot", c["assign_reason"])
                    notices.append((c["id"], f"「{c['title']}」没人能接"))
                    continue
                if old:
                    _event(mid, "assign", f"{roster.label_of(old, rs)} 现在用不了，改派给 {roster.label_of(c['assignee'], rs)}", card=c["id"])
            if busy.get(c["assignee"], 0) >= _slots(c["assignee"]):
                continue
            busy[c["assignee"]] = busy.get(c["assignee"], 0) + 1
            c["status"] = "running"
            c["attempts"] = int(c.get("attempts") or 0) + 1
            c["runs"] = int(c.get("runs") or 0) + 1
            c["started_at"] = now()
            c["needs"] = None
            c["last_step"] = ""
            if c["assignee"] != PROGRAM_BOT:
                m["budget"]["runs"] = m["budget"].get("runs", 0) + 1
            to_start.append(c["id"])
            running_here += 1
    m, _ = await _update(mid, step)
    for cid, text in notices:
        _event(mid, "needs", text, card=cid)
    if notices:
        await _notify("bot.needs_you", f"Bot 工作单「{m['title']}」需要你", "；".join(t for _, t in notices), "warn")
    for cid in to_start:
        c = card_by_id(m, cid)
        bot = c["assignee"]
        _busy[bot] = _busy.get(bot, 0) + 1
        nth = f"（第 {c['attempts']} 次）" if c["attempts"] > 1 else ""
        _event(mid, "start", f"{roster.label_of(bot, rs)} 开始做{nth}", card=cid, bot=bot)
        _card_tasks[(mid, cid)] = _spawn(_run_card(mid, cid, bot, rs))
    return len(to_start)


async def _park(mid: str) -> None:
    """没有能做的了、也没在跑的：有卡等人 → 工作单进「需要你」；什么都没有 → 也算等人（说清楚）。"""
    def park(m: dict[str, Any]) -> None:
        if m["status"] == "running":
            m["status"] = "needs_you"
    m, _ = await _update(mid, park)
    if not waiting_on_you(m) and not m.get("needs"):
        _event(mid, "needs", "没有能开始的卡了（依赖没满足或都在等你），看一下白板")


async def _finish(mid: str) -> None:
    await _update(mid, lambda x: x.update(status="reporting"))
    _event(mid, "report", "全部做完了，正在写汇报…")
    await write_report(mid, partial=False)

    def done(m: dict[str, Any]) -> None:
        m["status"] = "done"
        m["finished_at"] = now()
    m, _ = await _update(mid, done)
    n = {s: sum(1 for c in m["cards"] if c["status"] == s) for s in ("done", "failed", "skipped")}
    body = f"完成 {n['done']} 张" + (f"，失败 {n['failed']} 张" if n["failed"] else "") + (f"，跳过 {n['skipped']} 张" if n["skipped"] else "")
    _event(mid, "report", f"汇报写好了：{body}")
    await _notify("bot.report", f"Bot 工作单「{m['title']}」做完了", body, "warn" if n["failed"] else "info")


# ── 执行一张卡 ───────────────────────────────────────────────────────────────

def _upstream(m: dict[str, Any], c: dict[str, Any]) -> list[dict[str, Any]]:
    return [u for u in (card_by_id(m, d) for d in c.get("deps") or []) if u]


async def _run_card(mid: str, cid: str, bot: str, rs: list[dict[str, Any]]) -> None:
    key = (mid, cid)
    _live[key] = {"text": "", "step": ""}
    try:
        m = store.load(mid)
        c = card_by_id(m, cid) if m else None
        if c is None:
            return
        workdir = store.card_dir(mid, cid)
        if c.get("program"):
            ok = await _exec_program(mid, m, c, workdir)
        else:
            ok = await _exec_agent(mid, m, c, bot, workdir, rs)
        if ok:
            await _review(mid, cid, rs)
    except asyncio.CancelledError:
        # 暂停 / 取消：这一次不算数，卡片回到待执行（取消的话由 cancel() 改成跳过）
        def back(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            if cc and cc["status"] in ("running", "review"):
                cc["status"] = "ready"
                cc["attempts"] = max(0, int(cc.get("attempts") or 1) - 1)
        try:
            await asyncio.shield(_update(mid, back))
        except Exception:  # noqa: BLE001 —— 停的时候工作单已被删之类，不要紧
            logger.debug("停下卡片时没能放回待执行", exc_info=True)
        raise
    except Exception as exc:  # noqa: BLE001 —— 一张卡出意外不能拖垮调度
        logger.exception("Bot 卡片执行出错 %s/%s", mid, cid)
        msg = f"执行出了意外：{exc}"
        await _update(mid, lambda x: _fail_or_retry(x, cid, msg))
        _event(mid, "error", msg, card=cid)
    finally:
        _busy[bot] = max(0, _busy.get(bot, 1) - 1)
        _card_tasks.pop(key, None)
        _live.pop(key, None)
        _poke(mid)


def _fail_or_retry(m: dict[str, Any], cid: str, reason: str) -> None:
    c = card_by_id(m, cid)
    if c is None:
        return
    c["updated_at"] = now()
    if int(c.get("attempts") or 0) < MAX_ATTEMPTS:
        c["status"] = "ready"
        c["last_step"] = reason
    else:
        _mark_needs(m, c, "failed", f"试了 {c['attempts']} 次都没成：{reason}")


def _progress(mid: str, cid: str) -> Callable[[str, str], None]:
    key = (mid, cid)
    last = {"at": 0.0}

    def on(kind: str, text: str) -> None:
        cur = _live.get(key)
        if cur is None:
            return
        if kind == "text":
            cur["text"] = (cur["text"] + text)[-LIVE_TAIL:]
            _poke(mid)
        elif kind == "step":
            cur["step"] = text[:200]
            t = now()
            if t - last["at"] >= STEP_EVERY:
                last["at"] = t
                store.append_event(mid, "step", text[:300], card=cid)
            _poke(mid)
    return on


def _save_result(workdir, text: str) -> None:
    (workdir / "结果.md").write_text(text or "（没有交回正文）", encoding="utf-8")


async def _exec_agent(mid: str, m: dict[str, Any], c: dict[str, Any], bot: str, workdir, rs) -> bool:
    system, prompt = prompts.exec_prompt(m, c, _upstream(m, c), workdir=str(workdir))
    try:
        out = await runner.run_agent(bot, system, prompt, cwd=str(workdir), write=bool(c.get("write")),
                                     on_progress=_progress(mid, c["id"]))
    except AgentError as exc:
        await _agent_failed(mid, c["id"], bot, exc, rs)
        return False
    _save_result(workdir, out.text)
    outputs = store.list_outputs(mid, c["id"])

    def done(x: dict[str, Any]) -> None:
        cc = card_by_id(x, c["id"])
        cc["summary"] = out.text[:20000]
        cc["outputs"] = outputs
        cc["cost_usd"] = round(float(cc.get("cost_usd") or 0) + out.cost_usd, 4)
        cc["cost_cny"] = round(float(cc.get("cost_cny") or 0) + out.cost_cny, 4)
        cc["status"] = "review"
        cc["finished_at"] = now()
        cc["updated_at"] = now()
    await _update(mid, done)
    extra = f"，产出 {len(outputs)} 个文件" if len(outputs) > 1 else ""
    _event(mid, "result", f"交回了结果（{len(out.text)} 字{extra}），等验收", card=c["id"])
    return True


async def _agent_failed(mid: str, cid: str, bot: str, exc: AgentError, rs: list[dict[str, Any]]) -> None:
    reason = str(exc)
    if exc.kind == "limit":
        # 额度用完、换号也换不了：换一家接着做；没有别家能做才找人
        holder: dict[str, Any] = {}

        def swap(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            other, why = assign.choose(cc, rs, dict(_busy), exclude=[bot])
            cc["attempts"] = max(0, int(cc.get("attempts") or 1) - 1)    # 没干成不算一次
            if other:
                cc["assignee"], cc["assign_reason"] = other, f"{roster.label_of(bot, rs)} 额度用完了，改派"
                cc["status"] = "ready"
                holder["to"] = other
            else:
                _mark_needs(x, cc, "limit", f"{reason}。别的智能体也接不了：{why}")
        await _update(mid, swap)
        if holder.get("to"):
            _event(mid, "assign", f"{roster.label_of(bot, rs)} 额度用完了，改派给 {roster.label_of(holder['to'], rs)}", card=cid)
        else:
            _event(mid, "needs", f"额度用完了：{reason}", card=cid)
        return
    await _update(mid, lambda x: _fail_or_retry(x, cid, reason))
    _event(mid, "error", f"没干成：{reason}", card=cid)


async def _exec_program(mid: str, m: dict[str, Any], c: dict[str, Any], workdir) -> bool:
    prog = c["program"] or {}
    tool, args = prog.get("tool", ""), prog.get("args") or {}
    _live[(mid, c["id"])]["step"] = f"正在调用 ops 功能 {tool}…"
    _event(mid, "step", f"调用 ops 功能 {tool}", card=c["id"])
    res = await runner.run_program(m["owner"], tool, args, jti=f"bot-{mid}")
    if not res.get("ok"):
        err, detail = res.get("error") or "failed", res.get("detail")
        detail_s = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)[:400]
        if err == "not_allowed":
            page = res.get("page") or ""
            await _update(mid, lambda x: _mark_needs(x, card_by_id(x, c["id"]), "denied",
                                                     f"这一步会改东西，Bot 不自动做：{detail_s}", page))
            _event(mid, "needs", "这一步会改东西，要你自己去页面做", card=c["id"])
        elif err == "permission_denied":
            await _update(mid, lambda x: _mark_needs(x, card_by_id(x, c["id"]), "denied", "你的账号没有这个板块的权限"))
            _event(mid, "needs", "没有这个板块的权限", card=c["id"])
        else:
            await _update(mid, lambda x: _fail_or_retry(x, c["id"], f"ops 功能 {tool} 出错：{detail_s or err}"))
            _event(mid, "error", f"ops 功能 {tool} 出错：{detail_s or err}", card=c["id"])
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
        cc["finished_at"] = now()
        cc["updated_at"] = now()
    await _update(mid, done)
    _event(mid, "result", f"程序跑完了（{len(text)} 字），等验收", card=c["id"])
    return True


# ── 验收 ─────────────────────────────────────────────────────────────────────

_TEXT_KINDS = {"markdown", "csv", "text", "html", "doc", "mermaid"}


def _file_heads(mid: str, cid: str, outputs: list[dict[str, Any]]) -> dict[str, str]:
    """给验收看的产出文件开头（文字类最多 3 个，结果.md 本身就是正文不重复给）。"""
    out: dict[str, str] = {}
    for o in outputs:
        if len(out) >= 3:
            break
        if o["rel"] in ("结果.md", "结果.json") or o["kind"] not in _TEXT_KINDS:
            continue
        try:
            data = file_preview.payload(store.output_path(mid, cid, o["rel"]), o["name"])
            out[o["rel"]] = (data.get("text") or "")[:3000]
        except (file_preview.PreviewError, OSError, ValueError):
            continue
    return out


async def _review(mid: str, cid: str, rs: list[dict[str, Any]]) -> None:
    m = store.load(mid)
    c = card_by_id(m, cid)
    who, note = assign.reviewer_for(c.get("assignee") or "", rs)
    if not who:
        await _update(mid, lambda x: _mark_needs(x, card_by_id(x, cid), "review", f"{note}：你看一下结果，满意就点「通过」"))
        _event(mid, "needs", note, card=cid)
        return
    _live.setdefault((mid, cid), {"text": "", "step": ""})["step"] = f"{roster.label_of(who, rs)} 正在验收…"
    _event(mid, "review", f"{roster.label_of(who, rs)} 正在验收" + (f"（{note}）" if note else ""), card=cid, bot=who)
    system, prompt = prompts.review_prompt(m, c, c.get("summary") or "", c.get("outputs") or [],
                                           _file_heads(mid, cid, c.get("outputs") or []))
    rv = None
    used = 0
    reason = ""
    for _ in range(2):
        try:
            text = await runner.generate(who, system, prompt)
            used += 1
        except AgentError as exc:
            reason = str(exc)
            break
        rv = prompts.parse_review(text)
        if rv:
            break
        reason = "验收的回答读不出来"
    holder: dict[str, Any] = {}

    def apply(x: dict[str, Any]) -> None:
        x["budget"]["runs"] = x["budget"].get("runs", 0) + used
        cc = card_by_id(x, cid)
        if rv is None:
            _mark_needs(x, cc, "review", f"{reason}：你看一下结果，满意就点「通过」")
            return
        cc["reviews"].append({**rv, "by": who, "at": now()})
        nxt = after_review(cc, rv["pass"])
        holder["next"] = nxt
        if nxt == "needs_you":
            _mark_needs(x, cc, "rework", f"返工 {cc['attempts']} 次还没通过验收：{rv['reason']}")
        else:
            cc["status"] = nxt
            cc["updated_at"] = now()
    await _update(mid, apply)
    if rv is None:
        _event(mid, "needs", reason, card=cid)
    elif rv["pass"]:
        _event(mid, "pass", f"验收通过：{rv['reason']}", card=cid, bot=who)
    elif holder.get("next") == "ready":
        _event(mid, "rework", f"没通过，返工：{rv['reason']}", card=cid, bot=who)
    else:
        _event(mid, "needs", f"返工用尽还没通过：{rv['reason']}", card=cid, bot=who)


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
            body = await runner.generate(who, system, prompt)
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
    await _update(mid, apply)


# ── 停 / 取消 / 恢复 ─────────────────────────────────────────────────────────

async def stop_cards(mid: str) -> None:
    """停掉这个工作单正在跑的卡（等它们收完尾）。"""
    tasks = [t for (m, _), t in list(_card_tasks.items()) if m == mid]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    loop = _loops.get(mid)
    if loop and not loop.done():
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)


def recover() -> list[str]:
    """进程刚起来：上次没跑完的接着跑。返回要恢复调度的工作单 id（调用方决定要不要真的起循环）。"""
    resume: list[str] = []
    for m in store.all_missions():
        changed = False
        if m["status"] == "planning":
            m["status"] = "failed"
            m["error"] = "拆任务时服务重启了，点「重新拆」再来一次"
            changed = True
        if m["status"] in ("running", "reporting", "needs_you"):
            for c in m["cards"]:
                if c["status"] in ("running", "review"):
                    c["status"] = "ready"
                    c["attempts"] = max(0, int(c.get("attempts") or 1) - 1)
                    changed = True
                    store.append_event(m["id"], "note", "服务重启了，这张卡重新开始", card=c["id"])
            if m["status"] == "reporting":
                m["status"] = "running"
                changed = True
            if m["status"] == "running":
                resume.append(m["id"])
        if changed:
            store.save(m)
    return resume
