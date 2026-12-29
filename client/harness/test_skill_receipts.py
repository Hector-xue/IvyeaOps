"""Skill receipts, with the actual harness UI and deterministic local responses."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import pytest
from playwright.sync_api import expect, sync_playwright

SETUP = r"""
window.requests = [];
window.actions = [];
for(const t of ["click","input","change","touchstart"]) addEventListener(t,e=>{
  const el=e.target.closest?.("button,input,textarea,select");
  if(!el || !e.isTrusted)return;
  const r=el.getBoundingClientRect();
  actions.push([t,el.type,el.title||el.placeholder||el.innerText,el.className,
    [r.x,r.y,r.width,r.height].map(Math.round)]);
},true);
window.runMode = "ok";
window.cases = [
  {id:"empty", status:"empty"}, {id:"bad",status:"error",error:"合成失败"},
  {id:"saved",status:"done"}, {id:"u",status:"pending"}
].map(x=>({...x,skill_name:"custom/qa",provider:"fixture",started_at:"12:01",
           params:{count:"8"},elapsed_s:1}));
const skill = {name:"custom/qa",category:"custom",icon:"Q",has_execution:true,pinned:true,
  sample_params:{count:"3"}, inputs:["number","date","textarea","boolean","file"].map((type,i)=>({
    name:i?type:"count",type,label:type,required:!i,placeholder:"qa-"+type,options:[],default:""
  }))};
window.__metricSnapshot=async(path,q,cfg)=>{
  if (!path.startsWith("/skill")) return;
  const data = cfg?.data ? JSON.parse(cfg.data) : {};
  requests.push([path,q,cfg?.method,data]);
  const fail = s=>{throw new Error(s)};
  if(path==="/skill-tools/list")return {tools:window.trashed?[]:[skill],categories:{custom:1}};
  if(path==="/skill-tools/pin"){
    if(!window.allowPin)return fail("固定失败");
    return {...skill,pinned:data.pinned};
  }
  if(path.startsWith("/skill/item/")){
    if(!window.allowTrash)return fail("移入回收站失败");
    window.trashed=true;return {id:"trash",original_name:skill.name};
  }
  if(path==="/skill-tools/runs"){
    if(window.readFails)return fail("历史刷新失败");
    return cases.slice();
  }
  if(path==="/skill-tools/runs/saved")return {...cases[2],output:"保存结果 81"};
  if(path==="/skill-tools/runs/bad")return fail("读取记录失败");
  if(path==="/skill-tools/runs/empty"){
    if(window.allowDelete){window.cases=cases.slice(1);return {ok:true}}
    return {ok:false};
  }
  if(path==="/skill/architect/plan"){
    if(!window.clarified){window.clarified=true;return {stage:"clarify",clarifications:[{question:"站点"}]}}
    return {stage:"plan",plan:{name:"draft",category:"demo",description_zh:"test",inputs:[]}};
  }
  if(path==="/skill/architect/generate")return {name:"qa",category:"custom",body:"fixture",
    frontmatter:{description:"QA"},preview:"fixture",validation:{ok:true,warnings:[]}};
  if(path==="/skill/item"){
    if(!window.approved)return fail("保存被拒");
    return {name:"custom/qa"};
  }
};
"""
STREAM = r"""
const original = window.fetch;
window.fetch = async (url,init)=>{
  if(url!=="/api/skill-tools/run")return original(url,init);
  const body=JSON.parse(init.body);
  requests.push([url,null,init.method,body]);
  const rows=[{type:"token",text:"合成产物 82",provider:"fixture"}];
  if(runMode==="slow")return await new Promise((_,reject)=>init.signal.addEventListener(
    "abort",()=>reject(new DOMException("abort","AbortError"))));
  if(runMode==="ok")rows.push({type:"done",provider:"fixture",run_id:"r82"});
  if(runMode==="fail")rows.push({type:"error",detail:"服务拒绝"});
  if(runMode==="empty")rows.splice(0,1,{type:"done",run_id:"r83"});
  return new Response(rows.map(x=>"data: "+JSON.stringify(x)+"\n\n").join(""),
    {headers:{"Content-Type":"text/event-stream"}});
};
"""


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as driver:
        with driver.chromium.launch(channel="chrome") as browser:
            yield browser


@pytest.fixture
def screen(chromium, request, tmp_path):
    width = getattr(request, "param", 1440)
    page = chromium.new_page(viewport={"width":width,"height":844},has_touch=width < 800,
                             is_mobile=width < 800, service_workers="block")
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror",lambda e:errors.append(str(e)))
    root = "http://127.0.0.1:5217/"
    page.route("**/*", lambda r:r.continue_() if r.request.url.startswith(root) else r.abort())
    page.add_init_script(r"""
    window.p5Routes=new Set();
    window.p5Hook=(_id,_name,fn)=>fn;
    window.touches=[];
    for(const t of ["click","input","change","touchstart","submit"]) addEventListener(t, e=>{
      if(!e.isTrusted)return;
      const el=e.target.closest?.("[data-p5],[data-p5c]");
      if(!el)return;
      const box=el.getBoundingClientRect();
      touches.push([el.dataset.p5||el.dataset.p5c,t,[box.x,box.y,box.width,box.height].map(Math.round)]);
    }, true);
    """)
    page.add_init_script(SETUP)
    create = request.node.name.startswith("test_create")
    dest = "/capabilities?tab=skills&seg=" + ("create" if create else "run&tool=custom%2Fqa")
    folder = Path(os.environ.get("QA_BROWSER_OUT",tmp_path))
    name = folder / request.node.name
    try:
        page.goto(root+"?"+urlencode({"r":dest,"t":"ivy-light"}))
        page.locator(".idx-input" if create else '[placeholder="qa-number"]').wait_for()
        page.evaluate("()=>{"+STREAM+"}")
        yield page
        assert not errors
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    finally:
        name.with_suffix(".json").write_text(json.dumps(page.evaluate(
            "({touches,requests,actions,body:document.body.innerText,width:innerWidth,scroll:document.documentElement.scrollWidth})"
        ),ensure_ascii=False,indent=1))
        page.screenshot(path=str(name)+".png",full_page=True)
        page.close()


def button(p,text):
    return p.get_by_role("button",name=text,exact=True)


def history(p):
    p.locator("button").filter(has_text="历史记录").filter(has_text="(4)").click()
    return p.locator("tr").filter(has_text="fixture")


def test_history_never_labels_unknown_or_empty_as_done(screen):
    rows = history(screen)
    expect(rows).to_have_count(4)
    for i,label in enumerate(["无输出","失败","完成","未确认"]):
        expect(rows.nth(i)).to_contain_text(label)
    assert sum("完成" in t for t in rows.all_inner_texts()) == 1


def test_delete_receipt_and_refresh_are_distinct(screen):
    p=screen
    rows=history(p)
    rows.first.get_by_text("删",exact=True).click()
    expect(p.get_by_text("未确认删除",exact=False)).to_be_visible()
    expect(rows).to_have_count(4)
    p.evaluate("window.allowDelete=window.readFails=true")
    rows.first.get_by_text("删",exact=True).click()
    expect(p.get_by_text("历史刷新失败",exact=False)).to_be_visible()
    expect(rows).to_have_count(3)
    assert p.evaluate("requests.filter(x=>x[0].endsWith('/empty')).length")==2


def test_pin_read_trash_feedback(screen):
    p=screen
    p.get_by_title("从侧边栏移除").click()
    expect(p.get_by_text("固定失败",exact=False)).to_be_visible()
    rows=history(p)
    rows.nth(2).get_by_text("查看").click()
    expect(p.get_by_text("保存结果 81")).to_be_visible()
    rows.nth(1).get_by_text("查看").click()
    expect(p.get_by_text("读取记录失败",exact=False)).to_be_visible()
    for ok in [False, True]:
        p.evaluate("v=>window.allowTrash=v",ok)
        button(p,"删除工具").click()
        button(p,"删除").last.click()
        if not ok:
            expect(p.get_by_text("移入回收站失败",exact=False)).to_be_visible()
    expect(p.locator('[placeholder="qa-number"]')).to_have_count(0)
    assert p.evaluate("requests.filter(x=>x[0]==='/skill-tools/pin').length")==1
    assert p.evaluate("window.trashed")


@pytest.mark.parametrize("mode,label",[("cut","未收到完成回执"),("empty","未返回内容"),
                                      ("slow","已停止接收"),("fail","服务拒绝")])
def test_partial_stream_not_exportable(screen,mode,label):
    p=screen
    p.evaluate("v=>window.runMode=v",mode)
    button(p,"填充示例").click()
    button(p,"▷ 执行").click()
    if mode=="slow":
        button(p,"停止").click()
    expect(p.get_by_text(label,exact=False)).to_be_visible()
    expect(button(p,"导出 .md")).to_have_count(0)
    assert p.evaluate("requests.filter(x=>x[0].endsWith('/run')).length")==1


@pytest.mark.parametrize("screen",[390,1440],indirect=True)
def test_run_and_reopen(screen):
    p=screen
    def use(el):
        el.tap() if p.viewport_size["width"]==390 else el.click()
    use(button(p,"▷ 执行"))
    expect(p.get_by_text("请填写必填参数",exact=False)).to_be_visible()
    use(button(p,"填充示例"))
    p.locator('input.inp[type=date]').fill("2026-12-22")
    p.get_by_placeholder("qa-textarea").fill("合成")
    use(p.locator('label input[type=checkbox]').last)
    p.locator('input[accept*="application/pdf"]').set_input_files(
        {"name":"case.pdf","mimeType":"application/pdf","buffer":b"%PDF-1.4\n%%EOF\n"})
    use(button(p,"移除"))
    use(button(p,"▷ 执行"))
    expect(p.get_by_text("合成产物 82")).to_be_visible()
    with p.expect_download() as download:
        use(button(p,"导出 .md"))
    assert download.value.path().read_text(encoding="utf-8-sig").strip()=="合成产物 82"
    rows=history(p)
    use(rows.nth(2).get_by_text("重跑"))
    p.wait_for_function("requests.filter(x=>x[0].endsWith('/run')).length===2")
    calls=p.evaluate("requests.filter(x=>x[0].endsWith('/run')).map(x=>x[3])")
    assert calls==[{"skill_name":"custom/qa","params":v} for v in [
        {"count":"3","textarea":"合成","date":"2026-12-22","boolean":"true","file":""},{"count":"8"}]]


def test_create_review_save_and_open(screen):
    p=screen
    p.locator(".idx-input").fill("生成合成报表")
    button(p,"生成 Skill").click()
    p.get_by_placeholder("你的回答…").fill("US")
    button(p,"✓ 提交回答，制定方案").click()
    fields=p.locator("input.market-query-input")
    for i,v in enumerate(["qa","custom","合成说明"]):
        fields.nth(i).fill(v)
    button(p,"+ 添加参数").click()
    button(p,"移除").click()
    button(p,"+ 添加参数").click()
    p.get_by_placeholder("name",exact=True).fill("period")
    p.get_by_placeholder("标签",exact=True).fill("期间")
    p.locator('label input[type=checkbox]').last.check()
    button(p,"🚀 确认并生成").click()
    button(p,"仅保存到 Skill 库").click()
    expect(p.get_by_text("保存被拒",exact=False)).to_be_visible()
    p.evaluate("window.approved=true")
    button(p,"🚀 保存并打开工具").click()
    expect(p.locator('[placeholder="qa-number"]')).to_be_visible()
    writes = p.evaluate("requests.filter(x=>x[0]==='/skill/item').map(x=>x[3])")
    assert len(writes)==2 and writes[0]==writes[1] and writes[1]["name"]=="custom/qa"
    assert writes[1]["body"]=="fixture"
    assert p.evaluate("requests.filter(x=>x[0].endsWith('/plan')).at(-1)[3].clarifications")=={"站点":"US"}
    plan=p.evaluate("requests.find(x=>x[0].endsWith('/generate'))[3].plan")
    assert [plan[k] for k in ("name","category","description_zh")]==["qa","custom","合成说明"]
    assert len(plan["inputs"])==1
    assert {k:plan["inputs"][0][k] for k in ("name","label","required")}==dict(name="period",label="期间",required=True)


def test_unpin_return_reopen(screen):
    p=screen
    p.evaluate("window.allowPin=true")
    p.get_by_title("从侧边栏移除").click()
    expect(p.get_by_title("固定到侧边栏")).to_be_visible()
    button(p,"← 返回").click()
    expect(p.locator(".skx-card")).to_have_count(1)
    expect(p.locator(".skx-pin")).to_have_count(0,timeout=1500)
    p.locator(".skx-card").click()
    expect(p.get_by_title("固定到侧边栏")).to_be_visible()
    assert p.evaluate("requests.filter(x=>x[0]==='/skill-tools/pin').map(x=>x[3])")==[
        {"skill_name":"custom/qa","pinned":False}]
