"""关注清单的公开 ID 必须能通过前端编码后的删除请求回读。"""
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.security import require_user
from app.routers import home
from app.services.watchlist import market, store


@pytest.mark.parametrize("kind,field,table", [
    ("keyword", "keyword", "home_keyword"), ("market-watch", "query", "home_market_watch"),
])
@pytest.mark.parametrize("text", ["Öl Lampe", "1/4 lamp", "灯具 %2F", "LED"])
@pytest.mark.asyncio
async def test_remove_exact_watch(monkeypatch, tmp_path, kind, field, table, text):
    async def offline(*args, **kwargs):
        pass

    monkeypatch.setattr(market, "record_market_one", offline)
    monkeypatch.setattr(store, "db_path", lambda: str(tmp_path / "watch.db"))
    app = FastAPI()
    app.include_router(home.router)
    app.dependency_overrides[require_user] = lambda: "qa"
    path = "/" + kind
    # TestClient 对 httpx 已解码的 path 再次 unquote，会把字面 %2F 误当斜线。
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
        for site in ["DE", "US"]:
            row = await http.post(path, json={field: text, "marketplace": site})
            assert row.status_code == 200, row.text
        again = await http.post(path, json={field: text.lower(), "marketplace": "US"})
        assert again.status_code == 200
        url = path + "/" + quote(row.json()["id"], safe="")
        for _ in range(2):
            response = await http.delete(url)
            assert response.status_code == 200 and response.json()["ok"]
            with store.connect() as db:
                assert [r[0] for r in db.execute(f"SELECT marketplace FROM {table}")] == ["DE"]
