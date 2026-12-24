import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDown, ArrowUp, FileUp, RefreshCw } from "lucide-react";
import { importReport, shopReport, type ShopProducts, type StoreReport, type StoreReportKind, type StoreRow } from "../../../api/dataSources";
import { listTickets } from "../../../api/lingxing";
import { errText } from "../../../lib/errText";
import FieldSelect from "../../../components/ds/FieldSelect";
import { TicketStatus, TICKET_STATUS_ZH, fmtTs } from "../lingxingUi";
import { advice, display, fields, inventory, labels, totals } from "./storeMetrics";
import WarehouseRefresh from "./WarehouseRefresh";
import "./store-reports.css";

const title:Record<string,string>={ads:"商品广告表现",profit:"结算利润",promo:"已结算促销折扣",fba:"FBA 库存与补货",campaign:"广告活动明细",promotion:"促销活动明细"};
const hint:Record<string,string>={
  ads:"按商品核对广告花费、销售额和订单。目标 ACOS 可调整，建议仅用于核查。",
  profit:"按店铺和商品查看结算毛利、销售、成本与退款。日期沿用领星结算利润页。",
  promo:"显示结算期内有促销折扣的商品，销售额和毛利涵盖该商品的所有订单。",
  fba:"逐仓核对可售、实际在途和库龄。补货量按历史供货天数推算，已扣除可售和实际在途。",
  campaign:"导入领星导出的广告活动表，首行需含广告活动名称和花费。建议同时提供币种、广告销售额和订单。",
  promotion:"领星「销售」菜单有查看权限时可导出。首行需含活动名称和结束日期，支持状态、折扣及开始日期。",
};
const PAGE=20;
const unique=(values:string[])=>[...new Set(values)].sort();
function ReportTable({report,view}:{report:StoreReport;view:string}) {
  const fba=view==="fba",ads=view==="ads" || view==="campaign";
  const [query,setQuery]=useState(""),[shop,setShop]=useState(""),[page,setPage]=useState(0);
  const [target,setTarget]=useState(fba?"60":"30"),[only,setOnly]=useState(false);
  const [by,setBy]=useState(view==="promotion"?"end":fba?"restock":ads?"ads_cost":view==="promo"?"discount":"profit");
  const [asc,setAsc]=useState(!ads&&!fba);
  const base=report.rows.filter(r=>view==="promo"?!!r.discount:view==="ads"?r.ads_cost!=null||r.ads_sales!=null:true);
  const locations=unique(base.map(r=>String(r.warehouse||r.shop||"")).filter(Boolean));
  const scope=base.filter(r=>!shop||shop===(r.warehouse||r.shop));
  const curr=(r:StoreRow)=>String(r.currency||"币种未标注");
  const choices=[...new Set(scope.map(curr))];
  const [chosen,setChosen]=useState("");
  const unit=choices.includes(chosen)?chosen:choices.find(v=>v!=="币种未标注")||choices[0];
  const param=Number(target);
  const valid=!!target && param>0 && param<=(fba?365:1000);
  const all=scope.filter(r=>(fba||curr(r)===unit) && ["shop","msku","asin","site","warehouse","fnsku","campaign","promotion","state"].some(
    k=>String(r[k]||"").toLowerCase().includes(query.trim().toLowerCase())
  )).map((r):StoreRow=>ads?{...r,suggestion:valid?advice(r,param):undefined}:fba&&valid?inventory(r,param):r);
  const needs=(r:StoreRow)=>ads?!!r.suggestion:fba?Number(r.restock)>0:Number(r.profit)<0;
  const rows=all.filter(r=>!only||needs(r));
  rows.sort((a,b)=>{
    const x=a[by],y=b[by];
    if(x==null||y==null)return Number(x==null)-Number(y==null);
    return (asc?1:-1)*(typeof x==="number"&&typeof y==="number"?x-y:String(x).localeCompare(String(y)));
  });
  const cols=fields[view].filter(k=>all.some(r=>r[k]!=null));
  if(only && ads && cols.includes("suggestion"))cols.unshift(...cols.splice(cols.indexOf("suggestion"),1));
  const metrics=totals(rows,view);
  const pages=Math.ceil(rows.length/PAGE);
  const current=Math.max(0,Math.min(page,pages-1));
  const unknown=!fba && unit==="币种未标注" && rows.length>1;
  return <>
    <small className="srep-time">{report.period?.join(" 至 ")} {report.origin==="import"?"导入于":"读取于"} {new Date(report.fetched*1000).toLocaleString("zh-CN")}
      {report.stale && " · 已超过 24 小时"} · {report.origin!=="import" && report.pages+" 页 · "}{report.rows.length} 行{!!report.skipped && " · 跳过 "+report.skipped+" 行"}</small>
    {!base.length ? <p className="stp-empty">{view==="promo"?"本期没有可核对的非零折扣。":"当前报表没有可核对的广告列，请在领星显示广告费和广告销售额。"}</p>:<>
      <div className="srep-filters">
        {!!locations.length && <FieldSelect title={fba?"选择仓库":"选择店铺"} value={shop} onChange={v=>{setShop(v);setPage(0);}}
          options={[{value:"",label:fba?"全部仓库":"全部店铺"},...locations.map(value=>({value,label:value}))]}/>}
        {!fba && !!unit && <FieldSelect title="币种" value={unit} onChange={v=>{setChosen(v);setPage(0);}} options={choices.map(value=>({value,label:value}))}/>}
        <input aria-label="筛选报表" placeholder={report.origin==="import"?"活动名称或状态":"搜索 ASIN、MSKU"} value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/>
      </div>
      <div className="srep-ops">
        {!fba && choices.length>1 && <small>按币种分别统计 · 当前 {unit}</small>}
        {(fba||ads) && <label>{fba?"目标库存":"目标 ACOS"} <input aria-label={fba?"目标天数":"目标 ACOS"} type="number" min="1" max={fba?365:1000} value={target}
          onChange={e=>{setTarget(e.target.value);setPage(0);}}/> {fba?"天":"%"}</label>}
        {(fba||ads||view==="profit") && <button className="dsx-btn sm" aria-pressed={only} onClick={()=>{setOnly(!only);setPage(0);}}>
          {ads?"优化建议":fba?"建议补货":"仅看亏损"} · {all.filter(needs).length}</button>}
        {!valid && <small>请输入有效的目标值</small>}
      </div>
      {unknown?<p>报表缺少币种，仅显示逐行金额。请在导出时包括币种。</p>:
        <div className="srep-metrics">{Object.entries(metrics).map(([key,value])=><div key={key}>
          <small>{labels[key]||key}</small><strong data-loss={Number(value)<0}>{display(key,value)}</strong></div>)}</div>}
      {!!rows.length ? <div className="wref-scroll srep-scroll" tabIndex={0} role="region" aria-label={title[view]}>
        <table><thead><tr><th>{report.origin==="import"?"活动":"商品"} · {fba?"仓库":"店铺"}</th>{cols.map(k=>
          <th key={k} aria-sort={k!==by?"none":asc?"ascending":"descending"}>
            <button onClick={()=>{setAsc(k===by?!asc:true);setBy(k);setPage(0);}}>{labels[k]}{by===k&&(asc?<ArrowUp size={12}/>:<ArrowDown size={12}/>)}</button>
          </th>)}</tr></thead>
          <tbody>{rows.slice(current*PAGE,(current+1)*PAGE).map((r,i)=><tr key={i}>
            <td><strong>{r.promotion||r.campaign||r.msku||r.asin}</strong>
              <span>{[r.msku&&r.asin,r.warehouse||r.shop,r.site].filter(Boolean).join(" · ")}</span></td>
            {cols.map(k=><td key={k} className={k==="suggestion"?"srep-advice":""} data-label={labels[k]} data-loss={k==="profit" && Number(r[k])<0}>{display(k,r[k])}</td>)}
          </tr>)}</tbody>
        </table>
      </div>:<p className="stp-empty">当前筛选下没有记录</p>}
      <div className="srep-ops"><small>共 {rows.length} 行 · 缺失值显示为 —，缺列时不合计</small>
        {pages>1 && <><button className="dsx-btn sm" disabled={!current} onClick={()=>setPage(current-1)}>上一页</button>
          <span>{current+1} / {pages}</span><button className="dsx-btn sm" disabled={current+1>=pages} onClick={()=>setPage(current+1)}>下一页</button></>}</div>
    </>}
  </>;
}

function Report({view,kind,revision,builtin}:{view:string;kind:StoreReportKind;revision:string;builtin?:boolean}) {
  const [data,setData]=useState<StoreReport>();
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const seq=useRef(0);
  const reload=useCallback(async ()=>{
    const n=++seq.current;
    try {
      const result=await shopReport(kind,revision);
      if(seq.current===n){setData(result);setError("");}
    }catch(e){if(seq.current===n){setData(undefined);setError(errText(e,"读取报表失败"));}}
  },[kind,revision]);
  useEffect(()=>{void reload();return ()=>{seq.current++;};},[reload]);
  async function upload(file:File) {
    if(busy||kind==="settlement"||kind==="fba")return;
    seq.current++;setBusy(true);setError("");
    try {await importReport(kind,revision,file);await reload();}
    catch(e){setError(errText(e,"导入失败，已保留原报表"));}
    finally {setBusy(false);}
  }
  return <section className="stp-panel stp-tools srep" data-kind={kind}>
    <div className="stp-row">
      <div><h2>{title[view]}</h2><p>{hint[view]}</p></div>
      {(kind==="campaign"||kind==="promotion") && <label className="dsx-btn srep-file"><FileUp size={15}/>
        {busy?"正在导入…":"导入活动明细"}<input type="file" disabled={busy} accept=".xlsx,.csv" onChange={e=>{
          const f=e.target.files?.[0];e.target.value="";if(f)void upload(f);
        }}/></label>}
    </div>
    {kind==="settlement"||kind==="fba"?builtin?
      <WarehouseRefresh scope={kind} reload={reload}/>:<p>请在本机数据仓直接登录领星，已配对电脑仍可查单品。</p>:
      <small>CSV 或 XLSX · 最多 8 MB · 仅替换本账号上一次导入的同类明细</small>}
    {error && <div className="stp-error" role="alert">{error} <button className="dsx-btn sm" onClick={reload}>重读本机记录</button></div>}
    {!data && !error && <p role="status">正在读取本机报表…</p>}
    {data?.fetched?<ReportTable report={data} view={view} key={data.fetched}/>:data && builtin && (kind==="settlement"||kind==="fba")?
      <p>点击「刷新报表」读取领星网页。{kind==="settlement"?"广告、利润、促销共用这次读取。":"翻页期间可以切换页面，完成后自动保存。"}</p>:null}
  </section>;
}

export default function StoreReports({tab,account}:{tab:string;account:ShopProducts["account"]}) {
  const props={revision:account.rev,builtin:account.builtin};
  return <>
    <Report {...props} view={tab} kind={tab==="fba"?"fba":"settlement"}/>
    {tab==="ads" && <Report {...props} view="campaign" kind="campaign"/>}
    {tab==="promo" && <Report {...props} view="promotion" kind="promotion"/>}
  </>;
}

type Ticket={id:string;status:string;updated_at:string;intent?:{op_label?:string;campaign_id?:string;keyword_text?:string;reason?:string}};
export function StoreTickets({focus}:{focus:string}) {
  const [tickets,setTickets]=useState<Ticket[]>([]);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false),[query,setQuery]=useState("");
  async function read(){
    setError("");setBusy(true);
    try{setTickets(await listTickets<Ticket>());}
    catch(e){setError(errText(e,"读取本机工单失败"));}
    finally{setBusy(false);}
  }
  useEffect(()=>{void read();},[]);
  const items=tickets.filter(t=>[t.id,t.intent?.op_label,t.intent?.campaign_id,t.intent?.keyword_text,TICKET_STATUS_ZH[t.status]]
    .join(" ").toLowerCase().includes(query.trim().toLowerCase())).sort((a,b)=>Number(b.id===focus)-Number(a.id===focus));
  return <div className="stp-page"><section className="stp-panel stp-tools srep">
    <div className="stp-row"><div><h2>本机工单</h2><p>查看工作台最近 50 张工单。审批与执行沿用原工单的授权设置。</p></div>
      <button type="button" className="dsx-btn" disabled={busy} onClick={read}><RefreshCw size={15}/>刷新工单</button>
    </div>
    <input placeholder="按工单号、状态或广告活动查找" aria-label="筛选工单" value={query} onChange={e=>setQuery(e.target.value)}/>
    {error && <div className="stp-error" role="alert">{error}</div>}
    {!items.length && !error && <p className="stp-empty">{busy?"正在读取…":query?"没有匹配的工单":"本机暂无工单"}</p>}
    {items.map(t=><details key={t.id} open={t.id===focus}><summary><TicketStatus s={t.status}/> {t.intent?.op_label||t.id} · {fmtTs(t.updated_at)}</summary>
      <p>{[t.id,t.intent?.campaign_id&&"广告活动 "+t.intent.campaign_id,t.intent?.keyword_text,t.intent?.reason].filter(Boolean).join(" · ")}</p>
      <Link to={"/store?source=api&tab=tickets&focus="+encodeURIComponent(t.id)}>打开原工单</Link>
    </details>)}
  </section></div>;
}
