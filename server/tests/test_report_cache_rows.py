"""B03-SNAP-03. Protect each row when refreshing incomplete cache pages."""
import asyncio
from contextlib import closing
import sqlite3

import pytest

from app.services import lingxing_data as data
from app.services.lingxing_data import latest_cached as _latest


@pytest.fixture
def page(tmp_path, monkeypatch):
    path = tmp_path / "cache.db"
    monkeypatch.setattr(data._gw, "_db_path", lambda: path)
    monkeypatch.setattr(data, "_cache_scope", lambda *_: "sample")
    monkeypatch.setattr(data, "latest_cached", lambda *_: None)
    data._gw.init_db()
    params = {"sid": 1, "report_date": "2026-01-12"}
    sample = {"currency": "USD", "sid": 1, "campaign_id": 71, "cost": 7, "sales": 80,
              "orders": 2, "clicks": 10, "impressions": 100}
    rows = [dict(sample), {**sample, "campaign_id": 72, "cost": None, "orders": None}]

    async def raw(*args, **kwargs):
        return {"data": [dict(row) for row in rows]}

    monkeypatch.setattr(data._gw, "call_openapi_read", raw)

    def get(force=True):
        with closing(asyncio.new_event_loop()) as loop:
            return loop.run_until_complete(data.fetch_dataset("sp_campaign_report", params, force=force))

    first = get()
    assert first["missing_or_invalid"] == ["cost", "orders"]
    return rows, get, first, path


@pytest.mark.parametrize("fault", ["moved", "lost", "duplicate", "changed", "currency"])
def test_field_union_improvement_cannot_hide_row_regression(page, fault):
    rows, get, first, path = page
    rows[1]["orders"] = 1
    if fault == "moved":
        rows[0]["cost"], rows[1]["cost"] = None, 4
    elif fault == "lost":
        rows.pop(0)
    elif fault == "duplicate":
        rows[1]["campaign_id"] = 71
    elif fault == "changed":
        rows[1]["campaign_id"] = 73
    else:
        rows[1]["currency"] = "CNY"
    next_page = get()
    assert next_page["missing_or_invalid"] == ["cost"]
    cached = get(False)
    assert cached["cached"] and cached["rows"] == first["rows"]
    assert cached["synced_at"] == first["synced_at"]
    assert next_page["cache_warning"] and not next_page["cached"]


def test_same_rows_can_improve_in_reverse_order(page):
    rows, get, first, _ = page
    rows[1]["cost"] = 0
    rows.reverse()
    current = get()
    assert current["missing_or_invalid"] == ["orders"] and not current.get("cache_warning")
    cached = get(False)
    assert cached["rows"] == rows and cached["synced_at"] != first["synced_at"]
    rows[0]["orders"] = 1
    rows.pop()
    assert not get().get("cache_warning")
    assert get(False)["rows"] == rows


def test_unwritable_cache_reports_failure_and_preserves_old_page(page, monkeypatch):
    rows, get, first, path = page
    rows[1]["cost"] = 0

    def readonly():
        return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)

    with monkeypatch.context() as patch:
        patch.setattr(data._gw, "connect", readonly)
        refreshed = get()
        assert refreshed["cache_warning"] and not refreshed["cached"]
    assert get(False)["rows"] == first["rows"]


@pytest.mark.parametrize("entry", ["cache", "latest", "fresh", "partial"])
def test_scope_rechecked_after_response_validation(page, entry, monkeypatch):
    rows, get, first, _ = page
    scope = ["sample"]
    monkeypatch.setattr(data, "_cache_scope", lambda *_: scope[0])
    verify = data._report_rows

    def changed(*args):
        result = verify(*args)
        scope[0] = "revoked"
        return result

    monkeypatch.setattr(data, "_report_rows", changed)
    if entry == "partial":
        async def partial(*args, **kwargs):
            return {"partial": True, "data": [dict(row) for row in rows]}
        monkeypatch.setattr(data._gw, "call_openapi_read", partial)
    if entry == "latest":
        assert _latest("sp_campaign_report") is None
    else:
        with pytest.raises(data._gw.LingXingError, match="授权"):
            get(entry != "cache")


@pytest.mark.parametrize("fault", ["moved", "lost", "unchanged", "concurrent"])
def test_web_replacements_preserve_per_item_fields(tmp_path, monkeypatch, fault):
    from app.core.config import settings
    from app.core.errors import ServiceError
    from app.services import warehouse
    from app.services.data_gateway import member, shop_reports

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    rev = member.connect_browser(shop_reports.LX, "test", actor="admin", cap=None, on_demand=False, previous="")
    first = {"店铺": "模拟", "站点": "US", "ASIN": "B000000001", "币种": "USD",
             "销售额": 200, "毛利": 20, "广告费": -20}
    second = {**first, "ASIN": "B000000002", "毛利": None}
    shop_reports.save(rev, "settlement", [first, second])
    old = shop_reports.snapshot(rev, "settlement")
    if fault == "concurrent":
        remember = shop_reports.cache.remember

        def race(*args, **kwargs):
            monkeypatch.setattr(shop_reports.cache, "remember", remember)
            shop_reports.save(rev, "settlement", [first, {**second, "毛利": 10}])
            return remember(*args, **kwargs)

        monkeypatch.setattr(shop_reports.cache, "remember", race)
        with pytest.raises(ServiceError):
            shop_reports.save(rev, "settlement", [second, first])
        assert shop_reports.snapshot(rev, "settlement")["rows"][1]["profit"] == 10
    elif fault == "unchanged":
        shop_reports.save(rev, "settlement", [second, {**first, "毛利": 0}])
        assert shop_reports.snapshot(rev, "settlement")["rows"][1]["profit"] == 0
    else:
        replacement = [{**first, "毛利": None}, {**second, "毛利": 10}]
        if fault == "lost":
            replacement = [{**first, "ASIN": "B000000003"}, second]
        with pytest.raises(ServiceError):
            shop_reports.save(rev, "settlement", replacement)
        assert shop_reports.snapshot(rev, "settlement") == old
