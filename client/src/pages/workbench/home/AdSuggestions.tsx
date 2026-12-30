import { ReportNotice } from "./ReportWarnings";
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
      <b className="lxo-target">{c.name}</b>
      {r.match && <Pill tone="neutral">{r.match}</Pill>}
      {c.plan.op && <b>{c.plan.before} → {c.plan.after} {r.currency}</b>}
    </div>
    <div className="ads-context">{[r.shop,r.site,r.target,r.expression,r.linked||r.asin,!r.linked&&r.msku,r.word && r.campaign,r.word && r.group].filter(Boolean).join(" › ")}
      {Number(r.sku_count)>1 && <span> · 同组多个商品，指标按组展示</span>}
      {r.target_count!=null && <span> · 关联 {r.target_count} 项投放</span>}
      {r.id && <span> · 投放 ID {r.id}</span>}
    </div>
    <div className="lxo-metrics"><span>{r.currency}</span>
      {["bid","suggested","impressions","clicks","ads_cost","ads_sales","ads_orders","acos","conversion","cpc","profit","margin","fba_available"].filter(k=>r[k]!=null).map(k=>
        <span key={k}>{labels[k]} {display(k,r[k])}</span>)}</div>
    {r.profit_window && <small>商品结算期 {r.profit_window}</small>}
    {r.organic_rank && <small>　自然排名 {r.organic_rank}</small>}
    {r.ad_rank && <small>　广告排名 {r.ad_rank}</small>}
    <div className="lxo-rule">{c.reason}。{c.basis}</div>
    {ai && c.ai && <p><b>AI · {c.ai.priority}优先级</b>　{c.ai.advice}</p>}
  </div>;
}

type View="campaign"|"terms"|"keywords"|"queries"|"targets";
export default function AdSuggestions({scope,warehouse,ai,onGoTickets}:{scope:CampaignScope|"settlement";warehouse:WarehouseContext;ai:boolean;onGoTickets:()=>void}){
  const [view,setView]=useState<View>("keywords");
  const [query,search]=useState("");
  const [filter,filterBy]=useState("");
  const [share,allow]=useState(false);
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
  useEffect(()=>{choose([]);setCreated(false)},[ai,shop,query,filter,share]);
  useEffect(()=>{filterBy("");search("");allow(false)},[report]);
  const shops=[...new Set(data?.items.map(c=>String(c.row.shop||"")).filter(Boolean))];
  const items=data?.items??[];
  const actions=[...new Set(items.map(c=>c.action))];
  const selected=items.filter(c=>(!shop||c.row.shop===shop) && (!filter||filter===c.action) &&
    [c.name,c.row.campaign,c.row.group,c.row.match,c.row.target,c.row.linked,c.row.asin,c.row.msku,c.row.id,c.row.site].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const candidates=selected.filter(c=>!ai||c.ai);
  if(ai)candidates.sort((a,b)=>"高中低".indexOf(a.ai!.priority)-"高中低".indexOf(b.ai!.priority));
  async function act(review:boolean){
    if(!data)return;
    const ticket=seq.current;
    const params={revision,scope:report,goal:Number(goal),fingerprint:data.fingerprint};
    busySet(true);fail("");
    try{
      if(review){
        const r=await analyze({...params,shop,ids:selected.map(c=>c.id),context:share});
        if(ticket===seq.current){setData(r);choose([])}
      }else{
        await createTasks({...params,ids,ai});
        if(ticket===seq.current){setCreated(true);choose([])}
      }
    }catch(e){if(ticket===seq.current)fail(errText(e,"处理失败"))}
    finally{if(ticket===seq.current)busySet(false)}
  }
  return <Card title={ai?"AI 分析":"规则引擎"} desc={ai?"仅分析当前筛选的候选，默认隐藏原词和商品。":"按本机报表核对投放。昨日数据和低样本优先等待归因。"}
    actions={<StoreRefresh scope={report}>{null}</StoreRefresh>}>
    <div className="ads-proof-tools">
      {scope!=="settlement" && <Segmented<View> value={view} onChange={v=>{setView(v);store("")}} options={[
        {value:"keywords",label:"关键词"},{value:"queries",label:"搜索词明细"},{value:"terms",label:"搜索词"},{value:"targets",label:"商品投放"},{value:"campaign",label:"活动"}]}/>}
      {(shops.length>1||shop) && <Select<string> icon="store" value={shop} onChange={store} options={[{value:"",label:"全部店铺"},...shops.map(value=>({value,label:value}))]}/>}
      <label>目标 ACOS <input className="dsx-input" type="number" min=".01" step="any" value={goal} onChange={e=>target(e.target.value)}/> %</label>
      {ai&&view!=="campaign"&&scope!=="settlement" && <label><input type="checkbox" checked={share} onChange={e=>allow(e.target.checked)}/>将词、匹配方式和关联商品资料一同交给分析模型</label>}
      {ai&&<Button kind="primary" onClick={()=>act(true)} disabled={!selected.length||busy||data?.stale}>{busy?"处理中…":"生成 AI 优化建议"}</Button>}
    </div>
    <div className="ads-proof-tools">
      <input type="search" className="dsx-input" placeholder="关键词、ASIN、广告活动、广告组或投放 ID" aria-label="筛选优化建议" value={query} onChange={e=>search(e.target.value)}/>
      <Select<string> value={filter} onChange={filterBy} options={[{value:"",label:"全部建议"},...actions.map(value=>({value,label:value}))]}/>
    </div>
    {error && <Notice tone="bad">{error}</Notice>}
    {!error&&!data&&<Skeleton rows={3}/>}
    {data && (!data.fetched ? <EmptyState compact icon="ad-waste" title="该时段暂无报表" desc="正在核对本机记录，也可手动刷新。"/>:<>
      <div className="ads-proof-tools" data-fab-clear>
        <span>{data.period?.join(" 至 ")} · {data.count} 行 · {candidates.length} 条建议{view==="keywords"&&scope!=="settlement"?" · "+ new Set(candidates.map(c=>c.name)).size +" 个词 · "+candidates.filter(c=>c.plan.op==="keyword_bid").length+" 项调价":""}</span>
        {!!candidates.length && <>
          <label><input type="checkbox" checked={ids.length===candidates.length} onChange={e=>choose(e.target.checked?candidates.map(c=>c.id):[])}/> 全选</label>
          <Button kind="primary" disabled={!ids.length||busy||data.stale} onClick={()=>act(false)}>生成本机工单（{ids.length}）</Button>
        </>}
        {created && <Button onClick={()=>onGoTickets()}>查看工单</Button>}
      </div>
      {!!data.waiting && <Notice tone="neutral">{data.waiting} 条记录等待归因或积累点击。{report.endsWith("_1d")?"昨天的数据仅观察，请切到近 7 天或更长时段。":"可在看板查看全部明细。"}</Notice>}
      {created && <Notice tone="neutral">已保存到工单，同一批数据的相同记录只建一次。线上投放未变更。</Notice>}
      {(data.note || data.stale) && <ReportNotice state={["suggest", scope, data.note, data.stale]}>{data.note || "数据已过期或不完整，请刷新后再分析或生成工单。"}</ReportNotice>}
      {!candidates.length && !data.stale && <EmptyState compact icon="ad-waste" title={ai&&selected.length?"可对当前筛选的 "+selected.length+" 条候选进行 AI 分析":"当前筛选没有符合条件的建议"}/>}
      {candidates.map(c=><label key={c.id} className="ads-pick">
        <input type="checkbox" checked={ids.includes(c.id)} disabled={busy||data.stale} onChange={e=>choose(e.target.checked?[...ids,c.id]:ids.filter(i=>i!==c.id))}/>
        <Evidence candidate={c} ai={ai}/>
      </label>)}
    </>)}
  </Card>;
}
