import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Boxes, ChartNoAxesCombined, ClipboardList, Database, MessagesSquare, PackageCheck, RefreshCw, Rocket, Telescope } from "lucide-react";
import type { Bot, MissionSummary } from "../../api/bots";
import { createLaunch, dashboard, updateEmployees, type Dashboard, type Employee, type SpecReport } from "../../api/digital";
import { insightEstimate } from "../../api/insight";
import { messageOf } from "../../api/listing";
import { announceBots } from "./useBots";
import { ago, MISSION_STATUS } from "./labels";
import EmployeeChat from "./EmployeeChat";
import "../workbench/commerce/commerce.css";
import "./employees.css";

const icons = { scout:Telescope, listing:PackageCheck, ads:ChartNoAxesCombined, data:Database };
const sites = ["US","UK","DE","FR","IT","ES","CA","MX","JP","AU","IN","AE"];

function EmployeeRow({person:p,bot,loading}: {person:Employee; bot?:Bot; loading:boolean}) {
  const Icon = icons[p.key];
  return <article className="bw-staff-role">
    <div className="cmx-row bw-staff-name"><Icon size={18}/><h4>{bot?.label || p.name}</h4>
      <small>{!p.id ? "未安装" : p.last ? ago(p.last.checked) : "待检查"}</small>
      {p.id && <EmployeeChat person={p} bot={bot} loading={loading}/>}
    </div>
    <p>{p.last?.summary || p.daily}</p>
    {p.id && bot?.enabled && !bot.ready && <p className="cmx-warn">{bot.problem || "请检查智能体连接。"}</p>}
    <details>
      <summary>职责与通道{p.last?.notes.length ? " · " + p.last.notes.length + " 条明细" : ""}</summary>
      <p className="cmx-sub">{bot?.role || p.role}</p><p className="cmx-sub">{p.channels}</p>
      {p.last && <small>最近检查于 {new Date(p.last.checked*1000).toLocaleString()}</small>}
      {!!p.last?.notes.length && <ul>{p.last.notes.map((v,i)=><li key={i}>{v}</li>)}</ul>}
    </details>
  </article>;
}

function Start({ready, reports, preferred}: {ready:boolean; reports:SpecReport[]; preferred:string}) {
  const navigate=useNavigate();
  const [report,setReport]=useState(reports.find(r=>r.id===preferred)?.id || reports[0]?.id || "");
  const [fresh,setFresh]=useState(!reports.length);
  const [query,setQuery]=useState("");
  const [site,setSite]=useState("US");
  const [sample,setSample]=useState("40");
  const [top,setTop]=useState("10");
  const [vision,setVision]=useState(true);
  const [estimate,setEstimate]=useState<{key:string; points:number|null}>();
  const [accepted,setAccepted]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const selected=reports.find(r=>r.id===report);
  const valid=!!query.trim() && Number.isInteger(+sample) && +sample>=10 && +sample<=100 &&
    top!=="" && Number.isInteger(+top) && +top>=0 && +top<=20;
  const params={query:query.trim(),site,sample:+sample,review_top:+top,vision};
  const key=JSON.stringify(params);
  const points=estimate?.key===key ? estimate.points : undefined;
  const signature=key+":"+points;
  useEffect(()=>{
    setAccepted("");
    if(!fresh || !valid) return;
    let live=true;
    const timer=setTimeout(()=>{
      void insightEstimate("deep_spec",JSON.parse(key)).then(value=>{ if(live) setEstimate({key,points:value}); });
    },300);
    return ()=>{ live=false; clearTimeout(timer); };
  },[key,fresh,valid]);
  const [nonce] = useState(()=>Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,"0")).join(""));
  const disabled=!ready || busy || (fresh ? !valid || points==null || accepted!==signature : !selected);

  async function start() {
    if (disabled) return;
    setBusy(true); setError("");
    try {
      const m=await createLaunch({request_id:nonce,...(fresh ? {...params,estimate:points!,confirmed:true} : {report_id:report})});
      announceBots();
      navigate("/bots/"+m.id);
    } catch(e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  }
  return <section className="cmx-box bw-staff-start">
    <div className="cmx-row"><Rocket size={18}/><h3>新品上市</h3><span className="cmx-tag">10 个步骤</span></div>
    <p className="cmx-sub">从产品定义到第 30 天复盘。确定规格后等你备货，发布、建广告和启用都要你确认。</p>
    <fieldset disabled={!ready || busy}>
      <div className="cmx-row">
        <button className="dsx-btn sm" aria-pressed={!fresh} disabled={!reports.length} onClick={()=>setFresh(false)}>复用选品报告 · {reports.length}</button>
        <button className="dsx-btn sm" aria-pressed={fresh} onClick={()=>setFresh(true)}>新做规格分析</button>
      </div>
      {fresh ? <>
        <div className="cmx-grid">
          <label>品类词、类目编号或 ASIN<input className="bw-staff-query" maxLength={120} value={query}
            placeholder="例如 electric kettle" onChange={e=>setQuery(e.target.value)}/></label>
          <label>站点<select value={site} onChange={e=>setSite(e.target.value)}>{sites.map(v=><option key={v}>{v}</option>)}</select></label>
          <label>样本数 · 10 至 100<input type="number" min={10} max={100} value={sample} onChange={e=>setSample(e.target.value)}/></label>
          <label>分析差评的商品数 · 0 至 20<input type="number" min={0} max={20} value={top} onChange={e=>setTop(e.target.value)}/></label>
        </div>
        <label className="cmx-checkbox"><input type="checkbox" checked={vision} onChange={e=>setVision(e.target.checked)}/>分析商品主图（需要视觉模型）</label>
        {valid && (points==null ? <small>{points===null?"未能估算，请检查市场数据配置或调整参数":"正在估算扣点…"}</small>
          : <label className="cmx-checkbox"><input className="bw-staff-agree" type="checkbox" checked={accepted===signature}
            onChange={e=>setAccepted(e.target.checked?signature:"")}/>确认使用 Sorftime，预计 {points} 点。命中缓存可节省点数，模型费用另计。</label>)}
      </> : <>
        <label>已完成的产品定义报告<select className="bw-staff-report" value={report} onChange={e=>setReport(e.target.value)}>
          {reports.map(r=><option key={r.id} value={r.id}>{r.site} · {r.query.length>9?r.query.slice(0,8)+"…":r.query} · {r.id.slice(-4)}</option>)}
        </select></label>
        <small>{selected?.title} · {selected?.query} · {selected?.at.slice(0,16).replace("T"," ")}<br/>直接使用已有的定义书，不重新扣点</small>
      </>}
      {preferred && !reports.some(r=>r.id===preferred) && <p className="cmx-warn">原报告不在最近的记录中，请核对当前选择。</p>}
      <div className="cmx-row"><button className="dsx-btn primary bw-staff-create" disabled={disabled} onClick={()=>void start()}>
        {busy?"创建中…":"创建新品工作单"}<ArrowRight size={16}/></button>
        {!ready && <small>先安装并启用四位员工</small>}
      </div>
    </fieldset>
    {error && <p role="alert" className="cmx-error">{error}</p>}
  </section>;
}

export default function Employees({report,items,roster,onDiscuss,onWork}:{
  report:string; items:MissionSummary[]; roster:Bot[]|null; onDiscuss:(ids:string[])=>void; onWork:()=>void;
}) {
  const [data,setData]=useState<Dashboard>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState("");
  const launches=items.filter(m=>m.workflow==="new_product");
  useEffect(()=>{
    let alive=true;
    void dashboard().then(d=>{if(alive)setData(d);}).catch(e=>{if(alive)setError(messageOf(e));});
    return ()=>{alive=false;};
  },[]);
  async function apply(action:"team"|"check") {
    setError(""); setBusy(action);
    try {
      const result=await updateEmployees(action);
      setData(d=>d && {...d,...result}); announceBots();
    } catch(e) { setError(messageOf(e)); }
    finally { setBusy(""); }
  }
  if (!data) return <div className="bx-loading" role="status">{error || "读取数字员工…"}</div>;
  // 日检和聊天用同一个员工 id。名册轮询还能立刻反映改名、停用和引擎状态。
  const team=data.employees.map(person=>({person,bot:roster?.find(b=>b.id===person.id && b.kind==="agent" && b.persona)}));
  const ready=team.every(({person,bot})=>bot?.enabled ?? person.enabled);
  const available=team.flatMap(({bot})=>bot?.ready && bot.enabled ? [bot.id] : []);
  const installed=data.employees.every(p=>!!p.id);
  return <div className="cmx bw-staff">
    <section className="cmx-box">
      <div className="cmx-row bw-staff-head"><Boxes size={18}/><h3>运营团队</h3>
        {installed && <div className="bw-staff-tools">
          <button type="button" className="dsx-btn sm bw-staff-discuss" onClick={()=>onDiscuss(available)}>
            <MessagesSquare size={16}/>群聊讨论</button>
          <button type="button" className="dsx-btn sm bw-staff-work" onClick={onWork}>
            <ClipboardList size={16}/>派工作单</button>
        </div>}
        {!installed ? <button className="dsx-btn primary cmx-refresh bw-staff-install" disabled={!!busy} onClick={()=>void apply("team")}>
          {busy?"准备中…":"安装并开启每日检查"}</button> :
          <button className="dsx-btn sm cmx-refresh bw-staff-check" disabled={!!busy} onClick={()=>void apply("check")}>
            <RefreshCw size={14}/>{busy?"检查中…":"立即检查"}</button>}
      </div>
      <p className="cmx-sub">{installed ? (ready?"每日按 UTC 检查，列出变动 ≥ 15% 的市场指标。":
        <>请到<Link className="cmx-link" to="/capabilities?tab=agents">能力市场 → 智能体 → Bot 名册</Link>启用已停用的员工。</>) :
        "加入四位分身，每天检查已有数据、清理过期缓存。保留已有的店铺授权设置。"}</p>
      <div className="bw-staff-grid">{team.map(({person,bot})=>
        <EmployeeRow person={person} bot={bot} loading={!roster} key={person.id || person.key}/>)}</div>
      {error && <p role="alert" className="cmx-error">{error}</p>}
    </section>
    <Start key={report} ready={ready} preferred={report} reports={data.reports}/>
    {!!launches.length && <section className="cmx-box"><h3>最近的新品工作单</h3>
      {launches.slice(0,8).map(m=><div key={m.id}><div className="cmx-row">
        <Link className="cmx-link" to={"/bots/"+m.id}>{m.title}</Link><small>{MISSION_STATUS[m.status].label}</small>
      </div><p className="cmx-sub">{m.now}</p></div>)}
    </section>}
  </div>;
}
