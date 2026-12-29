"""Tests for the lightweight user_version-based migration runner."""
from __future__ import annotations

import sqlite3

from app.core.db_migrations import apply_migrations


def test_migrations_run_once_in_order_and_track_version():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
    ran: list[str] = []
    migs = (
        lambda c: (c.execute("ALTER TABLE t ADD COLUMN a TEXT"), ran.append("m1")),
        lambda c: (c.execute("ALTER TABLE t ADD COLUMN b TEXT"), ran.append("m2")),
    )
    assert apply_migrations(conn, migs) == 2
    assert ran == ["m1", "m2"]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    cols = {r[1] for r in conn.execute("PRAGMA table_info(t)")}
    assert {"a", "b"} <= cols


def test_migrations_idempotent_and_append_only():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
    ran: list[str] = []
    migs = (lambda c: ran.append("m1"), lambda c: ran.append("m2"))
    apply_migrations(conn, migs)
    apply_migrations(conn, migs)          # re-run: no-op
    assert ran == ["m1", "m2"]
    # Appending a migration runs only the new one.
    migs3 = migs + (lambda c: ran.append("m3"),)
    apply_migrations(conn, migs3)
    assert ran == ["m1", "m2", "m3"]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_empty_migrations_is_noop():
    conn = sqlite3.connect(":memory:")
    assert apply_migrations(conn, ()) == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0


def test_unknown_and_negative_schema_cannot_be_opened_by_older_code():
    import pytest

    for version in (-1, 2):
        conn = sqlite3.connect(":memory:")
        conn.execute(f"PRAGMA user_version={version}")
        with pytest.raises(RuntimeError, match="版本"):
            apply_migrations(conn, (lambda db: pytest.fail("migration ran on incompatible database"),))
        assert conn.execute("PRAGMA user_version").fetchone() == (version,)
        assert not conn.in_transaction
        conn.close()


def test_interrupted_ddl_rolls_back_whole_batch_and_preserves_outer_transaction(tmp_path):
    from contextlib import closing
    import pytest

    for nested in (False, True):
        path = tmp_path / f"db-{nested}"
        with closing(sqlite3.connect(path, isolation_level=None)) as conn:
            conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
            if nested:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO t VALUES(1)")

            def interrupt(db):
                db.execute("ALTER TABLE t ADD COLUMN b TEXT")
                raise RuntimeError("interrupted")

            one = lambda db: db.execute("ALTER TABLE t ADD COLUMN a TEXT")
            with pytest.raises(RuntimeError, match="interrupted"):
                apply_migrations(conn, (one, interrupt))
            assert conn.in_transaction == nested
            assert conn.execute("PRAGMA user_version").fetchone() == (0,)
            assert [row[1] for row in conn.execute("PRAGMA table_info(t)")] == ["id"]
            assert conn.execute("SELECT count(*) FROM t").fetchone() == (int(nested),)
            assert apply_migrations(conn, (one,)) == 1
            assert conn.in_transaction == nested
            if nested:
                conn.rollback()
        with closing(sqlite3.connect(path)) as reopened:
            assert reopened.execute("PRAGMA user_version").fetchone() == (0 if nested else 1,)


def test_newer_database_refuses_baseline_ddl_and_wal_before_migration(tmp_path, monkeypatch):
    from contextlib import closing
    import pytest
    from app.core import audit
    from app.core.config import settings
    from app.services import schedules

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    for module in (audit, schedules):
        path = module._db_path()
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=55")
        before = path.read_bytes()
        with pytest.raises(RuntimeError, match="版本"):
            module.init_db()
        assert path.read_bytes() == before
