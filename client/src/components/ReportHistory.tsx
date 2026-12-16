/**
 * 报告页（市场调研 / 打法推荐 / 关键词策略）的历史记录：一份外框，两种摆法，外加页头的「历史」按钮；
 * 分析工具卡片里的历史用同一套条目（HistoryPanel）。
 *
 *   · 页面空着（没打开报告、没在生成）→ 直接摆在表单下面，一格一份报告（格子不按天分组，时间自己带「昨天」）。
 *   · 正在看某一份 → 收进右侧浮出的卡片抽屉（按今天 / 昨天 / 近 7 天…分组），页头「历史」按钮打开，用来切换；
 *     打开时滚到正在看的那份。
 *     「清空」放在抽屉标题栏：放底部会被右下角的悬浮球和额度浮标盖住。
 *
 * 条目由各页整理成 HistoryRow（lib/reportHistory）交进来，长什么样、怎么搜、怎么分组只在这里，
 * 三页不再各写一份 JSX。多于 6 份才出搜索框；词和 ASIN 都有才出「词 / ASIN」筛选。
 * 「清空」要点两下（第一次变成「确认清空 N 份」，4 秒不点恢复）。
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import Icon from "./Icon";
import { FLAG_URL } from "../lib/marketplaces";
import { filterRows, groupRows, timeLabel, type HistoryRow, type ModeFilter } from "../lib/reportHistory";
import "../styles/report-history.css";

export type { HistoryRow } from "../lib/reportHistory";

/** 内嵌时先露几条（两三行格子），多的点「显示全部」；搜索时全露 */
const INLINE_FIRST = 9;
/** 多于这么多份才给搜索框 */
const SEARCH_FROM = 6;

export interface ReportHistoryProps {
  /** true = 摆在页面里；false = 右侧抽屉 */
  inline: boolean;
  /** 抽屉开没开（inline 时不用） */
  open: boolean;
  onClose: () => void;
  /** 给了才显示「清空」 */
  onClear?: () => void;
  rows: HistoryRow[];
}

export default function ReportHistory({ inline, open, onClose, onClear, rows }: ReportHistoryProps) {
  const [all, setAll] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const { tools, shown, filtering, empty } = useHistoryFilter(rows);

  // 抽屉：Esc 关；打开时把正在看的那份滚进视野
  useEffect(() => {
    if (inline || !open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    requestAnimationFrame(() => listRef.current?.querySelector(".rh-row.is-on")?.scrollIntoView({ block: "center" }));
    return () => document.removeEventListener("keydown", onKey);
  }, [inline, open, onClose]);

  if (inline) {
    if (!rows.length) return null;                      // 一份都没有就不占地方，页面上已经有「试试」引导
    const cut = all || filtering ? shown : shown.slice(0, INLINE_FIRST);
    return (
      <section className="dsx-card rh-inline" id="report-history" aria-label="历史记录">
        <header className="rh-hd">
          <b>历史记录</b><span className="dsx-num">{rows.length}</span>
          {tools}
          {onClear && <ClearButton count={rows.length} onClear={onClear} />}
        </header>
        {/* 内嵌是格子：不按天分组（一组一两条时整行空着），时间自己带「昨天」 */}
        {cut.length ? <div className="rh-grid">{cut.map((r) => <Row key={r.key} r={r} grouped={false} />)}</div> : empty}
        {!filtering && shown.length > INLINE_FIRST && (
          <button type="button" className="rh-more" onClick={() => setAll((v) => !v)}>
            <Icon name={all ? "chev-up" : "chev-down"} size={14} />
            {all ? "收起" : `显示全部 ${shown.length} 份`}
          </button>
        )}
      </section>
    );
  }
  return (
    <>
      <div className={"rh-scrim" + (open ? " open" : "")} onClick={onClose} aria-hidden="true" />
      <aside className={"rh-drawer" + (open ? " open" : "")} aria-label="历史记录" aria-hidden={!open}>
        <header className="rh-drawer-hd">
          <b>历史记录</b><span className="dsx-num">{rows.length}</span>
          {onClear && rows.length > 0 && <ClearButton count={rows.length} onClear={onClear} />}
          <button type="button" className="rh-close" onClick={onClose} aria-label="关闭"><Icon name="x" size={15} /></button>
        </header>
        {tools}
        <div className="rh-drawer-list" ref={listRef}>
          {shown.length ? groupRows(shown).map((g) => (
            <div key={g.label} className="rh-group">
              <div className="rh-group-hd">{g.label}</div>
              {g.rows.map((r) => <Row key={r.key} r={r} />)}
            </div>
          )) : empty}
        </div>
      </aside>
    </>
  );
}

/** 搜索框 + 词/ASIN 筛选：多于 6 份才有搜索，词和 ASIN 都有才有筛选。三种摆法（内嵌 / 抽屉 / 面板）共用 */
function useHistoryFilter(rows: HistoryRow[], placeholder = "搜词、ASIN、站点") {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<ModeFilter>("all");
  const searchRef = useRef<HTMLInputElement>(null);

  const bothModes = rows.some((r) => r.mode === "keyword") && rows.some((r) => r.mode === "asin");
  const shown = useMemo(() => filterRows(rows, q, bothModes ? mode : "all"), [rows, q, mode, bothModes]);
  const filtering = !!q.trim() || (bothModes && mode !== "all");

  const tools = rows.length > SEARCH_FROM || bothModes ? (
    <div className="rh-tools">
      {rows.length > SEARCH_FROM && (
        <label className="dsx-search rh-search">{/* 设计系统的搜索框：各主题都配好了样式，别自己再画框（会框里套框） */}
          <Icon name="search" size={14} />
          <input ref={searchRef} className="dsx-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder} aria-label="搜索历史记录" />
          {q && <button type="button" className="rh-search-x" onClick={() => { setQ(""); searchRef.current?.focus(); }} aria-label="清除搜索"><Icon name="x" size={12} /></button>}
        </label>
      )}
      {bothModes && (
        <div className="rh-modes" role="tablist" aria-label="类型">
          {([["all", "全部"], ["keyword", "词"], ["asin", "ASIN"]] as const).map(([v, label]) => (
            <button key={v} type="button" role="tab" aria-selected={mode === v} className={mode === v ? "on" : ""} onClick={() => setMode(v)}>{label}</button>
          ))}
        </div>
      )}
    </div>
  ) : null;

  const empty = filtering
    ? <div className="rh-empty">没有找到「{q.trim() || (mode === "asin" ? "ASIN" : "词")}」相关的报告</div>
    : <div className="rh-empty">还没有历史记录</div>;

  return { tools, shown, filtering, empty };
}

/**
 * 工具卡片里的历史（分析工具：ASIN 深度审计、广告搜索词诊断）：卡片里一块面板，条目和报告页的历史一样
 * （点整行 = 查看，删除悬停才出现），顶上一行写共几份、失败几份，右边放「清空失败」之类的操作。
 * 以前是表格，最后一列「查看」「删除」两个按钮挤在 60px 里叠成两行。
 */
export function HistoryPanel({ rows, summary, actions, placeholder }: {
  rows: HistoryRow[]; summary?: ReactNode; actions?: ReactNode; placeholder?: string;
}) {
  const { tools, shown, empty } = useHistoryFilter(rows, placeholder);
  return (
    <section className="rh-panel" aria-label="历史记录">
      <header className="rh-panel-hd">
        <span className="rh-panel-sum">{summary ?? <>共 <b className="dsx-num">{rows.length}</b> 份</>}</span>
        {tools}
        {actions && <span className="rh-panel-act">{actions}</span>}
      </header>
      {rows.length === 0 ? <div className="rh-empty">还没有历史记录</div>
        : shown.length ? <div className="rh-grid">{shown.map((r) => <Row key={r.key} r={r} grouped={false} />)}</div> : empty}
    </section>
  );
}

/** 只要条目、不要外框（专项分析卡片里的「最近的报告」「分析历史」：标题和展开按钮各卡片自己有）；一份一张小卡片 */
export function HistoryList({ rows }: { rows: HistoryRow[] }) {
  return <div className="rh-grid rh-list">{rows.map((r) => <Row key={r.key} r={r} grouped={false} />)}</div>;
}

function Row({ r, grouped = true }: { r: HistoryRow; grouped?: boolean }) {
  return (
    <div role="button" tabIndex={0} className={"rh-row" + (r.active ? " is-on" : "") + (r.live ? " is-live" : "")}
         aria-current={r.active || undefined} onClick={r.onOpen}
         onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); r.onOpen(); } }}>
      <div className="rh-r1">
        {r.select && (
          <input type="checkbox" className="rh-pick" checked={r.select.checked} disabled={r.select.disabled} aria-label={r.select.label}
                 onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()} onChange={r.select.onToggle} />
        )}
        {(r.badge || r.mode) && <span className={"rh-mode " + (r.mode || "tag")}>{r.badge || (r.mode === "asin" ? "ASIN" : "词")}</span>}
        <b title={r.title}>{r.title}</b>
        <time dateTime={new Date(r.ts).toISOString()} title={new Date(r.ts).toLocaleString()}>{timeLabel(r.ts, Date.now(), grouped)}</time>
      </div>
      <div className="rh-r2">
        {r.site && <span className="rh-site"><img src={FLAG_URL(r.site)} alt="" />{r.site}</span>}
        {r.status && <span className={"rh-st t-" + r.status.tone} title={r.status.title}>{r.status.label}</span>}
        <span className="rh-facts" title={r.facts.join(" · ") || undefined}>{r.facts.join(" · ")}</span>
        {r.metric && <span className={"rh-metric t-" + (r.metric.tone || "plain")}><small>{r.metric.label}</small>{r.metric.value}</span>}
        {r.onDelete && !r.live && (
          <button type="button" className="rh-del" aria-label={`删除「${r.title}」`} title="删除"
                  onClick={(e) => { e.stopPropagation(); r.onDelete!(); }} onKeyDown={(e) => e.stopPropagation()}>
            <Icon name="trash" size={13} />
          </button>
        )}
      </div>
    </div>
  );
}

function ClearButton({ count, onClear }: { count: number; onClear: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button type="button" className={"rh-clear" + (armed ? " armed" : "")}
            onClick={() => { if (armed) { setArmed(false); onClear(); } else setArmed(true); }}>
      {armed ? `确认清空 ${count} 份` : "清空"}
    </button>
  );
}

/**
 * 页头的「历史」按钮：份数、有在生成的就带一个跳动的点；抽屉开着时是按下的样子。
 * 内嵌时点它滚到表单下面那块，抽屉模式下开关抽屉（toggleHistory）。
 */
export function HistoryButton({ count, live, pressed, onClick }: { count: number; live: number; pressed: boolean; onClick: () => void }) {
  return (
    <button type="button" className={"dsx-btn ghost rh-btn" + (pressed ? " on" : "")} aria-pressed={pressed} onClick={onClick}
            title={live ? `${live} 份正在生成` : undefined}>
      <Icon name="history" size={15} />
      历史
      {count > 0 && <span className="rh-btn-n dsx-num">{count}</span>}
      {live > 0 && <i className="rh-btn-live" aria-label={`${live} 份正在生成`} />}
    </button>
  );
}

/**
 * 页头「历史」按钮按下：内嵌时滚到那块（抽屉不存在），否则开关抽屉。
 */
export function toggleHistory(inline: boolean, setOpen: (f: (o: boolean) => boolean) => void): void {
  if (inline) {
    document.getElementById("report-history")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  setOpen((o) => !o);
}
