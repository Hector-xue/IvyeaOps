import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import { sidCurrencyMap, fmtBudget, type Cur } from "./lingxingCurrency";
import { Button, Card, EmptyState, Notice, Pill, Select, Switch } from "../../components/ds";
import { useToast } from "../../components/toast";
import { fmtTs, humanErr } from "./lingxingUi";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

/* AI 建议 → 受控写工单 payload（活动预算/启停）；不可落地的返回 null */
function proposalPayload(p: any): any | null {
  if (!p || p.action === "keep" || !p.campaign_id) return null;
  const payload: any = {
    op_type: "campaign_budget", sid: p.sid, target_id: String(p.campaign_id),
    target_name: p.campaign_name || String(p.campaign_id),
    rationale: p.rationale || "(AI 分析建议)",
  };
  if ((p.action === "increase_budget" || p.action === "decrease_budget") && p.proposed?.daily_budget != null) {
    payload.new_value = p.proposed.daily_budget;
  }
  if (p.action === "pause") payload.new_state = "paused";
  if (p.action === "enable") payload.new_state = "enabled";
  if (p.current?.daily_budget != null) payload.cur_value = p.current.daily_budget;
  if (p.current?.state) payload.cur_state = p.current.state;
  return payload.new_value != null || payload.new_state ? payload : null;
}

export default function LingXingAutomation({ onGoTickets }: { onGoTickets?: (firstId?: string) => void }) {
  const [cfg, setCfg] = useState<Record<string, any>>({});
  const [runs, setRuns] = useState<any[]>([]);
  const [sel, setSel] = useState<any | null>(null);
  const [picked, setPicked] = useState<Record<number, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [sellers, setSellers] = useState<any[]>([]);
  const toast = useToast();
  const stopRef = useRef(false);
  const curMap = useMemo(() => sidCurrencyMap(sellers), [sellers]);
  const curOf = (sid: any): Cur | undefined => curMap[String(sid)];

  useEffect(() => { void load(); return () => { stopRef.current = true; }; }, []);
  async function load() {
    try {
      const [c, r, sl] = await Promise.all([
        api.get("/lingxing/auto/config"), api.get("/lingxing/auto/runs"),
        api.post("/lingxing/read/sellers", { params: {} }).catch(() => ({ data: { rows: [] } })),
      ]);
      setCfg(c.data.config || {}); setRuns(r.data.runs || []); setSellers(sl.data.rows || []);
    } catch (e: any) { toast("error", humanErr(e)); }
  }
  async function saveCfg() {
    try { const r = await api.patch("/lingxing/auto/config", { config: cfg }); setCfg(r.data.config); toast("success", "配置已保存"); }
    catch (e: any) { toast("error", humanErr(e)); }
  }
  async function runNow() {
    setRunning(true);
    try {
      const start = await api.post("/lingxing/auto/run", {});
      const rid = start.data.run_id;
      toast("info", "AI 分析已在后台运行…");
      for (let i = 0; i < 60 && !stopRef.current; i++) {
        await new Promise((r) => setTimeout(r, 3000));
        const r = await api.get("/lingxing/auto/runs");
        setRuns(r.data.runs || []);
        const mine = (r.data.runs || []).find((x: any) => x.id === rid) || (r.data.runs || [])[0];
        if (mine && mine.status !== "collecting" && mine.status !== "analyzing") {
          if (mine.status === "failed") toast("error", `分析失败：${mine.error || ""}`);
          else { toast("success", "AI 分析完成"); void openRun(mine.id); }
          break;
        }
      }
    } catch (e: any) { toast("error", humanErr(e)); }
    finally { setRunning(false); }
  }
  async function openRun(id: string) {
    try { const r = await api.get(`/lingxing/auto/runs/${id}`); setSel(r.data); setPicked({}); }
    catch (e: any) { toast("error", humanErr(e)); }
  }

  /* 就地批量生成工单（不用再去「工单」tab 找运行记录） */
  const proposals: any[] = sel?.proposals || [];
  const actionable = proposals.map((p, i) => ({ p, i })).filter(({ p }) => proposalPayload(p) != null).map(({ i }) => i);
  const chosen = actionable.filter((i) => picked[i]);
  async function makeTickets() {
    if (!chosen.length) return;
    setBusy(true);
    try {
      const r = await api.post("/lingxing/operate/batch-tickets", { payloads: chosen.map((i) => proposalPayload(proposals[i])) });
      const ids: string[] = r.data.tickets || [];
      for (const e of r.data.errors || []) toast("warn", `「${e.target || "?"}」创建失败：${e.error}`);
      if (ids.length) {
        toast("success", `已创建 ${ids.length} 张工单，三重复核后台进行中`);
        setPicked({});
        onGoTickets?.(ids[0]);
      }
    } catch (e: any) { toast("error", humanErr(e)); }
    finally { setBusy(false); }
  }

  const lastRun = runs[0];
  return (
    <div className="lxa">
      <Card title="AI 建议" flush
        desc={sel ? (sel.summary || "（这次没有总结）") : "大模型读广告的聚合指标，给出活动级的预算 / 启停建议"}
        actions={
          <>
            {sel && actionable.length > 0 && (
              <>
                <label className="lxo-check">
                  <input type="checkbox" checked={chosen.length === actionable.length && actionable.length > 0}
                    onChange={(e) => { const n: Record<number, boolean> = {}; if (e.target.checked) actionable.forEach((i) => { n[i] = true; }); setPicked(n); }} />
                  全选可落地的
                </label>
                <Button kind="primary" size="sm" onClick={makeTickets} disabled={busy || !chosen.length}>生成所选工单（{chosen.length}）</Button>
              </>
            )}
            {(runs.length > 0 || running) && (
              <Button icon="assistant" kind={sel ? "secondary" : "primary"} onClick={runNow} disabled={running}>{running ? "分析中…" : "立即分析一次"}</Button>
            )}
          </>
        }>
        <div className="dsx-enter" key={sel?.id || "none"}>
          {!sel ? (
            runs.length === 0
              ? <EmptyState icon="assistant" title="还没跑过 AI 分析" desc="点「立即分析一次」，或者在右边打开定时。分析只给建议，不会写入领星；要落地得先生成工单、过三重复核。"
                  action={<Button kind="primary" onClick={runNow} disabled={running}>{running ? "分析中…" : "立即分析一次"}</Button>} />
              : <EmptyState icon="history" title="选一条运行记录" desc={`右边有 ${runs.length} 次运行，最近一次在 ${fmtTs(lastRun?.started_at)}。`}
                  action={lastRun && <Button onClick={() => openRun(lastRun.id)}>打开最近一次</Button>} />
          ) : (
            <>
              {sel.error && <div className="bi-pad"><Notice tone="bad">分析出错：{sel.error}</Notice></div>}
              {(!proposals || proposals.length === 0) ? (
                <EmptyState compact icon="step-ok" title="这次没有建议" desc="数据不足，或者没有明显信号。" />
              ) : (
                <div className="dsx-table-wrap">
                  <table className="dsx-table lxa-tbl">
                    <thead><tr><th></th><th>活动</th><th>动作</th><th className="num">当前</th><th className="num">建议</th><th className="num">幅度</th><th>依据与预期</th><th className="num">置信</th><th>风险</th></tr></thead>
                    <tbody>
                      {proposals.map((p: any, i: number) => (
                        <tr key={i} className={p.action === "keep" ? "lxa-keep" : undefined}>
                          <td className="lxa-check">{proposalPayload(p) != null && (
                            <input type="checkbox" checked={!!picked[i]} onChange={(e) => setPicked((x) => ({ ...x, [i]: e.target.checked }))} />
                          )}</td>
                          <td className="lxa-name">{p.campaign_name || p.campaign_id}</td>
                          <td><Pill tone={ACTION[p.action]?.tone || "neutral"}>{ACTION[p.action]?.label || p.action}</Pill></td>
                          <td className="num">{fmtState(p.current, curOf(p.sid))}</td>
                          <td className="num"><b>{fmtState(p.proposed, curOf(p.sid))}</b></td>
                          <td className="num">
                            {p.change_pct != null ? `${p.change_pct > 0 ? "+" : ""}${p.change_pct}%` : "—"}
                            {p.guardrail_flag && <span className="lxa-flag" title={p.guardrail_flag}>超护栏</span>}
                          </td>
                          <td className="lxa-why">
                            <div>{p.rationale}</div>
                            {p.expected_impact && <div className="lxa-expect">预期：{p.expected_impact}</div>}
                          </td>
                          <td className="num">{p.confidence != null ? Math.round(p.confidence * 100) + "%" : "—"}</td>
                          <td><Pill tone={RISK[p.risk]?.tone || "neutral"}>{RISK[p.risk]?.label || p.risk || "—"}</Pill></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="dsx-table-foot"><span>勾选建议 → 生成工单：要过三重复核、护栏和人工确认，确认前不会写入领星。</span></div>
                </div>
              )}
            </>
          )}
        </div>
      </Card>

      <aside className="lxa-side">
        <Card title="定时分析" desc="只分析和给建议，不写入领星"
          actions={<Switch checked={!!cfg.lingxing_auto_enabled} onChange={(v) => setCfg((c) => ({ ...c, lingxing_auto_enabled: v }))} />}>
          <div className="lxa-form">
            <label>每周<Select<string> value={String(cfg.lingxing_auto_weekday ?? 0)} onChange={(v) => setCfg((c) => ({ ...c, lingxing_auto_weekday: Number(v) }))}
              options={WEEKDAYS.map((w, i) => ({ value: String(i), label: w }))} /></label>
            <label>几点<input className="dsx-input" inputMode="numeric" value={cfg.lingxing_auto_hour ?? 9} onChange={(e) => setCfg((c) => ({ ...c, lingxing_auto_hour: Number(e.target.value) }))} /></label>
            <label>看最近几天<input className="dsx-input" inputMode="numeric" value={cfg.lingxing_auto_report_days ?? 7} onChange={(e) => setCfg((c) => ({ ...c, lingxing_auto_report_days: Number(e.target.value) }))} /></label>
            <label>单次调整上限 %<input className="dsx-input" inputMode="numeric" value={cfg.lingxing_max_change_pct ?? 20} onChange={(e) => setCfg((c) => ({ ...c, lingxing_max_change_pct: Number(e.target.value) }))} /></label>
            <label className="wide">只分析这些店（SID，逗号分隔，空 = 全部）<input className="dsx-input" value={cfg.lingxing_auto_stores ?? ""} onChange={(e) => setCfg((c) => ({ ...c, lingxing_auto_stores: e.target.value }))} /></label>
          </div>
          <div className="lxa-form-foot"><Button onClick={saveCfg}>保存设置</Button></div>
        </Card>

        <Card title="运行记录" desc={runs.length ? `最近 ${runs.length} 次` : undefined} flush>
          {runs.length === 0 ? <EmptyState compact icon="history" title="还没有记录" /> : (
            <ul className="lxa-runs">
              {runs.map((r) => (
                <li key={r.id}>
                  <button className={sel?.id === r.id ? "on" : ""} onClick={() => openRun(r.id)}>
                    <span className="lxa-run-top">
                      <span className="dsx-num">{fmtTs(r.started_at)}</span>
                      <Pill tone={STATUS[r.status]?.tone || "neutral"} dot>{STATUS[r.status]?.label || r.status}</Pill>
                    </span>
                    <span className="lxa-run-sub">{r.trigger === "scheduled" ? "定时" : "手动"} · {r.summary || r.error || "—"}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </aside>
    </div>
  );
}

type Tone = "neutral" | "good" | "warn" | "bad" | "info" | "brand";
const ACTION: Record<string, { label: string; tone: Tone }> = {
  increase_budget: { label: "加预算", tone: "info" }, decrease_budget: { label: "减预算", tone: "warn" },
  pause: { label: "暂停", tone: "bad" }, enable: { label: "启用", tone: "good" }, keep: { label: "保持", tone: "neutral" },
};
const RISK: Record<string, { label: string; tone: Tone }> = {
  high: { label: "高", tone: "bad" }, medium: { label: "中", tone: "warn" }, low: { label: "低", tone: "good" },
};
const STATUS: Record<string, { label: string; tone: Tone }> = {
  done: { label: "完成", tone: "good" }, failed: { label: "失败", tone: "bad" },
  collecting: { label: "取数中", tone: "warn" }, analyzing: { label: "分析中", tone: "warn" },
};
function fmtState(o: any, cur?: Cur) {
  if (!o || typeof o !== "object") return "—";
  const b = o.daily_budget, st = o.state;
  const stTxt = st === "enabled" ? "开启" : st === "paused" ? "暂停" : st;
  return [stTxt, b != null ? fmtBudget(b, cur) : null].filter(Boolean).join(" · ") || "—";
}
