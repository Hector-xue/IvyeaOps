"""Listing 第一步「采集 ASIN 数据」（services/listing/scrape.run_scrape）。

2026-12-09 真实事故：B0HRZVFYFJ 亚马逊直连被拦 5 次、浏览器也没拿到，Sorftime 兜底只调了 product_detail、
却从它里面读主图和五点（这两样只在 product_content 里），结果只采到一个标题，任务照样显示「完成」，
后面几步无米下锅。
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from app.services import sorftime_service
from app.services.listing import scrape as S

# 信封和真实一致：{"doc": {字段说明}, "data": ...}（sorftime_service.unwrap 只认带 doc 的）
IMGS = [f"https://m.media-amazon.com/images/I/{i}.jpg" for i in range(7)]
DESC = "HIGH-RES CLARITY: 36MP photos<br>FAST MOTION DETECTION: 0.1s trigger<br>IP66 WATERPROOF"


@pytest.fixture()
def env(monkeypatch):
    saved = {}
    monkeypatch.setattr(S, "project_row", lambda pid, cols: {"asin": "B0HRZVFYFJ", "marketplace": "US", "scrape_data": None, "id": pid})
    monkeypatch.setattr(S, "update_project", lambda pid, **kw: saved.update(kw))
    monkeypatch.setattr(S, "_browser_bin", lambda: "/usr/bin/chrome")

    async def blocked(*a, **kw):
        return None
    monkeypatch.setattr(S, "_scrape_amazon_native", blocked)
    monkeypatch.setattr(S, "_scrape_amazon_browser", blocked)

    @asynccontextmanager
    async def client():
        yield object()
    monkeypatch.setattr(sorftime_service, "_make_client", client)
    answers = {"product_detail": ({"doc": {}, "data": {"title": "KJK Trail Camera 36MP 2.7K", "brand": "KJK"}}, None),
               "product_content": ({"doc": {}, "data": {"asin": '"B0HRZVFYFJ"', "main_image": IMGS, "description": DESC}}, None)}

    async def safe_call(client, tool, args, call_id):
        payload, err = answers[tool]
        return tool, payload, err
    monkeypatch.setattr(sorftime_service, "_safe_call", safe_call)
    return {"saved": saved, "answers": answers, "monkeypatch": monkeypatch}


def test_blocked_amazon_falls_back_to_full_sorftime_listing(env):
    data = asyncio.run(S.run_scrape("p1"))
    assert data["title"].startswith("KJK") and len(data["reference_images"]) == 7
    assert data["bullets"][0].startswith("HIGH-RES") and len(data["bullets"]) == 3
    assert data["scrape_source"] == "sorftime" and data["full_images_available"] is True
    assert any("拦截" in n for n in data["scrape_notes"])
    assert json.loads(env["saved"]["scrape_data"])["title"] == data["title"]


def test_amazon_page_without_bullets_gets_them_from_sorftime(env):
    async def native(*a, **kw):
        return {"title": "Amazon title", "imageUrls": ["https://a/1.jpg", "https://a/2.jpg"], "bullets": []}
    env["monkeypatch"].setattr(S, "_scrape_amazon_native", native)
    data = asyncio.run(S.run_scrape("p1"))
    assert data["scrape_source"] == "native" and data["title"] == "Amazon title"
    assert data["imageUrls"] == ["https://a/1.jpg", "https://a/2.jpg"]           # 亚马逊拿到的优先
    assert len(data["bullets"]) == 3


def test_nothing_anywhere_fails_with_reasons(env):
    env["answers"]["product_detail"] = (None, "Sorftime: no data")
    env["answers"]["product_content"] = (None, "Sorftime: no data")
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(S.run_scrape("p1"))
    msg = str(exc.value)
    assert "没采到" in msg and "拦截" in msg and "product_content" in msg and "手动" in msg
    assert "scrape_data" not in env["saved"]                                    # 不写空结果当「完成」


def test_content_for_another_asin_is_ignored(env):
    env["answers"]["product_content"] = ({"doc": {}, "data": {"asin": "B0OTHER000", "main_image": IMGS, "description": DESC}}, None)
    data = asyncio.run(S.run_scrape("p1"))
    assert data["title"].startswith("KJK") and not data.get("reference_images")
    assert any("B0OTHER000" in n for n in data["scrape_notes"])
