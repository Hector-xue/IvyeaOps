"""Offline staging contracts, using synthetic wheel contents and no interpreter writes."""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "stage_runtime.py"
spec = importlib.util.spec_from_file_location("stage_runtime", SCRIPT)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(runtime, "ROOT", root)
    monkeypatch.setattr(runtime, "TOOLS", {})
    monkeypatch.setattr(runtime, "target_platform", lambda: "linux")
    for key in ("IVYEA_HOME", "IVYEA_OPS_DATA_DIR", "VIRTUAL_ENV", "CONDA_PREFIX",
                "IVYEA_OPS_SKILLS_ROOT", "IVYEA_OPS_STUDIO_ROOT", "IVYEA_OPS_ROOT", "HERMES_HOME"):
        monkeypatch.setenv(key, str(root / key))
    monkeypatch.setattr(runtime, "install", lambda *args: pytest.fail("unverified input reached installer"))
    lock = root / "server/locks/linux-312.txt"
    lock.parent.mkdir(parents=True)
    lock.write_bytes(b"demo==1.0\n")
    wheels = root / "media"
    wheels.mkdir()
    wheel = wheels / "demo-1.0-py3-none-any.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("demo.py", b"fixture")
    manifest = root / "SHA256SUMS"
    manifest.write_bytes(f"{digest(wheel)}  {wheel.name}\n".encode("ascii"))
    target = root / "new venv"
    old = root / "old"
    old.mkdir()
    saved = old / "pyvenv.cfg"
    saved.write_bytes(b"old environment")
    args = (target, wheels, manifest, digest(manifest))
    yield SimpleNamespace(root=root, lock=lock, wheels=wheels, wheel=wheel, manifest=manifest,
                          target=target, old=old, args=args)
    assert saved.read_bytes() == b"old environment"


def test_ready_receipt_only_after_success(case, monkeypatch):
    def verify_stage(destination, work, files, target, expected):
        assert destination == case.target and work.parent == destination
        assert not (destination / runtime.READY).exists()
        assert files == {"demo": (case.wheel.name, digest(case.wheel))}
        assert (work / case.wheel.name).read_bytes() == case.wheel.read_bytes()
        assert target == "linux" and expected == {"demo": ("1.0", set())}

    monkeypatch.setattr(runtime, "install", verify_stage)
    runtime.stage(*case.args)
    receipt = case.target / runtime.READY
    assert list(case.target.iterdir()) == [receipt]
    data = json.loads(receipt.read_text(encoding="utf-8"))
    assert data["scope"] == "service-only"
    assert data["lock_sha256"] == digest(case.lock)
    assert data["manifest_sha256"] == digest(case.manifest)
    assert data["packages"] == {"demo": "1.0"}
    with pytest.raises(FileExistsError):
        runtime.stage(*case.args)
    assert json.loads(receipt.read_text(encoding="utf-8")) == data


@pytest.mark.parametrize("failure", [subprocess.CalledProcessError(1, "pip"), KeyboardInterrupt(), OSError("disk")])
def test_incomplete_install_never_reused(case, monkeypatch, failure):
    def fail(*args):
        (case.target / "partial").touch()
        raise failure

    monkeypatch.setattr(runtime, "install", fail)
    with pytest.raises(type(failure)):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()
    assert (case.target / "partial").exists()
    with pytest.raises(FileExistsError):
        runtime.stage(*case.args)


def test_lock_drift_invalidates_stage(case, monkeypatch):
    monkeypatch.setattr(runtime, "install", lambda *args: case.lock.write_bytes(b"demo==2.0\n"))
    with pytest.raises(ValueError, match="Lock changed"):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()


def test_snapshot_requires_space_before_first_copy(case, monkeypatch):
    free = case.wheel.stat().st_size + 64 * 1024**2 - 1
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda _: SimpleNamespace(free=free))
    monkeypatch.setattr(runtime.shutil, "copyfileobj", lambda *a: pytest.fail("copied before checking free space"))
    with pytest.raises(ValueError, match="Insufficient space for wheel snapshot"):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()


def test_recheck_space_after_snapshot(case, monkeypatch):
    before_after = iter([2**30, 64 * 1024**2])
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda _: SimpleNamespace(free=next(before_after)))
    with pytest.raises(ValueError, match="Insufficient space for staged runtime"):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()


def test_low_disk_space_blocks_installer(case, monkeypatch):
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(ValueError, match="Insufficient space"):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()


@pytest.mark.parametrize("damage", ["checksum", "missing", "extra", "untrusted"])
def test_media_integrity(case, damage):
    if damage == "checksum":
        case.wheel.write_bytes(b"tampered")
    elif damage == "missing":
        case.wheel.unlink()
    elif damage == "extra":
        (case.wheels / "extra-1-py3-none-any.whl").touch()
    else:
        case.manifest.write_bytes(b"untrusted")
    with pytest.raises(ValueError, match="Corrupt wheel|differs from manifest|Untrusted manifest"):
        runtime.stage(*case.args)
    assert not (case.target / runtime.READY).exists()


@pytest.mark.parametrize("change", ["wrong-version", "traversal", "url", "duplicate", "missing", "lock-hash"])
def test_unexpected_input_rejected_before_creation(case, change):
    line = case.manifest.read_bytes()
    if change == "lock-hash":
        case.lock.write_bytes(b"demo==1.0 --hash=sha256:" + b"0" * 64 + b"\n")
    else:
        case.manifest.write_bytes({
            "traversal": line.replace(b"demo", b"../demo"),
            "url": line.replace(b"demo", b"https://invalid.example/demo"),
            "wrong-version": line.replace(b"1.0", b"2.0"),
            "duplicate": line + line,
            "missing": b"",
        }[change])
    with pytest.raises(ValueError, match="Lock mismatch|Expected SHA|duplicate wheel|Missing wheels"):
        runtime.stage(*case.args[:-1], digest(case.manifest))
    assert not case.target.exists()


@pytest.mark.parametrize("key", ["IVYEA_OPS_DATA_DIR", "IVYEA_HOME", "VIRTUAL_ENV", "CONDA_PREFIX"])
def test_protected_paths(case, monkeypatch, key):
    monkeypatch.setenv(key, str(case.root))
    with pytest.raises(ValueError, match="Protected destination"):
        runtime.stage(*case.args)
    assert not case.target.exists()


@pytest.mark.parametrize("variable,relative", [
    ("IVYEA_OPS_ROOT", "data"), ("IVYEA_OPS_ROOT", "server"),
    ("HERMES_HOME", "skills"), ("HERMES_HOME", "skill-studio"),
    ("IVYEA_OPS_SKILLS_ROOT", ""), ("IVYEA_OPS_STUDIO_ROOT", ""),
])
def test_external_paths_protected_before_creation(case, monkeypatch, variable, relative):
    deployed = case.root / "deployed"
    parent = deployed / relative
    parent.mkdir(parents=True)
    monkeypatch.delenv("IVYEA_OPS_DATA_DIR")
    value = f"  {deployed}  " if variable == "IVYEA_OPS_ROOT" else str(deployed)
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValueError, match="Protected destination"):
        runtime.stage(parent / "new", *case.args[1:])
    assert not (parent / "new").exists()


def test_protect_ancestors_and_bundled_skills(case, monkeypatch):
    monkeypatch.setenv("IVYEA_OPS_SKILLS_ROOT", str(case.target / "nested"))
    with pytest.raises(ValueError, match="Protected destination"):
        runtime.stage(*case.args)
    assert not case.target.exists()
    skills = case.root / "skills"
    skills.mkdir()
    with pytest.raises(ValueError, match="Protected destination"):
        runtime.stage(skills / "new", *case.args[1:])
    assert not (skills / "new").exists()


def test_default_data_locations_protected(case, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: case.root))
    for root in (case.root / "data", case.root / ".ivyea"):
        root.mkdir()
        with pytest.raises(ValueError, match="Protected destination"):
            runtime.stage(root / "new", *case.args[1:])
        assert not (root / "new").exists()


def test_existing_venv_media_server_and_active_prefix_protected(case, monkeypatch):
    for root in (case.old, case.wheels, case.root / "server"):
        with pytest.raises(ValueError, match="Protected destination|existing environment"):
            runtime.stage(root / "new", *case.args[1:])
        assert not (root / "new").exists()
    monkeypatch.setattr(runtime, "sys", SimpleNamespace(prefix=str(case.root), base_prefix=case.root.anchor))
    with pytest.raises(ValueError, match="Protected destination"):
        runtime.stage(*case.args)
    runtime.sys.prefix = runtime.sys.base_prefix
    runtime.check_destination(case.target, case.wheels)


def test_unc_blocked_before_filesystem_access():
    # PureWindowsPath has no resolve/stat method, even on POSIX.
    for path in (r"\\host\share\media", r"\\?\UNC\host\share\manifest"):
        with pytest.raises(ValueError, match="UNC"):
            runtime.local(PureWindowsPath(path))


def test_legacy_interpreter_rejected(monkeypatch):
    monkeypatch.setattr(runtime, "sys", SimpleNamespace(
        implementation=SimpleNamespace(name="cpython"), version_info=(3, 9, 24)))
    with pytest.raises(ValueError, match="CPython 3.12"):
        runtime.target_platform()


def test_inventory_collapses_aliases_only(tmp_path, monkeypatch, capsys):
    site = tmp_path / "lib"
    first = site / "demo-1.0.dist-info"
    first.mkdir(parents=True)
    alias = site / ".." / "lib" / first.name
    second = tmp_path / "other" / first.name
    second.mkdir(parents=True)
    records = [SimpleNamespace(name="demo", version="1.0", _path=p) for p in (first, alias, second)]
    monkeypatch.setattr(importlib.metadata, "distributions", lambda: records)
    exec(runtime.INVENTORY, {})
    assert json.loads(capsys.readouterr().out) == [["demo", "1.0"], ["demo", "1.0"]]


@pytest.mark.parametrize("inventory", ["ok", "duplicate", "unexpected", "missing"])
def test_isolated_install_and_inventory_gate(tmp_path, monkeypatch, inventory):
    target = tmp_path / "new venv"
    work = tmp_path / "scratch"
    work.mkdir()
    for key in ("PIP_INDEX_URL", "PIP_CONFIG_FILE", "PIP_TARGET", "PYTHONPATH", "IVYEA_HOME", "HTTPS_PROXY"):
        monkeypatch.setenv(key, "untrusted")
    filename = "pip-26.3.1-py3-none-any.whl"
    files = {"pip": (filename, "a" * 64)}
    expected = {"pip": ("26.3.1", {"a" * 64})}
    records = [["pip", "26.3.1"]]
    actual = {"ok": records, "duplicate": records * 2, "unexpected": records + [["other", "1"]], "missing": []}
    calls = []

    def collect(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs["check"] and kwargs["cwd"] == work
        assert cmd[1] == "-IB"
        env = kwargs["env"]
        assert env["PIP_CONFIG_FILE"] == os.devnull and env["TMPDIR"] == str(work)
        assert "untrusted" not in env.values()
        return SimpleNamespace(stdout=json.dumps(actual[inventory]).encode("ascii"))

    monkeypatch.setattr(runtime.subprocess, "run", collect)
    if inventory != "ok":
        with pytest.raises(ValueError, match="duplicate installed package"):
            runtime.install(target, work, files, "linux", expected)
    else:
        runtime.install(target, work, files, "linux", expected)
    create, install, check, contract, record = calls
    assert create[2:] == ["-m", "venv", "--without-pip", str(target)]
    for cmd in (install, check, contract, record):
        assert target in Path(cmd[0]).parents
    assert {"--isolated", "--no-index", "--no-deps", "--require-hashes", "--only-binary=:all:"} <= set(install)
    assert install[3:6] == [runtime.BOOTSTRAP, str(target), str(work / filename)]
    assert (work / "offline.txt").read_text(encoding="ascii") == f"./{filename} --hash=sha256:{'a' * 64}\n"
    assert check[-1] == "check"
    assert contract[2:] == [str(runtime.CONTRACT), "--installed", "linux"]
    assert record[-1] == runtime.INVENTORY


@pytest.mark.parametrize("version,ok", [
    ((3, 12, 15), False), ((3, 12, 16), True), ((3, 12, 17), True),
    ((3, 13, 1), False), ((3, 11, 9), False),
])
def test_candidate_patch_floor_without_changing_legacy_support(version, ok, monkeypatch):
    monkeypatch.setattr(runtime, "sys", SimpleNamespace(
        implementation=SimpleNamespace(name="cpython"), version_info=version, platform="linux"))
    if ok:
        assert runtime.target_platform() == "linux"
    else:
        with pytest.raises(ValueError, match="CPython 3.12"):
            runtime.target_platform()
