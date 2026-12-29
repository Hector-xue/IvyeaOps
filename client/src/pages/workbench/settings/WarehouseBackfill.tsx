import {useEffect, useState} from "react";
import {api} from "../../../api/client";
import {useConfirm} from "../../../components/ConfirmDialog";
import {errText} from "../../../lib/errText";

type Source = "web" | "api";
type Job = {
  id:string; start:string; end:string; kinds:string[]; currency:string; status:string; total:number;
  done:number; failed:number; skipped:number; rows:number; note:string; retry_at?:number;
};
type Interval = {kind:string; sid:number; start:string; attempts:number; status:string; rows:number; note:string; evidence:string};
type Snapshot = {
  revision:string; ready:boolean; currency:string; kinds:string[]; stores:{sid:number;name:string;country:string}[];
  jobs:Job[]; intervals?:Interval[]; more?:boolean;
  coverage?:{kind:string;requested:number;verified:number;failed:number}[];
};

const labels:Record<string,string> = {
  performance:"产品表现日表", listing:"Listing 当前页（最多 100 行）", settlement:"结算快照", fba:"库存快照",
  promotion_calendar:"促销日历", campaign:"广告活动", keywords:"关键词投放", products:"广告商品",
  queries:"搜索词明细", terms:"用户搜索词", targets:"商品投放", sp_campaign_report:"SP 活动日报",
  sp_keyword_report:"SP 关键词日报", sp_target_report:"SP 定向日报", sp_search_term_report:"SP 搜索词日报",
  asin_profit:"ASIN 利润日报",
};
const phases:Record<string,string> = {
  queued:"排队中", running:"读取中", done:"已入仓", paused:"已暂停", partial:"部分完成", cancelled:"已取消",
  failed:"失败", skipped:"复用", pending:"待采集", login:"待核对授权",
};
const path = "/data-sources/backfill";
function label(k:string) {
  const [key,days]=k.split("_");
  return labels[k] || (labels[key] && days ? labels[key]+" · "+days.slice(0,-1)+" 天" : k);
}
function flip<T>(items:T[], item:T) {
  return items.includes(item)?items.filter(x=>x!==item):[...items,item];
}

function Intervals({data}:{data:Snapshot}) {
  if (!data.intervals) return null;
  return <div className="cmx-results">
    {data.coverage?.map(item=><small key={item.kind}>
      {label(item.kind)} · {data.stores.length?"店铺日":"账号日"}覆盖 {item.verified} / {item.requested}
      （{(100*item.verified/item.requested).toFixed(2)}%） · 待核 {item.requested-item.verified} · 其中失败 {item.failed}
    </small>)}
    {data.intervals.map(item=>{
      const ev=item.evidence?JSON.parse(item.evidence):{};
      const period=item.start || ev.period?.join(" 至 ") || "读取时快照";
      return <div className="cmx-row" key={[item.kind,item.sid,item.start].join("-")}>
        <small>{label(item.kind)} {item.sid?"店铺 "+item.sid:""} · {period}</small>
        <b>{ev.quality==="partial"?"部分入仓":phases[item.status]}</b>
        <small>{item.status==="done"?item.rows+" 行":"已尝试 "+item.attempts+" 次"} {item.note}
          {ev.quality==="partial"?" · 覆盖或字段不全，仅供核对":""}</small>
      </div>;
    })}
  </div>;
}

function Jobs({source}:{source:Source}) {
  const confirm=useConfirm();
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [overlap,setOverlap]=useState("14");
  const [kinds,setKinds]=useState(["performance"]);
  const [sids,setSids]=useState<number[]>([]);
  const [data,setData]=useState<Snapshot>();
  const [id,setId]=useState("");
  const [offset,setOffset]=useState(0);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [pending,setPending]=useState(false);
  const [attempt,reload]=useState(0);
  const web=source==="web";
  useEffect(()=>{
    if(pending)return;
    let live=true, timer:number|undefined;
    async function load(){
      try{
        const {data:value}=await api.get<Snapshot>(path,{params:{source,id,offset}});
        if(!live)return;
        setData(value);
        setError("");
        if(value.jobs.some(j=>["running","queued"].includes(j.status)))timer=window.setTimeout(load,6000);
      }catch(e){
        if(!live)return;
        setData(undefined);
        setError(errText(e,"无法读取历史任务，请核对授权。"));
      }
    }
    void load();
    return ()=>{live=false;window.clearTimeout(timer);};
  },[source,id,offset,attempt,pending]);
  function show(job:string, page=0) {
    setData(undefined);setId(job);setOffset(page);setNotice("");
  }
  async function send(action:string,target=""){
    if (!data||pending||(web&&!data.ready))return;
    if (action==="start" && !await confirm({
      title:"开始只读回补？",confirmText:"开始回补",
      message:(web?"网页全部可访问店铺":"OpenAPI 所选 "+sids.length+" 家店铺")+"，"+kinds.map(label).join("、")+
        "。日表按 "+start+" 至 "+end+" 读取，快照仅保存实际窗口。请先确认磁盘空间和接口额度。"
    }))return;
    setPending(true);setNotice("");
    try{
      await api.post(path,{source,revision:data.revision,id:target,action,
        ...(action==="start"?{start,end,kinds,sids,overlap:Number(overlap)}:{})});
      if(action==="start") show("");
    }catch(e){setNotice(errText(e,"操作未完成，请刷新进度确认。"));}
    finally{setPending(false);}
  }
  const active=data?.jobs.some(j=>["running","queued"].includes(j.status));
  const canStart=!!(data?.ready&&kinds.length&&start&&end&&start<=end&&overlap&&
    Number.isInteger(Number(overlap))&&Number(overlap)>=0&&Number(overlap)<=90&&(web||sids.length));
  return <>
    <div className="cmx-row">
      {id&&<button type="button" className="gw-text" onClick={()=>show("")}>返回任务</button>}
      <button type="button" className="gw-text" disabled={pending} onClick={()=>reload(n=>n+1)}>刷新进度</button>
      {data&&<small>产品表现采集币种 {data.currency} · 仅回补已结束的业务日</small>}
    </div>
    {(error||notice)&&<p className="cmx-error" role="alert">{error||notice}</p>}
    {data&&!data.ready&&<p className="gw-hint">{web?"网页取数已暂停，仅显示可核对的本机任务记录。":"请配置领星 OpenAPI 并在经营分析同步店铺。"}</p>}
    {data&&!id&&data.ready&&!offset&&<fieldset disabled={pending||active}>
      <div className="cmx-grid">
        <label>开始日期<input type="date" value={start} max={end||undefined} onChange={e=>setStart(e.target.value)}/></label>
        <label>结束日期<input type="date" value={end} min={start||undefined} onChange={e=>setEnd(e.target.value)}/></label>
      </div>
      <label className="cmx-row">最近重取天数（0 至 90）<input type="number" value={overlap} min={0} max={90} onChange={e=>setOverlap(e.target.value)}/></label>
      <small>所选期间与最近天数重叠时，会重取可能修订的日表。其余日期只补缺口。最多选 366 天。</small>
      {web?<p>网页导出覆盖全部可访问店铺。只有产品表现支持选定日期，其他报表以读取时快照或实际窗口为准。</p>:
        <div>
          <button className="gw-text" type="button" onClick={()=>setSids(sids.length===data.stores.length?[]:data.stores.map(s=>s.sid))}>
            {sids.length===data.stores.length?"取消全选":"全选店铺"}</button>
          <div className="cmx-row">{data.stores.map(s=><label className="cmx-checkbox" key={s.sid}>
            <input type="checkbox" checked={sids.includes(s.sid)} onChange={()=>setSids(flip(sids,s.sid))}/>{s.name} · {s.country} · {s.sid}
          </label>)}</div>
        </div>}
      <div className="cmx-row">{data.kinds.filter(k=>!k.endsWith("d")).map(k=>
        <label key={k} className="cmx-checkbox"><input type="checkbox" checked={kinds.includes(k)}
          onChange={()=>setKinds(flip(kinds,k))}/>{label(k)}</label>)}</div>
      {web&&<details><summary>广告滚动窗口</summary><div className="cmx-grid">{data.kinds.filter(k=>k.endsWith("d")).map(k=>
        <label key={k} className="cmx-checkbox"><input type="checkbox" checked={kinds.includes(k)}
          onChange={()=>setKinds(flip(kinds,k))}/>{label(k)}</label>)}</div></details>}
      <div className="cmx-row">
        <button type="button" className="dsx-btn primary" disabled={!canStart} onClick={()=>void send("start")}>新建只读回补</button>
        <small>暂停或取消后不再发起新批次，已发出的请求可能完成。已入仓数据保留。</small>
      </div>
    </fieldset>}
    {data?.jobs.map(j=>{
      const running=["queued","running"].includes(j.status);
      return <div className="gw-record" key={j.id}>
        <div>
          <b>{phases[j.status]} · {web&&!j.kinds.includes("performance")?"读取时快照":j.start+" 至 "+j.end}</b>
          <p className="cmx-sub">{j.kinds.map(label).join("、")}</p>
          <p role="status">已核对 {j.done+j.skipped} / {j.total} 批 · 复用 {j.skipped} · 失败 {j.failed} · 新读 {j.rows} 行</p>
          {j.note&&<small>{j.note} {running&&j.retry_at&&j.retry_at*1000>Date.now()?" · "+new Date(j.retry_at*1000).toLocaleTimeString()+" 后重试":""}</small>}
        </div>
        <div className="cmx-row">
          {!id&&<button className="gw-text" type="button" disabled={pending} onClick={()=>show(j.id)}>查看批次</button>}
          {(!web||data.ready)&&!["done","cancelled"].includes(j.status)&&<>
            <button type="button" className="dsx-btn sm" disabled={pending||(!running&&!data.ready)}
              onClick={()=>void send(running?"pause":"resume",j.id)}>{running?"暂停":"继续"}</button>
            <button type="button" className="dsx-btn sm" disabled={pending} onClick={()=>void send("cancel",j.id)}>取消任务</button>
          </>}
        </div>
      </div>;
    })}
    {data&&<Intervals data={data}/>}
    {data&&<div className="cmx-row">
      {offset>0&&<button type="button" className="gw-text" onClick={()=>show(id,offset-(id?50:10))}>上一页</button>}
      {(id?data.more:data.jobs.length===10)&&<button type="button" className="gw-text" onClick={()=>show(id,offset+(id?50:10))}>下一页</button>}
    </div>}
  </>;
}

export default function WarehouseBackfill() {
  const [source,setSource]=useState<Source>("web");
  return <section className="cmx-box gw-backfill">
    <div className="cmx-row cmx-nav">
      <h3>领星历史回补</h3>
      {(["web","api"] as const).map(key=><button type="button" key={key} className="dsx-btn sm"
        aria-pressed={source===key} onClick={()=>setSource(key)}>{key==="web"?"会员网页":"OpenAPI"}</button>)}
    </div>
    <Jobs key={source} source={source}/>
  </section>;
}
