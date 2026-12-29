"""Production entrypoints against synthetic files only."""
import asyncio
import json
from pathlib import Path
import runpy
import sys
import zipfile

import pytest

from app.core import backup, hub_settings as hs, secrets
from app.core.config import settings


@pytest.fixture
def offline(tmp_path, monkeypatch):
    root = tmp_path / "isolated"
    root.mkdir()
    monkeypatch.setattr(settings, "data_dir", root)
    assert hs._path().parent == secrets._key_path().parent == root
    monkeypatch.setattr(sys, "path", list(sys.path))
    main = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "migrate.py"))["main"]

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["migrate", *map(str, args)])
        return main()
    return root, cli


def test_export_preserves_existing_and_dangling_destinations(offline, tmp_path):
    root, cli = offline
    (root / "metadata").write_bytes(b"new")
    target = tmp_path / "one.zip"
    target.write_bytes(b"old")
    assert cli("export", "--out", target) != 0
    assert target.read_bytes() == b"old"
    alias = tmp_path / "alias.zip"
    alias.symlink_to(tmp_path / "missing")
    assert cli("export", "--out", alias) != 0
    assert alias.is_symlink()
    fresh = tmp_path / "fresh.zip"
    assert cli("export", "--out", fresh) == 0 and backup.inspect(fresh)["ok"]


def test_import_cannot_populate_a_user_under_live_root(offline, tmp_path):
    root, cli = offline
    (root / "metadata").write_bytes(b"old")
    package = backup.create()
    victim = root / "users" / "7"
    assert cli("import", package, "--into", victim, "--yes") != 0
    assert not victim.exists()
    standalone = tmp_path / "offline"
    assert cli("import", package, "--into", standalone, "--yes") == 0
    assert (standalone / ".restore-quarantine").exists()
    assert (standalone / "metadata").read_bytes() == b"old"


@pytest.mark.parametrize("content", [
    b'{"secret":"enc:v1:broken"}',
    b'{"secret":"enc:v1:broken","secret":"other"}',
])
def test_downgrade_never_destroys_ambiguous_configuration(offline, content):
    hs._path().write_bytes(content)
    with pytest.raises(ValueError):
        secrets.decrypt_settings_file_in_place()
    assert hs._path().read_bytes() == content


def test_custom_model_in_legacy_backup_has_no_clear_key(offline):
    conf = json.dumps([{"id": "one", "api_key": "synthetic-private-model"}])
    hs._path().write_text(json.dumps({"lingxing_custom_models": conf}), encoding="utf-8")
    with zipfile.ZipFile(backup.create()) as package:
        data = package.read("files/hub_settings.json")
        assert b"synthetic-private-model" not in data
        assert secrets.decrypt_mapping(json.loads(data))["lingxing_custom_models"] == conf


def test_structured_result_distinguishes_failed_persistence(monkeypatch):
    from app.services import deep_analysis as svc, report_history

    async def result(*args):
        return {"count": 0}

    def fail(**kwargs):
        raise report_history.HistoryUnavailable("private details")

    monkeypatch.setattr(svc.sif_service, "keyword_competition", result)
    monkeypatch.setattr(svc, "save_history", fail)
    response = asyncio.run(svc.keyword_competition("sample"))
    assert response["ok"] and response["data"] == {"count": 0}
    assert response["history_saved"] is False and "未保存" in response["warning"]
    assert "private" not in str(response)


def test_old_package_duplicate_settings_not_published(offline, tmp_path):
    import hashlib
    target = tmp_path / "archive.zip"
    settings_name = "files/hub_settings.json"
    payload = b'{"a":1,"a":2}'
    with zipfile.ZipFile(target, "w") as z:
        z.writestr(settings_name, payload)
        z.writestr(backup.MANIFEST, json.dumps({"format": 1, "entries": [
            {"path": settings_name, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
        ]}))
    destination = tmp_path / "new"
    assert not backup.restore(target, dry_run=False, data_dir=destination)["ok"]
    assert not destination.exists()


def test_concurrent_password_updates_are_conditional(offline):
    hs.save({"password_hash": "first"})
    hs.save({"password_hash": "second"}, expected_password_hash="first")
    with pytest.raises(ValueError):
        hs.save({"password_hash": "stale"}, expected_password_hash="first")
    assert hs.get("password_hash") == "second"


def test_external_root_does_not_mix_source_and_local_keys(offline, tmp_path, monkeypatch):
    root, _ = offline
    wrong = secrets.master_key()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(settings, "data_dir", other)
    assert secrets.master_key() != wrong
    raw = b'{"sorftime_key":"fixture"}'
    (other / "hub_settings.json").write_bytes(raw)
    destination = tmp_path / "archives"
    monkeypatch.setattr(settings, "data_dir", root)
    with pytest.raises(ValueError, match="主密钥"):
        backup.create(data_dir=other, dest_dir=destination, passphrase="fixture")
    assert not list(destination.glob("*.zip"))
    assert (other / "hub_settings.json").read_bytes() == raw
    monkeypatch.setattr(settings, "data_dir", other)
    archive = backup.create(data_dir=other, dest_dir=destination, passphrase="fixture")
    target = tmp_path / "recover"
    assert backup.restore(archive, data_dir=target, passphrase="fixture", dry_run=False)["ok"]
    monkeypatch.setattr(settings, "data_dir", target)
    assert hs.get("sorftime_key") == "fixture"


@pytest.mark.parametrize("dest", ["users/7", "fresh", "jobs/stageload", "alias/8"])
def test_direct_restore_cannot_publish_below_active_root(offline, tmp_path, dest):
    root, _ = offline
    (root / "metadata").write_bytes(b"synthetic")
    package = backup.create()
    target = root / dest
    if dest.startswith("alias/"):
        (root / "users").mkdir()
        (tmp_path / "alias").symlink_to(root / "users", target_is_directory=True)
        target = tmp_path / dest
    assert not target.exists()
    assert not backup.restore(package, data_dir=target, dry_run=False)["ok"]
    assert not target.exists()
    assert (root / "metadata").read_bytes() == b"synthetic"
    copy = tmp_path / "standalone"
    assert backup.restore(package, data_dir=copy, dry_run=False)["ok"]
    assert (copy / ".restore-quarantine").is_file()
    assert (copy / "metadata").read_bytes() == b"synthetic"


def test_relative_restore_repeated_preview_then_retry_preserves_newer_data(offline, tmp_path, monkeypatch):
    root, cli = offline
    (root / "metadata").write_bytes(b"first")
    archive = backup.create()
    monkeypatch.chdir(tmp_path)
    args = ("import", archive, "--into", "./offline")
    assert cli(*args, "--yes") == 0
    item = tmp_path / "offline/metadata"
    assert item.read_bytes() == b"first"
    item.write_bytes(b"newer")
    assert cli(*args) == 0
    assert "metadata" in backup.restore(archive, data_dir=Path("./offline"))["will_overwrite"]
    assert cli(*args, "--yes") != 0
    assert item.read_bytes() == b"newer"
