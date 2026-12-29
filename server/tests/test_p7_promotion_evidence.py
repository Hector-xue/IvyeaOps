"""领星促销列表必须能证明真实行结构，成功信封本身不等于空列表。"""
import asyncio
from contextlib import closing
from unittest.mock import AsyncMock

import pytest

from app.core.errors import ServiceError
from app.services import lingxing_console as console
from app.services import lingxing_data as data
from app.services import promotions_service as promos
from app.services import store_accounts


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(data._gw, "_db_path", lambda: tmp_path / "promotions.db")
    monkeypatch.setattr(data, "_cache_scope", lambda *_: "sample")
    monkeypatch.setattr(store_accounts, "is_multi", lambda: False)
    monkeypatch.setattr(data._gw, "is_master_enabled", lambda: True)
    data._gw.init_db()
    read = AsyncMock()
    monkeypatch.setattr(data._gw, "call_openapi_read", read)
    return read


def _run(coro):
    with closing(asyncio.new_event_loop()) as loop:
        return loop.run_until_complete(coro)


def _read(dataset, force=False):
    request = console.ReadRequest(params={"sids": [41]}, force=force)
    return _run(console.read(dataset, request))


@pytest.mark.parametrize("dataset", ["promo_coupon", "promo_listing"])
@pytest.mark.parametrize("bad", [
    {"code": 0, "data": None, "total": 0},
    {"code": 0, "data": None},
    {"code": 0, "total": 0},
    {"code": 0, "data": [None], "total": 1},
    {"code": 0, "data": {"list": [], "records": [{"sid": 41}]}, "total": 1},
    {"code": 0, "data": {"list": [], "total": 0}, "total": 1},
])
def test_bad_promo_refresh_keeps_last_valid_rows_and_timestamp(gateway, dataset, bad):
    row = ({"sid": 41, "promotion_id": "a"} if dataset == "promo_coupon"
           else {"sid": 41, "asin": "B000000001", "promotion_list": [{"promotion_id": "a"}]})
    gateway.side_effect = [{"code": 0, "data": [row], "total": 1}, bad]
    first = _read(dataset)
    assert first["rows"] == [row] and first["count"] == 1
    with pytest.raises(ServiceError) as exc:
        _read(dataset, force=True)
    assert exc.value.status_code == 422
    cached = _read(dataset)
    assert cached["cached"] and cached["rows"] == [row]
    assert cached["synced_at"] == first["synced_at"]
    assert gateway.await_count == 2


@pytest.mark.parametrize("dataset", ["promo_coupon", "promo_listing"])
@pytest.mark.parametrize("rows", [[], {"list": [], "total": 0}])
def test_explicit_empty_promo_list_can_be_cached(gateway, dataset, rows):
    gateway.return_value = {"code": 0, "data": rows, "total": 0}
    first = _read(dataset)
    assert not first["cached"] and first["rows"] == [] and first["count"] == first["total"] == 0
    again = _read(dataset)
    assert again["cached"] and again["rows"] == [] and again["count"] == 0
    gateway.assert_awaited_once()


def test_legacy_null_cache_is_not_evidence_of_no_promotions(gateway):
    dataset = "promo_coupon"
    params = data._coerce(data.READ_DATASETS[dataset]["params"], {"sids": [41]})
    bad = {"code": 0, "data": None, "total": 0}
    _, warning = data._cache_put(dataset, data._params_hash(dataset, params), params,
                                 {"scope": "sample", "payload": bad})
    assert not warning
    assert data.latest_cached(dataset) is None
    with pytest.raises(ServiceError) as exc:
        _read(dataset)
    assert exc.value.status_code == 422
    gateway.assert_not_awaited()


def test_board_identifies_missing_sources_without_caching_null(gateway):
    bad = {"promo_coupon", "promo_listing"}
    missing = {data.READ_DATASETS[key]["route"] for key in bad}

    async def response(route, params, **kwargs):
        if route == data.READ_DATASETS["sellers"]["route"]:
            return {"code": 0, "data": [{"sid": 41, "name": "Sample", "country": "美国"}]}
        return {"code": 0, "data": None if route in missing else [], "total": 0}

    gateway.side_effect = response
    board = _run(promos.board(sids=[41]))
    assert {e["source"] for e in board["errors"]} == bad
    with closing(data._gw.connect()) as conn:
        datasets = {row[0] for row in conn.execute("SELECT dataset FROM lingxing_cache")}
    assert "promo_seckill" in datasets and not datasets.intersection(bad)
