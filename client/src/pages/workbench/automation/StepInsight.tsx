/**
 * 一个环节「往深里看」的三页：走势 / 问题追踪 / 运行记录（数据：GET /automation/steps/{id}/insight）。
 *
 * 以前一个环节只看得到最近一次的结论；可每次运行的报告都存着、条目又有稳定编号，
 * 于是「这件事第几次出现、哪天开始、什么时候没了」「最近是越来越多还是越来越少」「跑得稳不稳」都算得出来
 * （后端 services/automation_insight.py，ADR-0077）。
 */
import type { AutoRun, Health, Ledger, LedgerRow, TrendPoint } from "../../../api/automation";
import { EmptyState } from "../../../components/ds";
import RunBars from "./RunBars";
import { VerdictMark } from "./ReportView";
import { ago } from "./StepPane";

const LEVEL = { high: "高", mid: "中", low: "低" } as const;
const VERDICT_WORD = { act: "要处理", ok: "没问题", nodata: "没数据", error: "没跑成" } as const;
const STATUS_WORD: Record<string, string> = { done: "跑完", error: "失败", skipped: "跳过", stopped: "停掉", running: "在跑" };
const TRIGGER_WORD: Record<string, string> = { scheduled: "定时", manual: "手动", trial: "试跑" };

function day(ts: number): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

function secs(n?: number | null): string {
  if (!n) return "—";
  return n < 90 ? `${n} 秒` : `${Math.round(n / 60)} 分钟`;
}

/** 走势：每次几条、新几条、没了几条；上面四个数说跑得稳不稳。 */
export function TrendView({ trend, health }: { trend: TrendPoint[]; health: Health }) {
  if (!trend.length) return <EmptyState title="还没有跑完的记录" desc="跑过几次之后，这里能看出问题是越来越多还是越来越少。" />;
  const last = trend[trend.length - 1];
  const first = trend[0];
  const judged = trend.filter((p) => p.verdict === "act" || p.verdict === "ok");
  const delta = judged.length >= 2 ? judged[judged.length - 1].count - judged[0].count : null;
  return (
    <div className="ai-trend">
      <div className="ai-kpis">
        <div><span>跑了</span><b>{health.runs}<small> 次</small></b></div>
        <div><span>成功率</span><b className={health.success_rate !== null && health.success_rate < 0.8 ? "is-bad" : ""}>
          {health.success_rate === null ? "—" : `${Math.round(health.success_rate * 100)}%`}</b></div>
        <div><span>平均用时</span><b>{secs(health.avg_seconds)}</b></div>
        <div><span>问题数变化</span><b className={delta && delta > 0 ? "is-bad" : delta && delta < 0 ? "is-good" : ""}>
          {delta === null ? "—" : delta > 0 ? `+${delta}` : String(delta)}</b>
          {delta !== null && <em>{day(judged[0].at)} → {day(judged[judged.length - 1].at)}</em>}</div>
      </div>
      {health.fail_streak >= 2 && (
        <p className="ai-warn">已经连着 {health.fail_streak} 次没跑成：{health.last_error?.message || "看看运行记录里的报错"}</p>
      )}
      <figure className="ai-chart">
        <RunBars height={88} bar={Math.max(6, Math.min(22, Math.floor(560 / trend.length) - 4))} gap={4}
                 points={trend.map((p) => ({ count: p.count, verdict: p.verdict,
                   title: `${ago(p.at)} · ${VERDICT_WORD[p.verdict]} · ${p.count} 条${p.new ? `（新 ${p.new}）` : ""}${p.gone ? `，没了 ${p.gone}` : ""}` }))} />
        <figcaption><span>{day(first.at)}</span><span className="ai-legend">
          <i className="rb-act" />要处理<i className="rb-ok" />没问题<i className="rb-error" />没跑成</span><span>{day(last.at)}</span></figcaption>
      </figure>
      <table className="ai-tbl">
        <thead><tr><th>时间</th><th>结论</th><th className="num">条数</th><th className="num">新出现</th><th className="num">没了</th></tr></thead>
        <tbody>
          {[...trend].reverse().slice(0, 10).map((p) => (
            <tr key={p.id}>
              <td>{ago(p.at)}</td>
              <td><VerdictMark v={p.verdict} /></td>
              <td className="num">{p.verdict === "error" ? "—" : p.count}</td>
              <td className="num">{p.new ? `+${p.new}` : "—"}</td>
              <td className="num">{p.gone ? `−${p.gone}` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function LedgerItem({ e, onOpen }: { e: LedgerRow; onOpen: (runId: string) => void }) {
  const resolved = e.resolved_at !== undefined;
  const old = !resolved && (e.streak || 0) >= 3;
  return (
    <li>
      <button type="button" onClick={() => onOpen(e.run_id)} title="打开它最后一次出现的那份结论">
        <i className={"ai-lv is-" + e.level}>{LEVEL[e.level]}</i>
        <span className="ai-led-main">
          <b>{e.title}</b>
          <span className="ai-led-meta">
            {resolved
              ? <>{day(e.resolved_at!)} 没再出现 · 之前出现 {e.times} 次（{day(e.first_at)} 起）</>
              : <>{day(e.first_at)} 第一次出现 · 共 {e.times} 次{(e.streak || 0) > 1 ? ` · 连着 ${e.streak} 次` : ""}</>}
          </span>
        </span>
        {old && <em className="ai-old">老问题</em>}
        {!resolved && e.streak === 1 && e.times === 1 && <em className="ai-new">新</em>}
      </button>
    </li>
  );
}

/** 问题追踪：还开着的（连着越多越该处理）+ 已经没了的。 */
export function LedgerView({ ledger, onOpen }: { ledger: Ledger; onOpen: (runId: string) => void }) {
  if (!ledger.runs) return <EmptyState title="还没有可追踪的记录" desc="跑出过结论之后，同一个问题每次出现都会串在这里：哪天开始、出现几次、什么时候没了。" />;
  return (
    <div className="ai-ledger">
      <p className="ai-led-sum">
        统计了最近 <b>{ledger.runs}</b> 次（{day(ledger.since || 0)} 起）：还开着 <b>{ledger.open.length}</b> 条，
        已经没了 <b>{ledger.resolved_total ?? ledger.resolved.length}</b> 条{ledger.muted ? `，${ledger.muted} 条设了不再提醒` : ""}。
        没跑成、没数据的那几次不算「没了」。
      </p>
      {ledger.open.length > 0 ? (
        <section><h4>还开着</h4><ul className="ai-led">{ledger.open.map((e) => <LedgerItem key={e.id} e={e} onOpen={onOpen} />)}</ul></section>
      ) : <p className="ai-led-clear">最近一次没有要处理的。</p>}
      {ledger.resolved.length > 0 && (
        <section><h4>已经没了</h4><ul className="ai-led is-resolved">{ledger.resolved.map((e) => <LedgerItem key={e.id} e={e} onOpen={onOpen} />)}</ul></section>
      )}
    </div>
  );
}

/** 运行记录：每次一行，点开看那一次的结论。 */
export function RunsView({ runs, current, onOpen }: { runs: AutoRun[]; current: string; onOpen: (runId: string) => void }) {
  const rows = runs.filter((r) => r.status !== "running");
  if (!rows.length) return <EmptyState title="还没有运行记录" />;
  return (
    <table className="ai-tbl ai-runs">
      <thead><tr><th>时间</th><th>方式</th><th>状态</th><th className="num">用时</th><th>结论</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id} className={r.id === current ? "on" : ""} onClick={() => onOpen(r.id)} tabIndex={0}
              onKeyDown={(e) => { if (e.key === "Enter") onOpen(r.id); }}>
            <td>{ago(r.at)}</td>
            <td>{TRIGGER_WORD[r.trigger || ""] || r.trigger || "—"}</td>
            <td><span className={"ai-st is-" + r.status}>{STATUS_WORD[r.status] || r.status}</span></td>
            <td className="num">{secs(r.seconds)}</td>
            <td className="ai-runs-h">{r.headline || "（老记录，点开看全文）"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
