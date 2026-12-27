"""备份 / 校验 / 恢复。

这批守的是"数据真的拿得回来"，以及三条容易被忽略的：
  · WAL 里还没落盘的事务不能丢（所以必须用在线备份而不是 cp）；
  · 备份包里不能有可用的明文凭据（老装机盘上可能还是明文）；
  · 别人给的备份包里的 ``../`` 不能解压穿越出去。
"""
from __future__ import annotations

import json
import sqlite3
import zipfile

import pytest

from app.core import backup, secrets

SECRET = "sk-livekey1234567890ABCDEFghij"
PASSPHRASE = "correct horse battery staple"


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    tmp_path = tmp_path / "source"
    tmp_path.mkdir()
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    conn = sqlite3.connect(tmp_path / "biz.sqlite3")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, asin TEXT)")
    conn.executemany("INSERT INTO orders(asin) VALUES(?)", [("B01",), ("B02",), ("B03",)])
    conn.commit()
    conn.close()

    (tmp_path / "hub_settings.json").write_text(
        json.dumps({"deepseek_api_key": SECRET, "hermes_base_url": "http://x"}),
        encoding="utf-8")
    (tmp_path / "imagegen-jobs").mkdir()
    (tmp_path / "imagegen-jobs" / "big.png").write_bytes(b"x" * 2048)
    return tmp_path


def _names(path):
    with zipfile.ZipFile(path) as zf:
        return set(zf.namelist())


# ── 备份内容 ────────────────────────────────────────────────────────────

def test_backup_contains_databases_and_config(data_dir):
    names = _names(backup.create(data_dir=data_dir))
    assert "db/biz.sqlite3" in names
    assert "files/hub_settings.json" in names
    assert backup.MANIFEST in names


def test_wal_and_shm_are_not_included(data_dir):
    """在线备份产出的是一致快照，包里不该有 -wal/-shm（带了反而会造成不一致）。"""
    (data_dir / "biz.sqlite3-wal").write_bytes(b"junk")
    (data_dir / "biz.sqlite3-shm").write_bytes(b"junk")
    names = _names(backup.create(data_dir=data_dir))
    assert not any(n.endswith(("-wal", "-shm")) for n in names)


def test_media_is_excluded_by_default(data_dir):
    """data 目录实测 429MB，其中大头是可再生的图片 —— 默认不收。"""
    assert not any("imagegen-jobs" in n for n in _names(backup.create(data_dir=data_dir)))
    assert any("imagegen-jobs" in n
               for n in _names(backup.create(data_dir=data_dir, include_media=True)))


def test_backup_never_swallows_other_backups_or_itself(data_dir):
    """备份包默认就落在 data/backups。如果那个目录被当成普通媒体目录收进去，
    开了 include_media 之后每个新包都会装进此前所有的包（体积滚雪球），还会把
    **正在写的这个包自己**的半成品读进去 —— 压缩流已经开着，文件就在磁盘上长。
    """
    old = data_dir / "backups"
    old.mkdir(exist_ok=True)
    (old / "ivyea-ops-backup-20200101-000000.zip").write_bytes(b"P" * 5000)

    names = _names(backup.create(data_dir=data_dir, include_media=True))
    assert any(n.startswith("files/imagegen-jobs/") for n in names)   # 媒体确实收了
    assert not [n for n in names if "backups/" in n], f"备份把备份收进去了：{names}"


def test_backup_excludes_its_own_output_dir_even_when_relocated(data_dir):
    """用户可以把输出目录指到 data_dir 里的别处，同样不能收自己。"""
    out = data_dir / "exports"
    names = _names(backup.create(out, data_dir=data_dir, include_media=True))
    assert not [n for n in names if "files/exports/" in n]


def test_backup_never_carries_plaintext_credentials(data_dir):
    """老装机盘上可能还是明文；直接塞进备份等于把密钥随备份一起发出去。"""
    path = backup.create(data_dir=data_dir)
    assert SECRET.encode() not in path.read_bytes()

    with zipfile.ZipFile(path) as zf:
        cfg = json.loads(zf.read("files/hub_settings.json").decode("utf-8"))
    assert cfg["deepseek_api_key"].startswith("enc:v1:")
    assert cfg["hermes_base_url"] == "http://x"       # 非凭据保持可读


def test_master_key_only_travels_when_a_passphrase_is_given(data_dir):
    secrets.master_key()          # 生成 .master.key

    plain = backup.create(data_dir=data_dir)
    assert "secrets/master.key.enc" not in _names(plain)
    assert backup.inspect(plain)["master_key_included"] is False

    sealed = backup.create(data_dir=data_dir, passphrase=PASSPHRASE)
    assert "secrets/master.key.enc" in _names(sealed)
    # 主密钥即使带上也必须是密文
    raw_key = (data_dir / ".master.key").read_bytes()
    assert raw_key not in sealed.read_bytes()


# ── 校验 ────────────────────────────────────────────────────────────────

def test_inspect_accepts_a_good_backup(data_dir):
    report = backup.inspect(backup.create(data_dir=data_dir, passphrase=PASSPHRASE))
    assert report["ok"] is True
    assert report["manifest"]["format"] == backup.FORMAT_VERSION


def test_missing_master_key_is_a_warning_not_a_failure(data_dir):
    """没带密钥仍然是个可用的备份 —— 只是恢复后要重填 key。"""
    report = backup.inspect(backup.create(data_dir=data_dir))
    assert report["ok"] is True
    assert any("主密钥" in p for p in report["problems"])


def test_inspect_detects_tampering(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir)
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(broken, "w") as dst:
        for name in src.namelist():
            blob = src.read(name)
            if name == "files/hub_settings.json":
                blob = b'{"tampered": true}'
            dst.writestr(name, blob)
    report = backup.inspect(broken)
    assert report["ok"] is False
    assert any("损坏" in p for p in report["problems"])


def test_inspect_rejects_a_non_backup_zip(tmp_path):
    junk = tmp_path / "junk.zip"
    with zipfile.ZipFile(junk, "w") as zf:
        zf.writestr("hello.txt", "hi")
    assert backup.inspect(junk)["ok"] is False


# ── 恢复 ────────────────────────────────────────────────────────────────

def test_restore_roundtrip_preserves_every_row(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir, passphrase=PASSPHRASE)

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    report = backup.restore(path, passphrase=PASSPHRASE, dry_run=False, data_dir=fresh)
    assert report["ok"] and report["restored"] >= 2

    conn = sqlite3.connect(fresh / "biz.sqlite3")
    rows = [r[0] for r in conn.execute("SELECT asin FROM orders ORDER BY id")]
    conn.close()
    assert rows == ["B01", "B02", "B03"], "恢复后数据对不上"


def test_restore_recovers_secrets_when_the_passphrase_is_supplied(data_dir, tmp_path):
    from app.core import hub_settings

    hub_settings.save({"deepseek_api_key": SECRET})
    path = backup.create(data_dir=data_dir, passphrase=PASSPHRASE)

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    backup.restore(path, passphrase=PASSPHRASE, dry_run=False, data_dir=fresh)

    from app.core.config import settings
    settings.data_dir = fresh
    assert hub_settings.get("deepseek_api_key") == SECRET, "带口令的备份必须能完整恢复"


def test_dry_run_is_the_default_and_changes_nothing(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir)
    fresh = tmp_path / "fresh"
    fresh.mkdir()

    report = backup.restore(path, data_dir=fresh)       # 不传 dry_run
    assert report["dry_run"] is True
    assert report["restored"] == 0
    assert list(fresh.iterdir()) == [], "干跑不该写任何文件"


def test_dry_run_reports_what_would_be_overwritten(data_dir):
    path = backup.create(data_dir=data_dir)
    report = backup.restore(path, data_dir=data_dir)
    assert "biz.sqlite3" in report["will_overwrite"]


def test_wrong_passphrase_fails_closed(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir, passphrase=PASSPHRASE)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    report = backup.restore(path, passphrase="猜错的口令", dry_run=False, data_dir=fresh)
    assert report["ok"] is False
    assert any("口令" in p for p in report["problems"])
    assert list(fresh.iterdir()) == [], "口令不对时不该写进去一半"


def test_sealed_backup_without_passphrase_is_refused(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir, passphrase=PASSPHRASE)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    report = backup.restore(path, dry_run=False, data_dir=fresh)
    assert report["ok"] is False


def test_restore_blocks_zip_path_traversal(data_dir, tmp_path):
    """别人给的备份包不能无条件信 —— ../ 是经典的解压穿越写法。"""
    path = backup.create(data_dir=data_dir)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(evil, "w") as dst:
        manifest = json.loads(src.read(backup.MANIFEST).decode("utf-8"))
        payload = b"pwned"
        import hashlib
        manifest["entries"].append({
            "path": "files/../../escaped.txt", "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest()})
        for name in src.namelist():
            if name != backup.MANIFEST:
                dst.writestr(name, src.read(name))
        dst.writestr("files/../../escaped.txt", payload)
        dst.writestr(backup.MANIFEST, json.dumps(manifest))

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    backup.restore(evil, dry_run=False, data_dir=fresh)
    assert not (tmp_path.parent / "escaped.txt").exists()
    assert not (tmp_path / "escaped.txt").exists()


# ── 保留策略 ────────────────────────────────────────────────────────────

def test_prune_keeps_the_newest_n(data_dir):
    import os
    import time

    made = []
    for i in range(5):
        p = data_dir / "backups" / f"ivyea-ops-backup-2026010{i}-000000.zip"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        os.utime(p, (time.time() + i, time.time() + i))
        made.append(p)

    assert backup.prune(keep=2, data_dir=data_dir) == 3
    left = sorted(p.name for p in (data_dir / "backups").glob("*.zip"))
    assert left == sorted(p.name for p in made[-2:])


# ── 接口 ────────────────────────────────────────────────────────────────

def test_backup_endpoints_require_admin():
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    assert c.post("/api/admin/backup", json={}).status_code in (401, 403)
    assert c.get("/api/admin/backups").status_code in (401, 403)
    assert c.post("/api/admin/restore", json={"path": "x"}).status_code in (401, 403)


def test_restore_endpoint_refuses_to_execute_without_confirm(data_dir):
    """恢复不可逆：干跑报告和执行之间必须隔着一次有意识的确认。"""
    from fastapi.testclient import TestClient

    from app.core import security as sec
    from app.main import app

    from app import main as main_mod

    path = backup.create(data_dir=data_dir)
    app.dependency_overrides[sec.require_admin] = lambda: "admin"
    # POST 到 /api/ 会先过 CSRF Origin 守卫；不带 Origin 会被它 403 掉，
    # 那样测出来的就不是"确认开关"而是守卫本身。
    origin = next(iter(main_mod._ALLOWED), "http://testserver")
    hdr = {"Origin": origin}
    try:
        c = TestClient(app)
        r = c.post("/api/admin/restore", json={"path": str(path), "dry_run": False}, headers=hdr)
        assert r.status_code == 400, r.text
        assert "confirm" in r.text

        ok = c.post("/api/admin/restore", json={"path": str(path)}, headers=hdr)  # 默认干跑
        assert ok.status_code == 200, ok.text
        assert ok.json()["dry_run"] is True
    finally:
        app.dependency_overrides.pop(sec.require_admin, None)

def test_nested_wal_snapshot_same_names(data_dir, tmp_path):
    from contextlib import ExitStack, closing
    import sqlite3

    with ExitStack() as stack:
        for user in ("a", "b"):
            path = data_dir / user / "history.db"
            path.parent.mkdir()
            c = stack.enter_context(closing(sqlite3.connect(path)))
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE events(name)")
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            c.execute("INSERT INTO events VALUES(?)", (user,))
            c.commit()
        package = backup.create(data_dir=data_dir)
        target = tmp_path / "roundtrip"
        assert backup.restore(package, data_dir=target, dry_run=False)["ok"]
        for user in ("a", "b"):
            with closing(sqlite3.connect(target / user / "history.db")) as c:
                assert c.execute("SELECT * FROM events").fetchall() == [(user,)]

def test_encrypted_key_separate(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir)
    sealed = backup.export_key("separate-dummy-password", data_dir)
    assert backup.restore(path, passphrase="separate-dummy-password", sealed_key=sealed, data_dir=tmp_path)["independent_key"]
    assert not backup.restore(path, passphrase="mismatch", sealed_key=sealed, data_dir=tmp_path)["ok"]


def test_restore_protects_live_transactions_and_keeps_media(data_dir, tmp_path):
    path = backup.create(data_dir=data_dir, include_media=True)
    backup.create(data_dir=data_dir)
    backup.prune(keep=1, data_dir=data_dir)
    assert path.exists()
    fresh = tmp_path / "restore"
    fresh.mkdir()
    sidecar = fresh / "biz.sqlite3-wal"
    sidecar.write_bytes(b"pending")
    assert not backup.restore(path, data_dir=fresh, dry_run=False)["ok"]
    assert list(fresh.iterdir()) == [sidecar]
    assert sidecar.read_bytes() == b"pending"


def test_migrate_key_file_prompt_and_full_restore(data_dir, tmp_path, monkeypatch):
    import getpass
    import runpy
    import sys
    from pathlib import Path
    from app.core.config import settings

    archive = backup.create(data_dir=data_dir, include_media=True)
    independent = tmp_path / "independent.enc"
    independent.write_text(backup.export_key(PASSPHRASE, data_dir), encoding="ascii")
    target = tmp_path / "clean"
    monkeypatch.setattr(settings, "data_dir", target)
    monkeypatch.setattr(getpass, "getpass", lambda *_: PASSPHRASE)
    monkeypatch.setattr(sys, "path", list(sys.path))
    main = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "migrate.py"))["main"]
    command = ["migrate", "import", str(archive), "--key-file", str(independent)]
    monkeypatch.setattr(sys, "argv", command)
    assert main() == 0 and not target.exists()
    monkeypatch.setattr(sys, "argv", [*command, "--yes"])
    assert main() == 0
    assert (target / ".master.key").read_bytes() == (data_dir / ".master.key").read_bytes()
    assert (target / "biz.sqlite3").is_file()


@pytest.mark.parametrize("media", [False, True])
def test_login_caches_not_portable(data_dir, media):
    from app.services import lingxing_openapi as lo, store_accounts

    marker = "synthetic-session-only"
    for number in (0, 4):
        account = store_accounts.Account(f"slot{number}", number, "test", "lingxing",
                                         "https://example.invalid", "dummy", "dummy")
        lo._save_token({"access_token": marker, "refresh_token": marker}, account)
        assert marker in lo._token_path(account).read_text("utf-8")
    for rel in ("cli_accounts/codex/_backup/auth.json", "cli_accounts/claude/_login/slot/.credentials.json",
                "shared_layer_tokens.json", "mcp_oauth.json", "users/117/lingxing_token.cache.json"):
        path = data_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"access_token": marker}), "utf-8")
    (data_dir / "fx_rates_cache.json").write_text("{}", "utf-8")
    archive = backup.create(data_dir=data_dir, include_media=media, passphrase=PASSPHRASE if media else "")
    with zipfile.ZipFile(archive) as zf:
        assert "files/fx_rates_cache.json" in zf.namelist()
        assert not [name for name in zf.namelist() if marker.encode() in zf.read(name)]


def test_destination_cannot_hide_user_history(data_dir):
    user = data_dir / "users" / "117"
    user.mkdir(parents=True)
    (user / "history.json").write_text("history", "utf-8")
    for directory in (user, user.parent, user / "exports"):
        with pytest.raises(ValueError, match="备份目录"):
            backup.create(data_dir=data_dir, dest_dir=directory)
    assert not list(user.parent.rglob("*.zip"))
    out = data_dir / "exports"
    for _ in range(2):
        with zipfile.ZipFile(backup.create(data_dir=data_dir, dest_dir=out)) as zf:
            assert zf.read("files/users/117/history.json") == b"history"
            assert not any(entry.endswith(".zip") for entry in zf.namelist())


def test_legacy_login_cache_stays_in_original_archive(data_dir, tmp_path):
    import hashlib

    archive = data_dir / "legacy.zip"
    entries = []
    with zipfile.ZipFile(archive, "w") as zf:
        for path in ("files/lingxing_token.json", "files/cli_accounts/codex/1/auth.json",
                     "files/users/117/history.json"):
            zf.writestr(path, b"old")
            entries.append({"path": path, "bytes": 3, "sha256": hashlib.sha256(b"old").hexdigest()})
        zf.writestr(backup.MANIFEST, json.dumps({"format": 1, "entries": entries}))
    target = tmp_path / "empty"
    for dry in (True, False):
        report = backup.restore(archive, data_dir=target, dry_run=dry)
        assert report["ok"] and report["skipped_login_caches"] == 2
        assert report["restored"] == (0 if dry else 1)
    assert (target / "users/117/history.json").read_bytes() == b"old"
    assert not (target / "lingxing_token.json").exists() and not (target / "cli_accounts").exists()
    assert len(_names(archive)) == 4


def test_backup_rejects_ambiguous_settings_and_seals_slot_secret(data_dir):
    path = data_dir / "hub_settings.json"
    path.write_text(json.dumps({"lingxing_accounts": json.dumps([{"secret": SECRET}])}), "utf-8")
    archive = backup.create(data_dir=data_dir)
    with zipfile.ZipFile(archive) as zf:
        cfg = json.loads(zf.read("files/hub_settings.json"))
        value = json.loads(cfg["lingxing_accounts"])[0]["secret"]
        assert value != SECRET and secrets.decrypt(value) == SECRET
    repeated = '{"setting": 1, "setting": 2}'
    path.write_text(repeated, "utf-8")
    with pytest.raises(ValueError, match="设置加密失败"):
        backup.create(data_dir=data_dir)
    assert path.read_text("utf-8") == repeated and backup.inspect(archive)["ok"]
