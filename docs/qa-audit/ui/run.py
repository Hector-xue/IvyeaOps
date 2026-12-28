"""Offline browser checks for the real IvyeaOps React tree and harness fixtures."""

import argparse
import base64
import struct
from collections import Counter
import json
from pathlib import Path
import sys
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from journeys import CHECKS, run_journeys
from routes import ADS, CASES, FEE, PROMO, ROUTES, check_inventory
from session import browser, goto, open_page

HERE = Path(__file__).resolve().parent
GEOMETRY = (HERE / "geometry.js").read_text(encoding="utf-8")
DESKTOP = [(1440, 900), (1366, 768), (1920, 1080), (2560, 1440)]
TOUCH = [(390, 844), (375, 812), (360, 800), (430, 932), (844, 390), (768, 1024), (1024, 768)]
SHOTS = {
    ADS: "ads",
    FEE: "fee",
    PROMO: "promo",
    "/console": "console",
    "/bots?tab=employees": "employee",
    "/market": "market",
    "/bi": "bi",
    "/warehouse?tab=health": "health",
    "/login?as=anon": "login",
}
DARK = [
    ADS,
    "/console",
    "/bots?tab=employees",
    "/brain",
    "/bi",
    "/warehouse",
    "/market",
    "/listing",
    "/image-translate",
    "/dashboard",
    "/store",
    "/automation",
    "/hub-settings",
]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def capture(page, client, path):
    # After a CDP resize Playwright retains the initial size in page.viewport_size.
    # Match the artifact to the measured viewport, including landscape and tablet.
    width, height = page.evaluate("[innerWidth, innerHeight]")
    data = client.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
    png = base64.b64decode(data["data"])
    if struct.unpack(">II", png[16:24]) != (width, height):
        raise AssertionError(f"Screenshot size does not match {width}×{height}")
    path.write_bytes(png)


def expected_cases():
    routes = {**ROUTES, **CASES}
    result = {f"UI-R{i:03}": path for i, path in enumerate(routes, 1)}
    result.update({f"UI-D{i:03}": path for i, path in enumerate(DARK, 1)})
    for i, (path, action, _) in enumerate(CHECKS, 1):
        for width in (390, 1440):
            result[f"UI-J{i:02}-{width}"] = path + "#" + action.__name__
    return result


def check_cases(records, required):
    ids = [r["id"] for r in records]
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(required):
        raise AssertionError("Missing, extra or duplicate UI test IDs")
    if any(row["status"] != "PASS" for row in records):
        raise AssertionError("Required UI test failed or incomplete")


class Audit:
    def __init__(self, out, quick):
        self.out, self.quick = out, quick
        (out / "shots").mkdir(parents=True, exist_ok=True)
        self.results = []
        self.probes = (out / "metrics.jsonl").open("w", encoding="utf-8")

    def register(self, uid, path, expected, actual, status, evidence="metrics.jsonl"):
        entry = {
            "id": uid,
            "entry": path,
            "expected": expected,
            "actual": actual,
            "status": status,
            "evidence": "ui/" + evidence,
            "dependency": "Playwright · Chrome · React + harness 离线数据",
        }
        self.results.append(entry)
        save(self.out / "cases.json", self.results)
        print(uid, path, status, actual, flush=True)

    def probe(self, engine, origin, uid, path, destination, marker, theme):
        checks = []
        page = self.page
        client = self.client
        client.send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": 390,
                "height": 844,
                "mobile": True,
                "deviceScaleFactor": 1,
                "screenWidth": 390,
                "screenHeight": 844,
            },
        )
        client.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
        errors = []

        def on_error(error):
            errors.append(str(error)[:100])

        page.on("pageerror", on_error)
        started = monotonic()
        evidence = "metrics.jsonl"
        expected = f"{theme} 进入 {destination}，内容含「{marker}」，视口与主题正确、无页面级横溢和未捕获异常"
        try:
            goto(page, origin, path, theme)
            page.wait_for_function(
                """([target, marker]) => location.pathname === target &&
              (document.querySelector('.content') || document.body).innerText.includes(marker)""",
                arg=[urlsplit(destination).path, marker],
            )
            if path == "/agents":
                page.wait_for_function("""() => window.__qaAgentsReads?.includes('/api/agents/user/onboarding-status')
                    && window.__qaAgentsReads?.includes('/api/agents/projects')
                    && window.__qaAgentsReads?.includes('/api/agents/providers/overview')
                    && document.body.innerText.includes('离线样例，未安装')
                    && document.body.innerText.includes('还没有文件夹')""")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(430)
            target, actual = urlsplit(destination), urlsplit(page.url)
            for k, v in parse_qs(target.query).items():
                if parse_qs(actual.query).get(k) != v:
                    errors.append("落地参数不符 " + k)
            for w, h in TOUCH[:1] + DESKTOP[:1] if self.quick else TOUCH + DESKTOP:
                if (w, h) != TOUCH[0]:
                    client.send(
                        "Emulation.setDeviceMetricsOverride",
                        {
                            "width": w,
                            "height": h,
                            "mobile": w <= 1024,
                            "deviceScaleFactor": 1,
                            "screenWidth": w,
                            "screenHeight": h,
                        },
                    )
                    client.send("Emulation.setTouchEmulationEnabled", {"enabled": w <= 1024})
                    page.evaluate(
                        "new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))"
                    )
                    page.wait_for_timeout(85)
                m = page.evaluate(GEOMETRY)
                checks.append(m)
                if (
                    m["pageOverflow"] > 1
                    or m["width"] != w
                    or m["height"] != h
                    or m["theme"] != theme
                    or m["crash"]
                    or not m["bodyLength"]
                ):
                    errors.append(f"{w}×{h} 视口、主题、正文或边界不符")
                if path in SHOTS and w in (390, 1440):
                    capture(page, client, self.out / "shots" / f"{SHOTS[path]}-{w}-{theme}.png")
                if errors and evidence == "metrics.jsonl":
                    evidence = f"shots/{uid}.png"
                    capture(page, client, self.out / evidence)
        except Exception as exc:
            errors.append(str(exc).splitlines()[0][:120])
            evidence = f"shots/{uid}.png"
            try:
                capture(page, client, self.out / evidence)
            except Exception as failure:
                errors.append(str(failure).splitlines()[0][:120])
                evidence = "metrics.jsonl"
        finally:
            actual = urlsplit(page.url)
            page.remove_listener("pageerror", on_error)
        elapsed = round(monotonic() - started, 2)
        record = {
            "id": uid,
            "url": path,
            "destination": actual.path,
            "theme": theme,
            "seconds": elapsed,
            "errors": errors,
            "samples": checks,
        }
        self.probes.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.probes.flush()
        msg = f"{actual.path} · {len(checks)} 视口 · {elapsed}s"
        if errors:
            msg += " · " + ", ".join(errors[:2])
        self.register(uid, path, expected, msg, "FAIL" if errors else "PASS", evidence)

    def start(self, engine, origin):
        self.page = open_page(engine, origin)
        self.page.add_init_script("localStorage.clear();sessionStorage.clear()")
        self.page.add_init_script(path=str(HERE / "agent-fixture.js"))
        self.client = self.page.context.new_cdp_session(self.page)

    def run(self, bundle):
        check_inventory()
        required = json.loads((HERE / "required.json").read_text(encoding="utf-8"))
        if required != expected_cases():
            raise AssertionError("UI entry points changed. Review the expected journeys and update required.json.")
        with browser(bundle) as (engine, origin):
            print("Chrome", engine.version, flush=True)
            self.start(engine, origin)
            routes = {**ROUTES, **CASES}
            for i, (path, (destination, marker)) in enumerate(routes.items(), 1):
                self.probe(engine, origin, f"UI-R{i:03}", path, destination, marker, "zhumo-light")
            for i, path in enumerate(DARK, 1):
                self.probe(engine, origin, f"UI-D{i:03}", path, *routes[path], "quiet-dark")
            self.page.close()
            run_journeys(self, engine, origin)
        self.probes.close()
        print(Counter(x["status"] for x in self.results))
        check_cases(self.results, required)
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="Only 390×844 and 1440×900")
    args = parser.parse_args()
    sys.exit(Audit(args.output, args.quick).run(args.bundle))
