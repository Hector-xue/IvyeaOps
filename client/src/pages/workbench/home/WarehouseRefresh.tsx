import { useEffect, useRef, useState } from "react";
import { Clock3, RefreshCw } from "lucide-react";
import { ensureStoreReport, loadRefresh, saveRefresh, type WebRefresh, type WebRefreshScope } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { loadCustomDataSources } from "../../../lib/dataSource";
import "./warehouse-refresh.css";

export default function WarehouseRefresh({scope, site="", reload, revision, period, baseline, onPoints}:{
  period?:string;baseline?:string;onPoints?:(value:WebRefresh)=>void;
  scope:WebRefreshScope;revision?:string;site?:string;reload?:()=>void;
}) {
  const [value,setValue]=useState<WebRefresh>();
  const [open,setOpen]=useState(false);
  const [clock,setClock]=useState("08:00");
  const [typed,setQuery]=useState("");
  const query=baseline??typed;
  const [error,setError]=useState("");
  const [sendError,setSendError]=useState("");
  const [saving,setSaving]=useState(false);
  const seq=useRef(0), latest=useRef(reload), previous=useRef<number|undefined>(undefined);
  const points=useRef(onPoints);
  const waiting=useRef(false);
  points.current=onPoints;
  latest.current=reload;
  const browserZone=Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const active=value?.status==="queued"||value?.status==="running";
  const listing=scope==="listing";
  const market=scope==="market";
  const otherPlan=market && value?.enabled && value.plan_query && value.plan_query!==query;
  const otherJob=market && active && value?.job_query && value.job_query!==query;
  const campaign=/^(campaign|keywords|terms|products|targets|queries)_/.test(scope);
  const report=scope==="performance"||scope==="promotion_calendar"||scope==="settlement"||scope==="fba"||campaign;
  const lingxing=listing||report;
  const labels:Record<string,string>={performance:"产品表现",promotion_calendar:"活动日历",listing:"领星商品列表",settlement:"领星结算利润",fba:"领星 FBA 库存",own:"自有商品",keyword:"关键词",competitor:"竞品",market:"大盘",
    campaign_1d:"广告活动 · 昨天",campaign_7d:"广告活动 · 近 7 天",campaign_14d:"广告活动 · 近 14 天",campaign_30d:"广告活动 · 近 30 天"};
  if(campaign&&!scope.startsWith("campaign_")){
    const days=parseInt(scope.split("_")[1]);
    labels[scope]=({terms:"搜索词汇总",keywords:"关键词投放",products:"广告商品",queries:"搜索词归属",targets:"商品投放"} as Record<string,string>)[scope.split("_")[0]]+" · "+(days===1?"昨天":"近 "+days+" 天");
  }
  const zone=value?.zone||browserZone;
  useEffect(()=>{
    let timer:number, disposed=false;
    async function read() {
      const ticket=++seq.current;
      let delay=30000;
      try {
        const first=previous.current===undefined;
        let r=revision && first ? await ensureStoreReport(scope,revision,period) : await loadRefresh(scope,site,baseline);
        if(disposed || ticket!==seq.current)return;
        if(!lingxing && r.history_only) {
          setValue(r);
          void loadCustomDataSources(true);
          return;
        }
        if(!lingxing && (first || waiting.current) && (!market || baseline)) {
          // 先显示本地样本，再让服务器对缺失项排队。切换类目时等待前一个词读完。
          if(first && market)points.current?.(r);
          const busy=r.status==="running"||r.status==="queued";
          if(!busy)r=await saveRefresh(r,"ensure",r.clock,r.zone||"UTC",baseline);
          if(disposed || ticket!==seq.current)return;
          waiting.current=busy || !!(market && r.job_query && r.job_query!==baseline && (r.status==="queued"||r.status==="running"));
          if(!market && r.complete)latest.current?.();
        }
        if(disposed || ticket!==seq.current)return;
        if(revision && r.rev!==revision){latest.current?.();return;}
        if(previous.current===undefined){setClock(r.clock);setQuery(r.query||"");}
        else if(r.updated && previous.current!==r.updated && (r.done || r.status==="done" || (revision && r.status==="failed")))latest.current?.();
        if(market)points.current?.(r);
        previous.current=r.updated||0;
        setValue(r);setError("");
        if(r.status==="running"||r.status==="queued")delay=2500;
      } catch(e) {if(!disposed && ticket===seq.current)setError(errText(e,"读取刷新设置失败"));}
      finally {if(!disposed)timer=window.setTimeout(read,delay);}
    }
    if(!saving)void read();
    return ()=>{disposed=true; window.clearTimeout(timer);};
  },[scope,site,saving,revision,period,baseline,market,lingxing]);

  async function send(action:"run"|"enable"|"disable"|"stop") {
    if(!value || saving || value.scope!==scope || value.site!==site)return;
    setSaving(true);setSendError("");
    const id=++seq.current;
    try {
      const r=await saveRefresh(value,action,clock,zone,market?query.trim():period);
      if(id!==seq.current)return;
      if(market)points.current?.(r);
      setValue(r);setOpen(false);setClock(r.clock);
    }catch(e){setSendError(errText(e,"未能更新刷新设置"));}
    finally {setSaving(false);}
  }

  if(value?.history_only) return <span role="status">正在核对卖家精灵本机历史…</span>;
  return <section className={revision?"wref wref-board":baseline?"wref wref-market":"wref"} aria-label={lingxing?"领星刷新":"卖家精灵刷新"}>
    <div className="wref-line">
      <span className="wref-source">{lingxing?labels[scope]:site+" 站 · "+labels[scope]}</span>
      {market && !baseline && <input className="dsx-input wref-query" aria-label="品类词" placeholder="输入品类词，如 desk lamp"
        maxLength={120} value={query} onChange={e=>setQuery(e.target.value)} disabled={!value||saving||active||value.enabled}
        onKeyDown={e=>{if(e.key==="Enter" && !e.nativeEvent.isComposing && query.trim())void send("run");}}/>}
      <span role="status" className="wref-status">
        {baseline && !active && value && (value.complete || value.status==="done" || value.status==="idle") ? null : otherJob?"正在读取「"+value?.job_query+"」，随后检查当前类目":
          active?<>{value?.missing_only?"自动补齐":"刷新"} {value?.status==="queued"?"排队中":((value?.done||0)+(value?.failed||0))+" / "+(value?.total||"…")}{value?.detail?" · "+value.detail:""}</>:
          !lingxing && !value && !error?"正在核对本机记录":
          !lingxing && (value?.complete || value?.status==="idle" && !market)?"已核对本机记录":
          value?.updated && !(revision && value.status==="done")?<>{new Date(value.updated*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}
          {!lingxing && !market && " · 更新 "+(value.done||0)+" 条"}{!lingxing && !!value.failed && " · "+value.failed+" 条未完成"} {value.detail}</>:null}
      </span>
      <button type="button" title={revision?labels[scope]+" · "+(value?.detail||"设置每天自动读取时间"):undefined} className="dsx-btn sm wref-clock" aria-expanded={open} disabled={saving||!value}
        onClick={()=>{setClock(value?.clock||"08:00");setOpen(!open);}}><Clock3 size={15}/>{value?.enabled?"每天 "+value.clock:"每日刷新"}</button>
      {(!listing || (active && !!revision)) && <button type="button" className={baseline && !active ? "dsx-btn primary sm wref-run" : "dsx-btn sm wref-run"} title={baseline?"重新读取精准匹配商品与细类榜单":undefined} disabled={saving||!value||!!otherJob||(!active && !!otherPlan)||(market&&!active&&!query.trim())}
        onClick={()=>void send(active?"stop":"run")}><RefreshCw size={15}/>{active?"停止后续读取":report?(revision?"刷新":"刷新报表"):baseline?"立即记录":market?(value?.sample?.length?"刷新样本":"查询样本"):"全部刷新"}</button>}
    </div>
    {open && <div className="wref-edit">
      <label>每天 <input className="dsx-input" aria-label="每日刷新时间" type="time" value={clock} onChange={e=>setClock(e.target.value)}/></label>
      <span>{zone} · {listing?"读取领星当前页，最多 100 行":scope==="performance"?"更新截至昨天的近 7 天产品表现，查看其他时段时自动补齐":campaign?labels[scope]+"，从领星广告读取全部店铺。各时段单独设置":report?(scope==="fba"?"分页读取 FBA 库存明细":"商品广告、利润、促销共用同一份结算报表和刷新时间"):market?(value?.query?"每天查询「"+(value.plan_query||value.query)+"」，更换定时跟踪词前请先关闭每日刷新":"请先查询品类词"):"按顺序读取此站点当前分组的全部监控项"}。工作台需保持运行。</span>
      <button className="dsx-btn primary sm wref-save" type="button" disabled={!clock||saving||!!otherPlan||(market&&(!value?.sample?.length||value.query!==query.trim()))}
        onClick={()=>void send("enable")}>{value?.enabled?"保存时间":"开启每日刷新"}</button>
      {value?.enabled && <button type="button" className="dsx-btn sm wref-off" disabled={saving} onClick={()=>void send("disable")}>关闭每日刷新</button>}
    </div>}
    {(sendError||error) && <small role="alert">{sendError||error}</small>}
    {otherPlan && <p className="wref-note">每日刷新仍跟踪「{value?.plan_query}」。浏览其他词不会改变计划。</p>}
  </section>;
}
