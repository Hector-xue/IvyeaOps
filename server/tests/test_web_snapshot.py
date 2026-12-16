"""网页快照（ADR-0081）：网址校验、内网拦截、真起一个本地页面让管理员截。"""
from __future__ import annotations

import asyncio
import http.server
import threading

import pytest

from app.services import web_snapshot as ws


def test_check_url_and_public():
    assert ws.check_url(" https://example.com/a ")[1] == "example.com"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://x", ""):
        with pytest.raises(ws.SnapshotError):
            ws.check_url(bad)
    assert ws.is_public("8.8.8.8")
    for ip in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "0.0.0.0", "::ffff:127.0.0.1"):
        assert not ws.is_public(ip), ip


def test_non_admin_cannot_hit_loopback():
    with pytest.raises(ws.SnapshotError, match="内网"):
        asyncio.run(ws.snapshot("http://127.0.0.1:9/", allow_private=False))
    with pytest.raises(ws.SnapshotError, match="内网"):
        asyncio.run(ws.snapshot("http://localhost:9/", allow_private=False))


@pytest.mark.skipif(not __import__("app.services.deliverable", fromlist=["x"]).chrome_bin(), reason="没有 Chrome")
def test_admin_real_snapshot(tmp_path):
    (tmp_path / "index.html").write_text("<html><head><meta charset='utf-8'><title>快照测试页</title></head><body><h1>hi</h1></body></html>",
                                         encoding="utf-8")

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(tmp_path), **k)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
        snap = asyncio.run(ws.snapshot(url, allow_private=True))
        assert snap["title"] == "快照测试页"
        png = ws.image_path(snap["id"])
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        srv.shutdown()
    with pytest.raises(ws.SnapshotError):
        ws.image_path("../../etc")
