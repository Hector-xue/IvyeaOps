import { Link } from "react-router-dom";
import { useCallback, useEffect, useRef, useState } from "react";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Button, Card, Notice, Pill, Skeleton } from "../../../components/ds";
import { readTasks, updateTask, type Task } from "../../../api/adAdvice";
import { errText } from "../../../lib/errText";
import { TaskWindow,WebHistory } from "../commerce/WebOrder";
import { StoreRefresh } from "./storeData";
import { display, labels } from "./storeMetrics";
import { Evidence } from "./AdSuggestions";

const canReview=(t:Task)=>!!t.candidate.plan.op && t.candidate.plan.op!=="target_bid";
const states={pending:"待处理",done:"人工已处理",cancelled:"已取消",sending:"提交待核实",submitted:"已转交复核"};
export default function AdTasks({revision}:{revision:string}){
  const [result,set]=useState<{active:boolean;items:Task[]}>();
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [refreshing,setRefreshing]=useState(false);
  const [version,setVersion]=useState(0);
  const [notes,edit]=useState<Record<string,string>>({});
  const confirm=useConfirm();
  const latest=useRef(0);
  const reload=useCallback(async()=>{
    const seq=++latest.current;
    fail("");
    setRefreshing(true);
    try {
      const tasks=await readTasks(revision);
      if(seq===latest.current)set(tasks);
    } catch(e) {
      if(seq===latest.current){set(undefined);fail(errText(e,"读取本机工单失败"))}
    } finally {
      if(seq===latest.current)setRefreshing(false);
    }
  },[revision]);
  useEffect(()=>{void reload()},[reload]);
  function refreshAll() {
    setVersion(v=>v+1);
    void reload();
  }
  async function act(t:Task,action:"done"|"cancelled"|"review"){
    if(action==="review" && !await confirm({title:"转交线上复核",message:"将通过领星 API 核对店铺、SP 广告对象和最新金额，然后创建受控工单。复核通过后仍需人工确认执行。",confirmText:"核对并提交"}))return;
    lock(true);
    try{await updateTask(t.id,revision,action,notes[t.id]||"");await reload()}
    catch(e){fail(errText(e,"更新工单失败"))}
    finally{lock(false)}
  }
  return <Card title="本机广告工单" actions={<Button icon="regenerate" size="sm" onClick={refreshAll} disabled={busy||refreshing}>{refreshing?"读取中…":"刷新"}</Button>}
    desc="网页操作需逐单授权，提交后可能立即生效。请回到这里登记结果。">
    <div className="dsx-stack">
      <WebHistory revision={revision} version={version}/>
      {error && <Notice tone="bad">{error}</Notice>}
      {!result&&!error && <Skeleton rows={2}/>}
      {result&&<>
        {!result.active && result.items.some(t=>t.status==="pending" && canReview(t)) &&
          <Notice tone="neutral">API 写入关闭，暂时无法转交线上复核。</Notice>}
        {!result.items.length && <small>暂无本机广告工单。可在「广告 → 优化建议」勾选建议生成。</small>}
        {result.items.map(t=><div key={t.id} className="ads-task">
          <div className="ads-proof-tools">
            <Pill tone={t.status==="pending"?"warn":"neutral"}>{states[t.status]}</Pill>
            <small>{t.id} · {t.candidate.period?.join(" 至 ")} · 更新于 {new Date(t.updated*1000).toLocaleString("zh-CN")}</small>
          </div>
          <Evidence candidate={t.candidate} ai={!!t.candidate.ai}/>
          {t.follow&&t.daily&&<details>
            <summary>调整后 3 / 7 / 14 天复盘</summary>
            <small>从登记次日开始，按 UTC 登记日期和领星日表日期对齐。开启昨日明细每日刷新以积累观测，缺天时不推算。</small>
            <StoreRefresh scope={t.daily}>{null}</StoreRefresh>
            {t.follow.map(r=><div key={r.days} className="wop-line"><b>{r.days} 天 · {r.start} 至 {r.end}</b>
              {r.days!==r.coverage?<span>已有 {r.coverage} / {r.days} 天</span>:
              <span>{["ads_cost","clicks","ads_orders","ads_sales","acos"].map(k=>labels[k]+" "+display(k,r.metrics[k])).join(" · ")}</span>}</div>)}
          </details>}
          {t.note && <p>{t.note}</p>}
          {t.native && <Link className="cmx-link" to={"/store?tab=tickets&source=api&focus="+encodeURIComponent(t.native)}>查看领星 API 工单 {t.native}</Link>}
          {t.status==="pending" && <>
            <div className="ads-proof-tools">
              <input className="dsx-input" placeholder="人工处理结果或取消原因" maxLength={500} value={notes[t.id]||""} onChange={e=>edit({...notes,[t.id]:e.target.value})}/>
              <Button disabled={busy||!notes[t.id]?.trim()} onClick={()=>act(t,"done")}>记录已处理</Button>
              <Button disabled={busy||!notes[t.id]?.trim()} onClick={()=>act(t,"cancelled")}>取消工单</Button>
              {t.candidate.row.campaign_id && !t.candidate.row.unassigned && <TaskWindow negative={t.candidate.action==="核查否词"&&!!t.candidate.row.group_id} revision={revision} tid={t.id} onUpdated={refreshAll}/>}
              {canReview(t) && <Button kind="primary" disabled={!result.active||busy} onClick={()=>act(t,"review")}>转交线上复核</Button>}
            </div>
            {!t.candidate.plan.op && <small>需人工核查，未指定线上改动。</small>}
          </>}
        </div>)}
      </>}
    </div>
  </Card>;
}
