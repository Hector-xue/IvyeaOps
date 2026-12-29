/** 右侧：一个环节的开关、运行、设置，和它最近一次（或你选的那一次）的报告。 */
import { RUN_LABEL } from "../../../api/schedules";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  configStep, enableStep, getLiveReport, getRun, getStep, muteItem, runStep, setStepMode, stopStep,
  type AutoRun, type AutoRunDetail, type AutoStep, type Report,
} from "../../../api/automation";
import { Button, Notice, Segmented, Select, Skeleton, Switch } from "../../../components/ds";
import Icon from "../../../components/Icon";
import { openSettings } from "../../../lib/settingsNav";
import { useToast } from "../../../components/toast";
import { errText } from "../../../lib/errText";
import { MarkdownReport } from "../../../lib/reportFormat";
import ReportView from "./ReportView";
import { getStepInsight, type StepInsight } from "../../../api/automation";
import { LedgerView, RunsView, TrendView } from "./StepInsight";

/** 有运行记录的环节，右边分四页：这次的结论 / 走势 / 问题追踪 / 运行记录 */
type View = "report" | "trend" | "ledger" | "runs";
const VIEWS: { key: View; label: string }[] = [
  { key: "report", label: "结论" }, { key: "trend", label: "走势" }, { key: "ledger", label: "问题追踪" }, { key: "runs", label: "运行记录" },
];

export function ago(ts: number): string {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  const day = new Date(); day.setHours(0, 0, 0, 0);
  if (ts * 1000 >= day.getTime()) return `今天 ${hm}`;
  if (ts * 1000 >= day.getTime() - 86400000) return `昨天 ${hm}`;
  return `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

const WEEK = [{ value: -1, label: "每天" }, ...["一", "二", "三", "四", "五", "六"].map((d, i) => ({ value: i + 1, label: `每周${d}` })), { value: 0, label: "每周日" }];

function Settings({ s, onSaved, onClose }: { s: AutoStep; onSaved: (s: AutoStep) => void; onClose: () => void }) {
  const notify = useToast();
  const m = /^(\d+) (\d+) \* \* (\*|[0-6])$/.exec(s.cron || "");
  const lx = /每周(.)\s*(\d\d:\d\d)/.exec(s.when);
  const timed = s.kind === "schedule" || s.id === "lx_advisory" || (s.kind === "custom" && !!m);
  const [at, setAt] = useState(m ? `${m[2].padStart(2, "0")}:${m[1].padStart(2, "0")}` : lx?.[2] || /(\d\d:\d\d)/.exec(s.when)?.[1] || "08:00");
  const [wd, setWd] = useState<number>(m ? (m[3] === "*" ? -1 : Number(m[3])) : lx ? "日一二三四五六".indexOf(lx[1]) : -1);
  const [vals, setVals] = useState<Record<string, string>>(Object.fromEntries((s.params || []).map((p) => [p.key, String(p.value)])));
  const [muted, setMuted] = useState(s.muted || []);
  const [busy, setBusy] = useState(false);
  const custom = s.kind === "schedule" && !!s.cron && !m;      // 用户自己写过复杂的 cron，别拿简单表单把它盖掉

  const save = async () => {
    setBusy(true);
    try {
      const params = Object.fromEntries(Object.entries(vals).map(([k, v]) => [k, Number(v)]));
      onSaved(await configStep(s.id, { ...(timed && !custom ? { at, weekday: wd } : {}), ...(s.params?.length ? { params } : {}) }));
      notify("success", "已保存");
      onClose();
    } catch (e) { notify("error", errText(e, "没有保存成功")); } finally { setBusy(false); }
  };

  return (
    <div className="auto-set">
      {timed && (custom ? <p className="auto-set-hint">时间是你自己写的 cron（<code>{s.cron}</code>），在「自己写的」里改。</p> : (
        <label className="auto-set-row"><span>什么时候跑</span>
          <Select value={wd} onChange={setWd} options={s.id === "lx_advisory" ? WEEK.slice(1) : WEEK} />
          <input type="time" className="auto-time" value={at} onChange={(e) => setAt(e.target.value)} />
        </label>
      ))}
      {(s.params || []).map((p) => (
        <label key={p.key} className="auto-set-row"><span>{p.label}</span>
          <input type="number" className="auto-num-input" min={p.min} max={p.max} value={vals[p.key]}
                 onChange={(e) => setVals((v) => ({ ...v, [p.key]: e.target.value }))} />
          <em>{p.unit}</em>
        </label>
      ))}
      {!!muted.length && (
        <div className="auto-set-muted">
          <span>不再提醒的</span>
          {muted.map((x) => (
            <button key={x.id} type="button" title="点一下恢复提醒" onClick={async () => {
              try { await muteItem(s.id, x.id, "", true); setMuted((l) => l.filter((y) => y.id !== x.id)); }
              catch (e) { notify("error", errText(e, "没有成功")); }
            }}>{x.title || x.id}<Icon name="close" size={11} /></button>
          ))}
        </div>
      )}
      <div className="auto-set-foot">
        <Button kind="primary" size="sm" disabled={busy} onClick={() => void save()}>{busy ? "保存中…" : "保存"}</Button>
        <Button kind="ghost" size="sm" onClick={onClose}>取消</Button>
      </div>
    </div>
  );
}

export default function StepPane({ base, isAdmin, reload, onBack }: {
  base: AutoStep; isAdmin: boolean; reload: () => Promise<void>; onBack: () => void;
}) {
  const notify = useToast();
  const navigate = useNavigate();
  const [s, setS] = useState<AutoStep>(base);
  const [busy, setBusy] = useState("");
  const [setting, setSetting] = useState(false);
  const [view, setView] = useState<View>("report");
  const [insight, setInsight] = useState<StepInsight | null>(null);
  const [runId, setRunId] = useState("");
  const [run, setRun] = useState<AutoRunDetail | null>(null);
  const [live, setLive] = useState<Report | null>(null);
  const [loading, setLoading] = useState(true);
  const wasRunning = useRef(base.running);
  const request = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; request.current++; };
  }, []);
  const liveKind = s.kind === "watch" || (s.kind === "flag" && s.id !== "lx_advisory");

  const refresh = useCallback(async () => {
    const d = await getStep(base.id);
    setS(d);
    return d;
  }, [base.id]);

  /** 打开哪一次：没指定就最近一次**跑完的**。 */
  const show = useCallback(async (id: string) => {
    const seq = ++request.current;
    setRunId(id);
    setRun(null);
    if (!id) return;
    try {
      const next = await getRun(id);
      if (seq === request.current) setRun(next);
    } catch (e) {
      if (seq === request.current) notify("error", errText(e, "读不到这次的结论"));
    }
  }, [notify]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    (async () => {
      try {
        const d = await getStep(base.id);
        if (!alive) return;
        setS(d);
        if (d.kind === "watch" || (d.kind === "flag" && d.id !== "lx_advisory")) {
          const r = isAdmin || d.kind === "watch" ? await getLiveReport(d.id) : null;
          if (alive) setLive(r);
        } else {
          const first = d.runs.find((r) => r.status !== "running");
          if (first && alive && !d.running) await show(first.id);
        }
      } catch (e) { if (alive) notify("error", errText(e, "读不到这个环节")); }
      if (alive) setLoading(false);
    })();
    return () => { alive = false; };
  }, [base.id, isAdmin, notify, show]);

  // 在跑：每 2 秒看一眼进度；跑完自动把新结论翻出来，不用人刷新
  useEffect(() => {
    if (!s.running) return;
    const t = window.setInterval(() => { void refresh().catch(() => undefined); }, 2000);
    return () => window.clearInterval(t);
  }, [s.running, refresh]);
  useEffect(() => {
    if (wasRunning.current && !s.running) {
      void reload();
      if (liveKind) void getLiveReport(s.id).then(setLive).catch(() => undefined);
      else { const f = s.runs.find((r) => r.status !== "running"); if (f) void show(f.id); }
    }
    wasRunning.current = s.running;
  }, [s, liveKind, reload, show]);

  // 走势 / 问题追踪 要跨多次运行算，切过去才取；跑完一次之后作废重取
  useEffect(() => {
    if (view === "report" || view === "runs" || insight) return;
    let alive = true;
    getStepInsight(s.id).then((d) => { if (alive) setInsight(d); })
      .catch((e) => notify("error", errText(e, "读不到这个环节的历史")));
    return () => { alive = false; };
  }, [view, insight, s.id, notify]);
  useEffect(() => { if (!s.running) setInsight(null); }, [s.running, s.runs.length]);

  /** 从走势 / 追踪 / 记录里点某一次：切回「结论」看那一次 */
  const openRun = (id: string) => { if (!id) return; void show(id); setView("report"); };

  const act = async (name: string, fn: () => Promise<AutoStep | unknown>, ok?: string) => {
    setBusy(name);
    const track = name === "run" && !liveKind;
    const previous = s.runs[0]?.id;
    if (track) {
      setView("report");
      setInsight(null);
      await show("");
    }
    try {
      await fn();
      if (!mounted.current) return;
      let d = await refresh();
      // 异步启动可能晚于首次读取，也可能第一次读取时已结束。只翻到新记录。
      if (track) {
        for (let i = 0; i < 10 && (!d.runs[0] || d.runs[0].id === previous); i++) {
          await new Promise((resolve) => window.setTimeout(resolve, 500));
          if (!mounted.current) return;
          d = await refresh();
        }
        const latest = d.runs[0];
        if (!latest || latest.id === previous) {
          notify("warn", "尚未确认新的运行记录，请先核对历史，避免重复触发");
        } else if (latest.status !== "running") await show(latest.id);
      }
      if (d.running) wasRunning.current = true;
      if (ok) notify(name === "stop" ? "info" : "success", ok);
      await reload();
    } catch (e) { notify("error", errText(e, "操作失败")); } finally { setBusy(""); }
  };

  const enabled = s.state !== "off" && s.state !== "stopped";
  const rep = liveKind ? live : run?.report ?? null;
  const patch = (fn: (r: Report) => Report) => {
    if (liveKind) setLive((r) => (r ? fn(r) : r));
    else setRun((r) => (r && r.report ? { ...r, report: fn(r.report) } : r));
  };
  const cur: AutoRun | undefined = s.runs.find((r) => r.id === runId);
  // 有运行记录（定时 / 否词 / 周建议 / 自己写的）才有走势和台账；常驻监控、同步开关只有「现在」
  const deep = !liveKind && s.runs.some((r) => r.status !== "running");
  const canSet = isAdmin && (s.kind === "schedule" || s.id === "lx_advisory" || s.kind === "custom" || !!s.muted?.length);

  return (
    <div className="auto-pane">
      <header className="auto-pane-hd">
        <button type="button" className="auto-back" onClick={onBack} aria-label="返回清单"><Icon name="chev-down" size={16} /></button>
        <div className="auto-pane-t">
          <h2>{s.name}</h2>
          <p>{s.desc}</p>
        </div>
        {s.toggle && isAdmin && (
          <label className="auto-toggle">
            <span>{enabled ? s.when : "未启用"}</span>
            <Switch checked={enabled} disabled={!!busy || (!!s.blocked && !enabled)}
                    onChange={(v) => void act("toggle", () => enableStep(s.id, v), v ? (s.writes ? "已启用，先试运行：工单都停在「待确认」" : `已启用，${s.when}跑`) : "已停用")} />
          </label>
        )}
      </header>

      <div className="auto-bar">
        {isAdmin && (s.running && s.stoppable
          ? <Button icon="stop" disabled={busy === "stop"} onClick={() => void act("stop", () => stopStep(s.id), "已请求停止，请查看运行记录确认结果")}>停止</Button>
          : s.runnable && <Button kind="primary" disabled={loading || !!busy || s.running} onClick={() => void act("run", () => runStep(s.id))}>
              {s.running ? "正在跑…" : busy === "run" ? "启动中…" : enabled ? "立即跑一次" : "先试跑一次"}</Button>)}
        {canSet && <Button icon="settings" onClick={() => setSetting((v) => !v)}>时间和参数</Button>}
        {s.kind === "custom" && <Button kind="ghost" onClick={() => navigate("/automation?new=1")}>编辑 / 删除</Button>}
        {s.link && <Button kind="ghost" onClick={() => navigate(s.link)}>去看<Icon name="arrow-right" size={14} /></Button>}
        <span className="auto-bar-sp" />
        {cur && view === "report" && <span className="auto-when">{s.runs[0]?.id === cur.id ? "最近一次 · " : ""}{ago(cur.at)}{cur.seconds ? ` · 用时 ${cur.seconds < 90 ? `${cur.seconds} 秒` : `${Math.round(cur.seconds / 60)} 分钟`}` : ""}</span>}
      </div>

      {deep && (
        <nav className="auto-views" role="tablist" aria-label="看哪一面">
          {VIEWS.map((v) => (
            <button key={v.key} type="button" role="tab" aria-selected={view === v.key} className={view === v.key ? "on" : ""}
                    onClick={() => setView(v.key)}>
              {v.label}{v.key === "runs" && <em>{s.runs.filter((r) => r.status !== "running").length}</em>}
            </button>
          ))}
        </nav>
      )}

      {setting && <Settings s={s} onSaved={(d) => { setS(d); void reload(); }} onClose={() => setSetting(false)} />}

      {s.blocked && <Notice tone="warn" action={<Button size="sm" onClick={() => openSettings()}>去连接</Button>}>{s.blocked}，这一项才能用。</Notice>}
      {s.note && <Notice>{s.note}</Notice>}

      {s.writes && enabled && isAdmin && (
        <div className="auto-mode">
          <Segmented<"trial" | "normal"> value={s.mode || "trial"} size="sm"
            onChange={(m) => void act("mode", () => setStepMode(s.id, m), m === "normal" ? "已升到正常" : "已回到试运行")}
            options={[{ value: "trial", label: "试运行" }, { value: "normal", label: "正常" }]} />
          <span>{s.mode === "normal" ? "过完护栏和复核后自动确认，仍受领星执行档位约束" : "工单都停在「待确认」，你点了才执行"}</span>
        </div>
      )}

      {s.running && (
        <div className="auto-running" role="status"><i /><span>{s.progress || "正在跑"}</span></div>
      )}

      {!!s.pending_items?.length && (
        <section className="auto-pend">
          <div className="rp-sub">等你确认的工单<em>{s.pending_items.length}</em></div>
          <ul>{s.pending_items.map((p, i) => <li key={i}><Link to={p.link}>{p.title}</Link><span>{ago(p.at)}</span></li>)}</ul>
        </section>
      )}

      {deep && view !== "report" ? (
        view === "runs" ? <RunsView runs={s.runs} current={runId} onOpen={openRun} />
          : !insight ? <Skeleton rows={5} height={20} />
          : !insight.has_runs ? null
          : view === "trend" ? <TrendView trend={insight.trend} health={insight.health} />
          : <LedgerView ledger={insight.ledger} onOpen={openRun} />
      ) : loading || busy === "run" ? <Skeleton rows={5} height={20} /> : rep ? (
        <ReportView rep={rep} text={run?.text} runId={liveKind ? "" : runId} stepId={s.id} stepName={s.name} sessionId={run?.session_id}
                    live={liveKind} isAdmin={isAdmin} onChanged={patch} />
      ) : run ? (
        <div className="rp">
          <div className={"rp-hero is-" + (run.status === "done" ? "ok" : "error")}>
            <h3>{run.headline || RUN_LABEL[run.status] || "结果未确认"}</h3>
            {run.error && run.error !== run.headline && <p className="rp-fix">{run.error}</p>}
          </div>
          {run.text && <details className="rp-body" open><summary>全文</summary><MarkdownReport text={run.text} /></details>}
        </div>
      ) : !s.running && !s.blocked && (
        <div className="auto-none">
          <b>{liveKind ? "启用后这里会显示它的状态" : "还没跑过"}</b>
          {!liveKind && s.runnable && <span>先试跑一次看看有没有用，再决定要不要每天跑。试跑不会启用它。</span>}
        </div>
      )}
      {s.kind === "custom" && s.prompt && <details className="rp-body"><summary>让 Agent 做什么</summary><div className="auto-prompt">{s.prompt}</div></details>}
    </div>
  );
}
