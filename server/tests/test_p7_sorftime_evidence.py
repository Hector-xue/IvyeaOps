"""Sorftime 的月搜索量来自详情正文。卡片、单项指标与旧缓存共用一份证据。"""
import asyncio
from contextlib import asynccontextmanager

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import providers, routing, service


TERM = "paper lantern"


@pytest.mark.parametrize("volume", [3317, 0])
def test_sorftime_volume_from_live_and_cached_keyword_card(tmp_path, monkeypatch, volume):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "fixture")
    calls = []
    detail = {"doc": {"monthly_search_volume": "月搜索量"},
              "data": {"keyword": TERM, "monthly_search_volume": volume}}

    @asynccontextmanager
    async def client():
        yield object()

    async def read(_client, method, args, index):
        assert args == {"keyword": TERM, "keyword_support_site": "US"}
        calls.append(method)
        return index, detail if method == "keyword_detail" else {"data": [{"value": 81}]}, None

    monkeypatch.setattr(providers.sorftime, "_make_client", client)
    monkeypatch.setattr(providers.sorftime, "_safe_call", read)
    query = {"keyword": TERM, "site": "US", "source": "sorftime"}
    first = asyncio.run(service.lookup("search_volume", **query))
    assert first["persisted"] and not first["cached"]
    assert first["data"] == {"keyword": TERM, "search_volume": volume}
    cached = asyncio.run(service.lookup("search_volume", **query, cache_only=True))
    assert cached["cached"] and cached["data"] == first["data"]
    assert cached["fetched_at"] == first["fetched_at"]
    card = asyncio.run(service.lookup(routing.KEYWORD, **query, cache_only=True))
    assert card["data"]["detail"] == detail
    assert sorted(calls) == ["keyword_detail", "keyword_trend"]


@pytest.mark.parametrize("body", [
    {"keyword": "paper lantern stand", "monthly_search_volume": 3317},
    {"keyword": TERM},
    {"keyword": TERM, "monthly_search_volume": None},
    {"keyword": TERM, "monthly_search_volume": False},
    {"keyword": TERM, "monthly_search_volume": ""},
    [],
])
def test_sorftime_rejects_mismatched_or_unverified_volume(body):
    card = {"keyword": TERM, "data_source": "sorftime",
            "detail": {"doc": {"monthly_search_volume": "0"}, "data": body}}
    with pytest.raises(ServiceError) as error:
        service.project("search_volume", card)
    assert error.value.status_code == 422


def test_sorftime_legacy_flat_detail_still_checks_keyword():
    detail = {"keyword": TERM, "monthly_search_volume": "3,317"}
    card = {"keyword": TERM, "data_source": "sorftime", "detail": detail}
    assert service.project("search_volume", card) == {"keyword": TERM, "search_volume": 3317}
    detail["keyword"] = "different keyword"
    with pytest.raises(ServiceError) as error:
        service.project("search_volume", card)
    assert error.value.status_code == 422


@pytest.mark.parametrize("cached", [True, False])
def test_wrong_keyword_never_enters_or_leaves_card_cache(monkeypatch, cached):
    from unittest.mock import AsyncMock, Mock

    cfg = {"caps": {routing.KEYWORD}, "name": "Sorftime", "rev": "v1"}
    row = {"warnings": [], "channel": "api", "data": {"keyword": TERM, "data_source": "sorftime",
           "detail": {"data": {"keyword": "other", "monthly_search_volume": 30}, "doc": {}}}}
    remember = Mock()
    monkeypatch.setattr(providers, "registry", lambda source: {"sorftime": cfg})
    monkeypatch.setattr(providers, "load", AsyncMock(return_value=row))
    monkeypatch.setattr(service.cache, "schedule", lambda: {routing.KEYWORD: 1})
    monkeypatch.setattr(service.cache, "get", lambda *a: (row, 1) if cached else None)
    monkeypatch.setattr(service.cache, "remember", remember)
    monkeypatch.setattr(service.cache, "hit", Mock())
    with pytest.raises(ServiceError) as error:
        asyncio.run(service.lookup(routing.KEYWORD, keyword=TERM, source="sorftime", cache_only=cached))
    assert error.value.status_code == 422
    remember.assert_not_called()
