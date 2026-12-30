"""IR-B04-09/10。通过本地替身校验原任务号、用户隔离与提交次数。"""

import asyncio
import json
from contextlib import contextmanager

import httpx
import pytest

from app.core.errors import ServiceError
from app.core.security import current_user
from app.services import assistant_media as media


@contextmanager
def actor(uid):
    token = current_user.set({"id": uid, "email": f"user{uid}@example.invalid", "role": "user"})
    try:
        yield
    finally:
        current_user.reset(token)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "_JOBS_DIR", tmp_path)
    monkeypatch.setattr(media, "_EDIT_JOBS", {})
    monkeypatch.setattr(media._im, "generator", lambda: None)
    state = {"post": [], "get": [], "reply": {"data": [{"url": "https://example.invalid/photo.png"}]},
             "cfg": {"model": "stub", "base_url": "https://example.invalid", "api_key": "SECRET-VALUE"}}
    monkeypatch.setattr(media._im, "require", lambda: state["cfg"])

    async def source(image_url):
        return b"fixture", "image/png"

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            state["post"].append(url)
            if state.get("interrupt"):
                raise state["interrupt"]
            return httpx.Response(state.get("code", 200), json=state["reply"])

        async def get(self, url, **kwargs):
            state["get"].append(url)
            return httpx.Response(state.get("get_code", 200), json={"data": {"status": "completed", "result": {
                "images": [{"url": "https://example.invalid/photo.png"}]}}})

    monkeypatch.setattr(media, "_source_to_bytes", source)
    monkeypatch.setattr(media.httpx, "AsyncClient", Client)
    return state


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["sync", "async", "edit", "draw"])
async def test_receipt_is_scoped_across_restart(api, kind, monkeypatch):
    if kind == "async":
        api["reply"] = {"data": [{"task_id": "provider123"}]}
    elif kind == "draw":
        async def draw(*args):
            return b"fixture"
        monkeypatch.setattr(media._im, "generator", lambda: object())
        monkeypatch.setattr(media._im, "draw", draw)
        monkeypatch.setattr(media, "store_session_image", lambda raw: ("/api/assistant/session-image/test.png", len(raw)))
    with actor(1):
        task = (await media.submit_image("photo", image_urls=["ivyea-ref://fake"] if kind == "edit" else []))["task_id"]
        if kind == "async":
            assert task == "provider123"
        for _ in range(120):
            if (await media.image_status(task))["status"] == "completed":
                break
            await asyncio.sleep(.01)
        first = await media.image_status(task)
        assert first["status"] == "completed" and first["images"]
    for restart in (False, True):
        if restart:
            media._EDIT_JOBS.clear()
        before = len(api["get"])
        with actor(2), pytest.raises(ServiceError) as denial:
            await media.image_status(task)
        assert denial.value.status_code in (403, 404) and len(api["get"]) == before
        with actor(1):
            assert await media.image_status(task) == first
        with actor(1):
            rows = media.image_history("1")
            assert rows["total"] == 1 and rows["items"][0]["task_id"] == task
            assert rows["items"][0]["status"] == "completed" and rows["items"][0]["count"] == 1
            assert "provider" not in rows["items"][0] and "images" not in rows["items"][0]
        with actor(2):
            assert media.image_history("2") == {"items": [], "total": 0}
            with pytest.raises(ServiceError):
                media.image_history("1")
        assert len(api["get"]) == before
        assert all("SECRET-VALUE" not in f.read_text() for f in media._JOBS_DIR.glob("*.json"))


@pytest.mark.asyncio
async def test_unregistered_task_never_reaches_provider(api):
    with actor(1), pytest.raises(ServiceError):
        await media.image_status("not-registered")
    assert not api["get"]


@pytest.mark.asyncio
async def test_provider_change_cannot_poll_different_account(api):
    api["reply"] = {"data": [{"task_id": "provider123"}]}
    with actor(1):
        task = (await media.submit_image("photo"))["task_id"]
        api["cfg"]["api_key"] = "changed"
        with pytest.raises(ServiceError):
            await media.image_status(task)
    assert not api["get"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [502, 504, 503, "timeout", "connection", "malformed", "cancel"])
async def test_edit_unknown_never_resubmits(api, fault, monkeypatch):
    async def immediate(*args):
        return None

    # 旧版会重复提交，省去退避时间，仍完整计数。
    monkeypatch.setattr(media.asyncio, "sleep", immediate)
    if isinstance(fault, int):
        api.update(code=fault, reply={"error": "SECRET-VALUE"})
    elif fault == "malformed":
        api["reply"] = {"data": []}
    else:
        exc = {"timeout": httpx.ReadTimeout, "connection": httpx.ReadError, "cancel": asyncio.CancelledError}[fault]
        api["interrupt"] = exc("SECRET-VALUE")
    task = "edit_" + "0" * 16
    media._EDIT_JOBS[task] = {"status": "running", "images": [], "error": None, "owner": "1"}
    try:
        await media._run_edit_job(task, "stub", "photo", "auto", "test", "https://example.invalid", "ref")
    except asyncio.CancelledError:
        assert fault == "cancel"
    assert len(api["post"]) == 1
    job = media._load_job(task)
    assert job["status"] == "unknown" and job["owner"] == "1"
    assert "核对" in job["error"] and "SECRET-VALUE" not in str(job)


@pytest.mark.asyncio
async def test_interrupted_edit_cannot_recommend_resubmission(api):
    task = "edit_" + "1" * 16
    media._job_file(task).write_text(json.dumps({"id": task, "status": "running", "owner": "1", "images": []}))
    media._sweep_orphaned_jobs()
    with actor(1):
        data = await media.image_status(task)
    assert data["status"] == "unknown" and "核对" in data["error"]
    assert not api["post"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["network", "overload", "bad-response"])
async def test_generation_unconfirmed_never_echoes_credentials(api, fault):
    if fault == "network":
        api["interrupt"] = httpx.ReadError("SECRET-VALUE")
    elif fault == "overload":
        api.update(code=503, reply={"error": "SECRET-VALUE"})
    else:
        api["reply"] = {"data": "SECRET-VALUE"}
    with actor(1), pytest.raises(ServiceError) as failure:
        await media.submit_image("photo")
    assert failure.value.status_code in (502, 504) and len(api["post"]) == 1
    assert "SECRET-VALUE" not in str(failure.value) and "核对" in failure.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    {"data": [{"url": "not an image URL"}]}, {"data": [{"url": "  "}]},
    {"data": [{"url": "https://example.invalid/stale"}], "ok": False},
    {"data": [{"task_id": "erroneous"}], "error": {"token": "SECRET-VALUE"}},
    {"data": [{"b64_json": "***"}]},
])
async def test_malformed_submission_has_no_confirmed_image(api, reply):
    api["reply"] = reply
    with actor(1), pytest.raises(ServiceError) as exc:
        await media.submit_image("photo")
    assert "核对" in exc.value.detail and len(api["post"]) == 1
    assert not media._EDIT_JOBS and not api["get"]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [401, 403, 429])
async def test_explicit_rejection_does_not_retry_or_echo(api, code):
    api.update(code=code, reply={"error": "SECRET-VALUE"})
    with actor(1), pytest.raises(ServiceError) as exc:
        await media.submit_image("photo")
    assert exc.value.status_code == (429 if code == 429 else 403)
    assert "SECRET-VALUE" not in str(exc.value) and len(api["post"]) == 1


@pytest.mark.asyncio
async def test_duplicate_remote_receipt_blocks_ambiguous_lookup(api):
    api["reply"] = {"data": [{"task_id": "provider123"}]}
    with actor(1):
        task = (await media.submit_image("photo"))["task_id"]
    with actor(2), pytest.raises(ServiceError):
        await media.submit_image("photo")
    for uid in (1, 2):
        with actor(uid), pytest.raises(ServiceError):
            await media.image_status(task)
    assert not api["get"]


@pytest.mark.asyncio
async def test_partial_preserves_known_images(api):
    with actor(1):
        task = (await media.submit_image("photo", n=2))["task_id"]
        result = await media.image_status(task)
        assert result["status"] == "partial" and result["images"] == ["https://example.invalid/photo.png"]
        assert result["error"] and len(api["post"]) == 1


@pytest.mark.asyncio
async def test_old_ownerless_receipt_not_claimed_by_first_reader(api):
    task = "sync_" + "2" * 16
    file = media._job_file(task)
    data = json.dumps({"status": "completed", "images": ["https://example.invalid/old"]})
    file.write_text(data)
    for uid in (1, 2):
        with actor(uid), pytest.raises(ServiceError):
            await media.image_status(task)
    assert file.read_text() == data


@pytest.mark.asyncio
async def test_missing_local_receipt_does_not_recommend_a_new_submission(api):
    with actor(1):
        absent = await media.image_status("edit_" + "0" * 16)
        assert absent["status"] == "unknown" and "核对" in absent["error"]
        assert "重试" not in absent["error"]
        assert (await media.image_status("draw_invalid"))["status"] == "failed"
    assert not api["get"] and not api["post"]


@pytest.mark.asyncio
async def test_redirect_is_not_a_confirmed_receipt(api):
    api["get_code"] = 302
    with actor(1):
        media._bind_remote("original", api["cfg"], 1)
        with pytest.raises(ServiceError) as exc:
            await media.image_status("original")
    assert exc.value.status_code == 502 and "核对" in exc.value.detail
    assert len(api["get"]) == 1 and not api["post"]


def test_history_legacy_and_corrupt(api):
    media._job_file("draw_" + "a"*16).write_text("{")
    for i in range(4):
        media._job_file(f"sync_{i:016x}").write_text(json.dumps({
            "ts": 100+i, "status": "completed", "images": ["https://example.invalid/img"],
            **({"owner": "1"} if i < 3 else {}),
        }))
    with actor(1):
        result = media.image_history("1", 1, 1)
        assert result["total"] == 3 and [r["ts"] for r in result["items"]] == [101]
        assert result["items"][0]["preview"] == ""
    assert not api["post"] and not api["get"]


def test_history_api_is_private(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core import users
    from app.core.config import settings
    from app.core.security import ADMIN_ID, issue_session
    from app.main import app, _ALLOWED
    monkeypatch.setattr(users, "_DB", tmp_path / "users.db")
    monkeypatch.setattr(media, "_JOBS_DIR", tmp_path)
    users.init_db()
    uid = users.create_user("history@example.invalid", "test-session")["id"]
    users.set_status(uid, "active")
    media._job_file("draw_" + "a"*16).write_text(json.dumps({"owner": str(uid), "status": "failed"}))
    client = TestClient(app, headers={"origin": next(iter(_ALLOWED), "http://testserver")})
    path = "/api/assistant/image/history"
    assert client.get(path).status_code == 401
    for user, role, total in [(uid, "user", 1), (ADMIN_ID, "admin", 0)]:
        client.cookies.set(settings.session_cookie_name, issue_session(user, role))
        response = client.get(path)
        assert response.status_code == 200 and response.json()["total"] == total
        assert "no-store" in response.headers["Cache-Control"]
        assert client.get(path + "?limit=500").status_code == 422
