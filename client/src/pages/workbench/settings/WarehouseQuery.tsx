import { Link, useNavigate } from "react-router-dom";
import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { useState, useEffect, useRef } from "react";
import { ArrowRight, ChartNoAxesCombined, Clock, Database, Package, Search, Store, type LucideIcon } from "lucide-react";
import { historyLabel, grantLabels } from "../../../api/dataSources";
import type { GatewayCatalog, GatewayResult, MemberState } from "../../../api/dataSources";
import { COUNTRY_NAME } from "../../../lib/marketplaces";
import { WarehouseSources } from "./WarehouseSources";
import type { Saved } from "./WarehouseLogin";
import type { StoredQuery } from "../../../api/dataSources";
import { CopyBlock, queryTerms } from "./WarehouseHelp";
import { chooseWebsite, getDataSource, loadCustomDataSources } from "../../../lib/dataSource";
import { spriteHistoryOption } from "../../../lib/spriteHistory";

export type Query = {cap:string; source:string; query:string; site:string; shop:string};
export const emptyQuery: Query = {cap:"monthly_sales", source:"stored", query:"", site:"US", shop:""};
export function requestFor(q: Query, kind: "asin"|"keyword", only:boolean) {
  return {[kind]:q.query.trim(),source:q.source,site:q.site,cache_only:only,
    ...(q.cap==="lingxing_item" ? {shop:q.shop.trim()} : {})};
}

const priority=["parent_units_30d","parent_revenue_30d","parent_growth_pct","monthly_sales","est_sales","monthly_sales_min",
  "est_sales_min","child_revenue_30d","child_revenue_min","price","bsr","variations","rating","review_count","fba_fee","gross_margin_pct"];
function metricValue(key:string, value:unknown) {
  if(typeof value!=="number")return String(value);
  const n=value.toLocaleString("zh-CN",{maximumFractionDigits:3});
  if(key==="monthly_sales_min" || key==="est_sales_min")return "至少 "+n+" 件";
  if(key==="child_revenue_min")return "至少 "+n;
  if(key.endsWith("_pct"))return n+"%";
  if(key==="parent_units_30d")return n+" 件";
  if(key.endsWith("_revenue_30d"))return n;
  return String(value);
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
      && (typeof v==="string" || typeof v==="number")).slice(0,36);
  if(data.source==="web:sellersprite" && obj.parent_units_30d!=null) {
    const rank=(k:string)=>priority.includes(k)?priority.indexOf(k):100;
    view.sort(([a],[b])=>rank(a)-rank(b));
  }
  const labels:Record<string,string> = {monthly_sales:"预估月销量",search_volume:"月搜索量",asin:"ASIN",title:"标题",brand:"品牌",
    monthly_sales_min:"近 30 天子体购买量",est_sales_min:"近 30 天子体购买量",
    parent_asin:"父体 ASIN",parent_units_30d:"近 30 天父体销量",parent_revenue_30d:"父体销售额",parent_growth_pct:"父体销量增长率",
    variations:"变体数",child_revenue_30d:"子体销售额",child_revenue_min:"子体销售额下限",questions:"问答数",
    new_ratings:"月新增评分数",review_rate_pct:"留评率",gross_margin_pct:"毛利率",listed_on:"上架时间",
    fba_fee:"FBA 费用",shipping:"买家运费",fulfillment:"配送方式",purchases:"月购买量",search_growth_pct:"搜索量增长率",
    spr:"SPR",title_density:"标题密度",ad_products:"广告竞品数",impressions:"展示量",clicks:"点击量",product_count:"商品数",
    demand_supply_ratio:"需供比",aba_rank:"ABA 月排名",ppc_bid:"PPC 竞价",
    est_sales:"预估月销量",price:"价格（站点货币）",keyword:"关键词",bsr:"BSR",rating:"评分",review_count:"评论数",
    shop:"店铺",msku:"商家 SKU",units_30d:"近 30 天销量",fba_available:"FBA 可售库存"};
  const until = new Date(Date.parse(data.fetched_at) + data.ttl_days*86400000);
  return <section className={"cmx-box gw-result"+(obj.parent_units_30d!=null?" gw-detail":"")} aria-live="polite" ref={result}>
    <div className="cmx-row">
      <span className="cmx-tag">{data.cached ? "已复用" : data.coalesced ? "合并查询" : data.persisted ? "已查询并入库" : "本次未入库"}</span>
      <b>{data.source_name} · {data.site}</b>
    </div>
    <div><b>{data.cached ? "本次没有联系外部来源" : data.coalesced ? "本次与相同请求共用一次查询" : data.definition}</b>
      {data.cached && <p className="cmx-sub">{data.definition}</p>}</div>
    {view.length>0 && <dl className="cmx-kv">{view.map(([k,v])=><div key={k}
      className={["parent_units_30d","parent_revenue_30d","monthly_sales","est_sales","monthly_sales_min","est_sales_min","search_volume","units_30d","fba_available"].includes(k)?"gw-metric":k==="title"?"gw-title":undefined}>
      <dt>{labels[k] || k}</dt><dd>{metricValue(k,v)}</dd></div>)}</dl>}
    {obj.parent_units_30d!=null && <small>金额按 {data.site} 站点币种显示，销量为卖家精灵估算。</small>}
    <small>采集于 {new Date(data.fetched_at).toLocaleString("zh-CN")} {data.persisted && <>· 此项可复用至 {until.toLocaleString("zh-CN")}</>}</small>
    {!data.persisted && <p className="cmx-warn">请检查返回是否完整、数据仓开关和磁盘空间。{data.source.startsWith("web:")?
      "再次查询可能会重新访问网站。":"再次查询可能消耗接口额度。"}</p>}
    {data.source==="web:lingxing" && data.persisted &&
      <Link className="gw-text" to="/store?source=web&tab=inventory&view=listing">在我的店铺查看库存和销量<ArrowRight size={14}/></Link>}
    {data.warnings.map(w=><small key={w}>{w}</small>)}
    <details><summary>查看完整返回字段</summary><pre>{JSON.stringify(data.data,null,2)}</pre></details>
  </section>;
}

type Props = {
  form:Query; set:(q:Query)=>void; config:GatewayCatalog; state:MemberState; busy:boolean;
  run:(only:boolean, source?:string, force?:boolean)=>void; saveDays:(days:number)=>Promise<void>; connect:()=>void;
  onSave:Saved; view:(row:StoredQuery)=>void;
  error:string; miss:boolean; result?:GatewayResult;
};

function Countdown({seconds}:{seconds:number}) {
  const [left,tick]=useState(seconds);
  useEffect(()=>{
    if(!left)return;
    const timer=setTimeout(()=>tick(left-1),1000);
    return ()=>clearTimeout(timer);
  },[left]);
  return left>0 ? <small>还需 {left} 秒才能发起新查询，已保存的记录随时可查。</small> : null;
}
const common = ["monthly_sales","search_volume","product_detail","lingxing_item"];
const names:Record<string,string>={lingxing_item:"店铺库存与销量",search_volume:"关键词搜索量",monthly_sales:"商品月销量"};
const indicators:Record<string,[LucideIcon,string]>={
  monthly_sales:[ChartNoAxesCombined,"按 ASIN 或链接查预估月销量"],
  search_volume:[Search,"查一个关键词的月搜索量"],
  product_detail:[Package,"按 ASIN 或链接看标题、品牌等"],
  lingxing_item:[Store,"填店铺名和 ASIN，查库存和近 30 天销量"],
};
export function WarehouseQuery({form:q,set,config,state,busy,run,saveDays,connect,onSave,view,error,miss,result}:Props) {
  const [days,setDays] = useState("");
  const navigate = useNavigate();
  const [preferred,setPreferred] = useState<string>(getDataSource);
  const [prefError,setPrefError] = useState("");
  const spec = config.capabilities.find(c=>c.key===q.cap);
  if (!spec) return <p role="alert">当前版本没有此指标，请刷新页面</p>;
  const shop = q.cap==="lingxing_item";
  const asin = spec.kind==="asin";
  const sources = config.sources.filter(s=>s.capabilities.includes(q.cap));
  const cards = ["home_asin_pulse","home_keyword_pulse","monthly_sales","search_volume","product_detail"];
  const history = shop && state.channels.find(r=>r.source==="web:lingxing" && r.history_only);
  const marketHistory = config.enabled && cards.includes(q.cap) && state.channels.some(r=>r.source==="web:sellersprite" && r.history_only && !r.enabled)
    ? spriteHistoryOption() : null;
  const web = state.channels.filter(r=>r.enabled && !r.history_only && (shop ? r.source==="web:lingxing" :
    r.source!=="web:lingxing" && cards.includes(q.cap)));
  const stored = q.source==="stored";
  const member = web.find(s=>s.source===q.source);
  const api = sources.find(s=>s.id===q.source);
  const canAuto = !shop && sources.length>0;
  const usable = stored || !!api || (q.source==="auto" && canAuto) || !!member;
  const ready = usable && /^[A-Z]{2}$/.test(q.site) && (!shop || q.shop.trim()) &&
    (asin ? /^[A-Za-z0-9]{10}$/.test(q.query.trim()) : !!q.query.trim());
  const machine = state.nodes.find(n=>n.id===member?.node);
  const online = member?.builtin || (machine?.online && !machine.locked);
  const registered = member?.builtin || machine?.member_scopes?.includes(q.source.split(":")[1]+":"+spec.kind+":"+q.site);
  const displayName = member?.label || api?.name || "自动选择的接口";
  const options=[...web.map(r=>({id:r.source,name:r.label})),...sources];
  const memberSites=new Set(["US","CA","DE","FR","IT","UK","ES","MX","AU","JP","IN","BR"]);
  const locations=Object.keys(COUNTRY_NAME).filter(code=>code===q.site || (code!=="GB" && (!member || memberSites.has(code))));
  if(!locations.includes(q.site))locations.unshift(q.site);
  const metrics=[...common.flatMap(k=>config.capabilities.filter(c=>c.key===k)),
    ...config.capabilities.filter(c=>!common.includes(c.key)).sort((a,b)=>a.kind.localeCompare(b.kind))];
  const supported=!member || memberSites.has(q.site);
  const showLogin=!history && (shop || cards.includes(q.cap)) && !web.length && !sources.some(s=>s.id==="helium10" || s.id==="rest:lingxing");
  const recent=config.recent.filter(r=>shop===(r.capability==="lingxing_item")).slice(0,3);
  const filled = q.query.trim() || (asin?"B0TESTA123":"travel bag");
  const example = requestFor({...q,query:filled,site:q.site||"US",shop:q.shop||"Demo-US"},spec.kind,stored);
  const {cache_only,...body} = example;
  const line = `/api/data/${q.cap}`;
  const post = !!member || q.source==="rest:lingxing";
  const args = new URLSearchParams({...body,cache_only:String(cache_only)} as Record<string,string>);
  return <>
    <section className="cmx-box gw-query">
      <div className="cmx-row gw-query-title"><Search size={17}/><h3>想查什么？</h3>
        <button type="button" className="gw-text gw-go-setup" disabled={busy} onClick={connect}>
          {options.length||history||marketHistory?"管理账号":"登录账号"}<ArrowRight size={14}/></button></div>
      {history && <p className="gw-hint">{historyLabel(history.history_reason)}。<Link to="/bi?source=web">查看经营分析</Link></p>}
      {shop && <Link className="gw-text" to="/store?source=web&tab=inventory&view=listing">{history?"查看本机已有的商品和销量":"去我的店铺，直接读取领星商品列表"}<ArrowRight size={14}/></Link>}
      <fieldset disabled={busy}>
        <div className="cmx-grid gw-fields">
          <label className="gw-kind">查询项目<FieldSelect title="查询项目" className="gw-cap" value={q.cap} disabled={busy}
            options={metrics.map(c=>({value:c.key, label:names[c.key] || c.label,
              group:common.includes(c.key)?"常用查询":c.kind==="asin"?"更多指标 · 输入 ASIN":"更多指标 · 输入关键词",
              icon:indicators[c.key]?.[0], sub:indicators[c.key]?.[1]}))}
            onChange={cap=>{
              const next=config.capabilities.find(c=>c.key===cap);
              const compatible=shop===(cap==="lingxing_item") && (!!api?.capabilities.includes(cap) || (!!member && cards.includes(cap)));
              setDays("");set({...q,cap,source:compatible?q.source:"stored",query:next?.kind===spec.kind?q.query:""});
            }}/></label>
          <label className="gw-from" hidden={!options.length && !marketHistory && stored}>数据来源
            <FieldSelect className="gw-source" title="数据来源" value={usable?q.source:""} disabled={busy}
              placeholder="请重新选择" onChange={source=>{
                if (marketHistory && source===marketHistory.value) {
                  void loadCustomDataSources(true);
                  navigate(marketHistory.value);
                } else set({...q,source});
              }}
              options={[{value:"stored",label:"本机记录",sub:"只查已保存的数据"},
                ...(marketHistory?[marketHistory]:[]),
                ...options.map(s=>({value:s.id,label:s.name,sub:queryTerms(s.id)})),
                ...(canAuto?[{value:"auto",label:"自动选接口",sub:"可能扣点"}]:[])]}/></label>
          <label>站点<FieldSelect className="gw-site" title="站点" value={q.site} disabled={busy}
            onChange={site=>set({...q,site})} options={siteOptions(locations)}/></label>
          <label>{asin?"商品 ASIN":"关键词"}<input className="gw-input" value={q.query} maxLength={asin?512:120}
            placeholder={asin?"ASIN 或链接":"例如 travel bag"} autoComplete="off" enterKeyHint={stored?"search":"done"}
            autoCapitalize={asin?"characters":"none"} onChange={e=>{
              const input=e.target.value;
              const product=asin && input.match(/\/(?:dp|gp\/product|gp\/aw\/d)\/([a-z0-9]{10})(?:[/?#]|$)/i);
              set({...q,query:product?product[1].toUpperCase():input});
            }}
            onKeyDown={e=>{if(e.key==="Enter" && ready && stored && !e.nativeEvent.isComposing)run(true);}}/></label>
          {shop && <label className="gw-shop-label">领星店铺名称<input className="gw-shop" value={q.shop} maxLength={64}
            placeholder="与领星显示的店铺全名一致" onChange={e=>set({...q,shop:e.target.value})}/></label>}
        </div>
        {asin && q.query.trim() && !/^[A-Za-z0-9]{10}$/.test(q.query.trim()) && <small className="cmx-warn">请输入 10 位 ASIN 或含 ASIN 的商品链接。</small>}
        {!stored && <div className="gw-hint">
          {!usable && history && q.source==="web:lingxing" ? <b>领星网页查询已暂停。</b> : !usable ? <b>这个账号已断开，请重新登录或选择其他来源。</b> :
          <>优先读本机记录。没有时查{displayName}，{queryTerms(q.source)}。
            {!supported && <p className="cmx-warn">这个网页账号暂不支持该站点，请切换站点或来源。</p>}
            {member && <p>{member.grant_state?grantLabels[member.grant_state]:"网站会话待验证"}。读取本机记录不会验证会话。</p>}
            {member && (!online || !registered) && <p className="cmx-warn">
              {!online ? "已配对电脑离线或已锁屏" : "电脑未登记这类查询或站点"}，仍可查本机记录。</p>}
            {!!member?.retry_in && <Countdown key={member.retry_in} seconds={member.retry_in}/>}
          </>}
        </div>}
        <div className="cmx-row gw-actions">
          {!stored && <button type="button" className="dsx-btn primary gw-fetch" disabled={!ready || !config.enabled || !supported}
            onClick={()=>run(false)}><Search size={16}/>{busy?"查询中…":"查询"+(names[q.cap]||spec.label)}</button>}
          {member?.builtin && q.source==="web:sellersprite" && <button type="button" className="dsx-btn gw-force"
            disabled={!ready || !config.enabled || !supported}
            onClick={()=>run(false,q.source,true)}>从网页刷新</button>}
          <button type="button" className={"dsx-btn gw-search"+(stored?" primary":"")} disabled={!ready || !config.enabled}
            onClick={()=>run(true)}><Database size={16}/>{busy && stored?"正在查询…":"查本机记录"}</button>
          {stored && <small className="gw-local">不访问外部来源。{options.length>0 && "查新数据可切换来源。"}</small>}
        </div>
        {!shop && member && <details className="gw-preference"><summary>在看板和报告中使用这个账号</summary>
          {preferred===q.source ? <b>已选作本浏览器的工作台来源</b> : <button type="button" className="gw-text gw-prefer"
            onClick={()=>{
              try { chooseWebsite(q.source);setPreferred(q.source);setPrefError(""); }
              catch {setPrefError("浏览器未能保存来源，请手动选择。");}
            }}>将{member.label}设为工作台来源</button>}
          <p className="cmx-sub">{prefError || "用于市场看板、市场调研、打法推荐，关闭这两类报告的多来源交叉验证。"}{member.builtin && member.source==="web:sellersprite"?"选品分析也能直接选本机数据仓。":member.on_demand?"单条查询会按需取数。":"当前只读本机记录，可在重新授权时允许补查。"}</p>
        </details>}
      </fieldset>
      {busy && <p className="cmx-sub" role="status">正在查找{q.query}的{spec.label}…</p>}
      {miss ? <div className="gw-hint" role="status">本机还没有这条有效记录。
        {stored && !!options.length && <><span>选一个来源补查。{options.slice(0,4).some(s=>!s.id.startsWith("web:")) && "使用接口可能消耗接口额度。"}</span>
          <div className="cmx-row">{options.slice(0,4).map(s=><button key={s.id} className="dsx-btn sm gw-once" type="button"
            disabled={!ready || busy || !config.enabled || (s.id.startsWith("web:") && !memberSites.has(q.site))} onClick={()=>run(false,s.id)}>用{s.name}查</button>)}</div></>}
        {!stored && <span> 可以用{displayName}查询新数据。</span>}
        {!options.length && !showLogin && !history && <button className="gw-text" onClick={connect}>连接支持该指标的接口</button>}
      </div> : error && <p className="cmx-error" role="alert">{error}</p>}
    </section>
    {result && <Result data={result}/>}
    {config.enabled && !busy && !result && stored && <>
      {showLogin && <WarehouseSources state={state} config={config} onSave={onSave} compact shop={shop}/>}
      {!showLogin && !miss && !!options.length && !recent.length && <section className="cmx-box gw-ready">
        <h3>选择账号查新数据</h3><div className="cmx-row">
          {options.map(s=><button type="button" key={s.id} className="dsx-btn gw-choose" onClick={()=>set({...q,source:s.id})}>
            {s.name}<ArrowRight size={14}/></button>)}
        </div>
      </section>}
      {!!recent.length && <section className="cmx-box gw-recent"><h3>最近查询</h3>
        {recent.map((r,i)=><button type="button" key={i} onClick={()=>view(r)} className="gw-text">
          <b>{r.query} · {r.site}</b> {config.capabilities.find(c=>c.key===r.capability)?.label} · {r.name}
          <ArrowRight size={14}/></button>)}</section>}
    </>}
    <details className="cmx-box gw-advanced"><summary>查询设置</summary>
      <p className="cmx-sub">{spec.definition} · 有效 {spec.days} 天</p>
      <details><summary><Clock size={14}/>　调整「{spec.label}」的有效期</summary>
        <p>只修改这一项。有效期缩短后，工作台可能更早重新访问所选来源。</p>
        <div className="cmx-row"><label>天数（1 至 90）<input inputMode="numeric" placeholder={String(spec.days)} maxLength={2}
          value={days} onChange={e=>setDays(e.target.value.replace(/\D/g,""))}/></label>
          <button type="button" className="dsx-btn sm cmx-submit" disabled={+days<1 || +days>90 || busy}
            onClick={async()=>{await saveDays(+days);setDays("");}}>保存有效期</button>
        </div></details>
      {usable && <details><summary>查看工作台 API 示例</summary>
        <p>在已登录的管理员会话中使用。复制示例不会发送请求。{stored ? "此示例只读仓库。" :
          <>缺少记录时会访问{displayName}，{queryTerms(q.source)}。</>}</p>
        <CopyBlock key={line+args.toString()} text={post ? `POST ${line}\nContent-Type: application/json\n\n${JSON.stringify(body,null,2)}` : `GET ${line}?${args.toString()}`}/>
      </details>}
    </details>
  </>;
}
