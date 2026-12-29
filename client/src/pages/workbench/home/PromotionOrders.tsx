import { useMemo, useState } from "react";
import type { PromoBoard } from "../../../api/cockpit";
import { Button, Card, EmptyState } from "../../../components/ds";

type Calendar = NonNullable<PromoBoard["calendar"]>;

function datesBetween(period:Calendar["period"]) {
  if (!period) return [];
  const days:string[] = [];
  const end = Date.parse(period[1]);
  for (let d=Date.parse(period[0]); d<=end; d+=86400000) days.push(new Date(d).toISOString().slice(0,10));
  return days;
}

/** 订单编码仅证明在某天出现过。同一笔订单可能使用多个编码。 */
export default function PromotionOrders({calendar}:{calendar:Calendar}) {
  const [selected,select]=useState("");
  const [query,search]=useState("");
  const [limit,show]=useState(15);
  const days=useMemo(()=>datesBetween(calendar.period),[calendar.period]);
  const matches=useMemo(()=>{
    const q=query.trim().toLowerCase();
    return calendar.codes.filter(r=>[r.code,r.shop,r.asin].join(" ").toLowerCase().includes(q));
  },[query,calendar.codes]);
  const counts=new Map<string,Set<string>>();
  for(const r of matches){
    if(!counts.has(r.day)) counts.set(r.day,new Set());
    counts.get(r.day)!.add(r.code);
  }
  const rows=matches.filter(r=>!selected||selected===r.day);
  const items=new Map<string,{shop:string;code:string;asins:Set<string>;orders:number;days:Set<string>}>();
  for(const r of rows){
    const key=JSON.stringify([r.shop,r.code]);
    const v=items.get(key)??{shop:r.shop,code:r.code,asins:new Set<string>(),orders:0,days:new Set<string>()};
    v.orders+=r.orders;
    v.days.add(r.day);
    if(r.asin)v.asins.add(r.asin);
    items.set(key,v);
  }
  const sorted=[...items].sort((a,b)=>b[1].orders-a[1].orders);
  return <Card title="订单中的促销" desc={calendar.period?.join(" 至 ")+" · 按下单日统计 · 已排除取消订单"}>
    <div className="pr-usage">
      <div className="pr-usage-bar">
        <strong>{selected||"全部日期"} · {new Set(rows.map(r=>r.code)).size} 种编码</strong>
        {selected && <button type="button" onClick={()=>{select("");show(15)}}>全部日期</button>}
      </div>
      <div className="pr-days" aria-label="每天出现的促销编码种数">
        {days.map(day=><button type="button" key={day} aria-pressed={day===selected}
          aria-label={day+" · "+(counts.get(day)?.size??0)+" 种编码"}
          onClick={()=>{select(day===selected?"":day);show(15)}}>
          <span>{day.slice(5).replace("-","/")}</span><b>{counts.get(day)?.size??0}</b>
        </button>)}
      </div>
      <input className="dsx-input" type="search" placeholder="搜索促销编码、ASIN 或店铺" aria-label="搜索促销编码、ASIN 或店铺"
        value={query} onChange={e=>{search(e.target.value);show(15)}}/>
      {!sorted.length && <EmptyState compact icon="flag" title={query?"没有匹配的促销编码":"所选日期没有带促销编码的订单"}/>}
      {sorted.slice(0,limit).map(([key,v])=><div key={key} className="pr-code-row">
        <div><b>{v.code}</b>
          <small>{v.shop}{!selected && " · "+v.days.size+" 天"}</small>
          {!!v.asins.size && <small>{[...v.asins].join(" · ")}</small>}
        </div>
        <strong>{v.orders} 单</strong>
      </div>)}
      {sorted.length>limit && <Button onClick={()=>show(limit+25)}>显示更多</Button>}
      <small>每个编码按店铺统计。同一订单可能使用多个编码，单量不可直接相加。多商品订单不分摊到单个 ASIN。</small>
    </div>
  </Card>;
}
