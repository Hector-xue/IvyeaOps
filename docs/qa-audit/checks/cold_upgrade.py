"""Unmodified release vs staged writer. Only inside the local guarded runner."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import patch

RUN = Path(os.environ["IVYEA_RUN"])
OUT = RUN / "out"
LAB = OUT / "lab"
OLD = RUN / "prior/server"
BUILD = Path("server").resolve()
A, B, C = 60123, 60124, 60125
OLD_ID = "345be12e2f85661987f91dad1876d2e3b3e056a7"
assert __debug__ and RUN.parent == Path(os.environ["IVYEA_DEV"]) / "runs" and OUT == Path(os.environ["IVYEA_OUT"])
assert os.path.samefile(RUN / "tmp", "/tmp") and os.getuid() == 0
fields = {"mode": "keyword", "marketplace": "US", "query": "fixture", "ts": 1000}


def child(task):
    source = BUILD if task in ("write", "restart", "next", "duplicate") else OLD
    sys.path.insert(0, str(source))
    from app.core import backup, secrets, security, version  # noqa: F401
    from app.core.config import settings
    from app.services import market_research as market
    for mod in (market, backup):
        assert Path(mod.__file__).resolve().is_relative_to(source)
    if task == "seed":
        assert market.save_history(entry_id="first", report="old", **fields) == "first"
        key = secrets.encrypt("synthetic")
        (LAB / "old/sample.conf").write_text(key)
        (LAB / "old/skills").mkdir()
        (LAB / "old/skills/custom.md").write_bytes(b"skill")
        archive = backup.create(dest_dir=LAB / "packages")
        shutil.copyfile(archive, LAB / "base.zip")
        (LAB / "base.zip").chmod(0o444)
        return
    assert backup.inspect(LAB / "base.zip")["ok"]
    if source == BUILD:
        from app.core import writer, audit, jobs, generation, obs, db_migrations, redact  # noqa: F401
        from app.services import mcp_tokens
        import uuid, secrets as entropy  # noqa: F401
        from app.services import report_history
        import app.services.report_sources  # noqa: F401
    uid = A if source == OLD else B
    import encodings.ascii, encodings.cp437  # noqa: F401
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    if source == BUILD:
        import app.core.identity_context  # noqa: F401
    os.chroot(LAB)
    os.chdir("/")
    os.setgroups([])
    if task == "next":
        uid = C
    os.setgid(uid)
    os.setuid(uid)
    if task == "hold":
        with open("/old/market_history.sqlite3", "rb"):
            print("ready", flush=True)
            input()
        return
    settings.data_dir = Path("/active")
    if task == "old":
        assert backup.restore(Path("/base.zip"), data_dir=Path("/control"), dry_run=False)["ok"]
        settings.data_dir = Path("/control")
        assert market.save_history(entry_id="stale", report="late", **fields) == "stale"
        settings.data_dir = Path("/active")
        for action in (lambda: backup.restore(Path("/base.zip"), data_dir=settings.data_dir, dry_run=False),
                       lambda: market.save_history(entry_id="stale", report="late", **fields),
                       market.clear_history):
            try:
                action()
            except (PermissionError, sqlite3.OperationalError):
                continue
            raise AssertionError("legacy reached upgraded root")
        return
    if task == "duplicate":
        denied(lambda: writer.reserve(settings.data_dir))
        return
    if task == "next":
        settings.data_dir = Path("/next")
    writer.reserve(settings.data_dir)
    with writer.serving(settings.data_dir):
        report_history.protect_existing(settings.data_dir)
        assert (settings.data_dir / "skills/custom.md").read_bytes() == b"skill"
        assert secrets.decrypt((settings.data_dir / "sample.conf").read_text()) == "synthetic"
        if task == "write":
            assert [r["report"] for r in market.list_history()] == ["old"]
            market.save_history(entry_id="1000", report="new", **fields)
            market.save_history(entry_id="removed", report="gone", **fields)
            assert market.delete_history("removed")["ok"]
            jobs.init_db()
            audit.init_db()
            mcp_tokens.init_db()
            grant = mcp_tokens.issue("example")
            assert mcp_tokens.peek(grant["token"])["id"] == grant["id"]
            assert mcp_tokens.revoke(grant["id"]) and not mcp_tokens.peek(grant["token"])
            job = jobs.create("example", retriable=False)
            assert jobs.cancel(job)
            token = grant["token"]
            # Only a synthetic, already revoked value, via the worker pipes.
            print("ready")
            print(token, flush=True)
            input()
        else:
            token = input()
        assert token.startswith(mcp_tokens._PREFIX)
        assert mcp_tokens.peek(token) is None and mcp_tokens.verify(token) is None
        with closing(sqlite3.connect(settings.data_dir / "mcp_tokens.sqlite3")) as db:
            assert db.execute("SELECT revoked FROM mcp_tokens WHERE token_hash=?", (
                mcp_tokens._hash(token),
            )).fetchall() == [(1,)]
        assert {r["report"] for r in market.list_history()} == {"old", "new"}
        assert market.write_history(id="1000", report="new", **fields)["status"] == "replayed"
        try:
            market.write_history(id="removed", report="gone", **fields)
        except report_history.HistoryConflict:
            pass
        else:
            raise AssertionError("deleted history resurrected")
        for name, query in [
            ("audit", "SELECT count(*) FROM audit_log WHERE module='mcp'"),
            ("mcp_tokens", "SELECT count(*) FROM mcp_tokens WHERE revoked=1"),
            ("jobs", "SELECT count(*) FROM jobs WHERE status='cancelled'"),
        ]:
            with closing(sqlite3.connect(settings.data_dir / (name + ".sqlite3"))) as db:
                assert db.execute(query).fetchone()[0] == (2 if name == "audit" else 1)
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        with closing(sqlite3.connect(settings.data_dir / "market_history.sqlite3")) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert db.execute("SELECT count(*) FROM history_receipts").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM history_legacy_keys").fetchone()[0] >= 1


def worker(task):
    return subprocess.Popen([sys.executable, "-IB", __file__, task], text=True, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, env=dict(os.environ, IVYEA_OPS_ROOT=str(LAB),
                            IVYEA_OPS_DATA_DIR=str(LAB / "old")))


def finish(proc, message="go"):
    proc.communicate(message + "\n", timeout=25)
    assert proc.returncode == 0


def denied(action):
    try:
        action()
    except (RuntimeError, OSError):
        return
    raise AssertionError("admission should fail")


def main():
    sys.path.insert(0, str(Path("scripts").resolve()))
    import stage_upgrade as upgrade
    assert subprocess.check_output(["git", "rev-parse", "v1.14.1^{commit}"], text=True).strip() == OLD_ID
    for name in ("app/core/backup.py", "app/services/market_research.py"):
        assert (OLD / name).read_bytes() == subprocess.check_output(["git", "show", f"{OLD_ID}:server/{name}"])
    LAB.mkdir()
    LAB.chmod(0o711)
    src, target = LAB / "old", LAB / "active"
    src.mkdir()
    ctl = LAB / "control"
    ctl.mkdir()
    os.chown(ctl, A, A)
    finish(worker("seed"))
    for f in [*src.rglob("*"), src]:
        os.chown(f, A, A)
    baseline = upgrade.inventory(src, A)
    proc = worker("hold")
    assert proc.stdout.readline().strip() == "ready"
    denied(lambda: upgrade.snapshot(src, A))
    finish(proc)
    with (src / "market_history.sqlite3").open("rb"):
        denied(lambda: upgrade.snapshot(src, A))
    pin = upgrade.snapshot(src, A)[0]
    denied(lambda: upgrade.seal(src, "0" * 64))
    assert upgrade.seal(src, pin)["point"] == 0
    denied(lambda: upgrade.activate(src))
    assert not target.exists()
    denied(lambda: upgrade.stage(src, target, A, A))
    with patch.object(shutil, "disk_usage", return_value=shutil.disk_usage(src)._replace(free=0)):
        denied(lambda: upgrade.stage(src, target, B, B))
    assert not target.exists()
    with patch.object(shutil, "copyfileobj", side_effect=OSError(28, "injected")):
        denied(lambda: upgrade.stage(src, LAB / "partial", B, B))
    assert (LAB / "partial/.upgrade-incomplete").is_file()
    count = upgrade.stage(src, target, B, B)
    denied(lambda: upgrade.stage(src, LAB / "fork", C, C))
    upgrade.activate(target)
    proc = worker("write")
    assert proc.stdout.readline().strip() == "ready"
    revoked = proc.stdout.readline().strip()
    assert revoked
    denied(lambda: upgrade.seal(target))
    finish(worker("old"))
    finish(proc)
    denied(lambda: upgrade.stage(src, target, B, B))
    finish(worker("duplicate"))
    sealed = upgrade.seal(target)
    assert upgrade.seal(target) == sealed
    upgrade.activate(target)
    finish(worker("restart"), revoked)
    assert baseline == upgrade.inventory(src, A)
    sys.path.insert(0, str(BUILD))
    from app.core import backup
    assert not backup.restore(LAB / "base.zip", data_dir=target, dry_run=False)["ok"]
    assert not backup.restore(LAB / "base.zip", data_dir=LAB / "review", dry_run=False)["ok"]
    restored = LAB / "offline/review"
    assert backup.restore(LAB / "base.zip", data_dir=restored, dry_run=False)["ok"]
    assert (restored / ".restore-quarantine").exists()
    finish(worker("duplicate"))
    sealed = upgrade.seal(target)
    assert upgrade.seal(target) == sealed
    upgrade.activate(target)
    finish(worker("restart"), revoked)
    sealed = upgrade.seal(target)
    denied(lambda: upgrade.stage(target, LAB / "retired", A, A))
    with patch.object(upgrade, "publish", side_effect=OSError("cut before publication")):
        denied(lambda: upgrade.stage(target, LAB / "not-published", C, C))
    denied(lambda: upgrade.activate(LAB / "not-published"))
    assert upgrade.seal(target) == sealed
    assert upgrade.stage(target, LAB / "next", C, C) > count
    assert (LAB / "next/market_history.sqlite3").read_bytes() == (target / "market_history.sqlite3").read_bytes()
    denied(lambda: upgrade.activate(target))
    upgrade.activate(LAB / "next")
    finish(worker("next"), revoked)
    current = LAB / "next"
    sealed = upgrade.seal(current)

    def refused_for(reason):
        try:
            upgrade.activate(current)
        except RuntimeError as exc:
            assert str(exc) == reason
        else:
            raise AssertionError("unexpected admission")
        assert upgrade.load(LAB / upgrade.CURRENT, current) == sealed

    # A stale file must not mask the independent receipt prohibition.
    assert upgrade.snapshot(current, C)[0] == sealed["fingerprint"]
    receipt = current / "IvyeaOps 登录信息.txt"
    receipt.write_text("fixture")
    os.chown(receipt, C, C)
    refused_for("remove obsolete login receipt from service storage first")
    receipt.rename(LAB / "isolated-receipt")
    assert upgrade.snapshot(current, C)[0] == sealed["fingerprint"]
    changed = current / "skills/custom.md"
    changed.write_text("stale")
    refused_for("not the latest checkpoint")
    result = {"generations": 2, "preserved": ["deletion", "revocation", "audit", "cancelled", "replay"],
              "revoked_token_rechecked": True, "independent_receipt_control": True,
              "denied": ["held fd", "unpublished", "reused uid", "second start", "stale root"],
              "previous": OLD_ID, "entries": count, "another_cold_copy": True, "receipt_refused": True, "old_process_blocked": True, "interrupted_blocked": True,
                  "same_uid_blocked": True, "low_space_blocked": True, "old_control_writable": True,
                  "old_denied": ["restore", "append", "clear"], "protected": ["old", "new"],
                  "restart": "integrity+replay+config+skill", "recovery": "isolated"}
    (OUT / "upgrade.json").write_text(json.dumps(result, indent=2))
    print(result)


if __name__ == "__main__":
    child(sys.argv[1]) if len(sys.argv) > 1 else main()
