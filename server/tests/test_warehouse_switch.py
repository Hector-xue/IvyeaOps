"""The admin's warehouse switch persists, including across unrelated settings saves."""
import json

import pytest

from app.core import hub_settings
from app.core.config import settings
from app.services import warehouse


def test_switch_controls_cache_and_preserves_old_grants(tmp_path, monkeypatch):
    from app.routers.data_sources import WarehouseSwitch, warehouse_info, warehouse_switch

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    cfg = tmp_path / "hub_settings.json"
    cfg.write_text(json.dumps({"lingxing_operate_enabled": True, "old_setting": "preserve"}))
    assert warehouse.enabled()
    for enabled in [False, False, True]:
        assert warehouse_switch(WarehouseSwitch(enabled=enabled), "admin") == {"enabled": enabled}
        hub_settings.save({"image_source": "api"})
        stored = json.loads(cfg.read_text())
        assert stored["data_warehouse"] == ("1" if enabled else "0")
        assert stored["old_setting"] == "preserve"
        assert "lingxing_operate_expires_at" not in stored
        assert warehouse_info("admin")["enabled"] is enabled
        assert (warehouse.for_source("sorftime") is not None) is enabled


@pytest.mark.parametrize("previous", ["off", "0", "no", False])
def test_disabled_setting_survives_an_unrelated_save(tmp_path, monkeypatch, previous):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    cfg = tmp_path / "hub_settings.json"
    cfg.write_text(json.dumps({"data_warehouse": previous}))
    assert not warehouse.enabled()
    hub_settings.save({"image_source": "api"})
    assert not warehouse.enabled()
    assert json.loads(cfg.read_text())["data_warehouse"] == previous
