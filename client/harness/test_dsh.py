"""全局智能体和任务台的原生会话入口。运行真实组件，仅使用合成的本地响应。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page

ROW = '.agx-row[data-agent="dsh"]'
NATIVE = "01234567-89ab-4def-8012-3456789abcde"
SNAPSHOT = """
window.currentAgent="ivyea";
window.dshState="ready";
window.requests=[];
window.__threadSnapshot=window.__metricSnapshot=async(url,p,c)=>{
  const label="DeepSeek Harness (DSH)";
  const session_hint="持久对话保存在运行 Ops 的电脑上。用同一系统账号和 DSH_HOME 打开 DSH，回复结束后刷新会话列表查看。";
  const caps={text:true,tools:true,sessions:true,vision:false,model_override:true,native_console:false,
              native_text_chat:true,transient_shared:true};
  const rows=()=>[
    {id:"ivyea",label:"IvyeaAgent",installed:true,ready:true,capabilities:{builtin_shared:true,native_console:true}},
    {id:"dsh",label,installed:window.dshState!=="missing",ready:window.dshState==="ready",
      version:window.dshState==="missing"?"":"0.3.0-rc.2",model:"",shared_layer:false,capabilities:caps,session_hint,
      logged_in:null,notice:"已检测到本机配置，登录有效性以模型实测为准。",
      problem:window.dshState==="missing"?"DSH 0.2.0 缺少所需的工具隔离。":"未完成本机配置",
      fix:window.dshState==="missing"?"请在运行 Ops 的电脑上更新 dsh":"在同一账号下配置 dsh"},
  ].map(r=>({...r,selected:window.currentAgent===r.id}));
  const overview=()=>({current:window.currentAgent,items:rows(),vision:{kind:"none",label:"未配置看图模型"}});
  const body=typeof c.data==="string" ? JSON.parse(c.data) : c.data;
  window.requests.push({url,p,body});
  if(url==="/global-agent"){
    if(p.fresh)await new Promise(r=>setTimeout(r,250));
    return overview();
  }
  if(url==="/global-agent/select"){
    window.currentAgent=body.agent;
    return {selected:body.agent,shared_layer:{connected:false,transient:true},overview:overview()};
  }
  if(url==="/connections/ai/check")return {id:"ai",name:"全局智能体",state:"ok",summary:label,checked_at:1};
  if(url==="/ivyea-agent/chat/sessions")return {ok:true,sessions:[{id:"ext-sample",title:"示例会话",turns:2}]};
  if(url==="/bots/roster")return {bots:[{id:"dsh",engine:"dsh",label,kind:"agent",ready:true,caps,
    primary:true,role:"",enabled:true,busy:0,doing:[],memory:0}]};
  if(url==="/ivyea-agent/console/agent" && (p.session_id || window.currentAgent==="dsh")){
    return {agent:"dsh",label,chip:label,display:label,ready:true,per_turn_model:false,
      tuning:{current:"",models:{},levels:["low","high","max"]},capabilities:caps,session_hint,
      native_session_id:p.session_id==="ext-sample" || (p.session_id==="ext-turn" && window.turnDone)
        ? "01234567-89ab-4def-8012-3456789abcde" : undefined};
  }
};
"""


@pytest.mark.parametrize("width", [390, 1440])
def test_dsh_global_selection(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT)
    page.goto("/hub-settings", width, theme="zhumo-light")
    page.click(".cnx-grid button.cnx-card:first-child")
    page.wait(f"document.querySelector('{ROW} img')?.naturalWidth>0")
    page.click(ROW + ' [data-act="select"]')
    page.wait(f"document.querySelector('{ROW}.is-on') && !document.querySelector('.agx-head > .agx-link:disabled')")
    page.wait("document.querySelector('.cnx-card-line')?.innerText.includes('DeepSeek Harness')")
    assert page.js(f"""(()=>{{const el=document.querySelector('{ROW}');
      return el.innerText.includes('v0.3.0-rc.2') && el.innerText.includes('按轮接入') && el.innerText.includes('登录有效性以模型实测为准') &&
        el.innerText.includes("DSH_HOME") && !el.querySelector('[data-act="connect"],[data-act="disconnect"]') &&
        !document.querySelector('.agx-notice').innerText.includes('未接入') &&
        !window.requests.some(r=>/dsh\\/(shared|connect|disconnect)/.test(r.url))
    }})()""")
    page.click(ROW + ' [data-act="probe"]')
    page.wait(f"document.querySelector('{ROW} .agx-probe')?.innerText.includes('通过')")
    assert page.js("window.requests.some(r=>r.url==='/global-agent/dsh/probe' && r.body.vision===false)")
    page.capture("dsh-selected-"+str(width), ".agx-list")
    page.click("#agent-models .hsf-hd")
    page.wait("document.querySelector('.agx-model')?.innerText.includes('DeepSeek Harness')")
    page.click("#ops-paths .hsf-hd")
    page.wait("document.querySelector('#ops-paths input[placeholder*=dsh]')")
    assert page.js("document.querySelector('#ops-paths').innerText.includes('dsh 会话目录（用量统计）')")
    assert not page.errors, page.errors


def test_dsh_recheck(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT+'window.dshState="missing";')
    page.goto("/hub-settings", 320)
    page.click(".cnx-grid button.cnx-card:first-child")
    page.wait(f"document.querySelector('{ROW}.is-missing')")
    assert not page.js(f"!!document.querySelector('{ROW} button')")
    assert page.js(f"document.querySelector('{ROW}').innerText.includes('0.2.0 缺少所需的工具隔离')")
    page.js("window.dshState='unready'")
    page.click(".agx-head > .agx-link")
    page.wait(f"document.querySelector('{ROW} .agx-bad')?.innerText.includes('未完成本机配置')")
    page.capture("dsh-unready", ".agx-list")
    page.js("window.dshState='ready'")
    page.click(".agx-head > .agx-link")
    page.wait(f"document.querySelector('{ROW} .agx-ok')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_dsh_native_conversation(page, width):
    # 已有会话跟随原智能体。全局已经切回其他家。
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT)
    page.goto("/console", width, "&session=ext-sample", theme="zhumo-light")
    page.wait("document.querySelector('.cc-native-session')?.innerText.includes('DeepSeek Harness')")
    page.capture("dsh-conversation-"+str(width), ".cc-native-session")
    page.js("Object.defineProperty(navigator,'clipboard',{value:{writeText:async id=>{window.copied=id}}})")
    page.click(".cc-native-session")
    page.capture("dsh-native-"+str(width), ".cc-native-info")
    assert page.js("document.querySelector('.cc-native-info code').textContent") == NATIVE
    assert page.js("document.querySelector('.cc-native-info').innerText.includes('DSH_HOME')")
    page.click(".cc-native-info .pop-act")
    assert page.js("window.copied") == NATIVE
    assert not page.js(f"JSON.stringify(window.requests).includes('{NATIVE}')")
    assert not page.errors, page.errors


def test_dsh_first_turn_binding(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT+'window.currentAgent="dsh";')
    page.goto("/console", 390)
    page.wait("document.querySelector('.cc-chip-model')?.innerText.includes('DeepSeek Harness')")
    assert not page.js("!!document.querySelector('.cc-native-session')")
    page.js(r"""(()=>{
      const original=window.fetch;
      window.fetch=async(url,options)=>{
        if(!String(url).includes('/ivyea-agent/chat/stream'))return original(url,options);
        window.payload=JSON.parse(options.body);
        const enc=new TextEncoder();
        return new Response(new ReadableStream({async start(ctrl){
          const send=(ev,obj)=>ctrl.enqueue(enc.encode("event: "+ev+"\ndata: "+JSON.stringify(obj)+"\n\n"));
          send("start",{session_id:"ext-turn",read_only:true});
          await new Promise(r=>setTimeout(r,700));
          send("token",{text:"示例答复"});
          window.turnDone=true;
          send("final",{session_id:"ext-turn"});
          ctrl.close();
        }}),{headers:{"content-type":"text/event-stream"}});
      };
    })()""")
    digital.enter(page, ".cc-composer textarea", "只回复示例")
    page.click(".cc-composer .cc-send")
    page.wait("document.querySelector('.cc-native-session')")
    assert page.js("window.requests.filter(r=>r.p.session_id==='ext-turn' && r.url.endsWith('/console/agent')).length") >= 2
    assert not page.js("!!(window.payload.native_session_id || window.payload.model || window.payload.session_id)")
    assert not page.errors, page.errors


def test_dsh_dock_keeps_history_owner(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT)
    page.goto("/hub-settings", 390)
    page.click(".ivyea-agent-fab")
    page.click('.ivyea-agent-head-actions [aria-label="历史会话"]')
    page.click(".ivyea-agent-history-item")
    page.wait("document.querySelector('.ivyea-agent-sub')?.innerText.includes('DeepSeek Harness (DSH)')")
    page.wait("document.querySelector('.ivyea-agent-panel .cc-native-session')")
    page.click('.ivyea-agent-head-actions [aria-label="新对话"]')
    page.wait("document.querySelector('.ivyea-agent-panel .cc-hero')")
    assert not page.js("!!document.querySelector('.cc-native-session')")
    assert not page.errors, page.errors


def test_dsh_team(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT)
    page.goto("/bots", 390, "&tab=team", theme="zhumo-light")
    page.wait("document.querySelector('.bw-who-row')?.innerText.includes('DeepSeek Harness (DSH)')")
    page.capture("dsh-team", ".bw-who-row")
    assert page.js("""(()=>{const name=document.querySelector('.bw-who-hd > b');
      return name.scrollWidth<=name.clientWidth+1 && name.scrollHeight<=name.clientHeight+1})()""")
    # Vite 会把小图嵌成 data URI。检查实际解码的 SVG，覆盖文件和内嵌两种发布方式。
    page.wait("document.querySelector('.bw-who-row .bw-mark img')?.naturalWidth>0")
    logo = page.js("""(async()=>{
      const img=document.querySelector('.bw-who-row .bw-mark img');
      const svg=await (await fetch(img.currentSrc)).text();
      const doc=new DOMParser().parseFromString(svg,'image/svg+xml');
      return {src:img.currentSrc.slice(0,72),title:doc.querySelector('title')?.textContent,
        width:img.getBoundingClientRect().width, paths:doc.querySelectorAll('path').length};
    })()""")
    print("dsh-team logo", logo)
    assert logo["title"] == "DeepSeek" and logo["paths"] and logo["width"] > 0, logo
    assert not page.errors, page.errors
