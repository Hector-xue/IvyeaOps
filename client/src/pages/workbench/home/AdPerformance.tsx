import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { biOverview, biStatus, type BiOverview } from "../../../api/bi";
import type { CampaignDays } from "../../../api/dataSources";
import { Button } from "../../../components/ds";
import { fmtMoney, fmtPct } from "../../../components/insights/ui";
import "./ad-performance.css";

type Amounts = {currency:string; spend:number|null; sales:number|null; acos?:number|null};
export function AdAmounts({currency, spend, sales, acos}: Amounts) {
  return <div className="ads-amounts">
    <strong>{currency}</strong>
    <div>广告花费<b>{fmtMoney(spend,currency)}</b></div>
    <div>广告销售额<b>{fmtMoney(sales,currency)}</b></div>
    {acos!==undefined && <div>ACOS<b>{fmtPct(acos,2)}</b></div>}
  </div>;
}

// 活动表和产品表现日表的店铺 ID 规则不同。只在“全部店铺”提供独立对照，
// 授权、币种、业务日和覆盖状态均从经营分析读取，不回填活动明细和投放建议。
async function readPerformance(days:CampaignDays, revision?:string) {
  const status = await biStatus(revision);
  const source = revision ? "web" : "api";
  if (revision ? status.source!=="web" : status.source==="web" || !status.scope_id)
    throw new Error("产品表现授权无法核实");
  const end = status.business_end;
  if (!end || !status.currency) return null;
  const start = new Date(Date.parse(end+"T00:00:00Z")-(days-1)*86400000).toISOString().slice(0,10);
  const dates = status.currency_dates;
  const covered = (code:string) => dates?.[code]?.some(day => day>=start && day<=end);
  // 默认报表币种可能只在更早的日期出现。整段查询只选一种有观测的原币。
  const currency = revision && dates && !covered(status.currency)
    ? Object.keys(dates).find(covered) ?? status.currency : status.currency;
  const ov:BiOverview & {source?:string} = await biOverview({
    start, end, sids:[], compare:false, report_currency:currency, revision, scope_id:status.scope_id,
  });
  if (ov.source!==source || ov.start!==start || ov.end!==end || ov.days!==days || ov.currency!==currency)
    throw new Error("产品表现范围无法核实");
  if (ov.quality==="failed") throw new Error("产品表现获取失败");
  if (ov.quality==="missing" || (!ov.quality && !ov.complete_days && !ov.series.some(d=>d.synced_stores))) return null;
  return ov;
}

function Overview({days, revision}: {days:CampaignDays;revision?:string}) {
  const [data,setData] = useState<BiOverview|null>();
  const [failed,setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    readPerformance(days,revision).then(result => { if(active) setData(result); })
      .catch(() => { if(active) setFailed(true); });
    return () => { active = false; };
  },[days,revision]);

  if (failed) return <small role="status">无法核实产品表现，请在经营分析中检查数据来源和权限。</small>;
  if (data===undefined) return <small role="status">正在读取产品表现…</small>;
  if (data===null) return <small>所选时段暂无产品表现日表。</small>;
  const metric = (key:"spend"|"ad_sales_amount") =>
    data.missing_fields?.includes(key) || data.totals.missing_fields?.includes(key) ? null : data.totals[key];
  const partial = data.complete_days!==data.days || (data.quality && data.quality!=="complete");
  return <>
    <small>全部店铺 · {data.start} 至 {data.end} · 原报表 {data.currency}</small>
    {partial && <small className="ads-coverage" role="status">
      {data.quality==="stale" && "刷新失败，显示旧快照。"}
      已确认 {data.complete_days}/{data.days} 天，仅统计已取回的记录。
    </small>}
    {data.source_warning && <small className="ads-coverage">{data.source_warning}</small>}
    <AdAmounts currency={data.currency} spend={metric("spend")} sales={metric("ad_sales_amount")}/>
    <small>取自经营分析的产品表现日表。活动报表单独统计，归因范围可能不同。缺项显示为「—」。</small>
  </>;
}

export default function AdPerformance({days, revision, automatic}: {
  days:CampaignDays; revision?:string; automatic:boolean;
}) {
  const [show,setShow] = useState(automatic);
  if (!show) return <div><Button size="sm" kind="ghost" onClick={()=>setShow(true)}>对照经营分析的广告金额</Button></div>;
  return <section className="dsx-card ads-performance" aria-label="产品表现广告金额">
    <div><b>产品表现 · 广告</b><Link to={"/bi?tab=ads&source="+(revision ? "web" : "api")}>经营分析 ↗</Link></div>
    <Overview days={days} revision={revision}/>
  </section>;
}
