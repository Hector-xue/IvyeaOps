"""系统配置 → 智能体 的接口：列出本机智能体、切全局、选模型。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app  # 先于任何 asyncio.run 导入（模块级 asyncio.Lock）


@pytest.fixture
def admin_client(monkeypatch, tmp_path):
    from app.core import hub_settings
    from app.core import security as sec
    from app.services.agent_backends import registry
    from app.services.agent_backends.protocol import Capabilities, Detection
    from app.services.shared_layer import connect

    store: dict = {}
    monkeypatch.setattr(hub_settings, "save", lambda patch: store.update(patch))
    real_get = hub_settings.get
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: store[k] if k in store else
                        ("" if k in ("global_agent", "agent_models") else real_get(k, d)))
    dets = [Detection(id=i, label=i.title(), installed=i != "hermes", ready=i != "hermes",
                      capabilities=Capabilities(text=True, vision=i != "hermes"))
            for i in registry.ids()]
    monkeypatch.setattr(registry, "detect_all", lambda fresh=False: dets)
    monkeypatch.setattr(connect, "is_connected_quick", lambda agent_id: agent_id == "ivyea")
    monkeypatch.setattr(connect, "connect", lambda agent_id: {"connected": True})
    monkeypatch.setattr("app.core.audit.record", lambda *a, **k: None)
    app.dependency_overrides[sec.require_admin] = lambda: "admin"
    try:
        yield TestClient(app), store
    finally:
        app.dependency_overrides.pop(sec.require_admin, None)


def test_requires_admin():
    assert TestClient(app).get("/api/global-agent").status_code in (401, 403)


def test_overview_lists_every_agent_and_marks_the_default(admin_client):
    c, _ = admin_client
    data = c.get("/api/global-agent").json()
    assert data["current"] == "ivyea"
    assert [r["id"] for r in data["items"]] == ["ivyea", "claude", "codex", "antigravity", "grok", "hermes", "dsh"]
    assert [r["selected"] for r in data["items"]].count(True) == 1
    assert data["vision"]["kind"] in ("agent", "ivyea", "slot", "none")


def test_select_switches_and_connects_the_shared_layer(admin_client):
    c, store = admin_client
    r = c.post("/api/global-agent/select", json={"agent": "claude"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert store["global_agent"] == "claude" and body["shared_layer"] == {"connected": True}
    assert body["overview"]["current"] == "claude"


def test_select_rejects_missing_or_unknown(admin_client):
    c, store = admin_client
    r = c.post("/api/global-agent/select", json={"agent": "hermes"})
    assert r.status_code == 400 and "没装" in r.json()["detail"]
    assert c.post("/api/global-agent/select", json={"agent": "gemini"}).status_code == 404
    assert "global_agent" not in store


def test_model_override_round_trip(admin_client):
    c, store = admin_client
    assert c.post("/api/global-agent/claude/model", json={"model": "opus"}).status_code == 200
    assert '"claude": "opus"' in store["agent_models"]
    row = next(r for r in c.get("/api/global-agent").json()["items"] if r["id"] == "claude")
    assert row["model_override"] == "opus"
    c.post("/api/global-agent/claude/model", json={"model": ""})
    assert store["agent_models"] == ""
