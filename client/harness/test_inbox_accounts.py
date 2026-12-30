"""能力市场与收件箱。真实页面，隔离账号和接口样本。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_inbox_reminders_and_badge(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
        const ignored = new Set(), requests = [];
        window.__reminderRequests = requests;
        const events = ["approval", "connection"].map((kind,i)=>({
          id: "event"+i, reminder_key:"only"+i, kind, ts:Date.now()-30000, sticky:true,
          title: i ? "领星连接已暂停" : "已生成新的调整建议，等待你确认",
          body: i ? "本机网页账号需要重新授权" : "本次涉及三个广告组",
          read:false, level:i?"crit":"warn", link:"/approvals"
        }));
        window.__metricSnapshot = (path, params, config) => {
          if (path==="/inbox/read") {
            const req=JSON.parse(config.data);
            requests.push(req);
            const edit = req.reminders;
            edit.keys.forEach(k=>edit.ignored?ignored.add(k):ignored.delete(k));
            return {ok:true,ignored:edit.ignored};
          }
          if (path==="/inbox") {
            const items = events.filter(e=>!ignored.has(e.reminder_key));
            return {items, ignored:events.filter(e=>ignored.has(e.reminder_key)), errors:{}, unread:items.length};
          }
        };
    """)
    page.goto("/inbox", width, theme="zhumo-light")
    badge = "document.querySelector('.ni-badge')?.textContent==='2'"
    page.wait(badge + " && document.querySelectorAll('.ibx-remind').length===2")
    page.capture("inbox-active-" + str(width), ".ib-page .dsx-stack")
    page.click(".ibx-remind")
    page.wait("document.querySelector('.ni-badge')?.textContent==='1' && document.querySelectorAll('.ibx-remind').length===1")
    page.click(".ibx-remind")
    page.wait("!document.querySelector('.ni-badge') && !document.querySelector('.ibx-remind')")
    if width < 761:
        digital.enter(page, ".ib-page .dsx-field-select", "ignored")
    else:
        page.js("[...document.querySelectorAll('.ib-page [role=tab]')].find(b=>b.innerText.includes('已忽略')).click()")
    page.wait("document.querySelector('.ibx-remind')?.textContent==='恢复'")
    page.capture("inbox-ignored-" + str(width), ".ib-page .dsx-stack")
    page.click(".ibx-batch")
    page.wait(badge + " && !document.querySelector('.ibx-remind')")
    assert page.js("window.__reminderRequests.every(r=>!r.ids && r.reminders.keys.length) && location.pathname==='/inbox'")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_mcp_separate_local_accounts(page, width):
    page.goto("/capabilities", width, "&tab=mcp&gw=grants&slowOps=1", theme="zhumo-light")
    page.wait("document.querySelector('.capx-local li') && document.querySelector('.capx-tcard')")
    page.capture("mcp-local-" + str(width), ".capx-local")
    text = page.js("document.querySelector('.capx-local').innerText")
    assert "已保存 1 个授权" in text and "卖家精灵" in text and "网页授权已保存" in text, text
    assert "领星" in text and "网页授权缺失" in text and "已暂停" in text
    assert "请完成人工验证" not in text and "workbench-browser" not in text
    page.wait("document.querySelector('.capx-body').innerText.includes('已配置 3 台')")
    assert page.js("document.querySelector('.capx-body').innerText.includes('凭证错误')")
    assert not page.errors, page.errors


def test_mcp_no_members_request_for_operator(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      window.__memberCalls=0;
      window.__metricSnapshot = path => {if (path==="/data-sources/members") window.__memberCalls++};
    """)
    page.goto("/capabilities", 390, "&tab=mcp&gw=grants&as=operator", theme="zhumo-light")
    page.wait("document.querySelector('.capx-tcard')")
    assert page.js("!document.querySelector('.capx-local') && !window.__memberCalls")
    assert not page.errors, page.errors


def test_accounts_history_and_paired_are_separate_from_authorization(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
        window.__metricSnapshot = path => path==="/data-sources/members" ? {channels:[
          {source:"web:lingxing", label:"领星网页", grant_state:"paused", builtin:true, enabled:false,
           history_only:true, history_reason:"review", actor:"private", reason:"private"},
          {source:"web:sellersprite", label:"卖家精灵网页", grant_state:"paired", builtin:false, enabled:true}
        ]} : undefined;
    """)
    page.goto("/capabilities", 390, "&tab=auth", theme="zhumo-light")
    page.wait("document.querySelector('.capx-local li')")
    text = page.js("document.querySelector('.capx-local').innerText")
    assert "已保存 0 个授权" in text and "仅查本机历史" in text and "电脑已登记" in text
    assert "private" not in text
    assert not page.errors, page.errors
