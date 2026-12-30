"""总管工作单的命令边界。所有会改变授权的操作都绑定所有者和当前版本。"""
from __future__ import annotations

import asyncio

from app.core.errors import ServiceError
from . import manager_dialog as dialog, manager_research, manager_steps as steps, roster, runner, scheduler, state, store
from .model import MISSION_ACTIVE, new_id, new_mission, now

_controls = {}
_talks = {}


def require(ok, detail):
    if not ok:
        raise ServiceError(409, detail)


def capacity(principal, maximum, mid=""):
    count = sum(1 for item in store.all_missions() if item["id"] != mid and
                item["owner"].get("id") == principal.get("id") and
                (item["status"] in MISSION_ACTIVE | {"planning"} or (item.get("manager") or {}).get("busy")))
    require(count < maximum, "同时进行的工作单太多，请先暂停一单")


def prepare(m, text, base):
    g = m["manager"]
    if m["status"] == "draft":
        if g["proposal"]:
            g["previous"] = g["proposal"]
        g.update(proposal=None, revision=g["revision"] + 1, base=base)
        m.update(cards=[], error="")
    g.update(busy="正在研究和整理", turn=new_id("t"))
    if text:
        steps.message(m, "user", text)


async def create(text, principal, attachments, workspace, effort, leader, executor, maximum, *, business=False,
                 public_research=False, public_query=""):
    if not text.strip() or effort not in runner.BOT_CHOICES or not principal.get("id"):
        raise ServiceError(400, "请检查目标、推理档位和当前账号")
    m = new_mission(text, principal)
    m.update(status="draft", workspace=workspace, attachments=attachments, reasoning_effort=effort, external=True)
    rs = await asyncio.to_thread(roster.build)
    try:
        engines = [b for b in rs if not b.get("persona")]
        writers = [b for b in dialog.enabled(engines) if b["caps"].get("workspace_write")]
        who = dialog.pick(writers if workspace and not leader and writers else engines, leader)
        selected = next(b for b in engines if b["id"] == who)
        origin = "manual" if leader else "global" if selected.get("primary") else (
            "workspace" if workspace and writers and any(b.get("primary") for b in dialog.enabled(engines))
            else "fallback")
        query = manager_research.public_terms(selected, public_research, public_query)
        if executor:
            dialog.pick(rs, executor)
        base = await asyncio.to_thread(steps.head, m)
    except (ValueError, RuntimeError) as exc:
        raise ServiceError(400, str(exc)) from exc
    m["manager"] = {"leader": who, "leader_source": origin, "public_query": query,
                    "executor": executor, "business": business, "messages": [], "rounds": [], "revision": 0,
                    "confirmed": 0, "proposal": None, "epoch": "", "history": [], "busy": ""}
    if (workspace and (not executor or executor == who)
            and any(b["id"] == who and b["caps"].get("model_override") for b in writers)):
        m["manager"]["review_pair"] = await asyncio.to_thread(runner.review_pair, who)
    capacity(principal, maximum)
    prepare(m, text.strip(), base)
    store.save(m)
    launch(m)
    return m


def launch(m):
    mid = m["id"]
    state.event(mid, "note", "总管正在整理要求和资料")
    _talks[mid] = state.spawn(talk(m))


async def talk(m):
    mid, token = m["id"], m["manager"]["turn"]
    planning = m["status"] == "draft"

    async def change(fn):
        def apply(x):
            if x["manager"].get("turn") != token:
                raise asyncio.CancelledError
            fn(x)
        return (await state.update(mid, apply))[0]

    async def note(source, body):
        await change(lambda x: steps.message(x, "research", body, source))
        state.event(mid, "note", source)

    async def reserve():
        def add(x):
            m["owner"] = steps.current(x)
            x["budget"]["runs"] += 1
        await change(add)

    try:
        m["owner"] = steps.current(m)
        rs = await asyncio.to_thread(roster.build)
        reply, (plan, cards) = await dialog.converse(m, rs, note, reserve)

        def finish(x):
            g = x["manager"]
            g.update(turn="", busy="")
            steps.message(x, "manager", reply, g["leader"])
            if planning:
                g["proposal"] = plan
                x.update(cards=cards, error="")
                if plan:
                    x.update(title=plan["goal"][:60], plan_note=plan["scope"])
                if extra := g.pop("queue", ""):
                    # 当前版本从未获准执行。追问只能再次拟案，继续读取同一 Git 基线。
                    prepare(x, extra, g["base"])
        saved = await change(finish)
        state.event(mid, "plan", "总管已回复")
        if saved["manager"]["turn"]:
            launch(saved)
    except Exception as exc:
        reason = "讨论中断，" + (str(exc)[:500] or "未收到答复")

        def failed(x):
            x["manager"].update(turn="", busy="")
            if planning:
                x["error"] = reason
            steps.message(x, "decision", reason)
            steps.keep_followup(x)
        await change(failed)
        state.event(mid, "error", reason)
    finally:
        if _talks.get(mid) is asyncio.current_task():
            _talks.pop(mid, None)


def archive(x):
    g = x["manager"]
    if g.get("proposal"):
        g["previous"] = g["proposal"]
    if g["confirmed"]:
        g["history"].append({"revision": g["confirmed"], "proposal": g["proposal"], "cards": x["cards"],
                             "base": g["base"], "report": x["report"]})
    g.update(confirmed=0, proposal=None)
    x.update(status="draft", needs=None, report=None, finished_at=None, started_at=None, error="", cards=[])


def begin(x, action, text):
    g = x["manager"]
    if action == "confirm":
        require(x["status"] == "draft" and g["proposal"] and x["cards"], "请先取得本版可确认的方案")
        g.update(confirmed=g["revision"], confirmed_at=now())
        for c in x["cards"]:
            c["write_ok"] = c["write"]
        x.update(goal=g["proposal"]["goal"], started_at=now())
        steps.message(x, "user", text or f"确认执行第 {g['revision']} 版")
        x["budget"]["max_runs"] = x["budget"]["runs"] + len(x["cards"]) * 12 + 4
    else:
        expected = "paused" if action == "resume" else "needs_you"
        require(x["status"] == expected and g["confirmed"] == g["revision"], "当前没有可以恢复的执行")
        if action == "retry":
            if x["budget"]["runs"] >= x["budget"]["max_runs"]:
                x["budget"]["max_runs"] += 6
            require((x["needs"] or {}).get("kind") != "decision", "请用调整方案提交答复")
            steps.message(x, "user", "核对后继续，允许重试当前步骤")
    x.update(status="running", error="", needs=None)
    g["epoch"] = new_id("e")
    g["decision"] = ""


def control(mid):
    return _controls.setdefault(mid, asyncio.Lock())


async def command(mid, principal, action, revision, text, maximum, decision=""):
    async with control(mid):
        m = store.load(mid)
        if not m or not m.get("manager") or not principal.get("id") or m["owner"].get("id") != principal["id"]:
            raise ServiceError(404, "没有这个总管工作单")
        g = m["manager"]
        require(g["revision"] == revision, "方案已更新，请刷新后核对最新版本")
        require(m["status"] != "cancelled", "工作单已取消")
        text = text.strip()
        if action in ("enqueue", "dequeue"):
            def queue(x):
                current = x["manager"]
                require(x["status"] == "draft" and current.get("busy") and current["revision"] == revision
                        and not x.get("error") and current.get("turn") == g.get("turn"), "对话已更新，请刷新后继续")
                if action == "enqueue":
                    require(text and len(text) <= 6000 and not dialog.CONFIRM.fullmatch(text),
                            "只可追加讨论内容，请在方案生成后确认")
                    require(not current.get("queue"), "已有一条等待发送的补充")
                    current["queue"] = text
                else:
                    require(current.pop("queue", ""), "该问题已处理")
            saved, _ = await state.update(mid, queue)
            state.event(mid, "note", "已追加问题" if action == "enqueue" else "已撤回补充")
            return saved
        require(not g["busy"] or action in ("pause", "cancel"), "正在处理上一条消息")
        if action == "say" and m["status"] == "draft" and dialog.CONFIRM.fullmatch(text):
            action = "confirm"
        if action in ("pause", "cancel", "revise"):
            if action == "pause":
                require(m["status"] == "running", "当前没有执行中的任务")
            if action == "revise":
                require(text, "请写明调整目标")
                capacity(principal, maximum, mid)
                revised_base = await asyncio.to_thread(steps.head, m)
            if action == "cancel":
                require(m["status"] != "done", "已交付的工作单不能取消")

            def stop(x):
                require(x["status"] == m["status"], "执行状态已更新，请刷新")
                x["manager"].update(epoch="", turn="", busy="")
                x["status"] = "paused"
                steps.interrupted(x)
                if action == "cancel":
                    x["manager"].pop("queue", None)
                    x.update(status="cancelled", needs=None, finished_at=now(), error="")
                    for c in x["cards"]:
                        if c["status"] != "done":
                            c["status"] = "skipped"
                steps.message(x, "decision", {"pause": "已停止派发", "cancel": "已取消",
                                             "revise": "停止原方案，保留旧版成果，重新讨论"}[action])
            await state.update(mid, stop)
            task = _talks.get(mid)
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await scheduler.stop_cards(mid)
            state.event(mid, "note", "停止原计划")
            if action != "revise":
                return store.load(mid)
        if action in ("say", "revise") or (action == "retry" and m["status"] == "draft"):
            require(text or (action == "retry" and m["error"]), "请写下想讨论的问题")
            planning = m["status"] == "draft" or action == "revise"
            base = revised_base if action == "revise" else (
                await asyncio.to_thread(steps.head, m) if planning else g["base"])
            if planning:
                capacity(principal, maximum, mid)

            def chat(x):
                if action == "revise":
                    archive(x)
                prepare(x, text, base)
            saved, _ = await state.update(mid, chat)
            launch(saved)
            return saved
        require(action in ("confirm", "retry", "resume"), "未知操作")
        if action == "retry":
            require(decision and decision == g.get("decision"), "待决定事项已更新，请刷新")
        if action == "confirm" and m["workspace"]:
            require(principal.get("role") == "admin" and await asyncio.to_thread(steps.head, m) == g["base"],
                    "仓库基线已变化或权限不足，请调整方案后重新确认")
        capacity(principal, maximum, mid)
        saved, _ = await state.update(mid, lambda x: begin(x, action, text))
        state.event(mid, "start", "按当前确认范围继续")
        scheduler.ensure_loop(mid)
        return saved
