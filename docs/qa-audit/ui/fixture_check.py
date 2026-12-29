"""Check the stock harness against the backend contracts without supplemental mock responses."""

import argparse
from datetime import date
from pathlib import Path
import re
import sys

from playwright.sync_api import expect

from routes import ADS
from run import check_cases, save
from session import browser, open_page, goto


def onboarding(page):
    page.wait_for_function(
        """() => /Git Configuration|还没有文件夹/.test(document.querySelector('#root')?.innerText)"""
    )
    data = page.evaluate(
        """async () => {
          const r = await fetch('/api/agents/user/onboarding-status');
          const body = await r.json();
          return {status:r.status,success:body.success===true,completed:body.hasCompletedOnboarding??null};
        }"""
    )
    wizard = page.get_by_role("heading", name="Git Configuration").is_visible()
    ok = data == {"status": 200, "success": True, "completed": True} and not wizard
    if ok:
        expect(page.get_by_text("还没有文件夹。", exact=False).first).to_be_visible()
    return ok, f"/onboarding-status {data}，出现 Git 引导={wizard}"


def periods(page):
    values, ok = [], True
    for days in [7, 14, 30, 1]:
        title = "昨天" if days == 1 else f"近 {days} 天"
        option = page.get_by_role("tab", name=title, exact=True)
        if days != 7:
            option.tap()
        expect(option).to_have_attribute("aria-selected", "true")
        scope = f"keywords_{days}d"
        page.wait_for_function("s => window.__lastAdvice?.scope===s", arg=scope)
        request = page.evaluate("window.__lastAdvice.scope")
        stamp = page.locator(".ads-proof-tools[data-fab-clear] > span").first
        expect(stamp).to_contain_text("至")
        start, end = re.findall(r"\d{4}-\d\d-\d\d", stamp.inner_text())
        count = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        values.append(f"{request} → {start} 至 {end}（{count} 天）")
        if count != days:
            ok = False
    return ok, "，".join(values)


CASES = {
    "UI-F01": ("/agents", onboarding, "原验证台默认引导已完成，返回 true，空项目可见"),
    "UI-F02": (ADS, periods, "原验证台请求和显示日期均覆盖所选自然日数（7、14、30、1）"),
}


def run(bundle, output):
    output.mkdir(parents=True, exist_ok=True)
    records = []
    with browser(bundle) as (engine, origin):
        for uid, (path, action, expected) in CASES.items():
            page = open_page(engine, origin)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)[:100]))
            try:
                goto(page, origin, path)
                valid, actual = action(page)
                if errors:
                    raise AssertionError(str(errors))
            except Exception as exc:
                valid, actual = False, str(exc)[:220]
            shot = f"{uid}.png"
            page.screenshot(path=str(output / shot))
            page.close()
            status = "PASS" if valid else "FAIL"
            print(uid, status, actual, flush=True)
            records.append(
                {
                    "id": uid,
                    "entry": path,
                    "expected": expected,
                    "actual": actual,
                    "status": status,
                    "evidence": "ui/diagnostics/" + shot,
                    "dependency": "原始 client/harness · Chrome · 390×844",
                }
            )
            save(output / "fixture-cases.json", records)
    check_cases(records, {"UI-F01", "UI-F02"})
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.exit(run(args.bundle, args.output))
