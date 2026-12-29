"""预览冻结在服务端。事务只包状态变更，不跨网络。"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager

from app.core.config import settings
from app.core.db_migrations import schema_version
from app.core.errors import ServiceError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, kind TEXT, scope TEXT, actor TEXT, subject TEXT,
  status TEXT, created REAL, expires REAL, updated REAL, payload TEXT,
  receipt TEXT DEFAULT '{}', follow_at REAL DEFAULT 0, checks INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS by_scope ON orders(kind,scope,created);
CREATE INDEX IF NOT EXISTS by_subject ON orders(kind,subject,status);
CREATE INDEX IF NOT EXISTS by_due ON orders(follow_at);
CREATE TABLE IF NOT EXISTS circuits(
  channel TEXT, sid TEXT, errors INTEGER, blocked REAL, reason TEXT, updated REAL, PRIMARY KEY(channel,sid)
);
CREATE TABLE IF NOT EXISTS assets(
  digest TEXT PRIMARY KEY, source TEXT, sha TEXT, expires REAL, owner TEXT
);
"""


def _path():
    return settings.data_dir / "commerce.sqlite3"


@contextmanager
def db(write=False):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=10)) as conn, conn:
        conn.row_factory = sqlite3.Row
        if not schema_version(conn, 1):
            conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "PRAGMA user_version=1; COMMIT;")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def unpack(row):
    if not row:
        raise ServiceError(404, "没有这张工单")
    data = dict(row)
    for k in ("payload", "receipt"):
        data[k] = json.loads(data[k])
    if data["status"] == "preview" and data["expires"] < time.time():
        data["status"] = "expired"
    return data


def get(oid, kind, scope):
    with db() as c:
        return unpack(c.execute("SELECT * FROM orders WHERE id=? AND kind=? AND scope=?", (oid, kind, scope)).fetchone())


def recent(kind, scope, limit=8):
    with db() as c:
        rows = c.execute("SELECT * FROM orders WHERE kind=? AND scope=? ORDER BY created DESC LIMIT ?",
                         (kind, scope, limit)).fetchall()
    return [unpack(r) for r in rows]


def save(kind, scope, actor, subject, payload, ready, *, ttl=900):
    now = time.time()
    oid = "co_" + secrets.token_hex(12)
    with db(True) as c:
        # 同一对象第二次预览，上一份待确认失效。其他活动或其他 SKU 各自独立。
        c.execute("UPDATE orders SET status='superseded',updated=? WHERE kind=? AND subject=? AND status='preview'",
                  (now, kind, subject))
        c.execute("INSERT INTO orders(id,kind,scope,actor,subject,status,created,expires,updated,payload) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (oid, kind, scope, actor, subject, "preview" if ready else "blocked",
                   now, now + ttl, now, dump(payload)))
    return get(oid, kind, scope)


def claim(oid, kind, scope, actor, confirmation, *, guard=None):
    now = time.time()
    with db(True) as c:
        order = unpack(c.execute("SELECT * FROM orders WHERE id=? AND kind=? AND scope=?", (oid, kind, scope)).fetchone())
        if order["actor"] != actor or not actor:
            raise ServiceError(403, "请由预览人本人确认")
        if not confirmation or confirmation != order["payload"]["confirm_text"]:
            raise ServiceError(400, "请输入本次预览显示的确认文字")
        if order["status"] != "preview":
            raise ServiceError(409, "工单已处理、已过期或校验未通过，请先查回执")
        if guard:
            guard(c, order)
        conflict = c.execute("SELECT id FROM orders WHERE kind=? AND subject=? "
                             "AND status IN ('sending','queued','uncertain','accepted','processing','partial','paused') AND id<>?",
                             (kind, order["subject"], oid)).fetchone()
        if conflict:
            raise ServiceError(409, "相同对象还有未核对的操作，请先回查原工单")
        c.execute("UPDATE orders SET status='sending',updated=? WHERE id=?", (now, oid))
        return order


def finish(order, status, receipt, *, follow=0, checked=False):
    with db(True) as c:
        now = time.time()
        expected = order["status"] if checked else "sending"
        n = c.execute("UPDATE orders SET status=?,updated=?,receipt=?,follow_at=?,checks=checks+? "
                      "WHERE id=? AND status=? AND checks=?",
                      (status, now, dump(receipt), now + follow if follow else 0, int(checked),
                       order["id"], expected, order["checks"])).rowcount
        if not n:
            raise ServiceError(409, "回执已由另一请求更新，请刷新")
    return get(order["id"], order["kind"], order["scope"])


def due():
    now = time.time()
    if not _path().exists():
        return []
    with db(True) as c:
        c.execute("DELETE FROM assets WHERE expires<?", (now,))
        c.execute("UPDATE orders SET status='uncertain',updated=? WHERE status='sending' AND updated<?",
                  (now, now - 900))
        rows = c.execute("SELECT * FROM orders WHERE follow_at>0 AND follow_at<=? ORDER BY follow_at LIMIT 8",
                         (now,)).fetchall()
    return [unpack(r) for r in rows]
