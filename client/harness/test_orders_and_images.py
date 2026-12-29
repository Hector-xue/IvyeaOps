"""真实组件 + 隔离验证台。复用数字员工测试的本机 Chrome 会话。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_order_rules(page, width):
    page.goto("/bots?tab=sources", width)
    page.wait("location.pathname==='/automation' && document.querySelectorAll('.bw-order-menu button').length===5")
    assert not page.js("document.querySelector('.bw-order > details').open")
    assert not page.js("document.querySelector('.bw-order').innerText.includes('GitHub')")
    page.click(".bw-order-editor .dsx-btn")
    page.wait("document.querySelector('.bw-order-sample')?.innerText.includes('14 天')")
    page.capture("rules-" + str(width), ".bw-order")
    page.click(".bw-order-menu button:nth-child(2)")
    page.wait("document.querySelector('.bw-order-editor input')?.value==='30'")
    assert not page.js("document.querySelector('.bw-order-sample')!==null")
    page.click(".bw-order-editor .dsx-btn:last-child")
    page.wait("document.querySelector('.bw-order-editor .bxe-src')")
    page.click(".bw-order-connect .dsx-btn")
    page.click(".bxe-add .bw-order-extra summary")
    page.capture("assignment-" + str(width), ".bxe-add")
    page.click(".bw-order > details summary")
    page.wait("document.querySelector('.bw-order').innerText.includes('GitHub')")
    assert not page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_image_settings(page, width):
    page.goto("/hub-settings", width)
    page.click("#image .hsf-hd")
    page.wait("document.querySelector('.imgsrc-box')?.innerText.includes('已就绪')")
    page.capture("image-options-" + str(width), "#image")
    page.click(".imgsrc-options button:last-child")
    page.wait("document.querySelector('#image input')?.value==='https://img.example.com/v1'")
    page.click(".imgsrc-options button:first-child")
    page.wait("!document.querySelector('#image input')")
    assert not page.errors


@pytest.mark.parametrize(("route","width"), [("/bots?tab=work",390),("/console",1440),("/console",320)])
def test_image_panel(page, route, width):
    page.goto(route, width, height=600 if width==320 else 850)
    if route.startswith("/bots"):
        page.click(".bx-composer .dsx-btn")
    else:
        page.click('button[aria-label="AI 作图"]')
    page.wait("document.querySelector('.imgsrc-note')?.innerText.includes('Codex')")
    page.js("""(()=>{const el=document.querySelector('.imgsrc-studio textarea');
        Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,'白底保温杯，杯身有绿色叶子图案');
        el.dispatchEvent(new Event('input',{bubbles:true}))})()""")
    page.wait("document.querySelector('.imgsrc-studio > button:enabled')")
    page.capture("draw-" + str(width), ".imgsrc-studio")
    page.click(".imgsrc-studio > button")
    page.wait("document.querySelector('.imgsrc-result')?.naturalWidth===1")
    page.wait("""(()=>{const box=document.querySelector('.imgsrc-studio .imgsrc-row:last-child')?.getBoundingClientRect();
        return box && box.y>0 && box.bottom<=innerHeight})()""")
    page.click(".imgsrc-studio .imgsrc-row:last-child button")
    page.wait("document.querySelector('.imgsrc-thumb')")
    assert not page.errors


def test_slow_empty_preview_and_signed_out(page):
    page.goto("/automation?tab=rules", 390, "&slowOps=1", theme="zhumo-light")
    page.click(".bw-order-menu button:nth-child(4)")
    page.click(".bw-order-editor .dsx-btn")
    page.wait("document.querySelector('.bw-order-sample')?.innerText.includes('命中 0 项')")
    assert not page.js("document.querySelector('.bw-order-editor .bxe-src')!==null")
    assert not page.errors
    page.goto("/console", 390, "&slowOps=1&noimage=1")
    page.click('button[aria-label="AI 作图"]')
    page.wait("document.querySelector('.imgsrc-note')?.innerText.includes('请重新登录')")
    assert page.js("document.querySelector('.imgsrc-studio > button').disabled")
    assert not page.errors
