"""Exercise the installed update flow with isolated program slots and real file locks."""
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
import hashlib
import json
import sqlite3

import pytest

from app.core import windows_update as win, writer
from app.services import setup_service as service


def release(tag="v1.14.5", data=b"zip"):
    name = f"IvyeaOps-Windows-x64-{tag}.zip"
    return {"tag_name": tag, "assets": [{
        "name": name, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": f"https://github.com/Hector-xue/IvyeaOps/releases/download/{tag}/{name}",
    }]}


def test_manual_check_does_not_claim_current_on_failure(monkeypatch):
    monkeypatch.setattr(service, "app_version", lambda: "v1.14.4")
    replies = iter([OSError(), {"tag_name": "dev"}, release("v1.14.4"), release()])
    def request(req, timeout):
        assert req.get_header("Cache-control") == "no-cache"
        if req.full_url == service.sources.FEED:
            return BytesIO(b"{}")
        item = next(replies)
        if isinstance(item, OSError):
            raise item
        return BytesIO(json.dumps(item).encode())
    monkeypatch.setattr(service.urllib.request, "urlopen", request)
    for _ in range(2):
        result = service.update_info()
        assert not result["latest"] and "已是最新" not in result["detail"]
    assert "已是最新" in service.update_info()["detail"]
    assert service.update_info()["update_available"]
    monkeypatch.setattr(service, "app_version", lambda: "dev")
    monkeypatch.setattr(service.sources, "lookup", lambda: dict(release(), source="github"))
    assert "无法识别" in service.update_info()["detail"]


def archive(extra=""):
    stream = BytesIO()
    with ZipFile(stream, "w") as zf:
        for name, value in {**win.MARKERS, "VERSION": "v1.14.5", win.EXE: "bin",
                            "_internal/python.dll": "dll", "client/dist/index.html": "web"}.items():
            zf.writestr("IvyeaOps/" + name, value)
        if extra:
            zf.writestr("IvyeaOps/" + extra, "forbidden")
    return stream.getvalue()


@pytest.fixture
def installation(tmp_path, monkeypatch):
    for key in ("IVYEA_OPS_CUSTODY_DIR", "IVYEA_OPS_CONTROL_DIR", "IVYEA_OPS_ROOT"):
        monkeypatch.delenv(key, raising=False)
    home = tmp_path / "工作台 Test"
    home.mkdir()
    with ZipFile(BytesIO(archive())) as zf:
        win.extract(zf, home, "v1.14.5")
    (home / "VERSION").write_text("v1.14.4")
    (home / "server").mkdir()
    (home / "server/.env").write_text("example config")
    with writer.lease(home / "data"):
        (home / "data/example").write_bytes(b"live")
    assert win.eligible(home, home / "data") == home
    new = home / win.SLOTS / "v1.14.5-abcdefgh"
    new.mkdir(parents=True)
    with ZipFile(BytesIO(archive())) as zf:
        win.extract(zf, new, "v1.14.5")
    return home, new


@pytest.mark.parametrize("extra", ["data/example", "../config", "server/.env", "client/../old",
                                   "client/CON.txt", "docs/aux.log", "docs/x:y", r"docs\..\data"])
def test_rejects_unsafe_archives(tmp_path, extra):
    with ZipFile(BytesIO(archive(extra))) as zf, pytest.raises(RuntimeError):
        win.extract(zf, tmp_path, "v1.14.5")
    assert not list(tmp_path.iterdir())


def test_verified_download_and_retry(installation, monkeypatch):
    home, _ = installation
    data = archive()
    tag = "v1.14.5"
    fixture = release(tag, data)
    args = service._windows_asset(fixture)
    fixture["assets"][0]["browser_download_url"] = "https://example.org/another.zip"
    with pytest.raises(ValueError):
        service._windows_asset(fixture)
    monkeypatch.setattr(service, "_UPDATE_STATE", {"phase": "downloading", "target": tag})
    monkeypatch.setattr(service, "_CANDIDATE", None)
    monkeypatch.setattr(service.urllib.request, "urlopen", lambda *a, **k: BytesIO(data))
    service._update_download_worker(home, tag, args[0], len(data), "0"*64)
    assert service.update_progress()["phase"] == "error" and service._CANDIDATE is None
    service._update_download_worker(home, tag, *args)
    assert service.update_progress()["phase"] == "downloaded"
    assert service.update_progress()["percent"] == 100
    assert win.owner(service._CANDIDATE) == home
    assert win.active(home) == home


def test_wrong_target_and_duplicate_install(installation, monkeypatch):
    home, new = installation
    monkeypatch.setattr(service, "_runtime_root", lambda: home)
    monkeypatch.setattr(service, "_windows_update_supported", lambda _: True)
    monkeypatch.setattr(service, "_UPDATE_STATE", {"phase": "downloaded", "target": "v1.14.5"})
    monkeypatch.setattr(service, "_CANDIDATE", new)
    monkeypatch.setattr(service, "_CANDIDATE_PROOF", win.file_proof(new))
    calls = []
    monkeypatch.setattr(win, "launch", lambda *a: calls.append(a))
    with pytest.raises(service.ServiceError):
        service.update_install("v1.14.6")
    assert not calls
    assert service.update_install("v1.14.5")["ok"]
    assert service.update_install("v1.14.5")["ok"]
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [False, True])
def test_health_and_program_only_recovery(installation, monkeypatch, failure):
    home, new = installation
    binding = win.identity(home)
    started, stopped = [], []
    def spawn(folder, *args):
        started.append(folder)
        return SimpleNamespace(poll=lambda: None, terminate=lambda: stopped.append(folder), wait=lambda **k: 0)
    def health(proc, port, tag):
        assert win.active(home) == home
        if tag == "v1.14.5":
            (home / "data/example").write_bytes(b"last write")
            return not failure
        return tag == "v1.14.4"
    monkeypatch.setattr(win, "spawn", spawn)
    monkeypatch.setattr(win, "healthy", health)
    if failure:
        with pytest.raises(RuntimeError, match="启动失败"):
            win.switch(home, home, new, "v1.14.5", 8001, binding)
        assert started == [new, home] and stopped == [new]
        assert win.active(home) == home and win.record(home / win.STATUS)["phase"] == "error"
    else:
        win.switch(home, home, new, "v1.14.5", 8001, binding)
        assert win.active(home) == new and win.eligible(new, home / "data") == home
        assert win.dispatch(home, []) == 0 and started == [new, new] and not stopped
    assert win.identity(home) == binding
    assert (home / "data/example").read_bytes() == b"last write"
    assert (home / "server/.env").read_text() == "example config"


def test_update_only_blocks_live_report_leases(installation, monkeypatch):
    import psutil
    import time

    home, _ = installation
    now = time.time()
    path = home / "data/lingxing_reports.sqlite3"
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: pid == 321)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE leases(rev TEXT PRIMARY KEY, owner TEXT, until_ts REAL)")
        db.executemany("INSERT INTO leases VALUES(?,?,?)", [
            ("expired", "321/old", now - 60),
            ("crashed", "123/gone", now + 60),
        ])
    win.check_busy(home)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM leases").fetchone()[0] == 2
        db.execute("INSERT INTO leases VALUES('live', '321/current', ?)", (now + 60,))
    with pytest.raises(RuntimeError, match="正在执行"):
        win.check_busy(home)


def test_busy_or_invalid_identity(installation):
    home, _ = installation
    with sqlite3.connect(home / "data/jobs.sqlite3") as db:
        db.execute("create table jobs(status text)")
        db.execute("insert into jobs values('running')")
    with pytest.raises(RuntimeError, match="正在执行"):
        win.check_busy(home)
    (home / "data/.ivyea-writer").write_text("unknown")
    with pytest.raises(RuntimeError):
        win.eligible(home, home / "data")


@pytest.mark.parametrize("success", [True, False])
def test_first_update_bridge_preserves_old_installation(installation, monkeypatch, tmp_path, success):
    home, _ = installation
    monkeypatch.delenv("IVYEA_OPS_DATA_DIR", raising=False)
    source = tmp_path / "new"
    source.mkdir()
    with ZipFile(BytesIO(archive())) as zf:
        win.extract(zf, source, "v1.14.5")
    (home / "VERSION").write_text("v1.14.3")
    (home / "docs/windows-update.txt").unlink()
    config = "IVYEA_OPS_SECRET=synthetic"
    (home / "server/.env").write_text(config)
    proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda **k: 0)
    monkeypatch.setattr(win, "spawn", lambda *a: proc)
    monkeypatch.setattr(win, "healthy", lambda *a: success)
    if success:
        slot = win.bridge(source, home)
        assert win.active(home) == slot and win.eligible(slot, home / "data") == home
        assert (home / "IvyeaOpsServer.pre-update").read_bytes() == b"bin"
    else:
        with pytest.raises(RuntimeError, match="启动失败"):
            win.bridge(source, home)
        assert win.active(home) == home and (home / win.EXE).read_bytes() == b"bin"
    assert (home / "server/.env").read_text() == config
    assert (home / "data/example").read_bytes() == b"live"

@pytest.mark.parametrize("previous_slot", [True, False])
@pytest.mark.parametrize("success", [True, False])
def test_offline_bridge_for_api_limited_versions(installation, monkeypatch, tmp_path, previous_slot, success):
    home, installed = installation
    monkeypatch.delenv("IVYEA_OPS_DATA_DIR", raising=False)
    source = tmp_path / "offline"
    source.mkdir()
    with ZipFile(BytesIO(archive())) as zf:
        win.extract(zf, source, "v1.14.5")
    (source / "VERSION").write_text("v1.14.6")
    (home / "server/.env").write_text("IVYEA_OPS_SECRET=synthetic")
    old = installed if previous_slot else home
    if previous_slot:
        win.private_file(home / win.ACTIVE, {"slot":old.name, "identity":win.identity(home), "tag":"v1.14.5"})
    calls = []
    proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda **kw: 0)
    monkeypatch.setattr(win, "spawn", lambda program, *a: calls.append(program) or proc)
    monkeypatch.setattr(win, "healthy", lambda proc, port, version: success or version != "v1.14.6")
    if success:
        new = win.bridge(source, home)
        assert win.active(home) == new and win.eligible(new, home / "data") == home
        assert win.text(new / "VERSION") == "v1.14.6"
        assert win.record(home / win.ACTIVE)["previous"] == (old.name if previous_slot else "base")
        assert calls == [new]
        with pytest.raises(RuntimeError):
            win.bridge(source, home)
    else:
        with pytest.raises(RuntimeError, match="启动失败"):
            win.bridge(source, home)
        assert win.active(home) == old and calls[-1] == old
    assert (home / win.EXE).read_bytes() == (old / win.EXE).read_bytes() == b"bin"
    assert (home / "server/.env").read_text() == "IVYEA_OPS_SECRET=synthetic"
    assert (home / "data/example").read_bytes() == b"live"
    assert not (home / "IvyeaOpsServer.pre-update").exists()


def test_offline_bridge_rejects_unbound_slot(installation, monkeypatch, tmp_path):
    home, installed = installation
    monkeypatch.delenv("IVYEA_OPS_DATA_DIR", raising=False)
    win.private_file(home / win.ACTIVE, {"slot":installed.name, "identity":"wrong", "tag":"v1.14.5"})
    source = tmp_path / "offline"
    source.mkdir()
    (source / "VERSION").write_text("v1.14.6")
    with pytest.raises(RuntimeError, match="绑定"):
        win.bridge(source, home)
    assert win.active(home) == installed


def test_selected_program_keeps_storage(installation, monkeypatch):
    from app.core import version
    home, new = installation
    monkeypatch.setattr(version.sys, "platform", "win32")
    monkeypatch.setattr(version.sys, "frozen", True, raising=False)
    assert version.storage_root(new) == home
    assert version.storage_root(home) == home


def test_tampered_staging_is_rejected(installation, monkeypatch):
    home, new = installation
    monkeypatch.setattr(service, "_runtime_root", lambda: home)
    monkeypatch.setattr(service, "_windows_update_supported", lambda _: True)
    monkeypatch.setattr(service, "_UPDATE_STATE", {"phase": "downloaded", "target": "v1.14.5"})
    monkeypatch.setattr(service, "_CANDIDATE", new)
    monkeypatch.setattr(service, "_CANDIDATE_PROOF", win.file_proof(new))
    (new / win.EXE).write_bytes(b"altered")
    with pytest.raises(service.ServiceError, match="重新下载"):
        service.update_install("v1.14.5")
    assert service.update_progress()["phase"] == "error"
    assert win.active(home) == home
