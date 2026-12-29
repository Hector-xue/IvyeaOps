import {useEffect,useRef,useState} from "react";
import {Link} from "react-router-dom";
import {FileSpreadsheet,Upload,Download} from "lucide-react";
import {useConfirm} from "../../../components/ConfirmDialog";
import {errText} from "../../../lib/errText";
import {historyLabel} from "../../../api/dataSources";
import {listReports,originalReport,processReport,uploadReport,
  type WarehouseReport as Entry,type ReportList,type ReportFields} from "../../../api/warehouseReports";
import "./warehouse-reports.css";

const names:Record<string,string>={
  performance:"产品表现",settlement:"结算利润",fba:"FBA 库存",promotion_calendar:"促销日历",promotion:"促销明细",
  campaign:"广告活动",keywords:"关键词投放",products:"广告商品",queries:"搜索词明细",targets:"商品投放",terms:"用户搜索词",
};
const phases:Record<string,string>={
  pending:"待处理",generating:"生成中",downloaded:"已下载",ready:"待确认",failed:"失败",imported:"已入库",paused:"已暂停",
};
const sources={upload:"手动上传",center:"下载中心",export:"领星导出"};
const label=(k:string)=>kinds[k]||k||"待识别";
const initial={kind:"",start:"",end:"",currency:""};
const filters={q:"",kind:"",status:"",start:"",end:""};
const limit=15;
const size=(b:number)=>b>=1048576?(b/1048576).toFixed(2)+" MiB":b>=1024?(b/1024).toFixed(1)+" KiB":b+" B";
const period=(r:ReportFields)=>[r.start,r.end!==r.start?r.end:""].filter(Boolean).join(" 至 ")||"日期待核实";
const kinds={...names};
for(const id of ["campaign","keywords","products","queries","targets","terms"]){
  for(const d of [1,7,14,30])kinds[id+"_"+d+"d"]=names[id]+" · "+d+" 天";
}
function options(dict:Record<string,string>){
  return Object.entries(dict).map(([k,v])=><option key={k} value={k}>{v}</option>);
}
function Metadata({value,onChange}:{value:ReportFields;onChange:(v:ReportFields)=>void}){
  return <div className="wr-fields">
    <label>报表类型<select value={value.kind} onChange={e=>onChange({...value,kind:e.target.value})}>
      <option value="">自动识别</option>{options(kinds)}</select></label>
    <label>原报表币种<input placeholder="如 USD" maxLength={3} pattern="[A-Z]{3}" value={value.currency}
      onChange={e=>onChange({...value,currency:e.target.value.toUpperCase()})}/></label>
    <label>开始日期<input type="date" value={value.start} max={value.end||undefined} onChange={e=>onChange({...value,start:e.target.value})}/></label>
    <label>结束日期<input type="date" value={value.end} min={value.start||undefined} onChange={e=>onChange({...value,end:e.target.value})}/></label>
  </div>;
}

export default function WarehouseReports({version,onBusy}:{version:number;onBusy:(busy:boolean)=>void}){
  const confirm=useConfirm();
  const [list,setList]=useState<ReportList>();
  const [edit,setEdit]=useState(filters);
  const [query,setQuery]=useState({...filters,offset:0});
  const [tick,setTick]=useState(0);
  const [waiting,wait]=useState(true);
  const [error,fail]=useState("");
  const [notice,tell]=useState("");
  const [active,work]=useState("");
  const [details,display]=useState<Entry>();
  const [fields,change]=useState<ReportFields>(initial);
  const [file,choose]=useState<File>();
  const [open,expand]=useState(false);
  const [retry,setRetry]=useState<Entry>();
  const [locked,lock]=useState(false);
  const revision=useRef("");
  const panel=useRef<HTMLDivElement>(null);
  const busy=!!active;
  const allowed=useRef(false);
  const reason=list?.grant_state;
  const offline=!list?.enabled||reason!=="active";
  const originals=reason==="expired"||!offline;
  function clear(){
    change(initial);choose(undefined);setRetry(undefined);expand(false);display(undefined);tell("");
  }
  useEffect(()=>{
    const controller=new AbortController();
    let timer:number|undefined;
    const reload=async()=>{
      try{
        const next=await listReports({...query,limit},controller.signal);
        if(controller.signal.aborted)return;
        if(revision.current && revision.current!==next.revision){
          clear();setEdit(filters);setQuery({...filters,offset:0});
          tell("账号授权已变化，请重新选择报表。");
        }
        revision.current=next.revision;
        allowed.current=next.enabled && next.grant_state==="active";
        if(!allowed.current)clear();
        if(query.offset && query.offset>=next.total)setQuery({...query,offset:0});
        setList(next);lock(false);fail("");
        if(allowed.current && next.items.some(r=>["pending","generating","downloaded"].includes(r.status))){
          timer=window.setTimeout(reload,10000);
        }
      }catch(e){
        if(controller.signal.aborted)return;
        const denied=(e as {response?:{status:number}}).response?.status===403;
        allowed.current=false;setList(undefined);lock(denied);clear();
        fail(errText(e,"无法读取报表记录，请刷新重试。"));
      }finally{if(!controller.signal.aborted)wait(false);}
    };
    if(!active){wait(true);void reload();}
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[query,version,tick,active]);
  useEffect(()=>{
    function focus(){if(!document.hidden)setTick(v=>v+1);}
    window.addEventListener("focus",focus);
    return ()=>window.removeEventListener("focus",focus);
  },[]);
  function reveal(){
    requestAnimationFrame(()=>panel.current?.scrollIntoView({block:"start"}));
  }
  function start(entry?:Entry){
    clear();setRetry(entry);expand(true);
    if(entry)change({kind:entry.kind||"",start:entry.start||"",end:entry.end||"",currency:entry.currency||""});
    reveal();
  }
  async function run(action:"upload"|"inspect"|"retry"|"commit"|"file",entry?:Entry){
    if(busy||waiting||!list?.revision)return;
    if(action==="file"?(!originals||entry?.can_download===false):offline)return;
    const rev=list.revision;
    if(action==="commit" && (!entry?.preview?.proof||!await confirm({
      title:"确认导入这份报表？",message:[label(entry.preview.kind),period(entry.preview),entry.preview.currency,
        entry.preview.rows+" 行","重复数据将按业务口径核对。"].join(" · "),confirmText:"确认入库"})))return;
    if(action==="retry" && !await confirm({title:entry?.bytes?"重新解析原件？":"恢复原任务？",
      message:entry?.bytes?"使用已保存的文件重新核对并入库。":"仅检查已有的领星下载任务，报表就绪后继续下载和入库。",
      confirmText:entry?.bytes?"重新解析":"恢复任务"}))return;
    if(rev!==revision.current||(action!=="file"&&!allowed.current))return;
    work(action);onBusy(true);tell("");fail("");
    try{
      if(action==="file"){if(entry)await originalReport(entry);return;}
      const result=action==="upload"?await uploadReport(rev,file!,fields):
        await processReport(rev,entry!.id,action,action==="inspect"?fields:{},entry?.preview?.proof);
      clear();display(result);reveal();
    }catch(e){
      if((e as {response?:{status:number}}).response?.status===403){
        clear();setList(undefined);lock(true);
      }
      tell(errText(e,"操作结果尚未确认，请先核对记录。"));reveal();
    }finally{
      // 确认框关闭后快速返回时，React 可能合并两次 busy 更新。显式刷新以核对最终记录。
      work("");onBusy(false);setTick(n=>n+1);
    }
  }
  function actions(r:Entry){
    const manual=r.origin==="upload"||r.can_inspect;
    return <div className="cmx-row wr-actions">
      {r.status!=="imported" && (manual?
        <button type="button" className="dsx-btn sm wr-inspect" disabled={offline} onClick={()=>start(r)}>{r.status==="ready"?"核对并导入":"重新解析"}</button>:
        <button type="button" className="dsx-btn sm wr-retry" disabled={offline} onClick={()=>void run("retry",r)}>
          {r.bytes?"重新解析入库":"恢复任务"}</button>)}
      {originals && r.bytes>0 && r.can_download!==false && <button type="button" className="dsx-btn sm" onClick={()=>void run("file",r)}><Download size={14}/>原件</button>}
    </div>;
  }
  const preview=details?.preview;
  return <section className="wr-page" aria-label="领星报表管理">
    <div className="cmx-box">
      <div className="cmx-row"><FileSpreadsheet size={18}/><h3>领星报表管理</h3>
        <button className="dsx-btn sm primary cmx-refresh wr-upload" disabled={busy||waiting||offline||!list?.revision}
          onClick={()=>start()}><Upload size={15}/>上传报表</button></div>
      <div className="cmx-row cmx-sub">
        {list&&<span>当前账号原件占用 {size(list.storage_bytes)} · 相同文件只计一次</span>}
        <Link className="cmx-link" to="/warehouse?tab=connect&type=lingxing_item">领星授权</Link>
        <Link className="cmx-link" to="/bi?source=web">{offline?"经营分析":"经营分析与每日刷新"}</Link>
        <Link className="cmx-link" to="/warehouse?tab=health">数据健康</Link>
      </div>
      {locked&&<p className="cmx-error">当前权限未通过核验，已隐藏网页报表。<Link to="/bi?source=api">查看本机已有的 API 经营数据</Link></p>}
      {list&&offline&&<p className="gw-hint">{reason==="expired"||reason==="review"?historyLabel(reason):"下载中心已暂停"}。上传、解析和任务恢复已暂停。{reason==="review"&&"仅列出已核实入库的记录，不提供原件下载。"}</p>}
      {error&&<p className="cmx-error" role="alert">{error} <button className="gw-text" onClick={()=>setTick(n=>n+1)}>重新读取</button></p>}
    </div>
    <div ref={panel} className="wr-anchor">
      {busy&&<p role="status" className="gw-hint">{active==="upload"?"正在上传并核对原件…":"正在处理报表，请稍候…"}</p>}
      {notice&&<p className="cmx-error" role="alert">{notice}</p>}
      {open&&!offline&&<form className="cmx-box" onSubmit={e=>{e.preventDefault();void run(retry?"inspect":"upload",retry);}}>
        <h3>{retry?"重新核对 · "+retry.filename:"导入领星原生报表"}</h3>
        {!retry&&<label>Excel（.xlsx）或 CSV · 单份不超过 8 MiB
          <input type="file" accept=".xlsx,.csv" required disabled={busy} onChange={e=>{
            const f=e.target.files?.[0];choose(undefined);tell("");
            if(!f)return;
            if(!/\.(xlsx|csv)$/i.test(f.name)||!f.size||f.size>8388608){
              tell("请选择非空的 XLSX 或 CSV 文件，最大 8 MiB。");e.target.value="";return;
            }
            choose(f);
          }}/></label>}
        <p className="cmx-sub">先保存原件并预览。文件中缺少的信息请对照原报表填写，确认后再入库。</p>
        <fieldset disabled={busy}><Metadata value={fields} onChange={change}/></fieldset>
        <div className="cmx-row">
          <button className="dsx-btn sm primary wr-preview" type="submit" disabled={busy||waiting||offline||(!file&&!retry)}>解析并预览</button>
          <button className="gw-text" type="button" disabled={busy} onClick={clear}>取消</button>
        </div>
      </form>}
      {details&&!offline&&<div className="cmx-box wr-result" role="status">
        <h3>{phases[details.status]||details.status} · {details.filename}</h3>
        {details.detail&&<p className={details.status==="failed"?"cmx-error":"cmx-sub"}>{details.detail}</p>}
        {details.status==="ready"&&preview&&<>
          <p>{label(preview.kind)} · {period(preview)} · {preview.currency} · {preview.rows} 行 · 重复 {preview.duplicates}</p>
          <p>店铺 · {preview.shops.join("、")||"待核实"}</p>
          {preview.warnings?.map((w,i)=><p key={i} className="gw-hint">{w}</p>)}
          <button className="dsx-btn primary wr-commit" disabled={waiting||busy||offline||!preview.proof} onClick={()=>void run("commit",details)}>确认入库</button>
        </>}
        {details.status==="imported"&&<p>入库 {details.imported} 行{details.result?" · 重复 "+details.result.duplicates:""}</p>}
        <div className="cmx-row">
          {details.status==="failed"&&(details.origin==="upload"||details.can_inspect)&&<button className="dsx-btn sm" disabled={busy} onClick={()=>start(details)}>补充信息并重试</button>}
          <button className="gw-text" onClick={clear} disabled={busy}>关闭</button>
        </div>
      </div>}
    </div>
    <section className="cmx-box">
      <h3>报表记录{list?" · "+list.total:""}</h3>
      <form onSubmit={e=>{e.preventDefault();setQuery({...edit,offset:0});}}>
        <fieldset disabled={busy} className="wr-fields wr-filter">
          <label>搜索<input type="search" maxLength={120} placeholder="店铺、文件名或任务编号" value={edit.q} onChange={e=>setEdit({...edit,q:e.target.value})}/></label>
          <label>类型<select value={edit.kind} onChange={e=>setEdit({...edit,kind:e.target.value})}><option value="">全部类型</option>{options(kinds)}</select></label>
          <label>状态<select value={edit.status} onChange={e=>setEdit({...edit,status:e.target.value})}><option value="">全部状态</option>{options(phases)}</select></label>
          <label>开始日期<input type="date" max={edit.end||undefined} value={edit.start} onChange={e=>setEdit({...edit,start:e.target.value})}/></label>
          <label>结束日期<input type="date" min={edit.start||undefined} value={edit.end} onChange={e=>setEdit({...edit,end:e.target.value})}/></label>
          <div className="cmx-row"><button type="submit" className="dsx-btn sm wr-find">筛选</button>
            <button type="button" className="gw-text" onClick={()=>{setEdit(filters);setQuery({...filters,offset:0});}}>重置</button></div>
        </fieldset>
      </form>
      {waiting&&<p className="cmx-sub" role="status">正在读取记录…</p>}
      {!waiting&&list&&!list.items.length&&<p className="gw-hint">没有符合条件的记录。可调整筛选条件{!offline&&"或上传已有报表"}。</p>}
      {!waiting&&list?.items.map(r=><article key={r.id} className="wr-record">
        <div className="cmx-row">
          <h4>{label(r.kind)}</h4>
          <span className="cmx-tag" data-status={r.status}>{phases[r.status]||r.status}</span>
          <span className="cmx-sub">{sources[r.origin]} · {period(r)} {r.currency}</span>
        </div>
        <p>{r.shops?.join("、")||"店铺待核实"}</p>
        <div className="wr-stages"><span>生成 · {r.generation}</span><span>下载 · {r.download}</span>
          <span>解析 · {r.parse}</span><b>入库 {r.imported} 行</b></div>
        {r.detail&&<p className={r.status==="failed"?"cmx-error":"cmx-sub"}>{r.detail}</p>}
        <div className="cmx-row wr-footer"><details>
          <summary>{r.filename||"任务编号 "+(r.remote_id||r.id)} {r.bytes>0&&size(r.bytes)}</summary>
          <p className="cmx-sub">任务编号 {r.remote_id||r.id} · 处理 {r.attempts} 次 · {new Date(r.updated*1000).toLocaleString("zh-CN")}</p>
          {r.sha256&&<p className="cmx-sub">SHA-256 · {r.sha256}</p>}
        </details><fieldset disabled={busy}>{actions(r)}</fieldset></div>
      </article>)}
      {list&&list.total>limit&&<div className="cmx-row">
        <button disabled={busy||waiting||!query.offset} className="dsx-btn sm" onClick={()=>setQuery({...query,offset:query.offset-limit})}>上一页</button>
        <span>{query.offset+1}–{query.offset+list.items.length} / {list.total}</span>
        <button disabled={busy||waiting||query.offset+limit>=list.total} className="dsx-btn sm" onClick={()=>setQuery({...query,offset:query.offset+limit})}>下一页</button>
      </div>}
    </section>
  </section>;
}
