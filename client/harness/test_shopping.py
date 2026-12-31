"""合成的购物监测回归，只运行于 client/harness 的本地验证台。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page

MOCK = r"""
window.requests=[];
const settings={configured:true,env:false,balance:128,unit_cost:6,daily_limit:90,reserve:20,today:12,spent:36,sites:["US","JP"]};
const q={kind:"scene",mode:"natural",prompt:"What compact camera would work for a beginner who wants to take pictures in the yard?"};
let task={id:"task1",name:"合成相机 · 春季",brand:"Example",asin:"B000TEST00",site:"US",frequency:"off",version:1,questions:[q],repeats:3,facts:"",competitors:[]};
const extra=[];
const run={id:"batch1",task_id:task.id,status:"done",completed:3,total:3,failed:1,created:1709293000,spent:12,version:1};
const product={asin:"B000TEST02",title:"Synthetic compact mini camera",price:"19.99",rating:"4.2",reviews:"57",reason:"Easy controls",position:1};
const sample={...q,id:"synthetic1",asin:task.asin,site:"US",content:"Example is mentioned in the answer. The first card is a different product.",
  mention:true,position:null,cards:[product],version:1,ok:true,created:1709293010,cost:6};
const stats={valid:2,failed:1,hits:1,first:0,mentions:2,avg_position:2};
const control={...stats,hits:2,first:1,mentions:0};
const report={id:"synth-report",created:1709293050,version:1,report:"## 客观记录\n- **场景** 引用合成回答 [#synthetic1]\n\n![不可加载](https://invalid.example/remote)"};
window.__metricSnapshot=async (url,p,c)=>{
 if (!url.startsWith("/shopping/")) return;
 const body=typeof c.data==="string"?JSON.parse(c.data):c.data;
 window.requests.push({url,p,body});
 if(url==="/shopping/settings"||url==="/shopping/check")return settings;
 if(url==="/shopping/tasks"){
   if(body){if(!body.id){const added={...body,id:'task'+(extra.length+2),version:1};extra.push(added);return added;}task={...body,version:2};return task;}
   return {tasks:window.empty?extra:[task,...extra],active:null};
 }
 if(url==="/shopping/board"){
   if(p.mode==="control") await new Promise(resolve=>setTimeout(resolve,180));
   if(p.task_id!=="task1")return {summary:{valid:0,failed:0},by_mode:{},scenes:[],competitors:[],trend:[],runs:[],samples:[],total:0,page_size:20,spent:0,reports:[],changes:[]};
   const s=p.mode==="control"?control:stats;
   return {summary:s,by_mode:{natural:stats,control},scenes:[{...q,...s,mode:p.mode||"natural",competitors:[product.asin],change:"new"}],
      competitors:[{...product,own_card:{...product,asin:task.asin,position:2,price:"26.40"},count:1,prompts:[q.prompt],reasons:[product.reason],sample_ids:[sample.id]}],
      trend:[{...s,date:"2024-03-01"}],runs:[run],samples:[sample],total:1,page_size:20,spent:12,reports:[report],changes:[]};
 }
 if(url==="/shopping/samples/synthetic1")return {...sample,raw:{pointCost:6,data:{json:[{follow_up_questions:["What about battery life?"],sources:[{title:"Synthetic reference"}]}]}}};
 throw new Error("未授权调用 "+url);
};
"""


@pytest.mark.parametrize("width", [390, 1440])
def test_dashboard_drilldown_and_evidence(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
    page.goto("/shopping", width)
    page.wait("document.querySelector('.shp-scene')")
    page.capture(f"shopping-{width}", ".shp-body")
    assert page.js("[...document.querySelectorAll('.dsx-stats .dsx-metric-value')].map(e=>e.innerText)") == [
        "50%", "0%", "第 2 位", "100%",
    ]
    assert page.js("document.querySelector('.shp-explain').innerText.includes('本组 12 积分')")
    assert page.js("window.requests.some(r=>r.url==='/shopping/board'&&r.p.mode==='natural')")
    assert page.js("document.querySelector('.shp-explain').innerText.includes('至少推荐过一次')")
    assert page.js("parseFloat(getComputedStyle(document.querySelector('.shp-summary .dsx-stat')).paddingLeft)>=10")
    page.click(".shp-trend summary")
    page.wait("document.querySelector('.shp-trend[open] .lc-svg')")
    page.click(".shp-page .dsx-tab:nth-child(2)")
    page.wait("document.querySelector('.shp-side:nth-child(2)')?.innerText.includes('26.40')")
    assert page.js("document.querySelector('.shp-side').innerText.includes('19.99')")
    page.click(".shp-page .dsx-tab:first-child")
    page.click(".shp-run")
    page.wait("document.querySelector('.confirm-msg')?.innerText.includes('18 积分')")
    page.click(".confirm-foot button:first-child")
    assert not page.js("window.requests.some(r=>r.url==='/shopping/run')")
    page.click('.shp-mode[data-mode="control"]')
    page.wait("document.querySelector('.dsx-stats .dsx-metric-value')?.innerText==='100%'")
    page.click(".shp-expand")
    digital.enter(page, '.shp-filters [aria-label="问题类型"]', "budget")
    page.wait("window.requests.some(r=>r.p.kind==='budget'&&r.p.mode==='control')")
    page.click(".shp-filters .dsx-btn")
    page.click('.shp-mode[data-mode="natural"]')
    page.wait("document.querySelector('.dsx-stats .dsx-metric-value')?.innerText==='50%'")
    page.click(".shp-scene")
    page.wait("document.querySelector('.shp-answer')?.innerText.includes('商品卡未命中')")
    assert page.js("document.querySelector('.shp-answer').innerText.includes('正文提及品牌')")
    assert page.js("window.requests.some(r=>r.p.prompt&&r.p.mode==='natural')")
    page.click(".shp-inspect")
    page.wait("document.querySelector('.shp-product')?.innerText.includes('Easy controls')")
    page.capture(f"shopping-original-{width}", ".shp-detail")
    page.click(".shp-json summary")
    assert page.js("document.querySelector('.shp-json').innerText.includes('pointCost')")
    page.click(".app-dialog-close")
    page.click(".shp-page .dsx-tab:nth-child(3)")
    page.wait("document.querySelector('.shp-report .shp-link')")
    assert not page.js("document.querySelector('.shp-report img')")
    page.click(".shp-report .shp-link")
    page.wait("document.querySelector('.shp-detail')?.innerText.includes('battery life')")
    assert not page.errors, page.errors


def test_editor_and_settings(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
    page.goto("/shopping", 390)
    page.click(".shp-edit")
    page.click(".shp-bulk summary")
    digital.enter(page, ".shp-bulk textarea", "How about a tripod?\nWhat about video?")
    page.click(".shp-bulk .dsx-btn:first-child:enabled")
    page.wait("document.querySelector('.shp-save')?.innerText.includes('54 积分')")
    assert page.js("getComputedStyle(document.querySelector('.shp-save')).position==='static'")
    page.capture("shopping-edit", ".shp-editor")
    page.click(".shp-submit")
    page.wait("document.querySelector('.shp-meta')?.innerText.includes('v2')")
    assert page.js("window.requests.find(r=>r.url==='/shopping/tasks'&&r.body).body.frequency") == "off"
    page.click(".shp-page .dsx-head-actions button:first-child")
    page.wait("document.querySelector('.shp-settings input[type=password]')")
    assert page.js("document.querySelector('.shp-settings input[type=password]').value") == ""
    page.capture("shopping-settings", ".shp-settings")
    assert not page.errors, page.errors


def test_empty_no_automatic_calls(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK + "\nwindow.empty=true;")
    page.goto("/shopping", 390)
    page.wait("document.querySelector('.shp-body')?.innerText.includes('添加监测商品')")
    assert page.js("window.requests.every(r=>!r.body)")
    page.capture("shopping-first", ".shp-body")
    page.click(".shp-first")
    page.capture("shopping-add", ".shp-editor")
    digital.enter(page, ".sme-product", "https://www.amazon.co.jp/dp/B000TEST13?ref=abc")
    page.wait("document.querySelector('.sme-product')?.value==='B000TEST13'")
    digital.enter(page, ".sme-brand", "Sky")
    page.click(".shp-add")
    digital.enter(page, ".shp-question textarea", "テスト カメラ？")
    page.click(".shp-submit")
    page.wait("document.querySelector('.shp-switch')?.innerText.includes('B000TEST13')")
    assert page.js("window.requests.find(r=>r.body).body.site==='JP'")
    assert page.js("window.requests.filter(r=>r.body).every(r=>r.url==='/shopping/tasks'&&r.body.frequency==='off')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_multiproduct_reuse_never_collects(page, width):
    more = """
task.questions.push({...q,mode:'asin',kind:'accuracy',prompt:'Is B000TEST00 rechargeable?'});
task.facts='old product only';
task.competitors=['B000TEST11'];
task.frequency='weekly';
settings.daily_limit=0;
"""
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK + more)
    page.goto("/shopping", width)
    page.wait("document.querySelector('.shp-scene')")
    assert page.js("document.querySelector('.shp-run').disabled")
    page.click(".shp-reuse")
    digital.enter(page, '[aria-label="批量 ASIN"]', "B000TEST00 badid")
    assert page.js("document.querySelector('.shp-reuse-next').disabled")
    digital.enter(page, '[aria-label="批量 ASIN"]', "B000TEST00 B000TEST13, B000TEST14 b000test13")
    page.click(".shp-reuse-next")
    page.wait("document.querySelector('.shp-panel')?.innerText.includes('将添加 2 件')")
    page.capture(f"shopping-reuse-{width}", ".shp-panel")
    page.click(".shp-reuse-next")
    page.wait("document.querySelector('.shp-switch')?.innerText.includes('B000TEST13')")
    page.wait("document.querySelector('.shp-body')?.innerText.includes('问题已保存')")
    data = page.js("window.requests.filter(r=>r.body).map(r=>r.body)")
    assert [x["asin"] for x in data] == ["B000TEST13","B000TEST14"]
    for row in data:
        assert row["frequency"] == "off" and "id" not in row and "version" not in row
        assert not row["facts"] and not row["competitors"]
        assert len(row["questions"]) == 1 and row["questions"][0]["mode"]=="natural"
    page.click(".shp-switch")
    page.wait("document.querySelectorAll('.shp-pick').length===3")
    page.capture(f"shopping-products-{width}", ".shp-panel")
    digital.enter(page, '[aria-label="搜索监测商品"]', "test00")
    page.wait("document.querySelectorAll('.shp-pick').length===1")
    page.click(".shp-pick")
    page.wait("document.querySelector('.shp-scene')")
    assert page.js("document.querySelector('.shp-switch').innerText.includes('B000TEST00')")
    page.click(".shp-new")
    page.wait("document.querySelector('.sme-product')?.value===''")
    assert page.js("window.requests.every(r=>!r.body||r.url==='/shopping/tasks')")
    assert not page.errors, page.errors


def test_competitor_report_and_retest(page):
    extra = r"""
report.report="## 客观记录\n- 分组\n## 商品认知 · AI 核查线索\n- **待核实** 先确认配件  \n  回答「battery life」 [#synthetic1]\n## Listing 改动 · 待验证\n- **五点** 列出包装明细  \n  回答「battery life」 [#synthetic1]";
const old=window.__metricSnapshot;
window.__metricSnapshot=async (...args)=>{
  const r=await old(...args);
  if(args[0]==="/shopping/board") r.competitors.push({...r.competitors[0],asin:"B000TEST12",title:"Second",price:"9.88"});
  return r;
};
"""
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK+extra)
    page.goto("/shopping", 390)
    page.click(".shp-strip:nth-child(2)")
    page.wait("document.querySelector('.shp-side')?.innerText.includes('9.88')")
    assert page.js("document.querySelectorAll('.shp-compare').length===1")
    page.click(".shp-page .dsx-tab:nth-child(3)")
    page.wait("document.querySelector('.shp-copy-edit')")
    page.capture("shopping-listing", ".shp-report")
    page.click('.shp-report-tabs [data-group="diagnosis"]')
    page.wait("document.querySelector('.shp-report')?.innerText.includes('先确认配件')")
    page.click(".shp-page .dsx-tab:nth-child(4)")
    page.wait("document.querySelector('.shp-change-open')")
    assert not page.js("document.querySelector('.shp-change-form')")
    page.click(".shp-change-open")
    page.wait("document.querySelector('.shp-change-form')")
    assert page.js("window.requests.every(r=>!r.body)")
    assert not page.errors, page.errors
