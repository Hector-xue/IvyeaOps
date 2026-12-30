"""用验证台延迟来源保存，确保已离开的页面不会覆盖新的侧栏选择。"""
import base64
import time

import pytest

import test_digital_employee as digital
from test_local_history import SNAPSHOTS

capture_dir = digital.capture_dir
page = digital.page


def click_visible(page, selector):
    page.wait(f"document.querySelector('{selector}')")
    xy = page.js("""(async () => {
      const el = document.querySelector('%s')
      el.scrollIntoView({block:'center',behavior:'instant'})
      await new Promise(resolve=>setTimeout(resolve,300))
      const b=el.getBoundingClientRect(), x=b.left+b.width/2, y=b.top+b.height/2
      return el.contains(document.elementFromPoint(x,y)) ? [x,y] : []
    })()""" % selector)
    assert xy, selector
    for kind in ["mousePressed", "mouseReleased"]:
        page.call("Input.dispatchMouseEvent", type=kind, x=xy[0], y=xy[1], button="left", clickCount=1)


@pytest.mark.parametrize("width", [374, 1440])
def test_sidebar_after_slow_save(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      window.__metricSnapshot=async (url,params,config)=>{
        if(url==='/data-sources/store-preference' && config.method==='post')
          return new Promise(resolve=>window.finishSaving=()=>resolve({ok:true}))
      }
      window.addEventListener('store-preference',()=>window.saved=true)
    """)
    page.goto("/bi", width, "&gw=shop&source=web", theme="zhumo-light", height=720)
    page.wait("document.querySelector('.bi-hero-num')")
    click_visible(page, ".stp-source button:last-child")
    page.wait("!!window.finishSaving")
    for path,sel in [("/dashboard",".home-market"),("/store",".home-ops-scroll"),
                     ("/console",".cc-hero"),("/bi",".bi-page")]:
        if width < 900:
            click_visible(page, 'button[aria-label="打开侧边栏"]')
        click_visible(page, f'aside.sb a[href="{path}"]')
        page.wait(f"location.pathname==='{path}' && document.querySelector('{sel}')")
        if path=="/dashboard":
            page.js("window.finishSaving()")
            page.wait("window.saved")
            time.sleep(.5)
            assert page.js("location.pathname==='/dashboard' && !!document.querySelector('.home-market')")
        assert not page.errors, page.errors


@pytest.mark.parametrize("route, selector", [
    ("/bi", ".bi-history-status"),
    ("/store", ".home-ops-scroll > .dsx-notice.warn"),
])
def test_hide_history_reminders(page, route, selector):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS)
    def visit():
        page.goto(route, 374, "&gw=shop&source=web", theme="zhumo-light", height=720)
        page.wait("document.querySelector('.bi-hero-num,.ads-board')")
    visit()
    click_visible(page, selector+" .report-hide")
    page.wait(f"!document.querySelector('{selector}')")
    if route == "/bi":
        click_visible(page, ".bi-evidence .dsx-notice.warn .report-hide")
        page.wait("!document.querySelector('.bi-coverage')")
    visit()
    page.wait("document.querySelector('.report-restore')")
    assert not page.js(f"!!document.querySelector('{selector}')")
    if route == "/bi":
        assert not page.js("document.querySelector('.bi-evidence .dsx-notice.warn')")
    time.sleep(.4)
    (page.folder / ("hidden-"+route[1:]+".png")).write_bytes(base64.b64decode(
        page.call("Page.captureScreenshot", format="png")["data"]))
    page.js("window.mode='expired';window.dispatchEvent(new Event('focus'))")
    page.wait(f"document.querySelector('{selector}')?.innerText.includes('登录过期')")
    page.js("window.mode='review';window.dispatchEvent(new Event('focus'))")
    page.wait(f"!document.querySelector('{selector}')")
    click_visible(page, ".report-restore")
    page.wait(f"document.querySelector('{selector}')?.innerText.includes('权限待核对')")
    assert not page.errors, page.errors
