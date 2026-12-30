"""Display state shared by the two desktop launcher layouts."""
from __future__ import annotations

from dataclasses import dataclass

STARTING, RUNNING, STOPPING, ERROR = "启动中", "运行中", "停止中", "异常"


@dataclass(frozen=True)
class State:
    url: str
    version: str
    phase: str = STARTING
    uptime: str = "00:00:00"
    copy: str = ""


def elapsed(seconds):
    hours, rest = divmod(max(0, int(seconds)), 3600)
    return f"{hours:02}:{rest // 60:02}:{rest % 60:02}"
