"""报告草稿的浏览器隔离，真实临时服务、登录和持久库。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

from playwright.async_api import async_playwright, expect

from history_browser import local_server


async def check(ctx, origin, password, kind, width, out):
    request = ctx.request
    url = origin + f"/api/{kind}/history"
    assert (await request.post(origin + "/api/auth/login", headers={"Origin": origin},
                               data={"username": "admin", "password": password})).ok
    token = (await request.get(origin + "/api/auth/me")).headers["x-ops-context"]
    headers = {"Origin": origin, "X-Ops-Context": token}
    row = {"id": "test" + str(width), "ts": 1700000000000, "mode": "keyword", "query": f"sheet {width}",
           "marketplace": "US", "report": "fixture"}
    assert (await request.post(url, data=row, headers=headers)).ok
    await ctx.add_init_script("""
        for (const name of ["localStorage", "sessionStorage"]) {
          Object.defineProperty(window, name, {get: () => {throw new DOMException("denied", "SecurityError")}})
        }
    """)
    await ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    await ctx.route_web_socket("**/*", lambda ws: ws.close())
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(e.name))
    await page.goto(origin + "/" + kind)
    await page.locator(".rh-inline .rh-row").filter(has_text=row["query"]).click()
    await page.get_by_role("button", name="编辑正文").click()
    draft = page.get_by_label("报告正文")
    text = "跨页未确认草稿🙂\n" * 1500
    await draft.fill(text)
    await expect(page.get_by_text("草稿仅留在本窗口", exact=False)).to_be_visible()
    await draft.scroll_into_view_if_needed()
    dims = await draft.evaluate("""e => [innerWidth, document.documentElement.scrollWidth,
        e.clientWidth, e.clientHeight, e.scrollHeight]""")
    assert dims[0] == width and dims[1] <= width + 1 and 0 < dims[2] <= width and 0 < dims[3] < dims[4]
    await page.screenshot(path=out / f"{kind}-{width}.png")
    dialogs = []

    async def cancel(dialog):
        dialogs.append(dialog.type)
        await dialog.dismiss()

    page.on("dialog", cancel)
    await page.get_by_role("button", name="取消", exact=True).click()
    assert dialogs == ["confirm"]
    assert await draft.input_value() == text
    if width < 500:
        await page.get_by_role("button", name="打开侧边栏").click()
    await page.locator(".sb-acct").click()
    await page.get_by_role("button", name="退出登录", exact=True).click()
    assert dialogs == ["confirm", "confirm"]
    assert await draft.input_value() == text
    await page.keyboard.press("Escape")
    async with page.expect_event("dialog", predicate=lambda d: d.type == "beforeunload", timeout=5000):
        await page.evaluate("() => { setTimeout(() => location.reload(), 0) }")
    assert dialogs[-1] == "beforeunload"
    assert await draft.input_value() == text
    # 丢失网络时故意模拟从休眠中恢复。无法核验不得显示或丢掉旧稿。
    await ctx.set_offline(True)
    await page.evaluate("""() => {
        window.dispatchEvent(new PageTransitionEvent("pagehide", {persisted:true}))
        window.dispatchEvent(new PageTransitionEvent("pageshow", {persisted:true}))
    }""")
    await expect(page.get_by_text("暂时无法核对登录状态", exact=False)).to_be_visible()
    await expect(draft).to_be_hidden()
    await ctx.set_offline(False)
    await page.evaluate("() => window.dispatchEvent(new Event('online'))")
    await expect(draft).to_be_visible()
    assert await draft.input_value() == text
    # 使用真实浏览器自己发一个旧式无上下文头的写请求。
    assert await page.evaluate("""async row => (await fetch('/api/' + location.pathname.slice(1) + '/history',
        {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(row)})).status""",
        {**row, "id": "late"}) == 409
    reports = await (await request.get(url, headers=headers)).json()
    assert [r["report"] for r in reports if r["id"] == row["id"]] == ["fixture"]
    assert not any(r["id"] == "late" for r in reports)
    # 同一账号重新登录，无 storage 事件且不广播，模拟休眠窗口迟到。
    assert (await request.post(origin + "/api/auth/login", headers={"Origin": origin},
                               data={"username": "admin", "password": password})).ok
    await page.evaluate("() => window.dispatchEvent(new Event('pageshow'))")
    await expect(page.get_by_text("登录状态已变化", exact=False)).to_be_visible()
    await expect(draft).to_have_count(0)
    assert not errors, errors
    return {"kind": kind, "width": width, "layout": dims, "dialogs": dialogs,
            "storage": "denied", "hidden_until_verified": True, "draft_lines": 1500,
            "unsigned_browser_status": 409, "stale_view_removed": True, "status": "PASS"}


async def main(out):
    out.mkdir(exist_ok=False)
    expect.set_options(timeout=12000)
    with local_server() as (root, origin, password):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                "--disable-gpu", "--disable-dev-shm-usage", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"})
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    for kind in ("market", "playbook"):
                        ctx = await browser.new_context(viewport={"width": width, "height": height},
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                        ctx.set_default_timeout(15000)
                        try:
                            result = await check(ctx, origin, password, kind, width, out)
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
