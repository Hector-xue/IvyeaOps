"""Cold start a packaged UI on an OS-assigned loopback port. No service management."""

from __future__ import annotations
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


def worker(fd):
    import dotenv

    dotenv.load_dotenv = lambda *a, **kw: False

    def no_remote(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            raise PermissionError("QA cannot call another service")
        if event == "subprocess.Popen":
            raise PermissionError("no external tools")

    sys.addaudithook(no_remote)
    import uvicorn
    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    server.run(sockets=[socket.socket(fileno=fd)])


def main():
    import httpx
    from playwright.sync_api import sync_playwright

    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    dist = Path("client/dist").resolve(strict=True)
    assert (dist / "index.html").is_file() and "验证台" not in (dist / "index.html").read_text()
    with tempfile.TemporaryDirectory() as temp, socket.socket() as s:
        root = Path(temp)
        (root / "client").mkdir()
        (root / "client/dist").symlink_to(dist)
        s.bind(("127.0.0.1", 0))
        s.listen(32)
        origin = "http://127.0.0.1:" + str(s.getsockname()[1])
        password = secrets.token_urlsafe()
        env = {
            "HOME": temp,
            "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin",
            "PYTHONUTF8": "1",
            "PYTHONPATH": str(Path("server").resolve()),
            "IVYEA_OPS_ROOT": temp,
            "IVYEA_AGENT_AUTO_START": "0",
            "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
            "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_OPS_ALLOWED_ORIGINS": origin,
            "ADMIN_PASSWORD": password,
            "IVYEA_HOME": temp + "/agent",
            "HERMES_HOME": temp + "/hermes",
        }
        start = time.monotonic()
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "worker", str(s.fileno())],
            cwd=temp,
            env=env,
            pass_fds=(s.fileno(),),
        )
        try:
            with httpx.Client(base_url=origin, trust_env=False, timeout=240) as http:
                assert http.get("/api/health").json()["service"] == "IvyeaOps"
                boot = round(time.monotonic() - start, 2)
                assert http.get("/api/auth/me").status_code == 401
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    channel="chrome", headless=True, args=["--disable-background-networking", "--disable-gpu"]
                )
                rows = []
                try:
                    for width, height in [(1440, 900), (390, 844)]:
                        ctx = browser.new_context(
                            viewport={"width": width, "height": height},
                            is_mobile=width < 500,
                            has_touch=width < 500,
                            service_workers="block",
                        )
                        ctx.route(
                            "**/*",
                            lambda route: (
                                route.continue_()
                                if urlsplit(route.request.url).netloc == urlsplit(origin).netloc
                                else route.abort()
                            ),
                        )
                        page = ctx.new_page()
                        page.set_default_timeout(60000)
                        try:
                            page.goto(origin + "/dashboard")
                            page.locator("#login-user").fill("admin")
                            page.locator("#login-pass").fill(password)
                            with page.expect_response("**/api/auth/login") as result:
                                page.locator("#login-pass").press("Enter")
                            assert result.value.json()["role"] == "admin"
                            page.wait_for_function(
                                "location.pathname!='/login' && !document.querySelector('#login-user')"
                            )
                            assert ctx.request.get(origin + "/api/auth/me").json()["role"] == "admin"
                            with page.expect_response("**/api/auth/me") as retry:
                                page.reload()
                            assert retry.value.json()["role"] == "admin"
                            page.wait_for_function(
                                "document.body.innerText.length>20 && !document.querySelector('#login-user')"
                            )
                            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                            assert ctx.request.post(origin + "/api/auth/logout", headers={"origin": origin}).ok
                            page.goto(origin + "/dashboard")
                            page.locator("#login-user").wait_for()
                            assert ctx.request.get(origin + "/api/auth/me").status == 401
                            rows.append([width, height, "admin", 401])
                        except Exception:
                            page.locator("input").evaluate_all("xs=>xs.forEach(x=>x.value='')")
                            page.screenshot(path=str(out / ("login-" + str(width) + ".png")))
                            raise
                        finally:
                            ctx.close()
                finally:
                    browser.close()
            result = {"startup_seconds": boot, "session_roundtrips": rows}
            (out / "live.json").write_text(json.dumps(result))
            print(result)
        finally:
            proc.terminate()
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(int(sys.argv[2]))
    else:
        main()
