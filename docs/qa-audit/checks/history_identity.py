"""Offline POSIX deployment control with unmodified previous release. Never switch host users."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


def worker(old):
    # Use a separate interpreter for old imports, then narrow the process root
    # to our disposable synthetic fixture and permanently drop privileges.
    sys.path.insert(0, str(old))
    import dotenv
    dotenv.load_dotenv = lambda *a, **kw: False
    from app.core import backup
    from app.core.config import settings
    from app.services import market_research as svc
    assert Path(backup.__file__).resolve().is_relative_to(old)
    assert Path(svc.__file__).resolve().is_relative_to(old)
    assert Path.cwd().name.startswith("qa-principal-")
    assert backup.inspect(Path("archive.zip"))["ok"]
    import app.core.security  # noqa: F401
    os.chroot(".")
    os.chdir("/")
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
    assert os.geteuid() == 65534
    archive = Path("/archive.zip")
    args = {
        "entry_id": "target",
        "query": "lamp",
        "marketplace": "US",
        "ts": 1000,
        "mode": "keyword",
        "report": "stale",
    }
    # Control: same binary, same process, different access to the directory.
    assert backup.restore(archive, data_dir=Path("/control"), dry_run=False)["ok"]
    settings.data_dir = Path("/control")
    assert svc.save_history(**args) == "target"
    assert svc.list_history()[0]["report"] == "stale"
    settings.data_dir = Path("/upgraded")
    failures = []
    for action in (lambda: backup.restore(archive, data_dir=settings.data_dir, dry_run=False),
                   lambda: svc.save_history(**args), svc.clear_history):
        try:
            action()
        except (PermissionError, sqlite3.OperationalError) as exc:
            failures.append(type(exc).__name__)
        else:
            raise AssertionError("unprivileged old writer reached protected data")
    print(json.dumps(failures))


def main():
    run = Path(os.environ["IVYEA_RUN"]).resolve(strict=True)
    assert run.parent == Path(os.environ["IVYEA_DEV"]) / "runs" and os.path.samefile(run / "tmp", "/tmp")
    old = run / "prior/server"
    assert os.getuid() == 0 and old.is_dir()
    sys.path.insert(0, str(Path("server").resolve(strict=True)))
    from app.core import backup
    from app.core.config import settings
    from app.services import market_research as svc, report_history
    with tempfile.TemporaryDirectory(prefix="qa-principal-", dir=run / "tmp") as folder:
        root = Path(folder)
        root.chmod(0o711)
        control = root / "control"
        control.mkdir(mode=0o700)
        os.chown(control, 65534, 65534)
        upgraded = root / "upgraded"
        upgraded.mkdir(mode=0o700)
        settings.data_dir = upgraded
        # A genuinely older empty archive must not be able to rewind this target.
        with closing(sqlite3.connect(upgraded / "other.sqlite3")) as db:
            db.execute("CREATE TABLE old_state(item TEXT)")
        # Empty original-schema history before the first protected write.
        svc.history_connect().close()
        package = backup.create()
        archive = root / "archive.zip"
        shutil.copyfile(package, archive)
        archive.chmod(0o444)
        args = {'entry_id': 'target', 'query': 'lamp', 'marketplace': 'US', 'ts': 1000, 'mode': 'keyword'}
        svc.save_history(**args, report="current")
        report_history.protect_existing(upgraded)
        with closing(sqlite3.connect(upgraded / "other.sqlite3")) as db, db:
            db.execute("INSERT INTO old_state VALUES('after snapshot')")
        env = dict(os.environ, IVYEA_OPS_ROOT=folder, IVYEA_OPS_DATA_DIR=str(control), PYTHONPATH=str(old))
        output = subprocess.check_output([sys.executable, "-B", str(Path(__file__).resolve()), str(old)],
                                         cwd=root, text=True, timeout=25, env=env)
        denied = json.loads(output.strip().splitlines()[-1])
        assert len(denied) == 3 and denied[0] == "PermissionError"
        assert svc.list_history()[0]["report"] == "current"
        with closing(sqlite3.connect(upgraded / "other.sqlite3")) as db:
            assert db.execute("SELECT item FROM old_state").fetchall() == [("after snapshot",)]
        svc.save_history(**dict(args, entry_id="after"), report="working")
        assert len(svc.list_history()) == 2
        data = {'denied': denied, 'control_writable': True, 'newer_values_kept': True, 'current_write': True}
        (run / "out/identity.json").write_text(json.dumps(data))
        print(data)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("assertions required")
    if len(sys.argv) == 2:
        worker(Path(sys.argv[1]))
    else:
        main()
