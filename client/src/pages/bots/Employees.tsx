import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, ChartNoAxesCombined, ClipboardList, Database, MessagesSquare, PackageCheck, RefreshCw, Rocket, Telescope } from "lucide-react";
import { setBotPref, type Bot, type MissionSummary } from "../../api/bots";
import { createLaunch, dashboard, updateEmployees, type Dashboard, type Employee, type SpecReport } from "../../api/digital";
import { Card, Notice, Switch } from "../../components/ds";
import { insightEstimate } from "../../api/insight";
import { messageOf } from "../../api/listing";
import { announceBots } from "./useBots";
import { ago, MISSION_STATUS } from "./labels";
import EmployeeChat from "./EmployeeChat";
import "../workbench/commerce/commerce.css";
import "./employees.css";

const jobs = {
  scout: [Telescope, "看市场，挑选潜力商品"],
  listing: [PackageCheck, "写文案，检查上架状态"],
  ads: [ChartNoAxesCombined, "查花费，找出浪费的预算"],
  data: [Database, "查缺失或过期的报表"],
} as const;
const sites = ["US","UK","DE","FR","IT","ES","CA","MX","JP","AU","IN","AE"];

function EmployeeRow({person,bot,loading,restore,busy}:{
  person:Employee; bot?:Bot; loading:boolean; restore:()=>void; busy:boolean;
}) {
  const [Icon,job]=jobs[person.key];
  const enabled=bot?.enabled ?? person.enabled;
  return <article className="bw-staff-role" data-role={person.key}>
    <span className="bw-staff-icon"><Icon size={20}/></span>
    <div className="bw-staff-who">
      <h3>{bot?.label || person.name}</h3>
      <p>{job}</p>
    </div>
    {!enabled ? <button type="button" className="dsx-btn bw-staff-restore" disabled={busy} onClick={restore}>恢复使用</button>
      : bot && !bot.ready ? <Link className="bw-staff-fix" to="/capabilities?tab=agents">检查智能体</Link>
      : <EmployeeChat person={person} bot={bot} loading={loading}/>}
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
    <p className="cmx-sub">发布商品、创建广告和启动投放前，都会请你确认。</p>
    {!ready && <p role="alert" className="cmx-warn">新品上市需要四位员工协作，请先恢复已停用的员工。</p>}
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
        </div>
        <details><summary>分析范围 · {sample} 件商品，{top} 件查差评{vision?"，含主图":""}</summary>
        <div className="cmx-grid">
          <label>样本数 · 10 至 100<input type="number" min={10} max={100} value={sample} onChange={e=>setSample(e.target.value)}/></label>
          <label>分析差评的商品数 · 0 至 20<input type="number" min={0} max={20} value={top} onChange={e=>setTop(e.target.value)}/></label>
        </div>
        <label className="cmx-checkbox"><input type="checkbox" checked={vision} onChange={e=>setVision(e.target.checked)}/>分析商品主图（需要视觉模型）</label></details>
        {valid && (points==null ? <small>{points===null?"未能估算，请检查市场数据配置或调整参数":"正在估算扣点…"}</small>
          : <label className="cmx-checkbox"><input className="bw-staff-agree" type="checkbox" checked={accepted===signature}
            onChange={e=>setAccepted(e.target.checked?signature:"")}/>确认使用 Sorftime，预计 {points} 点。命中缓存可节省点数，模型费用另计。</label>)}
      </> : <>
        <label>已完成的产品定义报告<select className="bw-staff-report" value={report} onChange={e=>setReport(e.target.value)}>
          {reports.map(r=><option key={r.id} value={r.id}>{r.site} · {r.query} · {r.id.slice(-4)}</option>)}
        </select></label>
        <small>{selected?.title} · {selected?.query} · {selected?.at.slice(0,16).replace("T"," ")}<br/>直接使用已有的定义书，不重新扣点</small>
      </>}
      {preferred && !reports.some(r=>r.id===preferred) && <p className="cmx-warn">原报告不在最近的记录中，请核对当前选择。</p>}
      <div className="cmx-row"><button className="dsx-btn primary bw-staff-create" disabled={disabled} onClick={()=>void start()}>
        {busy?"创建中…":"创建新品工作单"}<ArrowRight size={16}/></button>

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
  const [attempt,retry]=useState(0);
  const [creating,setCreating]=useState(!!report);
  const launches=items.filter(m=>m.workflow==="new_product");
  useEffect(()=>{
    let alive=true;
    setError("");
    void dashboard().then(d=>{if(alive)setData(d);}).catch(e=>{if(alive)setError(messageOf(e));});
    return ()=>{alive=false;};
  },[attempt]);
  async function apply(action:"check"|"schedule"|"restore", id?:string) {
    if (busy) return;
    setError(""); setBusy(action);
    try {
      if (action==="restore" && id) {
        await setBotPref(id,{enabled:true});
        announceBots();
        retry(n=>n+1);
      } else if (action!=="restore") {
        const result=await updateEmployees(action,action==="schedule" ? !data?.scheduled : undefined);
        setData(d=>d && {...d,...result});
      }
    } catch(e) { setError(messageOf(e)); }
    finally { setBusy(""); }
  }
  if (!data) return error ? <Notice tone="bad">{error} <button className="dsx-btn" onClick={()=>retry(n=>n+1)}>重试</button></Notice>
    : <div className="bx-loading" role="status">正在查看团队…</div>;
  const team=data.employees.map(person=>({person,bot:roster?.find(b=>b.id===person.id && b.kind==="agent" && b.persona)}));
  const ready=team.length===4 && team.every(({person,bot})=>bot?.enabled ?? person.enabled);
  const available=team.flatMap(({bot})=>bot?.ready && bot.enabled ? [bot.id] : []);
  const checked=team.filter(({person})=>person.last);
  return <div className="bw-staff">
    <Card title="找谁帮忙？" desc="直接聊，或点示例带入问题。">
      <div className="bw-staff-grid">{team.map(({person,bot})=>
        <EmployeeRow person={person} bot={bot} loading={!roster} key={person.id || person.key} busy={!!busy}
          restore={()=>void apply("restore",person.id)}/>)}</div>
      <div className="bw-staff-tools">
        <button type="button" className="dsx-btn bw-staff-discuss" disabled={available.length<2} onClick={()=>onDiscuss(available)}>
          <MessagesSquare size={16}/>一起讨论</button>
        <button type="button" className="dsx-btn primary bw-staff-work" onClick={onWork}>
          <ClipboardList size={16}/>派工作单</button>
      </div>
      {roster && available.length<2 && <p className="bw-staff-sub">至少两位员工可用时可以一起讨论。<Link to="/capabilities?tab=agents">查看名册</Link></p>}
    </Card>
    <Card title="新品上市" desc="从选品到上架、投放，跟进到第 30 天复盘。"
      actions={<button type="button" className="dsx-btn sm bw-staff-launch" aria-expanded={creating}
        onClick={()=>setCreating(!creating)}><Rocket size={15}/>{creating?"收起":"开始上新"}</button>}>
      {creating && <div className="cmx"><Start key={report} ready={ready} preferred={report} reports={data.reports}/></div>}
      {launches.slice(0,8).map(m=><Link key={m.id} className="bw-staff-order" to={"/bots/"+m.id}>
        <span><strong>{m.title}</strong><small>{m.now}</small></span><span>{MISSION_STATUS[m.status].label}</span><ArrowRight size={16}/>
      </Link>)}
    </Card>
    <Card title="运营检查" desc="看市场异动、在售状态、广告和数据连接。只用已有记录。"
      actions={<button className="dsx-btn sm bw-staff-check" disabled={!!busy} onClick={()=>void apply("check")}>
        <RefreshCw size={14}/>{busy==="check"?"检查中…":"立即检查"}</button>}>
      <label className="bw-staff-auto"><Switch checked={data.scheduled} disabled={!!busy} onChange={()=>void apply("schedule")}/>
        每天自动检查并清理过期缓存</label>
      {checked.map(({person:p,bot})=><details key={p.key} className="bw-staff-note">
        <summary><strong>{bot?.label||p.name}</strong><span>{p.last!.summary}</span><small>{ago(p.last!.checked)}</small></summary>
        <p>{p.daily} · {new Date(p.last!.checked*1000).toLocaleString()}</p>
        {p.last!.notes.map((note,i)=><p key={i}>{note}</p>)}
      </details>)}
    </Card>
    {error && <Notice tone="bad">{error}</Notice>}
  </div>;
}
