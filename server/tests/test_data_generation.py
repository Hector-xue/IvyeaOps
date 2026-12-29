"""Data generation and recovery checks, using only isolated temporary roots."""
from contextlib import closing
from pathlib import Path
import os
import shutil
import sqlite3
import zipfile

import pytest

from app.core import backup, writer


def test_native_binding_matches_system_identity(tmp_path, monkeypatch):
    if os.name == "nt":
        import csv
        import ctypes
        import subprocess
        buf = ctypes.create_unicode_buffer(32768)
        assert ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
        result = subprocess.check_output([str(Path(buf.value) / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
                                         timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        expected = next(csv.reader([result.decode("ascii", "replace").strip()]))[-1]
        assert expected.startswith("S-1-")
    else:
        expected = str(os.geteuid())

    info = tmp_path.stat()
    assert writer._binding(tmp_path) == f"fresh-v3 {expected} {info.st_dev} {info.st_ino} "
    if os.name == "nt":
        monkeypatch.setattr(writer, "_windows_identity", lambda: "")
        with pytest.raises(RuntimeError):
            writer._binding(tmp_path)


def test_old_marker_and_copied_install_are_rejected(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    (root / ".ivyea-writer").write_text("fresh-v1")
    with pytest.raises(RuntimeError):
        with writer.lease(root):
            pytest.fail()
    other = tmp_path / "other"
    with writer.lease(other):
        pass
    copy = tmp_path / "copy"
    shutil.copytree(other, copy)
    shutil.copyfile(writer._anchor(other), writer._anchor(copy))
    with pytest.raises(RuntimeError):
        with writer.lease(copy):
            pytest.fail()


def test_empty_volume_cannot_replace_a_known_data_root(tmp_path):
    root = tmp_path / "db"
    with writer.lease(root):
        pass
    root.rename(tmp_path / "preserved")
    with pytest.raises(RuntimeError):
        with writer.lease(root):
            pytest.fail()
    root.rename(tmp_path / "unclaimed")
    sample = tmp_path / "sample"
    sample.mkdir()
    (sample / "f.txt").write_text("fixture")
    archive = backup.create(data_dir=sample)
    assert not backup.restore(archive, data_dir=root, dry_run=False)["ok"]
    assert not root.exists()


@pytest.mark.parametrize("name", ["market_history.sqlite3", "users/12/playbook_history.sqlite3"])
def test_legacy_restore_inside_existing_directory(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE old(id TEXT PRIMARY KEY)")
    with pytest.raises(RuntimeError, match="历史库"):
        writer._check_history_floor(tmp_path)


@pytest.mark.parametrize("db,table,column,blocked,allowed", [
    ("desk", "tasks", "status", "waiting_confirm", "done"),
    ("desk", "tasks", "status", "suspended", "cancelled"),
    ("desk", "nodes", "revoked_at", None, 100),
    ("desk", "confirms", "decision", None, "no"),
    ("schedules", "scheduled_tasks", "enabled", 1, 0),
    ("schedules", "scheduled_runs", "status", "running", "done"),
    ("mcp_tokens", "mcp_tokens", "revoked", 0, 1),
    ("commerce", "orders", "status", "uncertain", "verified"),
    ("jobs", "jobs", "status", "orphaned", "cancelled"),
    (".login-grants", "web_sessions", "expires", 4102444800, 0),
])
def test_pending_clients_and_work(tmp_path, db, table, column, blocked, allowed):
    with closing(sqlite3.connect(tmp_path / (db + ".sqlite3"))) as conn:
        for name, field in {"tasks": "status", "nodes": "revoked_at", "confirms": "decision",
                            "scheduled_tasks": "enabled", "scheduled_runs": "status", table: column}.items():
            conn.execute(f"CREATE TABLE {name} ({field} INTEGER)")
        conn.execute(f"INSERT INTO {table} VALUES(?)", (blocked,))
        conn.commit()
        with pytest.raises(RuntimeError, match="任务"):
            writer.check_cold_writers(tmp_path)
        conn.execute(f"UPDATE {table} SET {column}=?", (allowed,))
        conn.commit()
        writer.check_cold_writers(tmp_path)


def test_delivery_requires_generation(tmp_path):
    from app.services.setup_service import _check_generation
    root = Path(__file__).resolve().parents[2]
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("x/IvyeaOpsServer.exe", b"fixture")
        z.writestr("x/docs/history-writer.txt", "ivyea-history-v2")
    with zipfile.ZipFile(path) as z, pytest.raises(RuntimeError):
        _check_generation(z)
    with zipfile.ZipFile(path, "a") as z:
        z.write(root / "docs/data-generation.txt", "x/docs/data-generation.txt")
    with zipfile.ZipFile(path) as z:
        _check_generation(z)
    for filename in ("scripts/update-exe.ps1", "scripts/install-exe.ps1", "scripts/update.sh"):
        assert "ivyea-generation-v3" in (root / filename).read_text(encoding="utf-8-sig")
    assert "USER 21073:21073" in (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert all(v in compose for v in ("data-v3:/app/data", "control-v3:/app/control", "data:/app/legacy:ro"))
    nginx = (root / "deploy/docker/nginx.conf").read_text(encoding="utf-8")
    assert "proxy_set_header Host $http_host;" in nginx
    assert "access_log /dev/stdout brief;" in nginx and "$request_uri" not in nginx


def test_container_restarts_and_missing_control_volume(tmp_path):
    if os.name != "posix":
        (tmp_path / "business").touch()
        from app.core.container_signing import signing_key
        with pytest.raises(RuntimeError):
            signing_key(tmp_path, tmp_path)
        return
    from app.core.container_signing import signing_key

    data, control = tmp_path / "data", tmp_path / "control"
    data.mkdir()
    control.mkdir()
    key = signing_key(data, control)
    (data / "business").touch()
    assert signing_key(data, control) == key
    (control / "session.key").rename(tmp_path / "saved")
    with pytest.raises(RuntimeError):
        signing_key(data, control)


@pytest.mark.parametrize("module", ["deep_analysis", "market_research", "playbook_report"])
def test_first_read_creates_restartable_protected_history(tmp_path, module, monkeypatch):
    import importlib
    from app.core.config import settings
    tmp_path = tmp_path / "users" / "ops"
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with writer.lease(tmp_path):
        service = importlib.import_module("app.services." + module)
        assert not service.list_history()
        writer._check_history_floor(tmp_path)
        with closing(sqlite3.connect(service.history_db_path())) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (2,)
            assert db.execute("SELECT count(*) FROM history_receipts").fetchone() == (0,)
