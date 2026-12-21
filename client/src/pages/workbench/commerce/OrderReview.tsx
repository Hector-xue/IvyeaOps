import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, CheckCircle2, Monitor, RefreshCw, ShieldCheck } from "lucide-react";
import type { CommerceOrder, CommercePayload } from "../../../api/commerce";
import "./commerce.css";

const states: Record<string,string> = {
  preview: "请核对", blocked: "请补充", sending: "提交中", queued: "电脑任务", accepted: "平台已受理",
  processing: "待平台更新", issues: "平台有问题", verified: "可售且可搜索", uncertain: "需要对账",
  expired: "预览过期", superseded: "已重新预览", failed: "已停止", incomplete: "待手动补充",
  reconciled: "已人工核对", paused: "已创建并暂停", partial: "仅部分完成",
};

export const stateName = (state: string) => states[state] || state;

interface ReviewProps<P extends CommercePayload> {
  order: CommerceOrder<P>; busy: boolean; children?: ReactNode; submitLabel: string;
  canSubmit: boolean; onSubmit: (confirmation: string) => void;
  onCheck?: () => void; onReconcile?: (confirmation: string, note: string) => void;
}

export function OrderReview<P extends CommercePayload>({ order, busy, children, submitLabel, canSubmit, onSubmit,
  onCheck, onReconcile }: ReviewProps<P>) {
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const { payload: p, receipt: r, status } = order;
  const desktop = p.route.channel === "desk";
  const expires = new Date(order.expires * 1000);
  const stale = status === "preview" && expires.getTime() < Date.now();
  const valid = text.trim() === p.confirm_text && !!p.confirm_text;
  const reconcile = !!onReconcile && (status === "uncertain" || status === "partial");
  return <section className="cmx-box cmx-review" aria-label="工单与回执">
    <div className="cmx-row">
      <span className="cmx-tag">{stale ? "预览过期" : stateName(status)}</span>
      <h3>{p.title}</h3>
      {onCheck && <button className="dsx-btn sm cmx-refresh" type="button" disabled={busy} onClick={onCheck}>
        <RefreshCw size={14} />回查状态</button>}
    </div>
    <div className="cmx-row cmx-sub">
      {desktop ? <Monitor size={15} /> : <ShieldCheck size={15} />}
      <b>{p.route.label}</b>
      <span>{Object.values(p.target).join(" · ")}</span>
      <span>{order.actor} · {new Date(order.created*1000).toLocaleString()}</span>
    </div>
    {p.route.skipped.length > 0 && <div className="cmx-sub">{p.route.skipped.map(s =>
      <div key={s.channel}>{s.channel} · {s.reason}</div>)}</div>}
    {p.blockers.length > 0 && <ul className="cmx-warn">{p.blockers.map((s,i) => <li key={i}>{s}</li>)}</ul>}
    {children}
    {r.submission_id && <div>回执编号 <code>{r.submission_id}</code></div>}
    {r.summary && <div>{r.summary.asin} · {r.summary.status?.join(" / ")}</div>}
    {r.unverified_fields?.length ? <span>尚未核实 {r.unverified_fields.join("、")}</span> : null}
    {r.receipts?.map((a,i) => <div key={i}>{a.resource} #{a.index + 1} · <code>{a.id}</code></div>)}
    {r.task_id && <Link className="cmx-link" to={"/hub-settings?desk=" + encodeURIComponent(r.task_id) + "#desk"}>
      到电脑节点查看回放、核对字段和确认提交</Link>}
    {r.result?.summary && <div>{r.result.summary}</div>}
    {r.result?.seen?.length ? <details><summary>电脑读到的表单字段</summary>{r.result.seen.join("、")}</details> : null}
    {r.result?.readback && <dl className="cmx-kv">{Object.entries(r.result.readback).map(([k,v]) =>
      <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>}
    {[...(r.issues || []), ...(r.live_issues || [])].map((issue,i) =>
      <div key={i} className="cmx-warn">{issue.code} · {issue.message}</div>)}
    {r.error && <div className="cmx-warn"><AlertTriangle size={15} /> {r.error}</div>}
    {r.note && <div>核对记录　{r.note}</div>}
    {status === "preview" && (!canSubmit || stale) && <div className="cmx-sub">预览已失效，请用当前表单重新预览。</div>}
    {(status === "preview" && canSubmit && !stale || reconcile) && <div className="cmx-approve">
      <strong>{reconcile ? "完成平台核对后登记结果" : desktop ?
        "确认后电脑将填写当前页面。点击提交前，工作台和电脑各确认一次。" : "确认后会对选定的店铺执行真实操作。"}</strong>
      {!reconcile && <small>本次确认有效至 {expires.toLocaleTimeString()}。只提交上方工单中列出的内容。</small>}
      {reconcile && <label>核对说明<textarea value={note} maxLength={1000} rows={2} onChange={e=>setNote(e.target.value)} /></label>}
      <div className="cmx-row">
        <label className="cmx-grow">输入 {p.confirm_text} 确认
          <input autoComplete="off" value={text} className="cmx-confirm" onChange={e => setText(e.target.value)} /></label>
        <button className="dsx-btn primary cmx-submit" type="button" disabled={busy || !valid || (reconcile && !note.trim())}
          onClick={() => { if (reconcile) onReconcile?.(text.trim(), note.trim()); else onSubmit(text.trim()); setText(""); }}>
          <CheckCircle2 size={16}/>{reconcile ? "登记核对结果" : desktop ? "确认派到电脑" : submitLabel}
        </button>
      </div>
    </div>}
  </section>;
}
