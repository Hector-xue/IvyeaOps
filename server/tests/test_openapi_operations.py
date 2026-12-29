"""QA-OPENAPI / SPEC-01. Exercise the mounted application and the legacy plugin client."""
from __future__ import annotations

import warnings

from fastapi.testclient import TestClient
import pytest

ROOT = "/api/agents/plugins"
VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
UNSUPPORTED = "当前版本的任务台不支持 claudecodeui 插件（原生后端不运行第三方 Node 代码）。"


def test_qa_openapi_unique_operations(monkeypatch):
    from app.main import app

    # Regenerate even if another test has primed the FastAPI cache.
    monkeypatch.setattr(app, "openapi_schema", None)
    with warnings.catch_warnings(record=True) as messages:
        warnings.simplefilter("always")
        paths = app.openapi()["paths"]
    index = {}
    for path, item in paths.items():
        for verb in VERBS.intersection(item):
            name = item[verb]["operationId"]
            assert name.strip() and name not in index, (name, index.get(name), verb, path)
            index[name] = (verb, path)
    assert not [str(m.message) for m in messages if "Duplicate Operation ID" in str(m.message)]
    assert "get" in paths[ROOT]
    detail = paths[ROOT + "/{rest}"]
    assert VERBS.intersection(detail) == {"get", "post", "put", "patch", "delete"}
    for verb in VERBS.intersection(detail):
        operation = detail[verb]
        assert index[operation["operationId"]] == (verb, ROOT + "/{rest}")
        assert [(p["name"], p["required"], p["schema"]["type"]) for p in operation["parameters"]
                if p["in"] == "path"] == [("rest", True, "string")]


@pytest.fixture
def plugin_client(tmp_path, monkeypatch):
    from app.core import users
    from app.main import app, _ALLOWED

    monkeypatch.setattr(users, "_DB", tmp_path / "users.db")
    users.init_db()
    uid = users.create_user("spec@example.invalid", "test-session")["id"]
    users.set_status(uid, "active")
    return TestClient(app, headers={"origin": next(iter(_ALLOWED), "http://testserver")}), uid


def test_plugin_method_allow_list(plugin_client):
    client, _ = plugin_client
    response = client.options(ROOT + "/demo/enable")
    assert response.status_code == 405
    assert set(response.headers["allow"].replace(" ", "").split(",")) == {"GET", "POST", "PUT", "PATCH", "DELETE"}


@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None),
    ("GET", "/demo/assets/icon.svg", None),
    ("POST", "/install", {"url": "https://example.invalid/demo"}),
    ("DELETE", "/demo", None),
    ("POST", "/demo/update", None),
    ("PUT", "/demo/enable", {"enabled": True}),
    ("PATCH", "/demo/rpc/edit", {"value": 0}),
])
def test_plugin_calls_and_permissions(plugin_client, method, suffix, body):
    from app.core import users
    from app.core.config import settings
    from app.core.security import ADMIN_ID, issue_session

    client, uid = plugin_client

    def request():
        return client.request(method, ROOT + suffix, json=body, follow_redirects=False)

    def check_authorized():
        response = request()
        assert response.status_code == (501 if suffix else 200)
        assert response.json() == ({"error": UNSUPPORTED} if suffix else {"plugins": []})

    assert request().status_code == 401
    client.cookies.set(settings.session_cookie_name, issue_session(uid, "user"))
    assert request().status_code == 403
    users.set_permissions(uid, "", ["agents"])
    check_authorized()
    users.set_permissions(uid, "", [])
    assert request().status_code == 403
    client.cookies.set(settings.session_cookie_name, issue_session(ADMIN_ID, "admin"))
    check_authorized()
