"""AUD-01 · 首次配置迁移、重启、异常和脱敏，均在本用例的独立目录中核对。"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app.core import audit, hub_settings as hs, secret_env, settings_migrate as mg


@pytest.fixture(autouse=True)
def config_path(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    return tmp_path / "hub_settings.json"


def _events():
    with closing(sqlite3.connect(audit._db_path())) as db:
        return db.execute(
            "SELECT actor_name,action,target,outcome FROM audit_log WHERE module='settings' ORDER BY id"
        ).fetchall()


def test_first_migration_and_ordinary_save_survive_restart(config_path):
    mg.run()
    assert hs.load()[mg.FLAG] is True
    first = [("system", "save", mg.FLAG, "ok")]
    assert _events() == first
    hs.save({"bi_currency": "USD"})
    before = config_path.read_bytes()
    mg.run()
    assert _events() == first + [("system", "save", "bi_currency", "ok")]
    assert hs.load()["bi_currency"] == "USD" and config_path.read_bytes() == before


def test_migration_and_save_audit_contain_only_keys(config_path, caplog):
    caplog.set_level(logging.INFO)
    sentinel = "synthetic-sensitive-data"
    config_path.write_text(json.dumps({
        "apimart_key": sentinel, "ivyea_agent_token": sentinel, "mail_password": sentinel,
        "vision_api_key": sentinel, "vision_model": "custom",
    }), encoding="utf-8")
    mg.run()
    assert hs.load()["image_api_key"] == sentinel and hs.legacy()["apimart_key"] == sentinel
    assert hs.load()["vision_model"] == "custom"
    assert sentinel not in config_path.read_text(encoding="utf-8")
    hs.save({"ivyea_agent_token": sentinel, "mail_password": sentinel, "image_api_key": sentinel})
    mg.run()
    assert _events() == [
        ("system", "save", "image_api_key,image_base_url,image_model,models_migrated", "ok"),
        ("system", "save", "image_api_key,ivyea_agent_token,mail_password", "ok"),
    ]
    assert sentinel not in json.dumps(audit.query()) + caplog.text


def test_old_flag_does_not_create_missing_history(config_path):
    config_path.write_text(json.dumps({mg.FLAG: True, "image_model": "current"}), encoding="utf-8")
    before = config_path.read_bytes()
    audit.init_db()
    mg.run()
    assert config_path.read_bytes() == before and not _events()


def test_settings_patch_cannot_reset_or_forge_the_migration_flag():
    audit.init_db()
    mg.run()
    hs.save({mg.FLAG: False, "bi_currency": "USD"})
    assert hs.load()[mg.FLAG] is True
    mg.run()
    assert _events() == [("system", "save", mg.FLAG, "ok"), ("system", "save", "bi_currency", "ok")]


@pytest.mark.parametrize("data", [b'{"bi_currency":"USD"', b'[]', b'{"openai_api_key":"enc:v1:broken"}'])
def test_invalid_configuration_is_never_replaced(config_path, data, caplog):
    audit.init_db()
    config_path.write_bytes(data)
    mg.run()
    assert config_path.read_bytes() == data
    assert not _events() and caplog.records


def test_simultaneous_initialization_has_only_one_event(config_path):
    audit.init_db()
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait(timeout=10)
        mg.run()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        for future in futures:
            future.result(timeout=30)
    assert hs.load()[mg.FLAG] is True
    assert _events() == [("system", "save", mg.FLAG, "ok")]


def test_config_write_failure_does_not_audit_success(config_path, monkeypatch, caplog):
    audit.init_db()
    config_path.write_text("{}", encoding="utf-8")
    original = type(config_path).replace

    def deny(path, target):
        if target == config_path:
            raise PermissionError("synthetic-sensitive-data")
        return original(path, target)

    with monkeypatch.context() as scoped:
        scoped.setattr(type(config_path), "replace", deny)
        mg.run()
    assert not _events() and config_path.read_bytes() == b"{}"
    assert caplog.records and "synthetic-sensitive-data" not in caplog.text
    mg.run()
    assert _events() == [("system", "save", mg.FLAG, "ok")]


@pytest.mark.parametrize("fault", ["corrupt", "readonly", "insert"])
def test_audit_failure_is_diagnostic_and_never_reported_as_success(config_path, fault, caplog, monkeypatch):
    audit.init_db()
    config_path.write_bytes(b'{"image_model":"custom"}')
    db_path = audit._db_path()
    if fault == "corrupt":
        db_path.write_bytes(b"synthetic damaged SQLite")
    elif fault == "readonly":
        def readonly():
            db = sqlite3.connect(str(db_path), isolation_level=None)
            db.execute("PRAGMA query_only=ON")
            return db
        monkeypatch.setattr(audit, "_connect", readonly)
    else:
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("""
                CREATE TRIGGER fail BEFORE INSERT ON audit_log
                BEGIN SELECT RAISE(ABORT, 'synthetic-sensitive-data'); END
            """)
    mg.run()
    assert hs.load()["image_model"] == "custom"
    if fault == "corrupt":
        assert db_path.read_bytes() == b"synthetic damaged SQLite"
    else:
        assert not _events()
    assert "审计" in caplog.text and "synthetic-sensitive-data" not in caplog.text
    assert "models_migrated" in caplog.text
    assert config_path.read_bytes() == b'{"image_model":"custom"}'
    if fault == "insert":
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("DROP TRIGGER fail")
        mg.run()
        mg.run()
        assert _events() == [("system", "save", mg.FLAG, "ok")]


def test_ignored_audit_insert_does_not_mark_migration(config_path, caplog):
    audit.init_db()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("""
            CREATE TRIGGER refuse BEFORE INSERT ON audit_log
            BEGIN SELECT RAISE(IGNORE); END
        """)
    mg.run()
    assert "审计" in caplog.text and not _events() and not config_path.exists()


def test_commit_failure_after_file_replace_is_not_backfilled(monkeypatch, caplog):
    audit.init_db()
    connect = audit._connect

    def reject_commit():
        db = connect()

        def authorizer(action, arg, *unused):
            if action == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorizer)
        return db

    with monkeypatch.context() as scoped:
        scoped.setattr(audit, "_connect", reject_commit)
        mg.run()
    assert hs.load()[mg.FLAG] is True and not _events()
    assert "审计提交失败" in caplog.text
    mg.run()
    assert not _events()


@pytest.mark.parametrize("behaviour", ["IGNORE", "ABORT,'synthetic-sensitive-data'"])
def test_ordinary_audit_write_failure_is_diagnostic(config_path, caplog, behaviour):
    audit.init_db()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute(f"CREATE TRIGGER refuse BEFORE INSERT ON audit_log BEGIN SELECT RAISE({behaviour}); END")
    hs.save({"bi_currency": "USD"})
    assert hs.load()["bi_currency"] == "USD" and not _events()
    assert "审计写入失败" in caplog.text and "synthetic-sensitive-data" not in caplog.text


def test_brain_migration_respects_invalid_configuration(config_path, monkeypatch, caplog):
    data = b'{"bi_currency":"USD"'
    config_path.write_bytes(data)
    monkeypatch.setattr(secret_env, "get", lambda k, default="": "synthetic-sensitive-data" if k == "DEEPSEEK_API_KEY" else default)
    mg.run()
    assert not mg.adopt_brain(False)
    assert config_path.read_bytes() == data and not _events()
    assert "synthetic-sensitive-data" not in caplog.text


def test_damaged_unknown_observation_cannot_authorize_legacy_import(config_path, caplog):
    config_path.write_bytes(b'{"deepseek_api_key":"synthetic-sensitive-data"}')
    mg.run()
    before = config_path.read_bytes()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("DELETE FROM audit_log")
        db.commit()
        mg.run()
        assert audit.query()[0]["outcome"] == "unknown"
        db.execute("UPDATE audit_log SET detail=NULL")
        db.commit()
    caplog.clear()
    mg.run()
    assert not mg.adopt_brain(False)
    assert config_path.read_bytes() == before and not _events()
    assert "待核" in caplog.text and "synthetic-sensitive-data" not in caplog.text
