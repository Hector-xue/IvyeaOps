import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, ChevronDown, ClipboardCheck, ListChecks, Scale } from "lucide-react";
import { Button, Card, Notice, Pill, Segmented } from "../../components/ds";
import type { Bot } from "../../api/bots";
import { cancelDiscussion, discussionToMission, getDiscussion, type Discussion, type DiscussEntry } from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import { MarkdownReport } from "../../lib/reportFormat";
import BotMark from "./BotMark";
import { announceBots } from "./useBots";
import { ago } from "./labels";

export const DISC_STATUS = {
  running: ["讨论中","info"], done: ["已完成","good"], failed: ["未完成","bad"], cancelled: ["已停止","neutral"],
} as const;

// 只摘原文第一段。表格和代码完整展示，长段落优先在句末停下。
function excerpt(e:DiscussEntry) {
  if(e.error || (e.text.length<=164 && e.text.split("\n").length<=4))return "";
  const first=e.text.trim().split(/\n\s*\n/)[0];
  if(/^(?:\||```)/m.test(first))return "";
  if(first.length<=164)return first===e.text.trim()?"":first;
  const start=first.slice(0,164);
  const stop=Math.max(start.lastIndexOf("。"), start.lastIndexOf("！"), start.lastIndexOf("？"));
  const part=stop>=60 ? start.slice(0,stop+1) : start.trimEnd()+"…";
  return (part.match(/\*\*/g)?.length||0)%2 ? part+"**" : part;
}

function Reply({entry:e,bot,name,expanded,toggle}:{entry:DiscussEntry;bot?:Bot;name:string;expanded:boolean;toggle:()=>void}) {
  const ref = useRef<HTMLLIElement>(null);
  const preview=excerpt(e);
  return <li ref={ref} className="bw-disc-reply">
    <div className="bw-disc-by">
      <BotMark bot={bot} id={e.bot} label={name} size={26}/><b>{name}</b>
      <time>{new Date(e.at*1000).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",hour12:false})}</time>
    </div>
    {e.error ? <Notice tone="bad">{e.error}</Notice> :
      <div className="bw-disc-text"><MarkdownReport text={preview && !expanded ? preview : e.text}/></div>}
    {preview && <button type="button" className="bw-disc-link bw-disc-more" aria-expanded={expanded}
      onClick={()=>{
        if(expanded && (ref.current?.getBoundingClientRect().top ?? 0)<70)
          ref.current?.scrollIntoView({block:"start"});
        toggle();
      }}>{expanded?"收起":"阅读全文"}<ChevronDown size={13}/></button>}
  </li>;
}

function Minutes({d,roster,back,onStop}:{d:Discussion;roster:Bot[];back:()=>void;onStop:(value:Discussion)=>void}) {
  const nav=useNavigate();
  const [goal,setGoal]=useState(d.summary?.goal || "");
  const [editing,setEditing]=useState(false);
  const [err,setErr]=useState("");
  const [busy,setBusy]=useState(false);
  const [filter,setFilter]=useState("all");
  const [opened,setOpened]=useState<number[]>([]);
  const [state,tone]=DISC_STATUS[d.status];
  const bot=(id:string)=>roster.find(b=>b.id===id);
  const name=(id:string)=>bot(id)?.label || id;
  const running=d.status==="running";
  const rounds=Array.from({length:d.rounds},(_,i)=>i+1);
  const entries=d.entries.map((entry,i)=>({entry,i})).filter(({entry})=>filter==="all" || String(entry.round)===filter);
  const foldable=entries.filter(({entry})=>!!excerpt(entry));
  const all=foldable.every(({i})=>opened.includes(i));
  const next=d.entries.length;
  async function make() {
    if(busy || !goal.trim() || goal.trim().length<4)return;
    setBusy(true);setErr("");
    try {
      const m=await discussionToMission(d.id,goal.trim());
      announceBots();nav("/bots/"+m.id);
    } catch(e) {setErr(errText(e,"未能创建工作单"));setBusy(false);}
  }
  async function stop() {
    setBusy(true);setErr("");
    try { onStop(await cancelDiscussion(d.id)); }
    catch(e){setErr(errText(e,"未能停止讨论"));}
    finally{setBusy(false);}
  }
  return <div className="bxe-disc bw-disc">
    <Card className="bw-disc-top">
      <div className="bw-disc-line">
        <button className="bw-disc-link" type="button" onClick={back}><ArrowLeft size={15}/>全部讨论</button>
        <Pill tone={tone} dot={running}>{state}</Pill>
        {running && <Button size="sm" kind="ghost" icon="stop" disabled={busy} onClick={()=>void stop()}>停止讨论</Button>}
      </div>
      <h2 className="bxe-disc-topic">{d.topic}</h2>
      <div className="bw-disc-meta">{d.bots.length} 位成员 · {d.rounds} 轮 · 主持人 {name(d.host)} · {ago(d.created_at)}</div>
      {d.error && <Notice tone="bad">{d.error}</Notice>}
      {running && <div role="status" className="bw-disc-progress">
        <progress value={d.done_calls} max={d.calls}/>
        <span>{next>=d.bots.length*d.rounds ? name(d.host)+" 正在整理结论" :
          "第 "+(Math.floor(next/d.bots.length)+1)+" 轮 · "+name(d.bots[next%d.bots.length])+" 正在思考"}</span>
        <span>{d.done_calls} / {d.calls}</span></div>}
      {d.summary && <div className="bxe-sum">
        <div className="bw-disc-summary"><h3><ClipboardCheck size={17}/>讨论结论</h3>
          <div className="bw-disc-text"><MarkdownReport text={d.summary.conclusion}/></div></div>
        {!!d.summary.disagreements.length && <div className="bw-disc-split">
          <h3><Scale size={17}/>仍有分歧</h3>
          {d.summary.disagreements.map((x,i)=><div key={i} className="bw-disc-text"><MarkdownReport text={x}/></div>)}</div>}
        {d.mission ? <Link className="dsx-btn" to={"/bots/"+d.mission}>打开工作单</Link> : d.status==="done" &&
          <div className="bxe-form bw-disc-task">
            {(editing || d.summary.goal) && <div><h3><ListChecks size={17}/>工作目标</h3>
              <textarea aria-label="工作目标" rows={2} maxLength={6000} value={goal} disabled={busy} autoFocus={editing}
                onChange={e=>setGoal(e.target.value)} placeholder="想让团队执行什么？写清要做的事和希望得到的结果。"/></div>}
            <div className="bw-disc-line">
              <small>{editing || d.summary.goal ? "讨论纪要会随工作单附上" : "有了明确目标，再交给团队执行"}</small>
              {editing || d.summary.goal ?
                <Button icon="bots" kind="primary" disabled={busy||goal.trim().length<4} onClick={()=>void make()}>
                  {busy?"正在创建…":"做成工作单"}</Button> :
                <Button icon="plus" onClick={()=>setEditing(true)}>填写工作目标</Button>}
            </div>
          </div>}
      </div>}
      {err && <Notice tone="bad">{err}</Notice>}
    </Card>
    {!!d.entries.length && <Card className="bw-disc-log" title="发言记录"
      actions={foldable.length>0 && <button type="button" className="bw-disc-link bw-disc-expand" aria-expanded={all}
        onClick={()=>setOpened(all?[]:foldable.map(({i})=>i))}>{all?"全部收起":"全部展开"}</button>}>
      {rounds.length>1 && <Segmented value={filter} onChange={setFilter}
        options={[{value:"all",label:"全部"},...rounds.map(r=>({value:String(r),label:"第 "+r+" 轮"}))]}/>}
      {!entries.length && <p className="bw-disc-meta">{running?"这一轮还没开始":"这一轮没有发言记录"}</p>}
      {rounds.map(r=>{
        const group=entries.filter(({entry})=>entry.round===r);
        if(!group.length)return null;
        return <section key={r}>
          {filter==="all" && rounds.length>1 && <div className="bw-disc-round">第 {r} 轮</div>}
          <ol className="bxe-turns">{group.map(({entry:e,i})=>
            <Reply key={i} entry={e} bot={bot(e.bot)} name={name(e.bot)} expanded={opened.includes(i)}
              toggle={()=>setOpened(ids=>ids.includes(i)?ids.filter(n=>n!==i):[...ids,i])}/>)}</ol>
        </section>;
      })}
    </Card>}
  </div>;
}

export default function DiscussReader({id,roster,back}:{id:string;roster:Bot[];back:()=>void}) {
  const [d,setD]=useState<Discussion>();
  const [error,setError]=useState("");
  const [attempt,retry]=useState(0);
  const [stopped,setStopped]=useState(false);
  useEffect(()=>{
    if(stopped)return;
    let live=true;
    let timer:number|undefined;
    async function poll() {
      try {
        const value=await getDiscussion(id);
        if(!live)return;
        setError("");setD(value);
        if(value.status==="running")timer=window.setTimeout(poll,2500);
      } catch(e){if(live)setError(errText(e,"读不到这场讨论"));}
    }
    void poll();
    return ()=>{live=false;clearTimeout(timer);};
  },[id,attempt,stopped]);
  return <>
    {error && <Notice tone="bad">{error} <button className="dsx-btn" onClick={()=>retry(n=>n+1)}>重试</button></Notice>}
    {d ? <Minutes key={d.status} d={d} roster={roster} back={back}
      onStop={x=>{setStopped(true);setError("");setD(x);}}/> :
      <Card><button type="button" className="bw-disc-link" onClick={back}><ArrowLeft size={14}/>全部讨论</button>
        {!error && <div className="bx-loading">正在读取讨论…</div>}</Card>}
  </>;
}
