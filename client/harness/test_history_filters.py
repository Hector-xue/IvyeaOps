"""Date, source and currency filters, including old store bookmarks."""
import base64
import time

import pytest
import test_digital_employee as harness

capture_dir = harness.capture_dir
page = harness.page


@pytest.mark.parametrize("width", [390, 1280, 1366, 1440, 1920])
def test_history_filters(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
    window.__probe=[];
    window.__metricSnapshot=async(url,p)=>{
        if(url==='/bi/overview')window.__probe.push({...p});
    };
    """)
    page.goto("/bi", width, "&source=web&gw=shop")
    page.wait("document.querySelector('.bi-hero-num') && document.querySelector('.bi-money')")
    time.sleep(.5)
    layout = page.js("""(()=>{
        const root=document.querySelector('.bi-page .dsx-head-row');
        const items=[...root.querySelectorAll('.dsx-title,.dsx-tab,.dsx-picker,.stp-source,.wref-run,.wref-clock')];
        const boxes=items.map(e=>e.getBoundingClientRect());
        return {height:root.offsetHeight, cls:root.className, width:root.clientWidth,
          overlap:boxes.some((a,i)=>boxes.slice(i+1).some(b=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+1&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+1)),
          rows:Math.max(...boxes.map(b=>b.y+b.height/2))-Math.min(...boxes.map(b=>b.y+b.height/2)),
          overflow:document.documentElement.scrollWidth-innerWidth};
    })()""")
    print(width, layout, page.folder)
    (page.folder / f"history-{width}.png").write_bytes(base64.b64decode(
        page.call("Page.captureScreenshot", format="png")["data"]))
    assert layout["overflow"] <= 1 and not layout["overlap"]
    assert width < 1000 or layout["rows"] < 19
    page.click(".bi-page .dsx-range")
    page.wait("document.querySelectorAll('.dsx-range-presets button').length===9")
    assert page.js("document.querySelector('.dsx-range-pop').getBoundingClientRect().right<=innerWidth+1")
    page.click(".dsx-range-presets button:nth-child(3)")
    page.wait("__probe.some(p=>Date.parse(p.end)-Date.parse(p.start)===6*86400000)")
    page.js("let e=document.querySelector('.bi-money');e.value='JPY';e.dispatchEvent(new Event('change',{bubbles:true}))")
    page.wait("__probe.at(-1)?.currency==='JPY'")
    page.click(".dsx-range")
    page.click(".dsx-range-presets button:last-child")
    page.wait("!document.querySelector('.wref-run')")
    assert page.js("__refreshCommands.every(p=>!p.query || Date.parse(p.query.split('/')[1])-Date.parse(p.query.split('/')[0])<60*86400000)")
    assert not page.errors, page.errors


def test_history_store_switch_and_late_response(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
    window.__ledger=[];
    window.__metricSnapshot=async(url,p)=>{
      if(url==='/bi/status')return {business_end:'2024-03-01',currency:'CNY',targets:['JPY','USD'],
        stores:[{sid:1,name:'Demo',country:'US',today:'2024-03-02'}],progress:{running:false},connection:{ok:false},
        coverage:{stores:[],rows:10}};
      if(url!='/bi/overview')return;
      window.__ledger.push(p);
      const delay=p.start==='2024-02-24';
      if(delay)await new Promise(r=>setTimeout(r,1000));
      const amount=delay?119:207;
      return {currency:p.currency||'CNY',start:p.start,end:p.end,days:1,complete_days:1,
        series:[{day:p.end,complete:true,amount}],stores:[],totals:{amount}};
    }
    """)
    page.goto("/store", 1440, "&source=api&tab=history")
    page.wait("document.querySelector('.bi-hero-num')")
    assert page.js("""location.pathname==='/bi' && new URLSearchParams(location.search).get('source')==='api'
        && !document.querySelector('.home-cockpit') && !window.__storeApis""")
    for n in (3, 4):
        page.click(".bi-page .dsx-range")
        page.click(f".dsx-range-presets button:nth-child({n})")
        page.wait("window.__ledger.some(p=>p.start==='" + ("2024-02-24" if n==3 else "2024-02-17") + "')")
    time.sleep(1.2)
    assert page.js("document.querySelector('.bi-hero-num').innerText.includes('207')")
    assert not page.errors
