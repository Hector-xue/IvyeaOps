import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import type { PromoBoard, PromoSale } from "../../../api/cockpit";
import { Button, Card, EmptyState, Segmented, StatGroup } from "../../../components/ds";
import FieldSelect from "../../../components/ds/FieldSelect";
import { useLingXing } from "./lingxingContext";
import WarehouseRefresh from "./WarehouseRefresh";
import "./promotion-sales.css";

type Data=NonNullable<PromoBoard["performance"]>;
type Metric="promotion_amount"|"promotion_discount"|"promotion_volume"|"promotion_orders"|"amount";
const number=new Intl.NumberFormat("zh-CN",{maximumFractionDigits:2});
const fmt=(v:number|null)=>v==null?"—":number.format(v);
function total(rows:PromoSale[],key:Metric) {
  return rows.length && rows.every(r=>r[key]!=null) ? rows.reduce((n,r)=>n+r[key]!,0):null;
}
function summarize(rows:PromoSale[]) {
  const gross=total(rows,"amount"), sales=total(rows,"promotion_amount");
  return {sales,gross,off:total(rows,"promotion_discount"),units:total(rows,"promotion_volume"),orders:total(rows,"promotion_orders"),
    share:gross && sales!=null?(sales/gross*100).toFixed(1)+"%":"—"};
}

const columns = [
  ["sales","促销销售额"],["off","促销折扣"],["share","促销占比"],
  ["units","促销销量"],["orders","促销订单"],["gross","总销售额"],
] as const;

function ProductName({item_name,asin,shop}:PromoSale) {
  const name = useRef<HTMLSpanElement>(null);
  const [long,setLong] = useState(false);
  const [open,setOpen] = useState(false);
  useLayoutEffect(()=>{
    const el = name.current!;
    const measure = () => setLong(el.scrollHeight > parseFloat(getComputedStyle(el).lineHeight) * 2 + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  },[item_name,asin]);
  return <>
    <div className="pr-name-row">
      <span className="pr-product-name" ref={name} data-open={open}>{item_name || asin}</span>
      {long && <button type="button" aria-expanded={open} aria-label={(open?"收起":"展开")+"品名 "+asin}
        onClick={()=>setOpen(!open)}><ChevronDown size={16}/></button>}
    </div>
    <small className="pr-ident">{item_name && <span>{asin}</span>}{shop}</small>
  </>;
}

export default function PromotionSales({data}:{data:Data}) {
  const {warehouse}=useLingXing();
  const [days,setDays]=useState<"7"|"14"|"30">("30");
  const [shop,setShop]=useState("");
  const [q,setQ]=useState("");
  const [picked,pick]=useState("");
  const [limit,more]=useState(30);
  const [order,sort]=useState("sales");
  const dates=data.dates.slice(-Number(days));
  const period=[dates[0],dates.at(-1),0].join("/");
  const valid=dates.filter(d=>data.covered.includes(d));
  const pending=valid.filter(d=>data.pending?.includes(d));
  const shops=Array.from(new Set(data.rows.map(r=>r.shop))).sort();
  const start=dates[0],end=dates.at(-1);
  const scoped=useMemo(()=>data.rows.filter(r=>end && r.day>=start && r.day<=end && (!shop||r.shop===shop)),[shop,start,end,data.rows]);
  const daily=dates.map(day=>({day,...summarize(scoped.filter(r=>r.day===day))}));
  const max=Math.max(1,...daily.map(r=>r.sales??0));
  const summary=summarize(scoped);
  const byItem=new Map<string,PromoSale[]>();
  for(const row of scoped) {
    if(picked && row.day!==picked)continue;
    const key=row.shop+"/"+row.asin;
    if(!byItem.has(key))byItem.set(key,[]);
    byItem.get(key)!.push(row);
  }
  const products=[...byItem.values()].filter(rr=>rr.some(r=>r.promotion_amount||r.promotion_discount||r.promotion_orders||r.promotion_volume))
    .map(rr=>({...rr[0],...summarize(rr)}))
    .filter(r=>[r.asin,r.item_name,r.shop].join(" ").toLowerCase().includes(q.trim().toLowerCase()))
    .sort((a,b)=>order==="sales"?(b.sales??-1)-(a.sales??-1):Math.abs(b.off??0)-Math.abs(a.off??0));
  return <div className="dsx-stack pr-sales">
    <div className="ads-toolbar pr-range">
      <div className="pr-scope">
        <Segmented<"7"|"14"|"30"> value={days} onChange={v=>{setDays(v);pick("")}} options={[{value:"7",label:"7 天"},{value:"14",label:"14 天"},{value:"30",label:"30 天"}]} />
        <FieldSelect title="选择店铺" value={shop} onChange={v=>{setShop(v);pick("")}} options={[{value:"",label:"全部店铺"},...shops.map(v=>({value:v,label:v}))]}/>
      </div>
      {warehouse?.builtin && !warehouse.historyOnly && start && end && <WarehouseRefresh key={period} scope="performance" revision={warehouse.revision} period={period} reload={warehouse.updated}/>}
    </div>
    <Card title="促销表现" desc={start && end && start+" 至 "+end+" · 已读取 "+valid.length+" / "+days+" 天 · "+data.currency}>
      {pending.length>0 && <p className="cmx-sub" role="status">含待确认的日表 {pending.join("、")}，补齐后再核对成交金额。</p>}
      {!scoped.length?<EmptyState compact icon="flag" title="暂无产品表现" desc="同步完成后显示按日期和商品统计的促销成交数据。"/>:<>
        <StatGroup cols={6} items={[
          {key:"sales",label:"促销销售额",value:fmt(summary.sales)},
          {key:"share",label:"占总销售额",value:summary.share},
          {key:"gross",label:"总销售额",value:fmt(summary.gross)},
          {key:"off",label:"促销折扣",value:fmt(summary.off)},
          {key:"units",label:"促销销量",value:fmt(summary.units)},
          {key:"orders",label:"促销订单量",value:fmt(summary.orders)},
        ]}/>
        <div className="pr-trend-note"><b>{picked?picked+" · "+fmt(daily.find(r=>r.day===picked)?.sales??null):"每日促销销售额"}</b>
          {picked?<button onClick={()=>pick("")}>查看整段</button>:<span>点选日期查看商品</span>}</div>
        <div className="pr-spark">{daily.map(r=><button type="button" key={r.day} title={r.day+" · "+fmt(r.sales)} aria-label={r.day+" · "+fmt(r.sales)}
          disabled={r.sales===null} aria-pressed={r.day===picked} onClick={()=>pick(picked===r.day?"":r.day)}>
          <i style={{height:Math.max(0,(r.sales??0)/max*100)+"%"}}/>
        </button>)}</div>
        <div className="pr-trend-note"><span>{dates[0].slice(5)}</span><span>{dates.at(-1)?.slice(5)}</span></div>
        <div className="pr-products-head">
          <b>促销商品 <span>{products.length}</span></b>
          <FieldSelect title="商品排序" value={order} onChange={sort} options={[{label:"销售额优先",value:"sales"},{label:"折扣额优先",value:"off"}]}/>
          <input className="dsx-input" aria-label="搜索促销商品" type="search" placeholder="搜索 ASIN、品名或店铺" value={q} onChange={e=>setQ(e.target.value)}/>
        </div>
        {products.length>0 ? <div className="dsx-table-wrap pr-products"><table className="dsx-table" aria-label="促销商品">
          <thead><tr><th scope="col">商品 / 店铺</th>{columns.map(([k,h])=><th scope="col" className="num" key={k}>{h}</th>)}</tr></thead>
          <tbody>{products.slice(0,limit).map(r=><tr key={r.shop+"/"+r.asin}>
            <td><ProductName {...r}/></td>
            {columns.map(([key,label])=><td key={key} className="num" data-label={label}>
              {key==="share"?r.share:fmt(r[key])}
            </td>)}
          </tr>)}</tbody>
        </table></div>:<EmptyState compact title="没有匹配的促销商品" icon="flag"/>}
        {products.length>limit && <Button onClick={()=>more(n=>n+50)}>显示更多</Button>}
        <small>按领星产品表现统计，缺失值显示为「—」。同一商品可能参加多个活动。</small>
      </>}
    </Card>
  </div>
}
