import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ChartNoAxesCombined, ClipboardList, Database, MessagesSquare, PackageCheck, RefreshCw, Telescope } from "lucide-react";
import { setBotPref, type Bot, type MissionSummary } from "../../api/bots";
import { dashboard, updateEmployees, type Dashboard, type Employee } from "../../api/digital";
import { Card, Notice, Switch } from "../../components/ds";
import LaunchStart from "./LaunchStart";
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

export default function Employees({report,items,roster,onDiscuss,onWork}:{
  report:string; items:MissionSummary[]; roster:Bot[]|null; onDiscuss:(ids:string[])=>void; onWork:()=>void;
}) {
  const [data,setData]=useState<Dashboard>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState("");
  const [attempt,retry]=useState(0);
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
    <LaunchStart key={report} ready={ready} preferred={report} reports={data.reports}>
      {launches.slice(0,8).map(m=><Link key={m.id} className="bw-staff-order" to={"/bots/"+m.id}>
        <span><strong>{m.title}</strong><small>{m.now}</small></span><span>{MISSION_STATUS[m.status].label}</span><ArrowRight size={16}/>
      </Link>)}
    </LaunchStart>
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
