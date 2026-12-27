"""The local top-ten median includes observed zero sales. Missing values stay unknown."""
from contextlib import asynccontextmanager, closing
import asyncio
import json
import sqlite3

import pytest

from app.routers import home
from app.services import sorftime_service
from app.services.watchlist import store


@pytest.mark.parametrize(("values", "expected"), [
    ([0, "0", None], 0),
    ([0, 0, 9], 0),
    ([0, 8, "", None], 4),
    (["", None, "unknown"], None),
    ([3, 9, 21], 9),
    ([0, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19], 10),
], ids=["all-zero", "majority-zero", "even-with-missing", "unknown", "positive", "top-ten"])
def test_keyword_monthly_sales_median_and_cache(tmp_path, monkeypatch, values, expected):
    db = tmp_path / "home.sqlite3"
    monkeypatch.setattr(store, "db_path", lambda: str(db))
    calls = []

    @asynccontextmanager
    async def client():
        yield object()

    async def source(_client, tool, args, _index):
        assert args["keyword_support_site"] == "US"
        calls.append((tool, args["keyword"]))
        if tool == "keyword_extends":
            return 1, [{"keyword": "desk lamp", "monthly_search_volume": 250, "cpc": "0.89"}], None
        assert tool == "keyword_search_results"
        rows = [{"本产品月销量" if n % 2 else "monthly_sales_volume": v} for n, v in enumerate(values)]
        return 1, rows, None

    monkeypatch.setattr(sorftime_service, "_make_client", client)
    monkeypatch.setattr(sorftime_service, "_safe_call", source)
    req = home.KeywordPulseReq(keyword="lamp", marketplace="US", data_source="sorftime")

    async def collect():
        assert (await home.keyword_extends(req))["items"][0]["evidence_sales"] is None
        return [(await home.keyword_extends_sales(req))["items"][0]["evidence_sales"] for _ in range(2)]

    actual = asyncio.run(collect())
    cached = home.keyword_extends_cached("lamp")["items"][0]["evidence_sales"]
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        records = conn.execute("SELECT data FROM home_keyword_extends").fetchall()
    assert len(records) == 1
    saved = json.loads(records[0][0])[0]["evidence_sales"]
    assert [*actual, cached, saved] == [expected] * 4
    assert home.keyword_extends_cached("lamp", marketplace="DE")["items"] == []
    assert calls == [("keyword_extends", "lamp")] + [
        ("keyword_search_results", "desk lamp")
    ] * (2 if expected is None else 1)
