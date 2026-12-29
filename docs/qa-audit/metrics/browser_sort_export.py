"""候选生产构建 + 真实隔离 BI API。图表、登录与权限的其他判据分别见 DATA-029 和后端测试。"""

from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect
import pytest

from browser_metrics import capture, page_and_requests  # noqa: F401
from test_metrics import A, B, D, warehouse


def last_request(calls, endpoint):
    _, params, status = next(row for row in reversed(calls) if row[0] == "/api/bi/" + endpoint)
    assert status == 200
    return {key: v for key, (v,) in params.items()}


def check_bounds(head, key, result, observe):
    # 不主动滚动到目标，测量点击或按键后用户实际看到的列头，包含排序箭头。
    bounds = head.evaluate("""async th => {
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const wrap = th.closest('.dsx-table-wrap');
        const left = wrap.getBoundingClientRect().left + wrap.clientLeft;
        const fixed = th.parentElement.cells[0].getBoundingClientRect();
        const box = th.getBoundingClientRect();
        return {width: innerWidth, firstRight: fixed.right, wrapLeft: left, wrapRight: left + wrap.clientWidth,
                left: box.left, right: box.right, scroll: wrap.scrollLeft, order: th.getAttribute('aria-sort')};
    }""")
    result.setdefault("headers", []).append({"sort": key, **bounds})
    observe(result)
    assert max(bounds["wrapLeft"], bounds["firstRight"]) - 1 <= bounds["left"], bounds
    assert bounds["left"] < bounds["right"] <= bounds["wrapRight"] + 1, bounds


def download(page, calls, result, label, touch=False, offset=0):
    button = page.get_by_text("导出 CSV", exact=True)
    with page.expect_download(timeout=45000) as event:
        button.tap() if touch else button.click()
    saved = event.value
    assert saved.failure() is None
    path = saved.path()
    content = path.read_bytes()
    assert content.startswith(b"\xef\xbb\xbf")
    params = last_request(calls, "export")
    assert saved.suggested_filename == f"经营分析-{params['dim']}-{params['start']}_{params['end']}.csv"
    query = last_request(calls, "table")
    assert query.pop("limit") == "100" and query.pop("offset") == str(offset) and query == params
    assert params["scope_id"] == warehouse.scope_id()
    if os.getenv("QA_METRICS_SHOTS"):
        saved.save_as(Path(os.environ["QA_METRICS_SHOTS"]) / (label + ".csv"))
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows and None not in rows[0]
    result[label] = {"rows": len(rows), "sha256": hashlib.sha256(content).hexdigest(),
                     "params": {k: v for k, v in params.items() if k != "scope_id"}}
    return rows


@pytest.mark.parametrize("width", [1440, 390])
def test_sort_and_download(page_and_requests, http, width, observe):  # noqa: F811
    """030 桌面键盘和手机触控驱动明细排序、切日期与搜索，逐行独立读回 CSV 并拦截过期下载"""
    page, calls = page_and_requests
    result, downloads, errors = {}, [], []
    page.on("download", lambda file: downloads.append(file.suggested_filename))
    page.on("pageerror", lambda error: errors.append(str(error)))
    headers = page.locator(".bi-tbl th")
    box = headers.filter(has_text="Buybox")
    change = headers.filter(has_text="销售额环比")
    codes = page.locator(".bi-tbl tbody .dsx-code .dsx-num")
    touch = width == 390
    url = "**/api/bi/export?*"

    def select(locator):
        locator.tap() if touch else locator.click()

    def sort(head, key, desc, expected, *, repeat=False):
        with page.expect_response(lambda r: "/api/bi/table?" in r.url and "sort=" + key in r.url) as pending:
            if touch:
                head.tap()
            else:
                if not repeat:
                    head.focus()
                page.keyboard.press("Enter" if desc else "Space")
        reply = pending.value
        assert reply.ok
        rows = reply.json()["rows"]
        assert [row["asin"] for row in rows] == expected
        expect(head).to_have_attribute("aria-sort", "descending" if desc else "ascending", timeout=15000)
        expect(codes).to_have_text(expected, timeout=15000)
        p = last_request(calls, "table")
        assert p["desc"] == str(desc).lower() and p["sort"] == key
        if not touch:
            result.setdefault("focus_after_sort", []).append(page.evaluate("document.activeElement.tagName"))
            expect(head).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth") <= width + 1
        check_bounds(head, key, result, observe)
        return rows

    def check(label, expected):
        rows = download(page, calls, result, f"{width}-{label}", touch)
        assert [r["ASIN"] for r in rows] == codes.all_text_contents() == expected
        for item in rows:
            amount, pct, profit, stock = {
                A: ("120.25", "0.8", "21.25", 18), B: ("79.75", "0.95", "-1.25", 6),
            }[item["ASIN"]]
            assert item["店铺"] == "模拟甲" and item["库存日期"] == D
            assert item["日期完整性"] == "complete" and item["未完整日期"] == ""
            assert item["库存口径"] == "截止日快照" and Decimal(item["FBA可售"]) == stock
            assert Decimal(item["销售额（USD）"]) == Decimal(amount)
            assert Decimal(item["订单毛利（USD）"]) == Decimal(profit)
            assert Decimal(item["Buybox"]) == Decimal(pct)
        observe(result)
        return rows

    expect(codes).to_have_text([A, B])
    sort(box, "buy_box", True, [B, A])
    if not touch:
        # 排序重取后，直接按空格再按回车，不允许测试重新寻找焦点。
        sort(box, "buy_box", False, [A, B], repeat=True)
        sort(box, "buy_box", True, [B, A], repeat=True)
    expect(page.locator(".bi-tbl tbody tr td:nth-child(8)")).to_have_text(["95.0%", "80.0%"])
    box.scroll_into_view_if_needed()
    capture(page, f"{width}-buybox")
    check("desc", [B, A])
    sort(box, "buy_box", False, [A, B])
    check("asc", [A, B])

    # 暂停已送到拦截层的下载，在新的商品范围生效后才放回。旧文件不得送达。
    held = []
    page.route(url, lambda route: held.append(route), times=1)
    with page.expect_request(lambda request: urlsplit(request.url).path == "/api/bi/export"):
        select(page.get_by_text("导出 CSV", exact=True))
    expect(page.get_by_text("导出中…", exact=True)).to_be_disabled()
    search = page.get_by_placeholder("搜 ASIN / 标题")
    assert len(held) == 1
    route = held.pop()
    pending = urlsplit(route.request.url)
    with ThreadPoolExecutor(max_workers=1) as executor:
        reply = executor.submit(http.get, pending.path + "?" + pending.query).result(timeout=45)
    assert reply.status_code == 200
    assert hashlib.sha256(reply.content).hexdigest() == result[f"{width}-asc"]["sha256"]
    with page.expect_event("requestfailed", predicate=lambda req: req.url == route.request.url) as cancelled:
        search.fill(A)
        expect(codes).to_have_text([A], timeout=15000)
        route.fulfill(status=reply.status_code, body=reply.content, content_type=reply.headers["content-type"])
    assert cancelled.value.failure
    result["cancelled_request"] = cancelled.value.failure
    check("filtered", [A])
    assert last_request(calls, "export")["q"] == A and len(downloads) == 3
    search.clear()
    expect(codes).to_have_text([A, B])

    # 甲 100 → 120.25，乙 65 → 79.75。环比降序与绝对增量降序相反。
    prior = (date.fromisoformat(D) - timedelta(days=7)).isoformat()
    warehouse.replace_day(1, prior, "USD", [{"asin": A, "amount": 100}, {"asin": B, "amount": 65}])
    select(page.locator(".bi-page .dsx-range"))
    select(page.locator(".dsx-range-presets").get_by_text("近 7 天", exact=True))
    expect(change).to_be_visible(timeout=15000)
    expect(codes).to_have_text([A, B], timeout=15000)
    first = (date.fromisoformat(D) - timedelta(days=6)).isoformat()
    assert last_request(calls, "table")["start"] == first
    sort(change, "amount_change", True, [B, A])
    saved = check("change", [B, A])
    assert Decimal(saved[0]["销售额增量（USD）"]) == Decimal("14.75")
    assert Decimal(saved[1]["销售额增量（USD）"]) == Decimal("20.25")
    assert [float(r["销售额环比"]) for r in saved] == pytest.approx([14.75 / 65, 20.25 / 100])
    select(page.locator(".bi-page .dsx-range"))
    select(page.locator(".dsx-range-presets").get_by_text("近 90 天", exact=True))
    expect(headers.nth(1)).to_have_attribute("aria-sort", "descending", timeout=15000)
    expect(change).to_have_count(0)
    expect(codes).to_have_text([A, B], timeout=15000)
    assert last_request(calls, "table")["sort"] == "amount"
    select(page.locator(".bi-page .dsx-tabs").get_by_text("销售与流量", exact=True))
    # 两页都有退款率和 Buybox。必须等新页及其 50 条查询生效，避免点中旧明细。
    expect(page.get_by_text("商品销售与流量", exact=True)).to_be_visible(timeout=15000)
    expect(search).to_have_count(0)
    expect(headers.filter(has_text="退款率")).to_be_visible(timeout=15000)
    expect(codes).to_have_text([A, B], timeout=15000)
    assert last_request(calls, "table")["limit"] == "50"
    # 90 天涵盖 D-7，缺少权重时两者都是未知。缩到 7 天，保留降序并恢复真实比率。
    unknown = sort(box, "buy_box", True, [A, B])
    assert [row["buy_box"] for row in unknown] == [None, None]
    rates = page.locator(".bi-tbl tbody tr td:nth-child(6)")
    expect(rates).to_have_text(["—", "—"])
    expect(page.get_by_text("按Buybox从高到低", exact=True)).to_be_visible()
    select(page.locator(".bi-page .dsx-range"))
    select(page.locator(".dsx-range-presets").get_by_text("近 7 天", exact=True))
    expect(codes).to_have_text([B, A], timeout=15000)
    expect(rates).to_have_text(["95.0%", "80.0%"])
    final = last_request(calls, "table")
    assert (final["start"], final["sort"], final["desc"]) == (first, "buy_box", "true")
    result["sales"] = {"90days": [None, None], "7days": rates.all_text_contents()}
    assert len(downloads) == 4 and not errors
    observe({**result, "downloads": len(downloads), "cancelled": 1, "width": width})


def test_full_download(page_and_requests, http, observe):  # noqa: F811
    """031 5003 项实际升序下载，逐行核对独立输入与 API 两页，验证缺值、零、特殊字符、币种及质量列"""
    page, calls = page_and_requests
    n = 5003
    title = '示例,"组合"\n新行'
    warehouse.replace_day(1, D, "USD", [
        {"asin": f"B0{i:08d}", "amount": i / 100, "sessions_total": 10,
         "buy_box_percentage": None if i % 3 == 0 else 0 if i % 3 == 1 else .95,
         "item_name": title, "afn_fulfillable_quantity": i}
        for i in reversed(range(n))
    ])
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("requestfailed", lambda req: errors.append([urlsplit(req.url).path, req.failure]))
    # 深链刷新保留来源。去掉来源后再验证从账号偏好选择仓库。
    preference = "/api/data-sources/store-preference"
    assert parse_qs(urlsplit(page.url).query)["source"] == ["api"]
    with page.expect_response(lambda r: "/api/bi/table?" in r.url, timeout=45000) as explicit:
        page.reload()
    assert explicit.value.ok and parse_qs(urlsplit(page.url).query)["source"] == ["api"]
    assert "revision" not in parse_qs(urlsplit(explicit.value.url).query)
    assert explicit.value.json()["total"] == n
    with ThreadPoolExecutor(max_workers=1) as executor:
        def resolve_source(route):
            result = executor.submit(http.get, preference).result(timeout=45)
            route.fulfill(status=result.status_code, body=result.content, content_type=result.headers["content-type"])

        page.route("**" + preference, resolve_source, times=1)
        with (page.expect_response(lambda r: "/api/bi/table?" in r.url, timeout=45000) as pending,
              page.expect_response(lambda r: urlsplit(r.url).path == preference) as chosen):
            page.goto("https://qa.invalid/bi?tab=detail")
        assert chosen.value.request.method == "GET"
        assert chosen.value.ok and chosen.value.json() == {"source": "api"}
    reply = pending.value
    assert reply.ok, (reply.status, reply.text()[:200])
    data = reply.json()
    assert data["total"] == n and len(data["rows"]) == 100
    assert data["rows"][0]["asin"] == "B000005002"
    codes = page.locator(".bi-tbl tbody .dsx-code .dsx-num")
    try:
        expect(codes).to_have_count(100, timeout=45000)
    except AssertionError:
        capture(page, "all-5003-error")
        observe({"errors": errors, "api": [(url, rc) for url, _, rc in calls],
                 "body": page.locator("body").inner_text()[:650]})
        raise
    expect(codes.first).to_have_text("B000005002")
    amount = page.locator(".bi-tbl th").nth(1)
    amount.click()
    expect(codes).to_have_count(100, timeout=45000)
    expect(codes.first).to_have_text("B000000000")
    result = {}
    check_bounds(amount, "amount", result, observe)
    visible = codes.all_text_contents()
    for offset in (100, 200, 300, 400):
        page.get_by_role("button", name="下一页", exact=True).click()
        expect(codes).to_have_count(100, timeout=45000)
        expect(codes.first).to_have_text(f"B0{offset:08d}", timeout=45000)
        assert last_request(calls, "table")["offset"] == str(offset)
        visible.extend(codes.all_text_contents())
    rows = download(page, calls, result, "all-5003", offset=400)
    params = last_request(calls, "export")
    assert params["sort"] == "amount" and params["desc"] == "false"
    assert len(rows) == n and visible == [r["ASIN"] for r in rows[:500]]
    for offset in (0, 5000):
        with ThreadPoolExecutor(max_workers=1) as executor:
            reply = executor.submit(http.get, "/api/bi/table",
                                    params={**params, "offset": offset, "limit": 5000}).result(timeout=45)
        assert reply.status_code == 200
        data = reply.json()
        assert data["total"] == n and len(data["rows"]) == min(5000, n - offset)
        assert data["currency"] == "USD" and data["quality"] == "complete"
        for i, item in enumerate(data["rows"], offset):
            row = rows[i]
            assert row["ASIN"] == item["asin"] == f"B0{i:08d}"
            assert row["标题"] == item["item_name"] == title
            assert Decimal(row["销售额（USD）"]) == Decimal(str(item["amount"])) == Decimal(i) / 100
            assert row["Buybox"] == ["", "0.0", "0.95"][i % 3]
            assert item["buy_box"] == [None, 0, .95][i % 3]
            assert ("buy_box_percentage" in row["缺失字段"]) == (i % 3 == 0)
            assert row["日期完整性"] == "complete" and row["未完整日期"] == ""
            assert Decimal(row["FBA可售"]) == item["afn_fulfillable_quantity"] == i
            assert row["库存日期"] == item["point_day"] == D
    assert not errors, errors
    observe({**result, "reload_source": "api", "visible": 500, "pages": [5000, 3], "checked": n})


def test_sorted_scope_after_authorization_change(http, rev, monkeypatch, observe):
    """032 同 ASIN 双网页授权换绑、切店铺站点和 API 的排序与 CSV 隔离，旧授权重放必须拒绝"""
    from app.services.data_gateway import member, performance, routing
    from test_metrics import bi, seed

    seed(monkeypatch)
    evidence = {}

    def check(label, expected, **params):
        for desc in (True, False):
            opts = {"sort": "buy_box", "desc": desc, **params}
            table = bi(http, "table", **opts)
            exported = bi(http, "export", **opts)
            rows = expected if desc else list(reversed(expected))
            assert table["total"] == len(rows) == len(exported)
            assert [(r["asin"], r["store"], r["amount"]) for r in table["rows"]] == rows
            assert [(r["ASIN"], r["店铺"], float(r["销售额（USD）"])) for r in exported] == rows
            assert all(float(r["Buybox"]) == item["buy_box"] for r, item in zip(exported, table["rows"]))
            evidence[label + ("-desc" if desc else "-asc")] = rows

    api = [(B, "模拟甲", 79.75), (A, "模拟甲", 120.25)]
    check("api", api, source="api", scope_id=warehouse.scope_id())
    old = rev
    for i in (1, 2):
        if i == 2:
            rev = member.connect_browser(routing.LX, "test-fixture-two", actor="qa", cap=None,
                                         on_demand=False, previous=old)
            assert rev != old
        shop, side = "网页-US", "网页-JP"
        amounts = [(A, shop, 100 * i + 1), (B, shop, 100 * i + 2), (A, side, 100 * i + 3)]
        rates = [.9, .2, .01] if i == 1 else [.3, .9, .01]
        performance.save(rev, "USD", D, D, [
            {"day": D, "asin": asin, "shop": store, "country": store[-2:], "amount": amount,
             "sessions_total": 10, "buy_box_percentage": rate}
            for (asin, store, amount), rate in zip(amounts, rates)
        ])
        opts = {"source": "web", "revision": rev}
        first, second, third = amounts
        expected = amounts if i == 1 else [second, first, third]
        check(f"web{i}", expected, **opts)
        check(f"web{i}-search", [first, third], q=A, **opts)
        sid = next(s["sid"] for s in performance.status(rev)["stores"] if s["country"] == "US")
        check(f"web{i}-us", expected[:2], sids=str(sid), **opts)
    for endpoint in ("table", "export"):
        result = http.get("/api/bi/" + endpoint, params={"start": D, "end": D, "source": "web",
                                                         "revision": old, "sort": "buy_box", "desc": False})
        assert result.status_code == 409 and A not in result.text and B not in result.text
        evidence["old-" + endpoint] = result.status_code
    check("back", api, source="api", scope_id=warehouse.scope_id())
    observe(evidence)
