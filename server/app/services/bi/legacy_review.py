"""Isolated, custodian-assisted reconciliation of a sealed pre-upgrade BI copy.

No application configuration, service, tool registration or live credentials. The
operator's OS account and the separate authority's live approval are the trust
boundary. See docs/legacy-bi-review.md for the request and ledger format.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import tempfile
import time

from app.services.bi import ownership, values

_APPROVAL = Path("/etc/ivyea-ops/legacy-review.json")
_AUTHORITY = 0
_FIELDS = ("amount", "volume", "order_items", "spend", "ad_sales_amount")


def _require(valid):
    if not valid:
        raise PermissionError("未核实本次离线核对授权、归属或数据完整性")


def _operator():
    _require(os.name == "posix" and os.getuid() == os.geteuid())
    return os.getuid()


def _check_permissions(info, uid, forbidden):
    _require(info.st_uid == uid and not info.st_mode & forbidden)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _approval(nonce, uid):
    # The authority directory is outside application backups. No environment
    # override, links, shared write access or fallback to a local copy.
    folder = _APPROVAL.parent.lstat()
    _require(stat.S_ISDIR(folder.st_mode))
    _check_permissions(folder, _AUTHORITY, 0o022)
    info = _APPROVAL.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 16 * 1024**2)
    _check_permissions(info, _AUTHORITY, 0o037)
    with _APPROVAL.open("rb") as src:
        _require(os.path.samestat(info, os.fstat(src.fileno())))
        grant = json.load(src, object_pairs_hook=_unique)
    _require(isinstance(grant, dict) and set(grant) == {
        "purpose", "nonce", "uid", "expires", "recipient", "source", "account", "evidence",
        "sid", "site", "day", "currency", "sha256", "rows",
    })
    now = time.time()
    _require(grant["purpose"] == "offline-bi-v1" and grant["nonce"] == nonce
             and grant["source"] == "lingxing-api" and type(grant["uid"]) is int and grant["uid"] == uid
             and type(grant["expires"]) is int and now < grant["expires"] <= now + 900
             and type(grant["sid"]) is int and 0 < grant["sid"] < 2**63
             and grant["currency"] in (*values.CURRENCIES, None)
             and isinstance(grant["rows"], dict) and grant["rows"])
    for key in ("recipient", "account", "evidence"):
        _require(isinstance(grant[key], str) and re.fullmatch(r"[A-Za-z0-9_.@+-]{1,128}", grant[key]))
    _require(date.fromisoformat(grant["day"]).isoformat() == grant["day"])
    return grant


def _read_rows(path, grant):
    """Match a single store-day and every independent line, never a name or total."""
    sid, day = grant["sid"], grant["day"]
    currency = grant["currency"]
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        _require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
        for table in ("bi_stores", "bi_sync_days", "bi_asin_daily"):
            _require(db.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchall() == [("table",)])
            _require("owner" not in {r[1].lower() for r in db.execute(f"PRAGMA table_info({table})")})
        stores = db.execute("SELECT country FROM bi_stores WHERE sid=?", (sid,)).fetchall()
        _require(len(stores) == 1 and grant["site"]
                 and ownership.site({"country": stores[0][0]}) == grant["site"])
        state = db.execute("SELECT status,rows,currency FROM bi_sync_days WHERE sid=? AND day=?", (sid, day)).fetchall()
        _require(len(state) == 1 and state[0][:2] == ("ok", len(grant["rows"])))
        if currency is not None:
            _require(state[0][2] == currency)
        seen = set()
        rows = []
        for asin, code, *numbers in db.execute(
                f"SELECT asin,currency,{','.join(_FIELDS)} FROM bi_asin_daily WHERE sid=? AND day=? ORDER BY asin",
                (sid, day)):
            expected = grant["rows"].get(asin)
            _require(re.fullmatch("[A-Z0-9]{10}", asin) and asin not in seen
                     and isinstance(expected, list) and len(expected) == len(_FIELDS)
                     and (currency is None or currency == code))
            seen.add(asin)
            unverified = []
            for field, raw, reference in zip(_FIELDS, numbers, expected):
                _require(type(raw) in (float, int) and values.number(raw, field) is not None)
                if reference is None:
                    # Old releases could have stored zero for missing measurements.
                    unverified.append(field)
                else:
                    _require(type(reference) in (float, int) and raw == reference)
            rows.append({"asin": asin, **dict(zip(_FIELDS, numbers)), "unverified": unverified})
        _require(seen == grant["rows"].keys())
        return rows


def reconcile(snapshot: Path) -> Path:
    """Run on a stopped, private, single-file copy only. Never open a working BI DB."""
    uid = _operator()
    nonce = secrets.token_hex(32)
    input(f"请将本次核对码 {nonce} 交给独立审批人。批准单就绪后按回车。")
    grant = _approval(nonce, uid)
    folder = snapshot.parent.resolve(strict=True)
    _require(snapshot.name == "archive.sqlite3" and not snapshot.is_symlink())
    _check_permissions(folder.stat(), uid, 0o077)
    info = snapshot.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    for suffix in ("-journal", "-wal", "-shm"):
        _require(not os.path.lexists(str(snapshot) + suffix))
    result = folder / f"offline-{nonce}.json"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        # Hash exactly the bytes SQLite will read, even if the input path changes.
        sealed = Path(tmp) / "sealed.db"
        digest = hashlib.sha256()
        with snapshot.open("rb") as src, sealed.open("xb") as dst:
            _require(os.path.samestat(info, os.fstat(src.fileno())))
            for block in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(block)
                dst.write(block)
        _require(digest.hexdigest() == grant["sha256"])
        rows = _read_rows(sealed, grant)
        report = {k: grant[k] for k in ("purpose", "account", "source", "evidence", "sid", "site", "day",
                                        "currency", "recipient", "sha256")}
        report.update(rows=rows, quality="offline_only" if grant["currency"] else "currency_unverified")
        with tempfile.NamedTemporaryFile(dir=tmp, mode="w", encoding="utf-8", delete=False) as output:
            json.dump(report, output, allow_nan=False, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        _require(_approval(nonce, uid) == grant)
        os.link(output.name, result)  # atomic publication, never replace an existing file
    return result


def main():
    parser = argparse.ArgumentParser(description="旧经营仓离线核对，仅支持经单独审批的私有副本。")
    parser.add_argument("snapshot", type=Path, help="封存副本 archive.sqlite3")
    args = parser.parse_args()
    try:
        result = reconcile(args.snapshot)
    except (EOFError, OSError, sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
        error = "存储异常，请核对可用空间和权限" if isinstance(exc, OSError) and exc.errno else "请核对授权、来源、日期与逐行证据"
        sys.exit(f"离线核对中止，{error}。保留原件，不要导入经营仓。")
    sys.stdout.write(f"已生成 {result.name}，仅供指定接收人离线核对，不能作为实时授权或经营统计依据。\n")


if __name__ == "__main__":
    main()
