"""跑一轮外部智能体的任务台对话，翻成 SSE；能停、浏览器断开不打断、跑完落库。

为什么生产者单独一个 task
------------------------
SSE 生成器跟着那个 HTTP 连接走：标签页一关它就被关掉。要是直接在生成器里迭代子进程，
关页面就等于掐掉这一轮 —— 而 IvyeaAgent 那边早就定了「断开不打断」（回来能看到结果）。
所以真正干活的是一个独立的 asyncio task，往队列里放帧；生成器只是在有人看的时候把队列
吐出去。没人看了，task 照跑、照样落库。
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Optional

from app.core.config import settings
from app.core.streaming import HEARTBEAT
from app.services.agent_backends import limits, registry
from app.services.agent_backends import tuning
from app.services.agent_backends.protocol import AgentError, Capabilities, ChatRequest, TaskRequest
from app.services.global_agent import model_chip

from . import extensions, later, store
from .asks import TurnAsks
from .frames import TurnFrames, frame, history_prompt

logger = logging.getLogger("ivyea.services.console_bridge.turns")

_HEARTBEAT_S = 15.0
_DONE = object()


class _LimitStop(Exception):
    """撞上限且换不了号：带着原来的错误和恢复建议跳出重试。"""

    def __init__(self, exc: AgentError, rec: "limits.Recovery") -> None:
        super().__init__(str(exc))
        self.exc, self.rec = exc, rec

@dataclass
class _Live:
    """一轮正在跑。停止 / 插话要从线程池里的同步路由调过来，所以连事件循环一起记。"""
    loop: asyncio.AbstractEventLoop
    task: asyncio.Task
    queue: asyncio.Queue
    inbox: Optional[asyncio.Queue]


#: 正在跑的轮次：会话 id → _Live
_LIVE: dict[str, _Live] = {}
_LIVE_LOCK = threading.Lock()


@dataclass
class Hooks:
    """调用方（agent_console）的记账口：审批卡的归属 / 留痕 / 推送。桥自己不认识那些表。"""
    on_permission: Callable[[str, str, str], None] = lambda rid, title, op: None
    on_decision: Callable[[str, str], None] = lambda rid, decision: None


def _attachments_text(payload: dict[str, Any]) -> str:
    """附图（已由视觉读成文字）和会话附件（文档正文）并进这一轮的用户消息。"""
    parts = []
    for i, a in enumerate(payload.get("attachments") or [], 1):
        text = str((a or {}).get("text") or "").strip()
        if not text:
            continue
        if a.get("kind") == "document":
            parts.append(f"[附件：{a.get('name') or '文档'}]\n{text[:30000]}")
        else:
            parts.append(f"[附图 {i}（看图结果）]\n{text}")
    return "\n\n".join(parts)


def mode_of(payload: dict[str, Any], caps: Capabilities) -> tuple[bool, bool, str]:
    """(能不能写, 写之前要不要逐步问人, 要不要在开头说明一句)。

    审批放行档：这家接得上逐步审批（capabilities.permissions，如 Claude 的 stdin 控制协议）
    就真的逐步审批；接不上的（Codex / Antigravity / Hermes 的命令行没有这种回调）按只读跑，
    并当场说清楚 —— 悄悄放开写是越权，悄悄挡掉用户会以为它坏了。
    """
    wire = str(payload.get("approval") or "none")
    if wire == "auto" and not payload.get("plan_mode"):
        return True, False, ""
    if wire == "remote":
        if caps.permissions:
            return True, True, ""
        return False, False, "这个智能体不支持逐步审批，这一轮按「只读」跑：只查数、不改东西。要它动手请切到「完全放行」。"
    return False, False, ""


def _session_dir(session_id: str) -> str:
    d = Path(settings.data_dir) / "console_external" / session_id
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _native_chat(backend: Any, *, persist: bool, use_tools: bool) -> bool:
    """只有明确支持禁用工具的适配器才可在纯文字轮走原生续聊。临时轮从不续聊。"""
    if not persist or not callable(getattr(backend, "chat", None)):
        return False
    return use_tools or (hasattr(backend, "capabilities") and backend.capabilities().native_text_chat)


async def _attempt(q: asyncio.Queue, frames: TurnFrames, backend: Any, req: ChatRequest) -> None:
    """跑一遍。撞上限抛 AgentError(kind=limit)，由 _produce 决定换号重来还是排队到重置。"""
    if req.local_summary_only:
        # 临时汇总不能走纯文本、常驻会话或永久机器密钥。按技能入口同样核对单轮 MCP。
        from app.services.agent_backends import ops_port
        from app.services.shared_layer import business
        key = business.handle()
        row = business.resolve(key) if key else None
        if (not row or not row["turn"].summary_only or not req.use_tools or req.persist or req.write
                or req.resume or req.history or req.cwd or req.retrieval or req.system or req.skill):
            raise AgentError(backend.id, "无法确认本轮只读汇总范围，未发送内容")
        server = ops_port.shared_server(backend.id, backend.label)
        if not server or server.token != key:
            raise AgentError(backend.id, "未取得本轮只读汇总工具授权，未发送内容")
    native = _native_chat(backend, persist=req.persist, use_tools=req.use_tools)
    if not req.use_tools and not native:
        from app.services.agent_backends.protocol import TextRequest
        text_req = TextRequest(prompt=history_prompt(req.history, req.message), system=req.system,
                               retrieval=req.retrieval, persist=req.persist, model=req.model, reasoning_effort=req.reasoning_effort)
        async for text in backend.generate(text_req):
            for chunk in frames.feed({"kind": "text", "text": text}):
                await q.put(chunk)
        if not frames.text.strip():
            raise AgentError(backend.id, "没有收到回答", kind="unconfirmed")
        for chunk in frames.feed({"kind": "done", "text": frames.text}):
            await q.put(chunk)
        return
    if native:
        async for ev in backend.chat(req):
            for chunk in frames.feed(ev):
                await q.put(chunk)
        if frames.final is None:
            raise AgentError(backend.id, "连接中断，结果未确认，请先核对历史", kind="unconfirmed")
        return
    # 不能原生续聊：之前几轮写进提示词。正文和「在调哪个工具」走 run_task 的进度回调**边跑边推**
    # —— 以前这里不给回调，Codex / Grok / Antigravity 的命令行明明在逐字吐，界面却要等整轮跑完才一次
    # 蹦出整段（2026-12-15 维护者：「首字慢、没有流式输出」）。进度是这一家逐字（Grok / Antigravity）
    # 还是逐条消息（Codex）、或者只有收尾一次（Hermes），由各适配器决定；收尾的 final 照旧带规范终稿。
    progress = _ProgressPump(q, frames)
    res = await backend.run_task(TaskRequest(
        prompt=history_prompt(req.history, req.message), system=req.system,
        cwd=req.cwd or None, write=req.write, persist=req.persist, timeout=req.timeout,
        on_progress=None if req.local_summary_only else progress, skill=req.skill,
        model=req.model, reasoning_effort=req.reasoning_effort))
    if req.local_summary_only and not business.summary_confirmed():
        raise AgentError(backend.id, "未收到本轮有效的本机汇总回执，无法确认经营结论", kind="unconfirmed")
    for ev in res.events or []:
        if ev.get("type") == "tool_use":
            for chunk in frames.feed({"kind": "tool_start", "id": ev.get("id"), "name": ev.get("name"),
                                      "input": ev.get("input")}):
                await q.put(chunk)
        elif ev.get("type") == "tool_result":
            for chunk in frames.feed({"kind": "tool_end", "id": ev.get("tool_use_id"),
                                      "ok": not ev.get("is_error"), "content": ev.get("content")}):
                await q.put(chunk)
    tail = [] if progress.streamed else frames.feed({"kind": "text", "text": res.text})
    for chunk in [*frames.close_running_steps("unknown"), *tail,
                  *frames.feed({"kind": "done", "text": res.text, "cost_usd": res.cost_usd})]:
        await q.put(chunk)
    if res.session_id:
        frames.native_id = res.session_id


class _ProgressPump:
    """run_task 的进度回调 → 任务台的帧：正文增量是 token，「调用了 X」是 stage（过程块头一行）。

    适配器在事件循环里（读子进程输出的协程中）回调，直接 put_nowait；万一哪家从别的线程回调，
    改走 call_soon_threadsafe，不在别的线程里动队列和 frames。"""

    def __init__(self, q: asyncio.Queue, frames: TurnFrames) -> None:
        self.q = q
        self.frames = frames
        self.streamed = False
        self._loop = asyncio.get_running_loop()

    def __call__(self, kind: str, text: str) -> None:
        try:
            on_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            self._push(kind, text)
        else:
            self._loop.call_soon_threadsafe(self._push, kind, text)

    def _push(self, kind: str, text: str) -> None:
        if kind == "text":
            self.streamed = True
            for chunk in self.frames.feed({"kind": "text", "text": text}):
                self.q.put_nowait(chunk)
        elif kind == "step":
            self.q.put_nowait(frame("stage", {"label": text}))


def _again(req: ChatRequest, frames: TurnFrames) -> ChatRequest:
    """换了账号之后再来一遍：能原生续聊的就在同一个会话里说「接着做」，不能的整段重跑。"""
    if frames.native_id:
        return replace(req, message=limits.CONTINUE_PROMPT, resume=frames.native_id)
    if limits.RERUN_NOTE in req.message:
        return req
    return replace(req, message=req.message + limits.RERUN_NOTE)


async def _produce(q: asyncio.Queue, frames: TurnFrames, backend: Any, req: ChatRequest,
                   session_id: str, turn: int, resume_ctx: Optional[dict] = None) -> None:
    failed = False
    try:
        for attempt in range(limits.MAX_SWITCHES + 1):
            try:
                from app.services.shared_layer.business import console_access
                with console_access(req.write and not req.approve_writes, summary_only=req.local_summary_only):
                    await _attempt(q, frames, backend, req)
                break
            except AgentError as exc:
                if req.local_summary_only:
                    # 不为一次性经营汇总自动切换模型账号或重复执行。
                    raise
                if frames.steps:
                    raise AgentError(exc.agent, "工具已开始，结果未确认，请先核对回执", kind="unconfirmed") from exc
                if exc.kind != "limit" or attempt == limits.MAX_SWITCHES:
                    raise
                rec = await limits.recover(exc.agent, exc.resets_at)
                if rec.action != "switched":
                    raise _LimitStop(exc, rec) from exc
                for chunk in frames.close_running_steps("error"):
                    await q.put(chunk)
                await q.put(frames.notice(rec.note or f"{frames.agent_label} 额度用完了，已换账号接着做"))
                req = _again(req, frames)
    except _LimitStop as stop:
        failed = True
        for chunk in frames.close_running_steps("error"):
            await q.put(chunk)
        until = stop.rec.until or stop.exc.resets_at
        at = None
        if until and req.persist and resume_ctx is not None:
            at = later.schedule(session_id, until, str(resume_ctx.get("principal") or ""), resume_ctx)
        hint = (f"{limits.when(at)} 左右会在这条会话里自动接着做；在这之前你发新消息就以你的为准"
                if at else "额度重置后在这条会话里说「继续」就能接着做")
        await q.put(frame("error", {"error_label": f"{frames.agent_label} 额度用完了", "detail": str(stop.exc),
                                  "hint": hint, "resume_at": at}))
    except asyncio.CancelledError:
        failed = True
        for chunk in frames.close_running_steps("cancelled"):
            q.put_nowait(chunk)
        q.put_nowait(frame("cancelled", {"session_id": session_id, "text": frames.text.strip()}))
    except AgentError as exc:
        failed = True
        for chunk in frames.close_running_steps("error"):
            await q.put(chunk)
        await q.put(frame("error", {"error_label": f"{frames.agent_label} 没答上来", "detail": str(exc),
                                  "hint": "系统配置 → 智能体 里点「实测」看看它的状态"}))
    except Exception as exc:  # noqa: BLE001 —— 任何意外都要变成界面上的一句话，而不是一条断掉的流
        failed = True
        logger.exception("外部智能体任务台一轮出错")
        for chunk in frames.close_running_steps("error"):
            await q.put(chunk)
        await q.put(frame("error", {"detail": f"{frames.agent_label} 这一轮出错了：{str(exc)[:300]}"}))
    finally:
        try:
            who = str((resume_ctx or {}).get("principal") or "")
            failed = failed or any(row["status"] != "ok" for row in frames.recorded_steps())
            if req.persist:
                store.finish_turn(session_id, turn, extensions.answer_for(session_id, who, frames.answer()),
                                  frames.recorded_steps(), failed=failed, native_id=frames.native_id)
        except Exception:  # noqa: BLE001
            logger.exception("外部智能体会话落库失败")
        with _LIVE_LOCK:
            _LIVE.pop(session_id, None)
        q.put_nowait(_DONE)


@dataclass
class Prepared:
    session_id: str
    backend: Any
    req: ChatRequest
    frames: TurnFrames
    notice: str
    user_text: str
    #: 写之前逐步问人（审批放行档）/ 允许弹提问卡 / 能接跑着时的插话
    approvals: bool = False
    questions: bool = False
    inject: bool = False
    hooks: Hooks = field(default_factory=Hooks)
    #: 撞上限要排队到点续跑时用：谁的会话、这一轮的档位（later.MODE_KEYS）
    resume_ctx: dict = field(default_factory=dict)


def handles(session_id: str) -> bool:
    """这一轮该不该走这里：续一条外部会话，或者新开一轮而全局智能体说不了任务台的原生协议。
    续一条原生会话照旧回原生那条路 —— 会话在哪家，就由哪家接着聊。"""
    if session_id:
        return store.is_external(session_id)
    return not registry.current().capabilities().native_console


def prepare(payload: dict[str, Any], principal: str, hooks: Optional[Hooks] = None) -> Prepared:
    """定下会话、后端、这一轮的请求。抛 AgentError = 这一家现在用不了（路由转成 503 + 原因）。"""
    sid = str(payload.get("session_id") or "")
    if sid and store.is_external(sid):
        row = store.session(sid)
        if not row:
            raise AgentError("console", "这条会话找不到了（可能被删了），新开一条吧", kind="unavailable")
        agent_id = row["agent"]
    else:
        agent_id = registry.current_id()
        sid = store.new_id(agent_id)
    backend = registry.get(agent_id)
    det = registry.detect(agent_id)
    if not det.ready:
        raise AgentError(agent_id, f"{det.label} 现在用不了：{det.problem or '未就绪'}"
                         + (f"（{det.fix}）" if det.fix else ""), kind="unavailable")
    with _LIVE_LOCK:
        if sid in _LIVE:
            raise AgentError(agent_id, "这条会话还有一轮没跑完，等它结束或先停掉", kind="failed")
    model = str(payload.get("model") or "")
    effort = str(payload.get("reasoning_effort") or "")
    if model or effort:
        pick = tuning.resolve(backend, effort, str(payload.get("message") or ""), model=model,
                              **tuning.chat_signals(payload))
        effort = pick["reasoning_effort"]
    persist = payload.get("persist") is not False
    use_tools = payload.get("use_tools") is not False
    cwd = str(payload.get("workspace") or "")
    if persist:
        later.cancel(sid)
        row = store.ensure_session(sid, agent_id, cwd or _session_dir(sid), principal)
    else:
        row = {"cwd": cwd}
    caps = backend.capabilities() if hasattr(backend, "capabilities") else Capabilities()
    write, approvals, notice = mode_of(payload, caps) if use_tools else (False, False, "")
    summary_only = payload.get("local_summary_only") is True
    if summary_only and (not caps.scoped_mcp or caps.native_console or persist or write or not use_tools):
        raise AgentError(agent_id, "当前智能体或会话无法限制到只读汇总，未发送内容")
    chat_native = _native_chat(backend, persist=persist, use_tools=use_tools)
    if approvals and not chat_native:
        raise AgentError(agent_id, "此模式无法逐步审批，请使用任务台持久会话")
    extra = _attachments_text(payload)
    message = str(payload.get("message") or "") + (f"\n\n{extra}" if extra else "")
    # 业务给自己的会话补的系统提示（Bot「家」会话：分身说明 + 它记下的，见 extensions）
    system = "" if summary_only else str(payload.get("system") or "") + extensions.system_for(sid, principal)
    req = ChatRequest(
        message=message, system=system, resume=row.get("native_id") or "", model=model, reasoning_effort=effort,
        cwd=row["cwd"], write=write, skill=str(payload.get("skill") or ""),
        use_tools=use_tools, persist=persist, retrieval=bool(payload.get("inject_retrieval", True)),
        local_summary_only=summary_only,
        history=store.history(sid, include_sources=True) if not chat_native and payload.get("session_id") else [])
    chip = model or (det.label if req.resume and caps.native_text_chat else model_chip(det))
    return Prepared(sid, backend, req, TurnFrames(sid, det.label, chip), notice, str(payload.get("message") or ""),
                    approvals=approvals and chat_native,
                    questions=use_tools and bool(payload.get("interactive")) and caps.questions and chat_native,
                    inject=use_tools and caps.inject and chat_native, hooks=hooks or Hooks(),
                    resume_ctx={"principal": principal, **{k: payload.get(k) for k in later.MODE_KEYS},
                                "reasoning_effort": effort})


async def stream(p: Prepared) -> AsyncIterator[Any]:
    """帧流（(事件名, 数据) 或 HEARTBEAT）。调用方先 prepare（失败要在开流之前报；拿到会话 id 好登记归属）。"""
    sid, backend, req, frames, notice = p.session_id, p.backend, p.req, p.frames, p.notice
    turn = store.begin_turn(sid, p.user_text) if req.persist else -1
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    start = frames.start(read_only=not req.write)
    if req.local_summary_only:
        start[1]["local_summary_only"] = True
    if req.reasoning_effort:
        start[1]["reasoning_effort"] = req.reasoning_effort
    q.put_nowait(start)
    if notice:
        q.put_nowait(frames.notice(notice))
    task_box: list[asyncio.Task] = []
    if p.approvals or p.questions:
        req.ask = TurnAsks(sid, emit=q.put, on_permission=p.hooks.on_permission,
                           on_decision=p.hooks.on_decision,
                           abort=lambda: task_box and task_box[0].cancel()).ask
    req.approve_writes = p.approvals
    req.questions = p.questions
    inbox: Optional[asyncio.Queue] = asyncio.Queue() if p.inject else None
    req.inbox = inbox
    task = loop.create_task(_produce(q, frames, backend, req, sid, turn, p.resume_ctx))
    task_box.append(task)
    with _LIVE_LOCK:
        _LIVE[sid] = _Live(loop, task, q, inbox)
    while True:
        try:
            item = await asyncio.wait_for(q.get(), timeout=_HEARTBEAT_S)
        except asyncio.TimeoutError:
            yield HEARTBEAT
            continue
        if item is _DONE:
            return
        yield item


def cancel(session_id: str) -> bool:
    """真的停：取消那个 task，CliRun 会把整棵进程树杀掉。返回这条会话当时有没有在跑。"""
    with _LIVE_LOCK:
        hit = _LIVE.get(session_id)
    if not hit:
        return False
    hit.loop.call_soon_threadsafe(hit.task.cancel)
    return True


def inject(session_id: str, text: str, *, wait_s: float = 15.0) -> dict[str, Any]:
    """跑着时插话（线程池里的同步路由调）。accepted=False 时前端把这句排到下一轮发。

    只有后端真的把它写进了这一轮才回 accepted —— 「请求成功」不等于「它读到了」。
    """
    with _LIVE_LOCK:
        hit = _LIVE.get(session_id)
    if not hit:
        return {"ok": True, "accepted": False, "reason": "no_live_turn"}
    if hit.inbox is None:
        return {"ok": True, "accepted": False, "reason": "no_input_channel"}
    inbox, queue = hit.inbox, hit.queue
    item = {"id": uuid.uuid4().hex[:12], "text": text, "ts": time.time()}

    async def put() -> bool:
        fut = asyncio.get_running_loop().create_future()

        def ack(ok: bool) -> None:
            # 在后端写进去的那一刻排帧：一定在模型对这句话的回应之前
            if ok:
                queue.put_nowait(frame("injected", {**item, "session_id": session_id}))
            if not fut.done():
                fut.set_result(ok)
        await inbox.put((text, ack))
        return await asyncio.wait_for(fut, wait_s)
    try:
        ok = asyncio.run_coroutine_threadsafe(put(), hit.loop).result(timeout=wait_s + 2)
    except Exception:  # noqa: BLE001 —— 超时 / 循环已关：都按没接上
        ok = False
    if not ok:
        return {"ok": True, "accepted": False, "reason": "no_live_turn"}
    return {"ok": True, "accepted": True, "item": item}


def running(session_id: str) -> bool:
    with _LIVE_LOCK:
        return session_id in _LIVE


def live_ids() -> list[str]:
    with _LIVE_LOCK:
        return list(_LIVE)


def detail(session_id: str, turns: int = 8, before: Optional[int] = None) -> Optional[dict[str, Any]]:
    d = store.detail(session_id, turns, before)
    if d is None:
        return None
    return {"ok": True, "session": d, "live": {"running": running(session_id)}}


# ── 撞上限排队的会话：到点自动接着做（ADR-0074）────────────────────────────

_RESUME_TICK_S = 30
_resuming: set[asyncio.Task] = set()


async def _resume_one(session_id: str, row: dict[str, Any]) -> None:
    if not store.is_external(session_id) or not store.session(session_id):
        return
    payload = {**(row.get("mode") or {}), "session_id": session_id, "message": limits.CONTINUE_PROMPT,
               "interactive": False}
    try:
        prep = prepare(payload, str(row.get("principal") or ""))
    except Exception as exc:  # noqa: BLE001 —— 那一家还没好 / 这条会话正在跑：这次算了
        logger.info("到点续跑 %s 没开起来：%s", session_id, exc)
        return
    async for _ in stream(prep):
        pass


async def resume_loop() -> None:
    """每 30 秒看一眼排队的会话，到点的各起一个后台轮次（没人看也照跑、照样落库）。"""
    while True:
        await asyncio.sleep(_RESUME_TICK_S)
        try:
            for sid, row in later.due():
                t = asyncio.create_task(_resume_one(sid, row))
                _resuming.add(t)
                t.add_done_callback(_resuming.discard)
        except Exception:  # noqa: BLE001
            logger.exception("任务台到点续跑出错")
