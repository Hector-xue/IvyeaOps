"""P5 Terminal HTTP errors. No process or real terminal is started."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.core import security
from app.services import terminal_live_service as sessions, terminal_service as service


@pytest.fixture
def api(tmp_path, monkeypatch):
    from app.main import app, _ALLOWED
    monkeypatch.setattr(sessions, "DB_PATH", tmp_path / "sessions.db")
    sessions.init_db()
    token = security.issue_session("admin", "admin")
    with TestClient(app, cookies={security.settings.session_cookie_name: token},
                    headers={"Origin": next(iter(_ALLOWED), "http://testserver")}, raise_server_exceptions=False) as client:
        yield client


BASE = "/api/terminal/live/"


@pytest.mark.parametrize("method,suffix", [
    ("GET", ""), ("PATCH", ""), ("GET", "/history"), ("POST", "/close"), ("DELETE", ""),
])
def test_missing_session(api, method, suffix):
    uri = BASE + "sessions/"
    other = sessions.create_session(user_id=security.settings.admin_user, title="保留")
    r = api.request(method, uri + "missing" + suffix, json={"title": "更名"} if method == "PATCH" else None)
    assert r.status_code == 404
    assert "不存在" in r.json()["detail"]
    assert api.get(uri + other["id"]).json()["title"] == "保留"


def test_session_lifecycle(api):
    sid = sessions.create_session(user_id=security.settings.admin_user, title="开始")["id"]
    path = BASE + "sessions/" + sid
    assert api.get(path + "/history").json() == {"items": [], "total": 0}
    sessions.add_history(sid, stream="system", content="准备")
    assert api.get(path + "/history").json()["items"][0]["content"] == "准备"
    assert api.patch(path, json={"title": "结束"}).json()["title"] == "结束"
    assert api.post(path + "/close").json()["ok"]
    assert api.delete(path).json()["ok"]
    assert sessions.count_history(sid) == 0
    assert api.get(path).status_code == 404


@pytest.mark.parametrize("suffix", ["", "/start", "/stop"])
@pytest.mark.parametrize("err", [PermissionError("sensitive"),
                                  subprocess.TimeoutExpired(["sensitive"], 5),
                                  subprocess.CalledProcessError(1, ["sensitive"])])
def test_ttyd_unavailable(api, monkeypatch, suffix, err):
    def blocked(*args, **kwargs):
        raise err

    monkeypatch.setattr(service, "subprocess", SimpleNamespace(run=blocked, SubprocessError=subprocess.SubprocessError))
    r = api.request("POST" if suffix else "GET", BASE + "legacy-ttyd" + suffix)
    assert r.status_code == 503
    assert "主终端" in r.json()["detail"] and "sensitive" not in r.text


@pytest.mark.parametrize("state,code", [("active", 200), ("inactive", 200), ("failed", 200), ("", 503)])
def test_ttyd_observed_state(api, monkeypatch, state, code):
    def run(args, **kwargs):
        assert args[1] in ("is-active", "show")
        out = state if args[1] == "is-active" else f"ActiveState={state}\nSubState=dead"
        return subprocess.CompletedProcess(args, 0 if state else 1, stdout=out, stderr="sensitive")

    monkeypatch.setattr(service, "subprocess", SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError))
    r = api.get(BASE + "legacy-ttyd")
    assert r.status_code == code
    assert "sensitive" not in r.text
    if code == 200:
        assert r.json()["status"] == state and r.json()["active"] == (state == "active")


@pytest.mark.parametrize("method,suffix", [
    ("GET", ""), ("PATCH", ""), ("GET", "/history"), ("POST", "/close"), ("DELETE", ""),
])
def test_other_owners_session_is_not_exposed(api, method, suffix, monkeypatch):
    sid = sessions.create_session(user_id="colleague@example.org", title="保留")["id"]
    sessions.add_history(sid, stream="system", content="其他帐号的内容")
    calls = []

    async def track(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(service.live_manager, "_kill", track)
    assert not api.get(BASE + "sessions").json()["sessions"]
    r = api.request(method, BASE + "sessions/" + sid + suffix,
                    json={"title": "更名"} if method == "PATCH" else None)
    assert r.status_code == 404
    assert calls == []
    assert sessions.get_session(sid)["title"] == "保留"
    assert sessions.count_history(sid) == 1
