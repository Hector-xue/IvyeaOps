"""使用合成快照验证管理员历史只读展示与权限变化。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


SNAPSHOTS = """
window.deniedReads=[];
window.mode="review";
window.__metricSnapshot=async(url,p,c)=>{
  const revision="0123456789abcdef";
  if (url.startsWith("/data-sources/") || url.startsWith("/bi/")){
    if (c.method!=="get" || ["/data-sources/refresh","/data-sources/ad-tasks",
        "/data-sources/ad-advice","/data-sources/operations/profile"].includes(url))window.deniedReads.push(url);
    if ((url.includes("/lingxing-boards/")||url.includes("/lingxing-reports/")||url.startsWith("/bi/"))
        && p.revision!==revision) window.deniedReads.push("wrong scope "+url);
  }
  if(url!=="/data-sources/lingxing-products")return;
  const retained=!!window.mode;
  return {account:{enabled:false,builtin:true,rev:revision,history_only:retained,
      history_reason:window.mode,source:"web:lingxing",retry_in:0,grant_state:retained?"paused":"disabled"},
    enabled:true,api_ready:true,sites:["US"],days:1,rows:retained?[{
      shop:"合成店铺",site:"US",asin:"B0DEMO0001",msku:"DEMO-TEST",price:15,
      units_30d:20,fba_available:40,fetched_at:"2024-02-29T00:00:00Z"}]:[]};
};
"""


def choose(page, root, label):
    page.js(f"""[...document.querySelectorAll('{root} button')]
        .find(e=>e.innerText.trim()==='{label}').click()""")


def readonly(page):
    assert page.js("window.deniedReads") == []
    assert page.js("""!window.__storeApis && !window.__refreshCommands &&
        !document.querySelector('.wref-run,.wref-clock,.stp-read,.stp-login,.stp-add,.ads-actions button,.srep-file')""")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_history_only_boards_and_disconnect(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS)
    page.goto("/store", width, "&gw=shop&source=web&tab=ads&seg=suggest")
    page.wait("document.querySelector('.ads-tbl')?.innerText.includes('桌面灯')")
    assert page.js("""document.querySelector('.home-ops-scroll').innerText.includes('权限待核对') &&
        !document.querySelector('.home-ops-scroll').innerText.includes('优化建议')""")
    page.capture("history-ads-"+str(width), ".home-ops-scroll")
    choose(page, ".ads-toolbar", "关键词投放")
    page.wait("document.querySelector('.ads-words')?.innerText.includes('reading light')")
    assert page.js("window.__reports.includes('keywords_7d')")
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.srep[data-kind=campaign]')")
    readonly(page)

    choose(page, ".dsx-tabs", "利润")
    page.wait("document.querySelector('.pf-store')")
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.srep-scroll tbody tr')")
    readonly(page)

    choose(page, ".dsx-tabs", "库存")
    page.wait("document.querySelector('.stock-more')")
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.stp-inventory')?.innerText.includes('DEMO-TEST')")
    readonly(page)

    choose(page, ".dsx-tabs", "促销")
    page.wait("document.querySelector('.pr-spark button')")
    choose(page, ".pr-sections", "活动日历")
    page.click(".pr-import summary")
    page.wait("document.querySelector('.srep[data-kind=promotion]')")
    readonly(page)

    choose(page, ".dsx-tabs", "工单")
    page.wait("document.querySelector('.home-ops-scroll')?.innerText.includes('工单已暂停')")
    readonly(page)
    assert page.js("!document.querySelector('.home-cockpit .dsx-tabs').innerText.includes('经营历史')")
    if width < 800:
        page.click('.topbar button[aria-label="打开侧边栏"]')
    page.click('a[href="/bi"]')
    page.wait("document.querySelector('.bi-hero-num')")
    assert page.js("window.__biCalls.every(p=>p.source==='web')")
    readonly(page)
    page.js("window.mode='';window.dispatchEvent(new Event('focus'))")
    page.wait("document.querySelector('.stp-login')")
    assert page.js("!document.querySelector('.bi-hero-num,.bi-money') && !window.deniedReads.length")
    assert not page.errors, page.errors


def test_expired_bi_local_rates(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS+"window.mode='expired';")
    page.goto("/bi", 1440, "&gw=shop&source=web")
    page.wait("document.querySelector('.bi-hero-num') && document.body.innerText.includes('登录过期')")
    page.js("""(()=>{const el=document.querySelector('.bi-money');
        el.value='JPY';el.dispatchEvent(new Event('change',{bubbles:true}))})()""")
    page.wait("window.__biCalls.some(p=>p.currency==='JPY' && p.source==='web')")
    assert page.js("![...document.querySelectorAll('button')].some(b=>b.innerText==='更新汇率') && document.body.innerText.includes('仅查本机历史')")
    readonly(page)


@pytest.mark.parametrize("route,width", [("/bi", 320), ("/bi", 374), ("/bi", 390), ("/bi", 1536), ("/bi", 1920),
                                        ("/store", 390), ("/store", 1440)])
def test_history_status_and_coverage_layout(page, route, width):
    import base64
    import time

    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS + """
        const accountSnapshot=window.__metricSnapshot;
        window.__metricSnapshot=async(url,p,c)=>{
          const account=await accountSnapshot(url,p,c);
          if(url==='/bi/status'){
            const dates=Array.from({length:15},(_,i)=>new Date(Date.UTC(2024,2,1-i)).toISOString().slice(0,10));
            return {source:'web',business_end:dates[0],dates,currency:'CNY',targets:['USD'],
              coverage:{rows:15,stores:[{sid:-22,first:dates[14],last:dates[0],synced_at:1709366400}]},
              stores:[{sid:-22,name:'演示店',country:'US'},{sid:-23,name:'示例店',country:'CA'}]};
          }
          if(url!=='/bi/overview')return account;
          const series=Array.from({length:30},(_,i)=>({
            day:new Date(Date.parse(p.start)+i*86400000).toISOString().slice(0,10),
            complete:i>=15,amount:i>=15?10:null,quality:i>=15?'complete':'missing',
            fetched:i>=15?1709366400:0,
          }));
          return {start:p.start,end:p.end,currency:'CNY',series,days:30,complete_days:15,
                  quality:'partial',totals:{amount:150},stores:[]};
        };
    """)
    page.goto(route, width, "&gw=shop&source=web"+("&tab=history" if route=="/store" else ""),
              theme="zhumo-light", height=844 if width < 800 else 879)
    page.wait("document.querySelector('.bi-hero-num') && document.body.innerText.includes('最近读取')")
    time.sleep(.5)
    (page.folder / f"bi-status-{route[1:]}-{width}.png").write_bytes(base64.b64decode(
        page.call("Page.captureScreenshot", format="png")["data"]))
    layout = page.js("""(()=>{
        const root=document.querySelector('.bi-page'), head=root.querySelector('.dsx-head-row');
        const link=root.querySelector('a[href="/warehouse?tab=health"]');
        const notice=link.closest('.dsx-notice'), stamp=notice.querySelector('time');
        const a=link.getBoundingClientRect(), b=stamp?.getBoundingClientRect();
        const state=[...document.querySelectorAll('.bi-evidence > span,.dsx-notice-text')]
            .find(el=>el.innerText.includes('权限待核对'));
        const box=state.getBoundingClientRect(), header=head.getBoundingClientRect();
        return {gap:Math.round(box.top-header.bottom), standalone:location.pathname==='/bi' &&
          !document.querySelector('.home-cockpit') && document.querySelectorAll('.content .dsx-head').length===1,
          separated:!!b && (b.top>=a.bottom+2 || a.top>=b.bottom+2 || b.left>=a.right+8 || a.left>=b.right+8),
          visible:!!state.closest('.bi-scroll') && box.left>=0 && box.right<=innerWidth+1,
          complete:notice.innerText.includes('15/30') && notice.innerText.includes('环比'),
          overflow:Math.max(document.documentElement.scrollWidth-innerWidth,notice.scrollWidth-notice.clientWidth)};
    })()""")
    print(width, route, layout)
    if width < 500:
        assert page.js("document.querySelector('.bi-hero-num').getBoundingClientRect().top < 500")
        assert page.js("document.querySelector('.bi-evidence').innerText.split('15/30').length===2")
        page.click(".bi-gap-dates summary")
        assert page.js("document.querySelectorAll('.bi-gap-dates[open] > div').length===15")
        page.click(".bi-gap-dates summary")
        page.click(".bi-warehouse-dates summary")
        assert page.js("document.querySelector('.bi-warehouse-dates').innerText.includes('2024-03-01')")
        page.click(".bi-warehouse-dates summary")
        page.click(".bi-evidence .dsx-notice.warn .report-hide")
        page.wait("!document.querySelector('.bi-coverage')")
        assert page.js("document.querySelector('.bi-evidence').innerText.includes('15/30')")
        page.click(".bi-evidence .report-restore")
        page.wait("document.querySelector('.bi-coverage')")
    assert page.js("document.querySelector('.bi-evidence').innerText.includes('已确认 15/30 天')")
    if width > 900:
        assert page.js("getComputedStyle(document.querySelector('.bi-page > .dsx-head')).position==='sticky'")
    assert layout["gap"] >= 6 and layout["visible"] and layout["standalone"], layout
    assert layout["separated"] and layout["complete"] and layout["overflow"] <= 1, layout
    readonly(page)


@pytest.mark.parametrize("width", [390, 1440])
def test_store_without_history(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS+"""
        localStorage.setItem('ivyea-ops-store-tab','history');
        sessionStorage.setItem('fixture-source','web');
    """)
    page.goto("/store", width, "&gw=shop", theme="zhumo-light")
    page.wait("document.querySelector('.home-cockpit .dsx-tabs .dsx-tab.on')")
    assert page.js("""[...document.querySelectorAll('.home-cockpit > .dsx-head .dsx-tab')]
        .map(b=>b.innerText.trim())""") == ["广告", "利润", "库存", "促销", "工单"]
    page.wait("document.querySelector('.ads-tbl') && new URLSearchParams(location.search).get('tab')==='ads'")
    assert page.js("""localStorage.getItem('ivyea-ops-store-tab')==='ads' &&
        !document.querySelector('.bi-page') && !window.__biCalls""")
    page.capture("store-five-"+str(width), ".home-cockpit > .dsx-head .dsx-title")
    readonly(page)


@pytest.mark.parametrize("entry", ["/store", "/dashboard"])
def test_old_history_detail_link(page, entry):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS+"""
        sessionStorage.setItem('fixture-source','api');
        localStorage.setItem('ivyea-ops-store-tab','inventory');
    """)
    page.goto(entry+"%23detail", 1440, "&gw=shop&source=web&tab=history&section=detail&q=B0DEMO0001")
    page.wait("document.querySelector('.bi-page .bi-money')")
    assert page.js("""(()=>{
        const p=new URLSearchParams(location.search);
        return location.pathname==='/bi' && location.hash==='#detail' && p.get('tab')==='detail' &&
            !p.has('section') && p.get('source')==='web' && p.get('q')==='B0DEMO0001' &&
            !document.querySelector('.home-cockpit') && localStorage.getItem('ivyea-ops-store-tab')==='inventory' &&
            sessionStorage.getItem('fixture-source')==='api';
    })()""")
    page.wait("window.__biCalls.some(p=>p.path==='/bi/table' && p.source==='web' && p.q==='B0DEMO0001')")
    readonly(page)


def test_history_tool_link_and_non_admin(page):
    page.goto("/store", 1440, "&gw=shop&panel=config&tab=history&section=ads")
    page.wait("document.querySelector('.app-dialog-close')")
    assert page.js("""location.pathname==='/store' && !location.search.includes('history') &&
        !location.search.includes('section=') && !window.__biCalls""")
    assert not page.errors
    page.goto("/store", 390, "&as=user&tab=history&source=web")
    page.wait("location.pathname==='/dashboard' && document.querySelector('.content')")
    assert page.js("!window.__storeApis && !window.__biCalls && !document.querySelector('.bi-page')")
    assert not page.errors
