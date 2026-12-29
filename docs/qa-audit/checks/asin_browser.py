"""IR-09。用延迟的合成行情回包验证旧动作不会再发请求或回写新站点。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright, expect
from history_browser import local_server


async def check(browser, origin, password, width, action):
    ctx = await browser.new_context(viewport={"width": width, "height": 844},
        is_mobile=width < 500, has_touch=width < 500, service_workers="block")
    try:
        assert (await ctx.request.post(origin + "/api/auth/login", headers={"origin": origin},
                data={"username": "admin", "password": password})).ok
        started, release = asyncio.Event(), asyncio.Event()
        calls = []
        target = "/api/home/" + ("watch" if action == "follow" else "pulse")

        async def mock(route):
            req = route.request
            if not req.url.startswith(origin + "/"):
                return await route.abort()
            url = urlsplit(req.url)
            if url.path in ("/api/home/watch", "/api/home/pulse") and req.method == "POST":
                calls.append(url.path)
                if url.path == target:
                    started.set()
                    await asyncio.wait_for(release.wait(), 40)
                return await route.fulfill(json={"id": "demo"})
            if url.path == "/api/asin/B0DEMO0001":
                site = parse_qs(url.query)["marketplace"][0]
                calls.append(site)
                sites = ["US", "DE"] if action == "refresh" else ["DE", "JP"]
                return await route.fulfill(json={"asin": "B0DEMO0001", "marketplace": site,
                    "monitor": {"watch": [{"id": s, "marketplace": s, "kind": "own"} for s in sites],
                                "history": [], "changes": [], "latest": {
                                    "marketplace": site, "metrics": {"title": "QA " + site}}},
                    "store": {"inventory": [{"store": site, "fulfillable": 18 if site == "US" else 52}],
                              "profit": []}, "errors": {}, "audits": [], "listing": [], "analyses": []})
            await route.continue_()

        await ctx.route("**/*", mock)
        await ctx.route_web_socket("**/*", lambda ws: ws.close())
        await ctx.add_init_script("""
          localStorage.setItem("ivyea-tour:" + location.pathname, "1")
          const original = window.fetch
          window.fetch = async (...args) => {
            const response = await original(...args)
            if (response.url.endsWith('TARGET') && args[1]?.method === 'POST') {
              const read = response.json.bind(response)
              response.json = async () => { const obj = await read(); window.finished = true; return obj }
            }
            return response
          }
        """.replace("TARGET", target))
        page = await ctx.new_page()
        await page.goto(origin + "/asin/B0DEMO0001?marketplace=US&source=api")
        title = page.locator(".adx-title")
        await expect(title).to_have_text("QA US")
        await page.get_by_role("button", name="刷新行情" if action == "refresh" else "加为自有").click()
        await asyncio.wait_for(started.wait(), 10)
        await page.locator(".adx-other").get_by_role("button", name="DE").click()
        await expect(title).to_have_text("QA DE")
        release.set()
        await page.wait_for_function("window.finished === true")
        await page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        await expect(title).to_have_text("QA DE")
        await expect(page.locator(".adx-two").first).to_contain_text("52")
        print(width, action, calls, flush=True)
        assert calls == ["US", target, "DE"], calls
        return {"width": width, "action": action, "calls": calls, "inventory": 52}
    finally:
        await ctx.close()


async def main(out):
    out.mkdir(exist_ok=False)
    expect.set_options(timeout=20000)
    with local_server() as (root, origin, password):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome", headless=True,
                args=["--disable-background-networking", "--disable-gpu", "--disable-dev-shm-usage",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"})
            try:
                for width in (1440, 390):
                    for action in ("refresh", "follow"):
                        result = await check(browser, origin, password, width, action)
                        (out / f"{width}-{action}.json").write_text(json.dumps(result))
            finally:
                await browser.close()


if __name__ == "__main__":
    if not __debug__:
        sys.exit("请启用断言")
    asyncio.run(main(Path(sys.argv[1])))
