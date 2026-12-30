"""在真实的任务卡抽屉中验证差异审阅，使用 harness 自带的价格带样本。"""
import pytest

import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


def open_card(page):
    target = "[...document.querySelectorAll('.bx-tile')].find(el => el.textContent.includes('写价格带函数'))"
    page.wait(target)
    page.js(target + ".click()")
    page.wait("document.querySelector('.bgr .bx-dl.add')")


def open_review(page, width):
    page.goto("/bots/m0000000004", width, theme="zhumo-light", height=810)
    board = "[...document.querySelectorAll('.dsx-tab')].find(el => el.textContent.includes('白板'))"
    page.wait(board, 30)
    page.js(board + ".click()")
    open_card(page)
    page.click(".bgr-expand")
    page.wait("document.querySelector('.bgr-expanded')")


@pytest.mark.parametrize("width", [1440, 390, 320])
def test_review_workspace(page, width):
    open_review(page, width)
    d.enter(page, ".bgr-filter input", "readme")
    page.wait("document.querySelectorAll('.bgr-files button').length === 1 && document.querySelector('.bgr-focus').textContent.includes('README.md')")
    page.click(".bgr-focus input")
    page.click(".bgr-unread")
    page.wait("!document.querySelector('.bgr-code')")
    d.enter(page, ".bgr-filter input", "")
    page.wait("document.querySelector('.bgr-focus')?.textContent.includes('src/price.ts')")
    page.click(".bgr-unread")
    page.click(".bx-dl.del .bx-dl-cm")
    d.enter(page, ".bx-dl-draft textarea", "保留旧版价格带规则")
    page.click(".bx-dl-draft .primary")
    page.wait("document.querySelector('.bx-dl.del .bx-dl-comment')?.innerText.includes('旧版第 2 行')")
    page.click(".bx-dl.add .bx-dl-cm")
    d.enter(page, ".bx-dl-draft input", "3")
    d.enter(page, ".bx-dl-draft textarea", "区分缺失值和异常输入")
    page.click(".bx-dl-draft .primary")
    page.wait("document.querySelector('.bx-dl.add .bx-dl-comment')?.innerText.includes('新版第 2–3 行')")
    page.capture("bot-review-" + str(width), ".bgr-expanded")
    page.js("window.__reviewConflict = true")
    page.click(".bx-git-acts .primary")
    page.wait("document.querySelector('.bgr-failed')")
    assert page.js("document.querySelectorAll('.bx-dl-comment').length") == 2
    page.click(".bx-drawer-hd .cc-rail-close")
    page.wait("!document.querySelector('.bx-drawer')")
    open_card(page)
    page.wait("document.querySelectorAll('.bx-dl-comment').length === 2")
    page.js("window.__reviewConflict = false")
    page.click(".bx-git-acts .primary")
    page.wait("!document.querySelector('.bgr-queue')")
    sent = page.js("window.__reviewBody")
    assert sent["expected_commit"] == "a1b2c3d4e5"
    old, new = sent["comments"]
    assert old["side"] == "old" and old["line"] == 2 and old["text"] == "保留旧版价格带规则"
    assert new["side"] == "new" and new["start_line"] == 2 and new["line"] == 3
    assert "excerpt" not in new
    assert not page.errors, page.errors


def test_review_handoff(page):
    open_review(page, 1366)
    page.click(".bx-dl.add .bx-dl-cm")
    d.enter(page, ".bx-dl-draft textarea", "请核对价格边界")
    page.click(".bx-dl-draft .primary")
    page.wait("document.querySelector('.bgr-queue')")
    page.js("[...document.querySelectorAll('.bx-git-acts button')].find(b=>b.textContent.includes('带入总管草稿')).click()")
    page.wait("location.pathname === '/bots' && document.querySelector('.bx-composer textarea')?.value.includes('审阅意见')")
    assert page.js("!window.__reviewBody && !location.href.includes('price.ts') && !location.href.includes('a1b2c3d4e5')")
    assert not page.errors, page.errors


def test_sidebar_history(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.__longBotHistory = true")
    page.goto("/bots/m0000000004", 1440)
    page.wait("document.querySelectorAll('.bxs-mission').length === 30 && document.querySelector('.bxs-more')", 30)
    page.click(".bxs-more")
    page.wait("document.querySelectorAll('.bxs-mission').length >= 40")
    d.enter(page, ".bxs-search input", "DEMO-REPO m0000000004")
    page.wait("document.querySelectorAll('.bxs-mission').length === 1")
    d.enter(page, ".bxs-search input", "显卡 00000035")
    page.wait("document.querySelectorAll('.bxs-mission').length === 2")
    assert page.js("document.querySelector('.bxs-mission.active')?.getAttribute('href')") == "/bots/m0000000004"
    assert page.js("document.querySelector('.bxs-mission:not(.active) .bxs-prog').textContent") == "0/2"
    page.capture("bot-sidebar-history", ".bxs-search")
    assert not page.errors, page.errors
