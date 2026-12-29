"""Only the real React controls and simulated gateway responses."""
import argparse
import json
from pathlib import Path
import sys

from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from session import browser, open_page  # noqa: E402

cli = argparse.ArgumentParser()
cli.add_argument("--bundle", type=Path, required=True)
cli.add_argument("--output", type=Path, required=True)
args = cli.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
with browser(args.bundle) as (engine, origin):
    for width, height in [(390, 844), (1440, 1000)]:
        page = open_page(engine, origin, width, height)
        page.goto(origin + "/?r=%2Fwarehouse%3Ftab%3Dconnect&t=zhumo-light&gw=paired")
        panel = page.locator(".gw-batch")
        panel.locator("summary").click()
        field = panel.locator("textarea")
        field.fill("bad")
        submit = panel.get_by_role("button", name="提交只读批次")
        expect(submit).to_be_disabled()
        field.fill("B0DEMO0001")
        submit.click()
        expect(panel.get_by_role("status")).to_contain_text("100 / 200")
        panel.scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
        page.screenshot(path=args.output / f"batch-{width}.png")
        panel.get_by_role("button", name="停止批次").click()
        expect(panel.get_by_role("status")).to_contain_text("已停止")
        commands = page.evaluate("window.__refreshCommands.filter(x=>x.scope==='paired_reverse')")
        assert [x["action"] for x in commands] == ["paired_batch", "stop"]
        assert commands[0]["items"] == ["B0DEMO0001"] and commands[0]["site"] == "US"
        # 已停止本轮仍可下载上次有效快照。下方只测试前端，数据来自模拟网关。
        field.fill("b0demo0001")
        with page.expect_download() as event:
            panel.get_by_role("button", name="下载已存 JSON").click()
        download = event.value
        assert download.suggested_filename == "sellersprite-US-reverse-1780000000.json"
        rows = json.loads(download.path().read_text(encoding="utf-8"))["rows"]
        assert rows == [{"keyword": "bag", "search_volume": 0}, {"keyword": "bags", "search_volume": None}]
        page.context.close()
        print("PASS warehouse paired controls", width)
