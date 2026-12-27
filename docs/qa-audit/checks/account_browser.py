"""真实登录与两窗口切号。使用合成 SSE、延迟任务列表和临时用户，保留真实历史请求。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect
from history_browser import local_server, sse


async def run(ctx, origin, password, kind, width, logout_first=False):
    request = ctx.request
    history = origin + "/api/" + kind + "/history"
    headers = {"origin": origin}
    email = f"sample{width}{kind}@example.invalid"
    other = secrets.token_urlsafe()
    # 登录页先于管理员建立会话打开。另一个窗口直接换号，保持两个旧文档在线，
    # 避免夹具先登出导致后台轮询收到 401 而提前导航，绕过要测试的换号通知。
    login = await ctx.new_page()
    async with login.expect_response(origin + "/api/auth/me") as empty:
        await login.goto(origin + "/login")
    assert (await empty.value).status == 401
    if logout_first:
        # 不代发登录请求。用真实表单设置 Cookie，刷新后再从同一浏览器核对角色。
        await login.locator("#login-user").fill("admin")
        await login.locator("#login-pass").fill(password)
        async with login.expect_response(lambda r: r.url == origin + "/api/auth/me" and r.ok) as first:
            async with login.expect_response(origin + "/api/auth/login") as authenticated:
                await login.locator("#login-pass").press("Enter")
        assert (await authenticated.value).ok and (await (await first.value).json())["role"] == "admin"
        async with login.expect_response(origin + "/api/auth/me") as refreshed:
            await login.goto(origin + "/" + kind)
        assert (await (await refreshed.value).json())["role"] == "admin"
    else:
        assert (await request.post(origin + "/api/auth/login", headers=headers,
                                   data={"username": "admin", "password": password})).ok
    assert (await request.post(origin + "/api/auth/register", headers=headers,
                               data={"email": email, "password": other})).ok
    users = await (await request.get(origin + "/api/auth/admin/users")).json()
    uid = next(user["id"] for user in users if user["email"] == email)
    assert (await request.post(f"{origin}/api/auth/admin/users/{uid}/status", headers=headers,
                               data={"status": "active"})).ok
    async def bound_headers():
        return {**headers, "X-Ops-Context": (await request.get(origin + "/api/auth/me")).headers["x-ops-context"]}

    title = f"desk lamp {width}"
    row = {"id": f"report-{width}", "ts": 1700000000000, "mode": "keyword", "query": title,
           "marketplace": "US", "report": "# " + title}
    assert (await request.post(history, headers=await bound_headers(), data=row)).ok
    delayed = asyncio.Event()
    release = asyncio.Event()
    attempted = asyncio.Event()
    transport = asyncio.Event()
    terminal = []

    def finished(req):
        if req.url.endswith(("/api/playbook/generate", "/api/market/research")):
            terminal.append("cancelled" if req.failure else "delivered")
            transport.set()

    ctx.on("requestfinished", finished)
    ctx.on("requestfailed", finished)

    async def route(r):
        url = r.request.url
        if not url.startswith(origin + "/"):
            return await r.abort()
        if urlsplit(url).path == "/api/data-sources/configured":
            return await r.fulfill(json={"sources": [{"id": "sellersprite", "name": "卖家精灵"}]})
        if url.endswith(("/api/playbook/generate", "/api/market/research")):
            delayed.set()
            await asyncio.wait_for(release.wait(), 60)
            return await r.fulfill(content_type="text/event-stream", body=sse("late reply"))
        if url == history and r.request.method == "POST":
            attempted.set()
        await r.continue_()

    await ctx.route("**/*", route)
    await ctx.route_web_socket("**/*", lambda ws: ws.close())
    await ctx.add_init_script("""
      localStorage.setItem("ivyea-tour:" + location.pathname, "1")
      localStorage.setItem("ivyea-ops-data-source", "sellersprite")
    """)
    draft = await ctx.new_page()
    late = await ctx.new_page()
    for page in [draft, late]:
        await page.goto(origin + "/" + kind)
        await page.locator(".rh-inline .rh-row").filter(has_text=title).wait_for()
    await draft.locator(".rh-inline .rh-row").filter(has_text=title).click()
    await draft.get_by_role("button", name="编辑正文").click()
    await draft.get_by_label("报告正文").fill("unconfirmed draft")
    await late.locator(".mkx-q input").fill("late reply")
    if kind == "playbook":
        await late.locator(".mkx-num input").first.fill("35")
    await late.get_by_role("button", name="生成打法" if kind == "playbook" else "生成报告", exact=True).click()
    await asyncio.wait_for(delayed.wait(), 30)
    await login.bring_to_front()
    closed = []

    async def expect_closed(page):
        changed = page.get_by_text("登录状态已变化", exact=False)
        if logout_first:
            # 退出期间的轮询可能先收到 401 并跳回登录页。必须确实卸载旧视图，
            # 只在本人已主动退出且已验证 401 的场景接纳这一终态。
            field = page.locator("#login-user")
            await expect(changed.or_(field)).to_be_visible()
            if await field.is_visible():
                assert urlsplit(page.url).path == "/login"
                await expect(field).to_have_value("")
                await expect(page.locator("#login-pass")).to_have_value("")
                closed.append("signed-out")
            else:
                await expect(changed).to_be_visible()
                closed.append("changed")
        else:
            await expect(changed).to_be_visible()
            closed.append("changed")
        await expect(page.get_by_label("报告正文")).to_have_count(0)
        await expect(page.locator(".rh-row")).to_have_count(0)
        await expect(page.locator(".mkx-q")).to_have_count(0)
        await expect(page.get_by_text("unconfirmed draft")).to_have_count(0)

    if logout_first:
        if width < 500:
            await login.get_by_role("button", name="打开侧边栏").click()
        await login.locator(".sb-acct").click()
        async with login.expect_response(origin + "/api/auth/logout") as logged_out:
            await login.get_by_role("button", name="退出登录", exact=True).click()
        assert (await logged_out.value).ok
        assert (await request.get(origin + "/api/auth/me")).status == 401
        for page in [draft, late]:
            await expect_closed(page)
    await login.locator("#login-user").fill(email)
    await login.locator("#login-pass").fill(other)
    async with login.expect_response("**/api/auth/login") as logged:
        await login.locator("#login-pass").press("Enter")
    assert (await logged.value).ok
    try:
        for page in [draft, late]:
            await expect_closed(page)
    finally:
        release.set()
    await asyncio.wait_for(transport.wait(), 30)
    assert len(terminal) == 1
    await late.bring_to_front()
    await late.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))")
    assert not attempted.is_set()
    for page in [draft, late]:
        await expect_closed(page)
    assert await (await request.get(history, headers=await bound_headers())).json() == []
    if logout_first and urlsplit(late.url).path == "/login":
        await late.goto(origin + "/" + kind)
    await late.reload()
    await late.locator(".mkx-q input").wait_for()
    await expect(late.locator(".rh-row")).to_have_count(0)
    assert (await request.post(origin + "/api/auth/login", headers=headers,
                               data={"username": "admin", "password": password})).ok
    reports = await (await request.get(history, headers=await bound_headers())).json()
    assert [r["report"] for r in reports if r["id"] == row["id"]] == [row["report"]]
    return {"closed": closed, "logout_first": logout_first, "sse": terminal[0], "width": width, "kind": kind, "late_post": 0, "new_user_rows": 0,
            "draft_visible": False, "original_unchanged": True, "status": "PASS"}


async def main(out):
    out.mkdir(exist_ok=False)
    expect.set_options(timeout=30000)
    with local_server() as (root, origin, password):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome", headless=True,
                args=["--disable-background-networking", "--disable-gpu", "--disable-dev-shm-usage",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"})
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    for kind in ("market", "playbook"):
                        ctx = await browser.new_context(viewport={"width": width, "height": height},
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                        ctx.set_default_timeout(45000)
                        try:
                            result = await run(ctx, origin, password, kind, width, "--logout-first" in sys.argv[2:])
                            print(result, flush=True)
                            (out / f"{kind}-{width}.json").write_text(json.dumps(result), encoding="utf-8")
                        finally:
                            await ctx.close()
            finally:
                await browser.close()


if __name__ == "__main__":
    if not __debug__:
        sys.exit("请启用断言")
    asyncio.run(main(Path(sys.argv[1])))
