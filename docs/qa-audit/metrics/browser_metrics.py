"""显式指定文件执行。在已构建的前端上做真实 BI 业务联测，登录与无关侧栏数据隔离。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import csv
from decimal import Decimal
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
def page_and_requests(http, monkeypatch, request):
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
        case = getattr(request.node, "callspec", None)
        width = case.params.get("width", 1600) if case else 1600
        page = browser.new_page(viewport={"width": width, "height": 844 if width == 390 else 900},
                                is_mobile=width == 390, has_touch=width == 390, locale="zh-CN", service_workers="block")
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


@pytest.mark.parametrize("width", [1440, 390])
def test_bi_scope(page_and_requests, rev, width, observe):
    """029 明细、库存、店铺、切源、导出与图表使用当前可见范围，迟到的旧请求无效"""
    from app.services.data_gateway import performance
    from playwright.sync_api import expect

    expect.set_options(timeout=15000)
    page, calls = page_and_requests
    results = {}
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    action = page.locator(".bi-scroll")
    body = action.locator(".bi-tbl tbody")
    search = action.get_by_placeholder("搜 ASIN / 标题")
    export = action.get_by_text("导出 CSV", exact=True)
    store = action.get_by_text("按店铺", exact=True)
    parent = action.get_by_text("按父 ASIN", exact=True)
    tabs = page.locator(".bi-page .dsx-tabs")
    source = page.locator(".stp-source")
    picker = page.locator(".bi-page button.dsx-picker:not(.dsx-range)")
    expect(picker).to_have_count(0)
    currency = page.get_by_role("combobox", name="显示币种")
    expect(currency).to_have_value("")
    expect(currency.locator("option:checked")).to_have_text("原币 · USD")

    def detail_link(site, origin):
        link = body.locator("a[href^='/asin/']")
        expect(link).to_have_count(1)
        target = urlsplit(link.get_attribute("href"))
        assert target.path == "/asin/" + A
        assert parse_qs(target.query) == {"source": [origin], "marketplace": [site]}, target.query
        results.setdefault("detail_scopes", []).append([origin, site])

    def shot(name):
        results[name] = page.evaluate("() => [innerWidth, innerHeight, document.documentElement.scrollWidth]")
        observe(results)
        capture(page, f"scope-{width}-{name}")
        assert results[name][0] == width and results[name][2] <= width + 1

    def check(amount, stock=None):
        expect(body).to_contain_text(amount)
        expect(body.locator("tr")).to_have_count(1)
        if stock is not None:
            cell = body.locator("td").last
            cell.scroll_into_view_if_needed()
            expect(cell).to_have_text(str(stock))

    def download(amount, stock=None):
        with page.expect_download() as saved:
            export.click()
        with saved.value.path().open(encoding="utf-8-sig") as file:
            (row,) = csv.DictReader(file)
        assert Decimal(row["销售额（USD）"]) == Decimal(amount)
        params = next(item[1] for item in reversed(calls) if item[0] == "/api/bi/export")
        if stock is not None:
            assert Decimal(row["FBA可售"]) == stock and row["库存日期"] == D
        else:
            assert "q" not in params and "FBA可售" not in row
        results.setdefault("downloads", []).append([amount, stock, params["dim"][0], params.get("q"), params.get("sids")])
        observe(results)
        return params

    # 同一个父体，先看全部，再匹配单一子体。
    parent.click()
    check("200.00", 24)
    search.fill(A)
    check("120.25", 18)
    shot("parent")
    params = download("120.25", 18)
    assert params["q"] == [A] and params["scope_id"] == [warehouse.scope_id()]

    # 让 B 的结果比整店结果更晚返回。请求使用真实 FastAPI 和临时库。
    held = []
    pattern = "**/api/bi/table?*"
    page.route(pattern, lambda route: held.append(route) if "q=" + B in route.request.url else route.fallback())
    with page.expect_request(lambda r: "/api/bi/table" in r.url and "q=" + B in r.url):
        search.fill(B)
    store.click()
    check("200.00")
    assert not search.is_visible() and len(held) == 1
    with page.expect_response(lambda r: "/api/bi/table" in r.url and "q=" + B in r.url) as delayed:
        held.pop().fallback()
    page.unroute(pattern)
    reply = delayed.value
    reply.finished()
    (late,) = reply.json()["rows"]
    assert reply.ok and late["amount"] == 79.75 and late["afn_fulfillable_quantity"] == 6
    results["delayed"] = [late["amount"], late["afn_fulfillable_quantity"]]
    page.wait_for_timeout(450)
    check("200.00")
    shot("store")
    download("200")
    parent.click()
    expect(search).to_have_value(B)
    check("79.75", 6)
    # 同一浏览器任务输入 A 并立即切换，防抖结束后也不应污染整店。
    search.evaluate("""el => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, 'B0DEMO0001');
        el.dispatchEvent(new Event('input',{bubbles:true}));
        Array.from(document.querySelectorAll('.bi-scroll button')).find(b=>b.innerText==='按店铺').click();
    }""")
    check("200.00")
    page.wait_for_timeout(450)
    check("200.00")
    assert all("q" not in p for path, p, _ in calls if p.get("dim") == ["store"])
    parent.click()
    expect(search).to_have_value(A)
    check("120.25", 18)

    # 新站点同 ASIN，先选甲，再看甲乙合计，最后留乙。选定范围应跨页、刷新保留。
    warehouse.save_stores([{"sid": 2, "name": "模拟乙", "country": "JP"}])
    warehouse.replace_day(2, D, "USD", [{"asin": A, "amount": 305, "afn_fulfillable_quantity": 43}])
    for n in range(1, 30):
        warehouse.replace_day(2, (date.fromisoformat(D) - timedelta(days=n)).isoformat(), "USD", [])
    url = "https://qa.invalid/bi?source=api&tab=detail"
    page.goto(url)
    expect(body.locator("tr")).to_have_count(3)
    expect(picker).to_have_count(1)
    expect(picker).to_have_text("全部店铺")
    picker.click()
    menu = page.locator(".bi-page .dsx-menu")
    menu.get_by_text("模拟甲", exact=True).click()
    expect(body.locator("tr")).to_have_count(2)
    menu.get_by_text("模拟乙", exact=True).click()
    expect(body.locator("tr")).to_have_count(3)
    menu.get_by_text("模拟甲", exact=True).click()
    picker.click()
    check("305.00", 43)
    detail_link("JP", "api")
    assert download("305", 43)["sids"] == ["2"]
    tabs.get_by_text("总览", exact=True).click()
    expect(page.locator(".bi-hero-num")).to_contain_text("305.00")
    chart = page.locator(".bi-page .trendc svg.lc-svg").first
    chart.scroll_into_view_if_needed()
    box = chart.bounding_box()
    chart.hover(position={"x": int(box["width"]) - 10, "y": 120})
    expect(page.locator(".trendc-tip-val").first).to_contain_text("305.00")
    shot("chart")
    page.goto(url)
    check("305.00", 43)
    expect(picker).to_contain_text("模拟乙")

    # 只替代网页授权状态和后台排队，授权版本、缓存、BI 接口、CSV 仍由本地真实代码执行。
    performance.save(rev, "USD", D, D, [
        {"shop": "网页甲-US", "country": "US", "asin": A, "amount": 37, "day": D, "afn_fulfillable_quantity": 4}
    ])
    page.route("**/api/data-sources/store-preference", lambda r: r.fulfill(json={"source": "web"}))
    page.route("**/api/data-sources/lingxing-products", lambda r: r.fulfill(json={
        "enabled": True, "rows": [], "account": {"enabled": True, "builtin": True, "rev": rev, "retry_in": 0}
    }))
    page.route("**/api/data-sources/refresh*", lambda r: r.fulfill(json={
        "scope": "performance", "status": "idle", "site": "", "rev": rev, "clock": "08:00", "zone": "UTC"
    }))
    source.get_by_text("本机账号", exact=True).click()
    check("37.00", 4)
    detail_link("US", "web")
    web = download("37", 4)
    assert web["revision"] == [rev] and "scope_id" not in web and not web.get("sids")
    shot("web")
    source.get_by_text("领星 API", exact=True).click()
    check("305.00", 43)
    detail_link("JP", "api")
    expect(picker).to_contain_text("模拟乙")
    # 同一授权重新同步后移除乙，不能因选择器消失而自动把甲当成乙或直接查全部。
    warehouse.save_stores([{"sid": 1, "name": "模拟甲", "country": "US"}], snapshot=True)
    count = sum(1 for path, _, _ in calls if path == "/api/bi/table")
    page.goto(url)
    reset = page.get_by_text("查看当前全部店铺", exact=True)
    expect(reset).to_be_visible()
    assert not body.is_visible() and count == sum(1 for path, _, _ in calls if path == "/api/bi/table")
    reset.click()
    expect(body.locator("tr")).to_have_count(2)
    expect(body).not_to_contain_text("305.00")
    assert not errors, errors
    results["table_export_checks"] = len([item for item in calls if item[0] in ("/api/bi/table", "/api/bi/export")])
    observe(results)
    # 独立的离线缺字段反例。不能靠店名后缀推定站点，原商品数据也不能消失。
    for country in ("", "未知-US"):
        warehouse.save_stores([{"sid": 1, "name": "模拟甲-UK", "country": country}], snapshot=True)
        page.goto(url)
        expect(body.locator("tr")).to_have_count(2)
        expect(body).to_contain_text("120.25")
        expect(body).to_contain_text("站点待核实")
        expect(body.locator("a[href^='/asin/']")).to_have_count(0)
        assert not errors, errors
    results["unknown_site"] = {"cases": 2, "rows_each": 2, "links": 0}
    observe(results)
