import { useState, useEffect, useRef } from "react";
import { ArrowRight, Clock, Database, Search } from "lucide-react";
import type { GatewayCatalog, GatewayResult, MemberState } from "../../../api/dataSources";
import { CopyBlock } from "./WarehouseHelp";
import { chooseWebsite, getDataSource } from "../../../lib/dataSource";

export type Query = {cap:string; source:string; query:string; site:string; shop:string};
export const emptyQuery: Query = {cap:"monthly_sales", source:"stored", query:"", site:"US", shop:""};
export function requestFor(q: Query, kind: "asin"|"keyword", only:boolean) {
  return {[kind]:q.query.trim(),source:q.source,site:q.site,cache_only:only,
    ...(q.cap==="lingxing_item" ? {shop:q.shop.trim()} : {})};
}

export function Result({data}:{data:GatewayResult}) {
  const result = useRef<HTMLElement>(null);
  useEffect(()=>{result.current?.scrollIntoView({block:"nearest"});},[data]);
  const obj = (typeof data.data === "object" && data.data!==null && !Array.isArray(data.data)) ?
    data.data as Record<string,unknown> : {};
  const detail = obj.detail && typeof obj.detail==="object" ? obj.detail as Record<string,unknown> : {};
  const view = Object.entries({...obj,...(obj.keyword && obj.detail ? {
    search_volume:detail.monthly_search_volume ?? detail["月搜索量"] ?? detail.searchVolume ?? detail.search_volume,
  } : {})}).filter(([k,v])=>!["site","raw_report","data_source","error","marketplace"].includes(k)
      && (typeof v==="string" || typeof v==="number")).slice(0,20);
  const labels:Record<string,string> = {monthly_sales:"预估月销量",search_volume:"月搜索量",asin:"ASIN",title:"标题",brand:"品牌",
    est_sales:"预估月销量",price:"价格（站点货币）",keyword:"关键词",bsr:"BSR",rating:"评分",review_count:"评论数",
    shop:"店铺",msku:"商家 SKU",units_30d:"近 30 天销量",fba_available:"FBA 可售库存"};
  const until = new Date(Date.parse(data.fetched_at) + data.ttl_days*86400000);
  return <section className="cmx-box gw-result" aria-live="polite" ref={result}>
    <div className="cmx-row">
      <span className="cmx-tag">{data.cached ? "已复用" : data.coalesced ? "合并查询" : data.persisted ? "已查询并入库" : "本次未入库"}</span>
      <b>{data.source_name} · {data.site}</b>
    </div>
    <div><b>{data.cached ? "本次没有联系外部来源" : data.coalesced ? "本次与相同请求共用一次查询" : data.definition}</b>
      {data.cached && <p className="cmx-sub">{data.definition}</p>}</div>
    {view.length>0 && <dl className="cmx-kv">{view.map(([k,v])=><div key={k}
      className={["monthly_sales","est_sales","search_volume","units_30d","fba_available"].includes(k)?"gw-metric":undefined}>
      <dt>{labels[k] || k}</dt><dd>{String(v)}</dd></div>)}</dl>}
    <small>采集于 {new Date(data.fetched_at).toLocaleString("zh-CN")} {data.persisted && <>· 此项可复用至 {until.toLocaleString("zh-CN")}</>}</small>
    {!data.persisted && <p className="cmx-warn">请检查返回是否完整、数据仓开关和磁盘空间。再次查询可能会消耗额度。</p>}
    {data.warnings.map(w=><small key={w}>{w}</small>)}
    <details><summary>查看完整返回字段</summary><pre>{JSON.stringify(data.data,null,2)}</pre></details>
  </section>;
}

type Props = {
  form:Query; set:(q:Query)=>void; config:GatewayCatalog; state:MemberState; busy:boolean;
  run:(only:boolean)=>void; saveDays:(days:number)=>Promise<void>; connect:()=>void; help:()=>void;
  error:string; result?:GatewayResult;
};

export function WarehouseQuery({form:q,set,config,state,busy,run,saveDays,connect,help,error,result}:Props) {
  const [days,setDays] = useState("");
  const [preferred,setPreferred] = useState<string>(getDataSource);
  const [prefError,setPrefError] = useState("");
  const spec = config.capabilities.find(c=>c.key===q.cap);
  if (!spec) return <p role="alert">当前版本没有此指标，请刷新页面</p>;
  const shop = q.cap==="lingxing_item";
  const asin = spec.kind==="asin";
  const sources = config.sources.filter(s=>s.capabilities.includes(q.cap));
  const cards = ["home_asin_pulse","home_keyword_pulse","monthly_sales","search_volume","product_detail"];
  const web = state.channels.filter(r=>r.enabled && (shop ? r.source==="web:lingxing" :
    r.source!=="web:lingxing" && cards.includes(q.cap)));
  const stored = q.source==="stored";
  const member = web.find(s=>s.source===q.source);
  const api = sources.find(s=>s.id===q.source);
  const canAuto = !shop && sources.length>0;
  const usable = stored || !!api || (q.source==="auto" && canAuto) || !!member;
  const ready = usable && /^[A-Z]{2}$/.test(q.site) && (!shop || q.shop.trim()) &&
    (asin ? /^[A-Za-z0-9]{10}$/.test(q.query.trim()) : !!q.query.trim());
  const machine = state.nodes.find(n=>n.id===member?.node);
  const online = machine?.online && !machine.locked;
  const registered = machine?.member_scopes?.includes(q.source.split(":")[1]+":"+spec.kind+":"+q.site);
  const displayName = member?.label || api?.name || "自动选定的一家接口";
  const filled = q.query.trim() || (asin?"B0TESTA123":"travel bag");
  const example = requestFor({...q,query:filled,site:q.site||"US",shop:q.shop||"Demo-US"},spec.kind,stored);
  const {cache_only,...body} = example;
  const line = `/api/data/${q.cap}`;
  const post = !!member || q.source==="rest:lingxing";
  const args = new URLSearchParams({...body,cache_only:String(cache_only)} as Record<string,string>);
  return <>
    <section className="cmx-box gw-query">
      <div className="cmx-row gw-query-title"><Search size={17}/><h3>查一条数据</h3>
        <button type="button" className="gw-text cmx-refresh" onClick={help}><span>第一次用？</span>看演示<ArrowRight size={14}/></button></div>
      <fieldset disabled={busy}>
        <div className="cmx-grid gw-fields">
          <label className="gw-field-wide">查什么<select className="gw-cap" value={q.cap} onChange={e=>{
            const cap=e.target.value;
            const next=config.capabilities.find(c=>c.key===cap);
            const same=next?.kind===spec.kind;
            const compatible=shop===(cap==="lingxing_item") && (!!api?.capabilities.includes(cap) || (!!member && cards.includes(cap)));
            setDays("");set({...q,cap,source:compatible?q.source:"stored",query:same?q.query:"",shop:cap==="lingxing_item"?q.shop:""});
          }}>{config.capabilities.map(c=><option value={c.key} key={c.key}>{c.label}</option>)}</select></label>
          <label className="gw-field-wide">从哪里查<select className="gw-source" value={usable?q.source:""} onChange={e=>set({...q,source:e.target.value})}>
            {!usable && <option value="" disabled>来源已停用，请重新选择</option>}
            <option value="stored">只查仓内 · 所有已接来源</option>
            {web.map(s=><option key={s.source} value={s.source}>{s.label}</option>)}
            {sources.map(s=><option key={s.id} value={s.id}>{s.name}{shop?"":" · 接口"}</option>)}
            {canAuto && <option value="auto">自动选接口 · 可能扣点</option>}
          </select></label>
          <label>站点<input className="gw-site" value={q.site} maxLength={2} placeholder="US" autoComplete="off" autoCapitalize="characters"
            onChange={e=>set({...q,site:e.target.value.toUpperCase().replace(/[^A-Z]/g,"")})}/></label>
          <label>{asin?"ASIN":"关键词"}<input className="gw-input" value={q.query} maxLength={asin?64:120}
            placeholder={asin?"输入 10 位 ASIN":"例如 travel bag"} autoComplete="off" enterKeyHint={stored?"search":"done"}
            autoCapitalize={asin?"characters":"none"} onChange={e=>set({...q,query:e.target.value})}
            onKeyDown={e=>{if(e.key==="Enter" && ready && stored && !e.nativeEvent.isComposing)run(true);}}/></label>
          {shop && <label className="gw-shop-label">领星店铺全名<input className="gw-shop" value={q.shop} maxLength={64}
            placeholder="与所登记的店铺名称完全一致" onChange={e=>set({...q,shop:e.target.value})}/></label>}
        </div>
        {asin && q.query.trim() && !/^[A-Za-z0-9]{10}$/.test(q.query.trim()) && <small className="cmx-warn">请输入一个由 10 位字母或数字组成的 ASIN，请勿粘贴商品链接。</small>}
        {!stored && <div className="gw-hint">
          {!usable ? <b>所选来源已停用。请检查授权或手动重新选择。</b> :
          <><b>先查{displayName}的仓内记录。</b> 缺数据时
            {member ? "只启动已授权电脑上的这一次搜索，不转用付费市场接口。网页会员次数仍可能减少。" :
              "联系此接口，可能产生费用。失败后停止。"}
            {member && (!online || !registered || member.today>=member.cap || member.retry_in>0) && <p className="cmx-warn">
              {!online ? "电脑离线或已锁屏" : !registered ? "电脑未登记这类查询或站点" : member.today>=member.cap ? "已达今日上限" : `距离下次派发约 ${member.retry_in} 秒，请稍后刷新`}，仍可先读仓内记录。</p>}
          </>}
        </div>}
        <div className="cmx-row gw-actions">
          <button type="button" className={"dsx-btn gw-search"+(stored?" primary":"")} disabled={!ready || !config.enabled}
            onClick={()=>run(true)}><Database size={16}/>{busy?"正在查询…":"只查仓内"}</button>
          {!stored && <button type="button" className="dsx-btn primary gw-fetch" disabled={!ready || !config.enabled}
            onClick={()=>run(false)}>{busy?"正在查询…":member || shop?"按需查一次":"按需查接口（可能扣点）"}</button>}
          {stored && <small className="gw-local">只读本地记录，不消耗外部额度。</small>}
          <button type="button" className="gw-text gw-go-setup" onClick={connect}>
            {web.length ? "管理来源" : "接入网页或自建 API"}<ArrowRight size={14}/></button>
        </div>
        <div className="gw-notes">
          <small>{spec.definition} <span>· 有效 {spec.days} 天</span></small>
          {stored && <small>{shop?"店铺、站点和商品需全部匹配。":"有多条记录时，显示最新有效的一条。"}查不到时，请在「从哪里查」选一家来源。</small>}
        </div>
        {!shop && member && <div className="gw-preference">
          {preferred===q.source ? <b>已选作本浏览器的工作台来源</b> : <button type="button" className="gw-text gw-prefer"
            onClick={()=>{
              try { chooseWebsite(q.source);setPreferred(q.source);setPrefError(""); }
              catch {setPrefError("浏览器未能保存来源，请手动选择。");}
            }}>将{member.label}设为工作台来源</button>}
          <p className="cmx-sub">{prefError || "用于市场看板、市场调研、打法推荐，关闭这两类报告的多来源交叉验证。"}{member.on_demand?"单条查询会按需取数。":"当前仅能读库，可在接入来源开启按需查询。"}</p>
        </div>}
      </fieldset>
      {busy && <p className="cmx-sub" role="status">等待结果。网页查询可能需要约 85 秒，请勿重复点击。</p>}
      {error && <p className="cmx-error" role="alert">{error}</p>}
    </section>
    {result && <Result data={result}/>}
    <section className="cmx-box gw-advanced">
      <details><summary><Clock size={14}/>　调整「{spec.label}」的有效期</summary>
        <p>只修改这一项。缩短有效期后，再次按需查询可能消耗来源额度。</p>
        <div className="cmx-row"><label>天数（1 至 90）<input inputMode="numeric" placeholder={String(spec.days)} maxLength={2}
          value={days} onChange={e=>setDays(e.target.value.replace(/\D/g,""))}/></label>
          <button type="button" className="dsx-btn sm cmx-submit" disabled={+days<1 || +days>90 || busy}
            onClick={async()=>{await saveDays(+days);setDays("");}}>保存有效期</button>
        </div></details>
      {usable && <details><summary>查看工作台 API 示例</summary>
        <p>在已登录的管理员会话中使用。复制示例不会发送请求。{stored ? "此示例只读仓库。" : "此示例允许在缺少数据时访问选定来源，可能消耗额度。"}</p>
        <CopyBlock key={line+args.toString()} text={post ? `POST ${line}\nContent-Type: application/json\n\n${JSON.stringify(body,null,2)}` : `GET ${line}?${args.toString()}`}/>
      </details>}
    </section>
  </>;
}
