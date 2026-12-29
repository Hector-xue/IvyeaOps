"""Offline reconciliation never binds a pre-upgrade snapshot to a current credential."""
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing

import pytest

DAY = "2026-01-12"
NONCE = "ab" * 32


@pytest.fixture
def case(tmp_path, monkeypatch):
    from app.services.bi import legacy_review as review

    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    copy = folder / "archive.sqlite3"
    authority = tmp_path / "policy"
    authority.mkdir(mode=0o700)
    approval = authority / "legacy-review.json"
    monkeypatch.setattr(review, "_APPROVAL", approval)
    uid = getattr(os, "getuid", lambda: 12)()
    monkeypatch.setattr(review, "_AUTHORITY", uid)
    monkeypatch.setattr(review, "_operator", lambda: uid)
    monkeypatch.setattr(review.secrets, "token_hex", lambda *_: NONCE)
    monkeypatch.setattr("builtins.input", lambda *_: "")
    # Cross-platform contract checks below exercise the reader. POSIX owner checks run on POSIX.
    if os.name != "posix":
        monkeypatch.setattr(review, "_check_permissions", lambda *a: None)
    with closing(sqlite3.connect(copy)) as conn, conn:
        conn.executescript("""
          CREATE TABLE bi_stores(sid INTEGER PRIMARY KEY, country TEXT, name TEXT);
          CREATE TABLE bi_sync_days(sid INTEGER, day TEXT, currency TEXT, status TEXT, rows INTEGER);
          CREATE TABLE bi_asin_daily(day TEXT, sid INTEGER, asin TEXT, currency TEXT, amount REAL,
              volume REAL, order_items REAL, spend REAL, ad_sales_amount REAL);
          INSERT INTO bi_stores VALUES (41,'US','same'),(42,'DE','same');
          INSERT INTO bi_sync_days VALUES (41,'2026-01-12','USD','ok',2);
          INSERT INTO bi_asin_daily VALUES
            ('2026-01-12',41,'B000000001','USD',480,20,16,36,120),
            ('2026-01-12',41,'B000000002','USD',0,0,0,0,0),
            ('2026-01-12',42,'B000000001','EUR',323,1,1,1,5),
            ('2026-01-13',41,'B000000001','USD',333,1,1,1,5);
        """)
    original = copy.read_bytes()
    proof = {
        "purpose": "offline-bi-v1", "nonce": NONCE, "uid": uid, "expires": int(time.time()) + 180,
        "recipient": "archive-admin", "source": "lingxing-api", "account": "source-01",
        "evidence": "ledger-012", "sid": 41, "site": "US", "day": DAY, "currency": "USD",
        "sha256": hashlib.sha256(original).hexdigest(),
        "rows": {"B000000001": [480, 20, 16, 36, 120], "B000000002": [0, 0, 0, 0, 0]},
    }

    def run(**kwargs):
        approval.write_text(json.dumps({**proof, **kwargs}))
        approval.chmod(0o600)
        return review.reconcile(copy)

    yield copy, proof, run, review
    assert copy.read_bytes() == original


def test_offline_operator_only_supported_on_protected_host():
    from app.services.bi import legacy_review
    if os.name == "posix":
        assert legacy_review._operator() == os.getuid()
    else:
        with pytest.raises(PermissionError):
            legacy_review._operator()


def test_offline_reconciliation_does_not_grant_live_access(case):
    copy, proof, run, _ = case
    out = run()
    assert out.parent == copy.parent
    if os.name == "posix":
        assert out.stat().st_mode & 0o077 == 0
    data = json.loads(out.read_text(encoding="utf8"))
    assert data["quality"] == "offline_only" and data["currency"] == "USD"
    assert data["sid"] == 41 and data["site"] == "US" and data["day"] == DAY
    assert len(data["rows"]) == 2 and [r["amount"] for r in data["rows"]] == [480, 0]
    assert [sum(r[field] for r in data["rows"]) for field in
            ("volume", "order_items", "spend", "ad_sales_amount")] == [20, 16, 36, 120]
    assert not (copy.parent / "bi-scoped.sqlite3").exists()
    with pytest.raises(FileExistsError):
        run()
    assert json.loads(out.read_text(encoding="utf8")) == data


def test_offline_missing_currency_stays_unknown(case):
    _, _, run, _ = case
    data = json.loads(run(currency=None).read_text(encoding="utf8"))
    assert data["currency"] is None and data["quality"] == "currency_unverified"
    assert "totals" not in data


@pytest.mark.parametrize("change", [
    {"uid": -1}, {"nonce": "old"}, {"expires": 0}, {"recipient": ""}, {"account": ""},
    {"source": "web"}, {"evidence": ""}, {"sha256": "bad"}, {"site": "DE"}, {"day": "2026-01-13"},
    {"sid": 42}, {"rows": {"B000000001": [480, 20, 16, 36, 120]}},
    {"rows": {"B000000001": [480, 20, 16, 36, 120], "B000000002": [0, 1, 0, 0, 0]}},
    {"currency": "CNY"}, {"purpose": "enable"},
])
def test_unconfirmed_or_wrong_scope_is_refused(case, change):
    copy, _, run, _ = case
    with pytest.raises(PermissionError):
        run(**change)
    assert list(copy.parent.iterdir()) == [copy]


def test_permission_revoked_during_export(case, monkeypatch):
    copy, _, run, review = case
    old = review._read_rows

    def revoke(*args):
        data = old(*args)
        review._APPROVAL.unlink()
        return data

    monkeypatch.setattr(review, "_read_rows", revoke)
    with pytest.raises(OSError):
        run()
    assert list(copy.parent.iterdir()) == [copy]


def test_interrupted_export_never_publishes_partial_file(case, monkeypatch):
    copy, _, run, review = case

    def full(*args):
        raise OSError(28, "disk full")

    monkeypatch.setattr(review.os, "fsync", full)
    with pytest.raises(OSError, match="disk full"):
        run()
    assert list(copy.parent.iterdir()) == [copy]


def test_old_backup_cannot_supply_approval_or_wal(case):
    copy, proof, run, review = case
    (copy.parent / review._APPROVAL.name).write_text(json.dumps(proof))
    with pytest.raises(OSError):
        review.reconcile(copy)
    (copy.parent / (copy.name + "-wal")).touch()
    with pytest.raises(PermissionError):
        run()


def test_old_values_unavailable_upstream_remain_explicitly_unverified(case):
    _, proof, run, _ = case
    proof["rows"]["B000000002"] = [None] * 5
    result = json.loads(run().read_text(encoding="utf8"))
    assert result["rows"][0]["unverified"] == []
    assert result["rows"][1]["amount"] == 0
    assert result["rows"][1]["unverified"] == ["amount", "volume", "order_items", "spend", "ad_sales_amount"]


def test_changed_approval_authority_or_permissions_are_refused(case, monkeypatch):
    copy, _, run, review = case
    if os.name == "posix":
        monkeypatch.setattr(review, "_AUTHORITY", -1)
        with pytest.raises(PermissionError):
            run()
        monkeypatch.setattr(review, "_AUTHORITY", os.getuid())
        review._APPROVAL.parent.chmod(0o777)
        with pytest.raises(PermissionError):
            run()
        assert list(copy.parent.iterdir()) == [copy]
    else:
        with pytest.raises(PermissionError):
            review._require(os.name == "posix")
