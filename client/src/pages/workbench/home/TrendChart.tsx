/**
 * 趋势图（界面规范 v2 · 图表）。纯 SVG + 一个绝对定位的提示框，无外部依赖。
 *
 * 规范（docs/design-system.md §6）：
 *   - **只有一条 Y 轴。** 量纲不同的指标拆成两张并排小图（见 TrendPair）。
 *     `axis: "right"` 这个旧参数仍然接受，但不再画第二条轴 —— 双轴会让两条线的
 *     相对高低变成作图人随手选的比例尺，读图的人会被误导。
 *   - 颜色按固定顺序取 `--ds-series-1…4`（dataviz 校验器验证过色盲可区分），
 *     上一期用 `--ds-series-prev` 灰色虚线。文字一律用文字色，不用系列色。
 *   - 单系列不放图例（标题已经说明了是什么）；≥2 个系列才放。
 *   - 网格只留极浅的横线；坐标文字 12px 浅色；线宽 2px；悬停有竖线 + 提示框。
 */
import { useEffect, useMemo, useRef, useState } from "react";

export interface TrendSeries {
  name: string;
  /** 不传就按出现顺序取系列色。 */
  color?: string;
  points: { day: string; value: number }[];
  fmt?: (n: number) => string;
  /** @deprecated 不再画第二条轴；保留只为不破坏老调用方。 */
  axis?: "left" | "right";
  /** 面积填充。默认只给第一条系列。 */
  area?: boolean;
  /** 虚线（对比上一期用）。 */
  dashed?: boolean;
}

/** 当前主题下第 i 个系列色（0 起）。SVG 属性吃不了 var()，所以取算好的值。 */
export function seriesColor(i: number): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(`--ds-series-${(i % 4) + 1}`).trim();
  return v || ["#4f7a35", "#2f6fb5", "#d9792b", "#7a5bc7"][i % 4];
}
export function prevColor(): string {
  return getComputedStyle(document.documentElement).getPropertyValue("--ds-series-prev").trim() || "#9aa394";
}

const WD = ["日", "一", "二", "三", "四", "五", "六"];
const weekday = (day: string) => (day.length >= 10 ? WD[new Date(day + "T00:00:00").getDay()] : "");

/**
 * 单调三次曲线（Fritsch–Carlson）。原来的 Catmull-Rom 会在陡升陡降处「冲过头」——
 * 销量从 0 跳到 500 时，曲线先往 0 以下拐一下，读图的人会以为那天是负数。
 * 单调插值保证两点之间的曲线不超出两点的值域。
 */
function smoothPath(pts: { x: number; y: number }[]): string {
  const n = pts.length;
  if (n === 0) return "";
  if (n === 1) return `M ${pts[0].x},${pts[0].y}`;
  if (n === 2) return `M ${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)} L ${pts[1].x.toFixed(1)},${pts[1].y.toFixed(1)}`;
  const dx: number[] = [], m: number[] = [];
  for (let i = 0; i < n - 1; i++) {
    dx.push(pts[i + 1].x - pts[i].x);
    m.push(dx[i] === 0 ? 0 : (pts[i + 1].y - pts[i].y) / dx[i]);
  }
  const t: number[] = [m[0]];
  for (let i = 1; i < n - 1; i++) {
    if (m[i - 1] * m[i] <= 0) t.push(0);
    else {
      const w1 = 2 * dx[i] + dx[i - 1], w2 = dx[i] + 2 * dx[i - 1];
      t.push((w1 + w2) / (w1 / m[i - 1] + w2 / m[i]));
    }
  }
  t.push(m[n - 2]);
  let d = `M ${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C ${(pts[i].x + h).toFixed(1)},${(pts[i].y + t[i] * h).toFixed(1)} ${(pts[i + 1].x - h).toFixed(1)},${(pts[i + 1].y - t[i + 1] * h).toFixed(1)} ${pts[i + 1].x.toFixed(1)},${pts[i + 1].y.toFixed(1)}`;
  }
  return d;
}

/**
 * 坐标刻度：**一条轴用同一种写法**（不能顶格写「2万」、下面写「15,000」）。
 * 量级由整条轴的最大刻度决定：十万以内写全数（20,000），以上用「万 / 亿」。
 */
const trim0 = (x: string) => (x.includes(".") ? x.replace(/0+$/, "").replace(/\.$/, "") : x);
export function axisFormatter(max: number): (v: number) => string {
  const a = Math.abs(max);
  if (a >= 1e9) return (v) => (v === 0 ? "0" : trim0((v / 1e8).toFixed(1)) + "亿");
  if (a >= 1e5) return (v) => (v === 0 ? "0" : trim0((v / 1e4).toFixed(a >= 1e6 ? 0 : 1)) + "万");
  if (a > 0 && a < 1) return (v) => trim0(v.toFixed(2));
  if (a < 10) return (v) => trim0(v.toFixed(1));
  return (v) => Math.round(v).toLocaleString("en-US");
}
export const sn = (v: number) => axisFormatter(v)(v);

/** 把最大值抬到一个「好看」的整数刻度（1 / 2 / 2.5 / 5 × 10^n），4 格。 */
function niceMax(v: number): number {
  if (!(v > 0)) return 1;
  const raw = v / 4;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) || 10 * p;
  return step * 4;
}

// 任意 x 处的值：在相邻两点之间线性插值，让提示框和画出来的曲线对得上。
function interpAt(raw: { x: number; y: number; v: number }[], x: number) {
  if (raw.length === 0) return null;
  const pts = [...raw].sort((a, b) => a.x - b.x);
  const n = pts.length;
  if (x < pts[0].x - 0.5 || x > pts[n - 1].x + 0.5) return null;
  if (x <= pts[0].x) return { v: pts[0].v, y: pts[0].y };
  if (x >= pts[n - 1].x) return { v: pts[n - 1].v, y: pts[n - 1].y };
  for (let i = 0; i < n - 1; i++) {
    const a = pts[i], b = pts[i + 1];
    if (x >= a.x && x <= b.x) {
      const t = b.x === a.x ? 0 : (x - a.x) / (b.x - a.x);
      return { v: a.v + (b.v - a.v) * t, y: a.y + (b.y - a.y) * t };
    }
  }
  return { v: pts[n - 1].v, y: pts[n - 1].y };
}

export default function TrendChart({ series, height: heightProp = 220, legend = true, axisFmt, fill }: {
  series: TrendSeries[]; height?: number;
  /** 撑满父容器的高度（指标面板里，左列多高图就多高）。height 当最小值。 */
  fill?: boolean;
  /** 外层自己画图例（比如指标面板）时关掉。 */
  legend?: boolean;
  /** 纵轴刻度格式。默认按数量级自动（见 sn）。 */
  axisFmt?: (n: number) => string;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(560);
  const [fillH, setFillH] = useState(0);
  useEffect(() => {
    if (!fill) return;
    const parent = wrapRef.current?.parentElement;
    if (!parent) return;
    const ro = new ResizeObserver((es) => { const h = es[0]?.contentRect.height; if (h && h > 0) setFillH(Math.round(h)); });
    ro.observe(parent);
    return () => ro.disconnect();
  }, [fill]);
  const height = fill ? Math.max(heightProp, fillH - (legend && series.length >= 2 ? 28 : 0)) : heightProp;
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((es) => { const cw = es[0]?.contentRect.width; if (cw && cw > 0) setW(Math.round(cw)); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // 颜色：调用方没给就按出现顺序取系列色；虚线系列（上一期）固定灰色。
  const colored = useMemo(() => {
    let k = 0;
    return series.map((s) => ({ ...s, color: s.color || (s.dashed ? prevColor() : seriesColor(k++)) }));
  }, [series]);

  const days = useMemo(() => {
    const set = new Set<string>();
    for (const s of colored) for (const p of s.points) set.add(p.day);
    return [...set].sort();
  }, [colored]);

  const R = 12, T = 10, B = 26;
  const n = days.length;
  const xAt = (i: number) => (n <= 1 ? L + PW / 2 : L + (i / (n - 1)) * PW);
  const dayIndex = new Map(days.map((d, i) => [d, i]));

  const dataMax = Math.max(0, ...colored.flatMap((s) => s.points.map((p) => p.value)));
  const max = niceMax(dataMax);
  // 整段全是 0：niceMax 兜底成 1，会标出「¥0.25 / ¥0.50」这种没意义的刻度 —— 只标 0，网格线照画
  const allZero = !(dataMax > 0);
  const fmtAxis = colored[0]?.fmt;
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  // 刻度写法：调用方给了就用；量级很小（比率、单价）用系列自己的格式；其余按整条轴统一
  const tickFmt = axisFmt ?? (fmtAxis && max < 1000 ? fmtAxis : axisFormatter(max));
  const tickLabels = ticks.map((t) => (t === 0 ? "0" : allZero ? "" : tickFmt(max * t)));
  // 左边距按最长的刻度字宽算（11.5px Inter 约 6.6px 一个字），不再写死 44 把「15,000」截掉
  const L = Math.max(30, Math.ceil(Math.max(...tickLabels.map((x) => [...x].reduce((a, ch) => a + (/[\u4e00-\u9fff]/.test(ch) ? 11.5 : 6.6), 0)))) + 12);
  const PW = Math.max(10, w - L - R), PH = height - T - B;
  const yOf = (v: number) => T + PH - (v / max) * PH;

  const rendered = colored.map((s, si) => ({
    s, si,
    pts: s.points.filter((p) => dayIndex.has(p.day))
      .map((p) => ({ x: xAt(dayIndex.get(p.day)!), y: yOf(p.value), v: p.value, day: p.day })),
  }));

  const step = Math.max(1, Math.ceil(n / (w < 420 ? 4 : 7)));
  // 末尾那个刻度总要画（最新一天）；按像素算让位：离它不到一个日期宽（「11-01」约 34px，居中对齐再留空隙）的等距刻度不画，
  // 窄屏上按格数算会让「05-01」「11-01」叠在一起
  const xLabels = days.map((d, i) => ({ i, d }))
    .filter(({ i }) => i === n - 1 || (i % step === 0 && xAt(n - 1) - xAt(i) >= 58));

  const onMove = (clientX: number) => {
    const el = wrapRef.current;
    if (!el || n === 0) return;
    const rect = el.getBoundingClientRect();
    const px = ((clientX - rect.left) / rect.width) * w;
    const i = Math.round(((px - L) / PW) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  };

  const hoverDay = hover != null ? days[hover] : null;
  const hoverX = hover != null ? xAt(hover) : 0;
  const tipLeftPct = hover != null ? (hoverX / w) * 100 : 0;

  return (
    <div className="trendc" ref={wrapRef} style={{ position: "relative" }}>
      {legend && colored.length >= 2 && (
        <div className="lc-legend">
          {colored.map((s) => (
            <span key={s.name} className="lc-legend-item">
              <i className={"lc-dot" + (s.dashed ? " dashed" : "")} style={{ background: s.dashed ? "transparent" : s.color, borderColor: s.color }} />
              {s.name}
            </span>
          ))}
        </div>
      )}
      {n === 0 ? (
        <div className="lc-empty">暂无数据</div>
      ) : (
        <svg width="100%" height={height} viewBox={`0 0 ${w} ${height}`} className="lc-svg"
          onMouseMove={(e) => onMove(e.clientX)} onMouseLeave={() => setHover(null)}
          onTouchStart={(e) => onMove(e.touches[0].clientX)} onTouchMove={(e) => onMove(e.touches[0].clientX)}>
          <defs>
            {rendered.map(({ s, si }) => (
              <linearGradient key={si} id={`tcg${si}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={s.color} stopOpacity="0.14" />
                <stop offset="100%" stopColor={s.color} stopOpacity="0" />
              </linearGradient>
            ))}
          </defs>

          {ticks.map((t, i) => {
            const y = T + PH - t * PH;
            return (
              <g key={i}>
                <line x1={L} x2={L + PW} y1={y} y2={y} stroke="var(--ds-grid, var(--b))" strokeWidth="1" />
                <text x={L - 8} y={y + 4} className="lc-axis" textAnchor="end">
                  {tickLabels[i]}
                </text>
              </g>
            );
          })}

          {rendered.map(({ s, si, pts }) => {
            if (pts.length === 0) return null;
            const line = smoothPath(pts);
            const showArea = (s.area ?? si === 0) && !s.dashed && pts.length > 1;
            const area = showArea ? `${line} L ${pts[pts.length - 1].x.toFixed(1)},${T + PH} L ${pts[0].x.toFixed(1)},${T + PH} Z` : "";
            return (
              <g key={si}>
                {area && <path d={area} fill={`url(#tcg${si})`} stroke="none" />}
                <path d={line} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round"
                      strokeDasharray={s.dashed ? "5 4" : undefined} />
              </g>
            );
          })}

          {/* 主系列末端落点：告诉读图的人「最新在这儿」。悬停时让位给悬停点。 */}
          {hover == null && rendered[0] && rendered[0].pts.length > 1 && !rendered[0].s.dashed && (() => {
            const last = rendered[0].pts[rendered[0].pts.length - 1];
            return (
              <g className="lc-last">
                <circle cx={last.x} cy={last.y} r="7" fill={rendered[0].s.color} fillOpacity="0.14" />
                <circle cx={last.x} cy={last.y} r="3.5" fill={rendered[0].s.color} stroke="var(--ds-card, #fff)" strokeWidth="1.5" />
              </g>
            );
          })()}

          {hover != null && (
            <g>
              <line x1={hoverX} x2={hoverX} y1={T} y2={T + PH} stroke="var(--t3)" strokeWidth="1" strokeOpacity="0.55" strokeDasharray="3 3" />
              {rendered.map(({ s, si, pts }) => {
                const ip = interpAt(pts, hoverX);
                return ip ? <circle key={si} cx={hoverX} cy={ip.y} r="4" fill={s.color} stroke="var(--ds-card, #fff)" strokeWidth="2" /> : null;
              })}
            </g>
          )}

          {xLabels.map(({ i, d }) => (
            <text key={i} x={xAt(i)} y={height - 6} className="lc-axis"
                  textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
              {d.length >= 10 ? d.slice(5) : d}
            </text>
          ))}
        </svg>
      )}

      {hover != null && hoverDay && (
        <div className="trendc-tip" style={{ left: `${tipLeftPct}%`, transform: `translateX(${tipLeftPct > 60 ? "calc(-100% - 12px)" : "12px"})` }}>
          <div className="trendc-tip-date">{hoverDay}{weekday(hoverDay) ? ` 周${weekday(hoverDay)}` : ""}</div>
          {rendered.map(({ s, si, pts }) => {
            const ip = interpAt(pts, hoverX);
            return (
              <div key={si} className="trendc-tip-row">
                <i className={"lc-dot" + (s.dashed ? " dashed" : "")} style={{ background: s.dashed ? "transparent" : s.color, borderColor: s.color }} />
                <span className="trendc-tip-name">{s.name}</span>
                <b className="trendc-tip-val">{ip ? (s.fmt ? s.fmt(ip.v) : sn(ip.v)) : "—"}</b>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/**
 * 两个量纲不同的指标：并排两张小图，各自一条 Y 轴（代替双轴图）。
 * 窄屏自动上下排。
 */
export function TrendPair({ left, right, height = 200 }: {
  left: { title: string; series: TrendSeries[] };
  right: { title: string; series: TrendSeries[] };
  height?: number;
}) {
  return (
    <div className="trend-pair">
      {[left, right].map((c, i) => (
        <div key={i} className="trend-pair-cell">
          <div className="trend-pair-title">{c.title}</div>
          {/* 单系列小图一律用第一系列色（两张图画的是不同指标，不需要用颜色区分身份）；
              多系列时右图从第二色起排，避免和左图的主线同色被误读成同一个东西。 */}
          <TrendChart series={c.series.map((s, k) => ({ ...s, color: s.color || seriesColor(c.series.length === 1 ? 0 : i === 0 ? k : k + 1) }))} height={height} />
        </div>
      ))}
    </div>
  );
}
