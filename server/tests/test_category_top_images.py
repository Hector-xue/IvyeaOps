"""市场看板 TOP 榜：商品清单与主图。

钉住的是：
  * 类目榜走 category_products（Sorftime 的 category_report 已不再带 top100_products，
    拿它出 TOP 榜会得到空榜）；main_image 是一组图，取第一张；
  * category_products 失败或为空时退回 category_report 试一次（旧形状的网关）；
  * 拿到的主图记进 home_asin_image；搜索排行（接口不带图）和老缓存从这里补图，不花调用。
"""
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager

from app.services import category_service
from app.services.watchlist import asins as watch_asins, market as watch_market, store  # noqa: F401

ROW = {"asin": "B0TEST0001", "title": "Trail cam", "brand": "Acme", "price": 93.64,
       "monthly_sales_volume": 10987, "ratings": 4.5, "rating_count": 658, "subcategory_rank": 3,
       "sub_category": [["Hunting Game Cameras", "3413551", 1], ["Sports Cameras", "999", 40]],
       "main_image": ["https://m.media-amazon.com/images/I/71a.jpg", "https://m.media-amazon.com/images/I/81b.jpg"]}


def _patch(monkeypatch, answers):
    calls = []

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        calls.append(tool)
        return tool, answers.get(tool, {"doc": {}, "data": {}}), None
    monkeypatch.setattr(category_service, "_make_client", client)
    monkeypatch.setattr(category_service, "_safe_call", call)
    return calls


def test_category_mode_uses_category_products_with_image(monkeypatch):
    calls = _patch(monkeypatch, {"category_products": {"doc": {}, "data": [ROW]}})
    r = asyncio.run(category_service.fetch_category("3413551", "US"))
    assert calls == ["category_products"]
    top = r["top"][0]
    assert top["image"] == "https://m.media-amazon.com/images/I/71a.jpg"
    # BSR 取正在看的那个细分类目里的排名（sub_category 第三项），不是 subcategory_rank（大类排名）
    assert (top["rating"], top["review_count"], top["bsr"], top["est_sales"]) == (4.5, 658.0, 1.0, 10987.0)
    assert r["category_name"] == "Hunting Game Cameras" and r["error"] is None
    assert r["image_pool"] == [{"asin": "B0TEST0001", "image": "https://m.media-amazon.com/images/I/71a.jpg"}]


def test_falls_back_to_category_report_when_products_empty(monkeypatch):
    legacy = {"doc": {}, "data": {"top100_products": [{"asin": "B0TEST0002", "title": "Old", "price": 20}]}}
    calls = _patch(monkeypatch, {"category_products": {"doc": {}, "data": []}, "category_report": legacy})
    r = asyncio.run(category_service.fetch_category("3413551", "US"))
    assert calls == ["category_products", "category_report"]
    assert r["top"][0]["asin"] == "B0TEST0002" and r["top"][0]["image"] is None and r["error"] is None


def test_empty_everywhere_is_an_error_not_an_empty_board(monkeypatch):
    _patch(monkeypatch, {})
    r = asyncio.run(category_service.fetch_category("3413551", "US"))
    assert r["top"] == [] and r["error"]


def test_remembered_images_fill_rows_without_image():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.ensure_schema(conn)
    store.remember_images(conn, [{"asin": "b0test0001", "image": "https://x/1.jpg"},
                                 {"asin": "B0TEST0003", "image": None}], "US")
    rows = [{"asin": "B0TEST0001"}, {"asin": "B0TEST0003"}, {"asin": "B0TEST0004", "image": "https://keep"}]
    store.fill_images(conn, rows, "US")
    assert [r.get("image") for r in rows] == ["https://x/1.jpg", None, "https://keep"]
    other = [{"asin": "B0TEST0001"}]
    store.fill_images(conn, other, "UK")          # 站点分开记
    assert other[0].get("image") is None


def test_fetch_images_by_asin(monkeypatch):
    seen = []

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        seen.append((tool, args["asin"]))
        if args["asin"] == "B0TEST0009":
            return tool, "No data", "未查询到"
        return tool, {"doc": {}, "data": {"asin": args["asin"], "main_image": ["https://m.media-amazon.com/images/I/x.jpg"]}}, None
    monkeypatch.setattr(category_service, "_make_client", client)
    monkeypatch.setattr(category_service, "_safe_call", call)
    got = asyncio.run(category_service.fetch_images(["b0test0001", "B0TEST0001", "B0TEST0009", "bad"], "US"))
    assert got == {"B0TEST0001": "https://m.media-amazon.com/images/I/x.jpg"}       # 取不到的不返回
    assert sorted(seen) == [("product_content", "B0TEST0001"), ("product_content", "B0TEST0009")]  # 去重、不合法的不查
