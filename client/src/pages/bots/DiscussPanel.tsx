import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, MessagesSquare, Trash2 } from "lucide-react";
import { Button, Card, EmptyState, Notice, Pill, Segmented } from "../../components/ds";
import FieldSelect from "../../components/ds/FieldSelect";
import { useConfirm } from "../../components/ConfirmDialog";
import type { Bot } from "../../api/bots";
import { deleteDiscussion, listDiscussions, startDiscussion, type DiscussionRow } from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import BotMark from "./BotMark";
import { ago } from "./labels";
import DiscussReader, { DISC_STATUS } from "./DiscussReader";
import "./discussion.css";

const examples=[
  ["评估新品","想在美国站卖旅行收纳包，首批预算 3 万元。先试哪种规格，最大的风险是什么？"],
  ["调整广告","近 7 天广告花费涨了 30%，订单量没变。先排查什么，再决定要不要降预算？"],
  ["安排补货","可售库存 180 件，近 30 天售出 120 件，到货需要 35 天。首批补多少合适？"],
];
export default function DiscussPanel({ roster, participants }: { roster: Bot[]; participants: string[] }) {
  const [rows,setRows]=useState<DiscussionRow[]|null>(null);
  const [limits,setLimits]=useState({max_bots:5,max_rounds:3});
  const [open,setOpen]=useState("");
  const [topic,setTopic]=useState("");
  const [selection,setPicked]=useState(participants);
  const [rounds,setRounds]=useState("2");
  const [host,setHost]=useState("");
  const [err,setErr]=useState("");
  const [busy,setBusy]=useState(false);
  const [attempt,retry]=useState(0);
  const confirm=useConfirm();
  const panel=useRef<HTMLDivElement>(null);
  const input=useRef<HTMLTextAreaElement>(null);
  const agents=roster.filter(b=>b.kind==="agent" && b.ready && b.enabled);
  const picked=selection.filter(id=>agents.some(b=>b.id===id)).slice(0,limits.max_bots);
  const chair=agents.find(b=>b.id===host)?.id || "";
  const change=useCallback((id:string)=>{
    panel.current?.closest(".content")?.scrollTo({top:0,behavior:"instant"});
    setErr("");setOpen(id);
  },[]);
  useEffect(()=>{
    if(open)return;
    let live=true;
    let timer:number|undefined;
    async function load(){
      try {
        const r=await listDiscussions();
        if(!live)return;
        setRows(r.items);setLimits({max_bots:r.max_bots,max_rounds:r.max_rounds});
        setRounds(n=>String(Math.min(+n,r.max_rounds)));
        if(r.items.some(x=>x.status==="running"))timer=window.setTimeout(load,5000);
      } catch(e){if(live){setRows([]);setErr(errText(e,"读不到讨论"));}}
    }
    void load();
    return ()=>{live=false;clearTimeout(timer);};
  },[open,attempt]);
  async function remove(r:DiscussionRow) {
    if(!await confirm({title:"删除讨论记录？",message:"将删除这个议题的全部发言和结论。已创建的工作单会保留。",danger:true,confirmText:"删除讨论"}))return;
    try {await deleteDiscussion(r.id); retry(n=>n+1);}
    catch(e){setErr(errText(e,"没删掉"));}
  }
  async function start() {
    if(busy)return;
    setBusy(true);setErr("");
    try {
      const d=await startDiscussion({topic:topic.trim(),bots:picked,rounds:Number(rounds),host:chair});
      setTopic("");change(d.id);
    } catch(e){setErr(errText(e,"没开始讨论"));}
    finally{setBusy(false);}
  }
  const calls=picked.length*Number(rounds)+1;
  const remaining=6-topic.trim().length;
  const first=agents.find(b=>b.id===picked[0]);
  return <div ref={panel} className="bw-disc-page">
    {open ? <DiscussReader key={open} id={open} roster={roster} back={()=>change("")}/> :
    <div className="bxe-stack">
      <Card title="想讨论什么？" actions={rows?.length ?
        <button type="button" className="bw-disc-link" disabled={busy} onClick={()=>change(rows[0].id)}>最近讨论<ArrowRight size={14}/></button> : null}
        desc="成员轮流发言，主持人整理结论和分歧。你可以把结论转成工作单。">
        <div className="bxe-form bw-disc-form">
          <textarea ref={input} rows={3} value={topic} maxLength={3000} disabled={busy}
            aria-label="讨论的问题" placeholder="写下要做的决定，带上数据、预算或时间限制"
            onChange={e=>setTopic(e.target.value)}/>
          {!topic && <div className="bw-disc-ideas">试填{examples.map(([title,example])=>
            <button key={title} className="bw-disc-link" type="button" onClick={()=>{setTopic(example);input.current?.focus();}}>{title}</button>)}</div>}
          <div className="bw-disc-line"><b className="bxe-lb">参与成员</b>
            <small>已选 {picked.length} / {limits.max_bots} 位</small></div>
          <div className="bxe-checks">
            {agents.map(b=><label key={b.id} title={b.role || b.label}>
              <input type="checkbox" checked={picked.includes(b.id)}
                disabled={busy || (!picked.includes(b.id) && picked.length>=limits.max_bots)}
                onChange={e=>setPicked(e.target.checked?[...picked,b.id]:picked.filter(x=>x!==b.id))}/>
              <BotMark bot={b} id={b.id} size={24}/>
              <span><b>{b.label}</b>{b.role && <small>{b.role}</small>}</span>
              <Check className="bw-disc-check" size={15}/>
            </label>)}
          </div>
          {agents.length<2 && <Notice>至少需要两位可用的成员，可在「此刻」添加分身。</Notice>}
          <div className="bw-disc-controls">
            <div><b>讨论轮数</b><Segmented value={rounds} onChange={setRounds}
              options={Array.from({length:limits.max_rounds},(_,i)=>({value:String(i+1),label:String(i+1)+" 轮"}))}/></div>
            <div><b>主持人</b><FieldSelect title="主持人" value={chair} onChange={setHost} disabled={busy}
              options={[{value:"",label:first ? first.label+"（默认）":"首位参与者",sub:"随参与顺序选择"},
                ...agents.map(b=>({value:b.id,label:b.label,sub:b.role||undefined}))]}/></div>
          </div>
          <div className="bxe-acts">
            <small>{picked.length<2 ? "请至少选择两位成员" : remaining>0 && topic ? "议题还需 "+remaining+" 个字" :
              calls+" 次模型调用，含主持人总结"} · 只讨论，不执行操作</small>
            <Button kind="primary" icon="comment" disabled={busy||picked.length<2||remaining>0}
              onClick={()=>void start()}>{busy?"正在开始…":"开始讨论"}</Button>
          </div>
        </div>
      </Card>
      {err && <Notice tone="bad">{err} <button className="bw-disc-link" onClick={()=>{setErr("");retry(n=>n+1);}}>刷新记录</button></Notice>}
      <Card title="讨论记录">
        {!rows ? <div className="bx-loading">读取中…</div> : !rows.length ?
          <EmptyState icon="comment" compact title="还没有讨论" desc="讨论结束后，可以在这里回看结论和发言。"/> :
          <ul className="bxe-disc-list">{rows.map(r=>{
            const [title,tone]=DISC_STATUS[r.status];
            return <li key={r.id}>
              <button type="button" className="bxe-disc-row" disabled={busy} onClick={()=>change(r.id)}>
                <MessagesSquare size={18}/><span><b>{r.topic}</b>
                  <small><Pill tone={tone} dot={r.status==="running"}>{title}</Pill>
                    {r.bots.length} 位 · {r.rounds} 轮 · {ago(r.created_at)}{r.mission?" · 已建工作单":""}</small>
                </span><ArrowRight size={16}/>
              </button>
              <button type="button" className="bw-disc-delete" aria-label="删除讨论记录"
                disabled={r.status==="running" || busy} onClick={()=>void remove(r)}><Trash2 size={15}/></button>
            </li>;
          })}</ul>}
      </Card>
    </div>}
  </div>;
}
