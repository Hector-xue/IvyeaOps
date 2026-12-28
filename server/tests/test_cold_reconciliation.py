"""Cold admission, outstanding authorizations and settings recovery. Synthetic data only."""
from contextlib import closing
import json
import sqlite3

import pytest

from app.core import audit, hub_settings, settings_migrate, writer
from app.core.config import settings
from app.services import lingxing_service
from app.services.data_gateway import shop, state


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)


@pytest.mark.parametrize("status", [
    "reviewing", "awaiting_human", "executing", "reverting", "uncertain", "desktop_pending", None, "unrecognized",
])
def test_lingxing_ticket_must_be_reconciled_before_moving(tmp_path, status):
    lingxing_service.init_db()
    with closing(lingxing_service.connect()) as db:
        db.execute("INSERT INTO lingxing_op_ticket(id,status) VALUES('fixture',?)", (status,))
        db.commit()
        with pytest.raises(RuntimeError, match="任务"):
            writer.check_cold_writers(tmp_path)
        assert db.execute("SELECT status FROM lingxing_op_ticket").fetchall() == [(status,)]
        db.execute("UPDATE lingxing_op_ticket SET status='reconciled'")
        db.commit()
        writer.check_cold_writers(tmp_path)


def test_legacy_lingxing_cache_and_final_tickets_can_move(tmp_path):
    with closing(lingxing_service.connect()) as db:
        db.execute("CREATE TABLE cache(key TEXT PRIMARY KEY)")
        db.commit()
    writer.check_cold_writers(tmp_path)
    lingxing_service.init_db()
    with closing(lingxing_service.connect()) as db:
        for status in ("rolled_back", "executed", "guardrail_blocked", "rejected", "review_rejected", "failed"):
            db.execute("INSERT INTO lingxing_op_ticket(id,status) VALUES(?,?)", (status, status))
        db.commit()
    writer.check_cold_writers(tmp_path)


@pytest.mark.parametrize("token", ["", "synthetic-key"])
def test_shop_bridge_must_be_removed_even_without_a_browser_grant(tmp_path, token):
    shop.configure(enabled=True, endpoint="http://127.0.0.1:18777/shop", token=token)
    active = shop.revision()
    assert active
    with pytest.raises(RuntimeError, match="接口"):
        writer.check_cold_members(tmp_path)
    assert shop.revision() == active
    shop.configure(enabled=False, endpoint="", token="")
    assert shop.revision() == ""
    writer.check_cold_members(tmp_path)


def test_pending_web_ad_ticket_must_be_closed_before_cold_upgrade(tmp_path):
    with state.db(True) as c:
        c.execute("INSERT INTO web_ad_tasks(id,rev,signature,candidate,status) VALUES('id','r','s','{}','pending')")
    with pytest.raises(RuntimeError, match="工单"):
        writer.check_cold_members(tmp_path)
    with state.db(True) as c:
        c.execute("UPDATE web_ad_tasks SET status='cancelled'")
    writer.check_cold_members(tmp_path)


@pytest.mark.parametrize("operation", [
    "DELETE FROM audit_log WHERE id=NEW.id",
    "UPDATE audit_log SET target='wrong' WHERE id=NEW.id",
])
def test_post_insert_mutation_cannot_prune_unconfirmed_receipts(operation):
    hub_settings._path().write_text('{"models_migrated":true}', encoding="utf-8")
    audit.init_db()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute(f"CREATE TRIGGER changed AFTER INSERT ON audit_log BEGIN {operation}; END")
        hub_settings.save({"bi_currency": "EUR"})
        hub_settings.save({"bi_currency": "GBP"})
        settings_migrate.run()
        records = json.loads(hub_settings._path().read_bytes())["_settings_receipts"]
        assert len(records) == 2
        assert db.execute("SELECT COUNT(*) FROM audit_log").fetchone() == (0,)
        db.execute("DROP TRIGGER changed")
    settings_migrate.run()
    settings_migrate.run()
    assert hub_settings.get("bi_currency") == "GBP"
    events = audit.query()
    assert len(events) == 2
    assert {row["request_id"] for row in events} == {row["id"] for row in records}
    assert all(row["outcome"] == "unknown" and row["module"] == "settings_recovery" for row in events)


def test_migration_never_publishes_if_insert_was_silently_undone():
    before = b'{"bi_currency":"EUR"}'
    hub_settings._path().write_bytes(before)
    audit.init_db()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("CREATE TRIGGER changed AFTER INSERT ON audit_log BEGIN DELETE FROM audit_log WHERE id=NEW.id; END")
        settings_migrate.run()
        assert hub_settings._path().read_bytes() == before
        assert not audit.query()
        db.execute("DROP TRIGGER changed")
    settings_migrate.run()
    settings_migrate.run()
    saved = json.loads(hub_settings._path().read_bytes())
    row, = audit.query()
    assert saved["models_migrated"] and row["request_id"] == saved["_migration_receipt"]["id"]
    assert row["outcome"] == "ok"


def test_submitted_ticket_requires_matching_terminal_native_receipt(tmp_path):
    with state.db(True) as c:
        c.execute("INSERT INTO web_ad_tasks(id,rev,signature,candidate,status,native) "
                  "VALUES('web','r','s','{}','submitted','receipt')")
    with pytest.raises(RuntimeError, match="工单"):
        writer.check_cold_members(tmp_path)
    lingxing_service.init_db()
    with closing(lingxing_service.connect()) as db:
        db.execute("INSERT INTO lingxing_op_ticket(id,status,source) VALUES('receipt','executed','warehouse:other')")
        db.commit()
        with pytest.raises(RuntimeError, match="工单"):
            writer.check_cold_members(tmp_path)
        db.execute("UPDATE lingxing_op_ticket SET source='warehouse:web',status='uncertain'")
        db.commit()
        with pytest.raises(RuntimeError, match="工单"):
            writer.check_cold_members(tmp_path)
        db.execute("UPDATE lingxing_op_ticket SET status='reconciled'")
        db.commit()
    writer.check_cold_members(tmp_path)


@pytest.mark.parametrize("status", [None, "unknown", "preview", "sent"])
def test_unconfirmed_order_not_migrated(tmp_path, status):
    with closing(sqlite3.connect(tmp_path / "commerce.sqlite3")) as db:
        db.execute("CREATE TABLE orders(status TEXT, expires REAL)")
        db.execute("INSERT INTO orders VALUES(?,4102444800)", (status,))
        db.commit()
        with pytest.raises(RuntimeError, match="任务"):
            writer.check_cold_writers(tmp_path)
        db.execute("UPDATE orders SET status='preview',expires=0")
        db.commit()
    writer.check_cold_writers(tmp_path)


def test_stale_configuration_cannot_start_a_second_migration(caplog):
    before = b'{"bi_currency":"USD"}'
    hub_settings._path().write_bytes(before)
    settings_migrate.run()
    assert len(audit.query()) == 1
    hub_settings._path().write_bytes(before)
    settings_migrate.run()
    assert hub_settings._path().read_bytes() == before and len(audit.query()) == 1
    assert "状态待核" in caplog.text


def test_changed_migration_key_list_is_not_verified(caplog):
    settings_migrate.run()
    before = hub_settings._path().read_bytes()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("UPDATE audit_log SET target='bi_currency,models_migrated'")
        db.commit()
    caplog.clear()
    settings_migrate.run()
    assert "状态待核" in caplog.text
    assert hub_settings._path().read_bytes() == before and len(audit.query()) == 1


def test_managed_launch_cannot_reinitialize_an_empty_volume(tmp_path, monkeypatch):
    root = tmp_path / "lost"
    monkeypatch.setenv("IVYEA_OPS_CUSTODY_DIR", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="受管安装"):
        with writer.lease(root):
            pytest.fail("missing register allowed fresh installation")
    assert not (root / ".ivyea-writer").exists()
    assert not writer._anchor(root).exists()


@pytest.mark.parametrize("status", ["running", "unknown", "pending", "partial", "timeout", "future", None])
def test_cold_upgrade_rejects_outstanding_schedule_receipts(tmp_path, status):
    with closing(sqlite3.connect(tmp_path / "schedules.sqlite3")) as db:
        db.executescript("""
            CREATE TABLE scheduled_tasks(enabled INTEGER);
            INSERT INTO scheduled_tasks VALUES(0);
            CREATE TABLE scheduled_runs(status TEXT);
            INSERT INTO scheduled_runs VALUES('done'),('error'),('stopped'),('skipped');
        """)
        writer.check_cold_writers(tmp_path)
        db.execute("INSERT INTO scheduled_runs VALUES(?)", (status,))
        db.commit()
        with pytest.raises(RuntimeError, match="任务"):
            writer.check_cold_writers(tmp_path)
        assert db.execute("SELECT status FROM scheduled_runs ORDER BY rowid DESC LIMIT 1").fetchone() == (status,)


@pytest.mark.parametrize("old", [True, False])
def test_interrupted_run_is_not_a_confirmed_failure(tmp_path, old):
    from app.services import schedules

    schedules.init_db()
    with schedules._conn() as db:
        db.execute("INSERT INTO scheduled_runs(id,task_id,started) VALUES('synthetic','inactive',1)")
    assert schedules.recover_interrupted() == 1
    if old:
        with schedules._conn() as db:
            db.execute("UPDATE scheduled_runs SET error='服务重启，这次没跑完。再跑一次即可。'")
    with pytest.raises(RuntimeError, match="任务"):
        writer.check_cold_writers(tmp_path)
    assert schedules.get_run("synthetic")["status"] == "error"
