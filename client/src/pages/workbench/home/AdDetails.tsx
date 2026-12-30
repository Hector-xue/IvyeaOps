import { ReportNotice } from "./ReportWarnings";
import "./stock-detail.css";
import { useEffect, useState } from "react";
import { shopReport, type AdDetailScope, type CampaignDays, type StoreReport } from "../../../api/dataSources";
import { Button, Card, EmptyState, Notice, Segmented, Skeleton } from "../../../components/ds";
import { errText } from "../../../lib/errText";
import { display, labels } from "./storeMetrics";
import { StoreRefresh, useStoreReads } from "./storeData";

const measures=["ads_cost","ads_sales","ads_orders","acos","roas","impressions","clicks","ctr","cpc","conversion","cpa","direct_sales","direct_orders"];
const monetary = new Set(["bid","ads_cost","ads_sales","cpc","cpa","direct_sales"]);
export type View="campaign"|"keywords"|"terms"|"products"|"queries"|"targets";
export default function AdDetails({days,store,view,setView,campaignWindow}:{days:CampaignDays;campaignWindow?:string;store?:string;view:View;setView:(v:View)=>void}){
  return <>
    <div className="ads-toolbar">
      <Segmented<View> value={view} onChange={setView} options={[{value:"campaign",label:"活动明细"},{value:"keywords",label:"关键词投放"},{value:"queries",label:"搜索词明细"},{value:"terms",label:"用户搜索词"},{value:"products",label:"广告商品"},{value:"targets",label:"商品投放"}]}/>
    </div>
    {view!=="campaign" && <AdRows scope={(view+"_"+days+"d") as AdDetailScope} store={store} campaignWindow={campaignWindow} key={view+days}/>}
  </>;
}

export function AdRows({scope,store,campaignWindow}:{scope:AdDetailScope;store?:string;campaignWindow?:string}){
  const {warehouse}=useStoreReads();
  const [report,setReport]=useState<StoreReport>();
  const [q,setQuery]=useState("");
  const [by,sort]=useState("ads_cost");
  const [page,go]=useState(0);
  const [error,fail]=useState("");
  const terms=scope.startsWith("terms_");
  useEffect(()=>{
    let active=true;
    fail("");setReport(undefined);
    if(warehouse)shopReport(scope,warehouse.revision)
      .then(r=>{if(active)setReport(r)})
      .catch(e=>{if(active)fail(errText(e,"广告明细读取失败"))});
    return ()=>{active=false};
  },[scope,warehouse?.revision,warehouse?.version]);
  useEffect(()=>go(0),[q,store,by,report]);
  const rows=(report?.rows??[]).filter(r=>(!store||[r.shop,r.site].filter(Boolean).join(" · ")===store) &&
    [r.shop,r.site,r.id,r.target,r.asin,r.msku,r.word,r.campaign,r.group,r.match,r.state,r.serving,r.portfolio].join(" ").toLowerCase().includes(q.trim().toLowerCase()))
    .sort((a,b)=>String(a.currency||"").localeCompare(String(b.currency||"")) ||
      (!a.currency && monetary.has(by) ? 0 : Number(b[by]??-1)-Number(a[by]??-1)));
  const unpriced=rows.some(row=>!row.currency);
  const title = ({queries:"搜索词明细",products:"广告商品",targets:"商品投放"} as Record<string,string>)[scope.split("_")[0]];
  const fields=terms?[...measures,"target_count"]:["bid","suggested","ad_type",...measures,"ad_units","match","state","serving","portfolio"];
  return <Card flush title={title||(terms?"用户搜索词":"关键词投放")} desc={title?"逐店核对广告活动、广告组和投放标识。":terms?"按店铺和搜索词汇总，同一搜索词可能来自多条投放。":"按广告组查看关键词、当前竞价和建议竞价，已归档投放除外。"}
    actions={<StoreRefresh scope={scope}>{null}</StoreRefresh>}>
    {error?<Notice tone="bad">{error}</Notice>:!report?<Skeleton rows={3}/>:!report.fetched?
      <EmptyState compact icon="flag" title="本机暂无该时段明细" desc={warehouse?.historyOnly?"可切换时段查看已有记录。":"可在上方查看逐店读取进度。"}/>:<>
      {!report.period?.length ? <ReportNotice state={["detail-dates", scope, store]}>明细日期未知，无法与活动数据比较。</ReportNotice> :
        campaignWindow && campaignWindow!==report.period.join(" 至 ") &&
          <ReportNotice state={["dates", scope, store, report.period, campaignWindow]}>活动与明细日期不同，请按各自日期单独查看。</ReportNotice>}
      {report.note && <ReportNotice state={["detail", scope, store, report.note]}>{report.note}</ReportNotice>}
      <div className="stock-count">
        <input className="dsx-input" type="search" aria-label="筛选关键词或用户搜索词" placeholder={terms?"搜索词 / 店铺":"关键词 / 活动 / 广告组"} value={q} onChange={e=>setQuery(e.target.value)}/>
        <span>{report.period?.length?report.period.join(" 至 ")+" · ":""}{rows.length} 条 · 按币种及{labels[by]}排序{unpriced&&monetary.has(by)?"，未标币种的行保留原序":""}{report.stale?" · 已超过 24 小时":""}</span>
      </div>
      {!rows.length?<EmptyState compact icon="flag" title={report.rows.length?"没有匹配的明细":"已核对报表，此期间没有明细"}/>:
        <div className="dsx-table-wrap"><table className="dsx-table ads-words">
          <thead><tr><th>{title||(terms?"搜索词":"关键词 / 活动 / 广告组")}</th><th>店铺</th>
            {fields.map(k=><th key={k} className="num">{measures.includes(k)||k==="bid"?<button className="ads-store-link" onClick={()=>sort(k)}>{labels[k]}{by===k?" ↓":""}</button>:labels[k]}</th>)}</tr></thead>
          <tbody>{rows.slice(page*50,page*50+50).map((r,i)=><tr key={i}>
            <td><b>{r.word}</b>{!terms && <small>{[r.target,r.expression,r.msku,r.campaign,r.group,r.id].filter(Boolean).join(" / ")}</small>}</td>
            <td>{r.shop} · {r.site}<small>{r.currency || "币种待核实"}</small></td>
            {fields.map(k=><td className="num" key={k}>{display(k,r[k])}</td>)}
          </tr>)}</tbody>
        </table></div>}
      {rows.length>50 && <div className="dsx-table-foot"><Button size="sm" disabled={!page} onClick={()=>go(page-1)}>上一页</Button>
        {page+1} / {Math.ceil(rows.length/50)} <Button size="sm" disabled={(page+1)*50>=rows.length} onClick={()=>go(page+1)}>下一页</Button></div>}
    </>}
  </Card>;
}
