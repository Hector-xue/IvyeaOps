import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, Check, Pause, Play, RefreshCw } from "lucide-react";
import type { Mission } from "../../api/bots";
import { advanceLaunch, type StepAction, type Workflow } from "../../api/digital";
import { messageOf } from "../../api/listing";
import { useConfirm } from "../../components/ConfirmDialog";
import { MetaItem, PageHeader, Pill } from "../../components/ds";
import { announceBots } from "./useBots";
import { CARD_STATUS, MISSION_STATUS } from "./labels";
import { LaunchSteps, Links, RecapPanel } from "./LaunchSteps";
import "../workbench/commerce/commerce.css";
import "./employees.css";

const jobs = {scout:"选品员", listing:"上架员", ads:"广告员", data:"数据员"};
export default function LaunchMission({mission:m,flow:w,reload}:{
  mission:Mission; flow:Workflow; reload:()=>Promise<Mission|null>;
}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const confirm=useConfirm();
  const page=useRef<HTMLDivElement>(null);
  // 工作台的滚动容器跨路由复用。打开工作单、进入下一环节时先露出本步任务和动作。
  useLayoutEffect(()=>{
    page.current?.closest(".content")?.scrollTo({top:0,behavior:"instant"});
  },[m.id,w.phase]);
  const current=m.cards.find(c=>c.step===w.phase);
  const status=MISSION_STATUS[m.status];
  const stopped=m.status==="done" || m.status==="cancelled";
  const paused=m.status==="paused";
  async function act(body:StepAction) {
    if(busy) return;
    if(body.action==="cancel" && !(await confirm({title:"终止新品工作单？",danger:true,confirmText:"终止后续步骤",
      message:"保留已完成的结果。已经发出的作业、平台操作和店铺对账设置不会撤回。终止后不能继续这张单。"}))) return;
    setError(""); setBusy(true);
    try {
      await advanceLaunch(m.id,w.version,body);
      announceBots();
    } catch(e) { setError(messageOf(e)); }
    finally {
      await reload();
      setBusy(false);
    }
  }
  return <div ref={page} className="bx-page dsx-enter bw-staff-page">
    <PageHeader title={m.title} meta={<>
      <MetaItem>{m.progress.done} / {m.cards.length} 步完成</MetaItem>
      <Pill tone={status.tone}>{status.label}</Pill>
    </>}/>
    <div className="cmx bw-staff-flow">
      <div className="cmx-row">
        <Link className="cmx-link" to="/bots?tab=employees"><ArrowLeft size={15}/>数字员工</Link>
        {m.status==="done" && <button className="dsx-btn sm cmx-refresh bw-staff-recount" disabled={busy}
          onClick={()=>void act({action:"refresh"})}><RefreshCw size={14}/>用已同步的日报重算复盘</button>}
        {!stopped && <div className="cmx-row cmx-refresh">
          {!paused && <button className="dsx-btn sm bw-staff-refresh" disabled={busy} onClick={()=>void act({action:"refresh"})}>
            <RefreshCw size={14}/>刷新进度</button>}
          <button className="dsx-btn sm bw-staff-pause" disabled={busy} onClick={()=>void act({action:paused?"resume":"pause"})}>
            {paused ? <Play size={14}/> : <Pause size={14}/>}{paused?"继续":"暂停"}</button>
          <button className="dsx-btn sm" disabled={busy} onClick={()=>void act({action:"cancel",confirmed:true})}>终止</button>
        </div>}
      </div>
      <div className="bw-staff-columns">
        <div className="bw-staff-main">
          <section className="cmx-box bw-staff-now" aria-busy={busy}>
            <div className="cmx-row">
              {current?.employee && <span className="cmx-tag">{jobs[current.employee]}</span>}
              <h3>{current?.title || status.label}</h3>
            </div>
            <p role="status">{w.message}</p>
            <Links flow={w} id={m.id}/>
            {w.choice && <details><summary>已确认的规格</summary><pre>{w.choice}</pre></details>}
            {!paused && m.status!=="cancelled" &&
              <LaunchSteps key={w.phase} flow={w} id={m.id} act={act} busy={busy || stopped}/>}
            {error && <p className="cmx-error" role="alert">{error}</p>}
          </section>
          {["30","14"].map(key=>w.recaps[key] && <RecapPanel data={w.recaps[key]} key={key}/>)}
        </div>
        <section className="cmx-box bw-staff-timeline">
          <h3>工作记录</h3>
          <ol>{m.cards.map((c,i)=><li key={c.id} aria-current={c===current?"step":undefined}>
            <span className="bw-staff-index" data-done={c.status==="done"}>{c.status==="done"?<Check size={14}/>:i+1}</span>
            <div>
              <b>{c.title}</b>
              <div><small>{c.employee && jobs[c.employee]} · {paused && c===current?"已暂停":CARD_STATUS[c.status].label}</small></div>
              {c.summary && <details>
                <summary>验收记录</summary><p>{c.summary}</p>
                <small>{c.reviews.at(-1)?.by} · {c.finished_at && new Date(c.finished_at*1000).toLocaleString()}</small>
              </details>}
            </div>
          </li>)}</ol>
        </section>
      </div>
    </div>
  </div>;
}
