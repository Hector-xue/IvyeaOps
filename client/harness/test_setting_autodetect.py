"""自动探测失败后保留页面、清晰报错，不凭缺失回执填入配置。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_invalid_suggestions_keep_settings_available(page, width):
    page.goto("/hub-settings%23ops-paths", width, "&qaDetect=1")
    page.click(".hs-autodetect-btn")
    page.wait("document.querySelector('.hs-autodetect-err') || !document.querySelector('.hs-autodetect-btn')")
    assert page.js("document.querySelector('.hs-autodetect-err')?.innerText.includes('未返回有效路径')")
    page.js("window.__qaDetect={suggestions: {}}")
    page.click(".hs-autodetect-btn")
    page.wait("document.querySelector('.hs-autodetect-modal')?.innerText.includes('没有可建议的项')")
    page.click(".hs-autodetect-modal-hd button")
    page.js("window.__qaDetect={suggestions: {brain_root: '/qa/brain'}}")
    page.click(".hs-autodetect-btn")
    page.wait("document.querySelector('.hs-autodetect-val')?.innerText==='/qa/brain'")
    page.click(".hs-autodetect-item input")
    page.wait("document.querySelector('.hs-autodetect-modal-ft .hs-save-btn').disabled")
    page.click(".hs-autodetect-modal-hd button")
    assert not page.errors
