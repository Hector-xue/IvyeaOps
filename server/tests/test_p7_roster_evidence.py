"""领星店铺清单是非分页接口。只有完整、唯一的直列可识别顶层占位零。"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services import ads_board_service, lingxing_data as data, lingxing_service as gateway
from app.services.bi import ownership
from app.services.report_currency import verify_ad_page


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(ownership, "identities", lambda: {0: "fixture"})
    gateway.init_db()
    reply = AsyncMock(return_value={
        "code": 0, "total": 0,
        "data": [{"sid": 41, "name": "Example US", "country": "US", "has_ads_setting": 1},
                 {"sid": "42", "name": "Example CA", "country": "CA", "has_ads_setting": 0}],
    })
    monkeypatch.setattr(gateway, "call_openapi_read", reply)
    return reply


def test_unpaged_roster_preserves_rows_and_raw_total_across_reads(upstream):
    online = asyncio.run(data.fetch_dataset("sellers", force=True))
    hit = asyncio.run(data.fetch_dataset("sellers"))
    latest = data.latest_cached("sellers")
    assert not online["cached"] and hit["cached"]
    assert online["count"] == hit["count"] == 2
    for result in (online, hit, latest):
        assert result["total"] is None
        assert result["rows"] == upstream.return_value["data"]
    assert upstream.return_value["total"] == 0
    usable, skipped = asyncio.run(ads_board_service._stores(None))
    assert list(usable) == [41] and [r["sid"] for r in skipped] == [42]
    upstream.assert_awaited_once_with("/erp/sc/data/seller/lists", {}, method="GET", caller="panel")


@pytest.mark.parametrize("dataset,params", [
    ("sp_campaigns", {"sid": 41}), ("asin_profit", {"sids": [41]}), ("fba_stock", {"sid": "41"}),
])
def test_roster_placeholder_does_not_relax_report_scope(upstream, dataset, params):
    asyncio.run(data.fetch_dataset("sellers", force=True))
    row = {"sid": 41, "country": "US", "currency": "USD"}
    upstream.return_value = {"code": 0, "total": 1, "data": [row]}
    assert asyncio.run(data.fetch_dataset(dataset, params, force=True))["rows"] == [row]
    for conflict in ({"sid": 42}, {"country": "CA"}, {"erp_account": "other"}):
        upstream.return_value["data"] = [{**row, **conflict}]
        with pytest.raises(ValueError):
            asyncio.run(data.fetch_dataset(dataset, params, force=True))


@pytest.mark.parametrize("flag", ["partial", "stale", "errors", "_account_errors"])
def test_incomplete_roster_never_replaces_verified_cache(upstream, flag):
    previous = asyncio.run(data.fetch_dataset("sellers", force=True))
    upstream.return_value = {**upstream.return_value, flag: True, "data": [{"sid": 41}]}
    result = asyncio.run(data.fetch_dataset("sellers", force=True))
    assert result["partial"] and not result["cached"] and result["total"] == 0
    assert data.latest_cached("sellers")["rows"] == previous["rows"]


@pytest.mark.parametrize("change", [
    {"total": 3}, {"totalCount": 3}, {"offset": 0, "length": 2},
    {"data": {"list": [{"sid": 41}], "total": 0}},
    {"data": [{"sid": 41}, {"sid": "41"}]},
    {"data": [{"sid": 41}, {}]}, {"data": [{"sid": 0}]},
])
def test_ambiguous_roster_does_not_authorize_ads(upstream, change):
    upstream.return_value.update(change)
    with pytest.raises((gateway.LingXingError, ValueError)):
        asyncio.run(ads_board_service._stores(None))


def test_empty_roster_and_paged_report_retain_zero(upstream):
    upstream.return_value["data"] = []
    empty = asyncio.run(data.fetch_dataset("sellers", force=True))
    assert empty["total"] == empty["count"] == 0
    upstream.return_value = {"code": 0, "total": 1, "data": [{"sid": 41, "country": "US"}]}
    roster = asyncio.run(data.fetch_dataset("sellers", force=True))
    assert roster["total"] == roster["count"] == 1
    upstream.return_value = {"code": 0, "total": 0, "data": [{"sid": 41, "campaign_id": "demo"}]}
    report = asyncio.run(data.fetch_dataset("sp_campaigns", {"sid": 41}, force=True))
    assert report["total"] == 0
    with pytest.raises(ValueError, match="行数不完整"):
        verify_ad_page(report, 41, 0, 50)


def test_fba_nested_total_must_fit_actual_page_and_not_cross_store(upstream):
    asyncio.run(data.fetch_dataset("sellers", force=True))
    rows = [{"sid": 41, "asin": "B000000001", "msku": "example"}]
    envelope = {"code": 0, "total": 0, "data": {"list": rows, "total": 2}}
    upstream.return_value = envelope
    params = {"sid": "41", "length": 1, "offset": 1}
    page = asyncio.run(data.fetch_dataset("fba_stock", params, force=True))
    assert page["total"] == 2 and page["rows"] == rows
    assert asyncio.run(data.fetch_dataset("fba_stock", params))["cached"]
    assert envelope["total"] == 0
    for bad in ({**envelope, "total": 3}, {**envelope, "totalCount": 1},
                {**envelope, "data": {"total": 1, "list": rows}},
                {**envelope, "data": {"total": 2, "list": [{"sid": 42}]}},
                {**envelope, "data": {"total": 2, "list": []}}):
        upstream.return_value = bad
        with pytest.raises(ValueError):
            asyncio.run(data.fetch_dataset("fba_stock", params, force=True))
    upstream.return_value = envelope
    with pytest.raises(ValueError):
        asyncio.run(data.fetch_dataset("asin_profit", {"sids": [41]}, force=True))
