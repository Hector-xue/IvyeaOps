"""按模块授权的真实会话与消息边界，只握手和查询状态。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.agents import ws
from app.core import security, users


@pytest.fixture
def member(tmp_path, monkeypatch):
    monkeypatch.setattr(security.settings, "data_dir", tmp_path)
    monkeypatch.setattr(users, "_DB", tmp_path / "members.sqlite3")
    users.init_db()
    uid = users.create_user("member@example.org", "synthetic-user")["id"]
    users.set_status(uid, "active")
    app = FastAPI()
    app.include_router(ws.router)
    with TestClient(app) as client:
        client.cookies.set(security.settings.session_cookie_name, security.issue_session(uid, "user"))
        yield client, uid


@pytest.mark.parametrize("path", ["/ws", "/shell"])
def test_agents_module_handshake(member, path):
    client, uid = member
    for grants in ([], ["agents"], ["terminal"]):
        users.set_permissions(uid, "", grants)
        if "agents" in grants:
            with client.websocket_connect(path):
                pass
        else:
            with pytest.raises(WebSocketDisconnect) as err:
                with client.websocket_connect(path):
                    pytest.fail("无智能体会话授权")
            assert err.value.code == 1008


def test_revoke_before_next_chat_message(member):
    client, uid = member
    users.set_permissions(uid, "", ["agents"])
    with client.websocket_connect("/ws") as sock:
        sock.send_json({"type": "get-active-sessions"})
        assert sock.receive_json()["type"] == "active-sessions"
        users.set_permissions(uid, "", [])
        sock.send_json({"type": "get-active-sessions"})
        with pytest.raises(WebSocketDisconnect) as err:
            sock.receive_json()
        assert err.value.code == 1008


@pytest.mark.parametrize("direction", ["in", "out"])
def test_revoke_open_terminal(member, monkeypatch, direction):
    """只有合成事件与队列，不能产生真实终端。"""
    import asyncio
    from app.routers import terminal

    client, uid = member
    client.app.include_router(terminal.router, prefix="/terminal")
    monkeypatch.setattr(terminal.live_svc, "get_session", lambda sid: {"user_id": "member@example.org"})
    monkeypatch.setattr(terminal.live_manager, "is_live", lambda sid: True)
    queue = client.portal.call(asyncio.Queue)
    monkeypatch.setattr(terminal.live_manager, "subscribe", lambda sid: queue)
    monkeypatch.setattr(terminal.live_manager, "unsubscribe", lambda *args: None)
    users.set_permissions(uid, "", ["terminal"])
    with client.websocket_connect("/terminal/live/synthetic/ws") as sock:
        sock.send_json({"type": "ping"})
        assert sock.receive_json()["type"] == "pong"
        users.set_permissions(uid, "", [])
        if direction == "out":
            client.portal.call(queue.put, {"type": "output", "data": "synthetic"})
        else:
            sock.send_json({"type": "ping"})
        with pytest.raises(WebSocketDisconnect) as err:
            sock.receive_json()
        assert err.value.code == 1008


def test_terminal_other_session_denied_before_start(member, monkeypatch):
    from app.routers import terminal

    client, uid = member
    client.app.include_router(terminal.router, prefix="/terminal")
    users.set_permissions(uid, "", ["terminal"])
    monkeypatch.setattr(terminal.live_svc, "get_session", lambda sid: {"user_id": "other@example.org"})
    monkeypatch.setattr(terminal.live_manager, "is_live", lambda sid: pytest.fail("Unexpected terminal access"))
    with pytest.raises(WebSocketDisconnect) as err:
        with client.websocket_connect("/terminal/live/synthetic/ws"):
            pytest.fail("不应建立连接")
    assert err.value.code == 4404
