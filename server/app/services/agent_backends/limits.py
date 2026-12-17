"""撞到订阅额度上限之后怎么接着做（ADR-0074）。

分两半，方向只往下：

* **认出来**是适配器的事：那一家说额度用完了，就抛 ``AgentError(kind="limit", resets_at=…)``
  （:func:`limit_error` 统一措辞，:func:`looks_like_limit` 是各家共用的原文特征）。
* **怎么办**由上层登记进来（:func:`register`）：有别的账号就切过去、没有就告诉调用方几点重置。
  这一层不认识账号库，也不按「是哪一家」分叉。

调用方用 :func:`run_task` 代替 ``backend.run_task``：撞上限 → 切了账号就当场重跑；切不了照旧抛出，
由调用方决定要不要等到重置（任务台会排一个到点自动接着做的续跑，后台报告直接报错）。
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Optional

from .protocol import AgentError, TaskResult, report_progress
from . import steps

logger = logging.getLogger("ivyea.agent_backends.limits")

#: 一次活最多因为撞上限换几次账号（每个号都见底时别无限转圈）
MAX_SWITCHES = 3

#: 接着上一轮做的那句话（原生续聊时作为新一轮的用户消息）
CONTINUE_PROMPT = ("上一轮因为额度用完被打断了，现在已经换好可用的额度。"
                   "接着刚才没做完的继续做，已经做完的步骤不要重复。")
#: 不能原生续聊、要整段重跑时补在原话后面的说明
RERUN_NOTE = ("\n\n（上一次做到一半因为额度用完被打断了。工作目录里可能已经有上次做了一半的改动，"
              "先看一眼再接着做，别重复已经完成的部分。）")

#: 各家「额度用完了」的原文特征（Claude Code 2.1.347 / Codex 0.177 程序里核实过的措辞）
_LIMIT = re.compile(
    r"hit your (?:session |weekly |usage |org(?:anization)? )?limit"
    r"|usage[ _]limit(?:[ _]reached)?"
    r"|out of (?:extra )?usage"
    r"|limit reached.*resets?"
    r"|rate_limit_error.*(?:session|weekly)",
    re.I)


def looks_like_limit(text: str) -> bool:
    return bool(_LIMIT.search(text or ""))


def when(ts: Optional[float]) -> str:
    """重置时间给人看：「12-15 14:00」。"""
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else ""


def limit_error(agent_id: str, label: str, detail: str = "", resets_at: Optional[float] = None,
                what: str = "额度用完了") -> AgentError:
    """统一措辞的「撞上限」错误；同时记一笔「刚撞过」（:func:`recent_hit`，额度面板拿它和自己读到的窗口对照）。"""
    msg = f"{label} 的{what}" + (f"，{when(resets_at)} 重置" if resets_at else "")
    detail = (detail or "").strip()
    if detail:
        msg += f"（{detail[:200]}）"
    _note_hit(agent_id, what, resets_at)
    return AgentError(agent_id, msg, kind="limit", resets_at=resets_at)


# ── 刚撞过上限（给额度面板看）────────────────────────────────────────────────
# 有的限制命令行的额度接口读不到（Grok 免费档的短时限流：计费接口只报周额度 3%，跑起来却说用完了）。
# 面板只看接口会显示「有额度」，和任务台 / Bot 的报错对不上：这里记下最近一次真撞上的，面板照实标出来。

#: 没给重置时间的，标多久（之后不知道恢复没有，就不再挂着）
HIT_TTL = 15 * 60
_hits: dict[str, dict[str, Any]] = {}


def _note_hit(agent_id: str, what: str, resets_at: Optional[float]) -> None:
    _hits[agent_id] = {"at": time.time(), "what": what, "until": resets_at}


def recent_hit(agent_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """这家最近一次撞上限：``{at, what, until}``；已经过了重置时间（没给就 :data:`HIT_TTL`）返回 None。"""
    hit = _hits.get(agent_id)
    if not hit:
        return None
    now = time.time() if now is None else now
    end = hit["until"] or hit["at"] + HIT_TTL
    return dict(hit) if now < end else None


def clear_hit(agent_id: str) -> None:
    """这家刚刚成功跑完一次：之前记的「撞过」作废。"""
    _hits.pop(agent_id, None)


@dataclass(frozen=True)
class Recovery:
    #: switched（已换到别的账号，马上重跑）| wait（没得换，until 时重置）| none（什么也做不了）
    action: str
    #: 给用户看的一句话
    note: str = ""
    until: Optional[float] = None


Recoverer = Callable[[str, Optional[float]], Awaitable[Recovery]]
_recoverer: Optional[Recoverer] = None


def register(fn: Optional[Recoverer]) -> None:
    """上层（账号库）把恢复策略登记进来；传 None 撤掉。"""
    global _recoverer
    _recoverer = fn


async def recover(agent_id: str, resets_at: Optional[float] = None) -> Recovery:
    if _recoverer is None:
        return Recovery("wait" if resets_at and resets_at > time.time() else "none", until=resets_at)
    try:
        return await _recoverer(agent_id, resets_at)
    except Exception:  # noqa: BLE001 —— 恢复策略出错不能盖掉原来那个「额度用完了」
        logger.exception("撞上限后的恢复出错（%s）", agent_id)
        return Recovery("none")


async def run_task(backend: Any, req: Any) -> TaskResult:
    """``backend.run_task(req)``，撞上限时切账号重跑（最多 :data:`MAX_SWITCHES` 次）。切不了照旧抛。"""
    for attempt in range(MAX_SWITCHES + 1):
        try:
            result = await backend.run_task(req)
            clear_hit(getattr(backend, "id", ""))
            return result
        except AgentError as exc:
            if exc.kind != "limit" or attempt == MAX_SWITCHES:
                raise
            rec = await recover(exc.agent, exc.resets_at)
            if rec.action != "switched":
                if rec.until and not exc.resets_at:
                    exc.resets_at = rec.until
                raise
            report_progress(req.on_progress, "step", rec.note or "额度用完了，已换账号接着做…")
            report_progress(req.on_progress, "tool", steps.account_step(rec.note or "额度用完了，已换账号接着做"))
            if req.write and RERUN_NOTE not in req.prompt:
                req = replace(req, prompt=req.prompt + RERUN_NOTE)
    raise AssertionError("unreachable")
