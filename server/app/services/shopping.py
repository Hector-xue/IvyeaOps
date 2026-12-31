"""Shopping monitoring service. One persistent, exclusive batch per installation."""
from __future__ import annotations

import asyncio
import json
import time

from app.core.errors import ServiceError
from app.services import shopping_storage as store
from app.services.shopping_board import board as board
from app.services.shopping_channel import CHANNELS, number
from app.services.shopping_storage import get_task as get_task, sample as sample

_workers = set()


async def check():
    with store.connect() as db:
        secret = store.key(db)
        if store.active(db):
            raise ServiceError(409, "正在逐次核对额度，请等待采集完成")
    result = await CHANNELS["alexa"].balance(secret)
    with store.connect(True) as db:
        if store.key(db) != secret or store.active(db):
            raise ServiceError(409, "配置或采集状态已变化，请重新查询")
        store.record_balance(db, result)
        # A previously interrupted request may have been billed. Never automatically
        # retry it. Release a hold only against a delayed, matching account receipt.
        pending = db.execute("SELECT * FROM samples WHERE held>0").fetchall()
        if len(pending) == 1:
            r = pending[0]
            raw = json.loads(r["raw"])
            cost = raw.get("pointCost") if isinstance(raw, dict) else None
            if (number(cost) and cost in (0, r["held"]) and r["before"]-cost == result.available):
                row = json.loads(r["body"])
                row["cost"] = cost
                db.execute("UPDATE samples SET held=0,cost=?,after=?,body=? WHERE id=?",
                           (cost, result.available, store.dumps(row), r["id"]))
                db.execute("UPDATE runs SET spent=spent+? WHERE id=?", (cost, r["run_id"]))
    return store.public_settings()


def _plan(db, task_id, version, retry_run_id, change_id):
    t = store.task_at(db, task_id)
    if t["archived"] or t["version"] != version:
        raise ServiceError(409, "任务已归档或版本变化，请刷新")
    if retry_run_id and change_id:
        raise ServiceError(400, "请分别执行复测与失败重试")
    if retry_run_id:
        r = db.execute("SELECT * FROM runs WHERE task_id=? AND id=?", (task_id, retry_run_id)).fetchone()
        if not r or r["status"] not in ("stopped", "failed", "done"):
            raise ServiceError(409, "原批次不存在或尚未结束")
        if db.execute("SELECT 1 FROM runs WHERE retry_run_id=? AND completed>0", (retry_run_id,)).fetchone():
            raise ServiceError(409, "已重试过该批次，请查看最新批次")
        questions = []
        for item in db.execute("SELECT body FROM samples WHERE run_id=? AND ok=0 ORDER BY created", (retry_run_id,)):
            data = json.loads(item["body"])
            questions.append({k: data[k] for k in ("mode", "kind", "prompt")})
        if not questions:
            raise ServiceError(400, "没有可重试的失败记录")
        return store.task_at(db, task_id, r["version"]), questions
    if change_id:
        c = db.execute("SELECT version FROM changes WHERE task_id=? AND id=?", (task_id, change_id)).fetchone()
        if not c:
            raise ServiceError(404, "未找到对应 Listing 版本")
        t = store.task_at(db, task_id, c[0])
    return t, t["questions"] * t["repeats"]


def _budget(db, points, balance=None):
    cfg = store.config(db)
    if db.execute("SELECT 1 FROM samples WHERE held>0").fetchone():
        raise ServiceError(409, "存在未核销采集，请先核对积分")
    if not store.key(db):
        raise ServiceError(400, "尚未配置 Pangolinfo")
    if store.used(db)+points > cfg["daily_limit"]:
        raise ServiceError(409, "预计消耗超出今日预算，请减少题数或采样次数")
    if balance is not None and balance.available < cfg["reserve"]+points:
        raise ServiceError(409, "余额不足，已停止采集并保留安全余量")


def start(task_id, version, request_id, retry_run_id="", change_id="", scheduled=None):
    with store.connect(True) as db:
        old = db.execute("SELECT * FROM runs WHERE request_id=?", (request_id,)).fetchone()
        if old:
            if old["task_id"] != task_id:
                raise ServiceError(409, "请求编号冲突")
            return dict(old)
        if store.active(db):
            raise ServiceError(409, "已有采集任务运行中")
        t, plan = _plan(db, task_id, version, retry_run_id, change_id)
        if scheduled is not None:
            if not scheduled or scheduled != t["next_run"] or scheduled > time.time():
                raise ServiceError(409, "定时任务状态变化")
            db.execute("UPDATE tasks SET next_run=? WHERE id=?", (store.next_due(t), task_id))
        error = ""
        try:
            _budget(db, len(plan)*CHANNELS[t["channel"]].unit_cost)
        except ServiceError as e:
            if scheduled is None:
                raise
            error = e.detail
        rid = store.uid()
        db.execute("""INSERT INTO runs(id,request_id,task_id,version,created,total,change_id,retry_run_id,status,error)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (rid, request_id, task_id, t["version"], time.time(), len(plan), change_id, retry_run_id,
                    "failed" if error else "running", error))
        run = dict(db.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone())
    if not error:
        worker = asyncio.create_task(_work(run, t, plan), name="shopping-"+rid)
        _workers.add(worker)
        worker.add_done_callback(_workers.discard)
    return run


def stop(run_id):
    with store.connect(True) as db:
        if not db.execute("UPDATE runs SET stop=1 WHERE id=? AND status='running'", (run_id,)).rowcount:
            raise ServiceError(409, "任务已结束")
        return store.active(db)


def _stopped(db, rid):
    row = store.active(db)
    return not row or row["id"] != rid or row["stop"]


async def _attempt(run, t, q, previous, remaining):
    channel = CHANNELS[t["channel"]]
    unit = channel.unit_cost
    rid = run["id"]
    with store.connect() as db:
        if _stopped(db, rid):
            return None
        secret = store.key(db)
    before = await channel.balance(secret)
    with store.connect(True) as db:
        if _stopped(db, rid):
            return None
        if previous is not None and before != previous:
            raise ServiceError(409, "账户余额或类型在两次采样间发生变化，已暂停")
        _budget(db, unit*remaining, before)
        store.record_balance(db, before)
        row = dict(q, id=store.uid(), channel=t["channel"], asin=t["asin"], brand=t["brand"], site=t["site"],
                   task_id=t["id"], version=t["version"], run_id=rid, created=time.time(), content="",
                   position=None, mention=False, cards=[], ok=False, cost=0, error="请求未完成，扣分待核")
        db.execute("""INSERT INTO samples VALUES(:id,:task_id,:version,:run_id,:created,0,:unit,0,:balance,
                   NULL,:body,'{}')""", dict(row, balance=before.available, body=store.dumps(row), unit=unit))
    raw = {}
    try:
        raw = await channel.ask(secret, t, q, row["id"])
        row.update(channel.parse(raw, t, q))
    except ServiceError as e:
        row["error"] = e.detail
    # Save the response even if the following balance check fails.
    with store.connect(True) as db:
        db.execute("UPDATE samples SET raw=?,ok=?,body=? WHERE id=?",
                   (store.dumps(raw), row["ok"], store.dumps(row), row["id"]))
        db.execute("UPDATE runs SET completed=completed+1,failed=failed+? WHERE id=?", (not row["ok"], rid))
    after = await channel.balance(secret)
    cost = raw.get("pointCost")
    # The public v2 example omits pointCost. Accept an omitted field only when
    # both the documented turn tariff and the independent balance delta agree.
    if "pointCost" not in raw and row["ok"] and before.available-after.available == unit:
        cost = unit
    if raw.get("code") == 9207 and "pointCost" not in raw:
        cost = 0
    if (not number(cost) or cost not in (0, unit) or (row["ok"] and cost != unit)
            or after.available != before.available-cost or before.account != after.account):
        raise ServiceError(409, "扣分或计费规则未能核实，已停止并保留预算占用")
    row["cost"] = cost
    with store.connect(True) as db:
        store.record_balance(db, after)
        db.execute("UPDATE samples SET cost=?,held=0,after=?,body=? WHERE id=?",
                   (cost, after.available, store.dumps(row), row["id"]))
        db.execute("UPDATE runs SET spent=spent+? WHERE id=?", (cost, rid))
    if not row["ok"] and raw.get("code") != 9207:
        raise ServiceError(502, row["error"])
    return after


async def _work(run, task, plan):
    status, error = "failed", "采集意外中止，请核对额度与采集记录"
    try:
        last = None
        for i, question in enumerate(plan):
            last = await _attempt(run, task, question, last, len(plan)-i)
            if last is None:
                status, error = "stopped", "已手动停止"
                break
        else:
            status, error = "done", ""
    except ServiceError as exc:
        error = exc.detail
    except Exception:
        # Third-party exceptions can contain credentials. Keep a generic receipt.
        error = "采集异常，已中止。请核对原始记录与账户扣分"
    finally:
        with store.connect(True) as db:
            db.execute("UPDATE runs SET status=?,error=? WHERE id=?", (status, error, run["id"]))
            if status == "failed":
                db.execute("UPDATE config SET warning=?", (error,))


def tick():
    with store.connect() as db:
        if store.active(db):
            return
        r = db.execute("SELECT * FROM tasks WHERE next_run>0 AND next_run<=? ORDER BY next_run LIMIT 1",
                       (time.time(),)).fetchone()
    if r:
        start(r["id"], r["version"], f"auto-{r['id']}-{r['next_run']}", scheduled=r["next_run"])


async def analyze(task_id):
    from app.services import shopping_insights
    t = get_task(task_id)
    with store.connect() as db:
        samples = [json.loads(r[0]) for r in db.execute(
            "SELECT s.body FROM samples s WHERE s.task_id=? AND s.ok=1 AND "
            + store.VISIBLE + " ORDER BY s.created DESC LIMIT 500", (task_id,))]
    if not samples:
        raise ServiceError(400, "尚无有效采样，请先执行监测")
    text = await shopping_insights.analyze(t, board(task_id), samples)
    row = {"id": store.uid(), "task_id": task_id, "version": t["version"], "created": time.time(), "report": text}
    with store.connect(True) as db:
        db.execute("INSERT INTO reports VALUES(:id,:task_id,:version,:created,:report)", row)
    return row
