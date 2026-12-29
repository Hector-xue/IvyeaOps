/**
 * Ivyea 精装组件（界面规范 v3）。所有板块页面的页头、指标、建议、商品格、空状态都用这里的件，
 * 样式在 styles/ds-craft.css，类名一律 `dsx-` 开头（不和老类名、皮肤层的选择器撞）。
 *
 * 设计依据见 docs/design-system.md 与 ADR-0041。几条贯穿全部组件的取舍：
 *   - 数字一律 Inter 等宽数字（.dsx-num），大字轻、小字重。
 *   - 颜色只表达状态：好 / 注意 / 问题；品牌绿只给选中、主按钮、链接、第一系列。
 *   - 不靠边框和底色区分层级，靠留白、字阶和一层极淡的投影。
 */
import { Fragment, isValidElement, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { keepInView } from "../../lib/keepInView";
import { Link } from "react-router-dom";
import Icon from "../Icon";
import { amazonThumb } from "../../lib/marketplaces";

/* ── 通用：点外面 / 按 Esc 关闭 ─────────────────────────────────────────── */

export function useDismiss(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open, close]);
  return ref;
}

/* ── 页头 ──────────────────────────────────────────────────────────────── */

export type HeaderTab<T extends string = string> = { key: T; label: string; badge?: ReactNode; disabled?: boolean; className?: string };

/**
 * 页头：**一行**，在内容区里吸顶（2026-12-03 起）。
 *
 *   [标题 / 下面一行小字状态]  [标签 标签 标签]  ……  [工具 · 筛选 · 操作]
 *
 * 以前是三段式（标题行 → 标签行 → 工具行），各页又各自决定固定几段：经营分析固定三行、
 * 我的店铺固定两行加页内四行、其余整页滚 —— 同一个产品里顶部高度有三四种，而且光页头就吃掉
 * 200px。现在全站只有一种：这一行吸顶，其余全部随内容滚。放不下时（窄屏）工具组整组换到
 * 下一行，标题和标签不挤。
 *
 * `toolbar` / `toolbarEnd` 保留原来的含义（管全页的日期、店铺、视图切换），只是并进了这一行
 * 的右侧，排在 `actions` 前面。
 */
/**
 * 页头一行放不下时逐级收紧，**而不是折成两行**（折行会让这一页的顶部比别的页高一截，
 * 维护者要的是全站顶部同一个高度）：
 *   fit-1  日期选择器只留「近 30 天」，不带具体日期（日期在弹层和页面首卡里都有）；状态行收窄
 *   fit-2  页头操作按钮只留图标（文字进 title），选择器标签截短
 *   fit-3  还是放不下才允许折行 —— 兜底，和以前一样
 * 直接改 class、同步量（强制一次布局），不走 React state：量 → 改 → 再量 在同一帧里完成，不闪。
 * 手机（≤900）本来就按折行排（见 ds-craft §2），这里不管。
 */
const FIT_LEVELS = ["fit-1", "fit-2", "fit-3"];

function useHeaderFit(ref: React.RefObject<HTMLDivElement>) {
  useLayoutEffect(() => {
    const row = ref.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const narrow = window.matchMedia("(max-width: 900px)");
    let busy = false;
    const fit = () => {
      if (busy) return;
      busy = true;
      row.classList.remove(...FIT_LEVELS);
      if (!narrow.matches) {
        const main = row.querySelector<HTMLElement>(".dsx-head-main");
        const meta = row.querySelector<HTMLElement>(".dsx-head-meta");
        const end = row.querySelector<HTMLElement>(":scope > .dsx-head-end");
        // 标题区是可收缩的：挤到标题被盖住也算放不下；右侧工具栏在自己那一栏里溢出也算
        // （带标签页时三栏等宽好让标签居中，右栏装不下不会撑宽整行，见 browser-tabs.css）
        const over = (el: HTMLElement | null) => !!el && el.scrollWidth > el.clientWidth + 1;
        const tight = () => row.scrollWidth > row.clientWidth + 1 || over(main) || over(end);
        // 状态小字被截：值得收紧右侧（fit-1/2），但不值得为它折行（fit-3）
        const metaCut = () => !!meta && meta.scrollWidth > meta.clientWidth + 1;
        for (const lv of FIT_LEVELS) {
          if (!tight() && (lv === "fit-3" || !metaCut())) break;
          row.classList.add(lv);
        }
        if (row.classList.contains("fit-2")) {
          // 只剩图标的按钮：把原来的字放进悬停提示，别让人猜
          row.querySelectorAll<HTMLElement>(".dsx-head-actions .dsx-btn").forEach((b) => {
            if (!b.title && b.textContent?.trim()) b.title = b.textContent.trim();
          });
        }
      }
      busy = false;
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(row);
    // 右侧工具的宽度会变（选了店铺、日期换了），子树变了也要重量
    const mo = new MutationObserver(fit);
    mo.observe(row, { childList: true, subtree: true, characterData: true });
    narrow.addEventListener?.("change", fit);
    // 数字字体（Inter）晚到会把右侧工具撑宽，但行本身尺寸不变、子树也没变：上面两个观察者都不会响
    const fonts = typeof document !== "undefined" ? document.fonts : undefined;
    fonts?.addEventListener?.("loadingdone", fit);
    return () => {
      ro.disconnect(); mo.disconnect(); narrow.removeEventListener?.("change", fit);
      fonts?.removeEventListener?.("loadingdone", fit);
    };
  }, [ref]);
}

export function PageHeader<T extends string>({ title, meta, actions, tabs, tab, onTab, toolbar, toolbarEnd }: {
  title: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  tabs?: HeaderTab<T>[];
  tab?: T;
  onTab?: (t: T) => void;
  toolbar?: ReactNode;
  toolbarEnd?: ReactNode;
}) {
  const hasTabs = !!tabs && tabs.length > 0;
  const hasEnd = !!(toolbar || toolbarEnd || actions);
  const rowRef = useRef<HTMLDivElement>(null);
  useHeaderFit(rowRef);
  return (
    <header className={"dsx-head" + (hasTabs ? " has-tabs" : "")}>
      <div className="dsx-head-row" ref={rowRef}>
        <div className="dsx-head-main">
          <h1 className="dsx-title">{title}</h1>
          {meta && <div className="dsx-head-meta">{meta}</div>}
        </div>
        {hasTabs && (
          <nav className="dsx-tabs" role="tablist">
            {tabs!.map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} disabled={t.disabled}
                      className={["dsx-tab", t.className, tab === t.key && "on"].filter(Boolean).join(" ")} onClick={() => onTab?.(t.key)}>
                {t.label}{t.badge != null && t.badge !== false && (
                  // 组件型徽标（如工单的 TicketBadge）自己决定画不画、画成什么样，这里不再套壳：
                  // 套壳的话它返回 null 时外壳照样画出来，就是标签后面一个没有数字的实心红圆。
                  isValidElement(t.badge) ? t.badge : <span className="dsx-tab-badge">{t.badge}</span>
                )}
              </button>
            ))}
          </nav>
        )}
        {hasEnd && (
          <div className="dsx-head-end">
            {toolbar && <div className="dsx-toolbar-start">{toolbar}</div>}
            {toolbarEnd && <div className="dsx-toolbar-end">{toolbarEnd}</div>}
            {actions && <div className="dsx-head-actions">{actions}</div>}
          </div>
        )}
      </div>
    </header>
  );
}

/** 页头里那句状态的一段：带状态点的小字。 */
export function MetaItem({ tone, children, title }: { tone?: "good" | "warn" | "bad" | "idle"; children: ReactNode; title?: string }) {
  return (
    <span className="dsx-meta-item" title={title}>
      {tone && <i className={"dsx-dot " + tone} />}
      {children}
    </span>
  );
}

/* ── 按钮 / 分段 ─────────────────────────────────────────────────────────── */

export function Button({ children, kind = "secondary", icon, size, ...rest }: {
  children?: ReactNode; kind?: "primary" | "secondary" | "ghost" | "danger"; icon?: string; size?: "sm";
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button type="button" {...rest} className={`dsx-btn ${kind}${size ? " " + size : ""}${rest.className ? " " + rest.className : ""}`}>
      {icon && <Icon name={icon} size={size === "sm" ? 14 : 15} />}
      {children}
    </button>
  );
}

export function Segmented<T extends string>({ value, onChange, options, size }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; count?: number }[]; size?: "sm";
}) {
  return (
    <div className={"dsx-seg" + (size ? " " + size : "")} role="tablist">
      {options.map((o) => (
        <button key={o.value} role="tab" aria-selected={value === o.value}
                className={value === o.value ? "on" : ""} onClick={() => onChange(o.value)}>
          {o.label}{o.count != null && <span className="dsx-seg-n">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

/* ── 下拉选择（菜单式，替代原生 select 的外观）────────────────────────────── */

/** 选项分组：同一 group 的连续选项上方画一行组名（店铺选择器按「卖家账号 → 站点」分两层就靠它）。 */
function groupStarts<O extends { group?: string }>(options: O[]): Set<number> {
  const out = new Set<number>();
  if (!options.some((o) => o.group)) return out;
  options.forEach((o, i) => { if (i === 0 || options[i - 1].group !== o.group) out.add(i); });
  return out;
}

export function Select<T extends string | number>({ value, onChange, options, icon, label, width, disabled }: {
  value: T; onChange: (v: T) => void;
  /** disabled：列出来但不能选（没就绪的数据源 / 智能体），原因写在 sub 里 */
  options: { value: T; label: ReactNode; sub?: ReactNode; group?: string; disabled?: boolean }[];
  icon?: string; label?: ReactNode; width?: number; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const cur = options.find((o) => o.value === value);
  return (
    <div className="dsx-pop-wrap" ref={ref}>
      <button type="button" disabled={disabled} aria-expanded={open} aria-haspopup="listbox"
              className={"dsx-picker" + (open ? " open" : "")} onClick={() => setOpen((o) => !o)}
              style={width ? { minWidth: width } : undefined}>
        {icon && <Icon name={icon} size={15} />}
        <span className="dsx-picker-label">{label ?? (cur?.group ? <>{cur.group} · {cur.label}</> : cur?.label)}</span>
        <Icon name="chev-down" size={14} className="dsx-picker-chev" />
      </button>
      {open && !disabled && (
        <div ref={keepInView} className="dsx-pop dsx-menu" role="listbox">
          {(() => {
            const starts = groupStarts(options);
            return options.map((o, i) => (
              <Fragment key={String(o.value)}>
                {starts.has(i) && <div className="dsx-menu-group" role="presentation">{o.group || "其它"}</div>}
                <button role="option" aria-selected={o.value === value}
                        className={"dsx-menu-item" + (o.value === value ? " on" : "") + (o.group ? " in-group" : "")}
                        disabled={o.disabled}
                        onClick={() => { if (!o.disabled) { onChange(o.value); setOpen(false); } }}>
                  <span className="dsx-menu-text">{o.label}{o.sub && <small>{o.sub}</small>}</span>
                  {o.value === value && <Icon name="step-ok" size={14} />}
                </button>
              </Fragment>
            ));
          })()}
        </div>
      )}
    </div>
  );
}

/** 多选下拉（店铺这类）。空数组 = 全部。 */
export function MultiSelect<T extends string | number>({ value, onChange, options, allLabel, icon, unit = "个" }: {
  value: T[]; onChange: (v: T[]) => void; options: { value: T; label: string; group?: string }[];
  allLabel: string; icon?: string; unit?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const label = value.length === 0 ? allLabel
    : value.length === 1 ? (() => {
        const o = options.find((x) => x.value === value[0]);
        return o ? (o.group ? `${o.group} · ${o.label}` : o.label) : `1 ${unit}`;
      })() : `${value.length} ${unit}`;
  const toggle = (v: T) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v]);
  return (
    <div className="dsx-pop-wrap" ref={ref}>
      <button type="button" className={"dsx-picker" + (open ? " open" : "")} onClick={() => setOpen((o) => !o)}>
        {icon && <Icon name={icon} size={15} />}
        <span className="dsx-picker-label">{label}</span>
        <Icon name="chev-down" size={14} className="dsx-picker-chev" />
      </button>
      {open && (
        <div ref={keepInView} className="dsx-pop dsx-menu">
          <button className={"dsx-menu-item" + (value.length === 0 ? " on" : "")} onClick={() => onChange([])}>
            <span className="dsx-menu-text">{allLabel}</span>
            {value.length === 0 && <Icon name="step-ok" size={14} />}
          </button>
          <div className="dsx-menu-sep" />
          {(() => {
            const starts = groupStarts(options);
            return options.map((o, i) => {
              const members = starts.has(i) ? options.filter((x) => x.group === o.group).map((x) => x.value) : [];
              const allOn = members.length > 0 && members.every((v) => value.includes(v));
              return (
                <Fragment key={String(o.value)}>
                  {starts.has(i) && (
                    // 点组名 = 整个店铺（这个卖家账号下的所有站点）一起勾 / 一起取消
                    <label className="dsx-menu-item check dsx-menu-group-pick">
                      <input type="checkbox" checked={allOn}
                             onChange={() => onChange(allOn ? value.filter((v) => !members.includes(v))
                                                            : [...value, ...members.filter((v) => !value.includes(v))])} />
                      <span className="dsx-menu-text">{o.group || "其它"}<small>{members.length} 个站点</small></span>
                    </label>
                  )}
                  <label className={"dsx-menu-item check" + (o.group ? " in-group" : "")}>
                    <input type="checkbox" checked={value.includes(o.value)} onChange={() => toggle(o.value)} />
                    <span className="dsx-menu-text">{o.label}</span>
                  </label>
                </Fragment>
              );
            });
          })()}
        </div>
      )}
    </div>
  );
}

/* ── 日期范围 ───────────────────────────────────────────────────────────── */

export type RangePreset = { key: string; label: string };

/**
 * 一个按钮管全页的时间：「近 30 天 · 10-30 ~ 11-28」。点开是左列预设、右侧自定义起止，
 * 底部「对比上一期」开关（不传 onCompare 就不显示）。
 */
export function DateRangePicker({ presets, value, start, end, onChange, onCustom, compare, onCompare, maxDate }: {
  presets: RangePreset[];
  value: string;
  start: string;
  end: string;
  onChange: (key: string) => void;
  onCustom?: (start: string, end: string) => void;
  compare?: boolean;
  onCompare?: (v: boolean) => void;
  maxDate?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const [s, setS] = useState(start);
  const [e, setE] = useState(end);
  useEffect(() => { if (open) { setS(start); setE(end); } }, [open, start, end]);
  const cur = presets.find((p) => p.key === value);
  const short = (d: string) => (d.length >= 10 ? d.slice(5) : d);
  return (
    <div className="dsx-pop-wrap" ref={ref}>
      <button type="button" className={"dsx-picker dsx-range" + (open ? " open" : "")} onClick={() => setOpen((o) => !o)}
              title={start && end ? `${start} ~ ${end}` : undefined}>
        <Icon name="schedule" size={15} />
        <span className="dsx-picker-label">{cur?.label ?? "自定义"}</span>
        {start && end && <span className="dsx-range-dates dsx-num">{short(start)} ~ {short(end)}</span>}
        <Icon name="chev-down" size={14} className="dsx-picker-chev" />
      </button>
      {open && (
        <div ref={keepInView} className="dsx-pop dsx-range-pop">
          <div className="dsx-range-presets">
            {presets.filter((p) => p.key !== "custom").map((p) => (
              <button key={p.key} className={"dsx-menu-item" + (p.key === value ? " on" : "")}
                      onClick={() => { onChange(p.key); setOpen(false); }}>
                <span className="dsx-menu-text">{p.label}</span>
                {p.key === value && <Icon name="step-ok" size={14} />}
              </button>
            ))}
          </div>
          {onCustom && (
            <div className="dsx-range-custom">
              <div className="dsx-range-cap">自定义</div>
              <label>开始<input type="date" className="dsx-input" value={s} max={e || maxDate} onChange={(ev) => setS(ev.target.value)} /></label>
              <label>结束<input type="date" className="dsx-input" value={e} min={s} max={maxDate} onChange={(ev) => setE(ev.target.value)} /></label>
              <Button kind="primary" size="sm" disabled={!s || !e || s > e}
                      onClick={() => { onCustom(s, e); setOpen(false); }}>应用</Button>
            </div>
          )}
          {onCompare && (
            <label className="dsx-range-compare">
              <Switch checked={!!compare} onChange={onCompare} />
              <span>对比上一期<small>同样天数，紧挨在前</small></span>
            </label>
          )}
        </div>
      )}
    </div>
  );
}

export function Switch({ checked, onChange, disabled }: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} disabled={disabled}
            className={"dsx-switch" + (checked ? " on" : "")} onClick={() => onChange(!checked)}>
      <i />
    </button>
  );
}

/* ── 环比 ──────────────────────────────────────────────────────────────── */

export type DeltaTone = "good" | "bad" | "flat";

/** 环比胶囊：▲ 22.2%。tone 由调用方按指标方向算（花费涨 = bad）。 */
export function Delta({ text, up, tone, title }: { text: string; up?: boolean; tone: DeltaTone; title?: string }) {
  return (
    <span className={"dsx-delta " + tone} title={title}>
      {text !== "持平" && <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden>
        {up ? <path d="M4 1 L7.5 6.5 H0.5 Z" fill="currentColor" /> : <path d="M4 7 L7.5 1.5 H0.5 Z" fill="currentColor" />}
      </svg>}
      <span className="dsx-num">{text}</span>
    </span>
  );
}

/* ── 指标即图例 ─────────────────────────────────────────────────────────── */

export type MetricItem = {
  key: string;
  label: string;
  value: string;
  delta?: { text: string; up: boolean; tone: DeltaTone } | null;
  hint?: string;
  /** 这个指标能不能画进图里（比如没有按天数据的就只展示数字）。 */
  plottable?: boolean;
  /** 分组小标题：和上一个指标的 group 不同时，在它前面出一行小标题。 */
  group?: string;
  /** 需要注意的数（断货、快到期……）：数字着色、格子铺一层淡底。是 0 的时候调用方别传。 */
  tone?: "good" | "warn" | "bad" | "brand" | "info";
  /** 这个指标的家族色（CSS 变量，如 var(--viz-ads)）：选中条、迷你走势线用它。 */
  color?: string;
  /** 迷你走势（按天的值，十几个点就够）。指标面板里画在数字右边。 */
  spark?: number[];
  /** 统计组（StatGroup）里右上角的图标块（Icon 名）。给了图标，环比挪到数字后面。 */
  icon?: string;
};

/**
 * 迷你走势线：只表达「这段时间往哪走」，不标刻度、不能悬停。
 * 纵向按自身的最小 / 最大值铺满（看形状不看绝对值），全平时画一条居中的线。
 */
export function Sparkline({ values, color, width = 64, height = 22 }: { values: number[]; color?: string; width?: number; height?: number }) {
  const v = values.filter((x) => Number.isFinite(x));
  // 全是 0（没同步到数据）不画：一排贴底的平线只是噪声，会被读成「一直是零」
  if (v.length < 2 || v.every((x) => x === 0)) return null;
  // 纵向范围至少是均值的 ±8%：比率类指标（转化率、ACOS）日常只抖零点几个点，
  // 按自身最小最大铺满会把噪声画成大起伏 —— 「持平」的指标就该是一条近乎平的线。
  const mean = v.reduce((a, b) => a + b, 0) / v.length;
  const minSpan = Math.abs(mean) * 0.16;
  let lo = Math.min(...v), hi = Math.max(...v);
  if (hi - lo < minSpan) { const mid = (hi + lo) / 2; lo = mid - minSpan / 2; hi = mid + minSpan / 2; }
  const pad = 2;
  const x = (i: number) => (i / (v.length - 1)) * (width - pad * 2) + pad;
  const y = (n: number) => (hi === lo ? height / 2 : pad + (1 - (n - lo) / (hi - lo)) * (height - pad * 2));
  const d = v.map((n, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(n).toFixed(1)}`).join(" ");
  return (
    <svg className="dsx-spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden style={{ color }}>
      <path d={`${d} L${x(v.length - 1).toFixed(1)},${height} L${x(0).toFixed(1)},${height} Z`} className="dsx-spark-area" />
      <path d={d} className="dsx-spark-line" />
      <circle cx={x(v.length - 1)} cy={y(v[v.length - 1])} r="2.25" className="dsx-spark-end" />
    </svg>
  );
}

/**
 * 指标面板：左列指标（数值 + 环比），选中哪个右边就画哪个。KPI 和图表是同一件东西，
 * 不再「上面一排数字、下面图表又一排芯片」。窄屏时指标列变成横滑的一排，图在下面。
 */
export function MetricBoard({ items, selected, onSelect, chartTitle, chartAside, children, footnote, fill = true }: {
  items: MetricItem[];
  selected: string;
  onSelect: (key: string) => void;
  chartTitle?: ReactNode;
  chartAside?: ReactNode;
  children: ReactNode;
  footnote?: ReactNode;
  /** 图表撑满左列的高度（图表组件要配合传 fill）。 */
  fill?: boolean;
}) {
  return (
    <section className="dsx-card dsx-mboard">
      <div className="dsx-mboard-rail" role="tablist" aria-label="指标">
        {items.map((m, i) => {
          const can = m.plottable !== false;
          const groupHead = m.group && m.group !== items[i - 1]?.group
            ? <div className="dsx-mboard-group" key={"g:" + m.group}>{m.group}</div> : null;
          return [groupHead, (
            <button key={m.key} role="tab" aria-selected={selected === m.key} disabled={!can}
                    className={"dsx-metric" + (selected === m.key ? " on" : "") + (can ? "" : " static")}
                    style={m.color ? { ["--m-color" as string]: m.color } : undefined}
                    title={m.hint} onClick={() => can && onSelect(m.key)}>
              <span className="dsx-metric-top">
                <span className="dsx-metric-label">{m.label}</span>
                {m.delta && <Delta {...m.delta} />}
              </span>
              <span className="dsx-metric-row">
                <span className="dsx-metric-value dsx-num">{m.value}</span>
                {m.spark && <Sparkline values={m.spark} color={m.color} />}
              </span>
            </button>
          )];
        })}
      </div>
      <div className="dsx-mboard-chart">
        {(chartTitle || chartAside) && (
          <div className="dsx-mboard-hd">
            <div className="dsx-mboard-title">{chartTitle}</div>
            {chartAside && <div className="dsx-mboard-aside">{chartAside}</div>}
          </div>
        )}
        <div className={"dsx-mboard-body" + (fill ? " fill" : "")}>{children}</div>
        {footnote && <div className="dsx-foot">{footnote}</div>}
      </div>
    </section>
  );
}

/** 图例条：外层自己画（指标面板里）。 */
export function Legend({ items }: { items: { label: string; color?: string; dashed?: boolean; square?: boolean }[] }) {
  return (
    <div className="dsx-legend">
      {items.map((it) => (
        <span key={it.label} className="dsx-legend-item">
          <i className={it.dashed ? "dashed" : it.square ? "sq" : ""} style={it.dashed ? { color: it.color } : { background: it.color }} />
          {it.label}
        </span>
      ))}
    </div>
  );
}

/**
 * 占比条（dataviz 规范「高分段条」）：一个整体拆成几块，宽度按值。28px 高、块与块之间
 * 2px 空隙、4px 圆角；块够宽才在里面印占比，太窄的不印（悬停和图例里都有）。
 * 块里的字按底色亮度取白或近黑。图例按块的顺序列名字和金额，不重复块里印过的占比。
 * 颜色由调用方按**实体**固定给（不按排名），排名变了颜色不跟着换。
 */
export function ShareBar({ parts, fmt, label }: {
  parts: { key: string; label: string; value: number; color: string; ink?: "light" | "dark" }[];
  fmt: (v: number) => string;
  label: string;
}) {
  const shown = parts.filter((p) => p.value > 0);
  const total = shown.reduce((a, p) => a + p.value, 0);
  if (!(total > 0) || shown.length < 2) return null;
  const pct = (v: number) => (v / total) * 100;
  const name = `${label}：` + shown.map((p) => `${p.label} ${fmt(p.value)}（${pct(p.value).toFixed(0)}%）`).join("，");
  return (
    <div className="dsx-share">
      <div className="dsx-share-bar" role="img" aria-label={name}>
        {shown.map((p) => (
          <span key={p.key} className={"dsx-share-part" + (p.ink === "light" ? " ink-light" : "")}
                style={{ flexGrow: p.value, background: p.color }} title={`${p.label} · ${fmt(p.value)} · ${pct(p.value).toFixed(1)}%`}>
            {pct(p.value) >= 9 && <b className="dsx-num">{pct(p.value).toFixed(0)}%</b>}
          </span>
        ))}
      </div>
      <div className="dsx-share-legend">
        {shown.map((p) => (
          <span key={p.key} className="dsx-share-key">
            <i style={{ background: p.color }} />{p.label}<b className="dsx-num">{fmt(p.value)}</b>
          </span>
        ))}
      </div>
    </div>
  );
}

/** 一组静态 KPI（不连图表的场景）。 */
export function StatGroup({ items, cols }: { items: MetricItem[]; cols?: number }) {
  return (
    <section className="dsx-card dsx-stats" style={{ ["--dsx-cols" as string]: String(cols ?? Math.min(items.length, 6)) }}>
      {items.map((m) => (
        m.icon ? (
          // 参照 HeliumOS 的指标卡：标题 + 右上角图标块；数字和环比同一行
          <div key={m.key} className={"dsx-stat has-ic" + (m.tone ? " is-" + m.tone : "")} title={m.hint}>
            <span className="dsx-metric-top">
              <span className="dsx-metric-label">{m.label}</span>
              <span className={"dsx-stat-ic" + (m.color ? " tone-ic" : "")} style={m.color ? { ["--tone" as string]: m.color } : undefined}><Icon name={m.icon} size={15} /></span>
            </span>
            <span className="dsx-stat-row">
              <span className="dsx-metric-value dsx-num">{m.value}</span>
              {m.delta && <Delta {...m.delta} />}
            </span>
          </div>
        ) : (
        <div key={m.key} className={"dsx-stat" + (m.tone ? " is-" + m.tone : "")} title={m.hint}>
          <span className="dsx-metric-top">
            <span className="dsx-metric-label">{m.label}</span>
            {m.delta && <Delta {...m.delta} />}
          </span>
          <span className="dsx-metric-value dsx-num">{m.value}</span>
        </div>
        )
      ))}
    </section>
  );
}

/* ── 卡片 ──────────────────────────────────────────────────────────────── */

export function Card({ title, desc, actions, children, flush, className, id }: {
  title?: ReactNode; desc?: ReactNode; actions?: ReactNode; children?: ReactNode;
  /** 内容贴边（表格、列表）：卡片头之下不再留左右内边距。 */
  flush?: boolean; className?: string; id?: string;
}) {
  return (
    <section className={"dsx-card" + (flush ? " flush" : "") + (className ? " " + className : "")} id={id}>
      {(title || actions) && (
        <div className="dsx-card-hd">
          <div className="dsx-card-titles">
            {title && <h2 className="dsx-card-title">{title}</h2>}
            {desc && <div className="dsx-card-desc">{desc}</div>}
          </div>
          {actions && <div className="dsx-card-actions">{actions}</div>}
        </div>
      )}
      <div className="dsx-card-bd">{children}</div>
    </section>
  );
}

/* ── 建议 / 异常卡 ───────────────────────────────────────────────────────── */

export type InsightTone = "bad" | "warn" | "info" | "good";
const TONE_ICON: Record<InsightTone, string> = { bad: "flag", warn: "flag", info: "assistant", good: "step-ok" };
const TONE_TEXT: Record<InsightTone, string> = { bad: "影响大", warn: "留意", info: "建议", good: "向好" };

/**
 * 一条可执行的建议：结论（一句话，加粗）+ 说明 + 影响等级 + 操作。
 * 对照 Helium 10 的「Impact / Take Action」：异常不只是「有问题」，要说清多严重、点哪去处理。
 */
export function InsightCard({ tone, title, detail, meta, impact, actions, onClick }: {
  tone: InsightTone; title: ReactNode; detail?: ReactNode; meta?: ReactNode;
  impact?: string; actions?: ReactNode; onClick?: () => void;
}) {
  return (
    <article className={"dsx-insight " + tone + (onClick ? " clickable" : "")} onClick={onClick}>
      <span className="dsx-insight-ic"><Icon name={TONE_ICON[tone]} size={15} /></span>
      <div className="dsx-insight-main">
        <div className="dsx-insight-title">{title}</div>
        {detail && <div className="dsx-insight-detail">{detail}</div>}
        <div className="dsx-insight-foot">
          <span className={"dsx-impact " + tone}>{impact ?? TONE_TEXT[tone]}</span>
          {meta && <span className="dsx-insight-meta">{meta}</span>}
          {actions && <span className="dsx-insight-actions" onClick={(e) => e.stopPropagation()}>{actions}</span>}
        </div>
      </div>
    </article>
  );
}

/* ── 商品格 ─────────────────────────────────────────────────────────────── */

/** 缩略图 + 标题 + ASIN · 附加信息。ASIN 可一键复制；标题点进 ASIN 详情页。 */
export function ProductCell({ image, title, asin, marketplace, sub, to, size = 40 }: {
  image?: string | null; title?: string | null; asin?: string | null; marketplace?: string;
  sub?: ReactNode; to?: string | null; size?: number;
}) {
  const href = to === null ? null : to ?? (asin ? `/asin/${encodeURIComponent(asin)}${marketplace ? `?marketplace=${marketplace}` : ""}` : null);
  const name = title || asin || "—";
  return (
    <div className="dsx-prod">
      <Thumb image={image} size={size} label={name} />
      <div className="dsx-prod-text">
        {href ? <Link className="dsx-prod-title" to={href} title={name}>{name}</Link>
              : <span className="dsx-prod-title plain" title={name}>{name}</span>}
        <div className="dsx-prod-sub">
          {asin && <CopyCode text={asin} />}
          {sub && <span className="dsx-prod-extra">{sub}</span>}
        </div>
      </div>
    </div>
  );
}

export function Thumb({ image, size = 40, label }: { image?: string | null; size?: number; label?: string }) {
  const [bad, setBad] = useState(false);
  if (image && !bad) {
    // 亚马逊按 ASIN 的老图片地址取不到图时回 200 + 1×1 透明 GIF，onError 不触发 —— 按实际尺寸判
    return <img className="dsx-thumb" src={amazonThumb(image, size * 2)} alt="" loading="lazy" width={size} height={size}
                style={{ width: size, height: size }} onError={() => setBad(true)}
                onLoad={(e) => { if (e.currentTarget.naturalWidth <= 2) setBad(true); }} />;
  }
  return (
    <span className="dsx-thumb ph" style={{ width: size, height: size }} aria-label={label}>
      <Icon name="package" size={Math.round(size * 0.42)} />
    </span>
  );
}

/** 等宽小字 + 悬停出复制按钮。 */
export function CopyCode({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <span className="dsx-code">
      <span className="dsx-num">{text}</span>
      <button type="button" className="dsx-code-copy" title="复制" aria-label={`复制 ${text}`}
              onClick={async (e) => {
                e.preventDefault(); e.stopPropagation();
                try { await navigator.clipboard.writeText(text); setDone(true); window.setTimeout(() => setDone(false), 1200); }
                catch { /* 非安全上下文没有剪贴板：静默即可，文字本身可选中复制 */ }
              }}>
        <Icon name={done ? "step-ok" : "copy"} size={12} />
      </button>
    </span>
  );
}

/* ── 状态胶囊 / 空状态 / 提示 ─────────────────────────────────────────────── */

export function Pill({ tone = "neutral", children, dot, title }: {
  tone?: "neutral" | "good" | "warn" | "bad" | "info" | "brand"; children: ReactNode; dot?: boolean; title?: string;
}) {
  return <span className={"dsx-pill " + tone} title={title}>{dot && <i />}{children}</span>;
}

export function EmptyState({ icon = "search", title, desc, action, compact }: {
  icon?: string; title: ReactNode; desc?: ReactNode; action?: ReactNode; compact?: boolean;
}) {
  return (
    <div className={"dsx-empty" + (compact ? " compact" : "")}>
      <span className="dsx-empty-ic"><Icon name={icon} size={compact ? 18 : 22} /></span>
      <div className="dsx-empty-title">{title}</div>
      {desc && <div className="dsx-empty-desc">{desc}</div>}
      {action && <div className="dsx-empty-action">{action}</div>}
    </div>
  );
}

/** 页内提示条：neutral（说明）/ warn（需要留意）/ bad（出错了）。一行，右侧可放操作。 */
export function Notice({ tone = "neutral", children, action, icon }: {
  tone?: "neutral" | "warn" | "bad" | "good"; children: ReactNode; action?: ReactNode; icon?: string;
}) {
  return (
    <div className={"dsx-notice " + tone} role={tone === "bad" ? "alert" : undefined}>
      <Icon name={icon ?? (tone === "neutral" ? "help" : tone === "good" ? "step-ok" : "flag")} size={15} />
      <div className="dsx-notice-text">{children}</div>
      {action && <div className="dsx-notice-action">{action}</div>}
    </div>
  );
}

/** 「这个数是怎么算的」——问号图标 + 悬停说明。代替页面上一句句散落的口径说明。 */
export function InfoTip({ children }: { children: ReactNode }) {
  /*
   * 说明浮层只在悬停 / 聚焦（平板上是点按）时渲染，挂到 body、固定定位，按图标位置算坐标并夹在屏幕内。
   * 以前常驻在图标旁、只用 opacity 藏起来：图标靠右时这个 300px 的隐形浮层伸出内容区，
   * 把整页撑宽、平板上能左右滑；真显示时也会被屏幕边缘截掉。
   */
  const id = useId();
  const anchor = useRef<HTMLSpanElement | null>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number; zoom: number } | null>(null);
  const place = (el: HTMLSpanElement | null) => {
    const a = anchor.current;
    if (!el || !a) return;
    const z = parseFloat(getComputedStyle(document.getElementById("root") || document.body).zoom) || 1;
    const ar = a.getBoundingClientRect(), pr = el.getBoundingClientRect();
    const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight, gap = 8;
    const left = Math.min(Math.max(gap, ar.left + ar.width / 2 - pr.width / 2), vw - pr.width - gap);
    const above = ar.top - pr.height - gap;
    const top = above >= gap ? above : Math.min(ar.bottom + gap, vh - pr.height - gap);
    if (!pos || Math.abs(pos.left - left / z) > 0.5 || Math.abs(pos.top - top / z) > 0.5) setPos({ left: left / z, top: top / z, zoom: z });
  };
  const show = () => setOpen(true);
  const hide = () => { setOpen(false); setPos(null); };
  return (
    <span className="dsx-infotip" tabIndex={0} aria-describedby={open ? id : undefined} ref={anchor}
          onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
      <Icon name="help" size={14} />
      {open && createPortal(
        <span className="dsx-infotip-pop on" role="tooltip" id={id} ref={place}
              style={pos ? { left: pos.left, top: pos.top, zoom: pos.zoom } : { left: 0, top: 0, visibility: "hidden" }}>
          {children}
        </span>, document.body)}
    </span>
  );
}

export function Skeleton({ rows = 3, height = 16 }: { rows?: number; height?: number }) {
  return (
    <div className="dsx-skel">
      {Array.from({ length: rows }, (_, i) => <i key={i} style={{ height, width: `${92 - i * 14}%` }} />)}
    </div>
  );
}

/** 横向的占比条（库存可撑天数、预算消耗这类）。 */
export function Meter({ value, tone = "brand", label }: { value: number; tone?: "brand" | "warn" | "bad" | "good"; label?: ReactNode }) {
  const pct = Math.max(0, Math.min(1, value));
  return (
    <span className={"dsx-meter is-" + tone}>
      <span className={"dsx-meter-track " + tone}><i style={{ width: `${pct * 100}%` }} /></span>
      {label != null && <span className="dsx-meter-label dsx-num">{label}</span>}
    </span>
  );
}

/* ── 筛选格：数字即筛选（库存的断货 / 快断货 / 冗余）───────────────────── */

export type FilterTile<T extends string> = {
  key: T; label: string; value: ReactNode; tone?: "bad" | "warn" | "good" | "brand" | "neutral"; hint?: string;
};

/** 一排可点的状态格：点哪格，下面的列表就只看哪类。再点一次回到「全部」由调用方决定。 */
export function FilterTiles<T extends string>({ items, value, onChange }: {
  items: FilterTile<T>[]; value: T; onChange: (v: T) => void;
}) {
  return (
    <div className="dsx-card dsx-ftiles" role="tablist" style={{ ["--dsx-cols" as string]: String(items.length) }}>
      {items.map((it) => (
        <button key={it.key} role="tab" aria-selected={value === it.key} title={it.hint}
                className={"dsx-ftile" + (value === it.key ? " on" : "") + (it.tone ? " " + it.tone : "")}
                onClick={() => onChange(it.key)}>
          <span className="dsx-ftile-label">{it.tone && it.tone !== "neutral" && <i className={"dsx-dot " + it.tone} />}{it.label}</span>
          <span className="dsx-ftile-value dsx-num">{it.value}</span>
        </button>
      ))}
    </div>
  );
}
