"""A 401 from an old sidebar poll must not navigate the previous document into a new account."""
import asyncio
import json
import os
from pathlib import Path
import sys

from playwright.async_api import async_playwright, expect
from history_browser import local_server


async def main(out):
    out.mkdir(exist_ok=False)
    with local_server() as (root, origin, password):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome", headless=True,
                args=["--disable-background-networking", "--disable-gpu", "--disable-dev-shm-usage",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"})
            try:
                ctx = await browser.new_context(viewport={"width": 1440, "height": 900}, service_workers="block")
                assert (await ctx.request.post(origin + "/api/auth/login", headers={"origin": origin},
                        data={"username": "admin", "password": password})).ok
                denied = asyncio.Event()

                async def poll(route):
                    if not denied.is_set():
                        denied.set()
                        await route.fulfill(status=401, json={"detail": "expired"})
                    else:
                        await route.continue_()

                page = await ctx.new_page()
                await page.route(origin + "/api/ivyea-agent/chat/live-sessions", poll)
                await page.goto(origin + "/playbook")
                await asyncio.wait_for(denied.wait(), 20)
                # A newly authenticated cookie can be valid even when this earlier request failed.
                assert (await ctx.request.get(origin + "/api/auth/me")).ok
                await expect(page.get_by_text("登录状态已变化", exact=False)).to_be_visible(timeout=10000)
                await expect(page.locator(".mkx-q")).to_have_count(0)
                assert page.url == origin + "/playbook"
                await page.get_by_role("button", name="重新载入").click()
                await expect(page.locator(".mkx-q input")).to_be_visible(timeout=30000)
                result = {"old_poll": 401, "current_session": 200, "old_page_closed": True,
                          "user_reload": True, "status": "PASS"}
                (out / "result.json").write_text(json.dumps(result) + "\n")
                print(result)
            finally:
                await browser.close()


if __name__ == "__main__":
    if not __debug__:
        sys.exit("assertions required")
    asyncio.run(main(Path(sys.argv[1])))
