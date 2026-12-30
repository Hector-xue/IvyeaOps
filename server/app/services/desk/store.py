"""节点 / 任务 / 步骤 / 确认 落盘（SQLite ``<data_dir>/desk.sqlite3``）。只管读写，不管规则（规则在 service / machine）。

节点令牌只存 sha256（明文只在签发那一刻给一次），前缀 ``ivnode_`` 和对外 MCP 令牌分开 —— 节点令牌不能拿去调 MCP，反之亦然。
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import risk_audit
from app.core.db_migrations import schema_version

PREFIX = "ivnode_"
_lock = threading.RLock()
_tx = threading.local()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  created_at REAL NOT NULL, last_seen REAL, revoked_at REAL,
  info TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, node_id TEXT, type TEXT NOT NULL, params TEXT NOT NULL,
  status TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL, updated_at REAL NOT NULL, dispatched_at REAL, started_at REAL, finished_at REAL,
  result TEXT, error TEXT, cancel INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status, created_at);
CREATE TABLE IF NOT EXISTS steps (
  task_id TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (task_id, seq)
);
CREATE TABLE IF NOT EXISTS confirms (
  id TEXT PRIMARY KEY, task_id TEXT NOT NULL, body TEXT NOT NULL, asked_at REAL NOT NULL,
  deadline REAL NOT NULL, decision TEXT, decided_by TEXT, decided_at REAL
);
CREATE INDEX IF NOT EXISTS confirms_task ON confirms(task_id, asked_at);
"""


def _path() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "desk.sqlite3"


@contextmanager
def _conn():
    current = getattr(_tx, "connection", None)
    if current is not None:
        yield current
        return
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        # 避免每次空轮询重建表。初始化时一次建全，迁移只在这里处理。
        version = risk_audit.RECEIPT_VERSIONS["desk.sqlite3"]
        if not schema_version(c, version):
            c.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + f"PRAGMA user_version={version}; COMMIT;")
        with c:
            yield c
        if c.total_changes:
            risk_audit.flush(c)
    finally:
        c.close()


def atomic(fn):
    """同步业务操作持有同一个 SQLite 写事务。不能跨 await，长轮询只包装单次查找。"""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if getattr(_tx, "connection", None) is not None:
            return fn(*args, **kwargs)
        with _lock, _conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _tx.connection = conn
            try:
                return fn(*args, **kwargs)
            finally:
                _tx.connection = None
    return wrapped


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _row(r: Optional[sqlite3.Row], *json_cols: str) -> Optional[Dict[str, Any]]:
    if r is None:
        return None
    d = dict(r)
    for col in json_cols:
        if d.get(col) not in (None, ""):
            try:
                d[col] = json.loads(d[col])
            except ValueError:
                d[col] = None
    return d


# ── 节点 ────────────────────────────────────────────────────────────────────

def add_node(name: str) -> Dict[str, Any]:
    """新建一个节点，返回 {node, token}；token 明文只这一次。"""
    token = PREFIX + secrets.token_urlsafe(32)
    node_id = "n_" + secrets.token_hex(6)
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT INTO nodes(id,name,token_hash,created_at) VALUES(?,?,?,?)",
                  (node_id, name.strip()[:60] or "我的电脑", _hash(token), now))
        risk_audit.stage(c, "desk", "node.issue", node_id, "ok", once=True)
    return {"node": get_node(node_id), "token": token}


def node_by_token(token: str) -> Optional[Dict[str, Any]]:
    if not token or not token.startswith(PREFIX):
        return None
    with _conn() as c:
        r = c.execute("SELECT * FROM nodes WHERE token_hash=? AND revoked_at IS NULL", (_hash(token),)).fetchone()
    return _row(r, "info")


def get_node(node_id: str) -> Optional[Dict[str, Any]]:
    with _conn() as c:
        r = c.execute("SELECT id,name,created_at,last_seen,revoked_at,info FROM nodes WHERE id=?", (node_id,)).fetchone()
    return _row(r, "info")


def list_nodes() -> List[Dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT id,name,created_at,last_seen,revoked_at,info FROM nodes "
                         "WHERE revoked_at IS NULL ORDER BY created_at").fetchall()
    return [_row(r, "info") for r in rows]


def touch_node(node_id: str, info: Optional[Dict[str, Any]] = None) -> None:
    with _lock, _conn() as c:
        if info is None:
            c.execute("UPDATE nodes SET last_seen=? WHERE id=? AND revoked_at IS NULL", (time.time(), node_id))
        else:
            c.execute("UPDATE nodes SET last_seen=?, info=? WHERE id=? AND revoked_at IS NULL",
                      (time.time(), json.dumps(info, ensure_ascii=False), node_id))


@atomic
def revoke_node(node_id: str) -> bool:
    with _lock, _conn() as c:
        n = c.execute("UPDATE nodes SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (time.time(), node_id)).rowcount
        if n:
            now = time.time()
            c.execute("UPDATE tasks SET status='cancelled',cancel=1,updated_at=?,finished_at=?,error='电脑已移除' "
                      "WHERE node_id=? AND status NOT IN ('failed','expired','done','cancelled')", (now, now, node_id))
            c.execute("UPDATE confirms SET decision='cancelled',decided_by='system',decided_at=? WHERE decision IS NULL "
                      "AND task_id IN (SELECT id FROM tasks WHERE node_id=?)", (now, node_id))
            risk_audit.stage(c, "desk", "node.revoke", node_id, "ok", once=True)
    return bool(n)


# ── 任务 ────────────────────────────────────────────────────────────────────

def add_task(type_key: str, params: Dict[str, Any], *, node_id: str = "", title: str = "", created_by: str = "") -> str:
    task_id = "t_" + secrets.token_hex(8)
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT INTO tasks(id,node_id,type,params,status,title,created_by,created_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?)",
                  (task_id, node_id or None, type_key, json.dumps(params, ensure_ascii=False), "queued",
                   title[:200], created_by, now, now))
    return task_id


def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    with _conn() as c:
        r = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    return _row(r, "params", "result")


def list_tasks(limit: int = 50, statuses: Optional[List[str]] = None, *, node_id: str = "") -> List[Dict[str, Any]]:
    q, args = "SELECT * FROM tasks", []
    if statuses:
        q += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args += statuses
    if node_id:
        q += (" AND " if statuses else " WHERE ") + "node_id=?"
        args.append(node_id)
    q += " ORDER BY created_at DESC LIMIT ?"
    with _conn() as c:
        rows = c.execute(q, (*args, int(limit))).fetchall()
    return [_row(r, "params", "result") for r in rows]


def next_queued(node_id: str, info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """这个节点能领的最早一件：指定给它的，或没指定节点的。"""
    with _conn() as c:
        rows = c.execute("SELECT * FROM tasks WHERE status='queued' AND (node_id IS NULL OR node_id=?) "
                         "ORDER BY created_at", (node_id,))
        for row in rows:
            task = _row(row, "params", "result")
            if info.get("locked") and task["type"] != "desk.ping":
                continue
            app = task["params"].get("app")
            if "types" in info and task["type"] not in info["types"]:
                continue
            if app and "apps" in info and app not in info["apps"]:
                continue
            return task
    return None


def set_status(task_id: str, expect: str, status: str, **cols: Any) -> bool:
    """比较并设置：只有当前还是 ``expect`` 才改（并发领活不会两个节点领到同一件）。"""
    sets = ["status=?", "updated_at=?"]
    vals: List[Any] = [status, time.time()]
    for k, v in cols.items():
        if k not in ("node_id", "dispatched_at", "started_at", "finished_at", "result", "error", "cancel"):
            raise ValueError(k)
        sets.append(f"{k}=?")
        vals.append(json.dumps(v, ensure_ascii=False) if k == "result" and v is not None else v)
    with _lock, _conn() as c:
        n = c.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=? AND status=?", (*vals, task_id, expect)).rowcount
        if n and status in ("cancelled", "expired", "failed", "done"):
            c.execute("UPDATE confirms SET decision='cancelled',decided_by='system',decided_at=? "
                      "WHERE task_id=? AND decision IS NULL", (time.time(), task_id))
    return bool(n)


def bump(task_id: str) -> None:
    with _lock, _conn() as c:
        c.execute("UPDATE tasks SET updated_at=? WHERE id=?", (time.time(), task_id))


# ── 步骤 ────────────────────────────────────────────────────────────────────

def add_step(task_id: str, body: Dict[str, Any]) -> int:
    with _lock, _conn() as c:
        seq = int(c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM steps WHERE task_id=?", (task_id,)).fetchone()[0])
        c.execute("INSERT INTO steps(task_id,seq,body,at) VALUES(?,?,?,?)",
                  (task_id, seq, json.dumps(body, ensure_ascii=False), time.time()))
    return seq


def steps(task_id: str) -> List[Dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT seq,body,at FROM steps WHERE task_id=? ORDER BY seq", (task_id,)).fetchall()
    return [{"seq": r["seq"], "at": r["at"], **json.loads(r["body"])} for r in rows]


# ── 确认 ────────────────────────────────────────────────────────────────────

def add_confirm(task_id: str, body: Dict[str, Any], timeout_s: float) -> str:
    cid = "c_" + secrets.token_hex(6)
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT INTO confirms(id,task_id,body,asked_at,deadline) VALUES(?,?,?,?,?)",
                  (cid, task_id, json.dumps(body, ensure_ascii=False), now, now + timeout_s))
    return cid


def get_confirm(cid: str) -> Optional[Dict[str, Any]]:
    with _conn() as c:
        r = c.execute("SELECT * FROM confirms WHERE id=?", (cid,)).fetchone()
    return _row(r, "body")


def history(task_id: str) -> List[Dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM confirms WHERE task_id=? ORDER BY asked_at", (task_id,)).fetchall()
    return [_row(r, "body") for r in rows]


def awaiting_decision() -> List[Dict[str, Any]]:
    """补充当前要确认的原任务，不按数量截断，也不对每个确认单独查库。"""
    with _conn() as c:
        rows = c.execute("""SELECT * FROM tasks WHERE status='waiting_confirm'
                            AND id IN (SELECT task_id FROM confirms WHERE decision IS NULL)
                            ORDER BY created_at DESC""").fetchall()
    return [_row(r, "params", "result") for r in rows]


def pending_confirms() -> List[Dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM confirms WHERE decision IS NULL ORDER BY asked_at").fetchall()
    return [_row(r, "body") for r in rows]


def decide(cid: str, decision: str, by: str) -> bool:
    with _lock, _conn() as c:
        n = c.execute("UPDATE confirms SET decision=?, decided_by=?, decided_at=? WHERE id=? AND decision IS NULL",
                      (decision, by, time.time(), cid)).rowcount
        if n:
            risk_audit.stage(c, "desk", "confirm", cid, decision, once=True)
    return bool(n)
