import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { frequencyLabels, kindLabels, modeLabels, shopping, statusLabels, type Question, type Board, type Draft, type Query, type Run, type Settings, type Task, type TaskList } from "../../../api/shopping";
import { Button, Card, EmptyState, MetaItem, Meter, Notice, PageHeader, Skeleton } from "../../../components/ds";
import FieldSelect from "../../../components/ds/FieldSelect";
import { useConfirm } from "../../../components/ConfirmDialog";
import { openSettings } from "../../../lib/settingsNav";
import { errText } from "../../../lib/errText";
import { options } from "./format";
import Editor, {draft} from "./Editor";
import { Overview, Competition } from "./Overview";
import { Answers, AnswerDialog } from "./Answers";
import { Reports, Versions } from "./Reports";
import Icon from "../../../components/Icon";
import { Products, Reuse, TaskTools, countProducts, siteName } from "./Products";
import "./shopping.css";

const tabs = [
  {key:"overview", label:"看板"}, {key:"competition",label:"竞品"},
  {key:"analysis",label:"诊断与优化"}, {key:"versions",label:"复测"}, {key:"answers",label:"记录"},
];
const denied = (e:unknown)=>[401,403].includes((e as {response?:{status:number}})?.response?.status??0);
const setup = ()=>openSettings("pangolinfo");
const uuid = ()=>crypto.randomUUID?.() || "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g,c=>{
  const n=crypto.getRandomValues(new Uint8Array(1))[0]&15; return (c==="x"?n:(n&3)|8).toString(16);
});

export default function Shopping(){
  const [params,setParams] = useSearchParams();
  const [list,setList] = useState<TaskList>();
  const [settings,setSettings] = useState<Settings>();
  const [editing,edit] = useState<Draft>();
  const [error,fail] = useState("");
  const [warning,warn] = useState("");
  const [tick,update] = useState(0);
  const [pending,wait] = useState(false);
  const [sample,inspect] = useState("");
  const close = useCallback(()=>inspect(""),[]);
  const sequence = useRef(0);
  const confirm = useConfirm();
  const active=list?.active;
  const tasks=list?.tasks||[];
  const site = params.get("site")||"";
  const product=params.get("asin")||"";
  const candidates=tasks.filter(t=>(!site||t.site===site)&&(!product||t.asin===product));
  const task=candidates.find(t=>t.id===params.get("task"))||candidates.find(t=>!t.archived)||candidates[0];
  useEffect(()=>{
    if(!task || params.get("task")===task.id) return;
    setParams(curr=>{const p=new URLSearchParams(curr);p.set("task",task.id);return p;},{replace:true});
  },[task?.id,params,setParams]);
  const selected=tabs.find(t=>t.key===params.get("tab"))?.key||"overview";
  const [query,filter] = useState<Omit<Query,"task_id">>({});
  const [board,setBoard] = useState<{key:string;value:Board}>();
  const [boardError,boardFail] = useState("");
  const [panel,show]=useState<"products"|"tools">();
  const [source,reuse]=useState<Task>();
  const [focus,highlight]=useState("");
  const [expanded,expand]=useState(false);
  const [message,notify]=useState("");
  const productCount=countProducts(tasks.filter(t=>!t.archived));
  const availableModes=(Object.keys(modeLabels) as Question["mode"][]).filter(m=>selected!=="competition"||m!=="asin");
  const defaultMode=availableModes.find(m=>task?.questions.some(q=>q.mode===m))||"natural";
  const mode=availableModes.find(m=>query.mode===m)||defaultMode;
  const summaryView=selected==="overview"||selected==="competition";
  const scope=summaryView?{...query,mode}:selected==="analysis"?{}:query;
  const key=JSON.stringify({task_id:task?.id,...scope});
  const b=board?.key===key?board.value:undefined;
  const queryRef=useRef<HTMLDivElement>(null);
  const top=()=>requestAnimationFrame(()=>queryRef.current?.scrollIntoView({block:"start"}));
  const hide=()=>{show(undefined);reuse(undefined);};
  const choose=(t:Task)=>{
    hide();filter({});highlight("");expand(false);issue("");notify("");
    setParams({task:t.id},{replace:true});top();
  };
  function tab(value:string, next?:Omit<Query,"task_id">, rival="") {
    const {start,end,kind}=query;
    const range={start,end,kind};
    const current=query.mode||mode;
    if(next) filter(next);
    else if(value==="versions") filter({mode:current==="control"?"control":"natural"});
    else if(value==="answers") filter({});
    else if(value==="analysis") filter({});
    else filter({...range,mode:value==="competition"&&current==="asin"?"natural":current});
    highlight(rival);expand(false);
    setParams(curr=>{const p=new URLSearchParams(curr);p.set("tab",value);return p;},{replace:true});top();
  }

  const refresh=useCallback(()=>{
    const seq=++sequence.current;
    shopping.settings().then(s=>{if(seq===sequence.current){setSettings(s);warn("");}})
      .catch(e=>{if(seq===sequence.current){setSettings(undefined);warn(errText(e));}});
    shopping.tasks().then(data=>{
      if(seq!==sequence.current) return;
      setList(data);fail("");update(n=>n+1);
    }).catch(e=>{if(seq===sequence.current){if(denied(e))setList(undefined);fail(errText(e));}});
  },[]);
  useEffect(()=>{
    refresh();
    window.addEventListener("shopping-settings",refresh);
    window.addEventListener("focus",refresh);
    return ()=>{++sequence.current;window.removeEventListener("shopping-settings",refresh);window.removeEventListener("focus",refresh);};
  },[refresh]);
  useEffect(()=>{
    if(!list) return;
    const timeout=window.setTimeout(()=>{if(!document.hidden)refresh();},active?5000:60000);
    return ()=>window.clearTimeout(timeout);
  },[list,active,refresh]);
  useEffect(()=>{
    if(!task || editing) return;
    let current=true;
    boardFail("");
    shopping.board(JSON.parse(key)).then(value=>{if(current)setBoard({key,value});}).catch(e=>{
      if(!current)return;
      if(denied(e)) setBoard(undefined);
      boardFail(errText(e));
    });
    return ()=>{current=false;};
  },[key,tick,editing,task?.id]);

  const [actionError,issue] = useState("");
  const runKey=useRef<{scope:string;request:string}>();
  async function start(n:number,opts:{change_id?:string;retry_run_id?:string}={}) {
    if(!settings || !task || pending || active || !n)return;
    const title=opts.change_id?"按原问题集复测":opts.retry_run_id?"重试失败请求":"开始监测";
    if(!await confirm({title:title+"？",message:task.name+" · "+task.site+" · "+n+" 次独立请求，预计消耗 "+(n*settings.unit_cost)+" 积分。每日上限 "+settings.daily_limit+"，保留 "+settings.reserve+" 积分。",confirmText:title}))return;
    wait(true);issue("");
    const scope=JSON.stringify([task.id,task.version,opts]);
    if(runKey.current?.scope!==scope)runKey.current={scope,request:uuid()};
    try {
      const r=await shopping.run({task_id:task.id,version:task.version,request_id:runKey.current.request,...opts});
      runKey.current=undefined;
      setList(old=>old && {...old,active:r.status==="running"?r:null});
      if(r.error)issue(r.error);
      filter({});top();
    } catch(e){issue(errText(e));} finally {wait(false);refresh();}
  }
  async function stop(r:Run){
    if(pending || !await confirm({title:"停止本轮监测？",message:"已采集数据会保留。在途请求可能仍会消耗积分，后续定时计划不变。",confirmText:"停止本轮"}))return;
    wait(true);issue("");
    try {await shopping.stop(r.id);}catch(e){issue(errText(e));}finally{wait(false);refresh();}
  }
  async function archive(t:Task){
    if(!t.archived && !await confirm({title:"归档任务？",message:"停止定时采集，保留历史数据。可在任务列表中恢复。",confirmText:"归档"}))return;
    wait(true);issue("");
    try {
      const saved=await shopping.save({...t,frequency:"off",archived:!t.archived});
      setList(old=>old&&{...old,tasks:old.tasks.map(row=>row.id===saved.id?saved:row)});
      choose(saved);
    }catch(e){issue(errText(e));}finally{wait(false);refresh();}
  }
  function leaveEditor(saved?:Task){
    if(saved){
      setList(old=>old && {...old,tasks:[saved,...old.tasks.filter(t=>t.id!==saved.id)]});
      choose(saved);refresh();
    }
    edit(undefined);top();
  }
  const locked=pending || !!active || !settings?.configured || !settings.daily_limit || !!task?.archived;
  const attempts=task?task.repeats*task.questions.length:0;
  const create=()=>{
    hide();issue("");notify("");
    // Only seed an incoming ASIN from another module if it does not have a task yet.
    edit(!task&&product?draft(product,site||"US",params.get("brand")||""):draft("",task?.site||site||"US"));
    top();
  };
  const savedGroup=(saved:Task[])=>{
    setList(old=>old&&{...old,tasks:[...saved,...old.tasks.filter(t=>!saved.some(s=>s.id===t.id))]});
    choose(saved[0]);notify("已添加 "+saved.length+" 件商品，定时关闭。可在「切换商品」逐件查看。");refresh();
  };
  const filtered=!!(query.kind||query.start||query.end);
  const clear=()=>{filter(summaryView?{mode}:{});highlight("");expand(false);};
  const refine=(delta:Partial<Query>)=>{
    highlight("");filter(prev=>({...prev,...delta,page:1,prompt:undefined,run_id:undefined}));
  };
  const cost=task&&settings?settings.unit_cost*attempts:undefined;
  const limits=!settings?"":!settings.configured?"先配置采集接口":
    settings.warning==="可用余额不足，已保留安全余量"&&settings.reserve>0&&settings.balance===settings.reserve
      ?"采集已暂停 · 剩余 "+settings.reserve+" 积分已预留":settings.warning||
    (settings.daily_limit===0?"每日上限为 0，采集已暂停":cost && settings.daily_limit-settings.today<cost?"本轮超出今日剩余预算":
      cost&&settings.balance!=null&&settings.balance-settings.reserve<cost?"本轮可用积分不足":"");

  const rangeError=!!query.start&&!!query.end&&query.start>query.end;
  const fields=summaryView||selected==="answers";
  return <div className="shp-page dsx-enter">
    <PageHeader title="AI 购物推荐监测" meta={<MetaItem>Amazon Alexa</MetaItem>}
      tabs={!editing&&task?tabs:undefined} tab={selected} onTab={v=>tab(v)}
      actions={<>
        <Button onClick={setup} icon="settings" aria-label="积分与预算设置" title="Pangolinfo 设置与预算" className="shp-budget">{settings?.balance!=null?settings.balance+" 积分":"接口设置"}</Button>
        {!editing && <Button icon="plus" title="为另一件商品新建监测" className="shp-new" disabled={!list} onClick={create} kind="primary"><span>添加 ASIN</span></Button>}
      </>}/>
    <div className="shp-stack shp-body" ref={queryRef}>
      {error && <Notice tone="bad" action={<Button onClick={refresh}>重试</Button>}>{error}</Notice>}
      {warning && <Notice tone="warn" action={<Button onClick={refresh}>重试</Button>}>暂时无法读取预算 · {warning}</Notice>}
      {message&&<Notice tone="good" action={<Button size="sm" onClick={()=>notify("")}>关闭</Button>}>{message}</Notice>}
      {actionError && <Notice tone="bad" action={<Button size="sm" onClick={()=>issue("")}>关闭</Button>}>{actionError}</Notice>}
      {!list ? !error&&<Skeleton rows={5}/> : editing ? <Editor key={editing.id||"new"} initial={editing} settings={settings} onClose={leaveEditor}/> : <>
        {active && <div className="shp-progress shp-stack" role="status">
          <div className="shp-row">
            <b>{tasks.find(t=>t.id===active.task_id)?.name} · {statusLabels[active.status]}</b>
            <span>{active.completed} / {active.total} 次 · {active.spent} 积分</span>
            <Button className="shp-end" icon="stop" size="sm" onClick={()=>void stop(active)} disabled={pending}>停止本轮</Button>
          </div><Meter value={active.completed/Math.max(active.total,1)}/>
        </div>}
        {!task ? <Card className="shp-welcome">
          <div className="shp-stack">
            <Icon name="shopping" size={30}/>
            <h2>{product?product+" 还没有监测任务":"Alexa 会推荐我的商品吗？"}</h2>
            <p>每件商品单独记录，随时可以再添加其他 ASIN。</p>
            <div className="shp-steps">
              <div><b>1　选择商品</b><small>粘贴 ASIN 或商品链接，也可以从已关注商品里选。</small></div>
              <div><b>2　准备购物问题</b><small>手动提问或让 AI 起草。保存任务不扣采集积分。</small></div>
              <div><b>3　查看推荐结果</b><small>确认费用后采集，查看哪些需求有推荐、哪些被竞品占据。</small></div>
            </div>
            <div className="shp-row"><Button className="shp-first" icon="plus" onClick={create} kind="primary">添加监测商品</Button>
              {tasks.length>0&&<Button onClick={()=>show("products")}>切换商品</Button>}
              {!settings?.configured&&<button className="shp-link" onClick={setup}>配置采集接口</button>}</div>
          </div>
        </Card> : <>
          <section className="shp-scope" aria-label="当前监测商品">
            <div className="shp-scope-line">
              <button type="button" className="shp-switch" onClick={()=>show("products")} aria-haspopup="dialog">
                <span className="shp-product-icon"><Icon name="shopping" size={21}/></span>
                <span className="shp-name"><b>{task.name}</b>
                  <small>{siteName(task.site)} · {task.asin}{task.archived?" · 已归档":""}</small>
                </span>
                <span className="shp-switch-text">切换商品{productCount>1?" ("+productCount+")":""} <Icon name="chev-down" size={14}/></span>
              </button>
              <div className="shp-task-actions">
                {!task.archived&&<Button className="shp-edit" icon="edit" onClick={()=>{edit(task);top();}} disabled={active?.task_id===task.id||pending}>编辑任务</Button>}
                <Button className="shp-more" onClick={()=>show("tools")} aria-label="更多任务操作" title="商品详情、关联工具与归档">更多</Button>
                {task.archived?<Button kind="primary" disabled={!!active||pending} onClick={()=>void archive(task)}>恢复任务</Button>:
                  (selected==="overview"||selected==="answers")&&<Button className="shp-run" icon="play" disabled={locked} kind="primary" onClick={()=>void start(attempts)}>执行监测</Button>}
              </div>
            </div>
            <div className="shp-meta">
              <span title={"问题集 v"+task.version}>{task.questions.length} 题 × {task.repeats} 次 · 每轮 {cost??"—"} 积分 · {task.frequency==="off"?"手动采集":frequencyLabels[task.frequency]+"采集"} · v{task.version}</span>
              <button type="button" className="shp-link shp-reuse" onClick={()=>reuse(task)}>批量添加 ASIN</button>
              {!task.archived&&!!limits&&<button className="shp-limits" type="button" onClick={setup}><Icon name="info" size={14}/>{limits} <span>预算设置</span></button>}
            </div>
          </section>
          {fields&&<div className="shp-explore">
            {query.prompt?<div className="shp-filter-info">
              <Button icon="arrow-left" className="shp-back" onClick={()=>tab("overview",{mode:query.mode,start:query.start,end:query.end,kind:query.kind})}>返回看板</Button>
              <b dir="auto">{query.prompt}</b>
              <Button title="清除场景筛选" onClick={clear} icon="x"/>
            </div>:query.run_id?<div className="shp-row"><Button onClick={clear} icon="x">查看全部批次</Button></div>:<>
              <div className="shp-query">
                {summaryView?<div className="shp-modes" role="group" aria-label="问题分组">
                  {availableModes.map(k=>{
                    const row=b?.by_mode[k];
                    return <button type="button" className="shp-mode" key={k} data-mode={k} aria-pressed={mode===k}
                        onClick={()=>refine({mode:k})}>
                      <b>{k==="asin"?"指定商品":modeLabels[k]}</b>
                      <small>{!b?"读取中…":!row?.valid?"暂无数据":k==="asin"?row.valid+" 次问答":row.hits+" / "+row.valid+" 推荐"}</small>
                    </button>;
                  })}
                </div>:<div className="shp-row"><b>采集记录</b>{b&&<small>{b.total} 次 · 共 {b.spent} 积分</small>}</div>}
                <Button className="shp-expand" aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?"收起":filtered||(!summaryView&&query.mode)?"已筛选":"筛选"}<Icon name={expanded?"chev-up":"chev-down"} size={14}/></Button>
              </div>
              {expanded&&<div className="shp-filters" data-records={!summaryView}>
                {!summaryView&&<FieldSelect title="测试模式" value={query.mode||""} options={[{value:"",label:"全部模式"},...options(modeLabels)]} onChange={mode=>refine({mode})}/>}
                <FieldSelect title="问题类型" value={query.kind||""} options={[{value:"",label:"全部问题类型"},...options(kindLabels)]} onChange={kind=>refine({kind})}/>
                <label>从<input type="date" aria-label="开始日期 UTC" title="开始日期 UTC" value={query.start||""} max={query.end} onChange={e=>refine({start:e.target.value})}/></label>
                <label>到<input type="date" aria-label="结束日期 UTC" title="结束日期 UTC" value={query.end||""} min={query.start} onChange={e=>refine({end:e.target.value})}/></label>
                <Button onClick={clear}>重置筛选</Button>
              </div>}
              {!expanded && (filtered||(!summaryView&&query.mode))&&<div className="shp-row">
                <small>{!summaryView&&query.mode?modeLabels[query.mode as Question["mode"]]+" · ":""}{query.kind?kindLabels[query.kind as Question["kind"]]:"全部问题类型"} {query.start||query.end?(query.start||"最早")+" 至 "+(query.end||"今天")+" (UTC)":""}</small>
                <button className="shp-link" onClick={clear}>清除筛选</button>
              </div>}
            </>}
          </div>}
          {rangeError?<Notice tone="bad">结束日期不能早于开始日期</Notice>:boardError&&<Notice tone="bad" action={<Button onClick={refresh}>重新加载</Button>}>{boardError}</Notice>}
          {!b ? !boardError&&!rangeError&&<Skeleton rows={6}/> : <>
            {selected==="overview" && (!b.runs.length&&!b.total&&!active?<Card><EmptyState icon="shopping" title="问题已保存，还没有采集记录"
              desc={"每题独立提问 "+task.repeats+" 次。"+(limits?"配置好预算后，点击「执行监测」。":"点击「执行监测」核对本轮积分并开始。")}/></Card>:
              <Overview key={key} board={b} mode={mode}
                openScene={s=>tab("answers",{...query,mode:s.mode,prompt:s.prompt,page:1})}
                view={(v,asin)=>tab(v,v==="competition"?{...query,mode}:undefined,asin)}/>)}
            {selected==="competition" && <Competition board={b} mode={mode} task={task} focus={focus} change={highlight} inspect={inspect}/>}
            {selected==="answers" && <Answers board={b} query={query} filter={q=>{filter(q);top();}}
              inspect={inspect} locked={locked} retry={r=>start(r.failed,{retry_run_id:r.id})}/>}
            {selected==="analysis" && <Reports key={task.id} task={task} board={b} inspect={inspect} refresh={refresh}/>}
            {selected==="versions" && <div className="shp-stack">
              <div className="shp-row"><Button kind={query.mode==="control"?"secondary":"primary"} onClick={()=>filter({mode:"natural"})}>自然购物</Button>
              <Button kind={query.mode==="control"?"primary":"secondary"} onClick={()=>filter({mode:"control"})}>对照测试</Button></div>
              <Versions key={task.id} task={task} board={b} locked={locked}
                refresh={refresh} retest={c=>start(c.total,{change_id:c.id})}/></div>}
          </>}
        </>}
      </>}
    </div>
    {panel==="products"&&<Products tasks={tasks} task={task} active={active?.task_id} choose={choose} create={create}
      close={hide} reuse={t=>{hide();reuse(t);}}/>}
    {panel==="tools"&&task&&<TaskTools task={task} close={hide} pending={pending||!!active}
      archive={()=>{hide();void archive(task);}} reuse={()=>{hide();reuse(task);}} refresh={()=>{hide();refresh();}}/>}
    {source&&<Reuse source={source} tasks={tasks} settings={settings} close={hide} done={savedGroup} refresh={refresh}/>}
    {sample&&<AnswerDialog key={sample} id={sample} close={close}/>}
  </div>;
}
