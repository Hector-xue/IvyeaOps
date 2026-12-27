"""Run from repo root. Seed tombstones, then time real report transactions on disk."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import perf_counter
import uuid

sys.path.insert(0, str(Path("server").resolve(strict=True)))
from app.core import backup  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import market_research as svc, report_history as history  # noqa: E402


def run(base, count):
    src = base / str(count)
    src.mkdir()
    settings.data_dir = src
    fields = {'mode': 'keyword', 'query': 'lamp', 'marketplace': 'US', 'report': 'test', 'ts': 1000}
    deleted = svc.write_history(**fields)
    svc.delete_history(deleted["id"])
    dbfile = Path(svc.history_db_path())
    assert dbfile.parent == src
    with closing(svc.history_connect()) as watch:
        start = perf_counter()
        with history.transaction(svc.history_connect, "market_history") as db:
            for _ in range(count - 1):
                key = uuid.uuid4().hex
                db.execute("INSERT INTO history_receipts VALUES(?,?,NULL)", (key, uuid.uuid4().hex))
                db.execute("INSERT INTO history_legacy_keys VALUES(?,?)", (history.fingerprint(key), key))
        seed = perf_counter() - start
        watch.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        sizes = [watch.execute("SELECT count(*) FROM " + t).fetchone()[0]
                 for t in ("history_receipts", "history_legacy_keys")]
        assert sizes == [count, count]
        plans = [watch.execute("EXPLAIN QUERY PLAN " + q, ("test",)).fetchone()[3] for q in (
            "SELECT version FROM history_receipts WHERE id=?", "SELECT id FROM history_legacy_keys WHERE request=?")]
        assert all("INDEX" in p for p in plans)

        def write(i):
            t = perf_counter()
            result = svc.write_history(**dict(fields, ts=2000, query=f"item{i}"))
            assert result["status"] == "created"
            return perf_counter() - t

        with ThreadPoolExecutor(max_workers=3) as pool:
            times = sorted(pool.map(write, range(120)))
        reads = []
        for _ in range(60):
            start = perf_counter()
            rows = svc.list_history()
            reads.append(perf_counter() - start)
        assert len(rows) == 60
        wal = Path(str(dbfile) + "-wal").stat().st_size
        start = perf_counter()
        package = backup.create(base / "packages", data_dir=src)
        packed = perf_counter() - start
        dest = base / ("restored-" + str(count))
        start = perf_counter()
        assert backup.restore(package, data_dir=dest, dry_run=False)["ok"]
        restored = perf_counter() - start
    settings.data_dir = dest
    assert svc.list_history() == rows
    with closing(sqlite3.connect(svc.history_db_path())) as raw:
        assert raw.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert raw.execute("SELECT count(*) FROM history_receipts").fetchone()[0] == count + 120
        assert raw.execute("SELECT count(*) FROM history_legacy_keys").fetchone()[0] == count + 120
    for key in ("", deleted["id"]):
        try:
            svc.write_history(id=key, **fields)
        except history.HistoryConflict:
            continue
        raise AssertionError("resurrected")
    saved = svc.write_history(**dict(fields, ts=2000, query=rows[0]["query"]))
    assert saved == {'id': rows[0]['id'], 'version': rows[0]['version'], 'status': 'replayed'}
    return {
        "seed_each": count,
        "seed_s": seed,
        "db_bytes": dbfile.stat().st_size,
        "wal_after_120": wal,
        "write_p95_ms": times[113] * 1000,
        "list_p95_ms": sorted(reads)[56] * 1000,
        "backup_bytes": package.stat().st_size,
        "backup_s": packed,
        "restore_s": restored,
        "plans": plans,
        "integrity": "ok",
        "replay": "blocked deleted / replayed retained",
    }


if __name__ == "__main__":
    if sys.flags.optimize:
        raise SystemExit("assertions required")
    out = Path(sys.argv[1])
    with tempfile.TemporaryDirectory(dir=out.parent) as folder, out.open("x") as f:
        for n in (1000, 10000, 100000):
            if os.stat(folder).st_dev != os.stat(out.parent).st_dev:
                raise RuntimeError("wrong volume")
            result = run(Path(folder), n)
            print(json.dumps(result), file=f, flush=True)
            print(n, "ok", flush=True)
