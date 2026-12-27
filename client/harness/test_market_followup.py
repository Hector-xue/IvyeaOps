"""在真实组件树验证个人提醒、三个市场入口和分析工具共用选择器。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_reminders(page, width):
    page.goto("/automation", width)
    page.wait("document.querySelector('.auto-jump')?.innerText.includes('2 组提醒')")
    assert page.js("document.querySelector('.auto-jump').offsetWidth>0")
    page.click(".auto-jump")
    page.wait("document.querySelector('#auto-reminders')?.offsetWidth>0")
    assert page.js("document.querySelectorAll('.ao-todo li').length===3")
    page.capture("reminders-"+str(width), "#auto-reminders")
    page.click(".ao-group .ao-change")
    page.wait("document.querySelector('.auto-jump')?.innerText.includes('1 组提醒')")
    page.click(".ao-todo .ao-change")
    page.wait("document.querySelector('.ao-hidden')?.innerText.includes('已忽略 3 条')")
    page.click(".ao-hidden summary")
    page.click(".ao-hidden .ao-todo .ao-change")
    page.wait("document.querySelector('.auto-jump')?.innerText.includes('1 条待处理')")
    assert page.js("document.querySelector('.ao-hidden').innerText.includes('已忽略 2 条')")
    assert not page.errors


@pytest.mark.parametrize("route", ["/dashboard", "/market", "/playbook"])
def test_sources(page, route):
    page.goto(route, 390, "&gw=direct")
    page.click(".dsx-picker[title=选择数据源]")
    page.wait("document.querySelector('.dsx-source-settings')")
    assert page.js("[...document.querySelectorAll('.dsx-menu-item')].filter(i=>i.innerText.includes('本机数据仓')).length===1")
    assert page.js("document.querySelector('.dsx-source-settings').innerText.includes('管理数据源')")
    page.capture("source-"+route[1:], ".dsx-menu")
    assert not page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_audit(page, width):
    page.goto("/tools", width)
    page.wait("document.querySelector('.tlx-source .dsx-picker')")
    page.js("document.querySelector('.tlx-source').scrollIntoView({block:'center',behavior:'instant'})")
    page.click(".tlx-source .dsx-picker")
    page.wait("document.querySelectorAll('.tlx-source .dsx-menu-item').length===4")
    assert page.js("document.querySelector('.tlx-source .dsx-menu-item:last-child').disabled")
    page.capture("audit-source-"+str(width), ".tlx-source .dsx-menu")
    page.click(".tlx-source .dsx-menu-item:nth-child(2)")
    page.wait("document.querySelector('.tlx-source .dsx-picker-label')?.innerText.includes('Sorftime')")
    assert not page.errors


@pytest.mark.parametrize("mode",["slowBoard", "noBaselines"])
def test_board_load(page, mode):
    page.goto("/dashboard", 390, "&gw=direct&tab=market&"+mode+"=1")
    page.click(".dsx-picker[title=选择数据源]")
    item = "[...document.querySelectorAll('.dsx-menu-item')].find(el=>el.innerText.includes('本机数据仓 · 卖家精灵'))"
    page.wait(item)
    page.js(item+".click()")
    if mode == "noBaselines":
        page.wait("document.querySelector('.mt')?.innerText.includes('添加类目词后')")
        assert page.js("!window.__refreshCommands")
    else:
        page.wait("document.querySelector('.wref-status')?.innerText.includes('自动补齐')")
        page.click(".mt-chip:nth-child(2) .mt-chip-name")
        page.wait("document.querySelector('.wref-status')?.innerText.includes('随后检查当前类目')")
        page.wait("document.querySelector('.cw-resolved')?.innerText.includes('yoga mat')")
        assert page.js("__refreshCommands.map(c=>c.query).join(',')==='wireless earbuds,yoga mat'")
        page.wait("document.querySelectorAll('.mt .trend-pair .lc-svg').length===4")
        assert page.js("document.querySelector('.mt .trend-pair').textContent.includes('51,560')")
        page.capture("dashboard-ready-390", ".mt")
        page.js("[...document.querySelectorAll('.mt button')].find(b=>b.innerText==='日').click()")
        page.wait("document.querySelector('.mt .trend-pair .lc-last')")
        page.capture("dashboard-trends-390", ".mt")
    assert not page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_market_same_chart_components(page, width):
    page.goto("/dashboard", width, "&gw=direct&tab=market&oneDay=1")
    titles = "[...document.querySelectorAll('.mt .dsx-card-title')].map(e=>e.firstChild.textContent)"
    page.wait("document.querySelectorAll('.mt .trend-pair .lc-svg').length===4")
    original = page.js(titles)
    assert original == ["大盘热度", "涨跌归因", "类目快照"]
    page.click(".dsx-picker[title=选择数据源]")
    item = "[...document.querySelectorAll('.dsx-menu-item')].find(el=>el.innerText.includes('本机数据仓 · 卖家精灵'))"
    page.wait(item)
    page.js(item+".click()")
    page.wait("document.querySelectorAll('.mt .lc-observation path').length===5")
    assert page.js(titles) == original
    assert page.js("[...document.querySelectorAll('.mt .lc-observation text')].map(el=>el.textContent)") == [
        "53,120", "1,345", "1,345", "800", "545"]
    assert page.js("document.querySelectorAll('.mt .cw-band-bar').length===2")
    assert page.js("[...document.querySelectorAll('.mt .lc-observation path')].every(p=>p.getBBox().height>0)")
    assert page.js("!document.querySelector('.wref .trendc, .wref table, .mt-latest')")
    page.capture("heat-"+str(width), ".mt .mt-heat")
    page.capture("compare-"+str(width), ".mt .mt-compare")
    page.capture("snapshot-"+str(width), ".mt .cw")
    assert page.js("[...document.querySelectorAll('.cw-rk')].map(x=>x.textContent)") == ["1","7"]
    assert page.js("document.querySelector('.cw').innerText.includes('59.48%')")
    assert page.js("document.querySelector('.cw-coverage').innerText.includes('153 / 153')")
    if width <= 390:
        assert page.js("""[...document.querySelectorAll('.cw-tbl tbody tr')].every(tr =>
          tr.querySelector('.cw-rk').getBoundingClientRect().right <= tr.querySelector('.dsx-prod').getBoundingClientRect().left)""")
    page.js("[...document.querySelectorAll('.mt-ranks button')].find(e=>e.innerText==='关键词榜').click()")
    page.wait("document.querySelector('.cw-top')?.innerText.includes('关键词销量榜')")
    assert page.js("document.querySelectorAll('.cw-tbl tbody tr').length===1 && !document.querySelector('.cw-tbl').innerText.includes('保护盒')")
    assert page.js("[...document.querySelectorAll('.mt .lc-observation text')].map(el=>el.textContent)") == [
        "53,120","800","800","800"]
    page.click(".cw-related summary")
    page.wait("document.querySelector('.cw-related').innerText.includes('保护盒')")
    page.capture("exact-"+str(width), ".mt .cw")
    page.click(".mt-ranks .dsx-picker")
    page.capture("nodes-"+str(width), ".mt-ranks .dsx-menu")
    page.click(".mt-ranks .dsx-menu-item:nth-child(2)")
    page.wait("window.__refreshCommands.some(c=>c.category_path==='10:12')")
    assert not page.errors


@pytest.mark.parametrize("width,theme", [(1024, "zhumo-light"), (1024, "quiet-dark"), (390, "ivy-light"), (1440, "zhumo-light")])
def test_automation_header_actions(page, width, theme):
    page.call("Emulation.setTouchEmulationEnabled", enabled=True)
    page.goto("/automation", width, theme=theme, height=768)
    page.wait("document.querySelectorAll('.auto .dsx-head-meta a').length===3")
    page.js("document.fonts.ready.then(()=>new Promise(resolve=>setTimeout(resolve, 700)))")
    links = page.js("""Array.from(document.querySelectorAll('.auto .dsx-head-meta a'), a=>{
        const r=a.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        return {x,y,path:a.pathname,hit:a.contains(document.elementFromPoint(x,y))};
    })""")
    assert [a["path"] for a in links] == ["/approvals", "/store", "/inbox"]
    assert all(a["hit"] for a in links), links
    page.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": links[-1]["x"], "y": links[-1]["y"]}])
    page.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    page.wait("location.pathname==='/inbox'")
    page.wait("!document.querySelector('.auto .dsx-head-meta')")
    assert not page.errors
