"""市场看板 · 竞品 / 自有 ASIN 卡片的数据解析（Sorftime 的真实返回格式）。

2026-11-30 用真实接口核对过：product_detail 的类目是结构化列表、字段名叫 category / sub_category，
而且**不带商品图**；以前按 top_category / subcategory + 文本「排名:23」去解析，于是卡片上 BSR 一律「—」、
图一律是占位。这里钉住新格式，以及补图时只认 ASIN 对得上的那一条。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.main import app  # noqa: F401 —— 先于 asyncio.run 导入（py3.9 模块级 Lock 的坑）
from app.services import asin_pulse_service as ap
from app.services.watchlist import asins as watch_asins, market as watch_market, store  # noqa: F401


def _detail(**kw):
    base = {
        "asin": "B081ZYLZSX", "title": "WOSPORTS Mini Trail Camera,30MP 1080P HD Game Camera",
        "brand": "WOSPORTS", "price": 19.19, "monthly_sales_volume": 574, "star_rating": 4.1,
        "review_count": 3561, "variation_count": 0,
        "category": ["Sports & Outdoors", "sporting-goods"],
        "sub_category": [["Game & Trail Cameras", "3413551", 55, "20261130"]],
    }
    base.update(kw)
    return {"doc": {}, "data": base}   # Sorftime 的真实信封：{doc: 字段说明, data: 内容}


def test_structured_categories_give_a_rank():
    n = ap._normalize(_detail(), None)
    # 大类只有名称没有排名 → 用细分类目排名，类目名跟着换
    assert n["bsr"] == 55 and n["bsr_category"] == "Game & Trail Cameras"
    assert n["sub_rank"] is None
    assert n["title"].startswith("WOSPORTS") and n["image"] is None


def test_legacy_text_categories_still_work():
    n = ap._normalize({"doc": {}, "data": {"title": "x", "top_category": "Sports & Outdoors（排名:23）",
                                "subcategory": "Trail Cameras（排名:5）"}}, None)
    assert n["bsr"] == 23 and n["bsr_category"] == "Sports & Outdoors" and n["sub_rank"] == 5


class _Client:
    pass


@pytest.fixture(autouse=True)
def _no_image_cache():
    """补图会先查本地 home_asin_image 缓存；每条测试从空缓存开始，免得上一条记下的图串过来。"""
    with store.connect() as conn:
        conn.execute("DELETE FROM home_asin_image")
    yield


def test_image_comes_from_search_only_when_asin_matches(monkeypatch):
    calls = []

    async def fake_call(client, tool, args, call_id=1):
        calls.append(tool)
        if tool == "product_detail":
            return tool, _detail(), None
        if tool == "product_variations":
            return tool, {"doc": {}, "data": []}, None
        if tool == "product_content":      # 按 ASIN 取图失败 → 退到按标题搜
            return tool, None, "not found"
        if tool == "product_search_from_name":
            return tool, {"doc": {}, "data": [
                {"asin": "B0OTHER0001", "main_image": "https://m.media-amazon.com/images/I/other.jpg"},
                {"asin": "B081ZYLZSX", "parent_asin": "B081ZYLZSX", "main_image": "https://m.media-amazon.com/images/I/mine.jpg"},
            ]}, None
        raise AssertionError(tool)

    class _Ctx:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(ap, "_safe_call", fake_call)
    monkeypatch.setattr(ap, "_make_client", lambda: _Ctx())
    res = asyncio.run(ap.fetch_asin_pulse("B081ZYLZSX", "US"))
    assert res["image"].endswith("/mine.jpg") and res["bsr"] == 55
    assert "product_search_from_name" in calls

    # 上次快照里有图：不再搜
    calls.clear()
    res = asyncio.run(ap.fetch_asin_pulse("B081ZYLZSX", "US", known_image="https://x/cached.jpg"))
    assert res["image"] == "https://x/cached.jpg" and "product_search_from_name" not in calls


def test_no_matching_asin_means_no_image(monkeypatch):
    async def fake_call(client, tool, args, call_id=1):
        if tool == "product_detail":
            return tool, _detail(), None
        if tool == "product_variations":
            return tool, {"doc": {}, "data": []}, None
        return tool, {"doc": {}, "data": [{"asin": "B0OTHER0001", "main_image": "https://x/other.jpg"}]}, None

    class _Ctx:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(ap, "_safe_call", fake_call)
    monkeypatch.setattr(ap, "_make_client", lambda: _Ctx())
    res = asyncio.run(ap.fetch_asin_pulse("B081ZYLZSX", "US"))
    assert res["image"] is None   # 宁可占位，也不挂别人家的图
    assert json.dumps(res, default=str)
