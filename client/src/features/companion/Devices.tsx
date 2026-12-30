import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Activity, ArrowRight, Bot, Check, ChevronRight, CircleAlert, Clock3, Globe2, Inbox,
  Laptop, Monitor, MonitorSmartphone, BellRing, Plus, QrCode, RefreshCw, Send, Settings2, Terminal, Unplug, WifiOff } from "lucide-react";
import { useAuth } from "../../App";
import { deskOverview, type DeskOverview, type DeskTask } from "../../api/desk";
import { consoleSessions, type ConsoleSessionRow } from "../../api/consoleSessions";
import { listMissions, type MissionSummary } from "../../api/bots";
import { openSettings } from "../../lib/settingsNav";
import { errText } from "../../lib/errText";
import { DeviceAlerts } from "./notifications/Alerts";
import { publishDeskSnapshot } from "./notifications/runtime";
import { Pair } from "./Pair";
import { clientKind } from "./install";
import { active, Dispatch, state, states, TaskSheet, when } from "./Tasks";
import "./devices.css";

function useDevices(admin:boolean,username:string) {
  const [data,set]=useState<DeskOverview>();
  const [error,fail]=useState("");
  const [time,seen]=useState(0);
  const [loading,busy]=useState(false);
  const seq=useRef(0);
  const refresh=useCallback(async()=>{
    if(!admin) return;
    const id=++seq.current;
    // 仅回环或局域网时 navigator.onLine 可能为假，实际以站内请求为准。
    busy(true);
    try {
      const next=await deskOverview();
      if(seq.current!==id)return;
      set(next);seen(Date.now());fail("");
      publishDeskSnapshot(next,username);
    }catch(e){if(seq.current===id)fail(errText(e,"无法刷新电脑状态"));}
    finally{if(seq.current===id)busy(false);}
  },[admin,username]);
  useEffect(()=>{
    if(!admin)return;
    let timer=0;
    const wake=()=>{
      window.clearTimeout(timer);
      if(document.hidden) return;
      void refresh().finally(()=>{if(!closed && !document.hidden){window.clearTimeout(timer);timer=window.setTimeout(wake,10000);}});
    };
    const offline=()=>{
      ++seq.current;busy(false);fail("网络连接已变化，等待核对");
      window.clearTimeout(timer);timer=window.setTimeout(wake,10000);
    };
    let closed=false;
    document.addEventListener("visibilitychange",wake);
    window.addEventListener("online",wake);window.addEventListener("offline",offline);
    wake();
    return ()=>{closed=true;++seq.current;window.clearTimeout(timer);
      document.removeEventListener("visibilitychange",wake);
      window.removeEventListener("online",wake);window.removeEventListener("offline",offline);};
  },[admin,refresh]);
  return {data,error,time,loading,refresh};
}

function RecentWork() {
  const [sessions,setSessions]=useState<ConsoleSessionRow[]>();
  const [jobs,setJobs]=useState<MissionSummary[]>();
  const [problem,setProblem]=useState("");
  const [version,refresh]=useState(0);
  useEffect(()=>{
    let alive=true;
    let timer=0;
    let request=0;
    async function load() {
      if(document.hidden)return;
      const key=++request;
      const [s,b]=await Promise.allSettled([consoleSessions("",8,"console"),listMissions()]);
      if(!alive || request!==key)return;
      const errors=[];
      if(s.status==="fulfilled" && s.value.ok) {
        setSessions(s.value.sessions);
        if (s.value.agent_available===false) errors.push("本机智能体");
      }
      else {setSessions([]);errors.push("任务台");}
      if(b.status==="fulfilled") setJobs(b.value);
      else {setJobs([]);errors.push("Bot");}
      setProblem(errors.join("、"));
      window.clearTimeout(timer);timer=window.setTimeout(load,60000);
    }
    void load();
    document.addEventListener("visibilitychange",load);
    window.addEventListener("online",load);
    return ()=>{alive=false;window.clearTimeout(timer);document.removeEventListener("visibilitychange",load);window.removeEventListener("online",load);};
  },[version]);
  const busy=(j:MissionSummary)=>["planning","running","reporting"].includes(j.status) || j.manager_busy;
  const work=[
    ...(sessions||[]).map(s=>({title:s.title||"未命名会话",time:s.updated>1e12?s.updated/1000:s.updated,
      rank:s.running?1:0,sub:s.running?"正在执行":"任务台",icon:Terminal,href:"/console?session="+encodeURIComponent(s.id)})),
    ...(jobs||[]).map(j=>({title:j.title || j.goal, time:j.updated_at>1e12?j.updated_at/1000:j.updated_at,
      rank:j.needs || j.status==="needs_you"?2:busy(j)?1:0,
      sub: j.status==="needs_you" || j.needs?"需要你处理":busy(j)?"执行中":({failed:"已中断",cancelled:"已取消",done:"已完成",paused:"已暂停",draft:"草稿"} as Record<string,string>)[j.status]||"Bot",
      icon:Bot,href:"/bots/"+encodeURIComponent(j.id)}))
  ].sort((a,b)=>b.rank-a.rank || b.time-a.time).slice(0,4);
  return <section className="ivc-card ivc-recent">
    <div className="ivc-heading"><h3>继续工作</h3><Link className="ivc-link" to="/console">任务台<ArrowRight/></Link></div>
    {problem && <button className="ivc-link" onClick={()=>refresh(v=>v+1)}>{problem} 暂不可用 · 重试</button>}
    {!sessions?<p role="status">正在同步最近工作…</p>:!work.length && !problem?<p>从电脑发起的对话和工作单会显示在这里。</p>:work.map(w=><Link key={w.href} className="ivc-entry" to={w.href}>
      <span className="ivc-symbol"><w.icon/></span>
      <span><b>{w.title}</b><small className={w.rank===2?"hot":""}>{w.sub} · {when(w.time)}</small></span><ChevronRight/>
    </Link>)}
  </section>;
}

function HostArt() {
  return <svg className="ivc-art" viewBox="0 0 214 120" fill="none" aria-hidden="true">
    <ellipse cx="106" cy="99" rx="89" ry="8" fill="#6b4834" opacity=".08"/>
    <g stroke="#71452d" strokeWidth="1.6" strokeLinejoin="round">
      <path d="M93 82L91 96H118L114 82" fill="#ead3be"/><path d="M78 98H129" strokeLinecap="round"/>
      <rect x="34" y="17" width="138" height="69" rx="8" fill="#fffaf5"/><rect x="39" y="22" width="128" height="54" rx="4" fill="#fee8d5" stroke="none"/>
      <path d="M39 66Q81 32 109 53T167 37V73Q167 76 163 76H43Q39 76 39 72Z" fill="#f7bd95" stroke="none"/>
      <path d="M39 73Q67 41 104 64Q127 71 167 48V72Q167 76 163 76H43Q39 76 39 73Z" fill="#eb653b" stroke="none"/>
      <circle cx="132" cy="37" r="9" fill="#fff9ed" stroke="none"/>
      <rect x="146" y="44" width="36" height="60" rx="7" fill="#fffaf5"/>
      <path d="M160 49H168M160 99H168" strokeLinecap="round"/>
      <circle cx="164" cy="74" r="10" fill="#176f59" stroke="none"/><path d="M160 74L163 77L169 71" stroke="white" strokeLinecap="round"/>
      <circle cx="49" cy="33" r="16" fill="#fff" stroke="none"/>
      <path d="M41 32Q49 25 57 32M44 35Q49 30 54 35M48 38H50" stroke="#d14b25" strokeWidth="2.5" strokeLinecap="round"/>
    </g>
  </svg>;
}

function Tasks({tasks,pending,names,show}:{tasks:DeskTask[];pending:Set<string>;names:Map<string,string>;show:(t:DeskTask)=>void}) {
  const [filter,setFilter]=useState("全部");
  const [more,setMore]=useState(false);
  const filtered=tasks.filter(t=>filter==="全部" || (filter==="进行中"?active(t.status):pending.has(t.id)));
  const entries=[...filtered].sort((a,b)=>Number(pending.has(b.id))-Number(pending.has(a.id)) ||
    Number(active(b.status))-Number(active(a.status)) || (b.updated_at || b.created_at)-(a.updated_at || a.created_at));
  return <section className="ivc-card">
    <div className="ivc-heading"><h3>电脑任务</h3><span className="ivc-tabs">
      {["全部","进行中","待确认"].map(s=><button key={s} aria-pressed={filter===s} onClick={()=>{setFilter(s);setMore(false);}}>{s}</button>)}</span></div>
    {entries.slice(0,more?entries.length:5).map(t=><button key={t.id} className="ivc-entry" onClick={()=>show(t)}>
      <span className={"ivc-symbol "+t.status}>{t.status==="waiting_confirm"?<CircleAlert/>:t.status==="done"?<Check/>:active(t.status)?<Activity/>:<Clock3/>}</span>
      <span><b>{t.title}</b><small>{t.node_id ? names.get(t.node_id) || "原电脑已移除" : "尚未领取"} · {when(t.updated_at || t.created_at)}</small></span>
      <em className={t.status}>{t.status==="waiting_confirm" && !pending.has(t.id)?"待同步":states[t.status]}</em><ChevronRight/>
    </button>)}
    {!entries.length && <p className="ivc-empty">{filter==="全部"?"还没有派发任务":"当前没有"+filter+"的任务"}</p>}
    {entries.length>5 && <button className="ivc-link" onClick={()=>setMore(!more)}>{more?"收起":"查看其余 "+(entries.length-5)+" 项"}</button>}
  </section>;
}

export default function Devices() {
  const {role,username,permissions}=useAuth();
  const admin=role==="admin", agents=admin || permissions.includes("agents");
  const [query,setQuery]=useSearchParams();
  const selected=query.get("node") || "";
  const task=query.get("task") || "";
  const [draft,setDraft]=useState("");
  const {data,error,time,loading,refresh}=useDevices(admin,username);
  const nodes=data?.nodes||[];
  const chosen=nodes.find(n=>n.id===selected);
  const target=nodes.find(n=>n.id===draft);
  const kind=clientKind();
  const native=kind==="android" || kind==="windows";
  const canPing=!!chosen?.types.includes("desk.ping") && !!data?.catalog.types.some(t=>t.key==="desk.ping");
  const canOperate=!!chosen && !chosen.locked && data?.catalog.apps.some(a=>chosen.apps.includes(a.key))
    && data.catalog.types.some(t=>["desk.goal","desk.inspect"].includes(t.key) && chosen.types.includes(t.key));
  const online=nodes.filter(n=>n.online).length;
  const tasks=(data?.tasks||[]).filter(t=>!selected || t.node_id===selected);
  const pending=new Set((data?.confirms||[]).filter(c=>c.deadline>Date.now()/1000).map(c=>c.task_id));
  const nextId=pending.values().next().value;
  const next=data?.tasks.find(t=>t.id===nextId);
  const [lost,setLost]=useState(false);
  useEffect(()=>{
    const check=()=>setLost(!!time && Date.now()-time>30000);
    const handle=window.setInterval(check,2000);
    check();window.addEventListener("offline",check);
    return ()=>{window.clearInterval(handle);window.removeEventListener("offline",check);};
  },[time]);
  const stale=lost || !!error;
  const select=(node:string,id="")=>{
    setDraft("");
    setQuery({...node?{node}:{},...id?{task:id}:{}},{replace:true});
  };
  const show=(t:DeskTask)=>select(t.node_id||"",t.id);
  const pair=()=>setQuery({pair:"1",...selected?{node:selected}:{}},{replace:true});
  const manage=()=>openSettings("desk");
  const names=new Map(nodes.map(n=>[n.id,n.name]));
  return <main className="ivc ivc-page">
    <header className="ivc-heading"><h2><MonitorSmartphone/>设备中心</h2>
      <button className="ivc-btn" onClick={pair}><QrCode/>{kind==="android"?"连接与提醒":"连接手机"}</button>
    </header>
    <section className="ivc-hero">
      <div>
        <small><Globe2/> 当前工作台{native?(kind==="android"?" · Android":" · Windows"):""}</small>
        <h1>{window.location.host}</h1>
        <div className="ivc-row">
          {agents && <Link className="ivc-btn primary" to="/console"><Plus/>新建任务</Link>}
          <Link className="ivc-btn" to="/inbox"><Inbox/>收件箱</Link>
          {agents && <Link className="ivc-btn ivc-bots" to="/bots"><Bot/>Bot</Link>}
        </div>
      </div>
      <HostArt/>
    </section>
    <div className="ivc-columns">
      <div className="ivc-stack">
      {admin && <section className="ivc-card ivc-pcs">
        <div className="ivc-heading"><h3>执行电脑</h3>
          <button className="ivc-link" onClick={manage}><Settings2/>添加与管理</button></div>
        <div className="ivc-heading">
          <small role="status">{stale?"连接中断 · 暂停派发":!data?"正在读取电脑状态…":!nodes.length?"尚未添加执行电脑":online+" / "+nodes.length+" 台在线"}</small>
          <button className="ivc-link muted" aria-label="刷新电脑状态" disabled={loading} onClick={()=>void refresh()}><RefreshCw className={loading?"ivc-spin":""}/>{loading?"同步中":time?new Date(time).toLocaleTimeString("zh-CN",{hour12:false}):"重试"}</button>
        </div>
        {error && <p role="alert">{error} {time?"· 正在显示上次结果":""}</p>}
        {data && !nodes.length && !stale && <div className="ivc-onboard">
          <span className="ivc-symbol"><Laptop/></span><strong>连接第一台执行电脑</strong>
          <p>添加 Windows 电脑后，可从这里派任务、查看进度、确认关键步骤。</p>
          <small>{native?"要切换不同网址的工作台？请在客户端首页添加。":"已有其他工作台网址？请在客户端首页添加，无需绑定执行电脑。"}</small>
          <button className="ivc-btn" onClick={manage}><Plus/>添加电脑</button>
        </div>}
        {nodes.length>0 && <div className="ivc-nodes">
          {nodes.map(n=>{
            const assigned=(data?.tasks||[]).filter(t=>t.node_id===n.id && active(t.status));
            const awaiting=assigned.filter(t=>pending.has(t.id));
            return <button className="ivc-pc" key={n.id} aria-pressed={selected===n.id} onClick={()=>select(selected===n.id?"":n.id)}>
              <span className="ivc-heading"><span className="ivc-symbol">{n.online?<Monitor/>:<WifiOff/>}</span>
                <small className={stale || !n.online?"muted":n.locked?"hot":"ok"}><i/>{stale?"待核对":state(n)}</small></span>
              <b>{n.name}</b><small>{awaiting.length?awaiting.length+" 项待确认":assigned.length?assigned.length+" 项进行中":n.online?n.platform||"已连接":when(n.last_seen)}</small>
            </button>;
          })}
        </div>}
        {selected && data && !chosen && <p role="alert">原电脑不可用，未选择其他电脑。<button className="ivc-link" onClick={()=>select("")}>查看全部</button></p>}
        {!!nodes.length && <div className="ivc-heading ivc-dispatch">
          <div>{chosen?<><strong>{chosen.name}</strong>
            <small>{chosen.id} · {stale?"正在核对":!chosen.online?"离线，重连后可派发":canOperate?state(chosen):canPing?chosen.locked?"已锁屏，仅可测连通":"仅可测连通":chosen.locked?"解锁后可操作":"无可用操作"}</small></>:<small>选择电脑，查看记录或派发任务</small>}</div>
          <button className="ivc-btn primary" disabled={stale || !chosen?.online || (!canPing && !canOperate)} onClick={()=>{if(new URLSearchParams(location.search).get("node")===selected)setDraft(selected);}}><Send/>派任务</button>
        </div>}
        {draft && !target && <p role="alert">原电脑已移除，请在任务记录中核对派发结果。</p>}
      </section>}
      {admin && data && (nodes.length>0 || tasks.length>0) && <Tasks key={selected} tasks={tasks} pending={pending} names={names} show={show}/>}
      {!admin && agents && <RecentWork/>}
      {!admin && <section className="ivc-card"><h3>用手机继续工作</h3><p>在另一台设备登录同一账号。可见的任务和入口由当前工作台分配，电脑节点由管理员管理。</p><button onClick={pair} className="ivc-btn"><QrCode/>查看连接方式</button></section>}
      </div>
      <aside className="ivc-stack">
        {admin && nextId && <button className="ivc-reminder" onClick={()=>select(next?.node_id||"",nextId)}><CircleAlert/><span><b>{pending.size} 件任务等待确认</b><small>{next?.node_id ? names.get(next.node_id)||"原电脑不可用" : "电脑任务"} · {stale?"等待重新连接":"核对操作"}</small></span><ChevronRight/></button>}
        {admin && <RecentWork/>}
        {admin && <button className="ivc-guide ivp-open" onClick={()=>setQuery({pair:"1",alerts:"1",...selected?{node:selected}:{}},{replace:true})}>
          <BellRing/><span><b>连接 Android 提醒</b><small>配对手机、管理后台提醒</small></span><ChevronRight/>
        </button>}
        <DeviceAlerts nodes={nodes}/>
        <button className="ivc-guide" onClick={pair}><MonitorSmartphone/><span><b>{kind==="browser"?"安装网页版或分享地址":"分享工作台地址"}</b><small>用另一台设备扫码或复制地址</small></span><ChevronRight/></button>
      </aside>
    </div>
    {query.get("pair")==="1" ? <Pair phones={query.get("alerts")==="1"} close={()=>select(selected)}/> : admin && data && task && /^[a-zA-Z0-9_-]{1,128}$/.test(task)
      ? <TaskSheet key={selected+":"+task} data={data} nodeId={selected} stale={stale} id={task} close={()=>select(selected)} refresh={refresh}/>
      : admin && target && data && <Dispatch data={data} node={target} key={target.id} show={show} stale={stale} refresh={refresh} close={()=>setDraft("")}/>}
  </main>;
}
