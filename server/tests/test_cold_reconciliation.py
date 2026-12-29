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


@pytest.mark.parametrize("table,field,value", [
    ("permissions", "enabled", None),
    ("dispatch", "status", None),
    ("dispatch", "status", "in_flight"),
    ("web_refresh", "enabled", None),
    ("web_refresh", "status", "future"),
    ("web_accounts", "saved", '{"web_refresh":[{"enabled":0,"status":"future"}]}'),
    ("web_accounts", "saved", '{"web_refresh":[{"enabled":null,"status":"idle"}]}'),
])
def test_incomplete_grant_state_cannot_enter_cold_copy(tmp_path, table, field, value):
    with state.db(True) as c:
        c.execute("INSERT INTO permissions(source,enabled) VALUES('source',0)")
        c.execute("INSERT INTO dispatch(id,status) VALUES('id','done')")
        c.execute("INSERT INTO web_refresh(scope,site,status) VALUES('performance','','idle')")
        c.execute("INSERT INTO web_accounts VALUES('source','old','a','{}')")
    writer.check_cold_members(tmp_path)
    with state.db(True) as c:
        c.execute(f"UPDATE {table} SET {field}=?", (value,))
    with pytest.raises(RuntimeError, match="自动刷新"):
        writer.check_cold_members(tmp_path)


@pytest.mark.parametrize("where", ["", "users/25"])
@pytest.mark.parametrize("fault", ["disappear", "older", "receipt", "deleted", "old_key", "rewind", "legacy",
                                   "changed_body", "legacy_body"])
def test_custody_requires_prior_history_receipts_and_tombstones(tmp_path, where, fault):
    import shutil
    prior, latest = tmp_path / "previous", tmp_path / "live"
    path = prior / where / "market_history.sqlite3"
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE market_history(id TEXT PRIMARY KEY, report TEXT NOT NULL DEFAULT 'body');
            INSERT INTO market_history(id) VALUES('legacy'),('edited'),('pruned');
            CREATE TABLE history_receipts(id TEXT PRIMARY KEY, version TEXT NOT NULL, previous TEXT);
            INSERT INTO history_receipts VALUES('edited','two','one'),('gone','v',NULL);
            CREATE TABLE history_legacy_keys(request TEXT PRIMARY KEY, id TEXT NOT NULL);
            INSERT INTO history_legacy_keys VALUES('original','gone');
            PRAGMA user_version=2;
        """)
    shutil.copytree(prior, latest)
    active = latest / where / path.name
    with closing(sqlite3.connect(active)) as db:
        db.executescript("""
            DELETE FROM market_history WHERE id='pruned';
            INSERT INTO history_receipts VALUES('pruned','v',NULL);
            UPDATE history_receipts SET version='three',previous='two' WHERE id='edited';
        """)
        writer.check_history_progress(prior, latest)
        if fault == "changed_body":
            db.execute("UPDATE history_receipts SET version='two',previous='one' WHERE id='edited'")
        if fault != "disappear":
            db.execute({
                "older": "PRAGMA user_version=0",
                "receipt": "DELETE FROM history_receipts WHERE id='edited'",
                "deleted": "INSERT INTO market_history(id) VALUES('gone')",
                "old_key": "UPDATE history_legacy_keys SET id='edited'",
                "rewind": "UPDATE history_receipts SET version='one',previous=NULL WHERE id='edited'",
                "legacy": "DELETE FROM market_history WHERE id='legacy'",
                "legacy_body": "UPDATE market_history SET report='old' WHERE id='legacy'",
                "changed_body": "UPDATE market_history SET report='old' WHERE id='edited'",
            }[fault])
            db.commit()
    if fault == "disappear":
        active.rename(active.with_suffix(".lost"))
    with pytest.raises(RuntimeError, match="历史"):
        writer.check_history_progress(prior, latest)


@pytest.mark.parametrize("name,table,field,denied,active", [
    ("desk", "nodes", "revoked_at", 120, None),
    ("mcp_tokens", "mcp_tokens", "revoked", 1, 0),
])
def test_sealing_cannot_undo_prior_device_or_token_revocation(tmp_path, name, table, field, denied, active):
    import shutil
    prior, latest = tmp_path / "previous", tmp_path / "live"
    prior.mkdir()
    filename = name + ".sqlite3"
    with closing(sqlite3.connect(prior / filename)) as db:
        db.execute(f"CREATE TABLE {table}(id TEXT PRIMARY KEY, token_hash TEXT, {field} REAL)")
        db.execute(f"INSERT INTO {table} VALUES('before','synthetic',?)", (denied,))
        db.commit()
    shutil.copytree(prior, latest)
    with closing(sqlite3.connect(latest / filename)) as db:
        db.execute(f"INSERT INTO {table} VALUES('another','new',?)", (active,))
        db.commit()
        writer.check_history_progress(prior, latest)
        db.execute(f"UPDATE {table} SET {field}=? WHERE id='before'", (active,))
        db.commit()
        with pytest.raises(RuntimeError, match="撤权"):
            writer.check_history_progress(prior, latest)


@pytest.mark.parametrize("where", ["", "users/25"])
@pytest.mark.parametrize("fault", ["metadata", "rewind", "fork", "gap", "receipt_only", "lost_chain", "partial_row"])
def test_cold_history_requires_a_continuous_edit_chain(tmp_path, monkeypatch, where, fault):
    import shutil
    from app.services import market_research as market

    prior, latest = tmp_path / "previous", tmp_path / "live"
    path = latest / where / "market_history.sqlite3"
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))
    args = {"id": "fixed", "mode": "keyword", "marketplace": "US", "query": "fixture", "ts": 123}

    def write(body, previous=None):
        return market.write_history(**args, report=body, expected_version=previous)["version"]

    first = write("1")
    second = write("2", first)
    third = write("3", second)
    shutil.copytree(latest, prior)
    if fault != "metadata":
        fourth = write("4", third)
        fifth = write("5", fourth)
        assert write("5", fourth) == fifth
    writer.check_history_progress(prior, latest)
    with closing(sqlite3.connect(path)) as db:
        # Deliberately emulate a same-privilege writer, including the new fence.
        db.create_function("ivyea_history_v2", 0, lambda: 2)
        db.create_function("ivyea_history_v2_bound", 0, lambda: 1)
        if fault == "metadata":
            db.execute("UPDATE market_history SET marketplace='CA'")
        elif fault == "partial_row":
            db.execute("UPDATE market_history SET report='1'")
        elif fault == "rewind":
            db.execute("UPDATE history_receipts SET version=?,previous=NULL", (first,))
        elif fault == "fork":
            db.execute("UPDATE history_receipts SET version='other',previous='unknown'")
        elif fault == "gap":
            db.execute("DELETE FROM history_edits WHERE version=?", (fourth,))
        elif fault == "receipt_only":
            db.execute("UPDATE history_receipts SET previous=?", (third,))
        else:
            db.execute("DROP TABLE history_edits")
        db.commit()
    with pytest.raises(RuntimeError, match="历史"):
        writer.check_history_progress(prior, latest)


def test_edit_chain_write_failure_rolls_back_the_entire_edit(tmp_path):
    from app.services import market_research as market, report_history
    args = {"id": "key", "mode": "keyword", "marketplace": "US", "query": "fixture", "ts": 123}
    before = market.write_history(**args, report="unchanged")
    with closing(market.history_connect()) as db:
        db.execute("CREATE TRIGGER skip BEFORE INSERT ON history_edits BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(report_history.HistoryUnavailable):
        market.write_history(**args, report="late", expected_version=before["version"])
    row, = market.list_history()
    assert row["report"] == "unchanged" and row["version"] == before["version"]


@pytest.mark.parametrize("fault", ["missing", "pruned", "rewritten", "unknown_as_ok"])
def test_cold_audit_events_must_survive_resealing(tmp_path, fault):
    import shutil
    prior, latest = tmp_path / "previous", tmp_path / "live"
    settings.data_dir = latest
    audit.init_db()
    audit.record("settings_recovery", "observed", outcome="unknown")
    audit.record("mcp", "token.revoke", target="synthetic")
    shutil.copytree(latest, prior)
    audit.record("settings", "save", target="synthetic")
    writer.check_history_progress(prior, latest)
    path = audit._db_path()
    if fault == "missing":
        path.rename(path.with_suffix(".lost"))
    else:
        with closing(sqlite3.connect(path)) as db:
            db.execute({
                "pruned": "DELETE FROM audit_log WHERE module='mcp'",
                "rewritten": "UPDATE audit_log SET target='other' WHERE module='mcp'",
                "unknown_as_ok": "UPDATE audit_log SET outcome='ok' WHERE module='settings_recovery'",
            }[fault])
            db.commit()
    with pytest.raises(RuntimeError, match="审计"):
        writer.check_history_progress(prior, latest)


@pytest.mark.parametrize("fault", ["reactivate", "reapprove", "lost_decision"])
def test_cold_offline_client_cannot_reopen_sealed_decisions(tmp_path, fault):
    import shutil
    from app.services.desk import store

    prior, latest = tmp_path / "previous", tmp_path / "live"
    settings.data_dir = latest
    node = store.add_node("synthetic")["node"]
    task = store.add_task("desk.ping", {}, node_id=node["id"])
    cid = store.add_confirm(task, {}, 30)
    assert store.revoke_node(node["id"])
    shutil.copytree(latest, prior)
    store.add_node("new")
    writer.check_history_progress(prior, latest)
    with closing(sqlite3.connect(latest / "desk.sqlite3")) as db:
        if fault == "reactivate":
            db.execute("UPDATE tasks SET status='queued',cancel=0 WHERE id=?", (task,))
        elif fault == "reapprove":
            db.execute("UPDATE confirms SET decision='approve' WHERE id=?", (cid,))
        else:
            db.execute("DELETE FROM confirms WHERE id=?", (cid,))
        db.commit()
    with pytest.raises(RuntimeError, match="任务|确认"):
        writer.check_history_progress(prior, latest)


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("operation", ["read", "edit", "delete", "startup", "seal"])
def test_inconsistent_report_cannot_be_adopted_even_in_a_new_user_store(tmp_path, monkeypatch, edited, operation):
    from app.services import market_research as market, report_history

    old, live = tmp_path / "old", tmp_path / "live"
    old.mkdir()
    path = live / "users" / "new" / "market_history.sqlite3"
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(market, "history_db_path", lambda: str(path))
    args = {"id": "fixed", "mode": "keyword", "marketplace": "US", "query": "fixture", "ts": 123}
    v = market.write_history(**args, report="first")["version"]
    if edited:
        v = market.write_history(**args, report="current", expected_version=v)["version"]
    writer.check_history_progress(old, live)
    with closing(sqlite3.connect(path)) as db:
        # Deliberately emulate a same-privilege writer, including the new fence.
        db.create_function("ivyea_history_v2", 0, lambda: 2)
        db.create_function("ivyea_history_v2_bound", 0, lambda: 1)
        db.execute("UPDATE market_history SET report='stale'")
        db.commit()
        if operation == "seal":
            with pytest.raises(RuntimeError, match="历史"):
                writer.check_history_progress(old, live)
        else:
            with pytest.raises(report_history.HistoryUnavailable):
                if operation == "read":
                    market.list_history()
                elif operation == "edit":
                    market.write_history(**args, report="overwrite", expected_version=v)
                elif operation == "delete":
                    market.delete_history("fixed", v)
                else:
                    report_history.protect_existing(live)
        assert db.execute("SELECT report FROM market_history").fetchall() == [("stale",)]
        assert db.execute("SELECT version FROM history_receipts").fetchall() == [(v,)]


def test_creation_receipt_never_acknowledges_a_changed_insert(tmp_path):
    from app.services import market_research as market, report_history

    with closing(market.history_connect()) as db:
        db.execute("CREATE TRIGGER rewrite AFTER INSERT ON market_history BEGIN "
                   "UPDATE market_history SET report='wrong' WHERE id=NEW.id; END")
        with pytest.raises(report_history.HistoryUnavailable):
            market.write_history(id="fixed", mode="keyword", query="fixture", marketplace="US", ts=123, report="new")
        assert not db.execute("SELECT 1 FROM market_history").fetchall()


def test_ordinary_audit_cannot_turn_unknown_into_success_or_remove_a_prior_receipt(caplog):
    audit.init_db()
    audit.record("desk", "revoked", target="synthetic")
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("CREATE TRIGGER mutate AFTER INSERT ON audit_log BEGIN "
                   "DELETE FROM audit_log WHERE id<NEW.id; UPDATE audit_log SET outcome='ok' WHERE id=NEW.id; END")
        audit.record("desk", "received", outcome="unknown")
    assert [(e["action"], e["outcome"]) for e in audit.query()] == [("revoked", "ok")]
    assert "审计写入失败" in caplog.text


@pytest.mark.parametrize("fault", ["delete", "rewrite", "unknown"])
def test_sealed_client_steps_and_known_decisions_required(tmp_path, fault):
    import shutil
    from app.services.desk import store

    old, live = tmp_path / "old", tmp_path / "live"
    settings.data_dir = live
    nid = store.add_node("fixture")["node"]["id"]
    task = store.add_task("desk.ping", {}, node_id=nid)
    store.add_step(task, {"kind": "intent"})
    store.add_confirm(task, {}, 30)
    assert store.revoke_node(nid)
    shutil.copytree(live, old)
    writer.check_cold_writers(live)
    writer.check_history_progress(old, live)
    with closing(sqlite3.connect(live / "desk.sqlite3")) as db:
        db.execute({
            "delete": "DELETE FROM steps",
            "rewrite": "UPDATE steps SET body='{}'",
            "unknown": "UPDATE confirms SET decision='future'",
        }[fault])
        db.commit()
    if fault == "unknown":
        with pytest.raises(RuntimeError, match="任务"):
            writer.check_cold_writers(live)
    else:
        with pytest.raises(RuntimeError, match="步骤"):
            writer.check_history_progress(old, live)


def test_old_client_cannot_collect_or_grant_approval_after_member_scope_expires(monkeypatch):
    import asyncio
    import time
    from app.services.desk import service, store

    node = store.add_node("fixture")["node"]
    kind = "member.sellersprite"
    service.hello(node, {"types": [kind], "member_scopes": ["sellersprite:keyword:US"]})
    expires = int(time.time()) + 60
    params = {"query": "lamp", "site": "US", "kind": "keyword", "expires": expires}
    pending = []
    for _ in range(2):
        task = service.create(kind, params, node_id=node["id"])["id"]
        assert service._claim(node)["id"] == task
        service.report(node, task, "start", {})
        cid = service.report(node, task, "confirm", {"timeout_s": 600})["confirm_id"]
        pending.append((task, cid))
    task, cid = pending[0]
    assert service.decide(cid, True, "fixture")["decision"] == "approve"
    monkeypatch.setattr(time, "time", lambda: expires)
    result = asyncio.run(service.wait_confirm(node, task, cid, 0))
    assert result["cancel"] and result["decision"] != "approve"
    assert store.get_task(task)["status"] == "expired"
    assert store.get_confirm(cid)["decision"] == "approve"
    with pytest.raises(service.DeskError) as exc:
        service.decide(pending[1][1], True, "fixture")
    assert exc.value.status == 409
    assert store.get_confirm(pending[1][1])["decision"] != "approve"


def test_asin_detail_rejects_changed_analysis_metadata_and_keeps_the_projection(tmp_path, monkeypatch):
    from app.routers.asin import _analyses
    from app.services import deep_analysis, report_history

    path = tmp_path / "deep_analysis_history.sqlite3"
    monkeypatch.setattr(deep_analysis, "history_db_path", lambda: str(path))
    asin = "B0TEST0001"
    deep_analysis.save_history(entry_id="one", tool="keyword", title="current", query=asin, ts=100, report="fixture")
    assert _analyses(asin) == [{"id": "one", "tool": "keyword", "title": "current",
                                "query": asin, "country": "US", "ts": 100}]
    with closing(sqlite3.connect(path)) as db:
        # Deliberately emulate a same-privilege writer, including the new fence.
        db.create_function("ivyea_history_v2", 0, lambda: 2)
        db.create_function("ivyea_history_v2_bound", 0, lambda: 1)
        db.execute("UPDATE deep_history SET title='stale'")
        db.commit()
    with pytest.raises(report_history.HistoryUnavailable):
        _analyses(asin)


def test_pre_digest_uuid_remains_valid_through_its_first_verified_edit(tmp_path):
    from app.services import market_research as market

    args = {"id": "fixed", "mode": "keyword", "query": "fixture", "marketplace": "US", "ts": 123}
    market.write_history(**args, report="legacy")
    token = "a" * 32
    with closing(market.history_connect()) as db:
        # Deliberately emulate a same-privilege writer, including the new fence.
        db.create_function("ivyea_history_v2", 0, lambda: 2)
        db.create_function("ivyea_history_v2_bound", 0, lambda: 1)
        db.execute("UPDATE history_receipts SET version=?", (token,))
    assert market.write_history(**args, report="legacy") == {"id": "fixed", "version": token, "status": "replayed"}
    current = market.write_history(**args, report="current", expected_version=token)
    assert current["version"] != token and current["status"] == "updated"
    assert market.list_history()[0]["report"] == "current"


def test_cold_confirmation_compatibility_never_grants_or_replays_a_denial(tmp_path):
    from app.services.desk import service, store

    node = store.add_node("fixture")["node"]
    task = store.add_task("desk.ping", {}, node_id=node["id"])
    cid = store.add_confirm(task, {}, 30)
    assert store.revoke_node(node["id"])
    with closing(sqlite3.connect(tmp_path / "desk.sqlite3")) as db:
        for decision in ("approve", "reject", "timeout", "cancelled", "no"):
            db.execute("UPDATE confirms SET decision=?", (decision,))
            db.commit()
            writer.check_cold_writers(tmp_path)
            assert store.get_confirm(cid)["decision"] == decision
            with pytest.raises(service.DeskError) as err:
                service._answer(node, task, cid)
            assert err.value.status == 401
            assert store.get_task(task)["status"] == "cancelled"
        for decision in (None, "", "pending", "yes", "NO", "no ", "expired"):
            db.execute("UPDATE confirms SET decision=?", (decision,))
            db.commit()
            with pytest.raises(RuntimeError, match="任务"):
                writer.check_cold_writers(tmp_path)
