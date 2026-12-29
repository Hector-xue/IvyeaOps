"""Synthetic histories and receipts. No UID change, deployment or real credentials."""
from contextlib import closing
from pathlib import Path
import runpy
import shutil
import sqlite3
import sys

from fastapi.testclient import TestClient
import pytest

from app.core import audit, config, history_heads, risk_audit, security, writer
from app.services import market_research as market, mcp_tokens


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(config.settings, "data_dir", root)
    monkeypatch.delenv("IVYEA_OPS_CONTROL_DIR", raising=False)
    db = root / "users" / "42" / "market_history.sqlite3"
    db.parent.mkdir(parents=True)
    monkeypatch.setattr(market, "history_db_path", lambda: str(db))
    with writer.lease(root):
        market.write_history(id="one", mode="keyword", query="x", marketplace="US", ts=1, report="first")
        with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(tmp_path / "before")) as copy:
            source.backup(copy)
        market.delete_history("one")
    return root, db, writer._anchor(root).with_suffix(".history")


def test_enrollment_requires_current_commit_and_complete_file_set(fresh, tmp_path):
    root, db, ledger = fresh
    history_heads.verify_enrollment(root, ledger)
    with pytest.raises(RuntimeError, match="不一致"):
        history_heads.verify_enrollment(root, tmp_path / "missing")
    shutil.copyfile(tmp_path / "before", db)
    with pytest.raises(RuntimeError, match="不一致"):
        history_heads.verify_enrollment(root, ledger)
    db.rename(tmp_path / "removed")
    with pytest.raises(RuntimeError, match="缺失"):
        history_heads.verify_enrollment(root, ledger)


def test_unmarked_legacy_enrollment_needs_no_new_ledger(tmp_path):
    with closing(sqlite3.connect(tmp_path / "market_history.sqlite3")) as db:
        db.execute("CREATE TABLE market_history(id TEXT PRIMARY KEY)")
    history_heads.verify_enrollment(tmp_path, tmp_path / "none")


def test_enrollment_requires_bound_control_file_outside_source(fresh, monkeypatch):
    root, db, ledger = fresh
    script = Path(__file__).resolve().parents[2] / "scripts/stage_upgrade.py"
    review = runpy.run_path(str(script))["enrollment_control"]
    # Only simulate the root-owned ancestors in this unprivileged fixture.
    inspected = []
    monkeypatch.setitem(review.__globals__, "trusted", inspected.append)
    uid = root.stat().st_uid
    entries = {Path(".ivyea-writer"): ()}
    assert ledger.parent == root.parent and ledger.is_file()
    with writer.lease(root):
        assert (root / ".ivyea-writer").read_bytes() == writer._anchor(root).read_bytes()
    if sys.platform == "win32":
        # A native SID is a valid local binding, never a POSIX custodian identity.
        assert (root / ".ivyea-writer").read_bytes().startswith(b"fresh-v3 S-1-")
        with pytest.raises(RuntimeError, match="untrusted control parent|installation binding mismatch"):
            review(root, entries, uid)
    else:
        assert review(root, entries, uid)[:2] == (ledger, ledger.stat().st_size)
    assert inspected == [root.parent]
    with pytest.raises(RuntimeError, match="without installation binding"):
        review(root, {}, uid)
    writer._anchor(root).write_text("wrong")
    with pytest.raises(RuntimeError, match="安装身份或数据代次不符"), writer.lease(root):
        pytest.fail("writer accepted a replaced installation control")
    if sys.platform != "win32":
        with pytest.raises(RuntimeError, match="control mismatch"):
            review(root, entries, uid)


def test_running_admin_can_retry_only_pending_projection(tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    assert audit._db_path().parent == mcp_tokens._db().parent == tmp_path
    origin = "http://localhost:8001"
    monkeypatch.setattr("app.main._ALLOWED", {origin})
    audit.init_db()
    mcp_tokens.init_db()
    url = "/api/admin/audit/retry"
    with closing(TestClient(app, headers={"Origin": origin})) as client:
        assert client.post(url).status_code in (401, 403)
        monkeypatch.setitem(app.dependency_overrides, security.require_admin, lambda: "admin")
        with monkeypatch.context() as fault:
            fault.setattr(risk_audit, "flush", lambda *args, **kwargs: None)
            issued = mcp_tokens.issue("synthetic")
            assert mcp_tokens.revoke(issued["id"])
            blocked = client.post(url)
            assert blocked.status_code == 409 and blocked.json()["pending_projection"] == 2
        for _ in range(2):
            assert client.post(url).json() == {"ok": True, "pending_projection": 0}
        assert mcp_tokens.peek(issued["token"]) is None
        assert len(audit.query(module="mcp")) == 2
        monkeypatch.setattr(risk_audit, "pending", lambda: None)
        assert client.post(url).status_code == 503


@pytest.mark.parametrize("missing", ["risk_events", "risk_pending"])
def test_missing_receipt_table_is_not_an_empty_queue(tmp_path, monkeypatch, missing):
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    assert audit._db_path().parent == mcp_tokens._db().parent == tmp_path
    audit.init_db()
    mcp_tokens.init_db()
    mcp_tokens.issue("synthetic")
    with closing(mcp_tokens._connect()) as db:
        db.execute(f"DROP TABLE {missing}")
    assert risk_audit.retry_projection() is None
    with pytest.raises(sqlite3.IntegrityError, match="缺失"):
        mcp_tokens.issue("another")
    with pytest.raises(RuntimeError, match="结构异常"):
        risk_audit.check_projection(tmp_path)
    assert len(mcp_tokens.listing()) == 1
