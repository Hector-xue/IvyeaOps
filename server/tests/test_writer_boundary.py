"""No second scheduler or implicit shared-root upgrades."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


def test_unmarked_upgrade_never_starts(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.main import app
    from fastapi.testclient import TestClient
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    db = tmp_path / "users/34/market_history.sqlite3"
    db.parent.mkdir(parents=True)
    db.touch()
    with pytest.raises(RuntimeError, match="隔离升级"):
        with TestClient(app):
            pytest.fail("unmarked legacy history opened")
    assert db.stat().st_size == 0


def test_process_lease(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.main import app
    from fastapi.testclient import TestClient
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    other = [sys.executable, "-B", "-c", """
from ivyeaops_asgi import app
from fastapi.testclient import TestClient
with TestClient(app):
    pass
"""]
    env = dict(os.environ, IVYEA_OPS_DATA_DIR=str(tmp_path), IVYEA_OPS_ROOT=str(tmp_path.parent))
    with TestClient(app):
        p = subprocess.run(other, env=env, capture_output=True, text=True, timeout=30)
        assert p.returncode and "已有写入进程" in p.stderr, p.stderr[-800:]
    subprocess.run(other, env=env, check=True, timeout=30)


def test_alias_and_incomplete_staging(tmp_path):
    from app.core.writer import lease
    with lease(tmp_path):
        with pytest.raises(RuntimeError):
            with lease(tmp_path):
                pytest.fail()
    for mark in (".upgrade-incomplete", ".restore-quarantine"):
        path = tmp_path / mark
        path.touch()
        with pytest.raises(RuntimeError):
            with lease(tmp_path):
                pytest.fail()
        path.unlink()
    if os.name == "posix":
        link = tmp_path / "alias"
        link.symlink_to(tmp_path)
        with pytest.raises(RuntimeError):
            with lease(link):
                pytest.fail()
    with lease(Path(tmp_path)):
        pass
