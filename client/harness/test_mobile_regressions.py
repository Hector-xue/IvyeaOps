"""用真实工作台和隔离数据检查按钮、审批、切换来源与大图库。"""
import time

import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page
enter = digital.enter


def fits(page, selector):
    return page.js("""[...document.querySelectorAll('%s')].every(el=>{
      const r=el.getBoundingClientRect();
      return r.width>0 && r.left>=-1 && r.right<=innerWidth+1 && el.scrollWidth<=el.clientWidth+1
    })""" % selector)


@pytest.mark.parametrize("width", [320, 373, 1440])
def test_goal_does_not_grant_approval(page, width):
    page.goto("/console", width, "&ga=codex", theme="zhumo-light")
    page.wait("document.querySelector('.cc-chip-goal')")
    pressed = "document.querySelector('.cc-chip-goal').getAttribute('aria-pressed')==='true'"
    approval = "JSON.parse(localStorage.getItem('ivyea-ops.console.prefs')).approval"
    page.click(".cc-chip-goal")
    page.wait("document.querySelector('.wb-toast')?.innerText.includes('只读')")
    assert not page.js(pressed) and page.js(approval) == "readonly"

    def choose(mode):
        page.click(".cc-chip-menu.cc-chip-mode")
        page.click(".pop-row.tone-" + mode)
        page.wait("!document.querySelector('.pop-row')")

    choose("danger")
    page.click(".cc-chip-goal")
    page.wait(pressed)
    page.wait(approval + "==='full'")
    assert fits(page, ".cc-chip-goal,.cc-chip-menu.cc-chip-mode,.cc-send")
    assert page.js("document.querySelector('.cc-chip-goal').offsetHeight <= 44")
    choose("calm")
    page.wait(approval + "==='readonly'")
    assert not page.js(pressed)
    choose("warn")
    enter(page, ".cc-composer textarea", "/goal")
    page.wait("document.querySelector('.cc-menu-item.active')?.innerText.includes('目标模式')")
    page.js("document.querySelector('.cc-composer textarea').focus()")
    page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    page.wait(pressed)
    page.click(".cc-chip-goal")
    page.wait("!(" + pressed + ")")
    assert page.js(approval) == "ask"
    page.click(".cc-chip-goal")
    enter(page, ".cc-composer textarea", "检查库存情况")
    page.click(".cc-send")
    page.wait("window.__lastChatBody?.goal_mode===true")
    assert page.js("__lastChatBody.approval==='remote' && __lastChatBody.plan_mode===false")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [320, 373, 1440])
def test_patrol_custom_schedule(page, width):
    page.goto("/bots", width, "&tab=patrol&mockPrimary=codex", theme="zhumo-light")
    pick = '.bw-patrol [aria-label="巡视时间"]'
    page.wait("document.querySelector('.bw-patrol')")
    assert page.js("""(()=>{const cols=[...document.querySelectorAll('.bw-patrol .dsx-picker')];
      return cols.length===3 && new Set(cols.map(x=>x.offsetLeft)).size===1
        && new Set(cols.map(x=>x.offsetWidth)).size===1})()""")
    enter(page, pick, "custom")
    enter(page, ".bxe-cron", "0 9 * * *")
    assert page.js("document.querySelector('.bxe-cron').value==='0 9 * * *'")
    enter(page, ".bxe-cron", "15 8 * * 1-5")
    assert fits(page, ".bxe-cron,.bw-patrol .dsx-picker")
    page.click(".bw-patrol .bxe-acts button:enabled")
    page.wait("!document.querySelector('.bw-patrol').disabled && document.querySelector('.bxe-acts button').disabled")
    assert page.js("document.querySelector('.bxe-cron').value==='15 8 * * 1-5'")
    enter(page, pick, "0 9 * * *")
    assert not page.js("document.querySelector('.bxe-cron')")
    assert not page.errors, page.errors


def test_fee_only_shop_and_expiry(page):
    page.goto("/store", 373, "&gw=shop&source=web&tab=profit&feeOnly=1&slowOps=1", theme="zhumo-light")
    page.wait("document.querySelector('.pf-store-v')?.innerText.includes('12.34')")
    page.wait("document.querySelector('.wref-status')?.innerText.includes('0 / 1')")
    assert page.js("""(()=>{const t=document.body.innerText;
      return t.includes('已计入店铺合计') && t.includes('快照已过期') && !t.includes('暂时连不上')
        && document.querySelector('.wref-clock').offsetTop===document.querySelector('.wref-run').offsetTop
        && !document.querySelector('.pf-stores .pf-store:nth-child(2)')})()""")
    assert fits(page, ".pf-local-toolbar,.pf-store")
    assert not page.errors, page.errors


def test_ticket_source_and_all_statuses(page):
    page.goto("/store", 373, "&gw=shop&source=web&tab=tickets&ticketMix=1", theme="zhumo-light")
    page.wait("document.body.innerText.includes('暂无本机广告工单')")
    assert not page.js("window.__storeApis || document.querySelector('.lxt-list')")
    page.wait("window.__localTaskReads && window.__webHistoryReads")
    page.js("window.__localTaskReads=window.__webHistoryReads=0")
    page.click(".lxt .dsx-card button:enabled")
    page.wait("window.__localTaskReads===1 && window.__webHistoryReads===1")
    page.click(".stp-source button:last-child")
    page.wait("document.querySelectorAll('.lxt-list-main').length===8")
    assert not page.js("document.querySelector('.dsx-tabs .dsx-tab-badge')")
    pick = ".lxt-status-filter .dsx-field-select"
    page.click(pick)
    page.wait("document.querySelector('.dsx-field-popup')")
    assert page.js("""Object.fromEntries([...document.querySelectorAll('.dsx-field-list [role=option]')]
      .map(b=>[b.value,Number(b.innerText.split('·').pop())]))""") == {
        "":8, "rejected":3, "review_rejected":1, "guardrail_blocked":3, "executed":1}
    page.click('.dsx-field-popup [value="rejected"]')
    page.wait("document.querySelectorAll('.lxt-list-main').length===3")
    page.click(".stp-source button:first-child")
    page.wait("document.body.innerText.includes('暂无本机广告工单')")
    page.js("window.__storeApis=[]")
    time.sleep(5.3)  # 跨过 API 工单的轮询周期
    assert page.js("!__storeApis.length && !document.querySelector('.lxt-list-main,.lxt-switch,.lxt-status-filter')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [320, 373, 768, 1440])
def test_translation_gallery(page, width):
    page.goto("/image-translate", width, "&manyImages=1", theme="zhumo-light", height=810)
    page.wait("document.querySelectorAll('.itx-tile').length===144")
    assert page.js("""(()=>{const board=document.querySelector('.image-translate-workspace');
      const list=board.querySelector('.itx-scroll');
      return list.clientHeight>100 && list.scrollHeight>list.clientHeight
        && board.offsetHeight<innerHeight && document.querySelector('.itx .dsx-head-row').getBoundingClientRect().top>=0})()""")
    page.click(".itx-tile:first-child")
    page.click(".itx-tile:last-child")
    page.click(".itx-lang")
    page.wait("document.querySelector('.itx-go:enabled')")
    assert page.js("document.querySelector('.itx-go').innerText.includes('2 张')")
    if width <= 900:
        page.click(".itx-next")
        page.wait("document.querySelector('.itx-go').getBoundingClientRect().bottom<=innerHeight")
    assert page.js("""(()=>{const el=document.querySelector('.itx-go'),r=el.getBoundingClientRect();
      return r.top>0 && r.right<=innerWidth+1 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))})()""")
    assert not page.errors, page.errors


def test_inbox_last_filter(page):
    page.goto("/inbox", 373, theme="zhumo-light")
    page.wait("document.querySelector('.ibx-item')")
    enter(page, ".ib-page .dsx-field-select", "schedule")
    assert fits(page, ".ib-page .dsx-field-select")
    assert not page.errors, page.errors


def test_open_review_does_not_save_a_different_source(page):
    page.goto("/store", 373, "&gw=shop&source=api&tab=tickets&focus=T-1001", theme="zhumo-light")
    page.wait("document.querySelector('.lxt-d-foot-end')")
    assert page.js("!sessionStorage.getItem('fixture-source') && !document.querySelector('.ads-task')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width,height", [(320,568), (373,810), (1440,900)])
def test_source_menu_footer_and_viewport(page, width, height):
    page.goto("/market", width, "&gw=direct", theme="zhumo-light", height=height)
    page.click(".dsx-picker[title=选择数据源]")
    page.wait("document.querySelector('.dsx-source-settings')")
    time.sleep(.35)
    assert page.js("""(()=>{
        const menu=document.querySelector('.dsx-source-menu').getBoundingClientRect();
        const button=document.querySelector('.dsx-source-settings');
        const gap=button.querySelector('span').getBoundingClientRect().left-button.querySelector('svg').getBoundingClientRect().right;
        const list=document.querySelector('.dsx-source-options');
        list.scrollTop=list.scrollHeight;
        return menu.top>=0 && menu.bottom<=innerHeight && menu.left>=0 && menu.right<=innerWidth
          && gap>=4 && gap<=16 && list.getBoundingClientRect().bottom<=button.getBoundingClientRect().top+1
    })()""")
    assert not page.errors, page.errors


def test_ad_summary_float_clearance(page):
    page.goto("/store", 373, "&gw=shop&source=web&tab=ads&seg=suggest", theme="zhumo-light", height=808)
    page.wait("document.querySelector('.ads-proof-tools input[type=checkbox]')")
    page.wait("document.querySelector('.ivyea-agent-fab,.fab-acc-item')")
    page.wait("""(() => {
      const bar=document.querySelector('.ads-proof-tools input[type=checkbox]').closest('.ads-proof-tools');
      const b=bar.getBoundingClientRect();
      const floats=[...document.querySelectorAll('.ivyea-agent-fab,.fab-acc-item')];
      return b.top<innerHeight && floats.every(f=>{
        const r=f.getBoundingClientRect();
        return r.right<=b.left || r.left>=b.right || r.top>=b.bottom || r.bottom<=b.top ||
          getComputedStyle(f).visibility==='hidden';
      })
    })()""")
    assert not page.errors, page.errors
