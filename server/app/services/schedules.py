"""定时任务：到点让 Agent 自己跑一轮，把结果留在历史里。

设计上的三条硬规矩
------------------
1. **无人值守一律只读。** 任务跑起来时没人在屏幕前，所以永远 ``plan_mode=True`` +
   ``approval="none"``：Agent 可以巡检、分析、把要改的东西列清楚，但不会真的动
   线上数据。想落地就自己去看结果、去对应板块执行。这条不做成开关 —— 一个"自动
   批准写操作"的定时任务正是前几期花力气消灭的东西。
2. **按创建者的身份跑。** 后台没有请求上下文时 ``agent_context.current_principal()``
   会回落成管理员；照这么跑，普通用户建的定时任务会拿到管理员权限去调板块工具。
   所以执行前把 principal 上下文设成任务的所有者。
3. **不给"追跑"。** 服务停了两天再起来，不该把这两天欠的几十次一口气补跑完。
   next_run 落在过去时只跑一次，然后按当前时间重算。

自己实现 cron 解析是因为环境里没有 croniter，也不值得为这一个功能拉依赖。
只支持标准 5 段（分 时 日 月 周）和 ``* n a,b a-b */n`` 这几种写法 —— 够用，
且每一条都有测试钉着。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

from app.core.config import settings
from app.core.db_migrations import apply_migrations

logger = logging.getLogger("ivyea.services.schedules")

TICK_SECONDS = 30.0
MAX_RUNS_KEPT = 50          # 每个任务保留多少条历史

_BASELINE_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS scheduled_tasks (
        id         TEXT PRIMARY KEY NOT NULL,
        name       TEXT NOT NULL DEFAULT '',
        cron       TEXT NOT NULL DEFAULT '',
        prompt     TEXT NOT NULL DEFAULT '',
        skill      TEXT NOT NULL DEFAULT '',
        workspace  TEXT NOT NULL DEFAULT '',
        enabled    INTEGER NOT NULL DEFAULT 1,
        principal  TEXT NOT NULL DEFAULT '',
        role       TEXT NOT NULL DEFAULT 'user',
        created    REAL NOT NULL DEFAULT 0,
        updated    REAL NOT NULL DEFAULT 0,
        last_run   REAL NOT NULL DEFAULT 0,
        next_run   REAL NOT NULL DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_sched_due ON scheduled_tasks(enabled, next_run);",
    """
    CREATE TABLE IF NOT EXISTS scheduled_runs (
        id         TEXT PRIMARY KEY NOT NULL,
        task_id    TEXT NOT NULL,
        trigger    TEXT NOT NULL DEFAULT 'scheduled',
        status     TEXT NOT NULL DEFAULT 'running',
        started    REAL NOT NULL DEFAULT 0,
        finished   REAL NOT NULL DEFAULT 0,
        session_id TEXT NOT NULL DEFAULT '',
        output     TEXT NOT NULL DEFAULT '',
        error      TEXT NOT NULL DEFAULT ''
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_sched_runs ON scheduled_runs(task_id, started DESC);",
)

#: 结构化结论（JSON）与触发它的环节；老记录两列都是空串，照旧按正文显示
_MIGRATIONS: tuple = (
    lambda c: c.execute("ALTER TABLE scheduled_runs ADD COLUMN report TEXT NOT NULL DEFAULT ''"),
    # 不是「让 Agent 跑一段提示词」的定时活（Bot 的定时触发器、巡视、任务来源轮询……）：
    # ``<前缀>:<业务里的 id>``，到点交给登记了这个前缀的执行函数（见 register_target）。空 = 原来的提示词任务。
    lambda c: c.execute("ALTER TABLE scheduled_tasks ADD COLUMN target TEXT NOT NULL DEFAULT ''"),
)


def _db_path() -> Path:
    return settings.data_dir / "schedules.sqlite3"


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _conn() as conn:
        for ddl in _BASELINE_SCHEMA:
            conn.execute(ddl)
        apply_migrations(conn, _MIGRATIONS)


# ── cron ────────────────────────────────────────────────────────────────────

class CronError(ValueError):
    pass


_FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))   # 分 时 日 月 周(0=周日)
_FIELD_NAMES = ("分钟", "小时", "日", "月", "星期")


def _parse_field(spec: str, low: int, high: int, label: str) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise CronError(f"{label}字段为空")
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            if not raw_step.isdigit() or int(raw_step) < 1:
                raise CronError(f"{label}的步长必须是正整数")
            step = int(raw_step)
            part = part or "*"
        if part == "*":
            start, end = low, high
        elif "-" in part.lstrip("-"):
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit()):
                raise CronError(f"{label}区间只能是数字")
            start, end = int(a), int(b)
        elif part.isdigit():
            start = end = int(part)
        else:
            raise CronError(f"{label}字段无法识别：{part!r}")
        if start < low or end > high or start > end:
            raise CronError(f"{label}超出范围（{low}-{high}）")
        out.update(range(start, end + 1, step))
    if not out:
        raise CronError(f"{label}字段没有匹配到任何值")
    return out


def parse_cron(expr: str) -> list[set[int]]:
    """解析 5 段 cron，返回每段允许的取值集合。非法表达式抛 CronError。"""
    fields = str(expr or "").split()
    if len(fields) != 5:
        raise CronError("需要 5 段：分 时 日 月 星期（例：0 9 * * 1 表示每周一 9:00）")
    return [
        _parse_field(f, low, high, name)
        for f, (low, high), name in zip(fields, _FIELD_RANGES, _FIELD_NAMES)
    ]


def next_fire(expr: str, after: float | None = None) -> float:
    """算出 ``after`` 之后的下一个触发时刻（本地时区 epoch 秒）。

    从下一分钟开始逐分钟试，最多往前找 366 天 —— 够覆盖"每年某天"这种，
    也保证不会因为写了个永远不成立的表达式（如 2 月 30 日）而死循环。
    """
    minute, hour, dom, month, dow = parse_cron(expr)
    fields = str(expr).split()
    # cron 的老规矩：日和星期**都不是 `*` 时取"或"**（`0 0 1 * 1` = 每月 1 号 **或**
    # 每周一）；只有一个是 `*` 时按另一个走。这条反直觉但它是标准，别自作主张改。
    dom_star, dow_star = fields[2].strip() == "*", fields[4].strip() == "*"

    start = datetime.fromtimestamp(after if after is not None else time.time())
    # 对齐到下一整分钟，避免同一分钟内被重复触发
    cur = (start + timedelta(minutes=1)).replace(second=0, microsecond=0)
    limit = cur + timedelta(days=366)
    while cur <= limit:
        if cur.minute in minute and cur.hour in hour and cur.month in month:
            day_ok = cur.day in dom
            # Python 里周一=0、周日=6；cron 里周日=0
            week_ok = ((cur.weekday() + 1) % 7) in dow
            if dom_star and dow_star:
                day_match = True
            elif dom_star:
                day_match = week_ok
            elif dow_star:
                day_match = day_ok
            else:
                day_match = day_ok or week_ok
            if day_match:
                return cur.timestamp()
        cur += timedelta(minutes=1)
    raise CronError("这个表达式在一年内没有触发时刻，请检查日期组合")


def describe_cron(expr: str) -> str:
    """给人看的一句话说明。解析不了就原样回显，不编。"""
    try:
        nxt = next_fire(expr)
    except CronError:
        return expr
    return datetime.fromtimestamp(nxt).strftime("下次 %Y-%m-%d %H:%M")


# ── 任务 CRUD ───────────────────────────────────────────────────────────────

def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["enabled"] = bool(d.get("enabled"))
    return d


def list_tasks(principal: str, is_admin: bool) -> list[dict[str, Any]]:
    sql = "SELECT * FROM scheduled_tasks"
    args: list[Any] = []
    if not is_admin:
        sql += " WHERE principal = ?"
        args.append(principal or "")
    with _conn() as conn:
        return [_row(r) for r in conn.execute(sql + " ORDER BY created DESC", args).fetchall()]


def get_task(task_id: str) -> dict[str, Any] | None:
    with _conn() as conn:
        r = conn.execute("SELECT * FROM scheduled_tasks WHERE id = ?", (task_id,)).fetchone()
    return _row(r) if r else None


def create_task(*, name: str, cron: str, prompt: str, principal: str, role: str,
                skill: str = "", workspace: str = "", enabled: bool = True, target: str = "") -> dict[str, Any]:
    name = (name or "").strip()[:120]
    prompt = (prompt or "").strip()
    if not name:
        raise ValueError("任务名不能为空")
    if not prompt:
        raise ValueError("要让 Agent 做什么不能为空")
    next_run = next_fire(cron) if enabled else 0.0       # cron 非法会在这里抛
    now = time.time()
    task_id = uuid.uuid4().hex[:12]
    with _conn() as conn:
        conn.execute(
            "INSERT INTO scheduled_tasks (id, name, cron, prompt, skill, workspace, enabled,"
            " principal, role, created, updated, last_run, next_run, target)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
            (task_id, name, cron.strip(), prompt, skill.strip(), workspace.strip(),
             1 if enabled else 0, principal or "", role or "user", now, now, next_run, target.strip()),
        )
    return get_task(task_id) or {}


def update_task(task_id: str, **fields: Any) -> dict[str, Any] | None:
    task = get_task(task_id)
    if not task:
        return None
    merged = {**task, **{k: v for k, v in fields.items() if v is not None}}
    cron = str(merged.get("cron") or "")
    enabled = bool(merged.get("enabled"))
    # 改了 cron 或重新启用都要重算下次触发；停用则清零，免得留个过期时间误导人。
    next_run = next_fire(cron) if enabled else 0.0
    with _conn() as conn:
        conn.execute(
            "UPDATE scheduled_tasks SET name=?, cron=?, prompt=?, skill=?, workspace=?,"
            " enabled=?, updated=?, next_run=? WHERE id=?",
            (str(merged.get("name") or "")[:120], cron.strip(), str(merged.get("prompt") or ""),
             str(merged.get("skill") or ""), str(merged.get("workspace") or ""),
             1 if enabled else 0, time.time(), next_run, task_id),
        )
    return get_task(task_id)


def delete_task(task_id: str) -> bool:
    with _conn() as conn:
        cur = conn.execute("DELETE FROM scheduled_tasks WHERE id = ?", (task_id,))
        conn.execute("DELETE FROM scheduled_runs WHERE task_id = ?", (task_id,))
        return bool(cur.rowcount)


# ── 别的业务登记进来的定时活（target）──────────────────────────────────────────
#
# 以前 Bot 的定时触发器有自己的一套 cron 循环：两个调度器、两份历史、预算闸只管这边一半。
# 现在一律是 scheduled_tasks 里的一行，到点由同一个循环按 target 前缀分派。**这里不认识任何业务**：
# 业务包启动时 register_target(前缀, 执行函数, 链接函数)。

#: 执行函数：``async fn(task, progress) -> {status: done|error|skipped, headline, report?, link?}``
TargetRunner = Callable[[dict[str, Any], Callable[[str], None]], Awaitable[dict[str, Any]]]
_TARGETS: dict[str, tuple[TargetRunner, Callable[[dict[str, Any]], str]]] = {}


def register_target(prefix: str, runner: TargetRunner, link: Callable[[dict[str, Any]], str] = lambda t: "") -> None:
    _TARGETS[prefix] = (runner, link)


def _target_of(task: dict[str, Any]) -> tuple[TargetRunner, Callable[[dict[str, Any]], str]] | None:
    target = str(task.get("target") or "")
    return _TARGETS.get(target.split(":", 1)[0]) if target else None


def target_link(task: dict[str, Any]) -> str:
    """这条定时活在业务里的页面（自动化页「自己写的」那一行点过去）。不是 target 任务返回空串。"""
    hit = _target_of(task)
    if not hit:
        return ""
    try:
        return hit[1](task) or ""
    except Exception:  # noqa: BLE001 —— 链接算不出来不影响列表
        return ""


def find_by_target(target: str) -> dict[str, Any] | None:
    with _conn() as conn:
        r = conn.execute("SELECT * FROM scheduled_tasks WHERE target = ? ORDER BY created LIMIT 1", (target,)).fetchone()
    return _row(r) if r else None


def upsert_target_task(target: str, *, name: str, cron: str, desc: str, principal: str, role: str,
                       enabled: bool) -> dict[str, Any]:
    """业务里那条定时活对应的一行：有就改（名字 / 时间 / 开关），没有就建。cron 不对抛 CronError。"""
    cur = find_by_target(target)
    if cur is None:
        return create_task(name=name or target, cron=cron, prompt=desc or name or target, principal=principal,
                           role=role, enabled=enabled, target=target)
    return update_task(cur["id"], name=name or cur["name"], cron=cron, prompt=desc or cur["prompt"], enabled=enabled) or cur


def delete_target_task(target: str) -> bool:
    cur = find_by_target(target)
    return delete_task(cur["id"]) if cur else False


def run_target(task: dict[str, Any], trigger: str) -> dict[str, Any]:
    """跑一条 target 定时活（阻塞，在工作线程里调）：执行函数回到主循环上跑，结果记进运行历史。"""
    hit = _target_of(task)
    slot = _enter(task["id"])
    run_id = ""
    try:
        run_id = slot["run_id"] = _start_run(task["id"], trigger)
        if hit is None:
            raise RuntimeError("这条定时活的业务没登记（服务刚更新、或者那个功能被拿掉了）")

        def progress(text: str) -> None:
            slot["progress"] = str(text)[:80]
        res = _on_main_loop(hit[0](task, progress), slot) or {}
        status = str(res.get("status") or "done")
        status = status if status in ("done", "error", "skipped") else "done"
        head = str(res.get("headline") or "")
        _finish_run(run_id, task["id"], status=status, output=head, error=head if status == "error" else "",
                    report=res.get("report") if isinstance(res.get("report"), dict) else None)
    except AlreadyRunning:
        raise
    except BaseException as exc:  # noqa: BLE001 —— 含取消：怎么死的都要留下一条
        stopped = slot["stopped"] or type(exc).__name__ == "CancelledError"
        if run_id:
            _finish_run(run_id, task["id"], status="stopped" if stopped else "error",
                        error="你停掉了这次运行" if stopped else f"{type(exc).__name__}: {exc}"[:500])
        if not stopped:
            logger.warning("定时活 %s 跑失败", task.get("target"), exc_info=True)
    finally:
        _leave(task["id"])
        with _conn() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_run = ? WHERE id = ?", (time.time(), task["id"]))
    return get_run(run_id) or {"id": run_id, "status": "error"}


# ── 运行历史 ────────────────────────────────────────────────────────────────

def list_runs(task_id: str, limit: int = 20) -> list[dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_runs WHERE task_id = ? ORDER BY started DESC LIMIT ?",
            (task_id, max(1, min(int(limit), 100))),
        ).fetchall()
    return [_with_report(dict(r)) for r in rows]


def recover_interrupted() -> int:
    """启动时把上次没跑完的标成失败。不然它们永远显示「在跑」，连「立即跑」都点不了。"""
    with _conn() as conn:
        cur = conn.execute("UPDATE scheduled_runs SET status='error', finished=?, error=? WHERE status='running'",
                           (time.time(), "服务重启，这次没跑完。再跑一次即可。"))
        return int(cur.rowcount)


def get_run(run_id: str) -> dict[str, Any] | None:
    with _conn() as conn:
        r = conn.execute("SELECT * FROM scheduled_runs WHERE id = ?", (run_id,)).fetchone()
    return _with_report(dict(r)) if r else None


def _with_report(r: dict[str, Any]) -> dict[str, Any]:
    try:
        r["report"] = json.loads(r["report"]) if r.get("report") else None
    except ValueError:
        r["report"] = None
    return r


def last_report(task_id: str) -> dict[str, Any] | None:
    """最近一次**有效**结论（取数失败那次不算）—— 和它比才知道什么是新的。"""
    with _conn() as conn:
        rows = conn.execute("SELECT report FROM scheduled_runs WHERE task_id=? AND status='done' AND report!='' "
                            "ORDER BY started DESC LIMIT 10", (task_id,)).fetchall()
    for r in rows:
        rep = _with_report({"report": r["report"]})["report"]
        if rep and rep.get("verdict") in ("act", "ok"):
            return rep
    return None


def save_report(run_id: str, report: dict[str, Any]) -> None:
    with _conn() as conn:
        conn.execute("UPDATE scheduled_runs SET report=? WHERE id=?", (json.dumps(report, ensure_ascii=False), run_id))


# ── 正在跑的 ────────────────────────────────────────────────────────────────

_live_lock = threading.Lock()
#: task_id → {run_id, progress, started, cancel}
_live: dict[str, dict[str, Any]] = {}
_main_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    """引擎要回到主循环上跑：领星那边的异步锁、限流都绑在主循环上，另开一个循环会直接报错。"""
    global _main_loop
    _main_loop = loop


def live(task_id: str) -> dict[str, Any] | None:
    with _live_lock:
        v = _live.get(task_id)
        return {k: v[k] for k in ("run_id", "progress", "started")} if v else None


def stop(task_id: str) -> bool:
    """停掉正在跑的。引擎直接取消；Agent 任务通知它停。"""
    with _live_lock:
        v = _live.get(task_id)
        if not v:
            return False
        v["stopped"] = True
        fut, sid = v.get("future"), v.get("session_id")
    if fut is not None:
        fut.cancel()
    elif sid:
        from app.services import ivyea_agent_service as svc
        try:
            svc.chat_cancel({"session_id": sid})
        except Exception:  # noqa: BLE001
            logger.warning("停止定时任务失败", exc_info=True)
            return False
    return True


class AlreadyRunning(RuntimeError):
    pass


def _enter(task_id: str) -> dict[str, Any]:
    with _live_lock:
        if task_id in _live:
            raise AlreadyRunning("正在跑，等这次跑完")
        _live[task_id] = v = {"run_id": "", "progress": "准备中", "started": time.time(), "future": None, "stopped": False}
        return v


def _leave(task_id: str) -> None:
    with _live_lock:
        _live.pop(task_id, None)


def _on_main_loop(coro: Any, slot: dict[str, Any]) -> Any:
    if _main_loop is None or not _main_loop.is_running():
        return asyncio.run(coro)
    fut = asyncio.run_coroutine_threadsafe(coro, _main_loop)
    with _live_lock:
        slot["future"] = fut
    return fut.result()


def _task_name(task_id: str) -> str:
    """跑完通知里要写任务名；automation_steps 不回查任务表，由这里查好交过去。"""
    try:
        return str((get_task(task_id) or {}).get("name") or "")
    except Exception:  # noqa: BLE001 —— 查不到名字不能耽误记账，通知里写「定时任务」
        return ""


def run_engine(task_id: str, step_id: str, trigger: str, *, engine: Any = None) -> dict[str, Any]:
    """跑一个环节的引擎（阻塞），结论存进运行历史。在工作线程里调。"""
    from app.services import auto_reports
    from app.services import automation_steps as automation
    slot = _enter(task_id)
    run_id = ""
    try:
        run_id = slot["run_id"] = _start_run(task_id, trigger)

        def progress(text: str) -> None:
            slot["progress"] = text[:80]
        ctx = auto_reports.Ctx(prev=last_report(task_id), params=automation.params_of(step_id), progress=progress)
        muted = automation.muted_of(step_id)
        rep = _on_main_loop(engine(ctx, muted) if engine else auto_reports.run(step_id, ctx, muted), slot)
        failed = rep["verdict"] == "error"
        _finish_run(run_id, task_id, status="error" if failed else "done", output=rep["headline"],
                    error=rep["headline"] if failed else "", report=rep)
        automation.after_report(step_id, _task_name(task_id), rep, trigger)
    except AlreadyRunning:
        raise
    except BaseException as exc:  # noqa: BLE001 —— 含取消：怎么死的都要留下一条
        stopped = slot["stopped"] or type(exc).__name__ == "CancelledError"
        if run_id:
            _finish_run(run_id, task_id, status="stopped" if stopped else "error",
                        error="你停掉了这次运行" if stopped else f"{type(exc).__name__}: {exc}"[:500])
        if not stopped:
            logger.warning("环节 %s 跑失败", step_id, exc_info=True)
            automation.after_failure(step_id, _task_name(task_id), str(exc), trigger)
    finally:
        _leave(task_id)
    return get_run(run_id) or {"id": run_id, "status": "error"}


def _start_run(task_id: str, trigger: str) -> str:
    run_id = uuid.uuid4().hex[:12]
    with _conn() as conn:
        conn.execute(
            "INSERT INTO scheduled_runs (id, task_id, trigger, status, started) VALUES (?,?,?,?,?)",
            (run_id, task_id, trigger, "running", time.time()),
        )
    return run_id


def _finish_run(run_id: str, task_id: str, *, status: str, output: str = "",
                error: str = "", session_id: str = "", report: dict[str, Any] | None = None) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE scheduled_runs SET status=?, finished=?, output=?, error=?, session_id=?, report=?"
            " WHERE id=?",
            (status, time.time(), output[:60000], error[:2000], session_id,
             json.dumps(report, ensure_ascii=False) if report else "", run_id),
        )
        # 只留最近 N 条，别让历史无限长
        conn.execute(
            "DELETE FROM scheduled_runs WHERE task_id = ? AND id NOT IN "
            "(SELECT id FROM scheduled_runs WHERE task_id = ? ORDER BY started DESC LIMIT ?)",
            (task_id, task_id, MAX_RUNS_KEPT),
        )


# ── 执行 ────────────────────────────────────────────────────────────────────

def _task_principal(task: dict[str, Any]) -> dict[str, Any]:
    """任务所有者的**当前**身份。权限每次现查：建任务之后被收回的板块，到点不许再用。"""
    email = str(task.get("principal") or "")
    if not email or email == settings.admin_user:
        from app.core.security import ADMIN_ID
        role = task.get("role") or "user"
        return {"id": ADMIN_ID if role == "admin" else "", "email": email, "role": role, "permissions": []}
    from app.core import users as users_service
    try:
        row = next((u for u in users_service.list_users() if u.get("email") == email), None)
    except Exception:  # noqa: BLE001 —— 用户库读不到就按没有任何权限处理
        logger.warning("读用户失败，按无权限执行定时任务", exc_info=True)
        row = None
    if not row or row.get("status") != "active":
        return {"id": "", "email": email, "role": "user", "permissions": []}
    return {"id": row["id"], "email": email, "role": row.get("role", "user"),
            "permissions": row.get("permissions") or []}


def _agent_turn(svc: Any, payload: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    """跑一轮 Agent，边跑边更新进度。走流式：只有流式的轮次停得掉，也能在任务台里接着看。"""
    out: dict[str, Any] = {"ok": False, "detail": "Agent 没有给出回答"}
    event, data = "", ""

    def lines() -> Iterator[str]:
        buf = b""                         # 流是一坨一坨的字节，行可能被切在中间
        for chunk in svc.chat_stream(payload):
            buf += chunk
            while b"\n" in buf:
                one, buf = buf.split(b"\n", 1)
                yield one.decode("utf-8", "replace").rstrip("\r")
        yield ""
    for line in lines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()
        elif not line and data:
            try:
                d = json.loads(data)
            except ValueError:
                d = {}
            if event == "start":
                with _live_lock:
                    slot["session_id"] = out["session_id"] = str(d.get("session_id") or "")
            elif event == "step" and d.get("status") == "running":
                slot["progress"] = str(d.get("title") or d.get("label") or d.get("name") or "Agent 在跑")[:80]
            elif event == "final":
                out.update(d, ok=True)
            elif event == "cancelled":
                slot["stopped"] = True
            elif event == "error":
                out.update(d, ok=False)
            event, data = "", ""
    return out


def run_task_now(task: dict[str, Any], trigger: str = "manual") -> dict[str, Any]:
    """跑一次任务（阻塞）。返回本次 run 记录。

    以任务所有者的身份执行：后台没有请求上下文时 ivyea_ops_tools 会把 principal
    回落成管理员，照那么跑，普通用户建的定时任务会拿到管理员权限去调板块工具。
    """
    from app.core.security import current_user
    from app.services import automation_steps as automation
    from app.services import ivyea_agent_service as svc

    # 别的业务登记的定时活（Bot 定时触发器 / 巡视 / 任务来源…）：交给它自己，权限它自己按所有者现查
    if task.get("target"):
        return run_target(task, trigger)

    # 模板任务走引擎（数据由代码算）。用户自己改过提示词的，原样交给 Agent。
    step_id = automation.engine_for(task)
    if step_id:
        token = current_user.set(_task_principal(task))
        try:
            return run_engine(task["id"], step_id, trigger)
        finally:
            current_user.reset(token)
            with _conn() as conn:
                conn.execute("UPDATE scheduled_tasks SET last_run = ? WHERE id = ?", (time.time(), task["id"]))

    slot = _enter(task["id"])
    slot["progress"] = "Agent 在跑"
    run_id = slot["run_id"] = _start_run(task["id"], trigger)
    who = _task_principal(task)
    token = current_user.set(who)
    try:
        payload: dict[str, Any] = {
            "message": task["prompt"] + automation.TASK_FORMAT,
            # 无人值守：只读 + 不开远程审批。这两个是这条路的安全底线，不做成配置。
            "plan_mode": True,
            "approval": "none",
            "persist": True,
            "inject_retrieval": True,
            "auto_skill": not (task.get("skill") or ""),
            "ops_context": {"board": "schedules", "task": task.get("name") or ""},
        }
        if task.get("skill"):
            payload["skill"] = task["skill"]
        # 同样要把工作区**名字**换算成目录 —— 直接把名字当路径发下去，
        # agent 的文件工具会落到一个不存在的目录上。
        if task.get("workspace"):
            from app.services import console_sessions
            ws_dir = console_sessions.workspace_path(task["workspace"], task.get("principal") or "")
            if ws_dir:
                payload["workspace"] = ws_dir

        # 定时任务往往在半夜/清晨触发，那时 agent daemon 未必还活着。先确保它起来
        # （和任务台的 /chat/stream 一样走 ensure_available），否则到点只会留下一条
        # "Connection refused"，而不是应该跑出来的结果。
        status = svc.ensure_available()
        if not status.get("available"):
            _finish_run(run_id, task["id"], status="error",
                        error=f"IvyeaAgent 不可用：{status.get('error') or '服务未连接'}")
            return (list_runs(task["id"], limit=1) or [{"id": run_id, "status": "error"}])[0]

        # 工具桥：令牌档位写死 scheduled —— 只能读和出报告，改数据的一律由 ops 拦下。
        # 没有它的话，定时任务一个板块工具都用不上，"每天早上看看哪个店有问题"只能干想。
        from app.services import ivyea_ops_tools
        if svc.is_loopback():
            payload["ops_bridge"] = {
                "base_url": f"http://127.0.0.1:{settings.port}/api/ivyea-agent-bridge",
                "token": ivyea_ops_tools.issue_bridge_token("scheduled", who),
                "version": 2,
            }

        res = _agent_turn(svc, payload, slot)
        if slot["stopped"]:
            _finish_run(run_id, task["id"], status="stopped", error="你停掉了这次运行",
                        session_id=str(res.get("session_id") or ""))
        elif not res.get("ok"):
            detail = str(res.get("hint") and f"{res.get('error_label')}：{res['hint']}" or res.get("detail") or res.get("error") or "执行失败")
            _finish_run(run_id, task["id"], status="error", error=detail)
            automation.after_failure("", task.get("name") or "", detail, trigger)
        else:
            text, rep = automation.task_report(str(res.get("text") or ""), last_report(task["id"]))
            _finish_run(run_id, task["id"], status="done", output=text,
                        session_id=str(res.get("session_id") or ""), report=rep)
            automation.after_report("", task.get("name") or "", rep, trigger)
    except Exception as exc:  # noqa: BLE001 — 一个任务失败不该影响调度器和别的任务
        _finish_run(run_id, task["id"], status="error", error=str(exc))
        automation.after_failure("", task.get("name") or "", str(exc), trigger)
    finally:
        _leave(task["id"])
        current_user.reset(token)
        with _conn() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_run = ? WHERE id = ?",
                         (time.time(), task["id"]))
    runs = list_runs(task["id"], limit=1)
    return runs[0] if runs else {"id": run_id, "status": "unknown"}


def due_tasks(now: float | None = None) -> list[dict[str, Any]]:
    now = now if now is not None else time.time()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_tasks WHERE enabled = 1 AND next_run > 0 AND next_run <= ?",
            (now,),
        ).fetchall()
    return [_row(r) for r in rows]


def reschedule(task_id: str, cron: str) -> float:
    """按**当前时间**重算下次触发。

    刻意不从上一次应触发的时刻往后推：服务停了两天再起来，那样会把欠下的几十次
    一口气补跑完。宁可少跑一次，也不要突然打出一串任务。
    """
    try:
        nxt = next_fire(cron)
    except CronError:
        nxt = 0.0        # 表达式坏了就别再排了，等用户来修
    with _conn() as conn:
        conn.execute("UPDATE scheduled_tasks SET next_run = ? WHERE id = ?", (nxt, task_id))
    return nxt


_LAST_BACKUP_DAY = ""


async def _daily_backup_tick() -> None:
    """每天自动备份一次（本地保留 7 份）。

    走任务账本而不是直接在这儿开个协程：进程被重启打断时，账本里会留下一条
    orphaned 记录，用户能看到"昨天那次备份没跑完"，而不是什么痕迹都没有。

    刻意**不带口令** —— 自动备份没法向用户要口令，所以包里不含主密钥；它保的是
    "数据还在"，换机器完整还原仍然要手动做一次带口令的备份。这个取舍写在
    core/backup 的说明里，UI 上也会以 warning 的形式显示出来。
    """
    global _LAST_BACKUP_DAY
    today = datetime.now().strftime("%Y-%m-%d")
    if today == _LAST_BACKUP_DAY or datetime.now().hour != 3:
        return
    _LAST_BACKUP_DAY = today

    from app.core import backup, jobs

    job_id = jobs.create("backup.daily", {"date": today}, retriable=False)

    def _work(jid: str):
        jobs.progress(jid, 10, "正在快照数据库")
        path = backup.create()
        jobs.progress(jid, 90, "清理旧备份")
        pruned = backup.prune(keep=7)
        return {"path": str(path), "bytes": path.stat().st_size, "pruned": pruned}

    await jobs.run(job_id, lambda jid: asyncio.to_thread(_work, jid))


def _budget_paused() -> bool:
    """预算判断绝不能带走调度循环 —— 读不到就当没超。"""
    try:
        from app.services import budget
        return budget.auto_tasks_paused()
    except Exception as exc:  # noqa: BLE001
        logger.warning("预算检查失败，按未超处理：%s", exc)
        return False


def _skip_run(task_id: str, reason: str) -> None:
    """把"这次被跳过"记进任务历史。**不能静默跳过** —— 用户看到定时任务
    该跑没跑，第一反应是"坏了"，得让他在历史里直接看到原因。"""
    try:
        run_id = _start_run(task_id, "scheduled")
        _finish_run(run_id, task_id, status="skipped", output=reason)
    except Exception as exc:  # noqa: BLE001
        logger.warning("记录跳过失败：%s", exc)


_target_bg: set[asyncio.Task] = set()


def _spawn_target(task: dict[str, Any]) -> None:
    async def go() -> None:
        try:
            await asyncio.to_thread(run_task_now, task, "scheduled")
        except AlreadyRunning:
            logger.info("定时活还在跑，跳过这次：%s", task["name"])
        except Exception:  # noqa: BLE001
            logger.warning("定时活出错：%s", task["name"], exc_info=True)
    t = asyncio.ensure_future(go())
    _target_bg.add(t)
    t.add_done_callback(_target_bg.discard)


async def scheduler_loop() -> None:
    """每 30 秒看一眼有没有到点的任务。单个任务失败只记进它自己的历史。"""
    bind_loop(asyncio.get_running_loop())
    while True:
        try:
            await _daily_backup_tick()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — 备份失败不能带走整个调度循环
            logger.warning("daily backup skipped: %s", e)
        try:
            # 花超预算就不放定时任务出去。**只挡自动的**：用户手点的照跑不误 ——
            # 他明确要的东西，不该被一个本地估算数按住。挡的是"没人盯着也会
            # 自己跑"的那些，那才是账单失控的来源。
            paused = _budget_paused()
            for task in due_tasks():
                # 先把下次时间排掉再执行：任务本身可能跑好几分钟，
                # 期间不该因为 next_run 还停在过去而被重复捞起来。
                reschedule(task["id"], task["cron"])
                if paused:
                    # **照常排下一次**，只是这一次不跑 —— 预算是按月重置的，
                    # 把调度停死会让下个月也起不来。
                    logger.warning("本月 AI 花费已超预算，跳过定时任务：%s", task["name"])
                    _skip_run(task["id"], "本月 AI 花费已超预算，自动任务已暂停（手动执行不受影响）")
                    continue
                logger.info("scheduled task firing: %s", task["name"])
                if task.get("target"):
                    # 业务登记的定时活各管各的并发（Bot 巡视要跑好几分钟）：放出去跑，别让后面到点的干等
                    _spawn_target(task)
                    continue
                try:
                    await asyncio.to_thread(run_task_now, task, "scheduled")
                except AlreadyRunning:
                    logger.info("任务还在跑，跳过这次：%s", task["name"])
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("scheduler error: %s", e)
        await asyncio.sleep(TICK_SECONDS)


def timezone_label() -> str:
    """调度用的时区，照实报。

    `next_fire` 走的是 `datetime.fromtimestamp()`（不带 tzinfo），也就是**服务器
    本地时区** —— 不是 UTC，也不是用户浏览器所在的时区。界面上必须写清楚，
    否则跨时区的人会按自己的钟去理解「每天 09:00」，然后发现报告在半夜到。
    """
    now = datetime.now().astimezone()
    offset = now.utcoffset() or timedelta(0)
    total = int(offset.total_seconds() // 60)
    sign = "+" if total >= 0 else "-"
    return f"{time.tzname[0]} (UTC{sign}{abs(total) // 60:02d}:{abs(total) % 60:02d})"
