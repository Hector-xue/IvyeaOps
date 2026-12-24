import { useCallback, useEffect, useState } from "react";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Button, Card, Notice, Pill, Skeleton } from "../../../components/ds";
import { readTasks, updateTask, type Task } from "../../../api/adAdvice";
import { errText } from "../../../lib/errText";
import { Evidence } from "./AdSuggestions";

const states={pending:"待处理",done:"人工已处理",cancelled:"已取消",sending:"提交待核实",submitted:"已转交复核"};
export default function AdTasks({revision,onUpdated}:{revision:string;onUpdated:()=>void}){
  const [result,set]=useState<{active:boolean;items:Task[]}>();
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [notes,edit]=useState<Record<string,string>>({});
  const confirm=useConfirm();
  const reload=useCallback(async()=>{
    fail("");
    try{set(await readTasks(revision))}catch(e){fail(errText(e,"读取本机工单失败"))}
  },[revision]);
  useEffect(()=>{void reload()},[reload]);
  async function act(t:Task,action:"done"|"cancelled"|"review"){
    if(action==="review" && !await confirm({title:"转交线上复核",message:"将通过领星 API 核对店铺、SP 广告对象和最新金额，然后创建受控工单。复核通过后仍需人工确认执行。",confirmText:"核对并提交"}))return;
    lock(true);
    try{await updateTask(t.id,revision,action,notes[t.id]||"");await reload();onUpdated()}
    catch(e){fail(errText(e,"更新工单失败"))}
    finally{lock(false)}
  }
  return <Card title="本机广告工单" actions={<Button icon="regenerate" onClick={()=>void reload()} disabled={busy}>刷新</Button>}
    desc="可在领星人工处理后记录结果。受控工单在下方查看，切换至 API 模式可进行审批与执行。">
    {error && <Notice tone="bad">{error}</Notice>}
    {!result&&!error && <Skeleton rows={2}/>}
    {result&&<>
      {!result.active && <Notice tone="neutral">线上写入关闭，本机工单可以正常建立和跟踪。</Notice>}
      {!result.items.length && <p>在「广告 → 优化建议」勾选建议生成工单。</p>}
      {result.items.map(t=><div key={t.id} className="ads-task">
        <div className="ads-proof-tools">
          <Pill tone={t.status==="pending"?"warn":"neutral"}>{states[t.status]}</Pill>
          <small>{t.id} · {t.candidate.period?.join(" 至 ")} · 更新于 {new Date(t.updated*1000).toLocaleString("zh-CN")}</small>
        </div>
        <Evidence candidate={t.candidate} ai={!!t.candidate.ai}/>
        {t.note && <p>{t.note}</p>}
        {t.native && <p>受控工单 {t.native}</p>}
        {t.status==="pending" && <>
          <div className="ads-proof-tools">
            <input className="dsx-input" placeholder="人工处理结果或取消原因" maxLength={500} value={notes[t.id]||""} onChange={e=>edit({...notes,[t.id]:e.target.value})}/>
            <Button disabled={busy||!notes[t.id]?.trim()} onClick={()=>act(t,"done")}>记录已处理</Button>
            <Button disabled={busy||!notes[t.id]?.trim()} onClick={()=>act(t,"cancelled")}>取消工单</Button>
            {t.candidate.plan.op && <Button kind="primary" disabled={!result.active||busy} onClick={()=>act(t,"review")}>转交线上复核</Button>}
          </div>
          {!t.candidate.plan.op && <small>需人工核查，未指定线上改动。</small>}
        </>}
      </div>)}
    </>}
  </Card>;
}
