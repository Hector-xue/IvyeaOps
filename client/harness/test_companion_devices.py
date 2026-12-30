"""设备中心在真实浏览器中连接内存节点，不使用生产会话。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page

CLOSE = '.ivc-sheet [aria-label="关闭面板"]'
SEND = ".ivc-dispatch .primary"


def fill(page, selector, value):
    page.js(f"""(()=>{{
        const el=document.querySelector('{selector}');
        Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,'{value}');
        el.dispatchEvent(new Event('input',{{bubbles:true}}));
    }})()""")


@pytest.mark.parametrize("width", [374, 1280])
def test_computers(page, width):
    page.goto("/devices", width, "&ga=codex&multiDesk=1", theme="zhumo-light", height=810)
    page.wait("document.querySelectorAll('.ivc-pc').length===4")
    page.capture(f"devices-{width}", ".ivc-page")
    assert page.js(f"document.querySelector('{SEND}').disabled")
    page.click(".ivc-pc:nth-child(3)")
    page.wait("location.search.includes('node=n3')")
    assert page.js(f"document.querySelector('{SEND}').disabled")
    page.click(".ivc-pc:nth-child(4)")
    page.wait("document.querySelector('.ivc-dispatch small')?.innerText.includes('n4') && document.querySelector('.ivc-dispatch .primary:enabled')")
    page.click(SEND)
    page.wait("document.querySelector('.ivc-form select')?.value==='desk.ping'")
    assert page.js("document.querySelector('.ivc-form select').options.length===1")
    page.click(CLOSE)
    page.click(".ivc-pc:nth-child(2)")
    page.wait("location.search.includes('node=n2') && document.querySelector('.ivc-dispatch small')?.innerText.includes('n2')")
    page.js("Object.defineProperty(navigator,'onLine',{configurable:true,value:false});dispatchEvent(new Event('offline'))")
    page.wait(f"document.querySelector('{SEND}').disabled")
    page.js("delete navigator.onLine;dispatchEvent(new Event('online'))")
    page.wait(f"!document.querySelector('{SEND}').disabled")
    page.click(SEND)
    page.wait("document.querySelector('.ivc-sheet textarea')")
    fill(page, ".ivc-sheet textarea", "核对本周销售趋势，列出需要跟进的异常")
    page.click(".ivc-sheet .primary:enabled")
    page.wait("document.querySelector('.ivc-sheet')?.innerText.includes('核对派发目标')")
    page.capture(f"dispatch-{width}", ".ivc-sheet")
    page.click(".ivc-sheet .primary")
    page.wait("location.search.includes('node=n2') && location.search.includes('task=t_') && document.querySelector('.ivc-dest')?.innerText.includes('家中电脑')")
    page.click(CLOSE)
    page.wait("!document.querySelector('.ivc-sheet')")
    page.click(".ivc-reminder")
    page.wait("location.search.includes('node=n1') && document.querySelector('.ivc-decision')?.innerText.includes('12.50')")
    page.click(".ivc-decision .primary:enabled")
    page.wait("document.querySelector('.ivc-decision .primary')?.innerText.includes('确认同意这一步')")
    page.capture(f"approval-{width}", ".ivc-sheet")
    page.click(".ivc-decision .primary")
    page.wait("!document.querySelector('.ivc-decision') && !document.querySelector('.ivc-reminder')")
    page.wait("document.querySelector('.ivc-sheet').innerText.includes('等待原电脑领取')")
    page.click(CLOSE)
    page.wait("!document.querySelector('.ivc-sheet')")
    page.click(".ivc-page > header .ivc-btn")
    page.wait("document.querySelector('.ivc-pair input')")
    fill(page, ".ivc-pair input", "https://test:pass@ops.example.com")
    assert not page.js("!!document.querySelector('.ivc-qr')")
    fill(page, ".ivc-pair input", "https://ops.example.com")
    page.wait("document.querySelector('.ivc-qr')")
    page.capture(f"connect-{width}", ".ivc-sheet")
    page.click(CLOSE)
    assert not page.errors, page.errors


def test_first_use_and_permissions(page):
    page.goto("/devices", 320, "&noDesk=1", height=650)
    page.wait("document.querySelector('.ivc-onboard')")
    page.capture("first-use", ".ivc-page")
    page.goto("/devices", 360, "&as=user", height=680)
    page.wait("document.querySelector('.ivc-guide')")
    assert not page.js("!!document.querySelector('.ivc-pcs')")
    page.capture("limited", ".ivc-page")
    assert not page.errors, page.errors



def test_back_review_and_stop_without_native_confirm(page):
    page.goto("/devices", 360, "&ga=codex&multiDesk=1", theme="zhumo-light", height=660)
    page.wait("document.querySelectorAll('.ivc-pc').length===4",55)
    page.click(".ivc-pc:nth-child(2)")
    page.click(SEND + ":enabled")
    page.wait("document.querySelector('.ivc-sheet textarea')")
    fill(page, ".ivc-sheet textarea", "保留我的演练草稿")
    page.click(".ivc-sheet .primary")
    page.wait("document.querySelector('.ivc-sheet .ivc-note')")
    assert page.js("!dispatchEvent(new Event('ivyea:back',{cancelable:true}))")
    page.wait("document.querySelector('.ivc-sheet textarea')?.value==='保留我的演练草稿'")
    page.click(".ivc-sheet .primary:enabled")
    page.wait("document.querySelector('.ivc-sheet .ivc-note')")
    page.click(".ivc-sheet .primary:enabled")
    page.wait("document.querySelector('.ivc-task-control')")
    page.js("window.confirm=()=>{throw new Error('不应依赖浏览器原生弹框')}")
    page.click(".ivc-task-control")
    page.wait("document.querySelector('.ivc-verify-action')")
    page.capture("stop-task-360", ".ivc-sheet")
    page.click(".ivc-verify-action button:first-child")
    page.wait("document.querySelector('.ivc-task-control')")
    assert page.js("document.querySelector('.ivc-dest').innerText.includes('排队中')")
    page.click(".ivc-task-control")
    page.click(".ivc-verify-action .primary")
    page.wait("document.querySelector('.ivc-dest')?.innerText.includes('已取消')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width,height,kind", [(320,568,"mobile"),(844,390,"landscape"),(1280,800,"desktop")])
def test_compact_layout_and_actions(page,width,height,kind):
    page.goto("/devices",width,"&multiDesk=1&ga=codex",theme="zhumo-light",height=height)
    page.wait("document.querySelectorAll('.ivc-pc').length===4",55)
    assert page.js("""(()=>{
      const card=document.querySelector('.ivc-hero');
      const rects=[...card.querySelectorAll('a')].map(a=>a.getBoundingClientRect());
      return card.scrollWidth<=card.clientWidth+1 && rects.length===3 &&
        rects.every(r=>r.height>=39 && r.top===rects[0].top && r.right<=innerWidth-5)
    })()""")
    page.click(".ivc-pc:nth-child(4)")
    page.wait("document.querySelector('.ivc-dispatch')?.innerText.includes('仅可测连通')")
    page.click(".ivc-pc:nth-child(3)")
    page.wait("document.querySelector('.ivc-dispatch')?.innerText.includes('重连后可派发')")
    assert page.js("!!document.querySelector('.ivc-dispatch button:disabled')")
    if kind=="desktop":
        page.js("Object.defineProperty(navigator,'userAgent',{configurable:true,value:navigator.userAgent+' IvyeaOpsDesktop/1.0'})")
    page.click(".ivc-page > header .ivc-btn")
    page.wait("document.querySelector('.ivc-pair input')")
    fill(page,".ivc-pair input","https://my-office.example.com/devices?pair=1&alerts=1")
    page.wait("document.querySelector('.ivc-pair code')?.textContent==='https://my-office.example.com/devices'")
    if kind=="desktop":
        assert page.js("document.querySelector('.ivc-install').innerText.includes('Windows 工作区')")
    page.js("document.querySelector('dialog').scrollTop=1000")
    assert page.js("""(()=>{
      const dialog=document.querySelector('dialog');
      const rect=dialog.querySelector('header button').getBoundingClientRect();
      return dialog.scrollWidth<=dialog.clientWidth+1 && rect.top>=-1 && rect.bottom<innerHeight && rect.right<innerWidth
    })()""")
    page.capture("pair-scrolled-"+kind,".ivc-sheet")
    page.click(CLOSE)
    page.wait("!document.querySelector('dialog')")
    assert not page.errors,page.errors
