"""历史库版本、启动保护和事务。备份恢复和在线服务共用同一写入协议。"""
import hashlib
import json
import logging
import sqlite3
import time
from contextlib import closing, contextmanager


class HistoryUnavailable(Exception):
    """存储失败，不能签发成功回执。"""


@contextmanager
def connection(connect):
    try:
        with closing(connect()) as db, db:
            yield db
    except (sqlite3.Error, OSError) as exc:
        raise HistoryUnavailable(type(exc).__name__) from exc


def enable_wal(db):
    # 两个进程同时首次打开新库时，journal_mode 升级锁可能立即返回 SQLITE_BUSY。
    for wait in (0.01, 0.03, 0.1, 0.3, None):
        try:
            db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if wait is None or "locked" not in str(exc):
                raise
            time.sleep(wait)


def fingerprint(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def change(db, sql, values):
    if db.execute(sql, values).rowcount != 1:
        raise HistoryUnavailable("历史写入未生效")


_TABLES = {
    "playbook_history": "playbook_history.sqlite3",
    "market_history": "market_history.sqlite3",
    "deep_history": "deep_analysis_history.sqlite3",
}
_WRITER = "ivyea_history_v2"


def _protect(db, table):
    """Under BEGIN IMMEDIATE. A legacy connection cannot compile DML on these tables."""
    if table not in _TABLES:
        raise ValueError("未知历史库")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 2):
        raise HistoryUnavailable("历史库版本不兼容，请保留原件并核对升级版本")
    if not version:
        db.execute("PRAGMA user_version=2")
    names = {r[0]: r[1] for r in db.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name LIKE 'ivyea_history_%'")}
    for target in (table, "history_receipts", "history_legacy_keys", "history_edits"):
        for op in ("INSERT", "UPDATE", "DELETE"):
            name = f"{_WRITER}_{target}_{op}"
            sql = (f"CREATE TRIGGER {name} BEFORE {op} ON {target} "
                   f"BEGIN SELECT CASE WHEN {_WRITER}() IS NOT 2 "
                   "THEN RAISE(ABORT,'history protocol mismatch') END; END")
            if name not in names:
                db.execute(sql)
            elif names[name] != sql:
                raise HistoryUnavailable("历史库保护规则异常")


def protect_existing(root):
    """Before scheduling or accepting requests. Never follow user-directory links."""
    users = root / "users"
    if users.is_symlink():
        raise HistoryUnavailable("请先核实用户目录")
    dirs = [root]
    if users.exists():
        for entry in users.iterdir():
            if entry.is_symlink():
                raise HistoryUnavailable("请先核实用户目录")
            if entry.is_dir():
                dirs.append(entry)
    for directory in dirs:
        for table in _TABLES:
            path = directory / _TABLES[table]
            if path.is_symlink():
                raise HistoryUnavailable("请先核实历史库路径")
            if path.exists():
                def connect(path=path):
                    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True,
                                           isolation_level=None, timeout=10.0)
                with transaction(connect, table) as db:
                    if db.execute("PRAGMA page_count").fetchone()[0] >= 16384:
                        logging.getLogger(__name__).warning("历史库已达 16384 页，请核对容量并验证备份")


@contextmanager
def transaction(connect, table):
    with connection(connect) as db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_tables(db, table)
        db.create_function(_WRITER, 0, lambda: 2)
        yield db


def _ensure_tables(db, table):
    if db.execute("PRAGMA user_version").fetchone()[0] == 2:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {table, "history_receipts", "history_legacy_keys"} <= names:
            raise HistoryUnavailable("历史记录或回执表缺失，请保留原件核查")
    # 表只存请求标识和版本。删除、清空和容量淘汰后保留标识，拒绝迟到重放。
    db.execute("""CREATE TABLE IF NOT EXISTS history_receipts(
        id TEXT PRIMARY KEY, version TEXT NOT NULL, previous TEXT
    )""")
    # 一份旧报告编辑前后，可能分别收到省略 ID 的请求，两个已确认的请求均需可重放。
    db.execute("""CREATE TABLE IF NOT EXISTS history_legacy_keys(
        request TEXT PRIMARY KEY, id TEXT NOT NULL
    )""")
    # Append only. Keep v2 receipts and public replay semantics unchanged.
    # No history payloads are copied into this chain.
    db.execute("""CREATE TABLE IF NOT EXISTS history_edits(
        id TEXT NOT NULL, version TEXT NOT NULL, previous TEXT NOT NULL, digest TEXT NOT NULL,
        PRIMARY KEY(id,version), UNIQUE(id,previous), CHECK(version<>previous)
    )""")
    _protect(db, table)


def initialize_managed(db, path, table):
    """Protect an empty history created on the first read, including user scopes."""
    from pathlib import Path
    directory = Path(path).parent
    root = directory
    if not (root / ".ivyea-writer").is_file() and directory.parent.name == "users":
        root = directory.parent.parent
    if not (root / ".ivyea-writer").is_file():
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0 and db.execute(
                f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise HistoryUnavailable("历史库版本过旧，请先隔离升级")
        _ensure_tables(db, table)
