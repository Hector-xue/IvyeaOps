"""Only disposable roots. No external systems or real credentials."""
from contextlib import closing
import errno
import sqlite3

import pytest

from app.core import backup
from app.core.config import settings


@pytest.fixture
def package(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    monkeypatch.setattr(settings, "data_dir", root)
    for name in ("a", "b"):
        with closing(sqlite3.connect(root / (name + ".db"))) as db, db:
            db.execute("create table rows (value)")
            db.execute("insert into rows values (1)")
    return backup.create(data_dir=root)


def test_restore_never_rewinds_or_restarts(package, tmp_path, monkeypatch):
    target = tmp_path / "fresh"
    assert backup.restore(package, dry_run=False, data_dir=target)["ok"]
    with closing(sqlite3.connect(target / "a.db")) as db, db:
        db.execute("insert into rows values (2)")
    assert not backup.restore(package, dry_run=False, data_dir=target)["ok"]
    with closing(sqlite3.connect(target / "a.db")) as db:
        assert db.execute("select * from rows").fetchall() == [(1,), (2,)]
    monkeypatch.setattr(settings, "data_dir", target)
    from fastapi.testclient import TestClient
    from app.main import app
    with pytest.raises(RuntimeError, match="离线核对"):
        with TestClient(app):
            pytest.fail("quarantine was ignored")


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EACCES])
def test_partial_restore_never_activates(package, tmp_path, monkeypatch, code):
    target = tmp_path / "fresh"
    stream = backup._stream
    count = 0

    def fault(source, dest=None):
        nonlocal count
        if dest is not None:
            count += 1
            if count == 2:
                raise OSError(code, "fake-sensitive-path")
        return stream(source, dest)

    with monkeypatch.context() as mp:
        mp.setattr(backup, "_stream", fault)
        report = backup.restore(package, dry_run=False, data_dir=target)
    assert not report["ok"] and "fake-sensitive-path" not in str(report)
    assert not target.exists()
    assert backup.restore(package, dry_run=False, data_dir=target)["ok"]
    assert (target / ".restore-quarantine").exists()
