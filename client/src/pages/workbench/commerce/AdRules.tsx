import { useEffect, useState } from "react";
import { CalendarDays, LockKeyhole, RefreshCw, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { adConfig, adRules, adSync, adWeekly } from "../../../api/commerce";
import type { AdWeekly, RuleBoard, RuleSettings } from "../../../api/commerce";
import { ruleAmount, spendChange } from "./adAmounts";
import { messageOf } from "../../../api/listing";

const rate = (n:number|null) => n === null ? "暂无" : (n*100).toFixed(1) + "%";
const sign = (n:number) => (n>0 ? "+" : "")+n;

export default function AdRules({sid,onOpenConfig}:{sid:string;onOpenConfig:()=>void}) {
  const [data,setData] = useState<RuleBoard>();
  const [week,setWeek] = useState<AdWeekly>();
  const [ago,setAgo] = useState(0);
  const [form,setForm] = useState<RuleSettings>({active:false,permitted:false,locks:[]});
  const [confirmation,setConfirmation] = useState("");
  const [busy,setBusy] = useState("");
  const [message,setMessage] = useState("");
  const [error,setError] = useState("");
  const [rev,setRev] = useState(0);
  function show(d:RuleBoard) {
    const {active,permitted,locks} = d.settings;
    setData(d); setForm({active,permitted,locks}); setConfirmation("");
  }
  useEffect(()=>{
    let stale = false;
    void adRules(sid).then(d=>{ if(!stale) show(d); }).catch(e=>{if (!stale) setError(messageOf(e));});
    return ()=>{ stale = true; };
  },[sid]);
  useEffect(()=>{
    let stale = false;
    setWeek(undefined);
    void adWeekly(sid,ago).then(w=>{if(!stale) setWeek(w);}).catch(e=>{if(!stale) setError(messageOf(e));});
    return ()=>{stale=true;};
  },[sid,ago,rev]);
  async function act(save:boolean) {
    setBusy(save ? "保存中" : "正在读取日报和促销记录，请稍候…"); setMessage(""); setError("");
    try {
      const next = save ? await adConfig(sid,{...form,confirmation:confirmation.trim()}) : await adSync(sid);
      show(next); setRev(x=>x+1);
      setMessage(save ? "已保存本店规则。" : "已对账，生成 "+(next.count || 0)+" 项建议。本次未执行写入。");
    } catch (e) {
      setError(messageOf(e));
      if (!save) await adRules(sid).then(show).catch(()=>{});
    }
    finally { setBusy(""); }
  }
  if (!data) return <section className="cmx-box" role="status">{error || "读取规则与对账记录…"}</section>;
  const {settings:s, quota:q} = data;
  const edited = form.active!==s.active || form.permitted!==s.permitted || [...form.locks].sort().join()!==[...s.locks].sort().join();
  return <>
    <section className="cmx-box cmx-grade">
      <div className="cmx-row"><ShieldCheck size={18}/><h3>本店自动调整</h3>
        <span className="cmx-tag">{s.active ? (data.global_auto && s.permitted ? "仅限达标规则" : "只建议") : "未开启对账"}</span>
        <button className="dsx-btn sm cmx-refresh" disabled={!!busy || !s.active || edited} onClick={()=>void act(false)}>
          <RefreshCw size={14}/>只读对账</button>
      </div>
      <div className="cmx-figures">
        <div><small>连续完整观察日</small><strong>{data.days} / 14</strong></div>
        <div><small>近 14 天日均花费</small><strong>{ruleAmount(q.daily_average, q.currency)}</strong></div>
        <div><small>今日已用 / 额度 · {q.pct}%</small><strong>{ruleAmount(q.used/100, q.currency)} / {ruleAmount(q.cap/100, q.currency)}</strong></div>
      </div>
      <small>按报表币种和 UTC 日结对账。竞价差额乘近 7 天点击量，预算按差额计。缺报表、未达门槛或促销期间暂停自动执行。</small>
      {(!q.currency || q.daily_average == null) && <small>近 14 天日报未齐或币种无法核对，暂停自动执行。</small>}
      {s.synced>0 && <small>上次对账 {new Date(s.synced*1000).toLocaleString()} · {data.fresh ? "日报完整" : "日报待更新"}</small>}
      {s.error && <div className="cmx-warn">{s.error}</div>}
      <fieldset disabled={!!busy}>
        <label className="cmx-checkbox"><input type="checkbox" checked={form.active} onChange={e=>
          setForm({...form,active:e.target.checked,permitted:e.target.checked && form.permitted})}/>
          每天只读对账并生成建议。关闭后，连续观察天数清零。</label>
        <label className="cmx-checkbox"><input type="checkbox" checked={form.permitted} disabled={!form.active}
          onChange={e=>setForm({...form,permitted:e.target.checked})}/>
          允许本店达标规则在完整复核和额度检查后执行，并在执行后通知我。</label>
        <div className="cmx-row"><small>全局档位 · {data.global_auto ? "允许按战绩执行" : "逐项人工确认"}</small>
          <button className="dsx-btn sm" onClick={onOpenConfig}>调整全局档位</button></div>
        <div className="cmx-grid">{data.rules.map(r=><article key={r.rule} className="cmx-rule">
          <div className="cmx-row"><h4>{r.label}</h4><span className="cmx-tag">{r.tier==="auto" ? "达标" : "只建议"}</span></div>
          <div>有效 {r.wins} / {r.samples} · {rate(r.rate)}</div>
          <small>需 {r.required_samples} 例，且有效率 ≥ {r.required_rate}%</small>
          <p className="cmx-sub">{r.reasons.join("、") || "满足升档条件。仍须开启全局授权和操作开关。"}</p>
          <label className="cmx-checkbox"><input type="checkbox" checked={form.locks.includes(r.rule)}
            onChange={e=>setForm({...form,locks:e.target.checked ? [...form.locks,r.rule] : form.locks.filter(k=>k!==r.rule)})}/>
            <LockKeyhole size={14}/>锁定为只建议</label>
        </article>)}</div>
        <div className="cmx-row">
          {form.permitted && edited && <label className="cmx-grow">输入店铺 SID {sid} 确认授权
            <input autoComplete="off" value={confirmation} onChange={e=>setConfirmation(e.target.value)}/></label>}
          <button className="dsx-btn primary cmx-submit" disabled={!edited || (form.permitted && confirmation.trim()!==sid)}
            onClick={()=>void act(true)}>保存本店设置</button>
          <Link className="cmx-link" to="/store?tab=tickets&source=api">查看执行工单</Link>
        </div>
      </fieldset>
      {edited && <small>更改尚未保存，以上档位按已保存设置计算。</small>}
      {(busy || message) && <div role="status">{busy || message}</div>}
      {error && <div role="alert" className="cmx-error">{error}</div>}
    </section>
    <section className="cmx-box cmx-week">
      <div className="cmx-row"><CalendarDays size={17}/><h3>广告复盘</h3>
        <button className="dsx-btn sm cmx-refresh" disabled={ago>=52} onClick={()=>setAgo(a=>a+1)}>前 7 天</button>
        <button className="dsx-btn sm" disabled={!ago} onClick={()=>setAgo(a=>a-1)}>后 7 天</button>
      </div>
      {week && <>
        <small>{week.from} 至 {week.to} · 变化量对比执行前后各 7 个完整日，排除执行日。有效率只计本周到期且有完整对照的规则工单。</small>
        <div className="cmx-grid">{week.rules.map(r=><article key={r.rule} className="cmx-rule">
          <div className="cmx-row"><h4>{r.label}</h4><small>有效率 {rate(r.rate)}</small></div>
          <span>执行 {r.executions} · 回滚 {r.rolled_back} · 到期可比较 {r.mature}</span>
          {r.mature>0 && <span>{spendChange(r.saved, r.currency)} · 订单 {sign(r.orders_delta)}</span>}
        </article>)}</div>
        <h4>档位变化</h4>
        {week.changes.length===0 && <small>这 7 天没有升降档。</small>}
        {week.changes.map((c,i)=><p key={i}>{new Date(c.ts*1000).toLocaleString()} · {data.rules.find(r=>r.rule===c.rule)?.label} · {
          c.tier==="auto" ? "达标" : "降为只建议"} · {c.reason}</p>)}
      </>}
    </section>
  </>;
}
