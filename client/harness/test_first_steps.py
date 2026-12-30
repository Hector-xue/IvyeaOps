"""New installation, returning user and owner-scoped image recovery in the real shell."""
import pytest
import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


@pytest.mark.parametrize("width", [1440, 390, 320])
def test_first_steps(page, width):
    page.goto("/console", width, "&wn=fresh", theme="zhumo-light", height=800)
    page.wait("document.querySelector('.start-guide')", 35)
    page.capture("start-"+str(width), ".start-guide")
    page.click(".start-foot .primary")
    page.click(".start-queries button")
    page.wait("document.querySelector('.start-hit')")
    page.capture("try-"+str(width), ".start-guide")
    page.click(".start-foot .primary")
    page.wait("document.querySelector('.start-content h2')?.innerText.includes('接下来')")
    page.capture("next-"+str(width), ".start-guide")
    page.click(".start-content button:nth-of-type(2)")
    page.wait("document.querySelector('.imgsrc-link')")
    assert page.js("localStorage.getItem('ivyea-tour:/console')") == "1"
    page.capture("bots-"+str(width), ".bmc-head")
    page.click(".imgsrc-link")
    page.wait("document.querySelector('.imgsrc-record')")
    page.capture("history-"+str(width), ".imgsrc-history")
    page.click(".imgsrc-record")
    page.wait("document.querySelector('.imgsrc-result')?.naturalWidth===1")
    page.click(".imgsrc-history .imgsrc-row:last-child button")
    page.wait("document.querySelector('.imgsrc-thumb')")
    page.click(".app-dialog-close-inline")
    page.click(".sb-acct")
    page.js("""[...document.querySelectorAll(".sb-menu-item")].find(b=>b.textContent.includes("新手引导")).click()""")
    page.wait("document.querySelector('.start-guide')")
    page.click(".start-card")
    page.wait("document.querySelector('#password input')", 20)
    page.capture("security-"+str(width), "#password")
    assert not page.errors


def test_selection_retry(page):
    page.goto("/tools", 390, "&selectionFail=1", theme="zhumo-light", height=800)
    page.wait("document.querySelector('#selection')?.innerText.includes('abc12def')", 35)
    page.js("""const u=new URL(location.href); u.searchParams.delete('selectionFail'); history.replaceState(history.state, "", u.href)""")
    page.js("""[...document.querySelectorAll("#selection button")].find(b=>b.textContent.includes("重新加载")).click()""")
    page.wait("document.querySelector('#selection .sel-find input')")
    assert "abc12def" not in page.js("document.querySelector('#selection').innerText")
    assert not page.errors
