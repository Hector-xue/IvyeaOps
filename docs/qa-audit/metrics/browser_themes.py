"""Supplementary production BI smoke, using the existing isolated business samples."""

from pathlib import Path
import re

from playwright.sync_api import expect
import pytest

from browser_metrics import capture, page_and_requests  # noqa: F401
from test_metrics import A, B


def registered():
    source = Path("../client/src/lib/themes.ts").read_text(encoding="utf8")
    themes = re.findall(r'\{\s*id:\s*"([^"]+)"[^}]*mode:\s*"(light|dark)"', source)
    assert len(themes) == len({t for t, _ in themes}) == len(re.findall(r'\{\s*id:\s*"', source))
    assert len(themes) >= 25 and {mode for _, mode in themes} == {"light", "dark"}
    return themes


@pytest.mark.parametrize("width", [390, 1440])
def test_theme_sort(page_and_requests, width, observe):  # noqa: F811
    """033 所有注册主题下真实经营表头触摸或键盘排序可见，且按两种赢得率降序"""
    page, calls = page_and_requests
    results = []
    heading = page.locator(".bi-tbl th").filter(has_text="Buybox")
    keys = page.locator(".bi-tbl tbody .dsx-code .dsx-num")
    for theme, mode in registered():
        page.evaluate("theme => localStorage.setItem('ivyea-ops.theme', theme)", theme)
        page.goto("https://qa.invalid/bi?source=api&tab=detail")
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        expect(keys).to_have_text([A, B], timeout=15000)
        page.evaluate("document.fonts.ready")
        heading.evaluate("el => el.scrollIntoView({block:'center', inline:'center'})")
        if width == 390:
            heading.tap()
        else:
            heading.focus()
            page.keyboard.press("Enter")
        expect(heading).to_have_attribute("aria-sort", "descending")
        expect(keys).to_have_text([B, A], timeout=15000)
        _, args, code = next(r for r in reversed(calls) if r[0] == "/api/bi/table")
        assert (code, args["sort"], args["desc"]) == (200, ["buy_box"], ["true"])
        bounds = heading.evaluate("""async el => {
          await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
          const box=el.closest('.dsx-table-wrap'), edge=el.parentElement.cells[0].getBoundingClientRect().right,
            max=box.getBoundingClientRect().left+box.clientLeft+box.clientWidth,
            r=el.getBoundingClientRect(), y=r.top+r.height/2;
          return {page:document.documentElement.scrollWidth, edge,max,left:r.left,right:r.right,
            hit:[r.left+3, r.right-3].every(x=>el.contains(document.elementFromPoint(x,y)))};
        }""")
        results.append([theme, mode, bounds])
        observe(results)
        if theme in {"quiet-dark", "ivy-light"} or not bounds["hit"]:
            capture(page, f"sort-{width}-{theme}")
        assert bounds["page"] <= width + 1 and bounds["hit"], results[-1]
        assert bounds["edge"] - 1 <= bounds["left"] < bounds["right"] <= bounds["max"] + 1, results[-1]
