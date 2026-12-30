"""真实新工作单输入器。请求由本地 harness 接收，不调用智能体。"""
import pytest

import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


def submit_shortcut(page, key):
    page.js("""document.querySelector('.bx-composer textarea').dispatchEvent(
        new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true,%s:true}))""" % key)


@pytest.mark.parametrize("width", [1440, 374, 320])
def test_discuss_first(page, width):
    page.goto("/bots", width, theme="zhumo-light", height=790)
    page.wait("document.querySelector('.bmg-leader')?.innerText.includes('全局')")
    assert page.js("""document.querySelector('.bmc-mode-chat').getAttribute('aria-pressed')==='true'
        && !document.querySelector('.bmg-direct') && document.querySelector('.bmg-chat').disabled""")
    page.capture("composer-empty-" + str(width), ".bx-composer")
    if width < 500:
        assert page.js("""document.querySelector('.bmc-search-off').offsetHeight > 0
            && document.querySelector('.bmg-public input').offsetHeight===0""")
    d.enter(page, ".bx-composer textarea", "可行吗")
    page.click(".bmc-mode-work")
    page.wait("document.querySelector('.bmg-direct')?.disabled")
    page.click(".bmg-options-trigger")
    page.click(".bmc-auto button")
    page.wait("document.querySelector('.bmc-auto button').getAttribute('aria-checked')==='true'")
    page.click(".bmc-mode-chat")
    page.wait("document.querySelector('.bmg-business')")
    assert page.js("""!document.querySelector('.bmc-auto,.bmc-approve,.bmg-direct')
        && document.querySelector('.bx-composer textarea').value==='可行吗'
        && !window.__mission && !window.__managerBody""")
    page.js("window.__holdManagerReply=true")
    submit_shortcut(page, "metaKey")
    page.wait("window.__managerBody?.goal==='可行吗'")
    assert page.js("""!window.__mission && window.__managerBody.business===false
        && window.__managerBody.leader==='' && !('auto_start' in window.__managerBody)
        && !('confirm_prompts' in window.__managerBody)""")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [1366, 390, 320])
def test_work_options_isolated(page, width):
    page.goto("/bots", width, theme="ivy-light", height=790)
    page.wait("document.querySelector('.bmg-leader')?.innerText.includes('全局')")
    d.enter(page, ".bmg-leader button", "codex")
    d.enter(page, ".bmg-public input", "sample query")
    d.enter(page, ".bx-composer textarea", "请拆成两项并检查交付物")
    page.click(".bmg-options-trigger")
    page.click(".bmg-business button")
    page.click(".bmc-mode-work")
    page.wait("document.querySelector('.bmc-auto')")
    assert page.js("""!document.querySelector('.bmg-business,.bmg-chat,.bmg-leader,.bmg-public')
        && document.querySelector('.bmc-auto button').getAttribute('aria-checked')==='false'""")
    page.click(".bmc-auto button")
    page.click(".bmc-mode-chat")
    page.wait("document.querySelector('.bmg-business button')?.getAttribute('aria-checked')==='false'")
    page.click(".bmc-mode-work")
    page.wait("document.querySelector('.bmc-auto button')?.getAttribute('aria-checked')==='false'")
    page.click(".bmc-approve button")
    assert page.js("!window.__mission && !window.__managerBody")
    page.capture("composer-work-" + str(width), ".bx-composer")
    submit_shortcut(page, "ctrlKey")
    page.wait("window.__mission?.goal==='请拆成两项并检查交付物'")
    assert page.js("""!window.__managerBody && window.__mission.auto_start===false && window.__mission.confirm_prompts
        && ['business','leader','executor','public_query','public_research'].every(k=>!(k in window.__mission))""")
    assert not page.errors, page.errors


def test_reference_does_not_overwrite_unsent_goal(page):
    page.goto("/bots", 390, theme="zhumo-light", height=810)
    goal = "document.querySelector('.bx-composer textarea')?.value"
    page.wait("document.querySelector('.bmg-leader')?.innerText.includes('全局')")
    d.enter(page, ".bx-composer textarea", "手写内容只留在原稿")
    page.click(".bmg-options-trigger")
    page.click(".bmg-business button")
    page.click('.bst-row[data-id="m0000000001"]')
    page.click('.bst-panel[data-id="m0000000001"] .bst-open')
    page.wait("location.pathname==='/bots/m0000000001' && !document.querySelector('.bx-composer')")
    page.js("history.back()")
    page.wait(goal + "==='手写内容只留在原稿'")
    page.wait("document.querySelector('.bmg-business button')?.getAttribute('aria-checked')==='false'")
    page.click('.bst-row[data-id="m0000000001"]')
    page.wait("document.querySelector('.bst-branch')?.disabled===false")
    page.click(".bst-branch")
    page.wait("document.querySelector('.bmc-accept')")
    assert page.js(goal + "==='手写内容只留在原稿' && !document.querySelector('.bmc-source')")
    page.click(".bmc-accept")
    page.wait("document.querySelector('.bmc-source')")
    d.enter(page, ".bx-composer textarea", "只讨论引用资料")
    page.click(".bmc-restore")
    page.wait(goal + "==='手写内容只留在原稿' && !document.querySelector('.bmc-source')")
    page.click(".bmc-restore")
    page.wait(goal + "==='只讨论引用资料' && document.querySelector('.bmc-source')")
    assert page.js("!window.__mission && !window.__managerBody")
    page.js("window.__holdManagerReply=true")
    page.click(".bmg-chat")
    page.wait("window.__managerBody?.goal==='只讨论引用资料' && document.querySelector('.bmc-drafts a')")
    assert page.js("""window.__managerBody.business===false && window.__managerBody.attachments.length===1
        && window.__managerBody.attachments[0].kind==='doc'
        && window.__managerBody.attachments[0].text.startsWith('【外部内容·开始】')
        && window.__managerBody.attachments[0].text.endsWith('【外部内容·结束】')
        && !JSON.stringify(window.__managerBody).includes('手写内容只留在原稿')""")
    assert page.js(goal + "==='手写内容只留在原稿'")
    assert page.js("""[sessionStorage,localStorage].every(s=>!JSON.stringify(s).includes('手写内容只留在原稿'))""")
    assert not page.errors, page.errors
