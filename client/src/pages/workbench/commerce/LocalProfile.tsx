import {useEffect,useState} from "react";
import {Button,Notice,Skeleton} from "../../../components/ds";
import type {ShopProducts,StoreRow} from "../../../api/dataSources";
import {destination,productProfile,wordReport,type Profile,type WordReport} from "../../../api/warehouseOps";
import {errText} from "../../../lib/errText";
import {display,labels} from "../home/storeMetrics";
import {StoreRefresh} from "../home/storeData";
import "./web-order.css";

export function LocalWords({query,site,reverse,onSaved}:{query:string;site:string;reverse:boolean;onSaved?:()=>void}){
  const [result,set]=useState<WordReport>();
  const [busy,lock]=useState(false);
  const [error,fail]=useState("");
  const [search,filter]=useState("");
  const [limit,more]=useState(50);
  const [active,show]=useState(false);
  async function read(refresh=false){
    lock(true);fail("");
    try{set(await wordReport(query,site,reverse,refresh));show(true);onSaved?.()}
    catch(e){fail(errText(e,"无法核对卖家精灵词表"))}finally{lock(false)}
  }
  const rows=(result?.rows||[]).filter(r=>r.keyword.toLowerCase().includes(search.toLowerCase()));
  return <section className="wop">
    <div className="wop-head"><strong>卖家精灵 · {reverse?"ASIN 反查":"关键词挖掘"} · {site}</strong>
      <Button size="sm" disabled={!query.trim()||busy} onClick={()=>result?show(!active):void read()}>{busy?"正在核对网页…":result?(active?"收起词表":"展开词表"):"查看词表"}</Button>
      <Button size="sm" disabled={!query.trim()||busy} onClick={()=>void read(true)}>刷新词表</Button></div>
    {busy&&<small>正在读取 {query}。网页逐页核对需要一些时间，完成后自动保存到本机。</small>}
    {error&&<Notice tone="warn">{error}</Notice>}
    {active&&result&&<>
      <small>{result.cached?"本机复用":"网页读取"} · {new Date(result.fetched*1000).toLocaleString("zh-CN")} · {result.rows.length} / {result.total??"未知"} 条{!result.complete&&" · 当前可核对样本"}</small>
      <input className="dsx-input" placeholder="在词表中查找" type="search" value={search} onChange={e=>{filter(e.target.value);more(50)}}/>
      <div className="dsx-table-wrap"><table className="dsx-table"><thead><tr><th>关键词</th><th>月搜索量</th><th>PPC 竞价</th><th>自然排名</th><th>广告排名</th></tr></thead>
        <tbody>{rows.slice(0,limit).map(r=><tr key={r.keyword}><td>{r.keyword}</td><td>{r.search_volume??"—"}</td><td>{r.bid??"—"}</td>
          {[r.organic,r.ad].map((v,i)=><td key={i}>{v?"第 "+v.page+" 页 · "+v.pos:"—"}</td>)}</tr>)}</tbody></table></div>
      {rows.length>limit&&<Button onClick={()=>more(limit+100)}>继续查看 · 剩余 {rows.length-limit}</Button>}
    </>}
  </section>;
}

const tabs={products:"广告商品",keywords:"关键词",queries:"搜索词",targets:"商品投放"};
type Tab=keyof typeof tabs;
function Metrics({row,keys}:{row?:StoreRow;keys:string[]}){
  return <div className="wop-head">{keys.map(k=><span key={k}>{labels[k]} <b>{display(k,row?.[k])}</b></span>)}</div>;
}

export default function LocalProfile({data}:{data:ShopProducts}){
  const [sel,choose]=useState("");
  const [rev,bump]=useState(0);
  const [tab,view]=useState<Tab>("keywords");
  const [profile,set]=useState<Profile>();
  const [error,fail]=useState("");
  const [q,search]=useState("");
  const row=data.rows.find(r=>JSON.stringify(destination(r))===sel);
  useEffect(()=>{
    set(undefined);fail("");
    if(!row)return;
    let live=true;
    productProfile({...destination(row),revision:data.account.rev,days:7}).then(v=>{if(live)set(v)})
      .catch(e=>{if(live)fail(errText(e,"无法读取商品档案"))});
    return ()=>{live=false};
  },[row,data.account.rev,rev]);
  const schedule=`${tab}_7d` as const;
  const rows=(profile?.[tab]||[]).filter(r=>[r.word,r.group,r.campaign,r.target,r.id].join(" ").toLowerCase().includes(q.trim().toLowerCase()));
  return <section className="stp-panel"><div className="wop">
    <label><strong>商品档案 · 近 7 天投放</strong>
      <select value={sel} className="dsx-input" onChange={e=>{choose(e.target.value);search("")}}>
        <option value="">按店铺、站点和 MSKU 选择商品</option>
        {data.rows.map(r=><option key={JSON.stringify(destination(r))} value={JSON.stringify(destination(r))}>{r.shop} · {r.site} · {r.asin} · {r.msku}</option>)}
      </select></label>
    {error&&<Notice tone="bad">{error}</Notice>}
    {row&&!profile&&!error&&<Skeleton rows={2}/>}
    {profile&&row&&<>
      <div><b>{profile.market.title||row.asin}</b><p>售价 {row.price??"—"}　FBA 可售 {row.fba_available??"—"}　30 天销量 {row.units_30d??"—"}　卖家精灵预估月销 {profile.market.est_sales??"—"}</p></div>
      <div className="wop-head"><b>结算 · {profile.finance_period?.join(" 至 ")||"暂无匹配记录"}{profile.settlement && " · "+(profile.settlement.currency||"币种待核实")}</b><StoreRefresh scope="settlement">{null}</StoreRefresh></div>
      <Metrics row={profile.settlement} keys={["sales","profit","margin","ads_cost","ads_orders","refund_rate"]}/>
      <div className="wop-head">{(Object.keys(tabs) as Tab[]).map(k=><Button key={k} kind={tab===k?"primary":undefined} size="sm" onClick={()=>view(k)}>{tabs[k]} · {profile.ad_notes?.[k] && !profile[k].length?"—":profile[k].length}</Button>)}
        <Button size="sm" onClick={()=>bump(v=>v+1)}>重读数据仓</Button></div>
      <div className="wop-head"><span>广告期 {profile.period?.join(" 至 ")||"尚未核对"} · 只关联同一时段。多商品组的词指标由全组共享。</span>
        {tab!=="products"&&<StoreRefresh scope="products_7d">{null}</StoreRefresh>}<StoreRefresh scope={schedule}>{null}</StoreRefresh></div>
      {profile.ad_notes?.[tab] && <Notice tone="warn">{profile.ad_notes[tab]}</Notice>}
      <input className="dsx-input" type="search" value={q} onChange={e=>search(e.target.value)} placeholder="按活动、广告组、投放词或搜索词筛选"/>
      {!rows.length?<small>{profile.ad_notes?.[tab]?"可刷新广告商品和对应明细后重读。":"没有匹配行。"}</small>:<div className="dsx-table-wrap"><table className="dsx-table">
        <thead><tr><th>广告活动 / 广告组</th><th>投放 / 搜索词</th><th>匹配</th><th>自然排名</th><th>广告排名</th><th>点击</th><th>花费</th><th>订单</th><th>ACOS</th></tr></thead>
        <tbody>{rows.map((r,i)=><tr key={i}><td>{r.campaign} · {r.currency||"币种待核实"}<br/>{r.group} {Number(r.sku_count)>1&&" · 多商品组"}</td><td>{r.target&&r.target+" → "}{r.word}<br/>{r.id}</td>
          <td>{r.match??"—"}</td><td>{r.organic_rank??"—"}</td><td>{r.ad_rank??"—"}</td>{["clicks","ads_cost","ads_orders","acos"].map(k=><td key={k}>{display(k,r[k])}</td>)}</tr>)}</tbody>
      </table></div>}
      <LocalWords key={sel} query={row.asin} site={row.site} reverse onSaved={()=>bump(v=>v+1)}/>
    </>}
  </div></section>;
}
