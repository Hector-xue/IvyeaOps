"""Audit failures must not erase evidence of ordinary settings writes."""
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app.core import audit, hub_settings as hs, obs, settings_migrate as mg
from app.core.config import settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    hs._path().write_text('{"models_migrated":true}', encoding="utf-8")
    audit.init_db()


def deny_commit(monkeypatch):
    connect = audit._connect

    def opened():
        db = connect()

        def authorize(code, arg, *args):
            if code == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        return db

    monkeypatch.setattr(audit, "_connect", opened)


def receipts():
    return json.loads(hs._path().read_bytes())["_settings_receipts"]


def test_commit_denied_then_second_save_and_interrupted_recovery(monkeypatch, caplog):
    marker = "synthetic-private-data"
    with monkeypatch.context() as blocked:
        deny_commit(blocked)
        hs.save({"image_api_key": marker, "bi_currency": "USD"})
        hs.save({"bi_currency": "EUR"})
        assert hs.get("image_api_key") == marker and hs.get("bi_currency") == "EUR"
        assert not audit.query()
        before = hs._path().read_bytes()
        mg.run()
        assert not audit.query()
    saved = receipts()
    assert len(saved) == 2 and saved[0]["id"] != saved[1]["id"]
    assert "审计写入失败" in caplog.text
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: mg.run(), range(2)))
    mg.run()
    assert hs._path().read_bytes() == before
    rows = audit.query()
    assert len(rows) == 2
    for event, receipt in zip(reversed(rows), saved):
        assert (event["module"], event["action"], event["outcome"]) == ("settings_recovery", "observed", "unknown")
        assert event["request_id"] == receipt["id"] and event["ts"] >= receipt["started"]
        assert json.loads(event["detail"]) == receipt
    assert marker not in json.dumps(rows) + caplog.text + before.decode()
    assert "_settings_receipts" not in hs.visible()
    hs.save({"bi_currency": "JPY", "_settings_receipts": saved})
    assert len(receipts()) == 1 and receipts()[0]["id"] not in {r["id"] for r in saved}
    mg.run()
    assert len(audit.query()) == 3 and len(audit.query(module="settings")) == 1
    assert hs.get("bi_currency") == "JPY"


def test_process_exit_between_replace_and_audit_and_another_save(tmp_path):
    code = """
import os
from app.core import hub_settings as hs
persist = hs._persist
def interrupt(values):
    persist(values)
    os._exit(27)
hs._persist = interrupt
hs.save({"bi_currency":"EUR"})
"""
    env = dict(os.environ, IVYEA_OPS_DATA_DIR=str(tmp_path))
    assert subprocess.call([sys.executable, "-B", "-c", code], env=env) == 27
    assert hs.get("bi_currency") == "EUR" and not audit.query()
    token = obs.REQUEST_ID.set("cafe1234")
    try:
        hs.save({"image_model": "different"})
    finally:
        obs.REQUEST_ID.reset(token)
    mg.run()
    rows = audit.query()
    assert len(rows) == 2
    assert rows[0]["request_id"] == "cafe1234" and rows[0]["outcome"] == "ok"
    assert rows[1]["target"] == "bi_currency" and rows[1]["outcome"] == "unknown"
    assert hs.get("bi_currency") == "EUR"
    assert json.loads(rows[0]["detail"]) == receipts()[0]


@pytest.mark.parametrize("refuse", ["IGNORE", "ABORT,'synthetic-private-data'"])
def test_missing_insert_during_two_saves_and_restart(refuse, caplog):
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute(f"CREATE TRIGGER bad BEFORE INSERT ON audit_log BEGIN SELECT RAISE({refuse}); END")
        hs.save({"bi_currency": "USD"})
        hs.save({"bi_currency": "GBP"})
        mg.run()
        assert not audit.query()
        db.execute("DROP TRIGGER bad")
    mg.run()
    mg.run()
    assert hs.get("bi_currency") == "GBP" and len(audit.query(module="settings_recovery")) == 2
    assert not audit.query(module="settings") and "synthetic-private-data" not in caplog.text


def test_replace_denied_does_not_leave_a_false_receipt(monkeypatch):
    before = hs._path().read_bytes()

    def fail(*args):
        raise OSError("synthetic")

    with monkeypatch.context() as scoped:
        scoped.setattr(type(hs._path()), "replace", fail)
        with pytest.raises(OSError):
            hs.save({"bi_currency": "USD"})
    mg.run()
    assert hs._path().read_bytes() == before and not audit.query()


def test_invalid_receipt_cannot_be_published_as_audit_or_silently_overwritten(caplog):
    bad = {"id": "f" * 32, "keys": ["synthetic-private-data"], "started": 1}
    data = json.dumps({"models_migrated": True, "_settings_receipts": [bad]}).encode()
    hs._path().write_bytes(data)
    mg.run()
    with pytest.raises(ValueError):
        hs.save({"bi_currency": "USD"})
    assert hs._path().read_bytes() == data
    assert not audit.query() and "synthetic-private-data" not in caplog.text


def test_conflicting_snapshot_preserves_receipt_and_no_second_event(caplog):
    hs.save({"bi_currency": "GBP"})
    data = json.loads(hs._path().read_bytes())
    receipt = data["_settings_receipts"][0]
    receipt["started"] += 5
    hs._path().write_text(json.dumps(data), encoding="utf-8")
    mg.run()
    assert not audit.query(module="settings_recovery")
    hs.save({"image_model": "different"})
    assert receipts()[0] == receipt and len(receipts()) == 2
    assert len(audit.query(module="settings")) == 2 and "审计写入失败" in caplog.text


def test_disk_failure_after_replace_only_reports_unknown(monkeypatch):
    publish = hs._publish_json

    def uncertain(*args):
        publish(*args)
        raise OSError("synthetic-io-error")

    with monkeypatch.context() as scoped:
        scoped.setattr(hs, "_publish_json", uncertain)
        with pytest.raises(OSError):
            hs.save({"bi_currency": "EUR"})
    assert hs.get("bi_currency") == "EUR" and not audit.query()
    mg.run()
    mg.run()
    rows = audit.query()
    assert len(rows) == 1 and rows[0]["outcome"] == "unknown"
    assert rows[0]["request_id"] == receipts()[0]["id"]


def test_unrelated_request_id_does_not_mask_missing_migration_event():
    receipt = {"id": "1" * 32, "started": 1}
    hs._path().write_text(json.dumps({"models_migrated": True, "_migration_receipt": receipt}), encoding="utf-8")
    token = obs.REQUEST_ID.set(receipt["id"])
    try:
        hs.save({"bi_currency": "GBP"})
    finally:
        obs.REQUEST_ID.reset(token)
    mg.run()
    mg.run()
    rows = audit.query(module="settings_recovery")
    assert len(rows) == 1 and rows[0]["target"] == "models_migrated"
    assert rows[0]["outcome"] == "unknown" and rows[0]["request_id"] == receipt["id"]


@pytest.mark.parametrize("with_supported", [False, True])
def test_retired_fields_are_listed_but_never_audited_as_applied(with_supported):
    hs._path().write_text(json.dumps({"models_migrated": True, "assistant_api_key": "legacy-value"}), encoding="utf-8")
    updates = {"assistant_api_key": "new-sensitive-value"}
    if with_supported:
        updates["bi_currency"] = "GBP"
    hs.save(updates)
    assert hs.legacy()["assistant_api_key"] == "legacy-value"
    if with_supported:
        assert hs.get("bi_currency") == "GBP"
    mg.run()
    mg.run()
    event, = audit.query()
    assert event["outcome"] == ("partial" if with_supported else "ignored")
    assert "assistant_api_key" in event["target"]
    proof = json.loads(event["detail"])
    assert proof == receipts()[0]
    assert proof["keys"] == (["bi_currency"] if with_supported else [])
    assert proof["ignored"] == ["assistant_api_key"]
    assert "legacy-value" not in json.dumps(event) and "new-sensitive-value" not in json.dumps(event)


def test_retired_fields_still_identified_during_recovery(monkeypatch):
    with monkeypatch.context() as blocked:
        deny_commit(blocked)
        hs.save({"assistant_api_key": "synthetic", "bi_currency": "EUR"})
    assert not audit.query()
    mg.run()
    mg.run()
    recovered, = audit.query()
    assert recovered["outcome"] == "unknown" and recovered["module"] == "settings_recovery"
    detail = json.loads(recovered["detail"])
    assert detail["keys"] == ["bi_currency"] and detail["ignored"] == ["assistant_api_key"]
    hs.save({"bi_currency": "GBP"})
    assert len(receipts()) == 1
