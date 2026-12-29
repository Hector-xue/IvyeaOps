"""真实打包页面、登录会话、回环 API、独立 SQLite。仅模拟可用来源、生成流和传输故障。

从仓库根运行 python docs/qa-audit/checks/history_browser.py 新目录。
"""
from __future__ import annotations

import asyncio
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from urllib.parse import urlsplit

import httpx
from playwright.async_api import async_playwright, expect

TS = 1700000000000
TITLES = ["desk lamp", "book shelf"]
REPORT = "# 合成报告 · "


@contextmanager
def local_server():
    # 与 live.py 共用拒绝外联和启动外部进程的 worker。测试不接收已有服务地址。
    dist = Path("client/dist").resolve(strict=True)
    assert "验证台" not in (dist / "index.html").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="history-ui-") as td, socket.socket() as sock:
        root = Path(td)
        (root / "client").mkdir()
        (root / "client/dist").symlink_to(dist)
        sock.bind(("127.0.0.1", 0))
        sock.listen(32)
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        password = secrets.token_urlsafe()
        env = {
            "HOME": td, "TMPDIR": td, "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin",
            "PYTHONUTF8": "1", "PYTHONPATH": str(Path("server").resolve(strict=True)),
            "IVYEA_OPS_ROOT": td, "IVYEA_OPS_DATA_DIR": td + "/db", "ADMIN_PASSWORD": password,
            "IVYEA_OPS_SECRET": secrets.token_urlsafe(), "IVYEA_OPS_ALLOWED_ORIGINS": origin,
            "IVYEA_AGENT_AUTO_START": "0", "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1", "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_HOME": td + "/agent", "HERMES_HOME": td + "/hermes",
        }
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve().with_name("live.py")), "worker", str(sock.fileno())],
            cwd=td, env=env, pass_fds=(sock.fileno(),),
        )
        sock.close()
        try:
            with httpx.Client(base_url=origin, trust_env=False, timeout=180) as client:
                assert client.get("/api/health").json()["service"] == "IvyeaOps"
                assert client.get("/api/auth/me").status_code == 401
            yield root, origin, password
        finally:
            proc.terminate()
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def sse(query):
    events = [
        {"type": "phase", "phase": "synthesizing"},
        {"type": "token", "text": REPORT, "provider": "local-test"},
        {"type": "token", "text": query, "provider": "local-test"},
        {"type": "done", "provider": "local-test", "elapsed_s": 1.25, "data_source": "sellersprite"},
    ]
    return "".join("data: " + json.dumps(e) + "\n\n" for e in events)


async def exercise(ctx, root, origin, out, record):
    kind = record["kind"]
    name = f"{kind}-{record['width']}"
    history = f"/api/{kind}/history"
    bound = (await ctx.request.get(origin + "/api/auth/me")).headers["x-ops-context"]
    headers = {"origin": origin, "X-Ops-Context": bound}
    generate = "/api/playbook/generate" if kind == "playbook" else "/api/market/research"
    table = kind + "_history"
    db = root / "db" / (table + ".sqlite3")
    sent = []
    barrier = asyncio.Event()
    release = asyncio.Event()
    delayed_job = False
    jobs_ready = asyncio.Event()
    jobs_release = asyncio.Event()
    delete_release = asyncio.Event()
    delete_ready = asyncio.Event()
    delayed_delete = False
    lost = "lost receipt"
    failed = "failed write"
    checks = record["checks"]
    responses = record["responses"]

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
        if url.netloc != urlsplit(origin).netloc or url.scheme != "http":
            return await route.abort()
        if url.path == "/api/data-sources/configured":
            return await route.fulfill(json={"sources": [{"id": "sellersprite", "name": "卖家精灵"}]})
        if delayed_job and url.path == "/api/insight/jobs" and ("group=" + kind) in url.query:
            jobs_ready.set()
            await asyncio.wait_for(jobs_release.wait(), timeout=60)
            return await route.fulfill(json=[
                {"id": status, "title": "slow-" + status, "params": {}, "created_at": "2023-11-10", "status": status}
                for status in ("running", "done")
            ])
        if url.path == "/api/insight/jobs/done" and request.method == "DELETE":
            return await route.fulfill(status=503, json={"detail": "test"})
        if delayed_delete and url.path.startswith(history + "/") and request.method == "DELETE":
            result = await route.fetch()
            delete_ready.set()
            await asyncio.wait_for(delete_release.wait(), timeout=60)
            return await route.fulfill(response=result)
        if url.path == generate:
            return await route.fulfill(content_type="text/event-stream", body=sse(request.post_data_json["query"]))
        if url.path != history or request.method != "POST":
            return await route.continue_()
        body = request.post_data_json
        sent.append(body)
        title = body["query"]
        if len(sent) <= 2:
            if len(sent) == 2:
                barrier.set()
            await asyncio.wait_for(release.wait(), timeout=45)
        first = sum(x["query"] == title for x in sent) == 1
        if title in (failed, "legacy B") and first:
            responses.append([title, 503])
            return await route.fulfill(status=503, json={"detail": "隔离测试写入失败"})
        response = await route.fetch(max_redirects=0)
        receipt = await response.json()
        responses.append([title, response.status, receipt.get("id"), receipt.get("status")])
        if title == lost and first and response.ok:
            # 服务端确已提交，再切断给页面的回执。重试必须使用同一个请求键。
            return await route.abort("connectionreset")
        await route.fulfill(response=response)

    async def verify(label, reports):
        response = await ctx.request.get(origin + history, headers=headers)
        assert response.ok
        rows = await response.json()
        assert len(rows) == len(reports) and {r["query"]: r["report"] for r in rows} == reports, label
        assert len({r["id"] for r in rows}) == len(rows)
        assert all(r["ts"] == TS for r in rows)
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            raw = conn.execute(f"SELECT id,query,report,ts FROM {table}").fetchall()
        assert sorted(raw) == sorted((r["id"], r["query"], r["report"], r["ts"]) for r in rows)
        checks.append([label, len(rows)])
        return {r["query"]: r for r in rows}

    async def photo(page, label, element):
        await element.scroll_into_view_if_needed()
        dims = await element.evaluate("""e => {
            const r = e.getBoundingClientRect()
            return [innerWidth, document.documentElement.scrollWidth, r.left, r.right, r.width, r.height]
        }""")
        record["layout"][label] = [round(x, 1) for x in dims]
        await page.screenshot(path=out / f"{name}-{label}.png", animations="disabled")
        w, doc, left, right, width, height = dims
        assert w == record["width"] and doc <= w + 1 and left >= -1 and right <= w + 1 and min(width, height) > 0

    async def submit(page, title):
        await page.locator(".mkx-q input").fill(title)
        if kind == "playbook":
            await page.locator(".mkx-num input").first.fill("35")
        button = "生成打法" if kind == "playbook" else "生成报告"
        await page.get_by_role("button", name=button, exact=True).click()

    async def open_history(page, title):
        await page.locator(".rh-inline .rh-row").filter(has_text=title).click()
        await expect(page.locator(".market-report-body")).to_contain_text(REPORT[2:] + title)

    async def edit(page, text, status):
        await page.get_by_role("button", name="编辑正文").click()
        await page.get_by_label("报告正文").fill(text)
        async with page.expect_response(lambda r: r.url == origin + history and r.request.method == "POST") as result:
            await page.get_by_role("button", name="保存修改").click()
        response = await result.value
        assert response.status == status
        assert response.request.post_data_json["expected_version"]
        # The HTTP response precedes the UI's read-back or conflict state.
        draft = page.get_by_label("报告正文")
        if status == 200:
            await page.get_by_text("已保存到历史").wait_for()
            await expect(draft).to_have_count(0)
        else:
            assert status == 409
            await page.get_by_role("button", name="重试保存").wait_for()
            await expect(draft).to_have_value(text)

    await ctx.route("**/*", dispatch)
    await ctx.route_web_socket("**/*", lambda ws: ws.close())
    await ctx.add_init_script("""
        localStorage.setItem("ivyea-tour:" + location.pathname, "1")
        localStorage.setItem("ivyea-ops-data-source", "sellersprite")
    """)
    first, other = await ctx.new_page(), await ctx.new_page()
    pages = [first, other]
    for page in pages:
        async with page.expect_response(origin + history) as loaded:
            await page.goto(origin + "/" + kind)
        assert (await loaded.value).ok
        await page.locator(".mkx-q input").wait_for()
        await page.evaluate("ts => { Date.now = () => ts }", TS)
    await verify("empty", {})
    await asyncio.gather(*(submit(p, title) for p, title in zip(pages, TITLES)))
    await asyncio.wait_for(barrier.wait(), timeout=30)
    try:
        # 两窗口的请求都已进入传输层，但还没有到达服务。
        assert all(r["ts"] == TS for r in sent) and len(sent) == 2
        for p in pages:
            await expect(p.get_by_text("已保存到历史")).to_have_count(0)
            await expect(p.locator(".rh-row")).to_have_count(0)
        await verify("both-in-flight", {})
    finally:
        release.set()
    saved = first.get_by_text("已保存到历史")
    for p in pages:
        success = p.get_by_text("已保存到历史")
        await success.or_(p.get_by_role("button", name="重试保存")).wait_for()
        await expect(success).to_be_visible()
    expected = {title: REPORT + title for title in TITLES}
    rows = await verify("two-windows", expected)
    assert all(r[1] == 200 and r[2] == rows[r[0]]["id"] for r in responses)
    assert len({r["id"] for r in sent}) == 2 and all(r["id"] and r["id"] != str(TS) for r in sent)
    await photo(first, "saved", saved)
    for p in pages:
        await p.reload()
        await expect(p.locator(".rh-inline .rh-row")).to_have_count(2)
    await photo(first, "history", first.locator(".rh-inline"))
    for p in pages:
        await open_history(p, TITLES[0])
    assert len(sent) == 2, "打开已存报告产生额外写入"
    await photo(first, "detail", first.locator(".market-report-body"))
    updated = "编辑后唯一正文"
    await edit(first, updated, 200)
    expected[TITLES[0]] = updated
    await expect(first.locator(".market-report-body")).to_contain_text(updated)
    edited = await verify("edit", expected)
    assert edited[TITLES[0]]["id"] == rows[TITLES[0]]["id"]
    assert edited[TITLES[0]]["version"] != rows[TITLES[0]]["version"]
    await edit(other, "旧窗口不可覆盖新正文", 409)
    await verify("stale-edit-rejected", expected)
    await other.close()
    await first.reload()
    await first.locator(".rh-inline .rh-row").filter(has_text=TITLES[0]).click()
    await expect(first.locator(".market-report-body")).to_contain_text(updated)
    await first.get_by_label("收起报告").click()
    await first.evaluate("ts => { Date.now = () => ts }", TS)
    for title in (failed, lost):
        await submit(first, title)
        retry = first.get_by_role("button", name="重试保存")
        await retry.wait_for()
        await first.get_by_text("未确认保存").wait_for()
        await expect(saved).to_have_count(0)
        if title == failed:
            # Playwright 默认取消 confirm。收起不能无提示丢掉未确认报告。
            await first.get_by_label("收起报告").click()
            await expect(retry).to_be_visible()
            checks.append(["unconfirmed-preserved", 1])
        await expect(first.locator(".rh-row").filter(has_text=title)).to_have_count(0)
        if title == lost:
            expected[title] = REPORT + title
        await verify(title, expected)
        await photo(first, "retry" if title == failed else "lost", retry)
        await retry.click()
        await saved.wait_for()
        assert [r for r in sent if r["query"] == title] == [sent[-1]] * 2
        expected[title] = REPORT + title
        await verify("retry-" + title, expected)
        await first.get_by_label("收起报告").click()
    await first.reload()
    await expect(first.locator(".rh-inline .rh-row")).to_have_count(4)
    row = first.locator(".rh-inline .rh-row").filter(has_text=TITLES[0])
    if record["width"] > 500:
        await row.hover()
    async with first.expect_response(origin + history + "/" + rows[TITLES[0]]["id"]) as deletion:
        await row.locator(".rh-del").click()
    assert (await deletion.value).ok
    await expect(row).to_have_count(0)
    del expected[TITLES[0]]
    await verify("delete", expected)
    await first.reload()
    await expect(first.locator(".rh-inline .rh-row")).to_have_count(3)
    await expect(row).to_have_count(0)
    # 先删 A，回执返回前打开 B 并修改，草稿不能被清掉。
    delayed_delete = True
    await open_history(first, TITLES[1])
    await first.locator(".rh-btn").click()
    drawer = first.locator(".rh-drawer.open")
    row_a = drawer.locator(".rh-row.is-on").filter(has_text=TITLES[1])
    await expect(row_a).to_have_count(1)
    if record["width"] > 500:
        await row_a.hover()
    await row_a.locator(".rh-del").click()
    await asyncio.wait_for(delete_ready.wait(), timeout=20)
    await drawer.locator(".rh-row").filter(has_text=lost).click()
    await expect(first.locator(".market-report-body")).to_contain_text(lost)
    await first.get_by_role("button", name="编辑正文").click()
    await first.get_by_label("报告正文").fill("pending in B")
    delete_release.set()
    await expect(first.locator(".rh-row").filter(has_text=TITLES[1])).to_have_count(0)
    await expect(first.get_by_label("报告正文")).to_have_value("pending in B")
    del expected[TITLES[1]]
    await verify("delayed-delete-active", expected)
    choices = []

    async def keep(dialog):
        choices.append((dialog.type, dialog.message))
        await dialog.dismiss()

    async def discard(dialog):
        choices.append((dialog.type, dialog.message))
        await dialog.accept()

    cancel = first.get_by_role("button", name="取消", exact=True)
    first.once("dialog", keep)
    await cancel.click()
    await expect(first.get_by_label("报告正文")).to_have_value("pending in B")
    assert len(choices) == 1 and choices[0][0] == "confirm" and "未确认保存" in choices[0][1]
    first.once("dialog", discard)
    await cancel.click()
    await expect(first.get_by_label("报告正文")).to_have_count(0)
    assert choices == [choices[0], choices[0]]
    await expect(first.locator(".market-report-body")).to_contain_text(lost)
    await verify("explicit-discard-after-delayed-delete", expected)
    await first.get_by_label("收起报告").click()
    await first.locator(".rh-clear").click()
    await first.locator(".rh-clear.armed").click()
    await expect(first.locator(".rh-inline")).to_have_count(0)
    await verify("clear", {})
    # 首屏在途任务列表迟于用户当前报告，不得抢走视图。随后注入任务删除失败。
    delayed_job = True
    await first.reload()
    await asyncio.wait_for(jobs_ready.wait(), timeout=20)
    await first.evaluate("ts => { Date.now = () => ts }", TS)
    await submit(first, "active")
    await saved.wait_for()
    jobs_release.set()
    await expect(first.locator(".rh-row").filter(has_text="slow-running")).to_have_count(1)
    await expect(first.locator(".market-report-body")).to_contain_text("active")
    await verify("delayed-job", {"active": REPORT + "active"})
    await first.get_by_label("收起报告").click()
    done = first.locator(".rh-inline .rh-row").filter(has_text="slow-done")
    if record["width"] > 500:
        await done.hover()
    await done.locator(".rh-del").click()
    await first.get_by_text("部分报告任务删除未确认").wait_for()
    await expect(done).to_have_count(1)
    checks.append(["job-failure-visible", 1])
    async def clear_fixture():
        response = await ctx.request.get(origin + history, headers=headers)
        assert response.ok
        versions = ",".join(row["version"] for row in await response.json()) or "-"
        assert (await ctx.request.delete(origin + history, headers={**headers, "X-Ops-History": versions})).ok

    await clear_fixture()
    await verify("finished", {})

    if kind == "market":
        # 两份旧缓存共用时间戳 ID。首次只写成一份，再次确认时应重放并补全。
        delayed_job = False
        titles = ["legacy A", "legacy B"]
        # 两轮共用一个用户。上一轮已删除的请求不能复用成本轮新建。
        reports = {q: f"{REPORT}{q} ({name})" for q in titles}
        cache = json.dumps([{"id": str(TS), "ts": TS, "query": q, "mode": "keyword", "marketplace": "US",
                             "elapsedS": 1.25, "report": reports[q]} for q in titles])
        await first.evaluate("s => localStorage.setItem('ops-market-history', s)", cache)
        await first.reload()
        confirm = first.get_by_role("button", name="确认属于当前账号并导入")
        await expect(confirm).to_be_visible()
        await verify("legacy-no-auto-import", {})
        await confirm.click()
        await first.get_by_text("有记录未确认导入", exact=False).wait_for()
        get_cache = "localStorage.getItem('ops-market-history')"
        assert await first.evaluate(get_cache) == cache
        original = await verify("legacy-kept", {titles[0]: reports[titles[0]]})
        await confirm.click()
        await expect(confirm).to_have_count(0)
        assert await first.evaluate(get_cache) is None
        final = await verify("legacy-retry", reports)
        assert original[titles[0]] == final[titles[0]]
        assert all(r["id"] != str(TS) and r["elapsed_s"] == 1.25 for r in final.values())
        await first.reload()
        await expect(first.locator(".rh-inline .rh-row")).to_have_count(2)
        await clear_fixture()
        await verify("legacy-cleared", {})
        # 重新引入刚删的同一缓存，请求须被拒绝，原件须保留。
        await first.evaluate("s => localStorage.setItem('ops-market-history', s)", cache)
        await first.reload()
        await confirm.click()
        await first.get_by_text("有记录未确认导入", exact=False).wait_for()
        assert responses[-1][:2] == [titles[0], 409] and await first.evaluate(get_cache) == cache
        await verify("legacy-deleted-rejected", {})


async def main(out):
    out.mkdir(parents=True, exist_ok=False)
    expect.set_options(timeout=20000)
    records = []
    with local_server() as (root, origin, password), closing((out / "history.jsonl").open("x", encoding="utf-8")) as log:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                channel="chrome", headless=True,
                args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                      "--disable-gpu", "--disable-dev-shm-usage"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"},
            )
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    for kind in ("playbook", "market"):
                        ctx = await browser.new_context(
                            viewport={"width": width, "height": height}, locale="zh-CN",
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                        )
                        ctx.set_default_timeout(45000)
                        record = {"kind": kind, "width": width, "height": height, "browser": browser.version,
                                  "checks": [], "responses": [], "layout": {}, "status": "FAIL"}
                        try:
                            auth = await ctx.request.post(
                                origin + "/api/auth/login", headers={"origin": origin},
                                data={"username": "admin", "password": password},
                            )
                            assert auth.ok and (await auth.json())["role"] == "admin"
                            await exercise(ctx, root, origin, out, record)
                            record["status"] = "PASS"
                        except Exception as exc:
                            record["error"] = type(exc).__name__
                            record["lines"] = [frame.lineno for frame in traceback.extract_tb(exc.__traceback__)
                                               if frame.filename == __file__]
                            traceback.print_exc()
                            for n, page in enumerate(ctx.pages):
                                if not page.is_closed() and urlsplit(page.url).path == "/" + kind:
                                    await page.screenshot(path=out / f"{kind}-{width}-error{n}.png")
                        finally:
                            records.append(record)
                            print(json.dumps(record, ensure_ascii=False), file=log, flush=True)
                            print(kind, width, record["status"], record["checks"], flush=True)
                            await ctx.close()
            finally:
                await browser.close()
    assert len(records) == 4 and all(r["status"] == "PASS" for r in records)


if __name__ == "__main__":
    if sys.flags.optimize:
        sys.exit("请启用断言")
    asyncio.run(main(Path(sys.argv[1]).resolve()))
