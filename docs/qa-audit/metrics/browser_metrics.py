"""显式指定文件执行。在已构建的前端上做真实 BI 业务联测，登录与无关侧栏数据隔离。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import sync_playwright
import pytest

from test_metrics import A, B, D, seed, warehouse


def capture(page, label):
    if os.getenv("QA_METRICS_SHOTS"):
        page.screenshot(path=str(Path(os.environ["QA_METRICS_SHOTS"]) / (label + ".png")), animations="disabled")


@pytest.fixture
def page_and_requests(http, monkeypatch):
    from app.services.bi import business_time

    seed(monkeypatch)
    for n in range(1, 30):
        warehouse.replace_day(1, (date.fromisoformat(D) - timedelta(days=n)).isoformat(), "USD", [])
    monkeypatch.setattr(business_time, "today", lambda *a, **kw: date(2025, 1, 13))
    root = Path(os.getenv("QA_METRICS_DIST", "../client/dist")).resolve()
    assert (root / "index.html").is_file(), "Build client with npm run build first"
    requests = []
    with sync_playwright() as pw, ThreadPoolExecutor(max_workers=1) as executor:
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome") or shutil.which("chromium"),
            headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND", "--disable-gpu"],
            env={"HOME": os.environ["HOME"], "PATH": os.environ["PATH"], "LANG": "C.UTF-8"},
        )
        page = browser.new_page(viewport={"width": 1600, "height": 900}, locale="zh-CN", service_workers="block")
        page.set_default_timeout(30000)

        def dispatch(route):
            u = urlsplit(route.request.url)
            if u.netloc != "qa.invalid" or route.request.method != "GET":
                return route.abort()
            if u.path == "/api/auth/me":
                return route.fulfill(json={"username": "QA", "role": "admin", "permissions": []})
            if u.path == "/api/setup/status":
                return route.fulfill(json={"needs_setup": False})
            if u.path in ("/api/bi/overview", "/api/bi/table", "/api/bi/status", "/api/bi/export"):
                reply = executor.submit(http.get, u.path + "?" + u.query).result(timeout=45)
                requests.append([u.path, parse_qs(u.query), reply.status_code])
                return route.fulfill(
                    status=reply.status_code, body=reply.content, content_type=reply.headers["content-type"]
                )
            if u.path.startswith("/api/"):
                return route.fulfill(status=404, json={"detail": "unrelated API disabled"})
            target = (root / ("index.html" if u.path == "/bi" else u.path.lstrip("/"))).resolve()
            if root in target.parents and target.is_file():
                return route.fulfill(path=target)
            return route.abort()

        page.context.route("**/*", dispatch)
        page.context.route_web_socket("**/*", lambda s: s.close())
        try:
            page.goto("https://qa.invalid/bi?source=api&tab=detail")
            page.locator(".bi-tbl tbody tr").nth(1).wait_for()
            yield page, requests
        finally:
            browser.close()


def test_web_view(page_and_requests, observe):
    """023 实际 BI 明细显示两款商品销售额和毛利，且买家赢得率按降序排列"""
    page, calls = page_and_requests
    rows = page.locator(".bi-tbl tbody tr")
    assert "120.25" in rows.first.inner_text() and "21.25" in rows.first.inner_text()
    with page.expect_response(lambda r: "/api/bi/table" in r.url and "sort=buy_box" in r.url):
        page.locator(".bi-tbl th", has_text="Buybox").click()
    page.wait_for_timeout(600)
    actual = [r.inner_text().replace("\n", " ") for r in rows.all()]
    observe([calls[-1], actual])
    capture(page, "buybox")
    assert B in actual[0] and A in actual[1]


def test_hidden_search(page_and_requests, observe):
    """024 搜商品后切按店铺，若无可见筛选条件则显示整店 200 USD，并允许恢复当前查询"""
    page, calls = page_and_requests
    with page.expect_response(lambda r: "/api/bi/table" in r.url and "q=" + A in r.url):
        page.get_by_placeholder("搜 ASIN / 标题").fill(A)
    page.wait_for_timeout(500)
    assert page.locator(".bi-tbl tbody tr").count() == 1
    with page.expect_response(lambda r: "/api/bi/table" in r.url and "dim=store" in r.url):
        page.get_by_text("按店铺", exact=True).first.click()
    page.wait_for_timeout(600)
    txt = page.locator(".bi-tbl tbody").inner_text()
    hidden = not page.get_by_placeholder("搜 ASIN / 标题").is_visible()
    observe([calls[-1], txt, hidden])
    capture(page, "store-filter")
    if hidden:
        assert "200" in txt
    else:
        assert page.get_by_placeholder("搜 ASIN / 标题").input_value() == A and "120.25" in txt
