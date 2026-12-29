"""Synthetic, Linux-only first enrollment. All files are created under pytest's private fixture."""
from contextlib import closing
import os
from pathlib import Path
import runpy
import sqlite3
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux" or os.geteuid() != 0,
                                reason="requires a Linux custodian for chroot and chown")
UID = 60179
GID = 60180


@pytest.fixture
def lab(tmp_path, monkeypatch):
    parent = tmp_path / "installation"
    vault = tmp_path / "vault"
    source = parent / "legacy"
    target = parent / "current"
    vault.mkdir()
    vault.chmod(0o711)
    source.mkdir(parents=True, mode=0o700)
    (source / "config").write_bytes(b"synthetic")
    with closing(sqlite3.connect(source / "market_history.sqlite3")) as db:
        db.execute("CREATE TABLE market_history(id TEXT PRIMARY KEY)")
    monkeypatch.setenv("IVYEA_OPS_CUSTODY_DIR", str(vault))
    monkeypatch.delenv("IVYEA_OPS_CONTROL_DIR", raising=False)
    script = Path(__file__).resolve().parents[2] / "scripts" / "stage_upgrade.py"
    u = runpy.run_path(str(script))["stage_root"].__globals__
    # Simulate the machine boundary. Keep the real two-directory locks, source checks,
    # isolated DB review, archive, double register, admission marker and target permissions.
    def trusted(p):
        assert p.resolve() == p and tmp_path in p.parents

    monkeypatch.setitem(u, "trusted", trusted)
    monkeypatch.setitem(u, "separate_media", lambda p, v: p == parent and v == vault)
    original = Path.iterdir
    monkeypatch.setattr(Path, "iterdir", lambda p: iter([p / str(os.getpid())])
                        if p == Path("/proc") else original(p))
    return SimpleNamespace(source=source, target=target, vault=vault, current=parent / u["CURRENT"],
                           protected=vault / u["CURRENT"], u=u,
                           pin=lambda: u["fingerprint_root"](source, UID),
                           stage=lambda pin: u["stage_root"](source, target, UID, GID, expected=pin))


def test_root_first_enrollment_and_admission(lab, monkeypatch):
    pin = lab.pin()
    seen = []
    review = lab.u["preflight"]

    def capture(root, entries, uid, **kwargs):
        seen.append((uid, kwargs.get("enroll", False)))
        return review(root, entries, uid, **kwargs)

    monkeypatch.setitem(lab.u, "preflight", capture)
    assert lab.stage(pin) == 2
    assert seen == [(UID, True), (UID, False)]
    r = lab.u["load"](lab.current, lab.target)
    assert r["generation"] == r["point"] == 1 and r["phase"] == "sealed"
    assert r["previous"] == pin == lab.u["fingerprint"](lab.source)
    assert r["retired"] == r["retired_groups"] == []
    assert lab.source.stat().st_uid == lab.target.stat().st_uid == 0
    assert (lab.source / "config").stat().st_uid == 0
    copied = lab.target / "config"
    assert copied.read_bytes() == b"synthetic"
    assert (copied.stat().st_uid, copied.stat().st_gid, stat.S_IMODE(copied.stat().st_mode)) == (UID, GID, 0o600)
    assert (lab.target / ".ivyea-writer").read_text() == lab.u["marker"](r)
    assert (lab.target / ".check-member-grants").exists()
    lab.u["verify_archive"](r)
    with pytest.raises(RuntimeError):
        lab.pin()
    lab.u["activate"](lab.target)
    live = lab.u["load"](lab.current, lab.target)
    assert live["phase"] == "live" and not lab.u["ticket_used"](live)
    assert lab.target.stat().st_uid == UID and lab.target.stat().st_gid == GID
    with pytest.raises(RuntimeError, match="already open"):
        lab.u["activate"](lab.target)


@pytest.mark.parametrize("name", [
    ".ivyea-writer", ".ivyea-current", ".ivyea-writer.lock", ".ivyea-admitted-prior",
    ".check-member-grants", ".upgrade-incomplete", ".restore-quarantine", ".enrollment-heads",
])
def test_refuse_markers(lab, name):
    (lab.source / name).touch()
    with pytest.raises(RuntimeError, match="previously marked"):
        lab.pin()


@pytest.mark.parametrize("control", ["current", "protected", "anchor", "ledger", "prior-ticket", "prior-archive"])
def test_refuse_existing_control(lab, control):
    anchor = lab.u["installation_anchor"](lab.source)
    path = {"current": lab.current, "protected": lab.protected, "anchor": anchor,
            "ledger": anchor.with_suffix(".history"), "prior-ticket": lab.vault / ".ivyea-admitted-old",
            "prior-archive": lab.vault / "point-old"}[control]
    path.touch()
    with pytest.raises(RuntimeError):
        lab.pin()


def test_refuse_invalid_service_source_or_changed_pin(lab):
    pin = lab.pin()
    with pytest.raises(RuntimeError, match="non-root"):
        lab.u["fingerprint_root"](lab.source, 0)
    with pytest.raises(RuntimeError, match="non-root"):
        lab.u["stage_root"](lab.source, lab.target, UID, 0, expected=pin)
    with (lab.source / "config").open("rb"), pytest.raises(RuntimeError, match="handle still open"):
        lab.pin()
    lab.source.chmod(0o750)
    with pytest.raises(RuntimeError, match="private root-owned"):
        lab.pin()
    lab.source.chmod(0o700)
    (lab.source / "config").write_text("other")
    with pytest.raises(RuntimeError, match="fingerprint mismatch"):
        lab.stage(pin)
    os.chown(lab.source / "config", UID, GID)
    with pytest.raises(RuntimeError, match="unexpected owner"):
        lab.pin()
    assert not lab.target.exists() and not lab.current.exists() and not lab.protected.exists()


def test_reject_pending_writes_before_copy(lab):
    with closing(sqlite3.connect(lab.source / "jobs.sqlite3")) as db:
        db.execute("CREATE TABLE jobs(status TEXT)")
        db.execute("INSERT INTO jobs VALUES ('running')")
        db.commit()
    with pytest.raises(subprocess.CalledProcessError):
        lab.stage(lab.pin())
    assert not lab.target.exists() and not lab.current.exists() and not lab.protected.exists()


def test_recheck_source_after_archiving(lab, monkeypatch):
    archive = lab.u["archive"]

    def late_write(root, record):
        archive(root, record)
        (lab.source / "config").write_bytes(b"late")

    monkeypatch.setitem(lab.u, "archive", late_write)
    with pytest.raises(RuntimeError, match="source changed"):
        lab.stage(lab.pin())
    assert lab.target.stat().st_uid == 0
    assert not lab.current.exists() and not lab.protected.exists()
