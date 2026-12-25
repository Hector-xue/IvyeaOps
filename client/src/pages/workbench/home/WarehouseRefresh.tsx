import { useEffect, useRef, useState } from "react";
import { Clock3, RefreshCw } from "lucide-react";
import { ensureStoreReport, loadRefresh, saveRefresh, type WebRefresh, type WebRefreshScope } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import "./warehouse-refresh.css";

export default function WarehouseRefresh({scope, site="", reload, revision, period}:{
  period?:string;
  scope:WebRefreshScope;revision?:string;site?:string;reload?:()=>void;
}) {
  const [value,setValue]=useState<WebRefresh>();
  const [open,setOpen]=useState(false);
  const [clock,setClock]=useState("08:00");
  const [query,setQuery]=useState("");
  const [error,setError]=useState("");
  const [sendError,setSendError]=useState("");
  const [saving,setSaving]=useState(false);
  const seq=useRef(0), latest=useRef(reload), previous=useRef<number|undefined>(undefined);
  latest.current=reload;
  const browserZone=Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const active=value?.status==="queued"||value?.status==="running";
  const listing=scope==="listing";
  const market=scope==="market";
  const campaign=/^(campaign|keywords|terms|products|targets|queries)_/.test(scope);
  const report=scope==="performance"||scope==="settlement"||scope==="fba"||campaign;
  const lingxing=listing||report;
  const labels:Record<string,string>={performance:"产品表现",listing:"领星商品列表",settlement:"领星结算利润",fba:"领星 FBA 库存",own:"自有商品",keyword:"关键词",competitor:"竞品",market:"选产品",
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
        const r=revision && first ? await ensureStoreReport(scope,revision,period) : await loadRefresh(scope,site);
        if(disposed || ticket!==seq.current)return;
        if(revision && r.rev!==revision){latest.current?.();return;}
        if(previous.current===undefined){setClock(r.clock);setQuery(r.query||"");}
        else if(r.updated && previous.current!==r.updated && (r.done || r.status==="done" || (revision && r.status==="failed")))latest.current?.();
        previous.current=r.updated||0;
        setValue(r);setError("");
        if(r.status==="running"||r.status==="queued")delay=2500;
      } catch(e) {if(!disposed && ticket===seq.current)setError(errText(e,"读取刷新设置失败"));}
      finally {if(!disposed)timer=window.setTimeout(read,delay);}
    }
    if(!saving)void read();
    return ()=>{disposed=true; window.clearTimeout(timer);};
  },[scope,site,saving,revision,period]);

  async function send(action:"run"|"enable"|"disable"|"stop") {
    if(!value || saving || value.scope!==scope || value.site!==site)return;
    setSaving(true);setSendError("");
    const id=++seq.current;
    try {
      const r=await saveRefresh(value,action,clock,zone,market?query.trim():period);
      if(id!==seq.current)return;
      setValue(r);setOpen(false);setClock(r.clock);
    }catch(e){setSendError(errText(e,"未能更新刷新设置"));}
    finally {setSaving(false);}
  }

  return <section className={revision?"wref wref-board":"wref"} aria-label={lingxing?"领星刷新":"卖家精灵刷新"}>
    <div className="wref-line">
      <span className="wref-source">{lingxing?labels[scope]:site+" 站 · "+labels[scope]}</span>
      {market && <input className="dsx-input wref-query" aria-label="品类词" placeholder="输入品类词，如 desk lamp"
        maxLength={120} value={query} onChange={e=>setQuery(e.target.value)} disabled={!value||saving||active||value.enabled}
        onKeyDown={e=>{if(e.key==="Enter" && !e.nativeEvent.isComposing && query.trim())void send("run");}}/>}
      <span role="status" className="wref-status">
        {active?(value?.status==="queued"?"等待刷新":value?.detail||"正在刷新 "+((value?.done||0)+(value?.failed||0))+" / "+(value?.total||"…")):
          value?.updated && !(revision && value.status==="done")?<>{new Date(value.updated*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}
          {!lingxing && !market && " · 更新 "+(value.done||0)+" 条"}{!lingxing && !!value.failed && " · "+value.failed+" 条未完成"} {value.detail}</>:null}
      </span>
      <button type="button" title={revision?labels[scope]+" · "+(value?.detail||"设置每天自动读取时间"):undefined} className="dsx-btn sm wref-clock" aria-expanded={open} disabled={saving||!value}
        onClick={()=>{setClock(value?.clock||"08:00");setOpen(!open);}}><Clock3 size={15}/>{value?.enabled?"每天 "+value.clock:"每日刷新"}</button>
      {(!listing || (active && !!revision)) && <button type="button" className="dsx-btn sm wref-run" disabled={saving||!value||(market&&!active&&!query.trim())}
        onClick={()=>void send(active?"stop":"run")}><RefreshCw size={15}/>{active?"停止后续读取":report?(revision?"刷新":"刷新报表"):market?(value?.query===query.trim()?"刷新样本":"查询样本"):"全部刷新"}</button>}
    </div>
    {open && <div className="wref-edit">
      <label>每天 <input className="dsx-input" aria-label="每日刷新时间" type="time" value={clock} onChange={e=>setClock(e.target.value)}/></label>
      <span>{zone} · {listing?"读取领星当前页，最多 100 行":scope==="performance"?"更新截至昨天的近 7 天产品表现，查看其他时段时自动补齐":campaign?labels[scope]+"，从领星广告读取全部店铺。各时段单独设置":report?(scope==="fba"?"分页读取 FBA 库存明细":"商品广告、利润、促销共用同一份结算报表和刷新时间"):market?(value?.query?"每天查询「"+value.query+"」，更换品类词前请先关闭每日刷新":"请先查询品类词"):"按顺序读取此站点当前分组的全部监控项"}。工作台需保持运行。</span>
      <button className="dsx-btn primary sm wref-save" type="button" disabled={!clock||saving||(market&&(!value?.query||value.query!==query.trim()))}
        onClick={()=>void send("enable")}>{value?.enabled?"保存时间":"开启每日刷新"}</button>
      {value?.enabled && <button type="button" className="dsx-btn sm wref-off" disabled={saving} onClick={()=>void send("disable")}>关闭每日刷新</button>}
    </div>}
    {(sendError||error) && <small role="alert">{sendError||error}</small>}
    {market && <MarketSample value={value}/>}
  </section>;
}

function MarketSample({value}:{value?:WebRefresh}){
  const rows=value?.sample||[];
  if(!rows.length)return <p className="wref-note">{value?.expired?"上次样本已过期，请手动刷新。":"输入品类词，从卖家精灵「选产品」读取当前页。每个站点可定时跟踪一个品类词。"}</p>;
  const total=rows.reduce((n,r)=>n+r.units,0);
  const number=(n:number|null)=>n?.toLocaleString("zh-CN")??"—";
  return <>
    <h3 className="wref-heading">{value?.query} · {rows.length} 个父体近 30 天合计 {number(total)} 件</h3>
    <p className="wref-note">{value?.fetched?new Date(value.fetched*1000).toLocaleString("zh-CN")+" · ":""}
      仅统计当前页有销量的父体，每个父体计算一次。价格取展示子体，金额为站点货币。样本不能代表全市场。</p>
    <div className="wref-scroll scroll-thin"><table><thead><tr>
      {["商品","父 ASIN","父体销量","父体销售额","子体价格","评分","评分数"].map(t=><th key={t}>{t}</th>)}
    </tr></thead><tbody>{rows.map(r=><tr key={r.parent_asin}>
      <td title={r.title}><strong>{r.brand||r.asin}</strong><span>{r.title||r.asin}</span></td>
      <td data-label="父 ASIN">{r.parent_asin}</td><td data-label="父体销量">{number(r.units)}</td><td data-label="父体销售额">{number(r.revenue)}</td>
      <td data-label="子体价格">{number(r.price)}</td><td data-label="评分">{number(r.rating)}</td><td data-label="评分数">{number(r.reviews)}</td>
    </tr>)}</tbody></table></div>
  </>;
}
