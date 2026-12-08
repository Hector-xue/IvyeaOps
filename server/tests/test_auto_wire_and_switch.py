"""SIF 填了 Key 自动接成数据源；领星写开关可选时长、到期后配置也改回关。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.core import hub_settings as hs
from app.core.config import settings


@pytest.fixture(autouse=True)
def _tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from app.core import config as live
    monkeypatch.setattr(live.settings, "data_dir", tmp_path)
    # py3.9：有的模块在首次导入时建 asyncio.Lock（要当前线程有事件循环），前面 asyncio.run 之后就没了
    asyncio.set_event_loop(asyncio.new_event_loop())


def test_sif_key_wires_a_custom_source(monkeypatch):
    from app.services import auto_wire_sources as aw
    from app.services import custom_source_autoconfig as auto
    from app.services import custom_source_registry as registry
    seen = {}

    async def fake(cfg, kw, asin, mkt):
        seen["url"], seen["auth"] = cfg["url"], cfg["auth"]["mode"]
        return {"source": {**cfg, "capabilities": {"home_asin_pulse": {"tool": "asin_info", "args": {"asin": "{asin}"},
                                                                       "fields": {"title": "title"}}}},
                "report": {"ok": True, "capabilities": [{"label": "ASIN 监控卡片", "ok": True}, {"label": "拓展词", "ok": False}]}}
    monkeypatch.setattr(auto, "autoconfigure", fake)
    asyncio.run(aw.wire_sif("sk-test"))
    item = registry.get("custom:sif-mcp")
    assert seen == {"url": "https://mcp.sif.com/mcp", "auth": "auto"}
    assert item["name"] == "SIF" and "home" in item["surfaces"] and "已自动接入 1 项" in item["note"]
    asyncio.run(aw.wire_sif(""))                 # Key 清空：撤掉
    assert registry.get("custom:sif-mcp") is None


def test_sif_failure_does_not_raise(monkeypatch):
    from app.services import auto_wire_sources as aw
    from app.services import custom_source_autoconfig as auto
    from app.services import custom_source_registry as registry

    async def boom(*a, **k):
        raise RuntimeError("连不上")
    monkeypatch.setattr(auto, "autoconfigure", boom)
    rep = asyncio.run(aw.wire_sif("sk-test"))
    assert rep["ok"] is False and registry.get("custom:sif-mcp") is None


def _master_on(monkeypatch):
    from app.services import lingxing_service as lx
    monkeypatch.setattr(lx, "is_master_enabled", lambda: True)
    return lx


def test_switch_forever_stays_on(monkeypatch):
    lx = _master_on(monkeypatch)
    from app.services import lingxing_operate as lxo
    monkeypatch.setattr(lxo._gw, "status", lambda: {})
    lxo.enable_operate(0)
    assert hs.get("lingxing_operate_expires_at") in ("", None) and lx.is_operate_active()


def test_switch_custom_ttl_and_expiry_cleanup(monkeypatch):
    lx = _master_on(monkeypatch)
    from app.services import lingxing_operate as lxo
    monkeypatch.setattr(lxo._gw, "status", lambda: {})
    lxo.enable_operate(30)
    exp = datetime.fromisoformat(hs.get("lingxing_operate_expires_at"))
    assert timedelta(minutes=29) < exp - datetime.now(timezone.utc) <= timedelta(minutes=30)
    assert lx.is_operate_active()
    hs.save({"lingxing_operate_expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()})
    assert lx.is_operate_active() is False
    assert hs.get("lingxing_operate_enabled") is False      # 到期后配置也改回关，不再「写着开、实际关」
