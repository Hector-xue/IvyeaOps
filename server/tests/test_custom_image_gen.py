"""生图接口：异步给任务号的、同步给图片的都收；三处消费方用同一套账号。"""
from __future__ import annotations

import asyncio
import base64

import pytest

from app.routers import assistant
from app.services import assistant_media as media


@pytest.fixture(autouse=True)
def use_api(monkeypatch, tmp_path):
    from app.core import hub_settings
    monkeypatch.setattr(hub_settings, "load", lambda: {"image_source": "api"})
    monkeypatch.setattr(media, "_JOBS_DIR", tmp_path)


def _fake_client(payload: dict, status: int = 200):
    class FakeResp:
        status_code = status
        text = ""

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return FakeResp()

    return FakeClient


def test_sync_openai_response_stashed_as_completed_job(monkeypatch):
    monkeypatch.setattr(media._im, "require", lambda: {"model": "dall-e-3", "api_key": "sk", "base_url": "https://x/v1"})
    b64 = base64.b64encode(b"img").decode()
    monkeypatch.setattr(media.httpx, "AsyncClient", _fake_client({"data": [{"b64_json": b64}]}))

    res = asyncio.run(assistant.image_submit(assistant.ImageReq(prompt="a cat"), _user="t"))
    tid = res["task_id"]
    assert tid.startswith("sync_")
    job = media._EDIT_JOBS[tid]
    assert job["status"] == "completed"
    assert job["images"][0].startswith("data:image/png;base64,")


def test_async_apimart_task_id_preserved(monkeypatch):
    monkeypatch.setattr(media._im, "require", lambda: {"model": "gpt-image-2", "api_key": "sk", "base_url": "https://apimart/v1"})
    monkeypatch.setattr(media.httpx, "AsyncClient", _fake_client({"data": [{"task_id": "t123"}]}))

    res = asyncio.run(assistant.image_submit(assistant.ImageReq(prompt="a cat"), _user="t"))
    assert res["task_id"] == "t123"  # async path untouched


def test_sync_url_response_supported(monkeypatch):
    monkeypatch.setattr(media._im, "require", lambda: {"model": "x", "api_key": "sk", "base_url": "https://x/v1"})
    monkeypatch.setattr(media.httpx, "AsyncClient",
                        _fake_client({"data": [{"url": "https://img/a.png"}]}))

    res = asyncio.run(assistant.image_submit(assistant.ImageReq(prompt="p"), _user="t"))
    assert media._EDIT_JOBS[res["task_id"]]["images"] == ["https://img/a.png"]


# ── 一套账号：Listing 出图、图片翻译也走它 ───────────────────────────────────

def test_sync_result_becomes_a_local_task(monkeypatch, tmp_path):
    from app.services import image_model as im
    monkeypatch.setattr(im.settings, "data_dir", tmp_path)
    assert im.task_of({"data": [{"task_id": "t9"}]}) == "t9"
    tid = im.task_of({"data": [{"b64_json": base64.b64encode(b"PNG").decode()}]})
    assert im.sync_result(tid) == (b"PNG", "")
    tid = im.task_of({"data": [{"url": "https://img/a.png"}]})
    assert im.sync_result(tid) == (b"", "https://img/a.png")
    assert im.task_of({"data": []}) == "" and im.sync_result("t9") is None and im.sync_result("sync-../../x") is None


def test_listing_images_use_the_configured_endpoint_and_model(monkeypatch, tmp_path):
    """以前 Listing 出图写死走 Apimart、写死 gpt-image-2，填了自定义接口对它没作用。"""
    from app.core import hub_settings as hs
    from app.services.listing import images
    from app.services import image_model as im
    monkeypatch.setattr(im.settings, "data_dir", tmp_path)
    monkeypatch.setattr(hs, "load", lambda: {"image_base_url": "https://my.relay/v1/", "image_api_key": "sk-mine", "image_model": "flux-pro"})
    seen: list = []

    class Client(_fake_client({"data": [{"b64_json": base64.b64encode(b"IMG").decode()}]})):
        async def post(self, url, **k):
            seen.append((url, k["headers"]["Authorization"], k["json"]["model"]))
            return await super().post(url, **k)
    monkeypatch.setattr(images.httpx, "AsyncClient", Client)
    stored = []
    monkeypatch.setattr(images, "_store_generated", lambda raw, size, pid, src: stored.append((raw, src)) or {"url": "/x"})

    async def flow():
        tid = await images._submit_generation("a", "1600x1600", [], "main")
        return await images._await_generation("p", tid, "1600x1600")
    assert asyncio.run(flow()) == {"url": "/x"} and stored == [(b"IMG", "")]
    assert seen == [("https://my.relay/v1/images/generations", "Bearer sk-mine", "flux-pro")]


def test_unconfigured_image_model_says_where_to_go(monkeypatch):
    import pytest
    from app.core import hub_settings as hs
    from app.services import image_model as im
    monkeypatch.setattr(hs, "load", lambda: {})
    with pytest.raises(Exception) as e:
        im.require()
    assert "生图模型" in e.value.detail
