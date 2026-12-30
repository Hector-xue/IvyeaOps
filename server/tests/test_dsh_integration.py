"""DSH 在工作台的接线。只替换现场探测和原生命令，不运行本机 CLI 或访问模型。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import hub_settings, security, users
from app.core.errors import ServiceError
from app.routers import ivyea_agent, mcp_server
from app.services import agent_console, console_sessions, global_agent, settings_center, settings_test
from app.services.agent_backends import catalog, locate, registry, tuning, vision_router
from app.services.agent_backends.protocol import AgentError, Detection, TaskResult
from app.services.bots import roster, runner
from app.services.console_bridge import store, turns
from app.services.shared_layer import business, endpoint, port


@pytest.fixture
def dsh(tmp_path, monkeypatch):
    monkeypatch.setattr(hub_settings, "_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(endpoint, "token_for", lambda *a, **kw: pytest.fail("不允许签发永久授权"))
    backend = registry.get("dsh")
    detection = Detection(id=backend.id, label=backend.label, installed=True, ready=True,
                          capabilities=backend.capabilities(), session_hint="同一台电脑打开 dsh")
    monkeypatch.setattr(registry, "detect_all", lambda **kw: [detection])
    monkeypatch.setattr(tuning, "options", lambda *a, **kw: tuning.Options())
    monkeypatch.setattr(vision_router, "describe", lambda: {})
    monkeypatch.setattr(registry, "_detect_cache", (0.0, []))
    return backend


def test_dsh_settings_detect_save_and_reprobe(tmp_path, monkeypatch):
    from app.core import integrations
    from app.services import runners
    monkeypatch.setattr(hub_settings, "_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-profile"))
    sessions = tmp_path / "dsh-profile" / "sessions"
    sessions.mkdir(parents=True)
    binary = tmp_path / "dsh"
    binary.touch(mode=0o700)
    monkeypatch.setattr(locate.shutil, "which", lambda name: str(binary) if name == "dsh" else None)
    monkeypatch.setattr(registry, "_detect_cache", (1.0, ["stale"]))
    assert "dsh" not in catalog.fallback_order()
    detected = settings_test.autodetect()["suggestions"]
    assert detected["dsh_bin"] == str(binary) and detected["dsh_sessions_dir"] == str(sessions)
    assert integrations.dsh_sessions_dir() is None
    assert asyncio.run(settings_test.test_value("dsh_bin", ""))["ok"]
    assert not asyncio.run(settings_test.test_value("dsh_bin", str(sessions)))["ok"]
    update = settings_center.SettingsPatch(settings={"dsh_bin": str(binary), "dsh_sessions_dir": str(sessions)})
    asyncio.run(settings_center.patch_settings(update))
    monkeypatch.setattr(locate.shutil, "which", lambda name: None)
    assert runners._find_bin("dsh") == str(binary)
    assert integrations.dsh_sessions_dir() == sessions
    assert registry._detect_cache == (0.0, [])
    assert not {"dsh_bin", "dsh_sessions_dir"}.intersection(settings_test.autodetect()["suggestions"])


def test_dsh_select_global_bot_and_transient_shared(dsh, monkeypatch):
    monkeypatch.setattr(roster.personas, "available", lambda: [])
    det, = registry.detect_all()
    det.installed = False
    with pytest.raises(ServiceError):
        global_agent.select(dsh.id)
    assert hub_settings.get("global_agent") != dsh.id
    det.installed = True
    selected = global_agent.select(dsh.id)
    assert selected["overview"]["current"] == dsh.id and registry.current() is dsh
    assert selected["overview"]["items"][0]["capabilities"]["transient_shared"]
    assert selected["overview"]["items"][0]["session_hint"] == det.session_hint
    state = {"connected": False, "builtin": False, "transient": True}
    assert selected["shared_layer"] == state == global_agent.shared_status(dsh.id)
    assert global_agent.connect_shared(dsh.id) == state == global_agent.disconnect_shared(dsh.id)
    assert any(b["id"] == dsh.id and b["primary"] and b["ready"] for b in roster.build())
    assert port.SharedLayerPort().shared_server(dsh.id, dsh.label) is None


def test_dsh_native_text_then_tools_bound_to_one_owner(dsh, monkeypatch, tmp_path):
    monkeypatch.setattr(console_sessions, "_db_path", lambda: tmp_path / "index.sqlite3")
    monkeypatch.setattr(store, "_path", lambda: tmp_path / "turns.sqlite3")
    monkeypatch.setattr(turns, "_session_dir", lambda sid: str(tmp_path / sid))
    monkeypatch.setattr(security, "is_admin", lambda: False)
    console_sessions.init_db()
    native = "c30d0186-b82c-4aa5-86b6-c224a35a21ce"
    seen = []

    async def chat(req):
        seen.append(req)
        yield {"kind": "session", "id": native}
        yield {"kind": "done", "text": "已记录"}

    async def generate(req):
        assert not req.persist
        yield "一次性回答"

    monkeypatch.setattr(dsh, "chat", chat)
    monkeypatch.setattr(dsh, "generate", generate)
    monkeypatch.setattr(registry, "current_id", lambda: dsh.id)
    body = agent_console.ChatBody(message="临时", use_tools=False, persist=False)
    assert ivyea_agent.chat(body, None, "alice") == {"ok": True, "text": "一次性回答"}
    assert not seen and not store.listing("alice", False)
    body = agent_console.ChatBody(message="第一轮", use_tools=False, plan_mode=False, approval="auto",
                                  native_session_id=native, resume=native)
    first = ivyea_agent.chat(body, None, "alice")
    assert first["ok"]
    sid = first["session_id"]
    assert not seen[0].use_tools and not seen[0].write and not seen[0].resume
    assert store.session(sid)["native_id"] == native
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    monkeypatch.setattr(tuning, "options", lambda *a, **kw: tuning.Options(current="other"))
    monkeypatch.setattr("app.services.agent_backends.settings.models", lambda: {dsh.id: "other"})
    second = agent_console.ChatBody(session_id=sid, message="继续", use_tools=True)
    with pytest.raises(ServiceError, match="不属于你"):
        ivyea_agent.chat(second, None, "bob")
    assert ivyea_agent.chat(second, None, "alice")["ok"]
    assert len(seen) == 2 and seen[1].resume == native and seen[1].cwd == seen[0].cwd
    assert seen[1].use_tools and not seen[1].history and not seen[1].write
    brief = asyncio.run(ivyea_agent.console_agent(sid, _user="alice"))
    assert brief["agent"] == dsh.id and brief["native_session_id"] == native
    assert brief["capabilities"]["native_text_chat"] and brief["session_hint"]
    assert brief["chip"] == brief["display"] == dsh.label and not brief["tuning"]["current"]
    assert "native_session_id" not in asyncio.run(ivyea_agent.console_agent(sid, _user="bob"))
    assert "native_session_id" not in global_agent.console_brief(sid)
    store.finish_turn(sid, 1, "另一条", [], native_id="invalid")
    assert "native_session_id" not in asyncio.run(ivyea_agent.console_agent(sid, _user="alice"))


def test_dsh_bot_background_card_uses_owner_grant_and_releases_it(dsh, monkeypatch, tmp_path):
    owner = {"id": 17, "role": "user", "email": "owner@example.invalid", "permissions": ["agents", "brain"]}
    monkeypatch.setattr(users, "get_by_id", lambda uid: {**owner, "status": "active"} if uid == 17 else None)
    handles = []

    async def run_task(req):
        service = port.SharedLayerPort()
        with service.read_access():
            server = service.shared_server(dsh.id, dsh.label)
            handles.append(server.token)
            assert security.current_session.get() == ""
            assert security.current_user.get()["id"] == owner["id"]
            assert business.resolve(server.token)["scopes"] == "read" and business.scheduled()
            assert "ivyea_memory_save" not in server.tool_names and "ivyea_datasource_call" not in server.tool_names
        return TaskResult("已完成")

    monkeypatch.setattr(dsh, "run_task", run_task)

    async def run():
        security.current_user.set({"role": "admin", "id": security.ADMIN_ID})
        security.current_session.set("unrelated-browser")
        result = await runner.run_agent(dsh.id, "", "执行任务", cwd=str(tmp_path), write=True, mission={"owner": owner})
        assert result.text == "已完成" and len(handles) == 1 and not business.resolve(handles[0])
        assert security.current_user.get()["role"] == "admin" and security.current_session.get() == "unrelated-browser"
        for invalid in ({}, {**owner, "id": 18}):
            with pytest.raises(AgentError, match="工作单所有者"):
                await runner.run_agent(dsh.id, "", "执行任务", cwd=str(tmp_path), write=False, mission={"owner": invalid})
        assert len(handles) == 1

    asyncio.run(run())


def test_dsh_transient_allowlist_follows_tools_list_and_revocation(dsh, monkeypatch):
    who = {"id": 17, "status": "active", "role": "user", "email": "owner@example.invalid",
           "permissions": ["agents", "brain"]}
    monkeypatch.setattr(users, "get_by_id", lambda uid: who if uid == 17 else None)
    login = security.issue_session(17, "user")
    service = port.SharedLayerPort()

    async def run():
        security.current_user.set(who)
        security.current_session.set(security.session_digest(login))
        with service.read_access():
            key = business.handle()
            server = service.shared_server(dsh.id, dsh.label)
            assert key and server.token == key
            assert "ivyea_memory_search" in server.tool_names
            assert not {"ivyea_memory_save", "ivyea_datasource_call", "bi_query"}.intersection(server.tool_names)
            reply = await mcp_server.rpc(mcp_server.RpcBody(method="tools/list"),
                                         SimpleNamespace(client=None), "Bearer " + key)
            assert server.tool_names == tuple(t["name"] for t in reply["result"]["tools"])
            with service.read_access():
                assert business.handle() == key
            assert business.handle() == key
        assert not business.resolve(key)
        with business.scheduled_access(who), service.read_access():
            scheduled = service.shared_server(dsh.id, dsh.label)
            assert scheduled and scheduled.token != key
            assert "ivyea_memory_search" not in scheduled.tool_names
        with service.read_access():
            security.revoke_session(login)
            assert service.shared_server(dsh.id, dsh.label) is None

    asyncio.run(run())
