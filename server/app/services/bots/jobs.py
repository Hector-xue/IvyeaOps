"""Bot 的定时类活登记进 ops 的统一调度（``services.schedules``，ADR-0084）。

以前 Bot 定时触发器自己有一个 30 秒的 cron 循环：和「自动化」两套调度、两份运行历史，预算闸只管自动化那一半，
用户要在两个地方找「到点会自己跑的东西」。现在三种 Bot 定时活都是 ``scheduled_tasks`` 里的一行：

* ``bot.trigger:<触发器 id>``  定时触发器：到点按它的目标建工作单（上一次的还没做完就跳过，不叠单）；
* ``bot.patrol:<人>``           巡视：只读看一圈，写建议进收件箱（:mod:`patrol`）；
* ``bot.source:<来源 id>``      任务来源轮询：GitHub issue / 飞书多维表格里新的条目建成工作单（:mod:`sources`）。

到点由 schedules 的同一个循环分派（同一个预算闸、同一份运行历史，「自动化 → 自己写的」里看得到、能停能立即跑）。
时间和开关以 scheduled_tasks 那一行为准；业务记录（触发器 / 巡视设置 / 来源）只存「做什么」。

这里只管「登记 / 查那一行」，不认识业务：到点干什么由各业务模块自己 :func:`register`（避免互相导入成环）。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ivyea.services.bots.jobs")

TRIGGER = "bot.trigger"
PATROL = "bot.patrol"
SOURCE = "bot.source"

_ready = False


def _schedules():
    from app.services import schedules
    global _ready
    if not _ready:
        schedules.init_db()
        _ready = True
    return schedules


def target(prefix: str, key: str) -> str:
    return f"{prefix}:{key}"


def key_of(task: dict[str, Any]) -> str:
    return str(task.get("target") or "").split(":", 1)[1] if ":" in str(task.get("target") or "") else ""


def upsert(prefix: str, key: str, *, name: str, cron: str, desc: str, owner: dict[str, Any], enabled: bool) -> dict[str, Any]:
    """登记 / 更新一条。cron 不对抛 ``schedules.CronError``。"""
    s = _schedules()
    who = str(owner.get("email") or owner.get("id") or "")
    return s.upsert_target_task(target(prefix, key), name=name, cron=cron, desc=desc, principal=who,
                                role=str(owner.get("role") or "user"), enabled=enabled)


def remove(prefix: str, key: str) -> None:
    _schedules().delete_target_task(target(prefix, key))


def row(prefix: str, key: str) -> dict[str, Any] | None:
    return _schedules().find_by_target(target(prefix, key))


def runs(prefix: str, key: str, limit: int = 10) -> list[dict[str, Any]]:
    r = row(prefix, key)
    return _schedules().list_runs(r["id"], limit) if r else []


def register(prefix: str, runner, link) -> None:
    """业务模块把自己的执行器登记进统一调度（triggers / patrol / sources 各自在 register() 里调）。"""
    from app.services import schedules
    schedules.register_target(prefix, runner, link)
