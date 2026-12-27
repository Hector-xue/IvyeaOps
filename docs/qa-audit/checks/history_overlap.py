"""Original release stays open during a failed and then successful local upgrade."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time


def wait(p):
    deadline = time.monotonic() + 55
    while not p.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(p.name)
        time.sleep(.05)


def worker(mode, server):
    assert Path.cwd().name.startswith("qa-overlap-")
    sys.path.insert(0, str(server))
    import dotenv
    dotenv.load_dotenv = lambda *a, **kw: False
    from app.services import playbook_report, market_research

    modules = [playbook_report, market_research]
    fields = {'mode': 'keyword', 'query': 'lamp', 'marketplace': 'US', 'ts': 1000}
    for svc in modules:
        assert Path(svc.__file__).resolve().is_relative_to(server)
        assert Path(svc.history_db_path()).parent == Path.cwd() / "data"
    if mode == "old":
        for svc in modules:
            svc.save_history(**fields, report="v1", entry_id="old")
        handles = [m.history_connect() for m in modules]
        Path("ready").touch()
        wait(Path("upgraded"))
        refused = 0
        for svc, handle in zip(modules, handles):
            assert {r["report"] for r in svc.list_history()} >= {"v1", "v2"}
            for fn in (lambda: svc.save_history(**fields, entry_id="new", report="stale"),
                       lambda: svc.save_history(**fields, entry_id="late", report="late"),
                       lambda: svc.delete_history("new"), svc.clear_history):
                try:
                    fn()
                except sqlite3.OperationalError as exc:
                    assert "ivyea_history_v2" in str(exc)
                    refused += 1
                else:
                    raise AssertionError("accepted old write")
            handle.close()
        assert refused == 8
        return

    from app.services import report_history as rh
    if mode == "interrupted":
        with rh.transaction(modules[0].history_connect, "playbook_history") as db:
            db.execute("DELETE FROM playbook_history")
            os._exit(47)
    rh.protect_existing(Path.cwd() / "data")
    for svc in modules:
        assert svc.save_history(**fields, report="v2", entry_id="new") == "new"
    if mode == "upgrade":
        Path("upgraded").touch()
        for i in range(10):
            for svc in modules:
                svc.save_history(**fields, report=str(i), entry_id=f"task{i}")
    else:
        for svc in modules:
            rows = {r["id"]: r["report"] for r in svc.list_history()}
            assert rows == {"new": "v2", "old": "v1", **{f"task{i}": str(i) for i in range(10)}}


def overlap(servers, out):
    with tempfile.TemporaryDirectory(prefix="qa-overlap-") as td:
        root = Path(td)
        (root / "data").mkdir()
        options = {
            "cwd": root,
            "env": {
                "HOME": td, "LANG": "C.UTF-8", "TMPDIR": td, "PATH": os.defpath,
                "IVYEA_OPS_ROOT": td, "IVYEA_OPS_DATA_DIR": str(root / "data"),
                "IVYEA_AGENT_AUTO_START": "0", "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
                "IVYEA_HOME": td + "/agent",
            },
        }
        prefix = [sys.executable, "-B", str(Path(__file__).resolve())]

        def run(name):
            return subprocess.run([*prefix, name, str(servers["new"])], timeout=50, **options).returncode

        with subprocess.Popen([*prefix, "old", str(servers["old"])], **options) as old:
            try:
                wait(root / "ready")
                assert run("interrupted") == 47
                with closing(sqlite3.connect(root / "data/playbook_history.sqlite3")) as db:
                    assert db.execute("PRAGMA user_version").fetchone()[0] == 0
                    assert db.execute("SELECT report FROM playbook_history").fetchall() == [("v1",)]
                assert run("upgrade") == 0
                assert old.wait(timeout=55) == 0
            finally:
                if old.poll() is None:
                    old.terminate()
        assert run("restart") == 0
        with (out / "overlap.json").open("x") as f:
            json.dump({
                "interrupt": 47,
                "rollback": True,
                "old_writes_rejected": 8,
                "rows_per_module": 12,
                "restart": True,
                "same_id_replay": True,
            }, f)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("enable assertions")
    worker(sys.argv[1], Path(sys.argv[2]))
