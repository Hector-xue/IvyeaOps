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


def verify_bookmarks(page, origin, out, width):
    """Exercise the shipped BrowserRouter on legacy bookmarks and history traversal."""
    from urllib.parse import parse_qs

    results = []
    for link, target, expected in (
        ("/skill-hub?tab=create", "/capabilities", {"tab": "skills", "seg": "create"}),
        ("/skill/trash?name=A%26B", "/capabilities",
         {"tab": "skills", "seg": "manage", "sub": "trash", "name": "A&B"}),
        ("/schedules?task=qa%2F1", "/automation", {"step": "task:qa/1"}),
    ):
        page.goto(origin + link)
        page.wait_for_function("path => location.pathname === path", arg=target)
        page.wait_for_function("document.body.innerText.length > 20 && !document.querySelector('#login-user')")
        parsed = urlsplit(page.url)
        assert parsed.netloc == urlsplit(origin).netloc and parsed.path == target
        assert all(parse_qs(parsed.query).get(k) == [v] for k, v in expected.items())
        results.append([link, parsed.path, parsed.query])
    page.go_back()
    page.wait_for_function("location.pathname === '/capabilities'")
    assert parse_qs(urlsplit(page.url).query)["name"] == ["A&B"]
    page.go_forward()
    page.wait_for_function("location.pathname === '/automation'")
    assert parse_qs(urlsplit(page.url).query)["step"] == ["task:qa/1"]
    page.wait_for_function("document.body.innerText.length > 20 && !document.querySelector('#login-user')")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    page.locator(".auto-detail").get_by_text("没有这个环节", exact=True).wait_for()
    page.screenshot(path=str(out / f"navigation-{width}.png"))
    (out / f"navigation-{width}.json").write_text(json.dumps(results))


def verify_non_admin(browser, origin, admin, width, height):
    """The server and the user route guard must independently deny the admin page."""
    user = {"email": f"qa-{width}@example.invalid", "password": secrets.token_urlsafe()}
    ctx = browser.new_context(viewport={"width": width, "height": height}, service_workers="block",
                              is_mobile=width < 500, has_touch=width < 500)
    try:
        ctx.route("**/*", lambda route: route.continue_()
                  if urlsplit(route.request.url).netloc == urlsplit(origin).netloc else route.abort())
        assert ctx.request.post(origin + "/api/auth/register", headers={"origin": origin}, data=user).json()["ok"]
        matched = [row for row in admin.get(origin + "/api/auth/admin/users").json() if row["email"] == user["email"]]
        assert len(matched) == 1
        assert admin.post(origin + f"/api/auth/admin/users/{matched[0]['id']}/status",
                          headers={"origin": origin}, data={"status": "active"}).json()["ok"]
        login = ctx.request.post(origin + "/api/auth/login",
                                 headers={"origin": origin}, data={"username": user["email"], "password": user["password"]})
        assert login.json()["role"] == "user"
        assert ctx.request.get(origin + "/api/auth/admin/users").status == 403
        page = ctx.new_page()
        page.goto(origin + "/users")
        page.wait_for_function("location.pathname === '/dashboard' && !document.querySelector('#login-user')")
        assert ctx.request.get(origin + "/api/auth/me").json()["role"] == "user"
        assert ctx.request.post(origin + "/api/auth/logout", headers={"origin": origin}).ok
        assert ctx.request.get(origin + "/api/auth/me").status == 401
    finally:
        ctx.close()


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
                            # 登录后浏览器立即替换文档。导航会回收旧文档的响应体，转交给页面前
                            # 先读取真实服务的原始响应。保留会话回读、刷新和登出检查。
                            roles = []

                            def login(route):
                                response = route.fetch(max_redirects=0)
                                roles.append(response.json()["role"])
                                route.fulfill(response=response)

                            page.route(origin + "/api/auth/login", login)
                            # 等换页后的首次身份读取完成，再验证独立的刷新，防止两次 me 串线。
                            with page.expect_response(lambda r: r.url == origin + "/api/auth/me" and r.status == 200) as first:
                                with page.expect_response(origin + "/api/auth/login") as result:
                                    page.locator("#login-pass").press("Enter")
                            assert result.value.status == 200 and roles == ["admin"]
                            assert first.value.json()["role"] == "admin"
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
                            verify_bookmarks(page, origin, out, width)
                            verify_non_admin(browser, origin, ctx.request, width, height)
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
