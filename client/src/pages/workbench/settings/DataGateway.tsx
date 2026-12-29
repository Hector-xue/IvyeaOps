import { useCallback, useEffect, useRef, useState } from "react";
import { Files, PlayCircle, Database, UserRound, RefreshCw, Search } from "lucide-react";
import { MetaItem, PageHeader } from "../../../components/ds";
import { gatewayCatalog, gatewayDays, lookupData, members } from "../../../api/dataSources";
import type { GatewayCatalog, GatewayResult, MemberState, StoredQuery } from "../../../api/dataSources";
import { loadCustomDataSources } from "../../../lib/dataSource";
import { errText } from "../../../lib/errText";
import DataHealth from "./DataHealth";
import WarehouseReports from "./WarehouseReports";
import WarehouseBackfill from "./WarehouseBackfill";
import DataWarehouse from "./DataWarehouse";
import { WarehouseHelp } from "./WarehouseHelp";
import { WarehouseSources } from "./WarehouseSources";
import { WarehouseQuery, emptyQuery, requestFor, type Query } from "./WarehouseQuery";
import "../commerce/commerce.css";
import "./warehouse.css";

const sections = [
  ["query","查数据",Search],["connect","我的账号",UserRound],["reports","报表管理",Files],["records","记录与健康",Database],["help","演示",PlayCircle],
] as const;
type Section = typeof sections[number][0];

export default function DataGateway({standalone=false,initialReports=false,initialRecords=false,initialHealth=false,initialShop=false,initialHelp=false,initialConnect=false}:{
  standalone?:boolean;initialReports?:boolean;initialRecords?:boolean;initialHealth?:boolean;initialShop?:boolean;initialHelp?:boolean;initialConnect?:boolean
}) {
  const [tab,setTab] = useState<Section>(initialReports?"reports":initialHelp?"help":initialRecords||initialHealth?"records":initialConnect?"connect":"query");
  const [recordView, selectView]=useState<"records"|"health"|"backfill">(initialHealth?"health":"records");
  const [config,setConfig] = useState<GatewayCatalog>();
  const [state,setState] = useState<MemberState>();
  const [form,setForm] = useState<Query>(initialShop?{...emptyQuery,cap:"lingxing_item"}:emptyQuery);
  const [result,setResult] = useState<GatewayResult>();
  const [error,setError] = useState("");
  const [miss,setMiss] = useState(false);
  const [loadError,setLoadError] = useState("");
  const [busy,setBusy] = useState(false);
  const [notice,setNotice] = useState("");
  const [recordsVersion, refreshRecords] = useState(0);
  const [target,setTarget] = useState(initialShop?"web:lingxing":"web:sellersprite");
  const serial = useRef(0);
  const head = useRef<HTMLDivElement>(null);
  const load = useCallback(async()=>{
    const id = ++serial.current;
    try {
      const [cat,details]=await Promise.all([gatewayCatalog(),members()]);
      if (id!==serial.current) return;
      setConfig(cat);setState(details);setLoadError("");
    } catch(e) {
      if (id===serial.current) {
        setState(undefined);setConfig(undefined);
        setLoadError(errText(e,"读取数据仓状态失败，请稍后刷新"));
      }
    }
  },[]);
  useEffect(()=>{void load();},[load]);
  function reset(q:Query) {setMiss(false);setForm(q);setResult(undefined);setNotice("");setError("");}
  function go(next:Section) {
    if (tab!==next) {
      setNotice("");setError("");setMiss(false);
      if (tab==="connect" && next!=="query") void load();
      if (next!=="query") setResult(undefined);
      setTab(next);
    }
    if (standalone) head.current?.closest(".content")?.scrollTo({top:0});
    else if (head.current && head.current.getBoundingClientRect().top < 40)
      head.current.scrollIntoView({block:"start"});
  }
  function connect() {
    setTarget(form.cap==="lingxing_item" ? form.source==="rest:lingxing" ? "rest:lingxing" : "web:lingxing"
      : form.source.startsWith("web:") ? form.source : form.source.startsWith("custom:") ? "custom" : "web:sellersprite");
    go("connect");
  }
  async function run(q:Query,only:boolean,force=false) {
    const spec = config?.capabilities.find(c=>c.key===q.cap);
    if (!spec || !config?.enabled || busy) return;
    setBusy(true);reset(q);
    try {setResult(await lookupData(q.cap,{...requestFor(q,spec.kind,only),...(force?{force:true}:{})}));}
    catch(e) {
      if (only && (e as {response?:{status?:number}})?.response?.status===404) setMiss(true);
      else setError(errText(e,"查询未完成"));
    }
    finally {
      await load();setBusy(false);
      if (q.source.startsWith("web:")) void loadCustomDataSources(true);
    }
  }
  async function saveDays(days:number) {
    reset(form);setBusy(true);
    try {
      await gatewayDays({[form.cap]:days});await load();setNotice("已保存这个指标的有效期。");
    } catch(e) {setError(errText(e,"未能更新有效期"));}
    finally {setBusy(false);}
  }
  async function saved(source:string, active:boolean) {
    await Promise.all([load(),loadCustomDataSources(true)]);
    const shop=source.endsWith(":lingxing");
    if (active) {
      const retain=shop ? form.cap==="lingxing_item" : form.cap!=="lingxing_item" &&
        (config?.sources.find(s=>s.id===source)?.capabilities.includes(form.cap) ??
          ["monthly_sales","product_detail","home_asin_pulse","search_volume","home_keyword_pulse"].includes(form.cap));
      reset({...emptyQuery,...(retain?form:{cap:shop?"lingxing_item":"monthly_sales"}),source});
      go("query");
      setNotice("已选好账号，点查询后才会访问来源。");
    } else {
      if (form.source===source) reset({...form,source:"stored"});
      setNotice("已断开连接，相关的旧记录已隐藏。");
    }
  }
  function view(row:StoredQuery) {
    const q={cap:row.capability,query:row.query,source:row.source,site:row.site,shop:row.shop};
    go("query");reset(q);
    if (row.fresh) void run(q,true);
    else setNotice("这条记录已过期，已为你填入查询条件。尚未访问外部来源。");
  }
  const status=config ? (config.enabled?"自动保存查询结果":"数据仓已关闭"):"正在读取状态";
  const reload=<button className="dsx-btn sm cmx-refresh gw-reload" type="button" disabled={busy}
    onClick={()=>{reset(form);refreshRecords(n=>n+1);void load();void loadCustomDataSources(true);}}><RefreshCw size={14}/>刷新</button>;
  return <>
    {standalone && <PageHeader<Section> title="本机数据仓"
      tabs={sections.map(([key,label])=>({key,label,disabled:busy,className:"gw-tab-"+key}))}
      tab={tab} onTab={id=>id==="connect" ? connect() : go(id)}
      meta={<MetaItem tone={config?.enabled?"good":"idle"}>{status}</MetaItem>} actions={reload}/>}
    <div className="cmx gw-panel" ref={head}>
    {!standalone && <div className="cmx-row gw-head">
      <span className="cmx-tag gw-state" data-enabled={config?.enabled}>{status}</span>
      <span className="cmx-sub">先读本地记录，缺数据时按你的选择取数</span>
      {reload}
    </div>}
    {!standalone && <nav className="gw-tabs" aria-label="本机数据仓">
      {sections.map(([id,label,Symbol])=><button key={id} type="button" disabled={busy} aria-pressed={tab===id}
        className={"gw-tab gw-tab-"+id} onClick={()=>id==="connect" ? connect() : go(id)}><Symbol size={16}/>{label}</button>)}
    </nav>}
    {notice && <div className="gw-hint" role="status">{notice}</div>}
    {loadError && <div className="cmx-error" role="alert">{loadError}</div>}
    {tab==="records" && <div className="cmx-row gw-reports" role="group" aria-label="数据仓记录">
      <button type="button" className="dsx-btn sm" aria-pressed={recordView==="records"} onClick={()=>selectView("records")}>查询记录</button>
      <button type="button" className="dsx-btn sm" aria-pressed={recordView==="health"} onClick={()=>selectView("health")}>数据健康中心</button>
      <button type="button" className="dsx-btn sm gw-open-backfill" aria-pressed={recordView==="backfill"} onClick={()=>selectView("backfill")}>领星回补</button>
    </div>}
    {tab==="reports"?<WarehouseReports version={recordsVersion} onBusy={setBusy}/>:tab==="records"&&recordView==="backfill"?<WarehouseBackfill key={recordsVersion}/>:
     tab==="records"&&recordView==="health"?<DataHealth key={recordsVersion}/>:tab==="help"?<WarehouseHelp onQuery={()=>go("query")}/>:
      config && state ? <>
        {!config.enabled && tab!=="records" && <p className="gw-hint">数据仓已关闭。<button type="button" className="gw-text" onClick={()=>go("records")}>前往查询记录开启</button></p>}
        {tab==="query" && <WarehouseQuery form={form} set={reset} config={config} state={state} busy={busy}
          saveDays={saveDays} run={(only,source=form.source,force)=>void run({...form,source},only,force)} connect={connect} onSave={saved} view={view} result={result} error={error} miss={miss}/>}
        {tab==="connect" && <WarehouseSources config={config} state={state} onSave={saved} initial={target}/>}
        {tab==="records" && <section className="cmx-box gw-records" id="market-warehouse">
          <h3>最近查询</h3>
          {config.recent.length===0 && <div className="gw-hint">{config.enabled?"查过的商品和关键词会保存在这里。":"开启数据仓后可查看记录。"}</div>}
          {config.recent.map((row,i)=><div className="gw-record" key={i}>
            <div><b>{row.query} · {row.site} {row.shop}</b>
              <p className="cmx-sub">{row.name} · {config.capabilities.find(c=>c.key===row.capability)?.label} · {new Date(row.fetched_at).toLocaleString("zh-CN")}</p></div>
            <button type="button" className="dsx-btn sm" onClick={()=>view(row)}>{row.fresh?"查看记录":"已过期，填入条件"}</button>
          </div>)}
          <DataWarehouse key={recordsVersion} onChange={()=>{reset(form);void load();}}/>
        </section>}
      </> : !loadError && <p className="gw-loading" role="status">正在读取账号和查询记录…</p>}
    </div>
  </>;
}
