"""Regression tests for admin session role restoration.

The bug: /api/auth/login returned role=admin, but subsequent /api/auth/me and
admin-only routes could see the same session as a plain user because they
relied on a ContextVar that did not survive FastAPI's sync dependency/endpoint
thread hop.
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import bcrypt
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    password_hash = bcrypt.hashpw(b"test-admin-pass", bcrypt.gensalt()).decode("utf-8")
    monkeypatch.setenv("IVYEA_OPS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("IVYEA_OPS_SECRET", "test-secret-auth-admin")
    monkeypatch.setenv("IVYEA_OPS_USER", "admin")
    monkeypatch.setenv("IVYEA_OPS_PASSWORD_HASH", password_hash)
    monkeypatch.setenv("IVYEA_OPS_ALLOWED_ORIGINS", "http://testserver")
    monkeypatch.setenv("IVYEA_OPS_COOKIE_DOMAIN", "")
    monkeypatch.setenv("IVYEA_OPS_DEV", "1")

    class _DummyScreen:
        def __init__(self, *args, **kwargs):
            self.display = []

    class _DummyByteStream:
        def __init__(self, *args, **kwargs):
            pass

        def feed(self, *args, **kwargs):
            return None

    pyte_stub = types.ModuleType("pyte")
    setattr(pyte_stub, "Screen", _DummyScreen)
    setattr(pyte_stub, "ByteStream", _DummyByteStream)
    sys.modules.setdefault("pyte", pyte_stub)

    from app.core import config as config_mod
    importlib.reload(config_mod)
    from app.core import security as security_mod
    importlib.reload(security_mod)
    from app.core import users as users_service_mod
    importlib.reload(users_service_mod)
    from app.routers import auth as auth_mod
    importlib.reload(auth_mod)
    from app import main as main_mod
    importlib.reload(main_mod)

    with TestClient(main_mod.app) as c:
        yield c


def _login_admin(client: TestClient):
    return client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers={"Origin": "http://testserver", "Referer": "http://testserver/login"},
    )


def test_admin_session_me_keeps_admin_role(client: TestClient):
    login = _login_admin(client)
    assert login.status_code == 200, login.text
    assert login.json()["role"] == "admin"

    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    # 只断言这条测试真正关心的两个字段。原来是整个字典全等，于是多用户功能给
    # /auth/me 加上 permissions / position 之后它就红了 —— 对一个会长字段的
    # 响应用全等断言，等于把"新增字段"也当成回归。
    body = me.json()
    assert body["username"] == "admin"
    assert body["role"] == "admin"


def test_admin_session_can_access_admin_routes(client: TestClient):
    login = _login_admin(client)
    assert login.status_code == 200, login.text

    users = client.get("/api/auth/admin/users")
    assert users.status_code == 200, users.text
    assert users.json() == []


@pytest.mark.parametrize("kind", ["market", "playbook"])
def test_old_window_must_not_write_after_account_switch(client, kind):
    headers = {"Origin": "http://testserver"}
    assert _login_admin(client).is_success
    old = client.get("/api/auth/me").headers["X-Ops-Context"]
    assert old
    path = f"/api/{kind}/history"
    row = {"id": "same", "ts": 100, "mode": "keyword", "query": "lamp",
           "marketplace": "US", "report": "account A"}
    assert client.post(path, json=row, headers=headers).is_success
    account = {"email": "switch@example.invalid", "password": "example-pass"}
    assert client.post("/api/auth/register", json=account, headers=headers).is_success
    user = client.get("/api/auth/admin/users").json()[0]
    assert client.post(f"/api/auth/admin/users/{user['id']}/status", json={"status": "active"},
                       headers=headers).is_success
    assert client.post("/api/auth/login", json={"username": account["email"], "password": account["password"]},
                       headers=headers).is_success
    assert client.get(path).json() == []
    stale = {**headers, "X-Ops-Context": old}
    response = client.post(path, json=row, headers=stale)
    assert client.get(path).json() == [], "上一窗口的迟到创建写到新用户"
    assert response.status_code == 409
    assert client.get(path, headers=stale).status_code == 409
    current = client.get("/api/auth/me").headers["X-Ops-Context"]
    assert current != old
    assert client.post(path, json={**row, "report": "account B"},
                       headers={**headers, "X-Ops-Context": current}).is_success
    assert client.delete(path, headers=stale).status_code == 409
    assert [r["report"] for r in client.get(path).json()] == ["account B"]
    assert _login_admin(client).is_success
    assert [r["report"] for r in client.get(path).json()] == ["account A"]


@pytest.mark.parametrize("kind", ["market", "playbook"])
def test_unsigned_browser_window_cannot_use_shared_cookie_for_reports(client, kind):
    assert _login_admin(client).is_success
    context = client.get("/api/auth/me").headers["X-Ops-Context"]
    path = f"/api/{kind}/history"
    row = {"id": "bound", "ts": 100, "mode": "keyword", "query": "lamp",
           "marketplace": "US", "report": "account A"}
    for marker in [{"User-Agent": "Mozilla/5.0"}, {"Sec-Fetch-Mode": "cors"},
                   {"User-Agent": "IvyeaOpsAndroid"}]:
        stale = {"Origin": "http://testserver", **marker}
        assert client.post(path, json=row, headers=stale).status_code == 409
        assert client.get(path, headers=stale).status_code == 409
        assert client.delete(path, headers=stale).status_code == 409
        assert client.delete(f"{path}/bound", headers=stale).status_code == 409
        assert client.get("/api/insight/jobs", headers=stale).status_code == 409
        assert client.get("/api/insight/jobs/id/download", headers=stale).status_code == 409
        assert client.get("/api/deep-analysis/history", headers=stale).status_code == 409
        assert client.delete("/api/deep-analysis/history/abc", headers=stale).status_code == 409
    current = {**stale, "X-Ops-Context": context}
    assert client.get(path, headers=current).json() == []
    assert client.post(path, json=row, headers=current).status_code == 200
    assert [r["report"] for r in client.get(path, headers=current).json()] == ["account A"]


def test_login_rotates_context_even_within_one_second(monkeypatch):
    from app.core import security
    monkeypatch.setattr(security.time, "time", lambda: 1700000000)
    assert security.issue_session("admin", "admin") != security.issue_session("admin", "admin")


def test_logout_replay_and_independent_session(client):
    from app.core import security
    name = security.settings.session_cookie_name
    assert _login_admin(client).is_success
    token = client.cookies.get(name)
    independent = security.issue_session("admin", "admin")
    assert security.verify_session(token) == security.settings.admin_user
    assert client.post("/api/auth/logout", headers={"Origin": "http://testserver"}).is_success
    assert security.verify_session(token) is None
    client.cookies.set(name, token)
    assert client.get("/api/auth/me").status_code == 401
    assert security.verify_session(independent) == security.settings.admin_user


def test_session_switch_revokes_replaced_cookie(client):
    from app.core import security
    assert _login_admin(client).is_success
    token = client.cookies.get(security.settings.session_cookie_name)
    assert _login_admin(client).is_success
    assert security.verify_session(token) is None
    assert client.get("/api/auth/me").is_success


@pytest.mark.parametrize("kind", ["playbook", "market"])
def test_delayed_single_and_bulk_delete_cannot_remove_newer_reports(client, kind):
    assert _login_admin(client).is_success
    headers = {"Origin": "http://testserver",
               "X-Ops-Context": client.get("/api/auth/me").headers["X-Ops-Context"]}
    path = f"/api/{kind}/history"
    row = {"id": "one", "ts": 100, "mode": "keyword", "query": "lamp", "marketplace": "US", "report": "old"}
    before = client.post(path, json=row, headers=headers).json()["version"]
    edited = dict(row, expected_version=before, report="new")
    after = client.post(path, json=edited, headers=headers).json()["version"]

    def delete(url, versions):
        return client.delete(url, headers={**headers, "X-Ops-History": versions}).status_code

    assert delete(path + "/one", before) == 409
    assert delete(path, before) == 409
    assert client.delete(path + "/one", headers=headers).status_code == 409
    assert client.delete(path, headers=headers).status_code == 409
    second = client.post(path, json=dict(row, id="two"), headers=headers).json()["version"]
    assert delete(path, after) == 409
    assert [r["report"] for r in client.get(path).json()] == ["old", "new"]
    assert delete(path + "/two", second) == 200
    assert delete(path, after) == 200
    assert client.get(path).json() == []
