import { useEffect, useRef, useState } from "react";
import { ArrowRight, CircleCheck, Radio, ShieldCheck, Square, TriangleAlert } from "lucide-react";
import { deskCancel, deskCreateTask, deskDecide, deskOverview, deskResume, deskTask,
  type DeskDetail, type DeskNode, type DeskOverview, type DeskStatus, type DeskTask } from "../../api/desk";
import { INBOX_CHANGED_EVENT } from "../../api/insights";
import { errText } from "../../lib/errText";
import { Sheet } from "./Pair";

export const states:Record<DeskStatus,string> = {queued:"排队中",dispatched:"已领取",running:"执行中",waiting_confirm:"等待确认",suspended:"已暂停",done:"已完成",failed:"失败",cancelled:"已取消",expired:"已过期"};
export const active = (s:DeskStatus) => ["running","dispatched","queued","waiting_confirm","suspended"].includes(s);
export const when = (s?:number|null) => s ? new Date(s*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false}) : "尚未连接";
export const state = (n:DeskNode) => !n.online ? n.last_seen ? "离线" : "待连接" : n.locked ? "已锁屏" : "在线";
const modes:Record<string,string> = {dry:"演练 · 只预览步骤", background:"后台执行 · 不动鼠标",takeover:"接管桌面 · 需要本机同意"};
const support = (n:DeskNode, type:string, app:string) => n.online && n.types.includes(type) &&
  (type === "desk.ping" || (!n.locked && n.apps.includes(app)));

type Props = {data:DeskOverview; stale:boolean; close:()=>void; refresh:()=>void};
function useAction(refresh:()=>void) {
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const lock=useRef(false);
  async function act(fn:()=>Promise<void>) {
    if(lock.current) return;
    lock.current=true; setError(""); setBusy(true);
    try {
      await fn();
      window.dispatchEvent(new CustomEvent(INBOX_CHANGED_EVENT));
    } catch(e) {
      setError(errText(e,"连接中断，结果未确认")+"。请核对最新记录后再操作。");
    } finally {
      refresh(); lock.current=false; setBusy(false);
    }
  }
  return {busy,error,act};
}

export function Dispatch({data,node,close,refresh,stale,show}:Props & {node:DeskNode;show:(task:DeskTask)=>void}) {
  const apps=data.catalog.apps.filter(a=>node.apps.includes(a.key));
  const types=data.catalog.types.filter(t=>["desk.inspect","desk.ping","desk.goal"].includes(t.key) && node.types.includes(t.key)
    && (t.key==="desk.ping" || (!node.locked && apps.length)));
  const [type,setType]=useState(types.find(t=>t.key==="desk.goal")?.key || types[0]?.key || "");
  const [app,setApp]=useState(apps[0]?.key||"");
  const [mode,setMode]=useState("dry");
  const [goal,setGoal]=useState("");
  const [region,setRegion]=useState("");
  const {busy,error,act}=useAction(refresh);
  const [review,setReview]=useState(false);
  const target=types.find(t=>t.key===type);
  const isGoal=type==="desk.goal";
  const [submitted,markSubmitted]=useState(false);
  const hasApp=type==="desk.ping" || apps.some(a=>a.key===app);
  const canSend=!submitted && target && hasApp && !stale && support(node,type,app) && (!isGoal || (goal.trim() && data.catalog.modes.includes(mode)));
  const [discard,setDiscard]=useState(false);
  const closeDraft=()=>{
    if(busy)return;
    if(!submitted && (goal.trim() || region.trim()))setDiscard(true);
    else close();
  };
  const back=()=>{
    if(busy)return;
    if(discard)setDiscard(false);
    else if(review && !submitted)setReview(false);
    else closeDraft();
  };
  const send=()=>void act(async ()=>{
    if(!canSend || !review) return;
    const fresh=await deskOverview();
    const live=fresh.nodes.find(n=>n.id===node.id);
    if(!live || live.name!==node.name || !support(live,type,app)
      || !fresh.catalog.types.some(t=>t.key===type)
      || (isGoal && !fresh.catalog.modes.includes(mode))
      || (type!=="desk.ping" && !fresh.catalog.apps.some(a=>a.key===app))) throw new Error("电脑状态已变，请重新选择");
    const params=isGoal?{app,mode,goal:goal.trim()}:type==="desk.inspect"?{app,region:region.trim()}:{};
    markSubmitted(true);
    const task=await deskCreateTask({node_id:node.id,type,params});
    if(task.node_id!==node.id) throw new Error("返回的任务归属不一致");
    show(task);
  });
  return <Sheet title={discard?"放弃本次编辑？":review?"核对派发目标":"派发电脑任务"} back={back} close={discard?()=>setDiscard(false):closeDraft}>
    {discard?<div className="ivc-form">
      <p>还没有向「{node.name}」派发任务。放弃后，刚才填写的内容将丢失。</p>
      <div className="ivc-row">
        <button className="ivc-btn" onClick={close}>放弃编辑</button>
        <button className="ivc-btn primary" onClick={()=>setDiscard(false)}>继续编辑</button>
      </div>
    </div>:<div className="ivc-form">
      <div className="ivc-dest"><Radio/><div><strong>{node.name}</strong><small>{node.platform} · {state(node)} · {node.id}</small></div></div>
      {review ? <>
        <h4>{target?.label} {type!=="desk.ping" && " · "+apps.find(a=>a.key===app)?.label}</h4>
        {isGoal && <p className="ivc-wrap">{goal}</p>}
        {type==="desk.inspect" && <p>{region || "当前窗口"}</p>}
        {isGoal && <div className={mode==="dry"?"ivc-note":"ivc-note warn"}>{modes[mode]}。{mode==="dry"?"不会修改网页。":"将在这台电脑的真实网页上操作。关键步骤仍需确认。"}</div>}
      </> : <>
        <label>任务类型<select value={target?type:""} onChange={e=>setType(e.target.value)}>{!target && <option disabled value="">请重新选择任务类型</option>}{types.map(t=><option key={t.key} value={t.key}>{t.label}</option>)}</select></label>
        {type!=="desk.ping" && <label>目标应用<select value={hasApp?app:""} onChange={e=>setApp(e.target.value)}>{!hasApp && <option disabled value="">请重新选择目标应用</option>}{apps.map(a=><option key={a.key} value={a.key}>{a.label}</option>)}</select></label>}
        {isGoal && <>
          <label>要做什么<textarea rows={3} maxLength={800} placeholder="例如，核对今天的广告花费，先演练一遍" value={goal} onChange={e=>setGoal(e.target.value)}/></label>
          <label>执行方式<select value={data.catalog.modes.includes(mode)?mode:""} onChange={e=>setMode(e.target.value)}>{!data.catalog.modes.includes(mode) && <option disabled value="">请选择执行方式</option>}{Object.entries(modes).filter(([k])=>data.catalog.modes.includes(k)).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        </>}
        {type==="desk.inspect" && <label>读取范围<input value={region} maxLength={100} placeholder="可选，例如广告活动列表" onChange={e=>setRegion(e.target.value)}/></label>}
        <p>{target?.hint || "当前没有可派发的操作。"}</p>
      </>}
      {!stale && node.online && (!target || !hasApp || (isGoal && !data.catalog.modes.includes(mode))) && <p role="alert">可用操作已变化，请重新选择。</p>}
      {(stale || !node.online || error) && <p role="alert">{error || "连接中断，恢复后再操作。"}</p>}
      <div className="ivc-row">
        <button disabled={busy} className="ivc-btn" onClick={back}>{submitted?"返回列表核对":review?"返回修改":"取消"}</button>
        <button className="ivc-btn primary" disabled={busy || !canSend} onClick={()=>review?send():setReview(true)}>{busy?"提交中…":submitted?"待核对":review?"确认派发":"下一步"}<ArrowRight/></button>
      </div>
    </div>}
  </Sheet>;
}

function Decision({confirmation, disabled, blockApproval, decide}:{blockApproval:boolean;confirmation:DeskOverview["confirms"][number];disabled:boolean;decide:(approve:boolean)=>void}) {
  const c=confirmation;
  const [now,setNow]=useState(()=>Date.now());
  const [review,setReview]=useState(false);
  useEffect(()=>{const timer=window.setInterval(()=>setNow(Date.now()),1000);return ()=>clearInterval(timer);},[]);
  const left=Math.max(0,Math.ceil(c.deadline-now/1000));
  return <div className="ivc-decision">
    <strong><ShieldCheck/> {c.summary || c.action || "核对本次操作"}</strong>
    {c.target && <p>{c.action} · {c.target}</p>}
    {c.window && <p>{c.window}</p>}
    {!c.summary && !c.target && <p>缺少操作详情，只能拒绝。</p>}
    {Object.entries(c.readback||{}).map(([k,v])=><div key={k}><span>{k}</span><b>{v}</b></div>)}
    <p>{left?`还剩 ${left} 秒，只授权当前步骤。本机仍需核对。`:"已超时，无法批准"}</p>
    <div className="ivc-row">
      <button className="ivc-btn" disabled={disabled || !left} onClick={()=>review?setReview(false):decide(false)}>{review?"返回":"拒绝"}</button>
      <button className="ivc-btn primary" disabled={disabled || !left || blockApproval || (!c.summary && !c.target)} onClick={()=>review?decide(true):setReview(true)}>{review?"确认同意这一步":"核对并同意"}</button>
    </div>
  </div>;
}

export function TaskSheet({data,id,nodeId,close,refresh,stale}:Props & {id:string;nodeId:string}) {
  const [item,set]=useState<DeskDetail>();
  const [problem,setProblem]=useState("");
  const [revision,reload]=useState(0);
  const [verify,verifyAction]=useState<"stop"|"resume">();
  const {busy,error,act}=useAction(()=>{refresh();reload(n=>n+1);verifyAction(undefined);});
  useEffect(()=>{
    let alive=true;
    deskTask(id).then(t=>{
      if(!alive)return;
      if(t.id!==id || (nodeId && t.node_id!==nodeId)) { set(undefined); setProblem("任务与这台电脑不匹配"); return; }
      set(t); setProblem("");
    }).catch(e=>{if(alive)setProblem(errText(e,"无法获取任务详情"));});
    return ()=>{alive=false;};
  },[id,nodeId,data,revision]);
  const node=item && data.nodes.find(n=>n.id===item.node_id);
  const task=data.tasks.find(t=>t.id===id);
  const disabled=stale || busy || !!problem || !item || (task && task.status!==item.status);
  const history=item?.confirm_history;
  const last=history?.[history.length-1];
  const confirms=data.confirms.filter(c=>c.task_id===id);
  const unavailable=verify==="resume" && (item?.status!=="suspended" || !node?.online || node.locked);
  const changeTask=()=>void act(async()=>{
    if(!item || !verify || disabled || unavailable)return;
    const current=await deskTask(id);
    if(current.id!==id || current.node_id!==item.node_id || current.status!==item.status)
      throw new Error("任务状态已变化，未执行操作");
    if(verify==="resume") {
      const live=await deskOverview();
      if(!live.nodes.some(n=>n.id===current.node_id && n.online && !n.locked)) throw new Error("原电脑已锁屏或离线");
      await deskResume(id);
    }else await deskCancel(id);
  });
  const dismiss=()=>{if(!busy){if(verify)verifyAction(undefined);else close();}};
  return <Sheet title="任务进度" close={dismiss}>
    <div className="ivc-form">
      {problem && <p role="alert">{problem}<button className="ivc-link" onClick={()=>reload(n=>n+1)}>重新读取</button></p>}
      {!item && !problem && <p role="status">正在读取任务…</p>}
      {item && <>
        <div className="ivc-dest"><Radio/><div><strong>{node?.name || "原电脑已断开"}</strong><small>{item.node_id} · {states[item.status]} · {when(item.created_at)}</small></div></div>
        <h4>{item.title}</h4>
        {item.params?.mode != null && <small>{modes[String(item.params.mode)]}</small>}
        {error && <p role="alert">{error}</p>}
        {stale && <p role="alert">当前为上次结果，重新连接后才能操作。</p>}
        {item.status==="waiting_confirm" && (!node?.online || node.locked) && <p role="alert">{node?.locked?"原电脑已锁屏":"原电脑未连接"}，恢复后才能同意。</p>}
        {item.status==="waiting_confirm" && confirms.map(c=><Decision key={c.id} confirmation={c}
          disabled={!!disabled || last?.id!==c.id || last.decision!==null}
          blockApproval={!node?.online || node.locked}
          decide={approve=>void act(async ()=>{
            const [live,detail]=await Promise.all([deskOverview(),deskTask(id)]);
            const step=detail.confirm_history?.[detail.confirm_history.length-1];
            const record=live.tasks.find(t=>t.id===id);
            if(detail.id!==id || detail.node_id!==item.node_id || detail.status!=="waiting_confirm" ||
              step?.id!==c.id || step.decision!==null ||
              (record && (record.node_id!==item.node_id || record.status!==detail.status)) ||
              !live.confirms.some(x=>x.id===c.id && x.task_id===id && x.deadline>Date.now()/1000 && JSON.stringify(x)===JSON.stringify(c))
              || (approve && !live.nodes.some(n=>n.id===item.node_id && n.online && !n.locked))) throw new Error("原步骤已变化或电脑不可用");
            await deskDecide(c.id,approve);
          })}/>)}
        {item.status==="waiting_confirm" && !confirms.length && <p>{last?.decision==="approve"?"已同意，等待原电脑领取":"正在核对确认状态…"}</p>}
        {item.steps?.map(s=><div className="ivc-step" key={s.seq}>{s.ok===false?<TriangleAlert/>:<CircleCheck/>}<div>
          <b>{s.summary || s.line || s.action || "步骤 "+s.seq}</b><small>{s.note}</small></div></div>)}
        {item.error && <p role="alert">{item.error}</p>}
        {resultText(item.result) && <pre>{resultText(item.result)}</pre>}
        {active(item.status) && (verify?<section className="ivc-note ivc-verify-action">
          <strong>{verify==="stop"?"停止任务？":"继续执行？"}</strong>
          <p>{node?.name||item.node_id} · {item.title}</p>
          <p>{verify==="stop"?"已经执行的步骤不会撤销。":unavailable?"请先核对原电脑和任务状态。":"将由原电脑继续执行。"}</p>
          <div className="ivc-row">
            <button className="ivc-btn" disabled={busy} onClick={()=>verifyAction(undefined)}>返回</button>
            <button className="ivc-btn primary" disabled={!!disabled || unavailable} onClick={changeTask}>{busy?"核对中…":verify==="stop"?"确认停止":"确认继续"}</button>
          </div>
        </section>:<div className="ivc-row">
          <button className="ivc-btn ivc-task-control" disabled={!!disabled} onClick={()=>verifyAction("stop")}><Square/>停止任务</button>
          {item.status==="suspended" && <button className="ivc-btn primary" disabled={!!disabled || !node?.online || node.locked} onClick={()=>verifyAction("resume")}>继续执行</button>}
        </div>)}
      </>}
    </div>
  </Sheet>;
}
function resultText(value:unknown) {
  if (!value || typeof value!=="object") return "";
  const v=value as Record<string,unknown>;
  return [v.summary,v.note,v.controls].filter(t=>typeof t==="string").join("\n");
}
