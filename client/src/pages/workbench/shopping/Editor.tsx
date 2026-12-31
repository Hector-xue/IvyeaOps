import { useEffect, useRef, useState } from "react";
import { fetchWatchSnapshots, type WatchSnapshot } from "../../../api/home";
import { frequencyLabels, kindLabels, modeLabels, shopping, type Draft, type Question, type Settings, type Task } from "../../../api/shopping";
import { Button, Card, Notice, Pill } from "../../../components/ds";
import Flag from "../../../components/Flag";
import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { useConfirm } from "../../../components/ConfirmDialog";
import { getDataSource } from "../../../lib/dataSource";
import { errText } from "../../../lib/errText";
import { openSettings } from "../../../lib/settingsNav";
import { options } from "./format";
import "./editor.css";

const blank: Question = {kind:"category",mode:"natural",prompt:""};
const validAsin = (v:string) => /^[A-Z0-9]{10}$/.test(v);
const list = (v:string) => [...new Set(v.toUpperCase().split(/[\s,，、;；]+/).filter(Boolean))];
const questionKey = (q:Question)=>[q.mode==="asin",q.prompt.trim().replace(/\s+/g," ").toLowerCase()].join(":");
const hints = {
  natural:"不点名商品，观察自然推荐",
  control:"改一个条件或指定竞品，单独对比",
  asin:"核实本品参数和配件，仅美国站",
};
const examples = {
  US:{natural:"Which trail camera would you recommend for beginners?",control:"Which waterproof trail camera would you recommend for beginners?",asin:"What’s included in the box?"},
  JP:{natural:"初心者にも使いやすいトレイルカメラはありますか？",control:"防水機能付きで初心者向けのトレイルカメラは？",asin:""},
};

export function draft(asin="", site="US", brand=""): Draft {
  return {name:"",asin,site,brand,facts:"",questions:[],repeats:1,frequency:"off",competitors:[]};
}

// 只解析本地可识别的商品链接。短链接不跟随跳转，其他站点不挪到默认站点。
function readProduct(input:string) {
  const value=input.trim();
  if(/^[a-z0-9]{0,10}$/i.test(value))return {asin:value.toUpperCase(),site:"",note:""};
  try {
    const url=new URL(/^https?:\/\//i.test(value)?value:"https://"+value);
    const site=/(^|\.)amazon\.com$/.test(url.hostname)?"US":/(^|\.)amazon\.(co\.)?jp$/.test(url.hostname)?"JP":"";
    const path=url.pathname.match(/\/(?:dp|gp\/product|gp\/aw\/d|exec\/obidos\/asin|product-reviews)\/([a-z0-9]{10})(?:\/|$)/i);
    const asin=(path?.[1]||url.searchParams.get("asin")||url.searchParams.get("ASIN")||"").toUpperCase();
    if(site&&validAsin(asin))return {asin,site,note:"已从链接识别商品和站点"};
  } catch { /* 粘贴不完整的地址时保留原文供修正。 */ }
  return {asin:value,site:"",note:"请输入一个 10 位 ASIN 或美国站、日本站的完整商品链接。"};
}

const watchBrand = (item?:WatchSnapshot) => typeof item?.metrics?.brand==="string"?item.metrics.brand.trim().slice(0,80):"";
const watchName = (item:WatchSnapshot) => String(item.label||item.metrics?.title||watchBrand(item)||"").slice(0,100);

function Budget({settings,count,repeats}:{settings?:Settings;count:number;repeats:number}) {
  const requests=count*repeats;
  const cost=settings?requests*settings.unit_cost:null;
  const allowance=settings?Math.max(settings.daily_limit-settings.today,0):0;
  const warning=!settings?"未读取到接口设置":!settings.configured?"尚未设置 API Key":
    settings.daily_limit===0?"每日预算为 0，采集已暂停":
    settings.warning||((cost??0)>allowance?"本轮超过今日剩余预算":
      settings.balance!=null&&settings.balance-settings.reserve<(cost??0)?"扣除保留积分后，当前余额不足":"");
  return <div className="sme-budget shp-stack">
    <div aria-live="polite" className="sme-total">
      <span>每轮预计</span>
      <strong>{cost??"—"} <span>积分</span></strong>
      <small>{count} 题 × 每题 {repeats} 次，共 {requests} 次请求</small>
    </div>
    {settings&&<small>今日预算剩余 {allowance} 积分{settings.balance!=null&&" · 余额 "+settings.balance+" 积分"}</small>}
    {warning&&<div className="sme-warning">{warning}。可以先保存任务。</div>}
    <button className="shp-link" type="button" onClick={()=>openSettings("pangolinfo")}>查看接口与预算设置</button>
  </div>;
}

function classify(q:Question,mode:Question["mode"]):Question {
  const kind=mode==="asin"?"accuracy":mode==="natural"&&["accuracy","compare"].includes(q.kind)?"category":q.kind;
  return {...q,mode,kind};
}

export default function Editor({initial, settings, onClose}: {
  initial:Draft; settings?:Settings; onClose:(task?:Task)=>void;
}) {
  const [task,set] = useState(initial);
  const [watch,setWatch] = useState<WatchSnapshot[]>([]);
  const [watchError,missing] = useState(false);
  const [note,notify] = useState("");
  const [advanced,expand] = useState(false);
  const [competitors,update] = useState(initial.competitors.join(", "));
  const [pending,wait] = useState("");
  const [error,fail] = useState("");
  const [where,locate] = useState("");
  const [bulk,setBulk] = useState("");
  const [batch,toggle] = useState(false);
  const [pattern,choose] = useState(blank);
  const [selected,select] = useState<number[]>([]);
  const confirm = useConfirm();
  const form=useRef<HTMLFormElement>(null);
  const brandEdited=useRef(false);
  useEffect(()=>{
    let current=true;
    fetchWatchSnapshots(getDataSource()).then(rows=>{
      if(!current)return;
      if(!Array.isArray(rows)){missing(true);return;}
      setWatch(rows);
      set(t=>{
        if(t.id||brandEdited.current||t.brand)return t;
        const brand=watchBrand(rows.find(w=>w.marketplace===t.site&&w.asin===t.asin));
        return brand?{...t,brand}:t;
      });
    }).catch(()=>{if(current) missing(true);});
    return ()=>{current=false;};
  },[]);

  const sites = settings?.sites?.length?settings.sites:["US","JP"];
  const products=watch.filter(w=>sites.includes(w.marketplace)&&validAsin(w.asin));
  const rivals=products.filter(w=>w.kind==="competitor"&&w.marketplace===task.site&&w.asin!==task.asin);
  const questions=task.questions;
  const count=questions.filter(q=>q.prompt.trim()).length;
  const attempts=count*task.repeats;
  const estimate=settings?attempts*settings.unit_cost:undefined;
  const modes=options(modeLabels).filter(o=>o.value!=="asin"||task.site==="US");
  const patch=(changes:Partial<Draft>)=>{set(t=>({...t,...changes}));fail("");};
  const revise=(n:number,q:Question)=>patch({questions:questions.map((v,i)=>n===i?q:v)});
  const typed=list(competitors);
  const byMode=(mode:Question["mode"])=>questions.filter(q=>q.mode===mode&&q.prompt.trim()).length;
  const focus=(selector:string)=>requestAnimationFrame(()=>{
    const target=form.current?.querySelector<HTMLElement>(selector);
    target?.scrollIntoView({block:"center"});
    target?.focus({preventScroll:true});
  });
  function invalid(message:string,selector=".sme-error"){
    fail(message);locate(selector);focus(selector);
  }
  function product(asin:string,site:string,explicit=false) {
    if(explicit)brandEdited.current=false;
    const match=products.find(w=>w.marketplace===site&&w.asin===asin);
    const brand=brandEdited.current?task.brand:watchBrand(match)||(initial.asin===asin&&initial.site===site?initial.brand:"");
    patch({asin,site,brand});
    if(site!==task.site)choose(blank);
  }
  function append(rows:Question[],manual=false) {
    if(rows.some(r=>r.prompt.length>500))return invalid("单题最多 500 字，请精简后添加。",".shp-bulk textarea");
    if(rows.length+questions.length>50)return invalid("每个任务最多 50 题，请精简后添加。");
    patch({questions:[...questions,...rows]});
    if(manual)focus('[aria-label="问题 '+(questions.length+1)+'"]');
    else setBulk("");
  }
  function remove(indices:number[]) {
    patch({questions:questions.filter((_,i)=>!indices.includes(i))});select([]);
  }
  function invalidQuestion(data:Draft) {
    const seen=new Set<string>();
    const brand=data.brand.replace(/[.*+?^$()|[\]\\]/g,"\\$&");
    const mention=new RegExp("(^|[^a-z0-9])"+brand+"(?![a-z0-9])","i");
    for(let i=0;i<questions.length;i++){
      const q=questions[i], key=questionKey(q), text=q.prompt.toUpperCase();
      const reason=!q.prompt.trim()?"请补充问题或删除空行":
        seen.has(key)?"问题重复，请通过采样次数重复提问":
        q.mode==="asin"&&data.site!=="US"?"指定 ASIN 只支持美国站，请调整模式":
        q.mode==="natural"&&(["accuracy","compare"].includes(q.kind)||mention.test(q.prompt)||[data.asin,...data.competitors].some(a=>text.includes(a)))
          ?"自然购物请勿点名品牌或商品，对比请选对照测试":"";
      if(reason){
        invalid("第 "+(i+1)+" 题 · "+reason,'[aria-label="问题 '+(i+1)+'"]');
        return true;
      }
      seen.add(key);
    }
    return false;
  }
  async function submit(ai:boolean) {
    if(pending)return;
    const data={...task,name:task.name.trim()||[task.brand.trim(),task.asin].filter(Boolean).join(" · "),
      brand:task.brand.trim(),competitors:typed,questions:questions.map(q=>({...q,prompt:q.prompt.trim()})).filter(q=>q.prompt)};
    if(!validAsin(data.asin)||!sites.includes(data.site))return invalid("请选择支持的站点并填写一个 ASIN。",".sme-product");
    if(!data.brand)return invalid("请填写品牌，便于统计回答里的品牌提及。",".sme-brand");
    if(typed.length>30||typed.some(a=>!validAsin(a)||a===data.asin)){
      expand(true);return invalid("请核对竞品 ASIN，最多 30 个，不能包含目标商品。",".sme-rivals");
    }
    if(!ai&&bulk.trim()){
      toggle(true);return invalid("还有批量问题没有添加，请先添加或清空。",".shp-bulk textarea");
    }
    if(!ai&&!questions.length)return invalid("至少添加一个问题，可手写、批量粘贴或让 AI 生成。",".shp-add");
    if(!ai&&invalidQuestion(data))return;
    if(!ai&&data.frequency!=="off"&&!await confirm({title:"启用定时监测？",
      message:frequencyLabels[data.frequency]+"自动执行 "+attempts+" 次请求，预计每轮 "+(estimate??"未知")+" 积分。按本次保存时间起算，受每日预算与保留积分限制。",confirmText:"保存并启用"}))return;
    wait(ai?"ai":"save");fail("");
    try {
      if(ai){
        const rows=(await shopping.questions(data)).questions;
        const seen=new Set(data.questions.map(questionKey));
        const next=rows.filter(q=>!seen.has(questionKey(q)));
        if(!next.length)return invalid("没有生成新问题，试试补充商品资料。");
        if(data.questions.length+next.length>50)return invalid("生成后将超过 50 题，请先精简问题集。");
        patch({questions:data.questions.concat(next)});select([]);
        focus('[aria-label="问题 '+(data.questions.length+1)+'"]');
      } else onClose(await shopping.save(data));
    }catch(e){invalid(errText(e));}finally{wait("");}
  }
  const errorTarget = error?Number(where.match(/问题 (\d+)/)?.[1]):0;
  const quantity=task.repeats;
  return <form className="shp-editor shp-stack" ref={form} onSubmit={e=>{e.preventDefault();void submit(false);}}>
    <div className="shp-row">
      <Button icon="arrow-left" className="sme-back" disabled={!!pending} onClick={()=>onClose()}>返回</Button>
      <strong>{task.id?"编辑监测任务":"添加监测商品"}</strong>
      <small>{task.id?"历史回答保留原版本":"每个商品单独建任务，可添加多个 ASIN"}</small>
    </div>
    <fieldset className="sme-form" disabled={!!pending}>
      <div className="shp-stack">
        <Card title="1　选择商品">
          <div className="shp-stack">
            {task.id?<div className="shp-row">
              <Flag code={task.site}/><b>{task.site} · {task.brand} · {task.asin}</b><Pill>v{task.version}</Pill>
              <small>更换商品请返回添加新任务。</small>
            </div>:<>
              <div className="sme-product-grid">
                <label>站点<FieldSelect title="站点" value={task.site} options={siteOptions(sites)}
                  onChange={site=>{product(task.asin,site);notify("");}}/></label>
                <label>ASIN 或 Amazon 商品链接
                  <input className="sme-product" maxLength={4096} aria-label="商品 ASIN" value={task.asin} autoComplete="off" spellCheck={false}
                    placeholder="粘贴商品链接或 10 位 ASIN" onChange={e=>{
                      const input=readProduct(e.target.value);notify(input.note);product(input.asin,input.site||task.site);
                    }}/>
                </label>
                <label>品牌<input className="sme-brand" aria-label="品牌" maxLength={80} value={task.brand}
                  onChange={e=>{brandEdited.current=true;patch({brand:e.target.value});}} placeholder="按商品页填写"/></label>
              </div>
              {note&&<small role="status" className={validAsin(task.asin)?"":"shp-err"}>{note}</small>}
              {!!products.length&&<FieldSelect title="从关注商品选择" value="" className="sme-watch"
                placeholder={"从市场看板选关注商品（"+products.length+"）"}
                options={products.map(w=>({value:w.id,label:w.asin+" · "+w.marketplace+" · "+(w.kind==="own"?"自有":"竞品"),sub:watchName(w)}))}
                onChange={id=>{
                  const item=products.find(w=>w.id===id);
                  if(item){product(item.asin,item.marketplace,true);notify(watchBrand(item)?"已带入看板品牌，请核对。":"已选商品，请填写品牌。");}
                }}/>}
              {watchError&&<small>关注商品暂时不可用，可直接输入 ASIN。</small>}
            </>}
            {error&&[".sme-product",".sme-brand",".sme-rivals"].includes(where)&&<small className="shp-err">{error}</small>}
            <details className="sme-more" open={advanced} onToggle={e=>expand(e.currentTarget.open)}>
              <summary>选填 · 任务名称、竞品与商品资料</summary>
              <div className="shp-stack">
                <label>任务名称<input maxLength={100} value={task.name} onChange={e=>patch({name:e.target.value})} placeholder="默认使用品牌和 ASIN"/></label>
                <label>重点竞品 ASIN<input className="sme-rivals" value={competitors} placeholder="多个用逗号分隔，也可在采集后查看推荐竞品" onChange={e=>{update(e.target.value);fail("");}}/></label>
                {!!rivals.length&&<FieldSelect title="添加关注的竞品" placeholder="从市场看板添加竞品" value=""
                  options={rivals.filter(w=>!typed.includes(w.asin)).map(w=>({value:w.asin,label:w.asin,sub:watchName(w)}))}
                  disabled={rivals.every(w=>typed.includes(w.asin))||typed.length>=30} onChange={v=>update([...typed,v].join(", "))}/>}
                <label>已核实的商品资料与来源<textarea value={task.facts} maxLength={20000} rows={4} onChange={e=>patch({facts:e.target.value})}
                  placeholder="可填 Listing、说明书、包装清单和兼容性限制，用于生成问题与核对回答。请勿填写密钥或顾客信息。"/></label>
              </div>
            </details>
          </div>
        </Card>
        <Card title="2　设置买家问题" actions={<Pill>{count} / 50 题</Pill>}>
          <div className="shp-stack">
            <div className="shp-row">
              <Button className="shp-generate" icon="skill" kind="primary" onClick={()=>void submit(true)}
                disabled={!!pending||questions.length>=50}>{pending==="ai"?"智能体正在生成…":count?"AI 追加问题":"AI 生成问题"}</Button>
              <Button className="shp-add" disabled={questions.length>=50} icon="plus" onClick={()=>append([blank],true)}>手动添加</Button>
            </div>
            <small>智能体会使用商品资料生成可编辑草稿，不消耗 Alexa 积分。请按站点语言提问。</small>
            <div className="sme-modes">
              {modes.map(m=><div key={m.value}><b>{m.label} · {byMode(m.value as Question["mode"])}</b>
                <small>{hints[m.value as Question["mode"]]}</small></div>)}
            </div>
            <details className="shp-bulk" open={batch} onToggle={e=>{toggle(e.currentTarget.open);if(!e.currentTarget.open)select([]);}}>
              <summary>批量粘贴、分类或删除</summary>
              <div className="shp-stack">
                <div className="sme-two">
                  <FieldSelect title="批量测试模式" value={pattern.mode} options={modes} onChange={v=>choose(classify(pattern,v as Question["mode"]))}/>
                  <FieldSelect title="批量问题类型" value={pattern.kind} options={options(kindLabels)} onChange={v=>choose({...pattern,kind:v as Question["kind"]})}/>
                </div>
                <textarea rows={4} value={bulk} onChange={e=>{setBulk(e.target.value);fail("");}} placeholder="每行一个问题，使用上方模式和类型"/>
                <div className="shp-row">
                  <Button disabled={!bulk.trim()} onClick={()=>append(bulk.split(/\n/).map(v=>v.trim()).filter(Boolean).map(prompt=>({...pattern,prompt})))}>添加以上问题</Button>
                  {!!questions.length&&<Button disabled={!selected.length} onClick={()=>patch({questions:questions.map((q,i)=>selected.includes(i)?{...pattern,prompt:q.prompt}:q)})}>应用到勾选项</Button>}
                </div>
                {!!questions.length&&<div className="shp-row">
                  <label className="shp-check"><input type="checkbox" checked={selected.length===questions.length}
                    onChange={e=>select(e.target.checked?questions.map((_,i)=>i):[])}/>全选</label>
                  {!!selected.length&&<Button size="sm" icon="trash" onClick={()=>remove(selected)}>移除所选 {selected.length} 题</Button>}
                </div>}
              </div>
            </details>
            {questions.map((q,i)=><div className="shp-question" key={i}>
              <label className="shp-check">{batch&&<input type="checkbox" checked={selected.includes(i)}
                onChange={e=>select(e.target.checked?[...selected,i]:selected.filter(v=>v!==i))}/>}{i+1}</label>
              <FieldSelect title={"第 "+(i+1)+" 题模式"} value={q.mode} options={modes}
                placeholder="请选择模式" onChange={v=>revise(i,classify(q,v as Question["mode"]))}/>
              <FieldSelect title={"第 "+(i+1)+" 题类型"} value={q.kind} options={options(kindLabels)}
                onChange={v=>revise(i,{...q,kind:v as Question["kind"]})}/>
              <textarea rows={2} maxLength={500} aria-label={"问题 "+(i+1)} value={q.prompt}
                placeholder={examples[task.site==="JP"?"JP":"US"][q.mode]} onChange={e=>revise(i,{...q,prompt:e.target.value})}/>
              <Button icon="trash" title={"删除第 "+(i+1)+" 题"} kind="ghost" onClick={()=>remove([i])}/>
              {errorTarget===i+1&&<small className="shp-err">{error}</small>}
            </div>)}
            {error&&[".shp-bulk textarea",".shp-add"].includes(where)&&<small className="shp-err">{error}</small>}
            {!!questions.length&&<Button className="sme-append" icon="plus" disabled={questions.length>=50}
              onClick={()=>append([{...questions[questions.length-1],prompt:""}],true)}>沿用上一题分类，再加一题</Button>}
          </div>
        </Card>
      </div>
      <Card title="3　采样与预算" className="sme-plan">
        <div className="shp-stack">
          <div className="sme-two">
            <label>每题采样次数<input type="number" required min="1" max="10" step="1" value={quantity||""}
              onChange={e=>patch({repeats:Number(e.target.value)})}/></label>
            <label>定时监测<FieldSelect title="定时监测" value={task.frequency} options={options(frequencyLabels)}
              onChange={v=>patch({frequency:v as Draft["frequency"]})}/></label>
          </div>
          <small>每题可采样 1 至 10 次。多次采样有助于观察回答是否稳定。</small>
          <div className="shp-save shp-stack" data-fab-avoid>
            <Budget count={count} repeats={quantity} settings={settings}/>
            {error&&<div className="sme-error" tabIndex={-1}><Notice tone="bad">{error}</Notice></div>}
            <div className="sme-actions">
              <Button onClick={()=>onClose()}>取消</Button>
              <Button className="shp-submit" type="submit" disabled={!!pending} kind="primary">{pending==="save"?"正在保存…":"保存任务"}</Button>
            </div>
            <small>{task.frequency==="off"?"保存不采集。返回看板后可手动执行。":"保存后不立即采集，按保存时间开始"+frequencyLabels[task.frequency]+"自动采集。"}</small>
          </div>
        </div>
      </Card>
    </fieldset>
  </form>;
}
