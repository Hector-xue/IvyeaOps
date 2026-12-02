/* 选品分析的小件：数字格式、结论/步骤标签、两种图（走势线、价格带条）。
   图是自绘 SVG/HTML：数据点不多（24~36 个月、5 档价格），不值得为此引图表库。 */
import type { ReactNode } from "react";
import { Pill } from "../../../components/ds";
import type { JobStatus, StepStatus, Verdict } from "../../../api/selection";

export const fmtInt = (v: number | null | undefined) => (v == null ? "—" : Math.round(v).toLocaleString("en-US"));
export const fmtNum = (v: number | null | undefined, d = 2) =>
  v == null ? "—" : v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
export const fmtPct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v.toFixed(d)}%`);
export const fmtMoney = (v: number | null | undefined, cur: string, d = 2) => (v == null ? "—" : `${fmtNum(v, d)} ${cur}`);
export const fmtShort = (v: number | null | undefined) => {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `${(v / 1e3).toFixed(a >= 1e5 ? 0 : 1)}k`;
  return fmtInt(v);
};

export const VERDICT: Record<Verdict, { label: string; tone: "good" | "warn" | "bad" | "neutral" }> = {
  go: { label: "值得立项", tone: "good" },
  caution: { label: "谨慎", tone: "warn" },
  no: { label: "不建议", tone: "bad" },
  insufficient: { label: "数据不足", tone: "neutral" },
};

export function VerdictPill({ verdict }: { verdict: Verdict | null | undefined }) {
  if (!verdict) return null;
  const v = VERDICT[verdict];
  return <Pill tone={v.tone} dot>{v.label}</Pill>;
}

const JOB_STATUS: Record<JobStatus, { label: string; tone: "info" | "good" | "bad" | "neutral" | "warn" }> = {
  queued: { label: "排队中", tone: "neutral" },
  running: { label: "评估中", tone: "info" },
  done: { label: "完成", tone: "good" },
  failed: { label: "失败", tone: "bad" },
  cancelled: { label: "已取消", tone: "neutral" },
};

export function JobStatusPill({ status }: { status: JobStatus }) {
  const s = JOB_STATUS[status] ?? JOB_STATUS.queued;
  return <Pill tone={s.tone} dot={status === "running"}>{s.label}</Pill>;
}

export const STEP_ZH: Record<StepStatus, string> = {
  pending: "等待", running: "进行中", ok: "完成", partial: "部分取到", nodata: "没取到", error: "出错", skipped: "跳过",
};

/** 分数 → 色调：和结论阈值一致（≥70 好、≥50 一般、其余差）。 */
export const scoreTone = (s: number | null | undefined): "good" | "warn" | "bad" | "brand" =>
  s == null ? "brand" : s >= 70 ? "good" : s >= 50 ? "warn" : "bad";

/** 走势线：points 按时间排好。横轴只标首、中、尾，悬停每个点有原值。 */
export function TrendLine({ points, height = 132, unit = "", highlight }: {
  points: { label: string; value: number }[]; height?: number; unit?: string;
  /** 要高亮的月份（1~12），比如旺季 */
  highlight?: number[];
}) {
  if (points.length < 2) return <div className="sel-chart-empty">数据点不够，画不出走势</div>;
  const W = 600, H = height, pad = 6;
  const vals = points.map((p) => p.value);
  const max = Math.max(...vals), min = Math.min(0, ...vals);
  const x = (i: number) => pad + (i * (W - pad * 2)) / (points.length - 1);
  const y = (v: number) => H - pad - ((v - min) / (max - min || 1)) * (H - pad * 2);
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(" ");
  const area = `${line} L${x(points.length - 1).toFixed(1)},${H - pad} L${x(0).toFixed(1)},${H - pad} Z`;
  const mid = Math.floor((points.length - 1) / 2);
  const hl = new Set(highlight ?? []);
  return (
    <figure className="sel-trend">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="走势">
        {points.map((p, i) => {
          const m = Number(p.label.slice(5, 7));
          return hl.has(m) ? (
            <rect key={"h" + i} className="sel-trend-peak" x={x(i) - (W - pad * 2) / (points.length - 1) / 2} y={0}
                  width={(W - pad * 2) / (points.length - 1)} height={H} />
          ) : null;
        })}
        <path className="sel-trend-area" d={area} />
        <path className="sel-trend-line" d={line} vectorEffect="non-scaling-stroke" />
        {points.map((p, i) => (
          <rect key={i} className="sel-trend-hit" x={x(i) - 6} y={0} width={12} height={H}>
            <title>{`${p.label}：${fmtInt(p.value)}${unit}`}</title>
          </rect>
        ))}
      </svg>
      <figcaption>
        <span>{points[0].label}</span>
        <span>{points[mid].label}</span>
        <span>{points[points.length - 1].label}</span>
      </figcaption>
    </figure>
  );
}

/** 横条：一行一个标签 + 条 + 右侧数字。用于价格带、痛点负面率这类「谁占得多」。 */
export function HBars({ rows, max }: {
  rows: { key: string; label: ReactNode; value: number | null; text: ReactNode; sub?: ReactNode; on?: boolean; tone?: string }[];
  max?: number;
}) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.value ?? 0));
  return (
    <div className="sel-hbars">
      {rows.map((r) => (
        <div key={r.key} className={"sel-hbar" + (r.on ? " on" : "")}>
          <span className="sel-hbar-label">{r.label}</span>
          <span className="sel-hbar-track">
            <i className={r.tone ? "is-" + r.tone : ""} style={{ width: `${Math.max(0, Math.min(100, ((r.value ?? 0) / top) * 100))}%` }} />
          </span>
          <span className="sel-hbar-val dsx-num">{r.text}</span>
          {r.sub != null && <span className="sel-hbar-sub">{r.sub}</span>}
        </div>
      ))}
    </div>
  );
}

/** 9 步进度点：完成实心、进行中跳动、出错红、跳过空心。 */
export function StepDots({ steps }: { steps: { key: string; title: string; status: StepStatus; note: string }[] }) {
  return (
    <span className="sel-dots">
      {steps.map((s) => (
        <i key={s.key} className={"is-" + s.status} title={`${s.title}：${STEP_ZH[s.status]}${s.note ? " · " + s.note : ""}`} />
      ))}
    </span>
  );
}
