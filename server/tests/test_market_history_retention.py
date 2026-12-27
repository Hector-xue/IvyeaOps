"""Monthly and daily sales backfills must preserve independent ASIN observations."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import category_service, market_traffic_service, sorftime_service
from app.services.watchlist import market, store


def prior(days):
    return (date.today() - timedelta(days=days)).isoformat()


@pytest.fixture
def archive(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "db_path", lambda: str(tmp_path / "qa.sqlite3"))
    with store.connect() as db:
        db.execute("INSERT INTO home_watch(id,asin,marketplace,ts) VALUES('s','B0QA000077','US',0)")
        for n in (0, 2, 9, 17):
            db.execute("INSERT INTO home_snapshot(asin,marketplace,ts,metrics) VALUES(?,?,?,?)",
                       ("B0QA000077", "US", store.ts_for_day(prior(n)) + 6000, json.dumps({"price": 20+n})))
    monkeypatch.setattr(market_traffic_service, "fetch_keyword_trend_series", AsyncMock(return_value=([], None)))
    monkeypatch.setattr(market, "data_source", lambda s: s)

    def read():
        with store.connect() as db:
            return [tuple(r) for r in db.execute("SELECT id,ts,metrics FROM home_snapshot ORDER BY id")]
    return read


@pytest.mark.parametrize("mode", ["today", "history", "daily", "future", "bad_day", "daily_outside"])
def test_keep_multi_metric_rows_and_unrelated_days(monkeypatch, archive, mode):
    before = archive()
    day = {"today": prior(0), "future": prior(-1), "bad_day": "bad", "daily_outside": prior(9)}.get(mode, prior(2))
    monkeypatch.setattr(market_traffic_service, "fetch_product_trend_series", AsyncMock(return_value=([(day, 0)], None)))

    @asynccontextmanager
    async def client():
        yield object()

    monkeypatch.setattr(sorftime_service, "_make_client", client)
    monkeypatch.setattr(sorftime_service, "_safe_call", AsyncMock(return_value=("QA", {}, "offline")))
    monkeypatch.setattr(category_service, "_resolve_node", AsyncMock(return_value=("123", None, "node", None)))
    n = int(mode in {"history", "daily"})
    for _ in range(2):
        if mode.startswith("daily"):
            reply = asyncio.run(market.daily_backfill("lamp", days_wanted=1))
            assert reply["asin_daily"] == n
        else:
            reply = asyncio.run(market.backfill_history("lamp", "US"))
            assert reply["asin_points"] == n
        current = archive()
        assert current[:4] == before
        assert len(current) == 4 + n
        if n:
            assert current[-1][1] == store.ts_for_day(day)
            assert json.loads(current[-1][2]) == {"est_sales": 0}


def test_secondary_provider_error_is_retained(monkeypatch, archive):
    provider = Mock()
    provider.has.return_value = True
    provider.home_keyword_trend_series = AsyncMock(return_value=([(prior(9), 9)], None))
    provider.home_market_sales_series = AsyncMock(return_value=([], "sales unavailable"))
    provider.home_product_trend_series = AsyncMock(return_value=([], None))
    monkeypatch.setattr(market, "custom", lambda s: provider)
    reply = asyncio.run(market.backfill_history("lamp", "US", "custom:qa"))
    assert reply["market_points"] == 1 and reply["sales_error"] == "sales unavailable"
