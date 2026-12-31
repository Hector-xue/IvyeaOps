"""在独立设置页和账户菜单弹窗验证页脚，不访问外站。"""

import base64
from pathlib import Path

import pytest
import test_digital_employee as harness

page = harness.page
capture_dir = harness.capture_dir


def test_official_account_asset():
    # Docker 仅复制 client，客户端中的图片应与 README 的公众号原图一致。
    client = Path(__file__).resolve().parents[1]
    name = "wechat-official-account-qr.jpg"
    assert (client / "src/pages/workbench/settings" / name).read_bytes() == (
        client.parent / "docs/assets" / name
    ).read_bytes()


@pytest.mark.parametrize("width,theme,dialog", [
    (1440, "ivy-light", True),
    (390, "zhumo-light", True),
    (320, "zhumo-light", True),
    (812, "ivy-light", True),
    (667, "ivy-light", True),
    (320, "ivy-light", False),
    (1280, "quiet-dark", False),
])
def test_settings_project_links(page, width, theme, dialog):
    height = {812: 375, 667: 320}.get(width, 790)
    case = str(width) + ("-dialog" if dialog else "-page")
    page.call("Emulation.setTouchEmulationEnabled", enabled=width < 800)
    page.goto("/console" if dialog else "/hub-settings", width, theme=theme, height=height)
    if dialog:
        if width <= 900:
            page.click('[aria-label="打开侧边栏"]')
            page.wait("document.querySelector('.sb').getBoundingClientRect().left >= -0.1")
        page.click(".sb-acct")
        page.wait("document.querySelector('.sb-menu-item')")
        page.js("""[...document.querySelectorAll('.sb-menu-item')]
            .find(button => button.textContent.includes('系统配置')).click()""")
        page.wait("document.querySelector('.hs-in-dialog .hs-project-links')")
    page.wait("document.querySelector('.hs-page > .hs-project-links:last-child')")
    page.capture("links-" + case, ".hs-project-links")
    assert page.js("""[...document.querySelectorAll('.hs-project-links a')].map(a =>
      [a.href, a.target, a.relList.contains('noreferrer') && a.relList.contains('noopener')])""") == [
        ["https://ivyea.com/ops/", "_blank", True],
        ["https://github.com/Hector-xue/IvyeaOps", "_blank", True],
    ]
    page.js("""window.footer = document.querySelector('.hs-project-links');
        window.qrButton = footer.querySelector('button');
        window.pos = qrButton.getBoundingClientRect().top""")
    assert page.js("""!footer.querySelector('img') && qrButton.getAttribute('aria-expanded') === 'false'
        && footer.clientHeight <= 46 && ![...document.querySelectorAll('.app-dialog-nav-item')]
            .some(item => item.textContent.includes('公众号'))""")
    assert page.js("""[...footer.querySelectorAll('a, button')].every(el => {
        const style = getComputedStyle(el);
        return parseFloat(style.fontSize) <= 13 && style.color === getComputedStyle(footer).color;
    })""")
    page.js("qrButton.focus(); qrButton.click()")
    page.wait("footer.querySelector('img')?.naturalWidth === 430")
    # capture() 会再次把页脚滚到顶端。直接拍摄点击后的可见区域，保留组件本身的定位。
    page.js("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
    shot = page.call("Page.captureScreenshot", format="png")
    (page.folder / f"qr-{case}.png").write_bytes(base64.b64decode(shot["data"]))
    box = page.js("""(() => {
        const qr = document.getElementById(qrButton.getAttribute('aria-controls'));
        const r = qr.getBoundingClientRect(), b = qrButton.getBoundingClientRect();
        const img = qr.querySelector('img');
        const host = qr.closest('.hs-in-dialog')?.getBoundingClientRect();
        return {top:r.top, bottom:r.bottom, left:r.left, right:r.right,
            minY:host?.top ?? 0, maxY:host?.bottom ?? innerHeight, buttonTop:b.top, buttonBottom:b.bottom,
            shift:b.top - pos, size:img.width, height:img.height, local:new URL(img.src).origin === location.origin,
            expanded:qrButton.getAttribute('aria-expanded')};
    })()""")
    assert box["top"] >= box["minY"] - 1 and box["bottom"] <= box["buttonTop"], box
    assert box["buttonBottom"] <= box["maxY"] + 1 and 0 <= box["left"] < box["right"] <= width, box
    assert box["local"] and box["expanded"] == "true"
    assert box["size"] == box["height"] and box["size"] >= 150, box
    if height >= 500:
        assert abs(box["shift"]) < 1, box
    page.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    page.wait("!document.querySelector('.hs-account-qr')")
    assert page.js("footer.isConnected && document.activeElement === qrButton")
    page.js("qrButton.click()")
    page.wait("footer.querySelector('img')")
    page.js("footer.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true}))")
    page.wait("!footer.querySelector('img')")
    page.js("qrButton.click()")
    page.wait("footer.querySelector('img')")
    page.js("footer.querySelector('img').dispatchEvent(new Event('error'))")
    page.wait("footer.querySelector('[role=alert]')")
    page.js("qrButton.click()")
    page.wait("!footer.querySelector('figure')")
    page.js("qrButton.click()")
    page.wait("footer.querySelector('img')?.naturalWidth === 430")
    assert not page.errors
