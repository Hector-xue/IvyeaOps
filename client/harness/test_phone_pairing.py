"""原生提醒管理。所有凭据均为隔离样例。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [374, 1280])
def test_phone_pair_and_revoke(page,width):
    page.goto("/devices",width,"&ga=codex",theme="zhumo-light",height=796)
    page.wait("document.querySelector('.ivp-open')", 55)
    page.click('.ivp-open')
    page.wait("document.querySelector('.ivp-device')")
    assert page.js("document.querySelector('.ivp-panel').innerText.includes('不能直接用于手机')")
    page.click('.ivp-panel .ivc-btn.primary:enabled')
    page.wait("document.querySelector('.ivp-key output')?.textContent==='TEST ABCD 2345'")
    assert page.js("!location.href.includes('TEST')&&!JSON.stringify(localStorage).includes('TESTABCD2345')")
    page.capture("phone-pair-"+str(width), ".ivc-sheet")
    page.click('.ivp-panel button.ivc-btn:enabled')
    page.wait("!document.querySelector('.ivp-key') && document.querySelector('.ivp')?.innerText.includes('已取消配对')")
    page.click('.ivp-device button')
    page.capture("phone-revoke-"+str(width), ".ivc-sheet")
    page.click('.ivp-device .primary')
    page.wait("!document.querySelector('.ivp-device') && document.querySelector('.ivp')?.innerText.includes('已撤销')")
    page.click('.ivp-nav button:first-child')
    page.wait("document.querySelector('.ivc-pair')")
    assert not page.errors,page.errors


def test_member_cannot_pair(page):
    page.goto("/devices",320,"&as=user&pair=1&alerts=1",theme="zhumo-light",height=640)
    page.wait("document.querySelector('.ivc-pair')")
    assert not page.js("!!document.querySelector('.ivp-nav,.ivp-open,.ivp')")
    assert not page.errors,page.errors


def test_switch_pair_method_preserves_code_only_until_close(page):
    page.goto("/devices", 360, "&ga=codex", theme="zhumo-light", height=696)
    page.wait("document.querySelector('.ivp-open')", 55)
    page.click(".ivp-open")
    page.click(".ivp-panel .ivc-btn.primary:enabled")
    page.wait("document.querySelector('.ivp-key output')?.innerText.includes('TEST')")
    page.click(".ivp-nav button:first-child")
    page.wait("document.querySelector('.ivc-pair')")
    assert not page.js("!!document.querySelector('.ivp-key output')")
    page.click(".ivp-nav button:last-child")
    page.wait("document.querySelector('.ivp-key output')?.innerText.includes('TEST')")
    assert page.js("!dispatchEvent(new Event('ivyea:back',{cancelable:true}))")
    page.wait("!document.querySelector('.ivc-sheet')")
    page.click(".ivp-open")
    page.wait("document.querySelector('.ivp-panel')?.innerText.includes('重新生成')")
    assert not page.js("!!document.querySelector('.ivp-key output') || JSON.stringify(localStorage).includes('TESTABCD')")
    assert not page.errors, page.errors


def test_webview_uses_app_instructions(page):
    page.goto("/devices", 320, "&ga=codex", theme="zhumo-light", height=600)
    page.wait("document.querySelector('.ivp-open')",55)
    page.js("Object.defineProperty(navigator,'userAgent',{configurable:true,value:'Mozilla/5.0 (Linux; Android 15; test; wv) AppleWebKit/537.36'})")
    page.click(".ivc-page > header .ivc-btn")
    page.wait("document.querySelector('.ivc-install')?.innerText.includes('Android 工作区')")
    assert not page.js("document.querySelector('.ivc-install').innerText.includes('安装应用')")
    assert page.js("document.querySelector('dialog').scrollWidth <= innerWidth+1")
    assert not page.errors, page.errors
