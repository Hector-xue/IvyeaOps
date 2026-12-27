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


def _master_on():
    from app.services import lingxing_service as lx
    hs.save({"lingxing_enabled": True})
    assert lx.is_master_enabled()
    return lx


def test_switch_forever_stays_on(monkeypatch):
    lx = _master_on()
    from app.services import lingxing_operate as lxo
    monkeypatch.setattr(lxo._gw, "status", lambda: {})
    lxo.enable_operate(0)
    assert hs.get("lingxing_operate_expires_at") in ("", None) and lx.is_operate_active()


def test_switch_custom_ttl_and_expiry_cleanup(monkeypatch):
    lx = _master_on()
    from app.services import lingxing_operate as lxo
    monkeypatch.setattr(lxo._gw, "status", lambda: {})
    lxo.enable_operate(30)
    exp = datetime.fromisoformat(hs.get("lingxing_operate_expires_at"))
    assert timedelta(minutes=29) < exp - datetime.now(timezone.utc) <= timedelta(minutes=30)
    assert lx.is_operate_active()
    hs.save({"lingxing_operate_expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()})
    assert lx.is_operate_active() is False
    assert hs.get("lingxing_operate_enabled") is False      # 到期后配置也改回关，不再「写着开、实际关」


@pytest.mark.parametrize("bad", [
    {"lingxing_enabled": "false"},
    {"lingxing_operate_enabled": "false"},
    {"lingxing_operate_expires_at": None},
    {"lingxing_operate_expires_at": []},
    {"lingxing_operate_expires_at": "  "},
    {"lingxing_operate_expires_at": "2099-01-01T12:00:00"},
])
def test_switch_malformed_grants_never_authorize(bad):
    from app.services import lingxing_service as lx

    hs.save({"lingxing_enabled": True, "lingxing_operate_enabled": True,
             "lingxing_operate_expires_at": "", **bad})
    before = hs._path().read_bytes()
    from app.core.errors import ServiceError
    from app.services.settings_center import SettingsPatch, patch_settings

    with pytest.raises(ServiceError) as failure:
        asyncio.run(patch_settings(SettingsPatch(settings=bad)))
    assert failure.value.status_code == 400
    assert lx.is_master_enabled() == ("lingxing_enabled" not in bad)
    assert not lx.is_operate_active()
    health = lx.status()
    assert not health["operate_active"]
    if "lingxing_operate_expires_at" in bad:
        assert not health["operate_no_expiry"]
    assert before == hs._path().read_bytes()


def test_switch_late_expiration_never_disables_a_renewal(monkeypatch):
    from app.services import lingxing_service as lx

    past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    hs.save({"lingxing_enabled": True, "lingxing_operate_enabled": True, "lingxing_operate_expires_at": past})
    save = hs.save

    def delayed(*args, **kwargs):
        save({"lingxing_operate_enabled": True, "lingxing_operate_expires_at": future})
        return save(*args, **kwargs)

    monkeypatch.setattr(hs, "save", delayed)
    assert not lx.is_operate_active()
    assert hs.get("lingxing_operate_expires_at") == future
    assert lx.is_operate_active()


def test_missing_write_deadline_is_not_permanent_after_migration_or_save():
    import json
    from app.core import settings_migrate
    from app.core.errors import ServiceError
    from app.services import lingxing_service as lx
    from app.services.settings_center import SettingsPatch, patch_settings

    hs._path().write_text(json.dumps({"lingxing_enabled": True, "lingxing_operate_enabled": True}))
    assert lx.is_master_enabled() and not lx.is_operate_active()
    settings_migrate.run()
    assert hs.load()[settings_migrate.FLAG] and not lx.is_operate_active()
    hs.save({"bi_currency": "USD"})
    assert "lingxing_operate_expires_at" not in json.loads(hs._path().read_text())
    assert not lx.status()["operate_no_expiry"] and not lx.is_operate_active()
    with pytest.raises(ServiceError):
        asyncio.run(patch_settings(SettingsPatch(settings={"lingxing_operate_enabled": True})))
    asyncio.run(patch_settings(SettingsPatch(settings={"lingxing_operate_enabled": True,
                                                       "lingxing_operate_expires_at": ""})))
    assert lx.is_operate_active()


@pytest.mark.parametrize("expired", [False, True])
def test_write_deadline_only_patch_cannot_reactivate_unconfirmed_grant(expired):
    import json
    from app.core.errors import ServiceError
    from app.services import lingxing_service as lx
    from app.services.settings_center import SettingsPatch, patch_settings

    raw = {"lingxing_enabled": True, "lingxing_operate_enabled": True}
    if expired:
        raw["lingxing_operate_expires_at"] = "2020-01-01T00:00:00+00:00"
    original = json.dumps(raw).encode()
    hs._path().write_bytes(original)
    try:
        asyncio.run(patch_settings(SettingsPatch(settings={"lingxing_operate_expires_at": ""})))
    except ServiceError as exc:
        assert exc.status_code == 400
    assert not lx.is_operate_active(), "期限补丁重新激活了未确认的写授权"
    if not expired:
        assert hs._path().read_bytes() == original
    assert lx.is_master_enabled()
    asyncio.run(patch_settings(SettingsPatch(settings={"lingxing_operate_enabled": True,
                                                       "lingxing_operate_expires_at": ""})))
    assert lx.is_operate_active()
