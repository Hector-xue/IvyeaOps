"""Lightweight, dependency-free SQLite schema migrations keyed on
``PRAGMA user_version``.

Why
---
The codebase historically evolved schema with ``CREATE TABLE IF NOT EXISTS`` plus
ad-hoc "add the column if it's missing" blocks. That works for additive changes
but has no version tracking and no safe story for *breaking* changes (renaming a
column, changing a type, splitting a table) — a botched one can corrupt or lose
a user's data on upgrade.

How
---
A DB adopts this by calling :func:`apply_migrations` right after ensuring its
baseline tables exist::

    from app.core.db_migrations import apply_migrations

    _MIGRATIONS = (
        lambda c: c.execute("ALTER TABLE sessions ADD COLUMN pinned INTEGER DEFAULT 0"),
        # ...append future migrations; never reorder or delete an applied one.
    )

    def init_db():
        with db_conn() as conn:
            for ddl in _BASELINE_SCHEMA:
                conn.execute(ddl)              # version 0 = current shipped schema
            apply_migrations(conn, _MIGRATIONS)

Each migration is a ``callable(conn) -> None`` run exactly once, in order. The
DB file's ``user_version`` records how many have applied, so every install
converges to the same schema regardless of which version it started from.

``user_version`` is per-database-file, so each SQLite file tracks its own
sequence independently.
"""
from __future__ import annotations

import sqlite3
from typing import Callable, Sequence

Migration = Callable[[sqlite3.Connection], None]


def schema_version(conn: sqlite3.Connection, maximum: int, name: str = "数据库") -> int:
    """A negative or newer schema must never enter an older migration or writer."""
    current = conn.execute("PRAGMA main.user_version").fetchone()[0]
    if not 0 <= current <= maximum:
        raise RuntimeError(f"{name}版本不兼容，请核对迁移版本")
    return current


def checked_connect(database, maximum: int, **options) -> sqlite3.Connection:
    """Check before baseline DDL, writes and even journal_mode changes."""
    conn = sqlite3.connect(database, **options)
    try:
        schema_version(conn, maximum)
        return conn
    except BaseException:
        conn.close()
        raise


def apply_migrations(conn: sqlite3.Connection, migrations: Sequence[Migration]) -> int:
    """Apply the pending batch atomically, including on autocommit connections.

    Preserve caller-owned transactions. Migrations must use execute/executemany
    and must not commit or call executescript, which can end the transaction.
    """
    target = len(migrations)
    if schema_version(conn, target) == target:
        return target
    nested = conn.in_transaction
    conn.execute("SAVEPOINT ivyea_upgrade" if nested else "BEGIN IMMEDIATE")
    try:
        # A concurrent initializer may already have upgraded while we waited.
        current = schema_version(conn, target)
        for version in range(current, target):
            migrations[version](conn)
            conn.execute(f"PRAGMA main.user_version = {version + 1}")
        if schema_version(conn, target) != target:
            raise RuntimeError("数据库版本未能写入，已中止升级")
        conn.execute("RELEASE ivyea_upgrade" if nested else "COMMIT")
    except BaseException:
        if conn.in_transaction:
            if nested:
                conn.execute("ROLLBACK TO ivyea_upgrade")
                conn.execute("RELEASE ivyea_upgrade")
            else:
                conn.execute("ROLLBACK")
        raise
    return target
