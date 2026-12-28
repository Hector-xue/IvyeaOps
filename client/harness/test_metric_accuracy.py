"""经营分析、店铺合成快照与真实 UI。复用独立 Chrome 及回环验证台。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


def init(page, script):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=script)


def read(page, selector):
    return page.js(f"document.querySelector('{selector}').innerText")


def tab(page, name):
    page.js(f"[...document.querySelectorAll('.dsx-tabs button')].find(e=>e.innerText.trim()==='{name}').click()")
    key = {"明细": "detail", "广告": "ads", "利润": "profit"}[name]
    # A previous tab can still have matching rows during a Router transition.
    page.wait(
        f"new URLSearchParams(location.search).get('tab') === '{key}' && "
        f"document.querySelector('.bi-page .dsx-tabs [aria-selected=true]')?.innerText.trim() === '{name}' && "
        "document.querySelector('.bi-scroll .bi-tbl tbody tr') && "
        f"('{key}' === 'detail' || document.querySelector('.bi-scroll .dsx-metric-value'))"
    )


def snapshot(page, name, width, selector):
    page.capture(f"{name}-{width}", selector)
    assert page.js("document.documentElement.scrollWidth<=innerWidth+1")
    assert not page.errors, page.errors


DAILY = """
window.__metricSnapshot=(url,p)=>{
  if(url==='/bi/status')return {
    business_end:'2026-11-30', enabled:true, connection:{ok:true}, progress:{running:false},
    stores:[{sid:1,name:'模拟甲',country:'JP'}], coverage:{rows:30,stores:[{last:'2026-11-30'}]},
    currency:'USD'
  };
  if(!['/bi/overview','/bi/table'].includes(url)) return;
  const days=p.start==='2026-11-24'?7:30;
  const ok=days===7;
  const known={amount:200,order_items:4,ad_sales_amount:80,predict_gross_profit:0,margin:0,
    spend:20,acos:.25,tacos:.1,roas:4};
  const missing_fields=ok?[]:['predict_gross_profit','spend'];
  const totals=ok?known:{...known,predict_gross_profit:null,margin:null,spend:null,acos:null,tacos:null,roas:null};
  const base={currency:'USD',start:p.start,end:p.end,days,complete_days:days,
    quality:'complete',metric_quality:ok?'complete':'partial',missing_fields};
  const item={...totals,store:'模拟甲',sid:1,country:'JP',asin:'B0DEMO0001',point_day:'2026-11-29',
    afn_fulfillable_quantity:0};
  if(url==='/bi/table')return {...base,rows:[item],total:1};
  const series=Array.from({length:days},(_,i)=>({
    ...known,amount:i===days-1?200:0,day:'2026-11-'+String(31-days+i).padStart(2,'0'),
    complete:true,synced_stores:1,margin:i===days-1?0:null,
    spend:i===days-1?20:0,ad_sales_amount:i===days-1?80:0,
    acos:i===days-1?.25:null,tacos:i===days-1?.1:null,roas:i===days-1?4:null,order_items:i===days-1?4:0,
    ...(!ok&&i===15?{spend:null,margin:null,predict_gross_profit:null}:{}),
  }));
  return {...base,series,totals,stores:[item]};
}
"""


@pytest.mark.parametrize("width", [1440, 390, 768])
def test_metric_coverage_and_recovery(page, width):
    init(page, DAILY)
    page.goto("/bi", width, "&source=api")
    page.wait("document.querySelector('.bi-hero-num')")
    assert "200.00" in read(page, ".bi-hero-num")
    assert "—" in read(page, ".bi-hero-subs")
    assert "字段不全" in read(page, ".bi-scroll")
    assert "订单项" in read(page, ".bi-hero-subs")
    assert "USD" in read(page, ".dsx-mboard-title")
    snapshot(page, "coverage", width, ".bi-hero")
    tab(page, "明细")
    page.wait("document.querySelector('.bi-tbl tbody tr')")
    assert "库存快照" in read(page, ".bi-scroll")
    assert "0（2026-11-29）" in read(page, ".bi-tbl tbody")
    tab(page, "广告")
    page.wait("document.querySelector('.bi-tbl tbody tr')")
    assert "—" in read(page, ".dsx-metric-value")
    assert "25.0%" not in read(page, ".dsx-mboard-rail")
    page.click(".dsx-range")
    page.click(".dsx-range-presets button:nth-child(3)")
    page.wait("document.querySelector('.dsx-metric-value')?.innerText.includes('20.00')")
    assert "字段不全" not in read(page, ".bi-scroll")
    for expected in ("25.0%", "10.0%", "4.00"):
        assert expected in read(page, ".dsx-mboard-rail")
    assert "25.0%" in read(page, ".bi-tbl tbody")
    snapshot(page, "recovered", width, ".dsx-mboard-chart")
    tab(page, "利润")
    page.wait("document.querySelector('.bi-tbl tbody tr')")
    assert "0.00" in read(page, ".dsx-metric-value")
    assert "0.0%" in read(page, ".dsx-mboard-rail")
    assert not page.js("document.querySelector('.lc-ghost')")
    assert "均为 0" in read(page, ".trendc")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_unpriced_store(page, width):
    init(page, """
    window.__metricSnapshot=(url,p)=>{
      const row={sid:5,store:'模拟甲',asin:'B0DEMO0002',currency:'',profit:null,sales:50,ads_cost:null};
      if(url==='/data-sources/lingxing-boards/profit')return {
        quality:'partial',note:'币种待核对，暂停计算毛利率',incomplete:1,
        stores:[{...row,asins:1}],summary:{asins:1,losing:0,stores:1},rows:[row],
        stale:'结算快照已过期',window:'2026-11-01 至 2026-11-07',days:7};
      if(url==='/data-sources/lingxing-reports/settlement')return {
        kind:'settlement',origin:'visible-grid',rows:[{...row,shop:row.store}],pages:1,fetched:1794096000};
    }
    """)
    page.goto("/store", width, "&gw=shop&source=web&tab=profit")
    page.wait("document.querySelector('.pf-store')")
    assert "币种待核对，暂停计算毛利率" in read(page, ".home-ops-scroll")
    assert "快照已过期" in read(page, ".home-ops-scroll")
    assert read(page, ".pf-store-v") == "—"
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.srep-scroll')")
    assert "50" in read(page, ".srep-scroll")
    assert "仅显示逐行金额" in read(page, ".srep")
    assert not page.js("document.querySelector('.srep-metrics')")
    snapshot(page, "store", width, ".home-ops-scroll")


@pytest.mark.parametrize("width", [1440, 390])
def test_store_currency_groups_and_ai_pause(page, width):
    init(page, """
    window.__metricSnapshot=(url,p)=>{
      const base={sid:5,store:'模拟甲',asin:'B0DEMO0005',margin:.2,target:{},anomalies:[]};
      const usd={...base,currency:'USD',sales:50,profit:10,spend:10,acos:.2,asins:1};
      const eur={...base,currency:'EUR',sales:100,profit:20,spend:30,acos:.3,asins:1};
      if(url==='/store/profit')return {
        quality:'complete',stores:[usd,eur],summary:{asins:2,losing:0,stores:1},
        rows:[usd,eur],stale:'',window:'近七日',days:7};
      if(url==='/data-sources/lingxing-boards/ads')return {
        quality:'complete',report:'campaign',mixed_currency:true,by_currency:{USD:usd,EUR:eur},
        scope:{skipped:[]},by_store:[usd,{...eur,sid:6}],by_campaign:[
        {...usd,campaign_id:'one',name:'模拟活动甲'},{...eur,sid:6,campaign_id:'two',name:'模拟活动乙'}],
        totals:{spend:null,sales:null,orders:8,acos:null},delta:{},anomalies:[]};
      if(url==='/data-sources/ad-advice')return {
        stale:true,quality:'partial',note:'币种未核实，暂停建议和工单',items:[],count:2,fetched:1794096000};
    }
    """)
    page.goto("/store", width, "&gw=shop&source=api&tab=profit")
    page.wait("document.querySelectorAll('.pf-store').length===2")
    page.click(".pf-store:first-child")
    assert page.js("document.querySelectorAll('.pf-store.on').length") == 1
    assert page.js("document.querySelectorAll('td.pf-location').length") == 1
    assert "USD" in read(page, ".pf-location")
    page.click(".pf-store:last-child")
    assert "EUR" in read(page, ".pf-location")
    page.goto("/store", width, "&gw=shop&source=web&tab=ads")
    page.wait("document.querySelector('.ads-row')")
    assert page.js("[...document.querySelectorAll('.ads-board .dsx-stat .dsx-metric-value')].slice(0,4).map(e=>e.innerText)") == ["—", "—", "8", "—"]
    for value in ("USD", "EUR", "20.00%", "30.00%"):
        assert value in read(page, ".ads-board")
    snapshot(page, "mixed", width, ".ads-board .dsx-stats")
    page.goto("/store", width, "&gw=shop&source=web&tab=ads&seg=suggest")
    page.wait("document.querySelector('.home-ops-scroll .dsx-notice.warn')")
    assert "币种未核实，暂停建议和工单" in read(page, ".home-ops-scroll")
    assert "数据超过 24 小时" not in read(page, ".home-ops-scroll")
    page.js("[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText==='AI 分析').click()")
    page.wait("document.querySelector('.ads-proof-tools button.primary:disabled')")
    assert not page.js("document.querySelector('.ads-pick')")
    snapshot(page, "pause", width, ".home-ops-scroll")


@pytest.mark.parametrize("width", [390, 1440])
def test_metric_card(page, width):
    init(page, """
    window.__metricCard={kind:'table',name:'bi_overview',title:'销售额 · 数据未齐',
      columns:[{key:'day',fmt:'day',label:'日期'},{key:'amount',fmt:'money',label:'销售额'}],
      rows:[{day:'2026-11-27',amount:120.25},{day:'2026-11-28'},{day:'2026-11-29',amount:0},
        {day:'2026-11-30',amount:200.33}],total:4,currency:'USD',chart:{type:'line',x:'day',y:['amount']}};
    """)
    page.goto("/console", width)
    digital.enter(page, ".cc-composer textarea", "核对销售额")
    page.click(".cc-composer .cc-send")
    page.wait("document.querySelector('.rc .lc-svg')")
    assert "数据未齐" in read(page, ".rc-hd")
    page.click(".rc-seg button:last-child")
    assert [v.replace(" USD", "") for v in page.js("[...document.querySelectorAll('.rc-t tbody td.num')].map(e=>e.innerText)")] == [
        "200.33", "0.00", "—", "120.25"]
    assert "USD" in read(page, ".rc")
    page.click(".rc-seg button:first-child")
    page.wait("document.querySelector('.rc .lc-svg .lc-grid')")
    page.js("""(()=>{const svg=document.querySelector('.rc .lc-svg'),grid=svg.querySelector('.lc-grid');
      const rect=grid.getBoundingClientRect();
      svg.dispatchEvent(new MouseEvent("mousemove",{bubbles:true, clientX:rect.x+rect.width/3}));
    })()""")
    page.wait("document.querySelector('.rc .trendc-tip-date')?.innerText.includes('11-28')")
    assert read(page, ".rc .trendc-tip-val") == "—"
    snapshot(page, "card", width, ".rc-hd")


@pytest.mark.parametrize("width", [390, 1440])
def test_missing_stock_not_zero(page, width):
    init(page, """
    window.__metricSnapshot=(url,p)=>{
      if(url!=='/data-sources/lingxing-boards/inventory')return;
      const row={sid:1,store:'虚构仓',status:'unknown',fulfillable:null,inbound:0,
        msku:'MISSING',asin:'B0DEMO0001',restock:null,dormant:false};
      return {quality:'partial',synced_at:'2026-11-28T11:00:00Z',stale:'',
        params:{warn_days:21,target_days:60},stores:[{sid:1,store:'虚构仓'}],
        rows:[row,{...row,msku:'ZERO',asin:'B0DEMO0002',fulfillable:0,inbound:null}],
        summary:{skus:2,out:0,low:0,excess:0,restock_skus:0,dormant:0}};
    }
    """)
    page.goto("/store", width, "&gw=shop&source=web&tab=inventory")
    page.wait("document.querySelectorAll('.inv-tbl tbody tr').length===2")
    assert "可售 —" in read(page, ".stock-count")
    assert "在途 —" in read(page, ".stock-count")
    assert page.js("[...document.querySelectorAll('.inv-tbl tbody td:nth-child(2)')].map(e=>e.innerText)") == ["—", "0"]
    assert page.js("document.querySelectorAll('.inv-tbl .inv-zero').length") == 1
    assert read(page, ".inv-tbl tbody").count("待核实") == 2
    assert "够用" not in read(page, ".inv-tbl tbody")
    assert "库存数据不完整" in read(page, ".home-ops-scroll")
    snapshot(page, "stock", width, ".home-ops-scroll")


HOURLY = """
window.__hourQueue=[];
window.__metricSnapshot=(url,p)=>{
  const rows=[
    {sid:11,store:'模拟甲',name:'甲活动',currency:'USD',marketplace:'US'},
    {sid:22,store:'模拟乙',name:'乙活动',currency:'CAD',marketplace:'CA'}
  ].map(r=>({...r,campaign_id:'117',spend:31,sales:62,orders:2,acos:.5,target:{},anomalies:[]}));
  if(url==='/cockpit/ads') {
    const active=rows.filter(r=>!p.sids||r.sid===Number(p.sids));
    return {scope:{skipped:[]},by_store:active,by_campaign:active,quality:'complete',
      totals:active.length===1?active[0]:{},delta:{},anomalies:[],errors:[]};
  }
  if(url==='/cockpit/ads/hourly')return new Promise((resolve,reject)=>{
    window.__hourQueue.push({sid:p.sid,id:p.campaign_ids,finish(mode){
      const row=rows.find(r=>r.sid===p.sid);
      const currency=row.currency;
      const campaign_id=p.campaign_ids;
      const result={sid:row.sid,date:row.sid===11?'2026-11-30':'2026-12-01',series:[],errors:[]};
      if(mode==='reject')return reject(new Error('旧请求已失效'));
      if(mode==='error')result.errors.push({campaign_id,error:'店铺授权无法确认'});
      else if(mode!=='empty')result.series.push({campaign_id,currency,points:[
        {hour:0,currency,spend_cumulative:0},
        {hour:2,currency:mode==='mixed'?'USD':currency,spend_cumulative:row.sid===11?10.45:20.15}
      ]});
      if(mode==='wrong')result.sid=11;
      resolve(result);
    }});
  });
};
"""


def finish_hour(page, index, mode="ok"):
    page.wait(f"window.__hourQueue.length>{index}")
    page.js(f"""(()=>{{
        window.__hourQueue[{index}].finish('{mode}');
        return new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))));
    }})()""")


def hover_hour(page, hour):
    page.js(f"""(()=>{{
      const svg=document.querySelector('.ads-hourly .lc-svg');
      const g=svg.querySelector('.lc-grid').getBoundingClientRect();
      svg.dispatchEvent(new MouseEvent('mousemove',{{bubbles:true,clientX:g.x+g.width*{hour}/23}}));
    }})()""")
    page.wait(f"document.querySelector('.ads-hourly .trendc-tip-date')?.innerText==='{hour:02d}时'")
    return read(page, ".ads-hourly .trendc-tip-val")


@pytest.mark.parametrize("width", [390, 1440])
def test_hourly_store_switch_late_reply_and_currency(page, width):
    init(page, HOURLY)
    page.goto("/store", width, "&gw=shop&source=api&tab=ads")
    page.wait("document.querySelectorAll('.ads-row').length===2")
    page.click(".ads-actions button")
    page.wait("window.__hourQueue.length===1")
    page.click(".ads-store-link[title=\"只看 模拟乙\"]")
    page.wait("document.querySelectorAll('.ads-row').length===1 && document.querySelector('.ads-row').innerText.includes('乙活动')")
    finish_hour(page, 0)
    assert not page.js("document.querySelector('.ads-hourly')")
    page.click(".ads-actions button")
    finish_hour(page, 1)
    assert page.js("window.__hourQueue.map(q=>[q.sid,q.id])") == [[11, "117"], [22, "117"]]
    page.wait("document.querySelector('.ads-hourly .lc-grid')")
    card = read(page, ".ads-hourly")
    for expected in ("模拟乙", "乙活动", "CAD", "2026-12-01"):
        assert expected in card
    for excluded in ("模拟甲", "甲活动", "USD", "2026-11-30"):
        assert excluded not in card
    assert hover_hour(page, 0) == "0 CAD"
    assert hover_hour(page, 1) == "—"
    assert hover_hour(page, 2) == "20.15 CAD"
    snapshot(page, "hourly", width, ".ads-hourly")


@pytest.mark.parametrize("width", [390, 1440])
def test_hourly_errors_and_recovery(page, width):
    init(page, HOURLY)
    page.goto("/store", width, "&gw=shop&source=api&tab=ads")
    page.wait("document.querySelectorAll('.ads-row').length===2")
    page.click(".ads-actions button")
    page.wait("window.__hourQueue.length===1")
    select = ".ads-row:last-child .ads-actions button"
    page.click(select)
    finish_hour(page, 1, "error")
    page.wait("document.querySelector('.ads-hourly .dsx-notice')")
    finish_hour(page, 0, "reject")
    assert "店铺授权无法确认" in read(page, ".ads-hourly")
    assert "这天没有小时数据" not in read(page, ".ads-hourly")
    assert "旧请求已失效" not in read(page, ".ads-board")
    snapshot(page, "hourly-warning", width, ".ads-hourly")
    for i, (mode, expected) in enumerate([
        ("mixed", "币种或金额无法核对"), ("wrong", "与所选店铺或活动不符"), ("empty", "这天没有小时数据"),
    ], 2):
        page.click(select)
        finish_hour(page, i, mode)
        page.wait(f"document.querySelector('.ads-hourly')?.innerText.includes('{expected}')")
        assert not page.js("document.querySelector('.ads-hourly .lc-svg')")
    page.click(select)
    finish_hour(page, 5)
    page.wait("document.querySelector('.ads-hourly .lc-grid')")
    assert "店铺授权无法确认" not in read(page, ".ads-hourly")
    assert hover_hour(page, 2) == "20.15 CAD"
    assert not page.errors, page.errors
