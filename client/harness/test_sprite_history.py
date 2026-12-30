"""授权掉线后只从网页会员当前分区回读已保存的记录。"""
import base64
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


HISTORY = """
window.__historyRequests=[];
window.__metricSnapshot=async(url,p,c)=>{
  if (url==='/data-sources/members') return {channels:[{
    source:'web:sellersprite',label:'卖家精灵网页',enabled:false,builtin:true,
    history_only:!window.needsLogin,history_reason:'review',grant_state:'disabled',reason:'卖家精灵要求登录或验证，请本人确认'
  }], nodes:[], bridge:{enabled:false}};
  if (url==='/data-sources') return {sources:[],member_views:[
    {id:'web:sellersprite',name:'本机数据仓 · 卖家精灵',history_only:!window.needsLogin,requires_login:!!window.needsLogin}
  ]};
  if (url==='/data-sources/refresh' || url.startsWith('/data/')) {
    window.__historyRequests.push([url,c.method,p.query]);
    const query=p.query||'wireless earbuds';
    const points=query==='wireless earbuds'?[{day:'2026-01-01',search_volume:53200,total_sales:null}]:[];
    return {site:'US',scope:'market',query,rev:'demo',status:'stopped',enabled:false,
      points,own:[],competitor:[],history_only:true};
  }
};
"""
SAVED = "[...document.querySelectorAll('.dsx-source-options [role=option]')].find(e=>e.innerText.includes('本机数据仓 · 卖家精灵'))"


@pytest.mark.parametrize("width", [373, 1440])
def test_saved_market(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=HISTORY)
    page.goto("/dashboard", width, "&tab=market", theme="zhumo-light")
    page.click(".dsx-picker[title=选择数据源]")
    page.wait(SAVED)
    assert page.js(SAVED+".innerText.includes('登录已过期')")
    if width==373:
        (page.folder / "source-menu.png").write_bytes(base64.b64decode(
            page.call("Page.captureScreenshot", format="png")["data"]))
    page.js(SAVED+".click()")
    page.wait("document.querySelector('.mt-heat .lc-observation') && document.body.innerText.includes('仅显示本机历史')")
    assert page.js("document.querySelector('.mt-heat').textContent.includes('53,200')")
    assert page.js("document.querySelector('.mt-compare').textContent.includes('本机尚未保存')")
    page.capture("sprite-history-"+str(width), ".mt-heat")
    page.click(".mt-chip:nth-child(2) .mt-chip-name")
    page.wait("document.querySelector('.mt-heat')?.innerText.includes('暂无已保存的观测')")
    assert page.js("!document.querySelector('.mt-heat .lc-observation, .wref, .mt-chip-del, .mt-add, .mt-toggle-add')")
    assert page.js("window.__historyRequests.every(([url,method])=>url==='/data-sources/refresh' && method==='get')")
    for tab, selector in (("关键词", ".kw-tbl .kw-idle"), ("竞品", ".amx-title")):
        page.js(f"[...document.querySelectorAll('.home-market .dsx-tab')].find(e=>e.innerText.trim()==='{tab}').click()")
        page.wait(f"document.querySelector('{selector}')")
        assert page.js("!document.querySelector('.wref, .home-merged-scroll [aria-label=刷新], .mt-add, .home-merged-scroll [aria-label=移除]')")
    assert not page.errors, page.errors


def test_unverified_market_keeps_login_entry(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.needsLogin=true;"+HISTORY)
    page.goto("/dashboard", 373, "&tab=market", theme="zhumo-light")
    page.click(".dsx-picker[title=选择数据源]")
    page.wait(SAVED)
    assert page.js(SAVED+".disabled") and page.js(SAVED+".innerText.includes('重新登录')")
    assert page.js("window.__historyRequests.length===0 && !!document.querySelector('.dsx-source-settings')")


@pytest.mark.parametrize("width", [373, 1440])
def test_legacy_account_history_link_and_picker(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=HISTORY+"""
      const prior=window.__metricSnapshot;
      window.__metricSnapshot=async(url,p,c)=>{
        const body=await prior(url,p,c);
        if(url==='/data-sources') body.member_views[0].history_reason='review';
        return body;
      };
    """)
    page.goto("/warehouse%3Ftab%3Dconnect", width, theme="zhumo-light")
    page.wait("document.querySelector('.gw-market-history')")
    assert page.js("document.querySelector('.gw-grant-state').innerText.includes('仅查本机历史')")
    assert page.js("!!document.querySelector('.gw-signin') && !!document.querySelector('.gw-disable')")
    page.capture("sprite-account-history-"+str(width), ".gw-accounts")
    page.click(".gw-market-history")
    page.wait("document.querySelector('.mt-heat .lc-observation') && document.body.innerText.includes('仅显示本机历史')")
    page.click(".dsx-picker[title=选择数据源]")
    page.wait(SAVED)
    assert not page.js(SAVED+".disabled")
    assert page.js(SAVED+".getAttribute('aria-selected')==='true'")
    assert page.js(SAVED+".innerText.includes('可查看本机历史')")
    assert page.js("window.__historyRequests.every(([url,method])=>url==='/data-sources/refresh' && method==='get')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("route,width", [("/market",373),("/playbook",1440),("/tools",390),("/warehouse",373),("/keywords",1440)])
def test_report_history_shortcut(page, route, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=HISTORY+"""
      localStorage.setItem('ivyea-ops-data-source','sorftime');
    """)
    page.goto(route, width, theme="zhumo-light")
    if route == "/warehouse":
        page.click(".gw-source")
    else:
        opener = "[...document.querySelectorAll('.dsx-picker')].find(e=>e.offsetWidth && e.innerText.includes('数据源'))"
        page.wait(opener)
        page.js(opener+".click()")
    option = "[...document.querySelectorAll('[role=option]')].find(e=>e.innerText.includes('本机数据仓 · 卖家精灵'))"
    page.wait(option)
    assert page.js(option+".innerText.includes('只读') && !"+option+".disabled")
    assert page.js("document.querySelectorAll('[role=option]:not(:disabled)').length>=2")
    page.capture("history-option-"+route[1:], ".dsx-field-popup" if route=="/warehouse" else ".dsx-menu")
    page.js(option+".click()")
    page.wait("location.pathname==='/dashboard' && document.querySelector('.mt-heat .lc-observation')")
    assert page.js("document.body.innerText.includes('仅显示本机历史') && !document.querySelector('.wref,.mt-add')")
    assert page.js("localStorage.getItem('ivyea-ops-data-source')==='sorftime'")
    assert page.js("window.__historyRequests.length>0 && window.__historyRequests.every(([url,method])=>url==='/data-sources/refresh' && method==='get')")
    page.click("[data-tour=home-source] .dsx-picker[title=选择数据源]")
    page.js("[...document.querySelectorAll('[data-tour=home-source] .dsx-source-options button')].find(e=>e.innerText.trim()==='Sorftime').click()")
    page.wait("!location.search.includes('history=') && document.querySelector('[data-tour=home-source]').innerText.includes('Sorftime')")
    assert not page.errors, page.errors


def test_history_link_does_not_activate_new_session(page):
    page.goto("/dashboard", 373, "&history=sellersprite&gw=direct&tab=market", theme="zhumo-light")
    page.wait("document.querySelector('[data-tour=home-source]')?.innerText.includes('本机数据仓')")
    assert page.js("!document.querySelector('.wref,.mt-heat') && !window.__refreshCommands")
    assert not page.errors, page.errors


def test_settings_history_opens_dashboard(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=HISTORY+"""
      localStorage.setItem('ivyea_ops_lang','en');
    """)
    page.goto("/dashboard", 373, "&tab=competitor", theme="zhumo-light")
    page.click("[data-tour=home-source] .dsx-picker[title=选择数据源]")
    page.click(".dsx-source-settings")
    page.wait("document.querySelector('.app-dialog-backdrop .gw-source')?.offsetWidth")
    page.click(".app-dialog-backdrop .gw-source")
    item = "[...document.querySelectorAll('.dsx-field-popup [role=option]')].find(e=>e.innerText.includes('Read-only'))"
    page.wait(item)
    page.js(item+".click()")
    page.wait("!document.querySelector('.app-dialog-backdrop') && document.querySelector('.mt-heat .lc-observation')")
    assert page.js("window.__historyRequests.every(([url,method])=>url==='/data-sources/refresh' && method==='get')")
    assert not page.errors, page.errors
