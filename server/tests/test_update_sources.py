"""Shared-IP limit and offline acceptance. Real public-key verification with an isolated signer."""

import asyncio
import base64
import hashlib
import io
import json
import time
import urllib.error
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services import setup_service as updater
from app.services import update_sources as sources
import test_desktop_update as desktop_cases
from test_desktop_update import archive, release

installation = desktop_cases.installation


@pytest.fixture
def signed(monkeypatch):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(sources, "PUBLIC_KEY", key.public_key().public_bytes_raw())
    monkeypatch.setattr(sources, "_checked", None)
    monkeypatch.setattr(sources, "_retry_at", 0)
    monkeypatch.setattr(updater, "app_version", lambda: "v1.14.4")
    monkeypatch.setattr(updater, "_windows_update_supported", lambda _: True)
    monkeypatch.setattr(updater, "_CANDIDATE", None)
    monkeypatch.setattr(updater, "_CANDIDATE_PROOF", "")
    monkeypatch.setattr(updater, "_CANDIDATE_DIGEST", "")
    monkeypatch.setattr(updater, "_UPDATE_STATE", {"phase": "idle", "target": ""})

    def make(data=b"zip", tag="v1.14.5"):
        size, sha = len(data), hashlib.sha256(data).hexdigest()
        proof = key.sign(f"IvyeaOps-Windows-x64\n{tag}\n{size}\n{sha}\n".encode())
        return {"tag": tag, "size": size, "sha256": sha, "signature": base64.b64encode(proof).decode()}

    return make


def response(obj):
    return io.BytesIO(json.dumps(obj).encode())


def test_primary_cached_for_download_only(signed, monkeypatch):
    query = Mock(side_effect=[response(signed()), response(signed(tag="v1.14.6"))])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    info = updater.update_info()
    assert info["source"] == "ivyea" and info["latest"] == "v1.14.5" and info["update_available"]
    assert query.call_args.args[0].full_url == sources.FEED
    thread = Mock()
    monkeypatch.setattr(updater.threading, "Thread", thread)
    assert updater.update_download("v1.14.5")["ok"] and query.call_count == 1
    assert thread.call_args.kwargs["args"][2].startswith(sources.BASE)
    assert updater.update_info()["latest"] == "v1.14.6" and query.call_count == 2
    with pytest.raises(updater.ServiceError, match="版本已变化"):
        updater.update_download("v1.14.5")


def test_same_tick_manual_recheck_and_concurrent_lookup(signed, monkeypatch):
    from contextlib import contextmanager

    clock = Mock()
    clock.monotonic.return_value = 42.0
    clock.time.return_value = time.time()
    monkeypatch.setattr(sources, "time", clock)
    query = Mock(side_effect=[response(signed()), response(signed(tag="v1.14.6"))])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    assert updater.update_info()["latest"] == "v1.14.5"
    assert updater.update_info()["latest"] == "v1.14.6"
    published = sources.signed_manifest(json.dumps(signed(tag="v1.14.7")).encode())

    @contextmanager
    def completed_while_waiting():
        sources._checked = (42.0, published)
        yield

    monkeypatch.setattr(sources, "_lock", completed_while_waiting())
    assert sources.lookup() is published
    assert query.call_count == 2


def test_github_rate_limit_and_recovery(signed, monkeypatch):
    reset = int(time.time()) + 400
    limited = urllib.error.HTTPError(
        sources.API,
        403,
        "Forbidden",
        {"X-RateLimit-Reset": str(reset), "X-RateLimit-Remaining": "0"},
        io.BytesIO(b'{"message":"API rate limit exceeded for test"}'),
    )
    query = Mock(side_effect=[response({}), limited, response({}), response(signed())])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    for _ in range(2):
        info = updater.update_info()
        assert info["code"] == "rate_limited" and info["retry_at"] == reset
        assert not info["latest"] and not info["update_available"] and "GitHub" in info["detail"]
    assert updater.update_info()["source"] == "ivyea"
    assert [c.args[0].full_url for c in query.call_args_list] == [
        sources.FEED,
        sources.API,
        sources.FEED,
        sources.FEED,
    ]


def test_invalid_signature_falls_back(signed, monkeypatch):
    manifest = signed()
    manifest["size"] += 1
    query = Mock(side_effect=[response(manifest), response(release())])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    assert updater.update_info()["source"] == "github"
    assert query.call_count == 2


def test_transient_then_success(signed, monkeypatch):
    query = Mock(side_effect=[TimeoutError(), response(signed())])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    assert updater.update_info()["source"] == "ivyea"
    assert all(c.args[0].full_url == sources.FEED for c in query.call_args_list)


@pytest.mark.parametrize("failure", [TimeoutError(), b"partial", 404, 429, 503])
def test_download_fallback_from_official(tmp_path, monkeypatch, failure):
    data = b"complete package"
    tag = "v1.14.5"
    path = tmp_path / "file.zip"
    primary = sources.download_url(tag, True)
    if isinstance(failure, int):
        failure = urllib.error.HTTPError(primary, failure, "unavailable", {}, io.BytesIO())
    query = Mock(
        side_effect=[io.BytesIO(failure) if isinstance(failure, bytes) else failure, io.BytesIO(data)]
    )
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    monkeypatch.setattr(updater, "_UPDATE_STATE", {})
    updater._download(primary, tag, len(data), hashlib.sha256(data).hexdigest(), path)
    assert path.read_bytes() == data and updater._UPDATE_STATE["source"] == "github"
    assert [c.args[0].full_url for c in query.call_args_list] == [primary, sources.download_url(tag, False)]


def test_local_write_error_does_not_switch_sources(tmp_path, monkeypatch):
    data = b"complete package"
    url = sources.download_url("v1.14.5", True)
    query = Mock(side_effect=lambda *a, **kw: io.BytesIO(data))
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    monkeypatch.setattr(updater, "_UPDATE_STATE", {})
    monkeypatch.setattr(updater, "_write_block", Mock(side_effect=OSError("disk full")))
    with pytest.raises(RuntimeError, match="磁盘"):
        updater._download(url, "v1.14.5", len(data), hashlib.sha256(data).hexdigest(), tmp_path / "test.zip")
    assert query.call_count == 1


def test_github_limit_retry_after(signed, monkeypatch):
    limited = urllib.error.HTTPError(sources.API, 429, "Limited", {"retry-after": "120"}, io.BytesIO())
    query = Mock(side_effect=[response({}), limited])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    start = int(time.time())
    info = updater.update_info()
    assert info["code"] == "rate_limited"
    assert start + 120 <= info["retry_at"] <= int(time.time()) + 120


def test_failed_refresh_drops_stale_release(signed, monkeypatch):
    query = Mock(side_effect=[response(signed()), response({}), response({})])
    monkeypatch.setattr(sources.urllib.request, "urlopen", query)
    assert updater.update_info()["update_available"]
    assert updater.update_info()["code"] == "metadata"
    assert sources.lookup(cached_only=True) is None


def test_import_admin_only(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import security
    from app.routers import setup
    from unittest.mock import AsyncMock

    app = FastAPI()
    app.include_router(setup.router, prefix="/api")
    app.dependency_overrides[security.require_user] = lambda: "test"
    monkeypatch.setattr(security, "_resolve_session_principal", lambda _: {"role": "user", "email": "test"})
    action = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(updater, "update_import", action)
    with TestClient(app) as client:
        client.cookies.set(security.settings.session_cookie_name, "synthetic")
        assert client.post("/api/setup/update/import", content=b"zip").status_code == 403
        action.assert_not_called()
        monkeypatch.setattr(
            security, "_resolve_session_principal", lambda _: {"role": "admin", "email": "test"}
        )
        r = client.post("/api/setup/update/import", content=b"zip", headers={"X-Ivyea-Manifest": "signed"})
        assert r.status_code == 200 and action.await_args.args[1:] == ("3", "signed")


async def chunks(data):
    yield data[:7]
    yield data[7:]


def test_offline_signed_package(signed, installation, monkeypatch):
    home, _ = installation
    monkeypatch.setattr(updater, "_runtime_root", lambda: home)
    monkeypatch.setattr(sources.urllib.request, "urlopen", Mock(side_effect=AssertionError))
    data = archive()
    manifest = json.dumps(signed(data))
    result = asyncio.run(updater.update_import(chunks(data), len(data), manifest))
    assert result["target"] == "v1.14.5"
    for _ in range(120):
        if updater.update_progress()["phase"] != "downloading":
            break
        time.sleep(0.05)
    assert updater.update_progress()["phase"] == "downloaded"
    assert (updater._CANDIDATE / "VERSION").read_bytes() == b"v1.14.5"
    first = updater._CANDIDATE
    asyncio.run(updater.update_import(chunks(data), len(data), manifest))
    for _ in range(120):
        if updater.update_progress()["phase"] != "downloading":
            break
        time.sleep(0.05)
    assert updater.update_progress()["phase"] == "downloaded" and updater._CANDIDATE == first
    assert (home / "data/example").read_bytes() == b"live" and not (home / ".ivyea-active.json").exists()


@pytest.mark.parametrize("case", ["signature", "tamper", "old", "unsigned", "short", "oversize", "busy"])
def test_import_rejected(signed, installation, monkeypatch, case):
    home, _ = installation
    monkeypatch.setattr(updater, "_runtime_root", lambda: home)
    data = archive()
    m = signed(data, tag="v1.14.4" if case == "old" else "v1.14.5")
    if case == "signature":
        m["sha256"] = "a" * 64
    if case == "busy":
        updater._UPDATE_STATE.update(phase="installing")
    raw = {"tamper": b"!" + data[1:], "short": data[:-1], "oversize": data + b"!"}.get(case, data)
    with pytest.raises(updater.ServiceError):
        asyncio.run(
            updater.update_import(chunks(raw), len(data), "" if case == "unsigned" else json.dumps(m))
        )
    assert updater._CANDIDATE is None and (home / "data/example").read_bytes() == b"live"
    if case == "busy":
        assert updater.update_progress()["phase"] == "installing"
