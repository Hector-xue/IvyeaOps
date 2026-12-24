import { inventoryWarningDays } from "./inventoryPreferences";
import { useState } from "react";
import { Search } from "lucide-react";
import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { currencyOf, FLAG_URL } from "../../../lib/marketplaces";
import type { ShopProduct, ShopProducts } from "../../../api/dataSources";

function coverage({fba_available:stock,units_30d:sold}:ShopProduct) {
  if(stock===0) return 0;
  return stock != null && sold ? stock*30/sold : null;
}
function band(row:ShopProduct, warn:number) {
  const days=coverage(row);
  return days===null?"unknown":days===0?"empty":days<warn?"low":"ok";
}
function available(row:ShopProduct) {
  const days=coverage(row);
  if(days===null)return row.units_30d===0 && row.fba_available!=null?"暂无销量":"—";
  return days===0?"已断货":days<1?"不足 1 天":Math.floor(days).toLocaleString("zh-CN")+" 天";
}
const stamp=(date:string)=>new Date(date).toLocaleString("zh-CN",{
  month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false,
});
const unique=(a:string[])=>[...new Set(a)].sort();

export default function StoreInventory({data,focus}:{data:ShopProducts;focus?:Pick<ShopProduct,"shop"|"site"|"asin">}) {
  const [warn]=useState(inventoryWarningDays);
  const [shop,setShop]=useState(focus?.shop || "");
  const [site,setSite]=useState(focus?.site || "");
  const [search,setSearch]=useState(focus?.asin || "");
  const [level,setLevel]=useState("all");
  const query=search.trim().toUpperCase();
  const shops=unique(data.rows.map(r=>r.shop));
  const sites=unique(data.rows.map(r=>r.site));
  const scoped=data.rows.filter(r=>(!shop||shop===r.shop) && (!site||site===r.site) &&
    (!query||r.asin.includes(query)||r.msku.toUpperCase().includes(query)));
  const rows=scoped.filter(r=>level==="all"||band(r,warn)===level);
  const groups=[
    ["all","全部商品"],["empty","已断货"],["low","不足 "+warn+" 天"],["ok",warn+" 天及以上"],["unknown","待核实"],
  ];
  return <section className="stp-panel stp-inventory">
    <div className="stp-filters">
      <FieldSelect title="筛选店铺" value={shop} onChange={setShop} className="stp-shop"
        options={[{value:"",label:"全部店铺"},...shops.map(value=>({value,label:value}))]}/>
      <FieldSelect title="筛选站点" value={site} onChange={setSite} className="stp-site"
        options={[{value:"",label:"全部站点"},...siteOptions(sites)]}/>
      <label><Search size={16}/><input type="search" placeholder="搜索 ASIN 或 MSKU" aria-label="搜索商品"
        value={search} onChange={e=>setSearch(e.target.value)}/></label>
    </div>
    <div className="stp-levels" role="group" aria-label="按可售天数筛选">
      {groups.map(([value,name])=><button type="button" key={value} data-stock={value} aria-pressed={level===value}
        onClick={()=>setLevel(value)}>{name}<b>{value==="all"?scoped.length:scoped.filter(r=>band(r,warn)===value).length}</b></button>)}
      {(query||shop||site) && <button className="stp-clear" onClick={()=>{setLevel("all");setSearch("");setSite("");setShop("");}}>清除筛选</button>}
    </div>
    <div className="stp-grid stp-head" aria-hidden="true">
      <span>商品 / ASIN</span><span>店铺</span><span>FBA 可售</span><span>近 30 天销量</span><span>售价</span><span>预计可售</span><span>读取时间</span>
    </div>
    {!rows.length && <p className="stp-empty">没有符合条件的商品。</p>}
    <ul>{rows.map(r=><li className="stp-grid" key={JSON.stringify([r.shop,r.site,r.asin,r.msku])}>
      <div className="stp-id"><b>{r.msku}</b><small>{r.asin}</small></div>
      <div className="stp-store"><img src={FLAG_URL(r.site)} width={17} height={13} alt={r.site}/>{r.shop}</div>
      <span><small>FBA 可售</small>{r.fba_available?.toLocaleString("zh-CN")??"—"}</span>
      <span><small>近 30 天销量</small>{r.units_30d?.toLocaleString("zh-CN")??"—"}</span>
      <span><small>售价</small>{r.price==null?"—":currencyOf(r.site)+" "+r.price.toLocaleString("zh-CN",{minimumFractionDigits:r.site==="JP"?0:2})}</span>
      <span><small>预计可售</small><b data-stock={band(r,warn)}>{available(r)}</b></span>
      <time dateTime={r.fetched_at} title={new Date(r.fetched_at).toLocaleString("zh-CN")}>{stamp(r.fetched_at)}</time>
    </li>)}</ul>
    <p className="stp-caption">仅显示 {data.days} 天内读取的列表和单品记录。按近 30 天日均销量估算可售天数，不含在途库存。缺少数据或没有销量时，天数待核实。</p>
  </section>;
}
