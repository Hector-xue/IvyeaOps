import {useEffect, useState} from "react";
import {pairedBatch, pairedPlan, type MemberSource, type MemberState, type PairedPlan} from "../../../api/dataSources";
import {errText} from "../../../lib/errText";
import FieldSelect from "../../../components/ds/FieldSelect";

const names:Record<string,string> = {
  asin:"单品", keyword:"关键词", reverse:"关键词反查", mining:"关键词挖掘", rivals:"精准竞品", category:"类目榜",
};
export function scopeName(scope:string){
  const [,kind,site]=scope.split(":");
  return site+" · "+(names[kind]||kind);
}

const statuses = {idle:"待提交", queued:"排队中", running:"读取中", done:"已完成",
  partial:"部分完成", failed:"未完成", stopped:"已停止"};

function BatchForm({scope,revision,online}:{scope:string;revision:string;online:boolean}){
  const [,kind,site]=scope.split(":");
  const table=kind!=="asin"&&kind!=="keyword";
  const [input,setInput]=useState("");
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [plan,setPlan]=useState<PairedPlan>();
  const [attempt,reload]=useState(0);
  const active=plan?.status==="running"||plan?.status==="queued";
  const items=input.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  const valid=items.length>=1 && items.length<=(table?1:10) && items.every(s=>
    kind==="category"?/^[1-9]\d{0,14}(:[1-9]\d{0,14}){0,14}$/.test(s):
    kind==="asin"||kind==="reverse"?/^[a-z0-9]{10}$/i.test(s):s.length<=120);
  useEffect(()=>{
    if(pending)return;
    let live=true, timer:number|undefined;
    async function refresh(){
      try{
        const value=await pairedPlan(kind,site);
        if(!live)return;
        if(value.rev!==revision)throw new Error("授权已变更，请刷新页面");
        setPlan(value);setError("");
        if(["queued","running"].includes(value.status))timer=window.setTimeout(refresh,3000);
      }catch(e){
        if(live)setError(errText(e,"无法确认进度，请刷新。"));
      }
    }
    void refresh();
    return ()=>{live=false;window.clearTimeout(timer);};
  },[attempt,kind,site,pending,revision]);

  async function submit(stop:boolean){
    setPending(true);setError("");setNotice("");
    try{setPlan(await pairedBatch(kind,site,revision,stop?undefined:items));}
    catch(e){setNotice(errText(e,"提交失败，请核对授权与电脑状态。"));}
    finally{setPending(false);}
  }
  async function download(){
    try{
      setNotice("");
      const q=items[0]||plan?.job_query;
      const query=kind==="reverse"?q?.toUpperCase():q;
      const {snapshot,rev}=await pairedPlan(kind,site,query);
      if(!snapshot || rev!==revision || snapshot.query!==query || snapshot.site!==site || snapshot.kind!==kind)
        throw new Error("请核对授权、站点和查询条件");
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([JSON.stringify(snapshot)],{type:"application/json"}));
      link.download=["sellersprite",site,kind,snapshot.fetched].join("-")+".json";
      link.click();window.setTimeout(()=>URL.revokeObjectURL(link.href),5000);
    }catch(e){setNotice(errText(e,"未找到此条件的已保存结果。"));}
  }
  const object=kind==="category"?"类目路径，如 11:22":kind==="asin"||kind==="reverse"?"ASIN":"关键词";
  return <div className="gw-batch-form">
    <label>{object}<textarea rows={table?1:3} value={input} disabled={active||pending} autoComplete="off"
      onChange={e=>setInput(e.target.value)} placeholder={table?"一次仅查一张表":"每行一项，最多 10 项"}/></label>
    <small>{table?"仅在配对电脑登录并确认。每次重新读取并核对覆盖范围，父体销量不可按子体累加。":
      "复用有效记录，缺项逐条查。已保存结果可到查询页查看。"}停止后仍保留入仓数据，已发出的请求无法撤回。</small>
    {plan && <p role="status">{statuses[plan.status]} {plan.job_query} {plan.total?String(plan.done??0)+" / "+plan.total:""}　{plan.detail}</p>}
    {!online && <p className="cmx-warn">电脑离线或锁屏，请在电脑启动对应节点后刷新页面。</p>}
    <div className="cmx-row">
      {active?<button type="button" className="dsx-btn" disabled={pending} onClick={()=>void submit(true)}>停止批次</button>:
        <button type="button" className="dsx-btn primary" disabled={!online||pending||!plan||!valid} onClick={()=>void submit(false)}>提交只读批次</button>}
      {table && !active && (valid || (!items.length&&plan?.job_query)) &&
        <button type="button" className="dsx-btn" onClick={()=>void download()}>下载已存 JSON</button>}
      <button type="button" className="gw-text" disabled={pending} onClick={()=>reload(n=>n+1)}>刷新进度</button>
    </div>
    {(error||notice) && <p className="cmx-error" role="alert">{error||notice}</p>}
  </div>;
}

export default function WarehouseBatch({row,nodes}:{row:MemberSource;nodes:MemberState["nodes"]}){
  const [selection,select]=useState("");
  const node=nodes.find(n=>n.id===row.node);
  const scopes=[...new Set(node?.member_scopes?.filter(s=>s.startsWith("sellersprite:")&&names[s.split(":")[1]]))];
  const active=scopes.includes(selection)?selection:scopes[0];
  if(!row.rev||!node||!active)return null;
  return <details className="gw-batch">
    <summary>配对电脑批量查询</summary>
    <label>{node.name}<FieldSelect title="已授权项目和站点" options={scopes.map(value=>({value,label:scopeName(value)}))}
      value={active} onChange={select}/></label>
    <BatchForm key={active+row.rev} scope={active} revision={row.rev} online={node.online&&!node.locked}/>
  </details>;
}
