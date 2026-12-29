"""AT-B02。仓库根运行 python docs/qa-audit/checks/listing_browser.py 新目录。"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import traceback

from playwright.async_api import async_playwright, expect
from history_browser import local_server

ASIN = "B0QA000001"
PROJECTS = "/api/listing/projects"


def persisted(root):
    db = root / "db/listing.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT id, asin, marketplace, scrape_data FROM listing_projects").fetchall()
    return {pid: (asin, site, json.loads(data or "{}").get("manual", {}).get("product_name")) for
            pid, asin, site, data in rows}


async def run(ctx, root, origin, out, record):
    width, site = record["width"], record["site"]
    sent = []

    async def dispatch(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return await route.abort()
        if req.url == origin + PROJECTS and req.method == "POST":
            sent.append(req.post_data_json)
        await route.continue_()

    await ctx.route("**/*", dispatch)
    await ctx.route_web_socket("**/*", lambda ws: ws.close())
    await ctx.add_init_script('localStorage.setItem("ivyea-tour:/listing", "1")')
    page = await ctx.new_page()

    async def check_photo(name, element):
        await element.scroll_into_view_if_needed()
        layout = await element.evaluate("""el => {
            const b = el.getBoundingClientRect()
            return [innerWidth, document.documentElement.scrollWidth, b.left, b.right, b.width, b.height]
        }""")
        record[name] = [round(x, 1) for x in layout]
        w, doc, left, right, cw, ch = layout
        await page.screenshot(path=out / f"listing-{width}-{name}.png", animations="disabled")
        assert w == width and doc <= w + 1 and -1 <= left < right <= w + 1 and min(cw, ch) > 0

    async with page.expect_response(origin + PROJECTS) as loaded:
        await page.goto(origin + "/listing")
    assert (await loaded.value).ok
    before = persisted(root)
    record["before"] = len(before)
    field = page.get_by_label("新项目 ASIN")
    create = page.locator(".lst-rail-create .lst-btn")
    hint = page.locator("#listing-asin-hint")
    await expect(create).to_be_disabled()
    for bad in (" ", "!", "abc", "A1234567890", "A123 56789", "ß12345678", "B0QA00000!"):
        await field.fill(bad)
        await expect(create).to_be_disabled()
        await expect(hint).to_have_text("ASIN 需为 10 位英文字母或数字")
        await field.press("Enter")
    await check_photo("invalid", hint)
    assert sent == [] and persisted(root) == before
    record["invalid_posts"] = len(sent)
    await field.fill("  b0qa000001  ")
    await expect(hint).to_have_count(0)
    await expect(create).to_be_enabled()
    await page.locator(".lst-rail-create .xsel-wrap").click()
    await page.locator(".xsel-option:visible, .xsel-sheet-cell:visible").filter(has_text=site).click()
    async with page.expect_response(lambda r: r.url == origin + PROJECTS and r.request.method == "POST") as result:
        if width > 500:
            await field.press("Enter")
        else:
            await create.tap()
    response = await result.value
    created = await response.json()
    assert response.ok and created["asin"] == ASIN and sent == [{"asin": ASIN, "marketplace": site}]
    pid = created["id"]
    card = page.locator(".lst-project-card.active")
    await expect(card).to_contain_text(site)
    await expect(card).to_contain_text(ASIN)
    assert persisted(root) == {**before, pid: (ASIN, site, None)}
    name = "灯具样本 " + site
    product = page.get_by_role("textbox", name="产品名称", exact=True)
    async with page.expect_response(origin + PROJECTS + "/" + pid + "/product-info") as saving:
        await product.fill(name)
    assert (await saving.value).ok
    await expect(page.locator(".lst-save-badge")).to_have_text("已自动保存")
    detail = await ctx.request.get(origin + PROJECTS + "/" + pid)
    data = await detail.json()
    assert detail.ok and data["asin"] == ASIN and data["marketplace"] == site
    assert json.loads(data["scrape_data"])["manual"]["product_name"] == name
    await page.reload()
    await expect(card).to_contain_text(site)
    await expect(product).to_have_value(name)
    await check_photo("saved", card)
    if before:
        # 两个站点使用同一个 ASIN，各自读取手填资料。
        for code in ("DE", site):
            await page.locator(".lst-project-card").filter(has_text=code).click()
            await expect(product).to_have_value("灯具样本 " + code)
    after = persisted(root)
    assert after == {**before, pid: (ASIN, site, name)} and len(sent) == 1
    record.update(after=len(after), rows=sorted(after.values()))


async def main(out):
    out.mkdir(parents=True, exist_ok=False)
    expect.set_options(timeout=25000)
    results = []
    with local_server() as (root, origin, password):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                channel="chrome", headless=True, env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"},
                args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                      "--disable-gpu", "--disable-dev-shm-usage"],
            )
            try:
                for width, height, site in [(1440, 900, "DE"), (390, 844, "CA")]:
                    ctx = await browser.new_context(
                        viewport={"width": width, "height": height}, service_workers="block",
                        locale="zh-CN", is_mobile=width < 500, has_touch=width < 500,
                    )
                    ctx.set_default_timeout(45000)
                    record = {"width": width, "height": height, "site": site, "browser": browser.version, "status": "FAIL"}
                    try:
                        auth = await ctx.request.post(origin + "/api/auth/login", headers={"origin": origin},
                                                      data={"username": "admin", "password": password})
                        assert auth.ok and (await auth.json())["role"] == "admin"
                        await run(ctx, root, origin, out, record)
                        record["status"] = "PASS"
                    except Exception as exc:
                        record["error"] = type(exc).__name__
                        traceback.print_exc()
                        for page in ctx.pages:
                            if page.url == origin + "/listing":
                                await page.screenshot(path=out / f"listing-{width}-error.png")
                    finally:
                        results.append(record)
                        print(record, flush=True)
                        (out / "listing.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n",
                                                           encoding="utf-8")
                        await ctx.close()
            finally:
                await browser.close()
    assert len(results) == 2 and all(r["status"] == "PASS" for r in results)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("请启用断言")
    asyncio.run(main(Path(sys.argv[1]).resolve()))
