"""Serve an isolated Vite harness build, never a running product instance."""

from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import tempfile
from threading import Thread
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import sync_playwright


@contextmanager
def browser(bundle):
    root = Path(bundle).resolve()
    if "Ivyea · 验证台" not in (root / "index.html").read_text(encoding="utf-8"):
        raise ValueError("Expected a Vite harness build")

    class Handler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *args):
            super().__init__(*args, directory=str(root))

        def log_message(self, fmt, *args):
            pass

        def end_headers(self):
            self.send_header("Content-Security-Policy", "connect-src " + origin)
            super().end_headers()

        def list_directory(self, path):
            self.send_error(404)

        def do_GET(self):
            # Mirrors client/vite.harness.config.ts. Avoid serving directory listings.
            path = urlsplit(self.path).path
            if path.startswith(("/api/assistant/image/ref/", "/api/assistant/session-image/")):
                self.path = "/art/bg.png"
            elif path.startswith("/api/"):
                self.send_error(404)
                return
            f = Path(self.translate_path(self.path)).resolve()
            if root not in f.parents and f != root:
                self.send_error(404)
                return
            if not f.is_file() and not f.suffix:
                self.path = "/index.html"
            try:
                super().do_GET()
            except (BrokenPipeError, ConnectionResetError):
                # Switching pages can cancel late static downloads.
                self.close_connection = True

    class Server(ThreadingHTTPServer):
        request_queue_size = 128

    with Server(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as home:
        origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                chrome = shutil.which("google-chrome") or shutil.which("chromium")
                if not chrome:
                    raise RuntimeError("System Chrome/Chromium required")
                engine = pw.chromium.launch(
                    executable_path=chrome,
                    headless=True,
                    env={"PATH": os.environ["PATH"], "HOME": home, "LANG": "C.UTF-8"},
                    args=[
                        "--disable-gpu",
                        "--disable-background-networking",
                        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                    ],
                )
                try:
                    yield engine, origin
                finally:
                    engine.close()
        finally:
            server.shutdown()
            thread.join()


def open_page(engine, origin, width=390, height=844):
    page = engine.new_page(
        viewport={"width": width, "height": height},
        is_mobile=width <= 1024,
        has_touch=width <= 1024,
        device_scale_factor=1,
        service_workers="block",
        locale="zh-CN",
    )
    page.context.route(
        "**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
    )
    page.set_default_timeout(12000)
    return page


def goto(page, origin, path, theme="zhumo-light"):
    bare, _, options = path.partition("?")
    page.goto(origin + "/?" + urlencode({"r": bare, "t": theme}) + "&" + options)
    page.wait_for_function("""() => document.querySelector('#root')?.innerText.trim().length > 6
        && !document.querySelector('#root')?.innerText.startsWith('正在验证登录')""")
