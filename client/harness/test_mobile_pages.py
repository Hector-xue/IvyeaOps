"""手机首屏和浮标回归。真实组件，接口使用验证台的合成数据。"""
import base64
import time

import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


def inspect_page(page, name, selector):
    time.sleep(.45)
    state = page.js("""(()=>{
        const bad = []
        for (const el of document.querySelectorAll('%s')) {
          const box=el.getBoundingClientRect()
          if (!box.width || !box.height) continue
          const hit=document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)
          if (!el.contains(hit) || box.left < -1 || box.right > innerWidth+1)
            bad.push([el.className,box.x,box.right,hit?.className])
        }
        return {bad, excess:document.documentElement.scrollWidth-innerWidth}
    })()""" % selector)
    (page.folder / (name+".png")).write_bytes(base64.b64decode(
        page.call("Page.captureScreenshot", format="png")["data"]))
    assert not state["bad"] and state["excess"] <= 1, state
    assert not page.errors, page.errors


def check_mobile_toolbar(page):
    metrics = page.js("""(()=>{
      const box=s=>document.querySelector(s).getBoundingClientRect()
      const field=box('.cc-input'), top=box('.cc-bar-left'), bottom=box('.cc-bar-right')
      const send=box('.cc-send'), toolbar=document.querySelector('.cc-bar'), bar=toolbar.getBoundingClientRect()
      const controls=[...document.querySelectorAll('.cc-bar .cc-chip,.cc-stop-secondary')]
      return {
        inputAbove:field.bottom<=bar.top && field.right>=send.right-1,
        clear:controls.every(el=>el.getBoundingClientRect().right<=send.left-4),
        aligned:Math.abs(send.top-top.top)<1 && Math.abs(send.bottom-bottom.bottom)<1 &&
          Math.abs(send.right-bar.right)<1 && Math.abs(send.bottom-bar.bottom)<1,
        gap:bottom.top-top.bottom, size:send.height, width:send.width,
        rows:[top.height,bottom.height],
        fits:toolbar.scrollWidth<=toolbar.clientWidth+1 && toolbar.scrollHeight<=toolbar.clientHeight+1,
      }
    })()""")
    print("toolbar", metrics)
    assert metrics["inputAbove"] and metrics["clear"] and metrics["aligned"] and metrics["fits"], metrics
    assert 0 <= metrics["gap"] <= 2 and 44 <= metrics["size"] == metrics["width"] <= 54
    assert min(metrics["rows"]) >= 24 and abs(metrics["rows"][0]-metrics["rows"][1]) < 1


@pytest.mark.parametrize("width", [320, 374, 430])
def test_console_tools_and_market(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=f"""
        localStorage.setItem('ivyea-agent-fab-pos', JSON.stringify({{x:{width-56},y:8}}))
    """)
    page.goto("/console", width, "&ga=codex", theme="zhumo-light", height=690)
    page.wait("document.querySelector('.cc-chip-mode') && document.querySelector('.qfab')")
    page.click(".cc-chip-menu.cc-chip-mode")
    page.click(".pop-row.tone-danger")
    page.wait("document.querySelector('.cc-chip-mode.tone-danger')")
    inspect_page(page, f"console-{width}", ".cc-hero button,.qfab")
    assert page.js("""(()=>{
      const scenes=[...document.querySelectorAll('.cc-scene')], bar=document.querySelector('.cc-bar')
      const box=bar.getBoundingClientRect()
      return getComputedStyle(document.querySelector('.sb')).visibility==='hidden' &&
        document.querySelector('.qfab').getBoundingClientRect().bottom<=46 &&
        scenes.length===6 && new Set(scenes.map(s=>s.offsetTop)).size===3 &&
        scenes.every(s=>scenes.filter(t=>t.offsetTop===s.offsetTop).length===2) &&
        bar.scrollWidth<=bar.clientWidth+1 && box.height<85 &&
        document.querySelector('.cc-chip-mode.tone-danger .cc-chip-label').offsetWidth>0
    })()""")
    check_mobile_toolbar(page)
    page.click(".cc-scene")
    page.wait("document.querySelector('.cc-hero textarea')?.value || document.querySelector('.cc-thread')")
    page.goto("/dashboard", width, "&gw=direct&tab=market&oneDay=1", theme="zhumo-light", height=690)
    page.wait("document.querySelector('.mt .lc-svg')")
    page.click(".dsx-picker[title=选择数据源]")
    item = "[...document.querySelectorAll('.dsx-menu-item')].find(el=>el.innerText.includes('本机数据仓 · 卖家精灵'))"
    page.wait(item)
    page.js(item+".click()")
    page.wait("document.querySelector('.mt .lc-observation path')")
    inspect_page(page, f"market-{width}", ".home-market .dsx-head button,.mt-toggle-add,.mt-ranks button,.wref-run,.qfab,.ivyea-agent-fab")
    assert page.js("document.querySelector('.mt .lc-svg').getBoundingClientRect().y < 525")
    page.click(".mt-toggle-add")
    page.wait("document.activeElement.matches('.mt-compose input')")
    digital.enter(page, ".mt-compose input", "新类目")
    inspect_page(page, f"market-edit-{width}", ".mt-compose input,.mt-compose button,.mt-toggle-add")
    page.click(".mt-toggle-add")
    assert page.js("!document.querySelector('.mt-compose input').offsetWidth")
    page.click(".mt-toggle-add")
    assert page.js("document.querySelector('.mt-compose input').value==='新类目'")


@pytest.mark.parametrize("width,theme", [(320, "zhumo-light"), (374, "zhumo-light"), (390, "ivy-light"),
                                         (430, "quiet-light"), (1440, "zhumo-light")])
def test_console_two_lines(page, width, theme):
    page.call("Emulation.setTouchEmulationEnabled", enabled=width <= 640)
    if width == 320:
        page.call("Page.addScriptToEvaluateOnNewDocument", source="""
            localStorage.setItem('ivyea-ops.console.prefs', JSON.stringify({preset:'示例工作区的长人设名称'.repeat(3),system:'示例'}))
        """)
    page.goto("/console", width, "&ga=codex&wideModel=1", theme=theme, height=690 if width < 640 else 910)
    page.wait("document.querySelector('.cc-chip-model')?.innerText.includes('gpt-6.3-astra')")
    page.click(".cc-chip-menu.cc-chip-mode")
    page.click(".pop-row.tone-danger")
    page.wait("document.querySelector('.cc-chip-mode.tone-danger')")
    if width == 320:
        inspect_page(page, "console-preset", ".cc-hero button")
        page.click(".cc-chip-x")
        page.wait("!document.querySelector('.cc-chip-preset')")
    digital.enter(page, ".cc-input", "检查店铺近期表现\n哪些指标需要关注？")
    page.wait("document.querySelector('.cc-send:enabled')")
    inspect_page(page, f"console-lines-{width}", ".cc-hero button")
    sizes = page.js("""(()=>{
      const box=s=>document.querySelector(s).getBoundingClientRect()
      const input=document.querySelector('.cc-input'), mode=box('.cc-chip-mode.tone-danger')
      const scenes=[...document.querySelectorAll('.cc-scene')]
      const pairsCentered=scenes.every((s,i)=>{
        if (i%2) return true
        const left=s.getBoundingClientRect(), right=scenes[i+1]?.getBoundingClientRect()
        return right && left.top===right.top && left.right<=right.left &&
          Math.abs(left.left+right.right-innerWidth)<2 && right.right-left.left<=285
      })
      const centered=scenes.every(s=>{
        const r=s.getBoundingClientRect(), text=document.createRange()
        text.selectNodeContents(s.lastChild)
        const left=s.querySelector('svg').getBoundingClientRect().left, right=text.getBoundingClientRect().right
        return Math.abs(left+right-r.left-r.right)<2 && s.scrollWidth<=s.clientWidth+1
      })
      return {font:parseFloat(getComputedStyle(input).fontSize),line:parseFloat(getComputedStyle(input).lineHeight),height:input.clientHeight,scroll:input.scrollHeight,
        mode:mode.height, scenes:scenes.length, centered,
        rows:new Set(scenes.map(s=>s.offsetTop)).size, pairsCentered,
        label:document.querySelector('.cc-chip-mode.tone-danger .cc-chip-label').innerText,
        touch:!!document.elementFromPoint(mode.x+mode.width/2,mode.y-2)?.closest('.cc-chip-mode')}
    })()""")
    print(width, theme, sizes)
    assert sizes["scenes"] == 6 and sizes["label"] == "完全放行"
    assert sizes["centered"] and sizes["mode"] <= 28
    if width <= 640:
        assert sizes["touch"] and sizes["rows"] == 3 and sizes["font"] >= 16
        check_mobile_toolbar(page)
        assert sizes["pairsCentered"]
        assert sizes["line"] <= 22 and 2 * sizes["line"] == sizes["height"] == sizes["scroll"]
        digital.enter(page, ".cc-input", "检查店铺近期表现\n" * 4)
        page.wait("document.querySelector('.cc-input').clientHeight > 80")
        check_mobile_toolbar(page)
        digital.enter(page, ".cc-input", "")
        page.wait(f"document.querySelector('.cc-input').clientHeight === {sizes['height']}")
        check_mobile_toolbar(page)
        inspect_page(page, f"console-empty-{width}", ".cc-hero button")
        digital.enter(page, ".cc-input", "示例任务")
        page.click(".cc-send:enabled")
        page.wait("window.__lastChatBody && document.querySelector('.cc-composer.compact')")
        inspect_page(page, f"console-thread-{width}", ".cc-composer.compact .cc-bar button")
        check_mobile_toolbar(page)
    else:
        assert sizes["rows"] == 1


@pytest.mark.parametrize("width,height,theme", [(374,690,"zhumo-light"), (320,568,"ivy-light"),
                                               (780,360,"quiet-light"), (1440,910,"zhumo-light")])
def test_account_settings_menu(page, width, height, theme):
    mobile = width <= 900
    page.call("Emulation.setTouchEmulationEnabled", enabled=mobile)
    page.goto("/console", width, "&ga=codex&longVersion=1", theme=theme, height=height)
    page.wait("document.querySelector('.sb-acct-sub')?.textContent.includes('37c3f689')")
    if mobile:
        page.click('[aria-label="打开侧边栏"]')
        page.wait("document.querySelector('.sb').getBoundingClientRect().left >= -0.1")
    page.click(".sb-acct")
    page.wait("document.querySelector('.sb-menu-version .sb-menu-tail')?.textContent.includes('检查更新')")
    time.sleep(.3)
    state = page.js("""(()=>{
      const sb=document.querySelector('.sb'), menu=sb.querySelector('.sb-menu')
      const m=menu.getBoundingClientRect(), panel=sb.getBoundingClientRect()
      return {over:sb.scrollWidth-sb.clientWidth,inner:menu.scrollWidth-menu.clientWidth,
        top:m.top,bottom:m.bottom, right:m.right, edge:panel.right,
        clipped:[...menu.querySelectorAll('.sb-menu-label,.sb-menu-tail,.sb-version-id')]
          .filter(el=>el.scrollWidth>el.clientWidth+1 || el.getBoundingClientRect().right>m.right+1)
          .map(el=>el.textContent)}
    })()""")
    print(width, theme, "menu", state)
    assert state["right"] <= state["edge"] - 4 and state["over"] <= 1, state
    if mobile:
        assert page.js("getComputedStyle(document.querySelector('.sb-version-id')).textTransform==='none'")
    assert state["top"] >= 0 and state["bottom"] <= height and state["inner"] <= 1 and not state["clipped"], state
    if height >= 500:
        inspect_page(page, f"account-menu-{width}", ".sb-menu-item")
    else:
        page.js("document.querySelector('.sb-menu-version').scrollIntoView({block:'nearest'})")
        inspect_page(page, f"account-menu-{width}", ".sb-menu-version")
    assert page.js("""(()=>{
        const tail=document.querySelector('.sb-menu-version .sb-menu-tail'),r=tail.getBoundingClientRect()
        return document.elementFromPoint(r.right-2,r.y+r.height/2)?.closest('.sb-menu-version')?.disabled===false
    })()""")
    page.click(".sb-menu-item")
    page.wait("document.querySelector('.sb-menu-themes')")
    assert page.js("document.querySelector('.sb-menu').scrollWidth<=document.querySelector('.sb-menu').clientWidth+1")
    page.click(".sb-menu-back")
    page.wait("document.querySelector('.sb-menu-version')")
    if not mobile:
        page.js("const panel=document.querySelector('.sb'); panel.style.minWidth=panel.style.width='200px'")
        time.sleep(.3)
        assert page.js("document.querySelector('.sb-menu').getBoundingClientRect().right <= 196")
        # The initial badge response had no latest version. A manual check must go back to the server.
        page.js("history.replaceState(null,'','?longVersion=1'); window.alerts=[]; window.alert=v=>window.alerts.push(v)")
        page.click(".sb-menu-version")
        page.wait("document.body.innerText.includes('未能取得有效的版本信息')")
        assert not page.js("window.alerts.length")


def test_floating_controls_leave_keys_accessible(page):
    key = "ivyea-agent-fab-pos"
    page.call("Page.addScriptToEvaluateOnNewDocument", source=f"""
      localStorage.setItem('ivyea-ops-terminal-current-session','__legacy_ttyd__')
      localStorage.setItem('{key}',JSON.stringify({{x:311,y:136}}))
      window.__qaLegacyState='active'
    """)
    page.goto("/terminal", 374, "&qaLegacy=1", theme="zhumo-light", height=690)
    page.wait("document.querySelector('.tt-key') && document.querySelector('.qfab')")
    for state in ("initial","sheet","closed"):
        if state=="sheet":
            page.click(".terminal-unified-chip:last-of-type")
            page.wait("document.querySelector('.terminal-mobile-sheet')")
        if state=="closed":
            page.click(".terminal-sheet-backdrop")
            page.wait("!document.querySelector('.terminal-mobile-sheet')")
        controls = ".ivyea-agent-fab,.qfab" + ("" if state=="sheet" else ",.tt-key")
        inspect_page(page, "terminal-"+state, controls)
        assert page.js("!document.querySelector('[data-yield-control]')")
        assert page.js(f"JSON.parse(localStorage.getItem('{key}')).y===136")
    page.js("document.querySelector('.qfab').click()")
    page.wait("document.querySelector('.qfab.on')")
    page.click(".qfab")
    # 真正移动后才写回坐标，且从可见位置起拖。
    origin = page.js("""(()=>{const r=document.querySelector('.ivyea-agent-fab').getBoundingClientRect()
          return [r.x+r.width/2,r.y+r.height/2]})()""")
    for kind,dy in [("mousePressed",0),("mouseMoved",20),("mouseMoved",248),("mouseReleased",248)]:
        page.call("Input.dispatchMouseEvent", type=kind, x=origin[0], y=origin[1]+dy, button="left",
                  buttons=0 if kind=="mouseReleased" else 1, clickCount=1)
    page.wait(f"JSON.parse(localStorage.getItem('{key}')).y>200")
    assert page.js("document.querySelector('.ivyea-agent-fab').getBoundingClientRect().top<300")
    assert not page.errors
