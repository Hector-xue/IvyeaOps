"""任务台撞上限、又没有别的账号可换时：记下这条会话，额度重置后自动接着做（ADR-0074）。

这里只管队列（落盘，ops 重启不丢）。到点后由 turns.resume_loop 在后台跑一轮「接着做」，和有人在看时
一样落库 —— 用户回来打开这条会话就能看到。用户在到点前自己在这条会话里发了消息，就以他的为准，排队作废。
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger("ivyea.services.console_bridge.later")

#: 重置后多等一会儿再跑（重置时间是那一家估的，卡点跑常常还没恢复）
SLACK_S = 90
#: 太远的不排（周额度见底要等好几天，那时候这一轮早就没意义了）
MAX_WAIT_S = 26 * 3600
#: 续跑时带上的会话设置（审批档 / 计划模式 / 工作目录 / 系统提示）
MODE_KEYS = ("workspace", "approval", "plan_mode", "system", "model", "reasoning_effort", "skill", "use_tools", "inject_retrieval")


def _path() -> Path:
    return Path(settings.data_dir) / "console_external" / "_resume.json"


def _load() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: Dict[str, Dict[str, Any]]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def schedule(session_id: str, until: float, principal: str, mode: Dict[str, Any]) -> Optional[float]:
    """排一个续跑；回实际几点跑（太远不排回 None）。"""
    at = float(until) + SLACK_S
    if at - time.time() > MAX_WAIT_S:
        return None
    data = _load()
    data[session_id] = {"at": at, "principal": principal,
                        "mode": {k: mode.get(k) for k in MODE_KEYS if mode.get(k) not in (None, "")}}
    _save(data)
    return at


def cancel(session_id: str) -> bool:
    data = _load()
    if data.pop(session_id, None) is None:
        return False
    _save(data)
    return True


def pending(session_id: str) -> Optional[float]:
    row = _load().get(session_id)
    return float(row["at"]) if row else None


def due(now: Optional[float] = None) -> List[tuple[str, Dict[str, Any]]]:
    """取出到点的（同时从队列里拿掉 —— 跑一次就够，再撞上限会重新排）。"""
    now = time.time() if now is None else now
    data = _load()
    out = [(sid, row) for sid, row in data.items() if float(row.get("at") or 0) <= now]
    if out:
        for sid, _ in out:
            data.pop(sid, None)
        _save(data)
    return out
