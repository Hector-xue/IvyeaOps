"""真实页面与合成状态。模型、文件和后端回执另由服务端专项验证。"""
import pytest

import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


@pytest.mark.parametrize("width", [1440, 390, 320])
def test_manager_conversation(page, width):
    if width < 500:
        page.call("Page.addScriptToEvaluateOnNewDocument", source=f"""
            localStorage.setItem("ivyea-agent-fab-pos", JSON.stringify({{x:{width-56}, y:44}}))
        """)
    page.goto("/bots", width, theme="zhumo-light" if width == 390 else "ivy-light")
    page.wait("document.querySelector('.bmg-chat')", 30)
    d.enter(page, ".bx-composer textarea", "帮我看看美国站上个月的广告花费有没有异常。")
    page.capture("manager-start-" + str(width), ".bx-composer")
    page.click(".bmg-options-trigger")
    page.wait("document.querySelector('.bmg-business')")
    page.click(".bmg-business button")
    page.capture("manager-options-" + str(width), ".bx-composer")
    page.js("window.__holdManagerReply = true")
    page.click(".bmg-chat")
    page.wait("document.querySelector('.bmg-thinking')")
    d.enter(page, ".bmg-chatbox textarea", "还要区分自然订单。")
    page.click(".bmg-send")
    page.wait("document.querySelector('.bmg-queue')?.innerText.includes('还要区分自然订单')")
    page.wait("document.querySelector('.bmg-send').disabled")
    page.capture("manager-queued-" + str(width), ".bmg-conversation")
    page.click(".bmg-queue button")
    page.wait("!document.querySelector('.bmg-queue') && document.querySelector('.bmg-chatbox textarea').value.includes('自然订单')")
    assert not page.js("!!document.querySelector('.bmg-confirm')")
    page.js("window.dispatchEvent(new Event('qa-manager-reply'))")
    page.wait("document.querySelector('.bmg-confirm')")
    assert "已授权读取本机经营汇总" in page.js("document.body.innerText")
    d.enter(page, ".bmg-chatbox textarea", "先排除最近 7 天，销售额为零的单列。")
    page.wait("document.querySelector('.bmg-confirm').disabled")
    page.click(".bmg-send")
    page.wait("document.querySelector('.bmg-confirm')?.innerText.includes('2')")
    page.capture("manager-chat-" + str(width), ".bmg-grid")
    if width < 500:
        page.capture("manager-plan-" + str(width), ".bmg-plan")
    page.click(".bmg-confirm")
    page.wait("document.querySelector('.bmg-running')")
    page.click(".bmg-running")
    page.wait("document.querySelector('.bx-drawer')")
    page.click(".bx-drawer .cc-rail-close")
    page.click(".bmg-pause")
    page.click(".bmg-resume")
    page.click(".bmg-result")
    page.wait("document.querySelectorAll('.bmg-round').length===2")
    assert "20%" in page.js("document.body.innerText")
    if width < 500:
        page.wait("document.querySelector('.bmg-expand')")
        page.js("document.querySelector('.content').scrollTop=0")
        from test_mobile_pages import inspect_page
        inspect_page(page, f"delivery-{width}", ".bmg-page .dsx-head button,.ivyea-agent-fab,.qfab")
        title = "document.querySelector('.bmg-title')"
        assert page.js(title + ".offsetHeight < 60")
        page.click(".bmg-expand")
        page.wait(title + ".offsetHeight > 60")
        assert page.js(title + ".textContent.endsWith('回归测试。')")
        page.click(".bmg-expand")
        page.wait(title + ".offsetHeight < 60")
    # 同时量实际文字和容器。仅检查页面总宽会漏掉被滚动区裁切的标题。
    overflow = page.js("""(() => {
      const bad = [];
      for (const el of document.querySelectorAll('.bmg-page .dsx-title, .bx-report-body :is(.md-p, .md-li)')) {
        const box = el.closest('.dsx-head-main, .bx-report-body');
        const b = box.getBoundingClientRect(), css = getComputedStyle(box);
        const left = b.left + parseFloat(css.paddingLeft), right = b.right - parseFloat(css.paddingRight);
        const range = document.createRange();
        range.selectNodeContents(el);
        const excess = Math.max(...[...range.getClientRects()].map(r => Math.max(left-r.left, r.right-right)));
        if (excess > 1 || el.scrollHeight > el.clientHeight + 1) bad.push([el.className, Math.ceil(excess)]);
      }
      return bad;
    })()""")
    assert "find_code" in page.js("document.querySelector('.bmg-page .dsx-title').innerText")
    assert "aabbccddffeeaabbccddffeeaabbccddffeeaabb" in page.js("document.querySelector('.bx-report-body').innerText")
    print("超出内边距的文字与像素", overflow)
    # 只量标题区，标签两侧的装饰圆角会伸出按钮。
    page.capture("manager-delivery-" + str(width), ".bmg-page .dsx-head-main")
    page.capture("manager-report-" + str(width), ".bx-report-body")
    assert not overflow, overflow
    page.capture("manager-result-" + str(width), ".bmg-round")
    assert not page.errors, page.errors



@pytest.mark.parametrize("width", [1366, 374])
def test_manager_route_and_research(page, width):
    page.goto("/bots", width, height=760, theme="zhumo-light")
    page.wait("document.querySelector('.bmg-leader')?.innerText.includes('全局')")
    assert "IvyeaAgent" in page.js("document.querySelector('.bmg-leader').innerText")
    assert page.js("document.querySelector('.bmg-public input').disabled")
    d.enter(page, ".bmg-leader button", "codex")
    d.enter(page, ".bmg-public input", "Orca mobile pairing")
    d.enter(page, ".bx-composer textarea", "请查证移动端连接方式，比较不同方案。")
    page.wait("document.querySelector('.bmg-context')?.innerText.includes('仅用于总管对话')")
    page.capture("manager-search-" + str(width), ".bx-composer")
    page.js("window.__holdManagerReply = true; window.__longManagerReply = true; true")
    page.click(".bmg-chat")
    page.wait("document.querySelector('.bmg-thinking')")
    page.wait("document.querySelector('.bmg-route')?.innerText.includes('demo-research-model')")
    assert "手选" in page.js("document.querySelector('.bmg-route').innerText")
    assert page.js("window.__managerBody.leader==='codex' && window.__managerBody.public_research && window.__managerBody.public_query==='Orca mobile pairing'")
    page.js("window.dispatchEvent(new Event('qa-manager-reply'))")
    page.wait("document.querySelector('.bmg-message.manager')")
    page.wait("document.querySelector('.bmg-research-failed')")
    assert "402" in page.js("document.querySelector('.bmg-research-failed').innerText")
    # 长回复应从开头读，支持重定位原问题和新答复。
    page.wait("""(() => {
        const a = document.querySelector('.bmg-message.manager').getBoundingClientRect();
        const b = document.querySelector('.bmg-thread').getBoundingClientRect();
        return a.top >= b.top - 2 && a.top < b.top + 35 && a.bottom > b.bottom;
    })()""")
    page.click(".bmg-prompts summary")
    page.click(".bmg-prompts button")
    page.wait("document.querySelector('.bmg-thread').scrollTop < 30")
    page.click(".bmg-latest")
    page.wait("document.querySelector('.bmg-thread').scrollTop > 80")
    page.capture("manager-research-" + str(width), ".bmg-conversation")
    assert not page.errors, page.errors
