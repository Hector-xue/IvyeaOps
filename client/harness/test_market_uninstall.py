"""卸载失败前后均不自动重发，只有用户再次操作才提交。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_market_uninstall_feedback_and_manual_retry(page, width):
    page.goto("/capabilities", width, "&tab=community&qaUninstall=1")
    target = ".mk-card .mk-card-actions button:last-child"
    elem = "document.querySelector('" + target + "')"
    page.wait(elem + "?.textContent.trim()==='卸载'")
    page.js(f"({elem}).click()")
    page.wait("window.__attempts===1")
    page.wait("window.__attempts===1 && !!document.querySelector('.mk-err') || " +
              "window.__attempts===1 && " + elem + ".disabled", timeout=3)
    page.wait("document.querySelector('.mk-err')?.innerText.includes('回收站不可用')")
    assert page.js("document.querySelector('.mk-card').innerText.includes('已安装')")
    assert page.js("window.__attempts===1 && !" + elem + ".disabled")
    page.js("window.__allowRemove=true")
    page.click(target)
    page.wait(elem + "?.textContent.trim()==='安装'")
    assert page.js("window.__attempts===2 && !document.querySelector('.mk-err')")
    assert not page.errors
