/**
 * 板块结果卡片：一张表，能画图的多一个「图」视图。
 *
 * 数据由 ops 生成（services/capabilities/cards.py），只含字段含义确定的列。模型看不到
 * 这张卡，所以回答里不会把整张表再抄一遍。
 *
 * 图的取舍（docs/design-system.md §6）：一条 Y 轴、单系列、不放图例（标题就是指标名）；
 * 时间序列用全站同一个 TrendChart，比大小用横条。表格永远在 —— 图上读不出的精确值去表里看。
 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { ResultCardData } from "../../api/ivyeaAgent";
import TrendChart from "../TrendChart";
import Icon from "../Icon";

type Col = ResultCardData["columns"][number];
const FOLD = 6;
const BARS = 10;
const NUMERIC = new Set(["int", "num", "money", "pct"]);

function fmt(v: any, f: Col["fmt"], currency: string): string {
  if (v === null || v === undefined || v === "") return "—";
  if (NUMERIC.has(f) && (typeof v === "boolean" || !String(v).trim() || !Number.isFinite(Number(v)))) return "—";
  if (f === "pct") return `${(Number(v) * 100).toFixed(1)}%`;
  if (f === "int") return Math.round(Number(v)).toLocaleString("en-US");
  if (f === "num") return Number(v).toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (f === "money") {
    const n = Number(v);
    if (!/^[A-Z]{3}$/.test(currency)) return n.toLocaleString("en-US", {maximumFractionDigits: 8}) + " 币种待核实";
    const places = new Intl.NumberFormat("en-US", {style:"currency", currency}).resolvedOptions().maximumFractionDigits;
    return n.toLocaleString("en-US", {minimumFractionDigits:places, maximumFractionDigits:places}) + " " + currency;
  }
  if (f === "time") {
    const d = new Date(Number(v) * (Number(v) < 1e12 ? 1000 : 1));
    return Number(v) > 0 && !Number.isNaN(d.getTime())
      ? `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`
      : "—";
  }
  return String(v);
}

function Bars({ card, metric }: { card: ResultCardData; metric: Col }) {
  const x = card.chart!.x;
  const rows = useMemo(() => [...card.rows]
    .filter((r) => Number.isFinite(r[metric.key]))
    .sort((a, b) => b[metric.key] - a[metric.key]).slice(0, BARS), [card.rows, metric.key]);
  const max = Math.max(0, ...rows.map((r) => r[metric.key]));
  const min = Math.min(0, ...rows.map((r) => r[metric.key]));
  const span = max - min || 1;
  return (
    <div className="rc-bars" role="img" aria-label={`${card.title}：${metric.label}前 ${rows.length}`}>
      {rows.map((r, i) => {
        const v = r[metric.key] as number;
        const text = fmt(v, metric.fmt, card.currency || r.currency || "");
        return (
          <div className="rc-bar" key={i} tabIndex={0} title={`${r[x]}：${text}`}>
            <span className="rc-bar-name">{String(r[x] ?? "")}</span>
            <span className="rc-bar-track">
              <i className={v < 0 ? "neg" : ""}
                 style={{ left: `${((Math.min(0, v) - min) / span) * 100}%`, width: `${(Math.abs(v) / span) * 100}%` }} />
            </span>
            <span className="rc-bar-val dsx-num">{text}</span>
          </div>
        );
      })}
    </div>
  );
}

export default function ResultCard({ card }: { card: ResultCardData }) {
  const chartCols = useMemo(() => (card.chart?.y || [])
    .map((k) => card.columns.find((c) => c.key === k)).filter(c => c && (c.fmt !== "money" || !!card.currency && card.rows.every(r=>!r.currency || r.currency===card.currency))) as Col[], [card]);
  // 时间序列默认看图，其余默认看表
  const [view, setView] = useState<"table" | "chart">(card.chart?.type === "line" && chartCols.length ? "chart" : "table");
  const [metric, setMetric] = useState(chartCols[0]?.key || "");
  const [open, setOpen] = useState(false);
  const cur = chartCols.find((c) => c.key === metric) || chartCols[0];
  const isLine = card.chart?.type === "line";
  // 时间序列的表从最近一天往前看
  const tableRows = useMemo(() => (isLine ? [...card.rows].reverse() : card.rows), [isLine, card.rows]);
  const shown = open ? tableRows.slice(0, 60) : tableRows.slice(0, FOLD);
  if (!card.columns?.length || !card.rows?.length) return null;

  return (
    <section className="rc" aria-label={card.title}>
      <header className="rc-hd">
        <b>{card.title}</b>
        <span className="rc-n">{card.total} 行</span>
        <span className="rc-sp" />
        {!!chartCols.length && (
          <span className="rc-seg" role="tablist">
            {(["chart", "table"] as const).map((v) => (
              <button key={v} type="button" role="tab" aria-selected={view === v}
                      className={view === v ? "on" : ""} onClick={() => setView(v)}>{v === "chart" ? "图" : "表"}</button>
            ))}
          </span>
        )}
        {!!card.page && <Link className="rc-go" to={card.page} title="打开对应页面">打开 <Icon name="external" size={12} /></Link>}
      </header>

      {view === "chart" && cur ? (
        <div className="rc-chart">
          {chartCols.length > 1
            ? <div className="rc-metrics">{chartCols.map((c) => (
                <button key={c.key} type="button" className={c.key === cur.key ? "on" : ""} onClick={() => setMetric(c.key)}>{c.label}</button>
              ))}</div>
            : <div className="rc-metric-name">{cur.label}</div>}
          {isLine
            ? <TrendChart observedDays={card.rows.map(r=>String(r[card.chart!.x]))} height={190} legend={false} series={[{
                name: cur.label, area: true, fmt: (n) => fmt(n, cur.fmt, card.currency || ""),
                points: card.rows.filter((r) => Number.isFinite(r[cur.key]))
                  .map((r) => ({ day: String(r[card.chart!.x]), value: r[cur.key] as number })),
              }]} />
            : <Bars card={card} metric={cur} />}
        </div>
      ) : (
        <div className="rc-tw">
          <table className="rc-t">
            <thead><tr>{card.columns.map((c) => (
              <th key={c.key} className={NUMERIC.has(c.fmt) ? "num" : ""}>{c.fmt === "img" ? "" : c.label}</th>
            ))}</tr></thead>
            <tbody>{shown.map((r, i) => (
              <tr key={i}>{card.columns.map((c) => (
                <td key={c.key} className={(NUMERIC.has(c.fmt) ? "num" : "") + (c.fmt === "text" ? " txt" : "")}
                    title={c.fmt === "text" ? String(r[c.key] ?? "") : undefined}>
                  {c.fmt === "img"
                    ? (r[c.key] ? <img src={r[c.key]} alt="" loading="lazy" referrerPolicy="no-referrer"
                                       onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} /> : null)
                    : fmt(r[c.key], c.fmt, String(r.currency || card.currency || ""))}
                </td>
              ))}</tr>
            ))}</tbody>
          </table>
        </div>
      )}

      {(view === "table" && tableRows.length > FOLD) || (!!card.currency && card.columns.some((c) => c.fmt === "money")) ? (
        <footer className="rc-ft">
          {view === "table" && tableRows.length > FOLD && (
            <button type="button" onClick={() => setOpen((o) => !o)}>
              {open ? "收起" : `展开 ${Math.min(tableRows.length, 60)} 行`}
            </button>
          )}
          {open && card.total > Math.min(tableRows.length, 60) && view === "table" && <span>其余在对应页面看</span>}
          <span className="rc-sp" />
          {!!card.currency && card.columns.some((c) => c.fmt === "money") && <span>金额单位 {card.currency}</span>}
        </footer>
      ) : null}
    </section>
  );
}
