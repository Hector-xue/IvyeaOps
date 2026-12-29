"""Transactional receipts in the action's own database, projected into audit_log.

Only the projection can be retried. Never reconstruct an outcome from the state
of an external service, never replay a business action, never store its payload.
"""
from contextlib import closing
import json
import logging
import sqlite3
import time
import uuid

from app.core import audit
from app.core.db_migrations import schema_version

_LOG = logging.getLogger(__name__)
# Recovery opens these databases outside their normal connection factories.
# Check them and the central destination before acknowledging any receipt.
RECEIPT_VERSIONS = {
    "mcp_tokens.sqlite3": 0, "desk.sqlite3": 1, "lingxing.sqlite3": 0,
    "members.sqlite3": 12, "lingxing_reports.sqlite3": 0,
}
RECEIPT_DATABASES = tuple(RECEIPT_VERSIONS)
MEMBER_SCHEMA_VERSION = RECEIPT_VERSIONS["members.sqlite3"]
_COLS = "ts, actor_id, actor_name, module, action, target, outcome, detail"


def member_version(conn):
    return schema_version(conn, MEMBER_SCHEMA_VERSION, "会员库")


def _check_versions(root, *, central_only=False):
    versions = {"audit.sqlite3": len(audit._MIGRATIONS)}
    if not central_only:
        versions.update(RECEIPT_VERSIONS)
    for filename, maximum in versions.items():
        path = root / filename
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise RuntimeError("审计数据库路径异常")
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                schema_version(conn, maximum, "会员库" if filename == "members.sqlite3" else "审计库")


def _has_receipts(conn):
    schema = dict(conn.execute(
        "SELECT name,type FROM sqlite_master WHERE lower(name) IN ('risk_events','risk_pending')"))
    if schema and schema != {"risk_events": "table", "risk_pending": "table"}:
        raise sqlite3.IntegrityError("高风险回执或投递表缺失，请先核账")
    return bool(schema)


def stage(conn, module, action, target, outcome, *, detail=None, once=False):
    """The caller must already hold the business write transaction."""
    if not conn.in_transaction:
        raise sqlite3.IntegrityError("高风险回执缺少业务事务")
    _has_receipts(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS risk_events(
        id TEXT PRIMARY KEY, ts INTEGER NOT NULL, actor_id TEXT, actor_name TEXT NOT NULL,
        module TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        outcome TEXT NOT NULL, detail TEXT)""")
    conn.execute("CREATE TABLE IF NOT EXISTS risk_pending(id TEXT PRIMARY KEY)")
    event_id = "risk/" + (f"{module}/{action}/{target}" if once else uuid.uuid4().hex)
    values = (event_id, int(time.time()), *audit._current_actor(), module, action, target, outcome,
              json.dumps(detail, sort_keys=True) if detail is not None else None)
    before = conn.total_changes
    conn.execute(f"INSERT INTO risk_events(id, {_COLS}) VALUES (?,?,?,?,?,?,?,?,?)", values)
    conn.execute("INSERT INTO risk_pending(id) VALUES(?)", (event_id,))
    row = conn.execute(f"SELECT e.id,{_COLS} FROM risk_events e JOIN risk_pending p ON p.id=e.id "
                       "WHERE e.id=?", (event_id,)).fetchone()
    if conn.total_changes != before + 2 or not row or tuple(row) != values:
        raise sqlite3.IntegrityError("高风险回执未能持久化，已中止本次变更")
    return event_id


def _batch(conn):
    rows = conn.execute(f"SELECT {_COLS},p.id FROM risk_pending p LEFT JOIN risk_events e ON p.id=e.id "
                        "ORDER BY p.rowid LIMIT 100").fetchall()
    if not rows:
        return False
    with closing(audit._connect()) as central, central:
        if not central.execute("SELECT 1 FROM sqlite_master WHERE name='audit_log' AND type='table'").fetchone():
            audit.init_db()
        central.execute("BEGIN IMMEDIATE")
        for row in rows:
            if row[0] is None:
                raise sqlite3.IntegrityError("待投递审计缺少原回执")
            seen = central.execute(f"SELECT {_COLS},request_id FROM audit_log WHERE request_id=?",
                                   (row[-1],)).fetchall()
            if not seen:
                audit._insert_event(central, tuple(row))
            elif len(seen) != 1 or tuple(seen[0]) != tuple(row):
                raise sqlite3.IntegrityError("高风险回执与中央流水冲突")
    # Crash after central commit is safe. Re-delivery verifies the exact event.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            key = (row[-1],)
            saved = conn.execute(f"SELECT {_COLS},id FROM risk_events WHERE id=?", key).fetchone()
            if not saved or tuple(saved) != tuple(row):
                raise sqlite3.IntegrityError("原回执已变化，不能确认本次投递")
            if not conn.execute("SELECT 1 FROM risk_pending WHERE id=?", key).fetchone():
                continue  # A concurrent flush already confirmed this exact receipt.
            before = conn.total_changes
            if (conn.execute("DELETE FROM risk_pending WHERE id=?", key).rowcount != 1
                    or conn.total_changes != before + 1):
                raise sqlite3.IntegrityError("已确认回执未能单独移出投递队列")
    return len(rows) == 100


def flush(conn, *, drain=False):
    try:
        if conn.in_transaction:
            raise sqlite3.IntegrityError("业务事务尚未提交")
        if _has_receipts(conn):
            while _batch(conn) and drain:
                pass
    except Exception as exc:
        _LOG.warning("中央审计投递失败，业务库保留原回执等待核账：%s", type(exc).__name__)


def recover(root):
    _check_versions(root)
    for filename in RECEIPT_DATABASES:
        path = root / filename
        if path.is_file() and not path.is_symlink():
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)) as conn:
                schema_version(conn, RECEIPT_VERSIONS[filename])
                flush(conn, drain=True)


def pending():
    """Delivery backlog for the administrator. Never infer zero on read failure."""
    from app.core.config import settings
    total = 0
    try:
        _check_versions(settings.data_dir, central_only=True)
        for filename in RECEIPT_DATABASES:
            path = settings.data_dir / filename
            if path.is_symlink():
                return None
            if path.is_file():
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                    schema_version(conn, RECEIPT_VERSIONS[filename])
                    if _has_receipts(conn):
                        total += conn.execute("SELECT count(*) FROM risk_pending").fetchone()[0]
    except (sqlite3.Error, OSError, RuntimeError):
        return None
    return total


def retry_projection():
    """Run only inside the already admitted service. Never grant a new writer lease."""
    from app.core.config import settings
    try:
        recover(settings.data_dir)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        _LOG.warning("无法访问高风险审计回执：%s", type(exc).__name__)
        return None
    return pending()


def check_projection(root):
    """Offline scratch trees only. No projection or replay during cold admission."""
    _check_versions(root)
    for filename in RECEIPT_DATABASES:
        db = root / filename
        if not db.is_file():
            continue
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA query_only=ON")
            schema_version(conn, RECEIPT_VERSIONS[filename])
            try:
                if not _has_receipts(conn):
                    continue
            except sqlite3.IntegrityError as exc:
                raise RuntimeError("高风险审计结构异常，禁止封存") from exc
            central = root / "audit.sqlite3"
            if not central.is_file() or conn.execute("SELECT 1 FROM risk_pending LIMIT 1").fetchone():
                raise RuntimeError("有未核销业务审计回执，请先在原环境核账")
            conn.execute("ATTACH DATABASE ? AS central", (central.resolve().as_uri() + "?mode=ro",))
            changed = " OR ".join(f"e.{k} IS NOT c.{k}" for k in _COLS.split(", "))
            if conn.execute(f"""
                SELECT 1 FROM risk_events e LEFT JOIN central.audit_log c ON c.request_id=e.id
                GROUP BY e.id HAVING count(c.id)<>1 OR max({changed}) LIMIT 1
            """).fetchone():
                raise RuntimeError("高风险业务回执与审计流水不一致，请先核账")
