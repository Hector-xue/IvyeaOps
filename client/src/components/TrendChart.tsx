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
 *
 * v4.1（参照 HeliumOS 的仪表盘）：
 *   - `kind: "bar"`：累计类的量（销售额、订单、花费、毛利）用柱。柱宽 <= 20px（槽宽的 55%）、
 *     顶端 4px 圆角、根部方角、相邻柱之间至少 2px 空隙 —— dataviz 规范的柱规格。
 *     只有第一条实线系列画成柱，虚线（上一期）仍是线，叠在柱上对照。
 *   - 有负数时轴自动下探，0 处画一条深一档的基线；负数柱用 --viz-neg（珊瑚红）往下长，
 *     正负靠方向和颜色双重编码，不只靠颜色。
 *   - 颜色一律传 CSS 变量（var(--viz-sales) 这类）并用 style 上色：切主题时立即跟着变，
 *     不用等组件重渲染。
 */
import { useEffect, useId, useMemo, useRef, useState } from "react";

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
  /** 负数部分换成 --viz-neg（利润这类有正负含义的量）。默认 true。 */
  signed?: boolean;
  /** 柱图里个别柱换色（比如旺季月份）。返回 undefined 用系列色。换了色就要配图例说明。 */
  pointColor?: (day: string) => string | undefined;
}

/**
 * 第 i 个系列色（0 起）。返回 CSS 变量，图里一律用 style 上色（SVG 的 fill / stroke
 * **属性**不认 var()，style 认）—— 这样切主题时颜色立即跟着变。
 */
export function seriesColor(i: number): string {
  return `var(--ds-series-${(i % 4) + 1})`;
}
export function prevColor(): string {
  return "var(--ds-series-prev)";
}
/** 指标家族色：同一类指标在哪张图里都是同一个颜色。 */
export type VizFamily = "sales" | "traffic" | "ads" | "refund";
export const familyColor = (f: VizFamily) => `var(--viz-${f})`;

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

/** 「好看」的刻度步长（1 / 2 / 2.5 / 5 × 10^n）。 */
function niceStep(raw: number): number {
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw - 1e-12) || 10 * p;
}
/**
 * 纵轴范围：4~6 格，取浪费最少的那种（数据最高 1.2 万时，4 格要顶到 2 万、
 * 空掉四成，5 格到 1.5 万）。顶部留约 4% 余量，柱 / 线不贴着最上面那条线。
 * 全是正数时从 0 起；有负数时下探，0 一定落在某条刻度上。
 */
function niceScale(lo: number, hi: number): { lo: number; hi: number; ticks: number[] } {
  if (!(hi > 0) && !(lo < 0)) return { lo: 0, hi: 1, ticks: [0, 0.25, 0.5, 0.75, 1] };
  const top = hi > 0 ? hi * 1.04 : 0, bot = lo < 0 ? lo * 1.04 : 0;
  let best: { a: number; b: number; step: number } | null = null;
  for (const k of [4, 5, 6]) {
    const step = niceStep((top - bot) / k);
    const a = Math.floor(bot / step) * step, b = Math.ceil(top / step) * step;
    if (Math.round((b - a) / step) > 6) continue;
    if (!best || b - a < best.b - best.a) best = { a, b, step };
  }
  const { a, b, step } = best!;
  const ticks: number[] = [];
  for (let v = a; v <= b + step / 2; v += step) ticks.push(Math.abs(v) < step / 1e6 ? 0 : v);
  return { lo: a, hi: b, ticks };
}

/** 柱：顶端（数据端）4px 圆角、根部方角。y0 是基线，y1 是数据端。 */
function barPath(x: number, w: number, y0: number, y1: number): string {
  const h = Math.abs(y1 - y0);
  if (h < 0.5) return "";
  const r = Math.min(4, w / 2, h);
  if (y1 < y0) {
    return `M${x},${y0} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + w - r} Q${x + w},${y1} ${x + w},${y1 + r} V${y0} Z`;
  }
  return `M${x},${y0} V${y1 - r} Q${x},${y1} ${x + r},${y1} H${x + w - r} Q${x + w},${y1} ${x + w},${y1 - r} V${y0} Z`;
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

export default function TrendChart({ series, height: heightProp = 220, legend = true, axisFmt, fill, kind = "line", singlePeriodBars, observedDays }: {
  /** 明确日历的稀疏观测。缺失日期留空，禁用跨缺口连线、悬停插值和全零示意柱。 */
  observedDays?: string[];
  series: TrendSeries[]; height?: number;
  /** 撑满父容器的高度（指标面板里，左列多高图就多高）。height 当最小值。 */
  fill?: boolean;
  /** 外层自己画图例（比如指标面板）时关掉。 */
  legend?: boolean;
  /** 纵轴刻度格式。默认按数量级自动（见 sn）。 */
  axisFmt?: (n: number) => string;
  /** 第一条实线系列画成柱还是线。累计量（金额、件数）用柱，比率 / 单价用线。 */
  kind?: "line" | "bar";
  /** 一个周期只有一个观测值时，按系列并排显示带数值的柱。 */
  singlePeriodBars?: boolean;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  // 渐变 ID 必须每个图表实例唯一：同一页好几张图时都叫 tcg0，后面的图会全部引用到
  // 第一张图的渐变（绿线底下铺蓝色 —— 各图同色时看不出来，换成家族色才露馅）
  const gid = useId().replace(/:/g, "");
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
    const set = new Set<string>(observedDays);
    for (const s of colored) for (const p of s.points) set.add(p.day);
    return [...set].sort();
  }, [colored, observedDays]);

  const n = days.length;
  const grouped = singlePeriodBars && n === 1;
  const R = 12, T = grouped ? 25 : 10, B = 26;
  const dayIndex = new Map(days.map((d, i) => [d, i]));

  const all = colored.flatMap((s) => s.points.map((p) => p.value)).filter((v) => Number.isFinite(v));
  const dataMax = Math.max(0, ...all), dataMin = Math.min(0, ...all);
  const sc = niceScale(dataMin, dataMax);
  // 整段全是 0：只标 0，网格线照画（不标「¥0.25 / ¥0.50」这种没意义的刻度）
  const allZero = !(dataMax > 0) && !(dataMin < 0);
  const span = Math.max(Math.abs(sc.hi), Math.abs(sc.lo));
  const fmtAxis = colored[0]?.fmt;
  // 刻度写法：调用方给了就用；量级很小（比率、单价）用系列自己的格式；其余按整条轴统一
  const tickFmt = axisFmt ?? (fmtAxis && span < 1000 ? fmtAxis : axisFormatter(span));
  const tickLabels = sc.ticks.map((t) => (t === 0 ? "0" : allZero ? "" : (t < 0 ? "-" : "") + tickFmt(Math.abs(t))));
  // 左边距按最长的刻度字宽算（11.5px Inter 约 6.6px 一个字），不再写死 44 把「15,000」截掉
  const L = Math.max(30, Math.ceil(Math.max(...tickLabels.map((x) => [...x].reduce((a, ch) => a + (/[一-鿿]/.test(ch) ? 11.5 : 6.6), 0)))) + 12);
  const PW = Math.max(10, w - L - R), PH = height - T - B;
  const yOf = (v: number) => T + PH - ((v - sc.lo) / (sc.hi - sc.lo)) * PH;
  const y0 = yOf(0);

  // 柱：每天一个槽，柱宽取槽宽的 62%、不超过 24px；槽太窄时贴着 2px 空隙排。
  // 窄到连 2px 柱都放不下（一年按天看）就退回成线 —— 糊成一片的柱比线更难读。
  const slot = n > 0 ? PW / n : PW;
  const barW = Math.min(20, slot - Math.max(2, slot * 0.45));
  const asBar = (grouped || kind === "bar" || allZero) && n > 0 && slot - 2 >= 2;
  const xAt = (i: number) => (asBar ? L + slot * (i + 0.5) : n <= 1 ? L + PW / 2 : L + (i / (n - 1)) * PW);
  const barIdx = asBar ? colored.findIndex((s) => !s.dashed) : -1;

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
    if (!el || n === 0 || (allZero && !observedDays) || grouped) return;
    const rect = el.getBoundingClientRect();
    const px = ((clientX - rect.left) / rect.width) * w;
    const i = asBar ? Math.floor((px - L) / slot) : Math.round(((px - L) / PW) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  };

  const hoverDay = hover != null ? days[hover] : null;
  const hoverX = hover != null ? xAt(hover) : 0;
  const tipLeftPct = hover != null ? (hoverX / w) * 100 : 0;
  const negColor = "var(--viz-neg)";

  return (
    <div className={"trendc" + (asBar ? " is-bar" : "")} ref={wrapRef} style={{ position: "relative" }}>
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
      {n === 0 || !all.length ? (
        <div className="lc-empty">暂无数据</div>
      ) : (
        <svg width="100%" height={height} viewBox={`0 0 ${w} ${height}`} className="lc-svg"
          onMouseMove={(e) => onMove(e.clientX)} onMouseLeave={() => setHover(null)}
          onTouchStart={(e) => onMove(e.touches[0].clientX)} onTouchMove={(e) => onMove(e.touches[0].clientX)}>
          <defs>
            {rendered.map(({ s, si }) => (
              <linearGradient key={si} id={`tcg${gid}-${si}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" style={{ stopColor: s.color, stopOpacity: 0.2 }} />
                <stop offset="100%" style={{ stopColor: s.color, stopOpacity: 0.01 }} />
              </linearGradient>
            ))}
          </defs>

          {sc.ticks.map((t, i) => {
            const y = yOf(t);
            return (
              <g key={i}>
                <line x1={L} x2={L + PW} y1={y} y2={y} className={"lc-grid" + (t === 0 ? " zero" : "")} />
                <text x={L - 8} y={y + 4} className="lc-axis" textAnchor="end">
                  {tickLabels[i]}
                </text>
              </g>
            );
          })}

          {/* 整段全是 0（多半是还没同步到数据）：一排家族色的浅色占位柱，形状固定、明显不是真数据，
              中间一行字说清楚。比一片空网格 + 一条贴底的线好认，也不会被读成「一直是零在波动」。 */}
          {allZero && !grouped && !observedDays && (() => {
            const gs = slot, gw = Math.max(2, Math.min(20, gs - Math.max(2, gs * 0.45)));
            const tone = colored.find((x) => !x.dashed)?.color || seriesColor(0);
            return (
              <g className="lc-ghost" style={{ fill: tone }}>
                {days.map((d, i) => {
                  const h = PH * (0.28 + 0.16 * Math.sin(i / 2.6) + 0.1 * Math.sin(i / 1.3 + 1));
                  const cx = L + gs * (i + 0.5);
                  return <path key={d} d={barPath(cx - gw / 2, gw, y0, y0 - h) || ""} />;
                })}
              </g>
            );
          })()}

          {/* 悬停槽：柱图整槽铺一层极浅的底，告诉读图的人「现在看的是这一天」 */}
          {asBar && hover != null && (
            <rect x={L + slot * hover} y={T} width={slot} height={PH} className="lc-band" />
          )}

          {(grouped || !allZero || observedDays) && rendered.map(({ s, si, pts }) => {
            if (pts.length === 0) return null;
            if (grouped) {
              const p = pts[0];
              const step = Math.min(112, PW / rendered.length);
              const center = p.x + (si - (rendered.length - 1) / 2) * step;
              const width = Math.min(46, step * .46);
              const label = p.v.toLocaleString("zh-CN", {maximumFractionDigits: 2});
              return <g key={si} className="lc-observation">
                <title>{s.name} · {p.day} · {label}</title>
                <path d={barPath(center - width / 2, width, y0, p.y) || ""} style={{fill: s.color}} />
                <text x={center} y={Math.min(y0, p.y) - 8} textAnchor="middle" fontSize={13} fontWeight={600}
                  style={{fill: "var(--x-ink)"}}>{label.length * 8 > step ? sn(p.v) : label}</text>
              </g>;
            }
            if (singlePeriodBars && pts.length === 1) {
              return <circle key={si} cx={pts[0].x} cy={pts[0].y} r={4} style={{fill: s.color}} />;
            }
            if (si === barIdx) {
              return (
                <g key={si} className="lc-bars">
                  {pts.map((p) => {
                    const i = dayIndex.get(p.day)!;
                    const d = barPath(p.x - barW / 2, barW, y0, p.y);
                    if (!d) return null;
                    const neg = p.v < 0 && s.signed !== false;
                    const own = !neg && s.pointColor?.(p.day);
                    // 语义类给主题用：last = 最新一天、neg = 负值、pc = 调用方单独上了色（比如峰值）。
                    // 朱墨主题据此把普通柱压成浅灰、只让最新一天亮朱红；其余主题不认这几个类，样子不变。
                    const cls = [hover != null && hover !== i ? "dim" : "", i === n - 1 ? "last" : "", neg ? "neg" : "", own ? "pc" : ""]
                      .filter(Boolean).join(" ");
                    return <path key={p.day} d={d} style={{ fill: neg ? negColor : own || s.color }}
                                 className={cls || undefined} />;
                  })}
                </g>
              );
            }
            if (observedDays && (pts.length < days.length || pts.length === 1)) {
              const runs: (typeof pts)[] = [];
              pts.forEach((p, i) => {
                if (!i || dayIndex.get(p.day)! !== dayIndex.get(pts[i-1].day)! + 1) runs.push([]);
                runs[runs.length - 1].push(p);
              });
              return <g key={si}>{runs.map(run => run.length === 1 ?
                <circle key={run[0].day} cx={run[0].x} cy={run[0].y} r={3} style={{fill:s.color}}/> :
                <path key={run[0].day} d={smoothPath(run)} fill="none" style={{stroke:s.color}}
                  strokeWidth={s.dashed ? 1.75 : 2} strokeDasharray={s.dashed ? "4 4" : undefined}/>
              )}</g>;
            }
            const line = smoothPath(pts);
            const showArea = !asBar && (s.area ?? si === 0) && !s.dashed && pts.length > 1;
            const area = showArea ? `${line} L ${pts[pts.length - 1].x.toFixed(1)},${y0} L ${pts[0].x.toFixed(1)},${y0} Z` : "";
            return (
              <g key={si}>
                {area && <path d={area} fill={`url(#tcg${gid}-${si})`} stroke="none" />}
                <path d={line} fill="none" style={{ stroke: s.color }} strokeWidth={s.dashed ? 1.75 : 2}
                      strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s.dashed ? "4 4" : undefined} />
              </g>
            );
          })}

          {/* 线图主系列末端落点：告诉读图的人「最新在这儿」。悬停时让位给悬停点。 */}
          {!allZero && !asBar && hover == null && rendered[0] && rendered[0].pts.length > 1 && !rendered[0].s.dashed && (() => {
            const last = rendered[0].pts[rendered[0].pts.length - 1];
            return (
              <g className="lc-last">
                <circle cx={last.x} cy={last.y} r="8" style={{ fill: rendered[0].s.color }} fillOpacity="0.16" />
                <circle cx={last.x} cy={last.y} r="4" style={{ fill: rendered[0].s.color, stroke: "var(--ds-card, #fff)" }} strokeWidth="2" />
              </g>
            );
          })()}

          {hover != null && !grouped && (
            <g>
              {!asBar && <line x1={hoverX} x2={hoverX} y1={T} y2={T + PH} className="lc-cross" />}
              {rendered.map(({ s, si, pts }) => {
                if (si === barIdx) return null;
                const ip = observedDays ? pts.find(p => p.day === hoverDay) : interpAt(pts, hoverX);
                return ip ? <circle key={si} cx={hoverX} cy={ip.y} r="4" style={{ fill: s.color, stroke: "var(--ds-card, #fff)" }} strokeWidth="2" /> : null;
              })}
            </g>
          )}

          {xLabels.map(({ i, d }) => (
            // 柱图的日期居中在柱下；贴边那两个（日期约 34px 宽）会出画布，改成朝里对齐
            <text key={i} x={asBar ? Math.min(Math.max(xAt(i), L - 6), w - 2) : xAt(i)} y={height - 6} className="lc-axis"
                  textAnchor={asBar ? (xAt(i) + 18 > w ? "end" : xAt(i) - 18 < 0 ? "start" : "middle")
                    : i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
              {d.length >= 10 ? d.slice(5) : d}
            </text>
          ))}
        </svg>
      )}
      {n > 0 && all.length > 0 && allZero && !grouped &&
        <div className="lc-zero-note">{observedDays ? "已有记录的数值均为 0" : "这段时间的数值都是 0"}</div>}

      {!grouped && hover != null && hoverDay && (
        <div className="trendc-tip" style={{ left: `${tipLeftPct}%`, transform: `translateX(${tipLeftPct > 60 ? "calc(-100% - 12px)" : "12px"})` }}>
          <div className="trendc-tip-date">{hoverDay}{weekday(hoverDay) ? ` 周${weekday(hoverDay)}` : ""}</div>
          {rendered.map(({ s, si, pts }) => {
            const exact = pts.find((p) => p.day === hoverDay);
            const ip = observedDays || si === barIdx ? exact : interpAt(pts, hoverX);
            const neg = !!ip && ip.v < 0 && s.signed !== false && si === barIdx;
            return (
              <div key={si} className="trendc-tip-row">
                <i className={"lc-dot" + (s.dashed ? " dashed" : "") + (si === barIdx ? " sq" : "")}
                   style={{ background: s.dashed ? "transparent" : neg ? negColor : (si === barIdx && hoverDay && s.pointColor?.(hoverDay)) || s.color, borderColor: s.color }} />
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
export function TrendPair({ left, right, height = 200, singlePeriodBars }: {
  singlePeriodBars?: boolean;
  left: { title: string; series: TrendSeries[] };
  right: { title: string; series: TrendSeries[] };
  height?: number;
}) {
  return (
    <div className="trend-pair" data-fab-clear>
      {[left, right].map((c, i) => (
        <div key={i} className="trend-pair-cell">
          <div className="trend-pair-title">{c.title}</div>
          {/* 单系列小图一律用第一系列色（两张图画的是不同指标，不需要用颜色区分身份）；
              多系列时右图从第二色起排，避免和左图的主线同色被误读成同一个东西。 */}
          <TrendChart singlePeriodBars={singlePeriodBars} series={c.series.map((s, k) => ({ ...s, color: s.color || seriesColor(c.series.length === 1 ? 0 : i === 0 ? k : k + 1) }))} height={height} />
        </div>
      ))}
    </div>
  );
}
