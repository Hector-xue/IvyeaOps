"""Originals go through the actual HTTP routers with isolated identities and storage."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.core.errors import ServiceError
from app.core.security import require_module, require_user, require_user_info
from app.routers import assistant, ivyea_agent, terminal
from app.services import agent_console, file_uploads, terminal_service
from app.services.capabilities.invoke import InvokeError, _read_file


def archive():
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("中文文档.txt", "测试")
    return buf.getvalue()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(file_uploads, "_ROOT", tmp_path / "files")
    monkeypatch.setattr(terminal_service, "_UPLOAD_DIR", tmp_path / "terminal")
    app = FastAPI()
    app.include_router(terminal.router, prefix="/api/terminal", dependencies=[Depends(require_module("terminal"))])
    app.include_router(ivyea_agent.router, prefix="/api/ivyea-agent", dependencies=[Depends(require_module("agents"))])
    app.include_router(assistant.router, prefix="/api/assistant")

    @app.exception_handler(ServiceError)
    async def handle(request, exc):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    with TestClient(app) as client:
        for path in ("/api/ivyea-agent/session-files", "/api/terminal/upload-file"):
            assert client.post(path, files={"file": ("a.bin", b"x")}).status_code == 401
        user = {"id": 13}
        app.dependency_overrides[require_user] = lambda: "example"
        app.dependency_overrides[require_user_info] = lambda: user
        yield client, user


@pytest.mark.parametrize("route", ["ivyea-agent/session-files", "terminal/upload-file", "terminal/upload-image"])
def test_binary_original(api, route, monkeypatch):
    client, user = api
    monkeypatch.setattr(agent_console, "_call", lambda *a: pytest.fail("archive must stay opaque"))
    payload = archive()
    url = "/api/" + route
    def send():
        res = client.post(url, files={"file": ("../../报告.zip", payload, "application/zip")})
        assert res.status_code == 200, res.text
        return res.json()
    a, b = send(), send()
    assert a["path"] != b["path"]
    assert a["name"] == "报告.zip" and a["size"] == len(payload)
    assert Path(a["path"]).read_bytes() == payload
    assert Path(a["path"]).suffix == ".zip"
    assert not list(Path(a["path"]).parent.glob("*.txt"))
    if route.startswith("ivyea-agent"):
        assert a["original_only"] and not a["text"]
        download = client.get(a["url"], params={"filename": a["name"]})
        assert download.content == payload
        assert download.headers["content-disposition"].startswith("attachment")
        assert download.headers["x-content-type-options"] == "nosniff"
        assert _read_file(a["url"], user)[1] == payload
        user["id"] = 29
        assert client.get(a["url"]).status_code == 404
        with pytest.raises(InvokeError):
            _read_file(a["url"], user)


def test_extract_or_preserve(api, monkeypatch):
    client, _ = api
    url = "/api/ivyea-agent/session-files"
    def send(contents, **form):
        return client.post(url, data=form, files={"file": ("报告.txt", contents)})
    monkeypatch.setattr(agent_console, "_call", lambda *a: {"text": "正文", "chars": 2})
    doc = send(b"abc").json()
    assert doc["text"] == "正文" and not doc["original_only"]
    assert client.get(doc["url"]).content == b"abc"
    assert send(b"abc", original_only="true").json()["original_only"]
    monkeypatch.setattr(agent_console, "_call", lambda *a: {"text": ""})
    assert send(b"abc").json()["original_only"]
    assert send(b"abc", extract_only="true").status_code == 422
    assert send(b"").json()["size"] == 0
    monkeypatch.setattr(agent_console, "_SESSION_FILE_MAX_BYTES", 2)
    assert send(b"abc").json()["original_only"]
    monkeypatch.setattr(file_uploads, "MAX_BYTES", 2)
    assert send(b"abc").status_code == 413


def test_stream_limits_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(file_uploads, "MAX_BYTES", 9)
    monkeypatch.setattr(file_uploads, "_CHUNK", 4)
    folder = tmp_path / "account"
    for size, status in ((None, 413), (1, 400)):
        data = b"A" * (10 if size is None else 3)
        with pytest.raises(ServiceError) as exc:
            file_uploads.store(BytesIO(data), "x", folder, size=size)
        assert exc.value.status_code == status and not list(folder.iterdir())
    result = file_uploads.store(BytesIO(b"123456789"), "noext", folder)
    assert Path(result["path"]).read_bytes() == b"123456789"
    assert not Path(result["path"]).suffix
    with pytest.raises(ServiceError):
        file_uploads.original(13, "../wrong")
