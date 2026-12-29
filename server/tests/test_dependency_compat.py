"""DEP-02. Exercise the installed ASGI stack, without a running service or external account."""
from fastapi import FastAPI, File, Form, UploadFile, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware


def test_dependency_form_and_session():
    import secrets

    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key=secrets.token_hex(), https_only=True)

    from fastapi import Request

    @app.post("/files")
    async def upload(request: Request, item: UploadFile = File(...), amount: int = Form(...)):
        request.session["name"] = item.filename
        return {"name": item.filename, "text": (await item.read()).decode(), "value": amount}

    @app.get("/me")
    async def identity(request: Request):
        return request.session

    with TestClient(app, base_url="https://testserver") as client:
        file = {"item": ("试算.csv", "币种,USD".encode(), "text/csv")}
        assert client.post("/files", files=file, data={"amount": "invalid"}).status_code == 422
        assert client.get("/me").json() == {}
        result = client.post("/files", files=file, data={"amount": "12"})
        assert result.json() == {"name": "试算.csv", "text": "币种,USD", "value": 12}
        cookie = result.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie
        assert client.get("/me").json() == {"name": "试算.csv"}
        client.cookies.clear()
        assert client.get("/me").json() == {}


def test_dependency_stream_and_socket():
    app = FastAPI()
    closed = []

    @app.get("/stream")
    async def stream():
        async def events():
            try:
                yield "data: 起\n\n"
                yield "data: 终\n\n"
            finally:
                closed.append("events")
        return StreamingResponse(events(), media_type="text/event-stream")

    @app.websocket("/events")
    async def events(ws: WebSocket):
        await ws.accept()
        await ws.send_json(await ws.receive_json())
        await ws.close(code=1000)

    with TestClient(app) as client:
        response = client.get("/stream")
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.text == "data: 起\n\ndata: 终\n\n"
        assert closed == ["events"]
        with client.websocket_connect("/events") as ws:
            ws.send_json({"id": 12, "name": "回执"})
            assert ws.receive_json() == {"id": 12, "name": "回执"}
            assert ws.receive()["code"] == 1000


def test_browser_driver_starts_with_platform_lock(monkeypatch):
    """Prove the packaged driver works without a system Node substitution."""
    from importlib.metadata import version
    import sys

    from playwright.sync_api import sync_playwright

    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", "not-used")
    monkeypatch.delenv("PLAYWRIGHT_NODEJS_PATH")
    if sys.version_info < (3, 10):
        expected = "1.60.0"
    else:
        expected = "1.66.1"
    assert version("playwright") == expected
    from app.core.browser_driver import activate_driver, verify_node
    activate_driver()
    verify_node(expected)
    # A successful import alone misses dynamic loader failures on Linux.
    with sync_playwright() as api:
        assert api.chromium.name == "chromium"
        assert api.devices["iPhone 13"]["is_mobile"] is True


def test_driver_staging_does_not_install_arbitrary_code(tmp_path, monkeypatch):
    from app.core import browser_driver as driver
    import pytest

    monkeypatch.setattr(driver, "_private_dir", lambda: tmp_path / "private")
    monkeypatch.setattr(driver, "_compatible", lambda: True)
    invalid = tmp_path / "untrusted"
    invalid.write_bytes(b"not an official runtime")
    with pytest.raises(ValueError, match="checksum"):
        driver.stage_library(invalid)
    assert not (tmp_path / "private").exists()
    monkeypatch.setattr(driver, "_compatible", lambda: False)
    with pytest.raises(ValueError, match="unsupported"):
        driver.stage_library(invalid)


def test_driver_private_loader_rechecks_files_and_rejects_extra_libraries(tmp_path, monkeypatch):
    import hashlib
    import os
    import pytest
    from app.core import browser_driver as driver

    directory = tmp_path / "test venv"
    monkeypatch.setattr(driver, "_private_dir", lambda: directory)
    monkeypatch.setattr(driver, "_compatible", lambda: True)
    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", "not-used")
    monkeypatch.delenv("PLAYWRIGHT_NODEJS_PATH")
    library = tmp_path / "source"
    library.write_bytes(b"fixture")
    monkeypatch.setattr(driver, "LIB_SHA", hashlib.sha256(library.read_bytes()).hexdigest())
    driver.stage_library(library)
    driver.activate_driver()
    assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == str(directory / "node")
    assert "--library-path" in (directory / "node").read_text()
    with pytest.raises(FileExistsError):
        driver.stage_library(library)
    for name in ("libc.so.6", "node", "libatomic.so.1"):
        path = directory / name
        original = path.read_bytes() if path.is_file() else None
        path.write_bytes(b"modified")
        with pytest.raises(ValueError):
            driver.activate_driver()
        if original is not None:
            path.write_bytes(original)
        else:
            path.unlink()
