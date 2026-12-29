import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from app.core import audit, hub_settings as hs, settings_migrate as mg
from app.core.config import settings


def test_interrupted_after_replace_then_normal_save_and_two_restarts(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    env = dict(os.environ, IVYEA_OPS_DATA_DIR=str(tmp_path))
    code = """
import os
from app.core import hub_settings as hs, settings_migrate as mg
save = hs.save_migration
def interrupt(*args):
    save(*args)
    os._exit(17)
hs.save_migration = interrupt
mg.run()
"""
    assert subprocess.call([sys.executable, "-B", "-c", code], env=env) == 17
    assert hs.load()[mg.FLAG] is True
    hs.save({"bi_currency": "USD"})
    before = hs._path().read_bytes()
    mg.run()
    mg.run()
    assert hs._path().read_bytes() == before
    with closing(sqlite3.connect(audit._db_path())) as db:
        assert db.execute("SELECT module,action,target FROM audit_log ORDER BY id").fetchall() == [
            ("settings", "save", "bi_currency"), ("settings_recovery", "observed", mg.FLAG)]
        stamp, request = db.execute("SELECT ts,request_id FROM audit_log WHERE module='settings_recovery'").fetchone()
        proof = json.loads(before)["_migration_receipt"]
        assert request == proof["id"] and stamp >= proof["started"]


def test_invalid_file_also_survives_ordinary_save(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    hs._path().write_bytes(b"{")
    with pytest.raises(ValueError):
        hs.save({"bi_currency": "USD"})
    assert hs._path().read_bytes() == b"{"


@pytest.mark.parametrize("content", [
    b'{"bi_currency":"USD","bi_currency":"CNY"}',
    b'{"nested":{"secret":"first","secret":"second"}}',
])
def test_duplicate_settings_survive_migration_and_normal_save(tmp_path, monkeypatch, content):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    hs._path().write_bytes(content)
    mg.run()
    assert hs._path().read_bytes() == content
    with pytest.raises(ValueError, match="重复字段"):
        hs.save({"bi_currency": "EUR"})
    assert hs._path().read_bytes() == content
    for key in ("password_hash", "lingxing_openapi_secret", "lingxing_accounts"):
        with pytest.raises(ValueError, match="重复字段"):
            hs.get(key)
