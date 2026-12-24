import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ArrowUpRight, ChevronRight, FileText } from "lucide-react";
import type { Definition, SpecReport } from "../../api/digital";
import { insightJob, insightError } from "../../api/insight";
import { COUNTRY_NAME, currencyOf } from "../../lib/marketplaces";

type Props = {
  reports: SpecReport[]; selected: string; choose: (id:string)=>void;
  fresh: (name:string,site:string)=>void; ready: boolean; busy: boolean; start: ()=>void;
};
type Preview = SpecReport & { definition?: Definition; reason?: string };

function when(at:string) {
  const date=new Date(at);
  return Number.isNaN(+date) ? "" : date.toLocaleString("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",hour12:false});
}

// 列表只有标题。真正选中后才读原件，不能把「任务完成」当成一定有可用的规格。
async function preview(id:string):Promise<Preview> {
  if(!/^[a-f0-9]{12}$/.test(id)) throw new Error("报告链接无效");
  const job=await insightJob(id);
  const {site,query}=job.params;
  if(job.id!==id || job.kind!=="deep_spec" || job.status!=="done" || typeof site!=="string" || typeof query!=="string")
    throw new Error("找不到这份已完成的产品定义报告");
  const result=job.result as {definition?:Definition;listing_handoff?:{asin?:string;marketplace?:string}}|null;
  const info={id,site,query,title:job.title,at:job.created_at};
  const ref=result?.listing_handoff;
  if(!result?.definition?.specs?.length || ref?.marketplace!==site || !/^[A-Z0-9]{10}$/.test(ref?.asin || ""))
    return {...info,reason:"缺少可用规格或同站点的参考商品，无法直接上新。"};
  return {...info,definition:result.definition};
}

export default function LaunchReports({reports,selected,choose,fresh,ready,busy,start}:Props) {
  const [filter,setFilter]=useState("");
  const [data,setData]=useState<Preview>();
  const [error,setError]=useState("");
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    setError(""); setData(undefined);
    if(!selected)return;
    let live=true;
    void preview(selected).then(d=>{if(live)setData(d);})
      .catch(e=>{if(live)setError(insightError(e,"报告暂时无法打开"));});
    return ()=>{live=false;};
  },[selected,attempt]);
  const matches=reports.filter(r=>[r.query,r.site,COUNTRY_NAME[r.site],r.title].join(" ").toLowerCase().includes(filter.trim().toLowerCase()));
  const current=data?.id===selected ? data : undefined;
  const d=current?.definition;
  return <>
    <div className="bw-up-report-head">
      <b>产品定义报告</b>
      {selected && !!reports.length && <button type="button" className="bw-up-link" onClick={()=>choose("")}>换一份</button>}
    </div>
    <p className="cmx-sub bw-up-origin">来自「分析工具 → 专项分析 → 产品定义」或之前的新品工作单。</p>
    {!selected ? <>
      {reports.length>4 && <input value={filter} aria-label="筛选报告" placeholder="搜索品类、ASIN 或站点"
        onChange={e=>setFilter(e.target.value)}/>}
      <div className="bw-up-list" aria-label="选择产品定义报告">
        {matches.map(r=><button type="button" className="bw-staff-report" key={r.id} value={r.id} onClick={()=>choose(r.id)}>
          <FileText size={18}/><span><b>{r.query}</b><small>{COUNTRY_NAME[r.site] || r.site}站 · {when(r.at)}</small></span>
          <ChevronRight size={16}/>
        </button>)}
        {!matches.length && <p>没有匹配的报告。<button type="button" className="bw-up-link" onClick={()=>setFilter("")}>清除筛选</button></p>}
      </div>
      <small>选一份先看建议。复用报告不会再次扣点。</small>
    </> : error ? <div role="alert" className="bw-up-missing">
      <p className="cmx-warn">没有载入指定的报告。{error}</p>
      <button type="button" className="bw-up-link" onClick={()=>retry(n=>n+1)}>重新读取</button>
      <button type="button" className="bw-up-link" onClick={()=>fresh("","US")}>从商品开始</button>
    </div> : !current ? <p role="status">正在核对报告中的商品和规格…</p> :
    <>
      <div className="bw-up-preview">
        <div className="bw-up-report-head">
          <div><h3>{current.query}</h3><small>{COUNTRY_NAME[current.site] || current.site}站 · {when(current.at)}<span className="bw-up-number"> · 编号 {current.id}</span></small></div>
          <Link className="bw-up-link" to={"/tools?specReport="+current.id} target="_blank" rel="noopener">查看完整报告<ArrowUpRight size={14}/></Link>
        </div>
        {current.reason ? <div><p role="alert" className="cmx-warn">{current.reason}</p>
          <button className="bw-up-link" type="button" onClick={()=>fresh(current.query,current.site)}>用这个品类重新分析</button></div>
        : d && <>
          {d.positioning && <p>{d.positioning}</p>}
          <div className="bw-up-specs">
            {!!d.price?.target && <span>建议售价 <b>{currencyOf(current.site)} {d.price.target}</b></span>}
            {d.specs.slice(0,3).map((item,i)=><span key={i}>{item.name} <b>{item.value}{item.unit}</b></span>)}
            {d.specs.length>3 && <small>共 {d.specs.length} 项规格</small>}
          </div>
        </>}
      </div>
      {d && <div className="bw-up-next">
        <small>本次不扣点。下一步由你修改、确认规格。</small>
        <button type="button" className="dsx-btn primary bw-staff-create" disabled={busy || !ready} onClick={start}>
          {busy?"正在创建…":"用这份报告创建工作单"}<ArrowRight size={16}/>
        </button>
      </div>}
    </>}
  </>;
}
