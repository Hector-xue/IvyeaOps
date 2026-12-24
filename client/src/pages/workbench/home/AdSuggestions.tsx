import { useEffect, useRef, useState } from "react";
import { Button, Card, EmptyState, Notice, Pill, Segmented, Select, Skeleton } from "../../../components/ds";
import { analyze, createTasks, readAdvice, type Advice, type Candidate, type Scope } from "../../../api/adAdvice";
import type { CampaignScope } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { StoreRefresh } from "./storeData";
import { display, labels } from "./storeMetrics";
import type { WarehouseContext } from "./lingxingContext";
import "./ad-suggestions.css";

export function Evidence({candidate:c,ai}:{candidate:Candidate;ai:boolean}){
  const r=c.row;
  return <div className="ads-proof">
    <div className="ads-proof-title"><Pill tone={c.plan.op?"brand":"neutral"}>{c.action}</Pill>
      <b className="lxo-target">{[r.shop,r.site,r.word&&r.campaign,r.word&&r.group,c.name].filter(Boolean).join(" · ")}</b>
      {c.plan.op && <b>{c.plan.before} → {c.plan.after} {r.currency}</b>}
    </div>
    <div className="lxo-metrics"><span>{r.currency}</span>
      {["ads_cost","ads_sales","clicks","ads_orders","acos","conversion","cpc","profit"].filter(k=>r[k]!=null).map(k=>
        <span key={k}>{labels[k]} {display(k,r[k])}</span>)}</div>
    <div className="lxo-rule">{c.reason}。{c.basis}</div>
    {ai && c.ai && <p><b>AI · {c.ai.priority}优先级</b>　{c.ai.advice}</p>}
  </div>;
}

type View="campaign"|"terms"|"keywords";
export default function AdSuggestions({scope,warehouse,ai,onGoTickets}:{scope:CampaignScope|"settlement";warehouse:WarehouseContext;ai:boolean;onGoTickets:()=>void}){
  const [view,setView]=useState<View>("campaign");
  const report=scope==="settlement"?scope:scope.replace("campaign",view) as Scope;
  const [goal,target]=useState("30");
  const [shop,store]=useState("");
  const [data,setData]=useState<Advice>();
  const [error,fail]=useState("");
  const [busy,busySet]=useState(false);
  const [ids,choose]=useState<string[]>([]);
  const [created,setCreated]=useState(false);
  const seq=useRef(0);
  const {revision,version}=warehouse;
  useEffect(()=>{
    const ticket=++seq.current;
    fail("");choose([]);setData(undefined);busySet(false);setCreated(false);
    if(!(Number(goal)>0 && Number(goal)<=1000)){fail("请输入 0 至 1000 之间的目标 ACOS");return}
    const timer=setTimeout(()=>{
      readAdvice({revision,scope:report,goal:Number(goal)}).then(r=>{if(seq.current===ticket)setData(r)})
        .catch(e=>{if(seq.current===ticket)fail(errText(e,"读取建议失败"))});
    },160);
    return ()=>{clearTimeout(timer);++seq.current};
  },[revision,version,report,goal]);
  useEffect(()=>{choose([]);setCreated(false)},[ai,shop]);
  const shops=[...new Set(data?.items.map(c=>String(c.row.shop||"")).filter(Boolean))];
  const selected=(data?.items??[]).filter(c=>!shop||c.row.shop===shop);
  const candidates=selected.filter(c=>!ai||c.ai);
  if(ai)candidates.sort((a,b)=>"高中低".indexOf(a.ai!.priority)-"高中低".indexOf(b.ai!.priority));
  async function act(review:boolean){
    if(!data)return;
    const ticket=seq.current;
    const params={revision,scope:report,goal:Number(goal),fingerprint:data.fingerprint};
    busySet(true);fail("");
    try{
      if(review){
        const r=await analyze({...params,shop});
        if(ticket===seq.current){setData(r);choose([])}
      }else{
        await createTasks({...params,ids,ai});
        if(ticket===seq.current){setCreated(true);choose([])}
      }
    }catch(e){if(ticket===seq.current)fail(errText(e,"处理失败"))}
    finally{if(ticket===seq.current)busySet(false)}
  }
  return <Card title={ai?"AI 分析":"规则引擎"} desc={ai?"点击生成后，分析模型只会收到当前筛选的匿名指标和规则结论。":"按本机报表核对投放。昨日数据和低样本优先等待归因。"}
    actions={<StoreRefresh scope={report}>{null}</StoreRefresh>}>
    <div className="ads-proof-tools">
      {scope!=="settlement" && <Segmented<View> value={view} onChange={v=>{setView(v);store("")}} options={[
        {value:"campaign",label:"活动"},{value:"keywords",label:"关键词"},{value:"terms",label:"搜索词"}]}/>}
      {(shops.length>1||shop) && <Select<string> icon="store" value={shop} onChange={store} options={[{value:"",label:"全部店铺"},...shops.map(value=>({value,label:value}))]}/>}
      <label>目标 ACOS <input className="dsx-input" type="number" min=".01" step="any" value={goal} onChange={e=>target(e.target.value)}/> %</label>
      {ai&&<Button kind="primary" onClick={()=>act(true)} disabled={!selected.length||busy||data?.stale}>{busy?"处理中…":"生成 AI 优化建议"}</Button>}
    </div>
    {error && <Notice tone="bad">{error}</Notice>}
    {!error&&!data&&<Skeleton rows={3}/>}
    {data && (!data.fetched ? <EmptyState compact icon="ad-waste" title="该时段暂无报表" desc="正在核对本机记录，也可手动刷新。"/>:<>
      <div className="ads-proof-tools">
        <span>{data.period?.join(" 至 ")} · {data.count} 行 · {candidates.length} 条建议</span>
        {!!candidates.length && <>
          <label><input type="checkbox" checked={ids.length===candidates.length} onChange={e=>choose(e.target.checked?candidates.map(c=>c.id):[])}/> 全选</label>
          <Button kind="primary" disabled={!ids.length||busy||data.stale} onClick={()=>act(false)}>生成本机工单（{ids.length}）</Button>
        </>}
        {created && <Button onClick={()=>onGoTickets()}>查看工单</Button>}
      </div>
      {!!data.waiting && <Notice tone="neutral">{data.waiting} 条记录仍需等待归因或积累点击，暂不送交 AI。可在看板查看全部明细。</Notice>}
      {created && <Notice tone="neutral">已保存到工单，同一批数据的相同记录只建一次。线上投放未变更。</Notice>}
      {data.stale&&<Notice tone="warn">数据超过 24 小时，请刷新后再分析或生成工单。</Notice>}
      {!candidates.length && <EmptyState compact icon="ad-waste" title={ai&&selected.length?"可对当前筛选的 "+selected.length+" 条候选进行 AI 分析":"当前筛选没有符合条件的建议"}/>}
      {candidates.map(c=><label key={c.id} className="ads-pick">
        <input type="checkbox" checked={ids.includes(c.id)} disabled={busy||data.stale} onChange={e=>choose(e.target.checked?[...ids,c.id]:ids.filter(i=>i!==c.id))}/>
        <Evidence candidate={c} ai={ai}/>
      </label>)}
    </>)}
  </Card>;
}
