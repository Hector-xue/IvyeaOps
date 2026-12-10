"""审计（ASIN / 广告）里「让智能体跑一遍」的那一段：选谁跑、跑、看进度、停、超时。两个审计共用。

只走协议（2026-12-09 解耦复查）
------------------------------
以前 ``runners._build_runner_cmd`` 按执行器名 if/elif 拼 hermes / codex / antigravity / claude 的命令行，
两个审计各自起子进程、读 stdout、发 SIGTERM —— 而同样的拼法、解析、杀进程树在每家适配器里又写了
一份。两份迟早对不上（这次就发现审计的 claude 走 ``--print`` 纯文本，适配器走 stream-json）。

现在审计只调 ``registry.get(id).run_task(TaskRequest)``：
- 各家怎么拼参数、怎么解析输出、怎么挂共享层，是适配器的事；
- **停止**：取消 run_task 所在的协程，适配器负责让那一家真停（杀进程树 / 调 IvyeaAgent 的停止接口 ——
  serve 设计成调用方断开不打断轮次，光断开它会接着跑、接着扣数据源的点）；
- **进度**：适配器经 ``on_progress`` 送回正文增量（写进实时日志给页面预览）和一句话进度。

选谁跑：``auto`` = 审计单独指定的那家 / 全局智能体；它不能干活时按目录里的替补顺序找。指定了某一家
就只用它，不能干活就把原因原样告诉用户，不悄悄换一家。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from app.services.agent_backends import catalog, registry
from app.services.agent_backends.protocol import AgentError, TaskRequest, TaskResult
from app.services.agent_backends.settings import audit_default

logger = logging.getLogger("ivyea.services.audit_runner")

#: 多久看一次「停止」和心跳
POLL_SECONDS = 2.0
#: 适配器自己的超时之外再留的余量（它先超时、先把进程树杀干净，这里只是兜底）
_GRACE_SECONDS = 60.0


class Cancelled(Exception):
    """用户点了停止，那一家已经被叫停。"""


class Unavailable(RuntimeError):
    """选的执行器现在用不了（没装 / 没登录 / 服务没起来）。入口据此回 400，和「另一个审计正在跑」的 409 分开。"""


def require(pref: str) -> "Resolved":
    """开跑前的预检：能跑就返回谁来跑，不能就抛 :class:`Unavailable`（原因原样给用户）。"""
    who, why = resolve(pref)
    if who is None:
        raise Unavailable(why or f"执行器 {pref} 现在用不了")
    return who


@dataclass(frozen=True)
class Resolved:
    agent_id: str
    label: str
    #: 存进任务元数据的执行器名（老任务和前端认 ``ivyea-agent`` 这种老名字）
    runner: str


@dataclass
class Plan:
    """这一次审计要智能体做什么。"""

    prompt: str
    system: str = ""
    #: Skill 中心里的技能名（外部智能体经共享层读）
    skill: str = ""
    #: 同一个技能在随 ops 打包那一家技能库里的 id
    builtin_skill: str = ""
    retrieval: bool = False
    write: bool = False
    cwd: Optional[str] = None
    max_steps: int = 80
    timeout: float = 1800.0


@dataclass
class Outcome:
    text: str
    events: list[dict[str, Any]] = field(default_factory=list)
    session_id: str = ""
    cost_cny: Optional[float] = None
    cost_usd: Optional[float] = None


def _resolved(agent_id: str) -> Resolved:
    return Resolved(agent_id, catalog.label(agent_id), catalog.runner_of(agent_id))


def known(pref: str) -> bool:
    """是不是认得的执行器名（``auto`` / 五家的 id / 老执行器名如 ``ivyea-agent``）。"""
    key = registry.normalize(pref or "auto")
    return key == "auto" or key in registry.ids()


def resolve(pref: str) -> tuple[Optional[Resolved], str]:
    """执行器偏好 → (谁来跑, 不能跑时的原因)。"""
    key = registry.normalize(pref or "auto")
    if key == "auto":
        order: list[str] = []
        for cand in (registry.normalize(audit_default()), *catalog.fallback_order()):
            if cand in registry.ids() and cand not in order:
                order.append(cand)
        reasons: list[str] = []
        for cand in order:
            det = registry.detect(cand)
            if det.ready:
                return _resolved(cand), ""
            reasons.append(f"{det.label}：{det.problem or '不可用'}")
        return None, "没有能用的智能体（" + "；".join(reasons) + "）"
    if key not in registry.ids():
        return None, f"不认识的执行器：{pref}"
    det = registry.detect(key)
    if not det.ready:
        return None, f"{det.label} 现在用不了：{det.problem or '不可用'}" + (f"。{det.fix}" if det.fix else "")
    return _resolved(key), ""


def _audit_pinned() -> bool:
    """系统配置里单独给审计指定过智能体（audit_default_runner）。"""
    try:
        from app.core import hub_settings
        return bool(str(hub_settings.get("audit_default_runner") or "").strip())
    except Exception:  # noqa: BLE001 — 读不到按没指定处理，只影响一个标签
        return False


def status() -> list[dict[str, Any]]:
    """审计页执行器选择器：一行「自动（当前是谁）」+ 每家一行。和 :func:`resolve` 同源。"""
    auto, why = resolve("auto")
    rows: list[dict[str, Any]] = [{
        "name": "auto",
        # 没单独指定审计用谁时，「自动」就是跟随全局智能体 —— 写明，不让人猜「自动」是谁定的
        "label": (f"{'跟随全局' if not _audit_pinned() else '自动'}（当前：{auto.label if auto else '无可用'}）"),
        "available": auto is not None,
        "path": None,
        "reason": None if auto else why,
        "auto_resolved_to": auto.runner if auto else None,
    }]
    for det in registry.detect_all():
        rows.append({
            "name": catalog.runner_of(det.id),
            "label": det.label,
            "available": det.ready,
            "path": det.path or None,
            "reason": None if det.ready else (det.problem or "不可用"),
            "data_source_ready": not det.notice,
            "data_source_hint": det.notice or None,
        })
    return rows


async def run(who: Resolved, plan: Plan, *, live_log: Path, should_cancel: Callable[[], bool],
              on_status: Callable[[str], None]) -> Outcome:
    """跑一遍。正文增量边跑边追加进 ``live_log``（页面实时预览读它），每 2 秒报一次进度。

    抛 :class:`Cancelled`（用户停了）、:class:`AgentError`（那一家没干成 / 超时，``str`` 是给用户看的原因）。
    """
    backend = registry.get(who.agent_id)
    written = 0
    last_step = ""
    live_log.parent.mkdir(parents=True, exist_ok=True)
    log = live_log.open("a", encoding="utf-8")

    def progress(kind: str, text: str) -> None:
        nonlocal written, last_step
        if kind == "text":
            log.write(text)
            log.flush()
            written += len(text.encode("utf-8"))
        elif kind == "step":
            last_step = text

    req = TaskRequest(prompt=plan.prompt, system=plan.system, max_steps=plan.max_steps, cwd=plan.cwd,
                      write=plan.write, timeout=plan.timeout, skill=plan.skill, builtin_skill=plan.builtin_skill,
                      retrieval=plan.retrieval, on_progress=progress)
    task: asyncio.Task[TaskResult] = asyncio.create_task(backend.run_task(req))
    start = time.monotonic()
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=POLL_SECONDS)
            if task in done:
                break
            if should_cancel():
                await _stop(task)
                raise Cancelled()
            elapsed = time.monotonic() - start
            if elapsed > plan.timeout + _GRACE_SECONDS:
                await _stop(task)
                raise AgentError(who.agent_id, f"{who.label} 超过 {int(plan.timeout)} 秒没干完，已停止", kind="timeout")
            on_status(last_step or (f"已生成 ~{written // 1024} KB…" if written else f"分析中… {int(elapsed)}s"))
        result = task.result()
    finally:
        if not task.done():
            await _stop(task)
        log.close()
    return Outcome(text=result.text, events=list(result.events or []), session_id=result.session_id,
                   cost_cny=result.cost_cny, cost_usd=result.cost_usd)


async def _stop(task: asyncio.Task) -> None:
    """取消并等它收完尾（适配器在取消里杀进程树 / 叫停 serve，要给它时间做完）。"""
    task.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=30)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    except Exception:  # noqa: BLE001 —— 取消途中的报错不重要：活已经不要了
        logger.debug("停止审计任务时它自己抛了错（已忽略）", exc_info=True)
