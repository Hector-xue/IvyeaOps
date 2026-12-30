"""用合成报表验证我的店铺金额口径、图表刻度和触屏布局。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page

SNAPSHOTS = """
window.reads=[];
window.__metricSnapshot=async(url,p)=>{
  if(url==='/data-sources/lingxing-boards/profit'){
    const stores=[{sid:1,store:"合成甲",currency:"USD",profit:80,asins:2},
                  {sid:2,store:"合成乙",currency:"USD",profit:-40,asins:1},
                  {sid:3,store:"合成丙",currency:"EUR",profit:8,asins:1},
                  {sid:4,store:"合成丁",currency:"EUR",profit:null,asins:1}];
    return {stores,rows:stores.map((s,i)=>({...s,asin:'B0DEMO000'+i})),
      summary:{asins:5,losing:1,stores:4},stale:"",days:7,window:"合成一周"};
  }
  if(url==='/data-sources/lingxing-boards/promo'){
    const dates=Array.from({length:7},(_,i)=>"2026-12-0"+(i+1));
    return {items:[],performance:{dates,currency:"CNY",pending:[dates[6]],covered:dates.slice(1),
      rows:dates.slice(1).map((day,i)=>({day,shop:"合成甲",asin:"B0DEMO0001",promotion_amount:i*10,
        promotion_discount:-i*2,promotion_volume:i,promotion_orders:i,amount:100}))}};
  }
  if(url==='/data-sources/lingxing-boards/ads' || url==='/cockpit/ads'){
    if(window.campaignError)throw {response:{status:window.campaignError,data:{detail:"活动清单暂不可用"}}};
    window.selectedAds=p;
    return {scope:{skipped:[]},by_store:[],by_campaign:[],totals:{},delta:{},anomalies:[]};
  }
  if(!url.startsWith("/bi/"))return;
  window.reads.push({url,...p});
  const web = p.source==="web";
  if(url==="/bi/status")return {business_end:"2026-12-07",currency:"CNY",
      ...(web?{source:"web",dates:["2026-12-03"]}:{scope_id:"synthetic-actor"})};
  if(url==="/bi/overview"){
    const days=Math.round((Date.parse(p.end)-Date.parse(p.start))/86400000)+1;
    return {source:web?"web":"api", start:p.start,end:p.end,currency:days===14?"EUR":"CNY",
      complete_days:1,days,series:[{synced_stores:1}],quality:"partial",
      totals:{spend:days===1?0:19.25,ad_sales_amount:days===1?null:89.5,amount:97865}};
  }
}
"""


def show(page, width, tab, source="web"):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS)
    page.goto("/store", width, f"&gw=shop&source={source}&tab={tab}", theme="zhumo-light",
              height=690 if width < 500 else 910)


@pytest.mark.parametrize("width", [320, 373, 1440])
def test_profit_sign_and_currency(page, width):
    show(page, width, "profit")
    page.wait("document.querySelectorAll('.pf-line').length===3")
    assert page.js("""[...document.querySelectorAll('.pf-line i')].map(i=>[i.style.left,i.style.width])""") == [
        ["50%", "50%"], ["25%", "25%"], ["50%", "50%"]]
    assert "1 项毛利或币种待核对" in page.js("document.querySelector('.pf-chart').innerText")
    page.capture(f"shop-profit-{width}", ".pf-chart")
    page.click(".pf-store:nth-child(2)")
    page.wait("document.querySelector('.pf-chart').innerText.includes('B0DEMO0001')")
    assert page.js("document.querySelectorAll('.pf-line').length") == 1
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [320, 373, 1440])
def test_promotion_zero_missing_and_signed(page, width):
    show(page, width, "promo")
    page.wait("document.querySelectorAll('.pr-spark button').length===7")
    assert page.js("""document.querySelector('.pr-spark button:disabled:not(:has(i))') &&
      document.querySelector('.pr-spark [data-sign="0"]') &&
      !!document.querySelector('.pr-spark [data-pending=true]')""")
    page.capture(f"shop-promo-{width}", ".pr-sales .dsx-stats")
    color = "getComputedStyle(document.querySelector('.pr-spark i[data-sign]:last-child').parentElement.parentElement).getPropertyValue('--pr-color')"
    before = page.js(color)
    page.click(".pr-trend .dsx-seg button:nth-child(2)")
    page.wait("""document.querySelector('.pr-spark i[data-sign="-1"]')""")
    assert before != page.js(color)
    page.click(".pr-spark button:last-child")
    page.wait("document.querySelector('.pr-trend').innerText.includes('-10 CNY')")
    assert "2026-12-07" in page.js("document.querySelector('.pr-trend').innerText")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width, source", [(320,"web"), (373,"web"), (1440,"web"), (373,"api")])
def test_ad_performance_is_separate_and_scoped(page, width, source):
    show(page, width, "ads", source)
    page.wait("document.querySelector('.ads-performance .ads-amounts')")
    text = page.js("document.querySelector('.ads-performance').innerText")
    assert all(v in text for v in ("19.25", "89.50", "CNY", "已确认 1/7 天", "2026-12-01 至 2026-12-07"))
    assert "97,865" not in text and not page.js("document.querySelector('.ads-row')")
    if source == "web":
        assert page.js("""selectedAds.revision && reads.every(p=>p.source==='web' &&
            p.revision===selectedAds.revision && !p.scope_id) && !window.__storeApis""")
    else:
        assert page.js("""reads.every(p=>!p.revision && !p.source) && reads.at(-1).scope_id==='synthetic-actor'""")
    assert page.js("reads.at(-1).report_currency==='CNY' && !reads.at(-1).sids && reads.at(-1).compare===false")
    page.capture(f"shop-ads-{source}-{width}", ".ads-performance")
    change = "[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText.trim()==='%s').click()"
    page.js(change % "昨天")
    page.wait("document.querySelector('.ads-performance .ads-amounts')?.innerText.includes('0.00')")
    assert "—" in page.js("document.querySelector('.ads-performance .ads-amounts').innerText")
    page.js(change % "近 14 天")
    page.wait("document.querySelector('.ads-performance')?.innerText.includes('无法核实')")
    assert not page.js("document.querySelector('.ads-performance .ads-amounts')")
    assert not page.errors, page.errors


def test_ad_compare_hidden_for_single_store_and_settlement(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS + """
    const previous=window.__metricSnapshot;
    window.__metricSnapshot=(url,p)=>{
      if(url!=="/data-sources/lingxing-boards/ads")return previous(url,p);
      window.selectedAds=p;
      const all=[{sid:11,store:"合成甲",currency:"USD"},{sid:22,store:"合成乙",currency:"USD"}];
      const stores=all.filter(s=>!p.sid || String(s.sid)===p.sid);
      const totals=!p.sid && p.report==="campaign"?{spend:32,sales:110}:{};
      return {scope:{skipped:[]},by_store:stores,by_campaign:[],totals,delta:{},anomalies:[]};
    }
    """)
    page.goto("/store", 373, "&gw=shop&source=web&tab=ads", theme="zhumo-light")
    page.wait("document.querySelector('.ads-board .dsx-stats')?.innerText.includes('110')")
    assert page.js("!reads.length")
    page.js("""[...document.querySelectorAll('.ads-board button')].find(b=>b.innerText.includes('对照经营分析')).click()""")
    page.wait("document.querySelector('.ads-performance .ads-amounts')")
    count = page.js("reads.length")
    page.click(".ads-toolbar .dsx-picker")
    page.js("""[...document.querySelectorAll('.ads-toolbar [role=option]')].find(b=>b.innerText.includes('合成甲')).click()""")
    page.wait("selectedAds.sid==='11' && document.querySelector('.ads-board').innerText.includes('没有活动明细')")
    assert not page.js("document.querySelector('.ads-performance')")
    page.js("""[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText.trim()==='商品广告').click()""")
    page.wait("selectedAds.report==='settlement' && document.querySelector('.ads-board').innerText.includes('没有商品广告明细')")
    page.click(".ads-toolbar .dsx-picker")
    page.click(".ads-toolbar [role=option]")
    page.wait("!selectedAds.sid && document.querySelector('.ads-board').innerText.includes('没有商品广告明细')")
    assert page.js("reads.length") == count
    assert not page.js("document.querySelector('.ads-performance')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("status", [400, 403, 409])
def test_campaign_config_error_and_auth(page, status):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=f"window.campaignError={status};")
    show(page, 373, "ads", "api")
    page.wait("document.querySelector('.ads-board')?.innerText.includes('活动清单暂不可用')")
    if status == 400:
        page.wait("document.querySelector('.ads-performance .ads-amounts')?.innerText.includes('89.50')")
    else:
        assert page.js("!reads.length && !document.querySelector('.ads-performance')")
    assert not page.errors, page.errors


def test_ad_performance_currency_with_recent_data(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOTS + """
      const previous=window.__metricSnapshot;
      window.__metricSnapshot=async(url,p)=>{
        const res=await previous(url,p);
        if(url==="/bi/status")res.currency_dates={CNY:["2026-11-01"],USD:["2026-12-03"]};
        if(url==="/bi/overview")res.currency=p.report_currency;
        return res;
      };
    """)
    page.goto("/store", 373, "&gw=shop&source=web&tab=ads", theme="zhumo-light")
    page.wait("document.querySelector('.ads-performance .ads-amounts')?.innerText.includes('USD')")
    assert page.js("reads.at(-1).report_currency==='USD'")
    assert not page.errors, page.errors
