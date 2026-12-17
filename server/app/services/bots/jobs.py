"""Bot 的定时类活登记进 ops 的统一调度（``services.schedules``，ADR-0084）。

以前 Bot 定时触发器自己有一个 30 秒的 cron 循环：和「自动化」两套调度、两份运行历史，预算闸只管自动化那一半，
用户要在两个地方找「到点会自己跑的东西」。现在三种 Bot 定时活都是 ``scheduled_tasks`` 里的一行：

* ``bot.trigger:<触发器 id>``  定时触发器：到点按它的目标建工作单（上一次的还没做完就跳过，不叠单）；
* ``bot.patrol:<人>``           巡视：只读看一圈，写建议进收件箱（:mod:`patrol`）；
* ``bot.source:<来源 id>``      任务来源轮询：GitHub issue / 飞书多维表格里新的条目建成工作单（:mod:`sources`）。

到点由 schedules 的同一个循环分派（同一个预算闸、同一份运行历史，「自动化 → 自己写的」里看得到、能停能立即跑）。
时间和开关以 scheduled_tasks 那一行为准；业务记录（触发器 / 巡视设置 / 来源）只存「做什么」。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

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


# ── 到点执行 ─────────────────────────────────────────────────────────────────

async def _run_trigger(task: dict[str, Any], progress: Callable[[str], None]) -> dict[str, Any]:
    from app.services.bots import store, triggers

    t = triggers.get(key_of(task))
    if t is None:
        return {"status": "error", "headline": "这个触发器已经删了"}
    prev = store.load(t.get("last_mission") or "") if t.get("last_mission") else None
    if prev and prev["status"] in ("planning", "running", "needs_you", "reporting"):
        triggers.mark(t["id"], last_error="上一次的工作单还没做完，这次跳过")
        return {"status": "skipped", "headline": f"上一次的工作单「{prev['title']}」还没做完，这次跳过"}
    progress("建工作单")
    m = await triggers.fire(t)
    from app.services.auto_reports import model as rpt
    head = f"建了工作单「{m['title']}」"
    return {"status": "done", "headline": head, "report": rpt.report(
        "act", head, items=[rpt.item(m["id"], m["title"], why="定时触发建的工作单",
                                     actions=[rpt.link("打开工作单", f"/bots/{m['id']}")])])}


async def _run_patrol(task: dict[str, Any], progress: Callable[[str], None]) -> dict[str, Any]:
    from app.services.bots import patrol
    return await patrol.run_scheduled(key_of(task), progress)


async def _run_source(task: dict[str, Any], progress: Callable[[str], None]) -> dict[str, Any]:
    from app.services.bots import sources
    return await sources.poll_scheduled(key_of(task), progress)


def register() -> None:
    """进程启动时调一次（测试里也调）：把三种前缀登记进 schedules。"""
    from app.services import schedules
    schedules.register_target(TRIGGER, _run_trigger, lambda t: "/bots?tab=auto")
    schedules.register_target(PATROL, _run_patrol, lambda t: "/bots?tab=patrol")
    schedules.register_target(SOURCE, _run_source, lambda t: "/bots?tab=sources")


def migrate() -> int:
    """老版本的定时触发器（自己存 cron、自己循环）→ 补上 scheduled_tasks 那一行。幂等。返回补了几条。"""
    from app.services.bots import triggers
    n = 0
    for t in triggers.all_triggers():
        if t["kind"] != "schedule" or row(TRIGGER, t["id"]):
            continue
        try:
            triggers.sync_schedule(t)
            n += 1
        except Exception:  # noqa: BLE001 —— 一条坏的不拦别的
            logger.warning("迁移定时触发器失败 %s", t["id"], exc_info=True)
    return n
