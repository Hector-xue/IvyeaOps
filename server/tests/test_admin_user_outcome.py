"""An admin action cannot succeed after the corresponding user is deleted."""
import secrets

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core import security, users
from app.routers.auth import router


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "_DB", tmp_path / "users.sqlite3")
    monkeypatch.setattr(security.settings, "data_dir", tmp_path)
    users.init_db()
    app = FastAPI()
    app.include_router(router, prefix="/api/auth")
    token = security.issue_session("admin", "admin")
    with TestClient(app, cookies={security.settings.session_cookie_name: token}) as client:
        yield client


@pytest.mark.parametrize("endpoint,change", [
    ("status", {"status": "active"}),
    ("status", {"status": "suspended"}),
    ("status", {"status": "pending"}),
    ("reset-password", {"new_password": secrets.token_urlsafe()}),
    ("permissions", {"permissions": ["agents"]}),
])
def test_stale_admin_form_is_rejected(admin, endpoint, change):
    account = users.create_user("p5@example.invalid", secrets.token_urlsafe())
    path = "/api/auth/admin/users/" + str(account["id"])
    first = admin.post(path + "/" + endpoint, json=change)
    assert first.status_code == 200 and first.json()["ok"]
    assert admin.delete(path).json()["ok"]
    sibling = users.create_user("p5b@example.invalid", secrets.token_urlsafe())
    previous = users.get_by_id(sibling["id"]).credential_version
    stale = admin.post(path + "/" + endpoint, json=change)
    assert stale.status_code == 400 and stale.json()["detail"] == "用户不存在"
    assert users.get_by_id(account["id"]) is None
    assert users.get_by_id(sibling["id"]).credential_version == previous
