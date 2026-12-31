"""Local ledger for the shopping monitor. Every attempt is reserved before network I/O."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.core import secret_env, secrets
from app.core.config import settings
from app.core.db_migrations import apply_migrations, checked_connect
from app.core.errors import ServiceError
from app.services.shopping_channel import CHANNELS

# A reservation is visible in the budget and progress only. A stopped batch
# retains all its evidence, even if the final charge could not be reconciled.
VISIBLE = """(s.held=0 OR NOT EXISTS (
    SELECT 1 FROM runs r WHERE r.id=s.run_id AND r.status='running'
))"""


def _schema(db):
    for statement in (
        """CREATE TABLE config(id INTEGER PRIMARY KEY CHECK(id=1), secret TEXT NOT NULL DEFAULT '',
            daily_limit INTEGER NOT NULL DEFAULT 0,reserve INTEGER NOT NULL DEFAULT 20,
            balance REAL,checked REAL DEFAULT 0,warning TEXT DEFAULT '',account TEXT,quota REAL)""",
        "INSERT INTO config(id) VALUES(1)",
        "CREATE TABLE tasks(id TEXT PRIMARY KEY,version INTEGER NOT NULL,next_run REAL NOT NULL)",
        """CREATE TABLE versions(task_id TEXT,version INTEGER,created REAL,body TEXT NOT NULL,
                                  PRIMARY KEY(task_id,version))""",
        """CREATE TABLE runs(id TEXT PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,task_id TEXT,version INTEGER,
            created REAL,total INTEGER,completed INTEGER DEFAULT 0,failed INTEGER DEFAULT 0,
            spent REAL DEFAULT 0,status TEXT NOT NULL DEFAULT 'running',error TEXT NOT NULL DEFAULT '',
            stop INTEGER DEFAULT 0,change_id TEXT DEFAULT '',retry_run_id TEXT DEFAULT '')""",
        "CREATE UNIQUE INDEX running ON runs(status) WHERE status='running'",
        """CREATE TABLE samples(id TEXT PRIMARY KEY,task_id TEXT,version INTEGER,run_id TEXT,created REAL,
            ok INTEGER NOT NULL,held REAL NOT NULL,cost REAL NOT NULL,before REAL,after REAL,
            body TEXT NOT NULL,raw TEXT NOT NULL)""",
        "CREATE INDEX by_task ON samples(task_id,created)",
        "CREATE INDEX by_run ON samples(run_id)",
        "CREATE INDEX by_date ON samples(created)",
        """CREATE TABLE reports(id TEXT PRIMARY KEY,task_id TEXT,version INTEGER,created REAL,report TEXT)""",
        """CREATE TABLE changes(id TEXT PRIMARY KEY,task_id TEXT,version INTEGER,changed REAL,
                                before TEXT,after TEXT,total INTEGER)""",
    ):
        db.execute(statement)


@contextmanager
def connect(write=False):
    path = Path(settings.data_dir) / "shopping.sqlite3"
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(checked_connect(path, 1, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        apply_migrations(db, (_schema,))
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def uid():
    return uuid.uuid4().hex


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def today():
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def config(db):
    return dict(db.execute("SELECT * FROM config").fetchone())


def env():
    return secret_env.get("IVYEA_OPS_PANGOLINFO_KEY").strip()


def key(db):
    return env() or secrets.decrypt(config(db)["secret"])


def used(db):
    return db.execute("SELECT COALESCE(sum(cost+held),0) FROM samples WHERE created>=?", (today(),)).fetchone()[0]


def public_settings():
    with connect() as db:
        cfg = config(db)
        cfg.pop("secret")
        spent, held = db.execute("SELECT COALESCE(sum(cost),0),COALESCE(sum(held),0) FROM samples").fetchone()
        channel = CHANNELS["alexa"]
        if held and active(db):
            cfg["warning"] = ""
        elif held:
            cfg["warning"] = f"有 {held:g} 积分待核账，暂停采集，请核对接口账单"
        elif cfg["balance"] is not None and cfg["balance"] < cfg["reserve"] + channel.unit_cost:
            cfg["warning"] = cfg["warning"] or "可用余额不足，已保留安全余量"
        return dict(cfg, configured=bool(key(db)), env=bool(env()), today=used(db), spent=spent,
                    held=held, unit_cost=channel.unit_cost, sites=channel.sites)


def active(db):
    row = db.execute("SELECT * FROM runs WHERE status='running'").fetchone()
    return dict(row) if row else None


def configure(api_key, daily_limit, reserve):
    with connect(True) as db:
        if active(db):
            raise ServiceError(409, "采集中，请先停止任务")
        if api_key is not None:
            if env():
                raise ServiceError(409, "正在使用环境变量，请在服务环境中修改")
            secret = api_key.strip()
            if secret and (not secret.isascii() or not secret.isprintable() or " " in secret
                           or len(secret) > 4096 or len(secret) < 12 or secrets.is_encrypted(secret)):
                raise ServiceError(400, "请只填写有效 API Key")
            db.execute("UPDATE config SET secret=?,balance=NULL,checked=0,account=NULL,quota=NULL,warning=''",
                       (secrets.encrypt(secret),))
        db.execute("UPDATE config SET daily_limit=?,reserve=?", (daily_limit, reserve))
    return public_settings()


def record_balance(db, balance):
    db.execute("UPDATE config SET balance=?,account=?,quota=?,checked=?,warning=''",
               (balance.available, balance.account, balance.quota, time.time()))


def next_due(task):
    if task.get("archived") or task["frequency"] == "off":
        return 0
    return time.time() + (86400 if task["frequency"] == "daily" else 604800)


def task_at(db, task_id, version=None):
    row = db.execute("""SELECT v.body,t.next_run FROM versions v JOIN tasks t ON v.task_id=t.id
                      WHERE t.id=? AND v.version=COALESCE(?,t.version)""", (task_id, version)).fetchone()
    if not row:
        raise ServiceError(404, "监测任务或版本不存在")
    return dict(json.loads(row["body"]), next_run=row["next_run"])


def get_task(task_id):
    with connect() as db:
        return task_at(db, task_id)


def tasks():
    with connect() as db:
        return {"tasks": [task_at(db, row[0]) for row in db.execute("SELECT id FROM tasks ORDER BY rowid DESC")],
                    "active": active(db)}


def save(task):
    with connect(True) as db:
        if task.get("id"):
            previous = task_at(db, task["id"])
            if task["version"] != previous["version"] or (active(db) or {}).get("task_id") == task["id"]:
                raise ServiceError(409, "任务已变化或正在采集，请刷新后再编辑")
            if any(task[k] != previous[k] for k in ("asin", "site", "brand")):
                raise ServiceError(409, "更换商品、品牌或站点请新建任务，以免混淆历史")
            task["version"] += 1
        else:
            task.update(id=uid(), version=1)
        task.setdefault("archived", False)
        task["channel"] = "alexa"
        db.execute("INSERT INTO versions VALUES(?,?,?,?)", (task["id"], task["version"], time.time(), dumps(task)))
        db.execute("""INSERT INTO tasks VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                   version=excluded.version,next_run=excluded.next_run""", (task["id"], task["version"], next_due(task)))
        return task_at(db, task["id"])


def change(task_id, before, after, changed):
    if not before.strip() or not after.strip() or before.strip() == after.strip() or not 0 < changed <= time.time()+2:
        raise ServiceError(400, "请填写实际生效时间及不同的优化前后版本")
    with connect(True) as db:
        t = task_at(db, task_id)
        row = {"id": uid(), "task_id": task_id, "version": t["version"], "changed": changed, "before": before, "after": after,
                   "total": len(t["questions"]) * t["repeats"]}
        db.execute("INSERT INTO changes VALUES(:id,:task_id,:version,:changed,:before,:after,:total)", row)
        return row


def sample(sample_id):
    with connect() as db:
        r = db.execute("SELECT * FROM samples WHERE id=?", (sample_id,)).fetchone()
        if not r:
            raise ServiceError(404, "采样记录不存在")
        return dict(json.loads(r["body"]), raw=json.loads(r["raw"]), before=r["before"], after=r["after"],
                    held=r["held"])


def recover():
    with connect(True) as db:
        db.execute("""UPDATE runs SET status='failed',error='服务中断，未自动重试',
                       completed=(SELECT count(*) FROM samples WHERE run_id=runs.id),
                       failed=(SELECT count(*) FROM samples WHERE run_id=runs.id AND ok=0)
                       WHERE status='running'""")
