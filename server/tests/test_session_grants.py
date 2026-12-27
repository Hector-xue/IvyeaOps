"""登录、会话撤销、备份恢复与跨进程的独立对照。"""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

from fastapi import HTTPException
import pytest

from app.core import backup, security


@pytest.fixture()
def store(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(security.settings, "data_dir", data)
    return data


def active_elsewhere(path, digest):
    probe = """
import sys
from app.core import security
print(int(security.session_active(sys.stdin.read())))
"""
    output = subprocess.check_output([sys.executable, "-B", "-c", probe],
                                     cwd=Path(__file__).resolve().parents[1],
                                     input=digest, text=True,
                                     env={**os.environ, "IVYEA_OPS_DATA_DIR": str(path)})
    return int(output.strip().splitlines()[-1])


def test_restored_backup_cannot_reactivate_signed_cookie(store, monkeypatch, tmp_path):
    token = security.issue_session("admin", "admin")
    digest = security.session_digest(token)
    assert active_elsewhere(store, digest) == 1
    snapshot = backup.create(data_dir=store, include_media=True)
    with zipfile.ZipFile(snapshot) as archive:
        assert not any("login-grants" in p for p in archive.namelist())
    security.revoke_session(token)
    assert active_elsewhere(store, digest) == 0
    target = tmp_path / "restored"
    assert backup.restore(snapshot, data_dir=target, dry_run=False)["ok"]
    monkeypatch.setattr(security.settings, "data_dir", target)
    assert security.verify_session(token) is None
    assert active_elsewhere(target, digest) == 0


def test_ignored_revoke_is_durable_denial_across_processes(store):
    token = security.issue_session("admin", "admin")
    digest = security.session_digest(token)
    with closing(sqlite3.connect(store / ".login-grants.sqlite3")) as db:
        db.execute("CREATE TRIGGER block BEFORE DELETE ON web_sessions BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(HTTPException) as failure:
        security.revoke_session(token)
    assert failure.value.status_code == 503
    assert not security.session_active(digest)
    assert active_elsewhere(store, digest) == 0


def test_session_store_write_and_read_errors(store):
    token = security.issue_session("admin", "admin")
    path = store / ".login-grants.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TRIGGER block BEFORE INSERT ON web_sessions BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(HTTPException) as failure:
        security.issue_session("admin", "admin")
    assert failure.value.status_code == 503
    assert security.verify_session(token) is not None
    path.rename(store / ".offline-copy")
    assert security.verify_session(token) is None
    assert not path.exists()
    assert security.verify_session(security._serializer.dumps({"id": "admin", "r": "admin"})) is None


def test_recovery_quarantine_blocks_copied_active_grants(store):
    token = security.issue_session("admin", "admin")
    assert security.verify_session(token)
    (store / ".restore-quarantine").touch()
    assert security.verify_session(token) is None


def test_bad_cookie_is_not_a_valid_logout_identifier(store):
    assert security.signed_browser_session("ops-bridge:example") == ""
    token = security.issue_session("admin", "admin")
    assert security.signed_browser_session(token) == token


@pytest.fixture
def registered(store, monkeypatch):
    from app.core import users

    monkeypatch.setattr(users, "_DB", store / "users.sqlite3")
    users.init_db()
    uid = users.create_user("login@example.invalid", "synthetic")["id"]
    users.set_status(uid, "active")
    return users, uid


def test_suspend_reactivate_never_revives_other_device(store, registered):
    users, uid = registered
    first = security.issue_session(uid, "user")
    second = security.issue_session(uid, "user")
    users.set_permissions(uid, "", ["tools"])
    assert security._resolve_session_principal(first)["permissions"] == ["tools"]
    users.set_permissions(uid, "", [])
    assert security._resolve_session_principal(second)["permissions"] == []
    users.set_status(uid, "suspended")
    users.set_status(uid, "active")
    users.init_db()
    assert not security.verify_session(first)
    assert active_elsewhere(store, security.session_digest(second)) == 0
    new = security.issue_session(uid, "user")
    assert active_elsewhere(store, security.session_digest(new)) == 1


def test_reset_password_invalidates_cookie_and_delayed_login(registered):
    users, uid = registered
    old = security.issue_session(uid, "user")
    checked = users.verify_login("login@example.invalid", "synthetic")
    users.reset_password(uid, "replaced")
    assert security.verify_session(old) is None
    with pytest.raises(HTTPException) as stale:
        security.issue_session(uid, "user", verified_version=checked.credential_version)
    assert stale.value.status_code == 401
    new = users.verify_login("login@example.invalid", "replaced")
    assert not {"password_hash", "credential_version", "auth_epoch"}.intersection(new)
    valid = security.issue_session(uid, "user", verified_version=new.credential_version)
    assert security.verify_session(valid) == new["email"]
    users.delete_user(uid)
    assert not security.verify_session(valid)


def test_admin_hash_replacement_and_restart_do_not_revive_grant(store):
    from app.core import hub_settings as hs

    hs.save({"password_hash": "synthetic-first"})
    old = security.issue_session("admin", "admin")
    hs.save({"bi_currency": "USD"})
    assert security.verify_session(old)
    hs.save({"password_hash": "synthetic-next"})
    assert not security.verify_session(old)
    hs.save({"password_hash": "synthetic-first"})
    assert active_elsewhere(store, security.session_digest(old)) == 0
    current = security.issue_session("admin", "admin")
    assert active_elsewhere(store, security.session_digest(current)) == 1
    hs._path().write_bytes(b"{")
    assert security.verify_session(current) is None


def test_change_password_accepts_current_setting_only(store, monkeypatch):
    from app.core import hub_settings as hs
    from app.routers import auth

    monkeypatch.setattr(auth.settings, "admin_password_hash", security.hash_password("retired-pass"))
    hs.save({"password_hash": security.hash_password("current-pass")})
    old = security.issue_session("admin", "admin")
    with pytest.raises(HTTPException) as denied:
        auth.change_password(auth.ChangePasswordBody(old_password="retired-pass", new_password="invalid-pass"))
    assert denied.value.status_code == 400 and security.verify_session(old)
    assert auth.change_password(auth.ChangePasswordBody(old_password="current-pass", new_password="next-pass"))["ok"]
    assert not security.verify_session(old)
    assert security.verify_password("next-pass", hs.get("password_hash"))


def test_admin_password_only_survives_restart_but_not_password_rotation(store):
    """真实登录签发，子进程仅经管道传输隔离 Cookie，断言不打印令牌。"""
    import secrets

    env = {
        **os.environ, "IVYEA_OPS_ROOT": str(store.parent), "IVYEA_OPS_DATA_DIR": str(store),
        "IVYEA_OPS_PASSWORD_HASH": "", "IVYEA_OPS_SECRET": secrets.token_urlsafe(),
        "ADMIN_PASSWORD": secrets.token_urlsafe(), "IVYEA_OPS_USER": "admin",
    }
    code = """
import os
import sys
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.core import secret_env, security
from app.routers import auth

assert "ADMIN_PASSWORD" not in os.environ
if sys.argv[1] == "login":
    app = FastAPI()
    app.include_router(auth.router)
    with TestClient(app) as client:
        response = client.post("/login", json=dict(username="admin", password=secret_env.get("ADMIN_PASSWORD")))
        assert response.status_code == 200
        cookie = response.cookies.get(security.settings.session_cookie_name)
        assert security.verify_session(cookie) == "admin"
        print(cookie)
else:
    print(int(security.verify_session(sys.stdin.read()) == "admin"))
"""

    def child(action, token="", **changes):
        output = subprocess.check_output([sys.executable, "-B", "-c", code, action],
                                         cwd=Path(__file__).resolve().parents[1],
                                         env={**env, **changes}, text=True, input=token, timeout=20)
        return output.strip().splitlines()[-1]

    original = child("login")
    rotated = child("verify", original, ADMIN_PASSWORD=secrets.token_urlsafe())
    restarted = child("verify", original)
    assert (rotated, restarted) == ("0", "1")
