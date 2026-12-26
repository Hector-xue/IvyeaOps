"""Offline HIST-01 regression. Run from repository root. Exit 1 for failed assertions."""
from __future__ import annotations

import argparse
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

SCENARIOS = (
    "same_ms_serial",
    "same_ms_concurrent",
    "browser_timestamp_collision",
    "different_ms",
    "different_ids",
    "identical_retry",
    "different_users",
)
STAMP = 1700000000000
REPORTS = ("desk lamp", "book shelf")


def worker(rounds):
    root = Path.cwd().resolve()
    data = root / "data"
    if data.exists() or Path(os.environ["IVYEA_OPS_ROOT"]) != root:
        raise RuntimeError("Worker requires an empty data directory in its isolated root")
    data.mkdir()

    def offline(event, args):
        if event == "socket.__new__" and args[1] == socket.AF_UNIX:  # asyncio wakeup socketpair
            return
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.system"}:
            raise PermissionError("Offline history test")
        if event == "sqlite3.connect":
            path = Path(os.fsdecode(args[0])).resolve()
            if not path.is_relative_to(data):
                raise PermissionError("Unexpected database outside temporary test data")
        if (event == "open" and not isinstance(args[0], int)
                and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
                and not Path(os.fsdecode(args[0])).resolve().is_relative_to(root)):
            raise PermissionError("Unexpected file write outside temporary root")

    sys.addaudithook(offline)
    sys.path.insert(0, str(root / "server"))
    from app.core.config import settings
    from app.core.security import current_user
    from app.routers import market, playbook
    from app.services import market_research, playbook_report

    if settings.data_dir.resolve() != data:
        raise RuntimeError("Unexpected data root")

    @contextmanager
    def as_user(uid):
        token = current_user.set({"id": uid, "role": "user", "email": f"user{uid}@example.invalid"})
        try:
            yield
        finally:
            current_user.reset(token)

    def run_case(route, service, table, mode, trial, uid):
        users = (uid, uid + 1 if mode == "different_users" else uid)
        entries = []
        for index in (0, 1):
            item = REPORTS[0] if mode == "identical_retry" else REPORTS[index]
            key = ""
            if mode in {"browser_timestamp_collision", "different_users"}:
                key = str(STAMP)
            elif mode == "different_ids":
                key = f"qa-{index}"
            elif mode == "identical_retry":
                key = "qa-retry"
            timestamp = STAMP + (index if mode == "different_ms" else 0)
            entries.append(route.HistoryEntryIn(
                id=key, mode="keyword", query=item, report=item, marketplace="US", ts=timestamp,
            ))
        # Create schemas once, without seeding any rows. Both writers enter after the barrier.
        for user in set(users):
            with as_user(user):
                path = Path(service.history_db_path())
                if path.exists() or path.parent != data / "users" / str(user):
                    raise RuntimeError("Expected a new, separate user database")
                service.init_history_db()
                if service.list_history():
                    raise RuntimeError("Test contamination")
        parallel = mode not in {"same_ms_serial", "different_ms"}
        barrier = threading.Barrier(2, timeout=10) if parallel else None

        def save(index):
            with as_user(users[index]):
                if barrier is not None:
                    barrier.wait()
                result = route.add_history(entries[index], _user="qa@example.invalid")
                return result["id"]

        if parallel:
            with ThreadPoolExecutor(max_workers=2) as pool:
                returned = list(pool.map(save, (0, 1)))
        else:
            returned = [save(0), save(1)]
        observed = []
        reasons = []
        for user in sorted(set(users)):
            with as_user(user):
                rows = route.get_history(_user="qa@example.invalid")
                view = sorted((r["id"], r["query"], r["report"], r["ts"]) for r in rows)
                with closing(sqlite3.connect(service.history_db_path())) as conn:
                    db = sorted(conn.execute(f"SELECT id,query,report,ts FROM {table}").fetchall())
                    if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        reasons.append("sqlite_quick_check")
                if view != db:
                    reasons.append("service_sqlite_disagree")
                expected = {(returned[i], e.query, e.report, e.ts)
                            for i, e in enumerate(entries) if users[i] == user}
                if set(db) != expected or len(db) != len(expected):
                    reasons.append("acknowledged_content_not_retained")
                observed.append([r[1] for r in db])
        if mode == "identical_retry" and returned[0] != returned[1]:
            reasons.append("non_idempotent_retry")
        if mode not in {"different_users", "identical_retry"} and returned[0] == returned[1]:
            reasons.append("two_creations_share_id")
        if not all(returned):
            reasons.append("missing_receipt")
        return {"trial": trial, "mode": mode, "history": table, "receipts": returned,
                "queries_per_user": observed, "service_equals_db": "service_sqlite_disagree" not in reasons,
                "quick_check": "sqlite_quick_check" not in reasons, "reasons": reasons, "status": "FAIL" if reasons else "PASS"}

    results = []
    for route, service, table in ((playbook, playbook_report, "playbook_history"),
                                  (market, market_research, "market_history")):
        if not Path(service.__file__).resolve().is_relative_to(root / "server"):
            raise RuntimeError("Not using archived service implementation")
        for mode in SCENARIOS:
            for trial in range(1, rounds + 1):
                results.append(run_case(route, service, table, mode, trial, 1000 + 2 * len(results)))
    print(json.dumps(results))


def probe(revision, rounds):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")

    def read_git(*args):
        return subprocess.check_output(["git", *args], env=env)

    commit = read_git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
    contents = read_git("archive", "--format=tar", commit, "server/app")
    with tempfile.TemporaryDirectory(prefix="history-qa-") as directory:
        root = Path(directory).resolve()
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r:") as tar:
            for item in tar:
                if not item.isfile() or not item.name.endswith(".py"):
                    continue
                dest = (root / item.name).resolve()
                if not dest.is_relative_to(root / "server" / "app"):
                    raise RuntimeError("Unexpected source path")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tar.extractfile(item).read())
        (root / "home").mkdir()
        isolated = {
            "PATH": os.defpath, "HOME": str(root / "home"), "TMPDIR": str(root),
            "IVYEA_OPS_ROOT": str(root), "IVYEA_OPS_DATA_DIR": str(root / "data"),
            "IVYEA_AGENT_AUTO_START": "0", "LANG": "C.UTF-8",
        }
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--rounds", str(rounds)],
            cwd=root, env=isolated, text=True, capture_output=True, check=False, timeout=90,
        )
        if result.returncode:
            raise RuntimeError("Worker failed: " + result.stderr[-1200:])
        rows = json.loads(result.stdout)
        if len(rows) != len(SCENARIOS) * 2 * rounds:
            raise RuntimeError("Incomplete worker results")
    summary = {key: sum(r["status"] == key for r in rows) for key in ("PASS", "FAIL")}
    return {"revision": revision, "commit": commit, "summary": summary, "trials": rows}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    cli.add_argument("--rounds", type=int, choices=range(1, 11), default=3)
    cli.add_argument("--ref", action="append", help="Trusted local revision, defaults to v1.14.1 and d414300")
    cli.add_argument("--out", type=Path, help="New evidence file, never overwritten")
    args = cli.parse_args()
    if args.worker:
        worker(args.rounds)
        return 0
    if args.out is None or args.out.exists():
        cli.error("Provide an unused --out filename")
    runs = [probe(ref, args.rounds) for ref in args.ref or ("v1.14.1", "d414300")]
    report = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
              "rounds": args.rounds, "stamp_ms": STAMP, "runs": runs}
    with args.out.open("x", encoding="utf-8") as dest:
        json.dump(report, dest, ensure_ascii=False, indent=2)
        dest.write("\n")
    for run in runs:
        print(run["revision"], run["summary"])
    return int(any(run["summary"]["FAIL"] for run in runs))


if __name__ == "__main__":
    raise SystemExit(main())
