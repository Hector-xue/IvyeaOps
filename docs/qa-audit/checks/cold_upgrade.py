"""Unmodified release vs staged writer. Only inside the guarded runner or an isolated hosted fixture."""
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
JAIL = OUT / "lab"
LAB = JAIL / "deployment"
VAULT = JAIL / "vault"
OLD = RUN / "prior/server"
BUILD = Path("server").resolve()
A, B, C = 60123, 60124, 60125
OLD_ID = "345be12e2f85661987f91dad1876d2e3b3e056a7"
assert __debug__ and RUN.parent == Path(os.environ["IVYEA_DEV"]) / "runs" and OUT == Path(os.environ["IVYEA_OUT"])
assert os.path.samefile(RUN / "tmp", "/tmp") and os.getuid() == 0
fields = {"mode": "keyword", "marketplace": "US", "query": "fixture", "ts": 1000}


def child(task):
    source = BUILD if task in ("write", "restart", "next", "duplicate", "recovered") else OLD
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
    os.chroot(JAIL)
    os.environ["IVYEA_OPS_CUSTODY_DIR"] = "/vault"
    os.chdir("/")
    os.setgroups([])
    if task == "next":
        uid = C
    if task == "recovered":
        uid = C + 1
    os.setgid(uid)
    os.setuid(uid)
    if task == "hold":
        with open("/deployment/old/market_history.sqlite3", "rb"):
            print("ready", flush=True)
            input()
        return
    settings.data_dir = Path("/deployment/active")
    if task == "old":
        denied(lambda: Path("/vault/.ivyea-current").open("ab"))
        denied(lambda: list(Path("/vault").iterdir()))
        assert backup.restore(Path("/deployment/base.zip"), data_dir=Path("/deployment/control"), dry_run=False)["ok"]
        settings.data_dir = Path("/deployment/control")
        assert market.save_history(entry_id="stale", report="late", **fields) == "stale"
        settings.data_dir = Path("/deployment/active")
        for action in (lambda: backup.restore(Path("/deployment/base.zip"), data_dir=settings.data_dir, dry_run=False),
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
        settings.data_dir = Path("/deployment/next")
    if task == "recovered":
        settings.data_dir = Path("/deployment/recovered")
    record = json.loads(Path("/vault/.ivyea-current").read_bytes())
    denied(lambda: list((Path("/vault") / record["archive"]).iterdir()))
    denied(lambda: Path("/vault/.ivyea-current").open("ab"))
    writer.reserve(settings.data_dir)
    denied(lambda: writer._consume(writer._custody_ticket(record)))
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
        if task == "restart":
            # A text equality check alone cannot prove continuity across A -> B -> A.
            row, = (r for r in market.list_history() if r["report"] == "new")
            changed = market.write_history(id=row["id"], expected_version=row["version"],
                                           report="intermediate", **fields)
            returned = market.write_history(id=row["id"], expected_version=changed["version"],
                                            report="new", **fields)
            assert changed["status"] == returned["status"] == "updated"
            assert len({row["version"], changed["version"], returned["version"]}) == 3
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
            if task in ("next", "recovered"):
                assert db.execute("SELECT count(*) FROM history_edits").fetchone() == (4,)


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
    mounted = os.environ.get("IVYEA_QA_CUSTODY_FIXTURE") == "mounted"
    if mounted:
        assert set(JAIL.iterdir()) == {VAULT} and not any(VAULT.iterdir())
        assert VAULT.is_mount() and JAIL.resolve() == JAIL
    else:
        JAIL.mkdir(mode=0o711)
        VAULT.mkdir(mode=0o711)
        VAULT.chmod(0o711)
    JAIL.chmod(0o711)
    same_disk = JAIL / "local-control"
    same_disk.mkdir()
    same_disk.chmod(0o711)
    os.environ["IVYEA_OPS_CUSTODY_DIR"] = str(same_disk)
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
    # The same device must be rejected even with the correct ownership and permissions.
    denied(lambda: upgrade.seal(src, upgrade.snapshot(src, A)[0]))
    os.environ["IVYEA_OPS_CUSTODY_DIR"] = str(VAULT)
    assert upgrade.separate_media(LAB, VAULT) == mounted
    if not mounted:
        upgrade.separate_media = lambda parent, vault: parent == LAB and vault == VAULT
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
    denied(lambda: upgrade.stage(src, target, B, A))
    with patch.object(shutil, "disk_usage", return_value=shutil.disk_usage(src)._replace(free=0)):
        denied(lambda: upgrade.stage(src, target, B, B))
    assert not target.exists()
    with patch.object(shutil, "copyfileobj", side_effect=OSError(28, "injected")):
        denied(lambda: upgrade.stage(src, LAB / "partial", B, B))
    assert (LAB / "partial/.upgrade-incomplete").is_file()
    count = upgrade.stage(src, target, B, B)
    denied(lambda: upgrade.stage(src, LAB / "fork", C, C))
    early = (LAB / upgrade.CURRENT).read_bytes()
    upgrade.activate(target)
    denied(lambda: upgrade.stage(target, LAB / "recover-live", C, C, recover=True))
    proc = worker("write")
    assert proc.stdout.readline().strip() == "ready"
    revoked = proc.stdout.readline().strip()
    assert revoked
    denied(lambda: upgrade.seal(target))
    finish(worker("old"))
    finish(proc)
    # A restore may replace the entire data volume including its register.
    current = (LAB / upgrade.CURRENT).read_bytes()
    (LAB / upgrade.CURRENT).write_bytes(early)
    denied(lambda: upgrade.activate(target))
    denied(lambda: upgrade.seal(target))
    (LAB / upgrade.CURRENT).write_bytes(current)
    admission = target / (upgrade.USED + json.loads(current)["ticket"])
    admission.rename(LAB / "missing-admission")
    denied(lambda: upgrade.seal(target))
    (LAB / "missing-admission").rename(admission)
    denied(lambda: upgrade.stage(src, target, B, B))
    finish(worker("duplicate"))
    sealed = upgrade.seal(target)
    assert upgrade.seal(target) == sealed
    upgrade.activate(target)
    finish(worker("restart"), revoked)
    # A local overwrite after admission must not become the next authoritative checkpoint.
    # Simulate a file-level restore only in the disposable fixture, with the writer stopped.
    held = LAB / "preserved"
    held.mkdir(mode=0o700)
    displaced_files = LAB / "displaced"
    displaced_files.mkdir(mode=0o700)
    live = (VAULT / upgrade.CURRENT).read_bytes()
    for db in ("market_history.sqlite3", "mcp_tokens.sqlite3", "audit.sqlite3"):
        for part in target.glob(db + "*"):
            part.rename(held / part.name)
        if db == "market_history.sqlite3":
            for part in src.glob(db + "*"):
                shutil.copyfile(part, target / part.name)
                os.chown(target / part.name, B, B)
        try:
            upgrade.seal(target)
        except RuntimeError as exc:
            assert str(exc) == "history or revocation continuity check failed"
        else:
            raise AssertionError("regressed live state was sealed")
        assert (VAULT / upgrade.CURRENT).read_bytes() == (LAB / upgrade.CURRENT).read_bytes() == live
        for part in target.glob(db + "*"):
            part.rename(displaced_files / part.name)
        for part in held.glob(db + "*"):
            part.rename(target / part.name)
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
    # Fail after the independent register has advanced. Admission fails
    # closed, and resume must first check the original's entire fingerprint.
    def interrupted(path, record):
        if path.parent == LAB:
            raise OSError("interrupted local register update")
        publish(path, record)

    publish = upgrade.publish_file
    with patch.object(upgrade, "publish_file", interrupted):
        denied(lambda: upgrade.activate(LAB / "next"))
    denied(lambda: upgrade.activate(LAB / "next"))
    upgrade.resume(LAB / "next")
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
    # No operator-supplied backup path is accepted. Only the latest sealed
    # archive can be copied into a different, empty generation.
    pinned = VAULT / sealed["archive"]
    displaced = VAULT / "displaced"
    pinned.rename(displaced)
    (VAULT / json.loads(early)["archive"]).rename(pinned)
    denied(lambda: upgrade.stage(current, LAB / "stale-copy", C+1, C+1, recover=True))
    pinned.rename(VAULT / json.loads(early)["archive"])
    displaced.rename(pinned)
    recovered = LAB / "recovered"
    assert upgrade.stage(current, recovered, C+1, C+1, recover=True) > count
    denied(lambda: upgrade.activate(current))
    upgrade.activate(recovered)
    finish(worker("recovered"), revoked)
    upgrade.seal(recovered)
    result = {"generations": 3, "independent_device_simulation": not mounted, "distinct_filesystems": mounted, "latest_archive_recovered": True,
              "split_publication_recovered": True, "independent_admission_checked": True,
              "preserved": ["deletion", "revocation", "audit", "cancelled", "replay"],
              "legacy_history_reseal_denied": True, "missing_revocation_reseal_denied": True,
              "missing_audit_reseal_denied": True, "edit_transitions_recovered": 4,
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
