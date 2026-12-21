"""桌面任务的状态机（纯函数，可单测）。

    queued ──dispatch──▶ dispatched ──start──▶ running ──finish_ok──▶ done
       ▲                    │                  │  ▲ │
       │                    │       ask_confirm│  │ └─finish_fail──▶ failed
       │                    │                  ▼  │answered
       │                    │           waiting_confirm
       └──────resume────── suspended ◀──suspend──┘（锁屏 / 窗口最小化：挂起，不假装成功）

任何未结束的状态都能 cancel（→ cancelled）或 expire（→ expired，超时没人接 / 没动静）。
节点掉线重连时，dispatched 但还没 start 的任务用 requeue 放回队列（节点领了没跑就断了）。
"""
from __future__ import annotations

from typing import Dict, Tuple

FINAL = ("done", "failed", "cancelled", "expired")
ACTIVE = ("dispatched", "running", "waiting_confirm", "suspended")

_EDGES: Dict[Tuple[str, str], str] = {
    ("queued", "dispatch"): "dispatched",
    ("dispatched", "start"): "running",
    ("dispatched", "requeue"): "queued",
    ("running", "ask_confirm"): "waiting_confirm",
    ("waiting_confirm", "answered"): "running",
    ("running", "suspend"): "suspended",
    ("dispatched", "suspend"): "suspended",
    ("suspended", "resume"): "queued",
    ("running", "finish_ok"): "done",
    ("running", "finish_fail"): "failed",
    ("dispatched", "finish_fail"): "failed",          # 节点一拿到就判定做不了（类型不认、应用不在白名单）
    ("waiting_confirm", "finish_fail"): "failed",
    ("suspended", "finish_fail"): "failed",
}


class TransitionError(ValueError):
    pass


def step(status: str, event: str) -> str:
    """当前状态 + 事件 → 新状态；不合法的转换抛 TransitionError（调用方据此回 409）。"""
    if event == "cancel" and status not in FINAL:
        return "cancelled"
    if event == "expire" and status not in FINAL:
        return "expired"
    nxt = _EDGES.get((status, event))
    if not nxt:
        raise TransitionError(f"任务现在是「{status}」，不能 {event}")
    return nxt


def is_final(status: str) -> bool:
    return status in FINAL
