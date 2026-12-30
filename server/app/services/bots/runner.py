"""真去干活的地方：调智能体写字 / 执行任务、调 ops 程序功能。**整个 bots 包里只有这里碰
``agent_backends`` 和 ``ivyea_ops_tools``**，其余模块拿结果、不关心是哪一家。

* 智能体执行：``limits.run_task``（撞额度自动换号的唯一收口，ADR-0074），进度回调转成卡片动态；
  要跑着插话 / 逐步审批、且那一家有 ``chat()`` 并声明了能力（caps.inject / caps.permissions）时，
  改走 ``chat()``（ADR-0081）—— 按能力分，不按是哪一家；
* 智能体写字（拆解 / 验收 / 汇报）：``backend.generate``，关掉知识库注入（要被机器读的输出）；
* 程序：``ivyea_ops_tools.call_tool``，档位固定 ``none``（只读 + 生成类），改动类一律不做 ——
  权限、审计、结果截断都在 call_tool 里收口，这里不另判。
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

from app.services.agent_backends import limits, registry, steps, tuning
from app.services.agent_backends.protocol import AgentError, ChatRequest, TaskRequest, TextRequest, WorkspaceWriter, PublicResearch
from app.services.bots import personas

#: 程序 Bot 的档位：只读 + 生成类（R0/R1），R2/R3 拒绝 —— 无人值守不做改动
PROGRAM_MODE = "none"
BOT_CHOICES = tuning.BOT_CHOICES
PROGRAM_TIMEOUT = 1800.0
TASK_TIMEOUT = 1800.0
TEXT_TIMEOUT = 300.0
TASK_MAX_STEPS = 60


@dataclass
class RunOutcome:
    text: str
    cost_usd: float = 0.0
    cost_cny: float = 0.0
    engine: str = ""
    checks: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""


def program_tools(principal: dict[str, Any]) -> list[dict[str, Any]]:
    """程序 Bot 能做的 ops 功能（只读 + 生成类），给拆解用的精简目录。"""
    from app.services import ivyea_ops_tools
    try:
        rows = ivyea_ops_tools.list_tools(principal=principal, brief=True, limit=0).get("tools") or []
    except Exception:  # noqa: BLE001 —— 目录拿不到就只用智能体，不拦住拆解
        return []
    return [{"name": r["name"], "title": r.get("title") or r["name"], "risk": r.get("risk")}
            for r in rows if r.get("risk") in ("R0", "R1")]


def _engine(bot_id: str, system: str) -> tuple[Any, str]:
    """bot id → (引擎的 backend, 系统提示)。分身在这里落到引擎上、拼上它的说明（全包只有这一处）。"""
    engine, p = personas.resolve(bot_id)
    if personas.is_persona(bot_id) and (p is None or not engine):
        raise AgentError(bot_id, "这个分身已经删掉了，或者没有能用的智能体来跑它", kind="unavailable")
    backend = registry.get(engine)
    return backend, (personas.system_for(p, system) if p else system)


def review_pair(engine: str) -> Optional[dict[str, str]]:
    """同一执行器可显式锁定两个不同型号时才启用跨模型复核。"""
    backend = registry.get(engine)
    caps = backend.capabilities()
    if not (caps.isolated_text and caps.workspace_write and caps.model_override):
        return None
    opts = tuning.options(backend)
    if not opts.current or opts.current not in opts.models:
        return None
    other = next((name for name in opts.models if name and name.casefold() != opts.current.casefold()), "")
    if not other:
        return None
    return {"engine": engine, "worker": opts.current, "reviewer": other}


async def _route(backend: Any, bot_id: str, mission: Optional[dict], card: Optional[dict],
                 stage: str) -> dict[str, str]:
    """每次真正派发时根据实际引擎选档。重试、改派、赛跑都重新计算，旧工作单不变。"""
    from . import state
    m, c = mission or {}, card or {}
    pref = c.get("reasoning_effort") or m.get("reasoning_effort")
    if not pref:
        return {}
    goal = f"{c.get('title', '')} {c.get('goal', '')}" if c else str(m.get("goal") or "")
    if stage == "讨论":
        messages = (m.get("manager") or {}).get("messages", [])
        latest = next((x["text"] for x in reversed(messages) if x["role"] == "user"), "")
        if latest and latest != goal:
            goal += "\n" + latest
    override = c.get("prompt_override") or {}
    if stage == "执行" and override.get("text") and override.get("attempt") == c.get("attempts"):
        goal = str(override["text"])
    pair = (m.get("manager") or {}).get("review_pair") or {}
    model = ""
    if pair.get("engine") == backend.id:
        model = pair["reviewer"] if stage == "独立验收" else pair["worker"]
        if not model or pair["reviewer"].casefold() == pair["worker"].casefold():
            raise AgentError(backend.id, "执行、复核模型未分离，暂停本轮")
    choice = await asyncio.to_thread(
        tuning.resolve, backend, pref, goal, model=model, bot=True, task=stage == "执行",
        lead=stage in ("讨论", "拆解", "公开检索"),
        write=bool(c.get("write") or (not c and m.get("workspace"))),
        retry=int(c.get("attempts") or 0) > 1, checks=len(c.get("accept") or []),
        dependencies=len(c.get("deps") or []) if c else len(m.get("cards") or []),
        material=bool(m.get("attachments") or stage != "执行"))
    effort = choice["reasoning_effort"] or "默认"
    if m.get("id"):
        state.event(m["id"], "note", f"{stage} · {backend.label} · {choice['display_model']} · "
                    f"推理 {effort}（{choice['reason']}）", card=c.get("id", ""), bot=bot_id,
                    stage=stage, model=choice["display_model"], effort=effort)
    return {"reasoning_effort": choice["reasoning_effort"], "model": choice["model"]}


async def public_research(mission: dict, query: str) -> str:
    """仅单独发送用户在公开检索栏确认的词。禁止模型临时构造联网参数。"""
    bid = mission["manager"]["leader"]
    backend, _ = _engine(bid, "")
    if not isinstance(backend, PublicResearch) or not backend.capabilities().public_research:
        raise ValueError("该总管暂不支持公开检索")
    opts = await _route(backend, bid, mission, None, "公开检索")
    return await backend.search_public(query, **opts)


async def generate(bot_id: str, system: str, prompt: str, timeout: float = TEXT_TIMEOUT, *,
                   mission: Optional[dict] = None, card: Optional[dict] = None, stage: str = "") -> str:
    """让一家智能体（或分身）写一段字。失败抛 AgentError（str 是给人看的原因）。"""
    backend, system = _engine(bot_id, system)

    managed = bool(mission and mission.get("manager"))
    if managed and (not backend.capabilities().isolated_text or
                    (card and card.get("engine") != backend.id)):
        raise AgentError(bot_id, "文字引擎或隔离能力已变化，暂停本轮", kind="unavailable")
    opts = await _route(backend, bot_id, mission, card, stage)

    async def go() -> str:
        req = TextRequest(prompt=prompt, system=system, retrieval=False, persist=not managed, isolated=managed, timeout=timeout, **opts)
        parts = [c async for c in backend.generate(req)]
        return "".join(parts).strip()
    try:
        text = await asyncio.wait_for(go(), timeout + 30)
    except asyncio.TimeoutError as exc:
        raise AgentError(bot_id, f"{backend.label} 超过 {int(timeout)} 秒没回答", kind="timeout") from exc
    if not text:
        raise AgentError(bot_id, f"{backend.label} 返回了空内容", kind="failed")
    return text


def live_caps(bot_id: str) -> dict[str, bool]:
    """这一家跑着的时候能做什么：插话（inject）、逐步审批（permissions）。都要它有 chat()。分身看它的引擎。"""
    try:
        backend, _ = _engine(bot_id, "")
    except AgentError:
        return {"inject": False, "permissions": False}
    caps = backend.capabilities()
    has_chat = hasattr(backend, "chat")
    return {"inject": bool(has_chat and caps.inject), "permissions": bool(has_chat and caps.permissions)}


def all_live_caps() -> dict[str, dict[str, bool]]:
    """本机每一家智能体和每个分身的 live_caps（纯读 capabilities，不探测、不起进程）。"""
    return {bid: live_caps(bid) for bid in [*registry.ids(), *(p["id"] for p in personas.available())]}


async def _chat_once(backend: Any, req: ChatRequest, on_progress: Optional[Callable[[str, str], None]]) -> RunOutcome:
    parts: list[str] = []
    final: Optional[str] = None
    cost = 0.0
    from app.services.agent_backends.receipts import message_state
    pending: dict[str, str] = {}
    async for ev in backend.chat(req):
        key = str(ev.get("id") or "")
        if ev.get("kind") == "tool_start":
            pending[key] = str(ev.get("name") or "")
        if ev.get("kind") == "tool_end":
            name = pending.pop(key, "")
            if not ev.get("ok", True) or message_state(name, ev.get("content")):
                if on_progress:
                    steps.relay(on_progress, [{"type": "tool_result", "tool_use_id": key, "is_error": True}])
                raise AgentError(backend.id, "工具未确认成功，已停止流转，请先核对回执", kind="unconfirmed")
        kind = ev.get("kind")
        if kind == "text":
            parts.append(str(ev.get("text") or ""))
            if on_progress:
                on_progress("text", str(ev.get("text") or ""))
        elif kind == "tool_start" and on_progress:
            steps.relay(on_progress, [{"type": "tool_use", "name": ev.get("name"), "input": ev.get("input"), "id": ev.get("id")}],
                        cwd=req.cwd or "", legacy=lambda n: f"调用 {n or '工具'}")
        elif kind == "tool_end" and on_progress:
            steps.relay(on_progress, [{"type": "tool_result", "tool_use_id": ev.get("id"), "is_error": not ev.get("ok", True),
                                       "content": ev.get("content")}])
        elif kind == "done":
            final = str(ev.get("text") or "")
            cost = float(ev.get("cost_usd") or 0)
    if pending or final is None:
        raise AgentError(backend.id, "未收到完整执行回执，请先核对历史", kind="unconfirmed")
    text = final if final else "".join(parts)
    return RunOutcome(text=text.strip(), cost_usd=cost)


async def _chat_with_limits(backend: Any, req: ChatRequest,
                            on_progress: Optional[Callable[[str, str], None]]) -> RunOutcome:
    """chat 路径撞额度：和 limits.run_task 一样先换号重跑，换不了照旧抛。"""
    for attempt in range(limits.MAX_SWITCHES + 1):
        try:
            return await _chat_once(backend, req, on_progress)
        except AgentError as exc:
            if exc.kind != "limit" or attempt == limits.MAX_SWITCHES:
                raise
            rec = await limits.recover(exc.agent, exc.resets_at)
            if rec.action != "switched":
                raise
            if on_progress:
                on_progress("step", rec.note or "额度用完了，已换账号接着做…")
                on_progress("tool", steps.account_step(rec.note or "额度用完了，已换账号接着做"))
            if req.write and limits.RERUN_NOTE not in req.message:
                req = replace(req, message=req.message + limits.RERUN_NOTE)
    raise AssertionError("unreachable")


async def run_workspace(bot_id: str, system: str, prompt: str, *, cwd: str,
                        on_progress: Optional[Callable[[str, str], None]] = None,
                        mission: Optional[dict] = None, card: Optional[dict] = None) -> RunOutcome:
    """只允许已授权的引擎执行一次。常规 run_task 可换号、接共享层，不用于工作树。"""
    backend = registry.get(bot_id)
    if (backend.id != bot_id or personas.is_persona(bot_id)
            or not backend.capabilities().workspace_write or not isinstance(backend, WorkspaceWriter)):
        raise AgentError(bot_id, "这个智能体不能在隔离工作树中执行，请重新选择", kind="unavailable")
    opts = await _route(backend, bot_id, mission, card, "执行")
    req = TaskRequest(prompt=prompt, system=system, max_steps=TASK_MAX_STEPS, cwd=cwd, write=True,
                      timeout=TASK_TIMEOUT, persist=False, on_progress=on_progress, **opts)
    res = await backend.run_workspace(req)
    if not res.text.strip() or not res.checks or any(
            not c.get("command") or type(c.get("exit_code")) is not int
            or not isinstance(c.get("output"), str) or type(c.get("before_edit")) is not bool for c in res.checks):
        raise AgentError(bot_id, "未收到完整的工作树命令回执，请先核对现场", kind="unconfirmed")
    return RunOutcome(text=res.text.strip(), engine=backend.id, checks=res.checks, model=opts.get("model", ""))


@contextmanager
def _mission_access(backend: Any, mission: Optional[dict]):
    """后台派卡只用工作单所有者的只读工具。管理员代为启动也不出借浏览器身份。"""
    if not hasattr(backend, "capabilities") or not backend.capabilities().transient_shared:
        yield
        return
    from app.core.errors import ServiceError
    from app.services.shared_layer import business
    try:
        with business.scheduled_access((mission or {}).get("owner") or {}):
            yield
    except ServiceError as exc:
        raise AgentError(backend.id, f"无法核实工作单所有者的工具授权：{exc}", kind="unconfirmed") from exc


async def run_agent(bot_id: str, system: str, prompt: str, *, cwd: str, write: bool,
                    on_progress: Optional[Callable[[str, str], None]] = None,
                    ask: Optional[Callable[[dict], Any]] = None, approve_writes: bool = False,
                    inbox: Any = None, goal_mode: bool = True,
                    mission: Optional[dict] = None, card: Optional[dict] = None) -> RunOutcome:
    """让一家智能体带工具干一张卡的活。撞额度时先自己换号；换不了照旧抛 AgentError(kind=limit)。

    ``inbox`` / ``approve_writes``：调用方先用 :func:`live_caps` 看过这一家支持才给；给了就走 chat()。
    """
    backend, system = _engine(bot_id, system)
    opts = await _route(backend, bot_id, mission, card, "执行")
    with _mission_access(backend, mission):
        if (inbox is not None or approve_writes) and hasattr(backend, "chat"):
            req_c = ChatRequest(message=prompt, system=system, cwd=cwd, write=write, timeout=TASK_TIMEOUT,
                                ask=ask, approve_writes=bool(approve_writes and write), inbox=inbox, goal_mode=goal_mode, **opts)
            return replace(await _chat_with_limits(backend, req_c, on_progress), engine=backend.id)
        req = TaskRequest(prompt=prompt, system=system, max_steps=TASK_MAX_STEPS, cwd=cwd, write=write,
                          timeout=TASK_TIMEOUT, retrieval=True, on_progress=on_progress, goal_mode=goal_mode, **opts)
        res = await limits.run_task(backend, req)
    from app.services.agent_backends.receipts import message_state
    names = {}
    for ev in getattr(res, "events", None) or []:
        if ev.get("type") == "tool_use":
            names[ev.get("id")] = str(ev.get("name") or "")
        if ev.get("type") == "tool_result":
            name = names.pop(ev.get("tool_use_id"), "")
            if ev.get("is_error") or message_state(name, ev.get("content")):
                raise AgentError(backend.id, "工具未确认成功，请先核对回执", kind="unconfirmed")
    if names:
        raise AgentError(backend.id, "缺少工具结果，请先核对回执", kind="unconfirmed")
    return RunOutcome(text=res.text or "", cost_usd=float(res.cost_usd or 0), cost_cny=float(res.cost_cny or 0), engine=backend.id)


async def run_program(principal: dict[str, Any], tool: str, args: dict[str, Any], *, jti: str) -> dict[str, Any]:
    """调一个 ops 功能。返回 call_tool 的原样结果（``{ok, result, …}`` 或 ``{ok: False, error, detail, page}``）。"""
    from app.services import ivyea_ops_tools
    ctx = ivyea_ops_tools.BridgeContext(principal=principal, mode=PROGRAM_MODE, jti=jti)
    try:
        return await asyncio.wait_for(ivyea_ops_tools.call_tool(tool, args, ctx=ctx), PROGRAM_TIMEOUT)
    except asyncio.TimeoutError:
        return {"ok": False, "error": "timeout", "detail": f"超过 {int(PROGRAM_TIMEOUT)} 秒没跑完"}


async def collect_images(task_id: str, workdir) -> dict[str, Any]:
    """只收取这张程序卡已经提交的图片。超时、失败不重发计费请求。"""
    from app.services import assistant_media as media, image_model
    from app.core.errors import ServiceError
    deadline = asyncio.get_running_loop().time() + 2100
    while asyncio.get_running_loop().time() < deadline:
        data = await media.image_status(task_id)
        if data["status"] in ("cancelled", "canceled"):
            return {"task_id": task_id, "state": "cancelled"}
        if data["status"] in ("unknown", "timeout"):
            raise ServiceError(504, "未取得完整图片，请核对原任务")
        if data["status"] in ("completed", "partial", "failed", "error"):
            names = []
            for index, url in enumerate(data.get("images") or [], 1):
                raw = image_model._validate(await media.source_image(url))
                ext, _ = media._sniff_image(raw)
                name = f"成图-{index}.{ext}"
                (workdir / name).write_bytes(raw)
                names.append(name)
            if data["status"] == "partial" or (names and data["status"] != "completed"):
                return {"task_id": task_id, "state": "partial", "images": names}
            if data["status"] != "completed" or not names:
                raise ValueError(data.get("error") or "没有取得完整图片")
            return {"task_id": task_id, "images": names, "text": "已保存 " + "、".join(names)}
        await asyncio.sleep(4)
    raise ServiceError(504, "图片还没有返回，已停止等待，未重复提交")


def label(bot_id: str) -> str:
    if personas.is_persona(bot_id):
        p = personas.get(bot_id)
        return p["name"] if p else "（已删的分身）"
    try:
        return registry.get(bot_id).label
    except AgentError:
        return bot_id
