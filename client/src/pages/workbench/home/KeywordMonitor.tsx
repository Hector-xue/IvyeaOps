import { useEffect, useRef, useState, useMemo } from "react";
import {
  listKeywords, addKeyword as apiAddKeyword, deleteKeyword, pulseKeyword,
  fetchKeywordExtendsCached, pulseKeywordExtends, deepKeywordExtendSales,
  type KeywordItem, type KeywordData, type KeywordExtendItem,
} from "../../../api/home";
import { dataSourceMeta, workbenchCard, type DataSourceId } from "../../../lib/dataSource";
import { runPool } from "../../../lib/pool";
import WarehouseRefresh from "./WarehouseRefresh";
import { useToast } from "../../../components/toast";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, InfoTip, Meter, Pill, Skeleton, StatGroup } from "../../../components/ds";

const STORAGE_KEY = "ivyea-ops-pulse-keywords-v1";

type CardState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; data: KeywordData; ts: number; cached?: boolean }
  | { kind: "err"; msg: string };

// Legacy localStorage list — read once to migrate to the server, then cleared.
function loadLegacyKeywords(): string[] {
  try { const r = localStorage.getItem(STORAGE_KEY); if (r) return JSON.parse(r); } catch {}
  return [];
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function num(v: any): number | null { const n = parseFloat(v); return isNaN(n) ? null : n; }

function fmtVol(v: number | null): string {
  if (v === null) return "—";
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 1_000) return (v / 1_000).toFixed(0) + "K";
  return String(v);
}

// Same provider-neutral 0–100 pressure formula the server derives for
// SellerSprite (sellersprite_service._competition_index): bounded share of
// competing products vs (products + searches).
function deriveCompetition(products: number | null, searches: number | null): number | null {
  if (products == null || searches == null) return null;
  return Math.max(0, Math.min(100, (100 * products) / Math.max(products + searches, 1)));
}

// Sorftime（2026-12 起）不再给搜索结果竞品数，改用「首页坑位竞争」：总坑位里平均每个位置有 r 个
// ASIN 轮流占过，竞争度 = 100 × (1 − 1/r)。r=1 → 0（首页很稳），r=2.46 → 59，r=4 → 75。
// 和服务端 source_health.fp_competition 同一个公式。
function fpCompetition(arr: unknown): number | null {
  if (!Array.isArray(arr)) return null;
  for (const item of arr) {
    const parts = String(item).split(",").map(x => x.trim());
    if (parts.length >= 4 && (parts[0].includes("总") || parts[0].toLowerCase().startsWith("total"))) {
      const r = parseFloat(parts[3]);
      return r > 0 ? Math.max(0, Math.min(100, 100 * (1 - 1 / r))) : null;
    }
  }
  return null;
}

function parseDetail(d: Record<string, any> | null) {
  if (!d) return null;
  // Live Sorftime wraps answers as { doc: {…field docs}, data: {…} }; keys are
  // English snake_case (monthly_search_volume …). Older Chinese keys kept as
  // fallbacks so a cached/legacy payload still renders.
  const root = d.data ?? d;
  const searchVolume = num(
    root.monthly_search_volume ?? root["月搜索量"] ?? root.searchVolume
    ?? root.search_volume ?? root.searches ?? null,
  );
  // SellerSprite ships a derived competitionIndex; Sorftime has no such field,
  // but exposes the competing-product count — derive the same index client-side
  // so the opportunity matrix / insight panels work on both providers.
  const competition = num(root.competitionIndex ?? root.competition_index ?? root.competition ?? null)
    ?? fpCompetition(root.pit_competition_of_fp)
    ?? deriveCompetition(
      num(root.search_result_competitor_count ?? root["搜索结果竞品数量"] ?? root.products ?? root.product_count ?? null),
      searchVolume,
    );
  return {
    searchVolume,
    competition,
    cpc:          num(root.recommended_cpc_bid ?? root["推荐cpc竞价"] ?? root.averageCpc
                      ?? root.average_cpc ?? root.cpc ?? root.ppc_bid ?? null),
    purchaseRate: num(root.purchaseRate ?? root.purchase_rate ?? root.buyRate ?? null),
  };
}

function parseTrend(t: Record<string, any> | null): number[] {
  if (!t) return [];
  // 现在（2026-12）：{ data: { search_volume_trend: ["202103", "137797", "202104", "134854", …] } }
  // ——「月份, 值」交替的平铺数组，-1 表示那个月没数据。更早是 "2024-05 search volume 144680" /
  // "2024年05月搜索量144680" 这种一条一个月的字符串。三种都认，按月份排好取最近 12 个月。
  const root = t.data ?? t;
  const arr: any[] = root.search_volume_trend ?? root["搜索量趋势"] ?? root.trend
    ?? root.results ?? root.items ?? (Array.isArray(root) ? root : []);
  if (!Array.isArray(arr)) return [];
  if (arr.length >= 2 && /^\d{6}$/.test(String(arr[0]).trim())) {
    const pairs: [string, number][] = [];
    for (let i = 0; i + 1 < arr.length; i += 2) {
      const k = String(arr[i]).trim(), v = parseFloat(String(arr[i + 1]));
      if (/^\d{6}$/.test(k) && !isNaN(v) && v >= 0) pairs.push([k, v]);
    }
    return pairs.sort((a, b) => a[0].localeCompare(b[0])).map(p => p[1]).slice(-12);
  }
  return arr
    .map((item: any) => {
      if (typeof item === "string") {
        const m = item.match(/(\d+)\s*$/);
        return m ? parseFloat(m[1]) : NaN;
      }
      return parseFloat(item?.searchVolume ?? item?.search_volume ?? item?.value ?? item?.searches ?? "");
    })
    .filter((n) => !isNaN(n))
    .slice(-12);
}

function trendDir(vals: number[]): "up" | "down" | "flat" | null {
  if (vals.length < 4) return null;
  const recent = vals.slice(-3).reduce((a, b) => a + b, 0) / 3;
  const older  = vals.slice(-6, -3).reduce((a, b) => a + b, 0) / Math.max(vals.slice(-6, -3).length, 1);
  const pct = (recent - older) / (older || 1);
  return pct > 0.05 ? "up" : pct < -0.05 ? "down" : "flat";
}

function compLevel(v: number | null) {
  if (v == null) return null;
  return v > 70 ? "high" : v > 40 ? "mid" : "low";
}

// ── Sparkline ─────────────────────────────────────────────────────────────────

function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const w = 96, h = 26;
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min || 1;
  const pts = values.map((v, i) => ({
    x: +((i / (values.length - 1)) * w).toFixed(1),
    y: +(h - ((v - min) / range) * (h - 6) - 3).toFixed(1),
  }));
  const linePts = pts.map(p => `${p.x},${p.y}`).join(" ");
  const fillPts = `0,${h} ${linePts} ${pts[pts.length - 1].x},${h}`;
  const last = pts[pts.length - 1];
  // 走势线一律品牌色：涨跌由旁边的箭头说，颜色不再兼职表达好坏（搜索量涨不一定是好事）
  return (
    <svg width={w} height={h} className="kw-spark" aria-hidden>
      <polygon points={fillPts} fill="var(--ds-series-1)" fillOpacity="0.1" />
      <polyline points={linePts} fill="none" stroke="var(--ds-series-1)" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last.x} cy={last.y} r="2.4" fill="var(--ds-series-1)" />
    </svg>
  );
}

// ── Summary bar ───────────────────────────────────────────────────────────────

function SummaryBar({ keywords, states }: { keywords: string[]; states: Record<string, CardState> }) {
  const loaded = keywords.filter(k => states[k]?.kind === "ok");
  const loading = keywords.filter(k => states[k]?.kind === "loading").length;

  let totVol = 0, volN = 0, compSum = 0, compN = 0, cpcSum = 0, cpcN = 0, highComp = 0, opps = 0;
  for (const k of loaded) {
    const d = parseDetail((states[k] as any).data.detail);
    if (d?.searchVolume != null) { totVol += d.searchVolume; volN++; }
    if (d?.competition != null) { compSum += d.competition; compN++; }
    if (d?.cpc != null) { cpcSum += d.cpc; cpcN++; }
    if ((d?.competition ?? 0) > 70) highComp++;
    if ((d?.competition ?? 101) < 40 && (d?.searchVolume ?? 0) > 2000) opps++;
  }
  const avgComp = compN ? Math.round(compSum / compN) : null;
  const avgCpc  = cpcN ? (cpcSum / cpcN) : null;

  return (
    <StatGroup cols={6} items={[
      { key: "n", color: "var(--viz-sales)", label: "监控词", icon: "hash", value: String(keywords.length) },
      { key: "vol", color: "var(--viz-traffic)", label: "合计月搜索", icon: "search", value: volN ? fmtVol(totVol) : "—" },
      { key: "comp", color: "var(--viz-refund)", label: "平均竞争指数", icon: "gauge", value: avgComp != null ? String(avgComp) : "—", hint: "0–100，越高越难做",
        tone: avgComp == null ? undefined : avgComp > 70 ? "bad" : avgComp >= 40 ? "warn" : "good" },
      { key: "cpc", color: "var(--viz-ads)", label: "平均 CPC", icon: "coins", value: avgCpc != null ? `$${avgCpc.toFixed(2)}` : "—" },
      { key: "opp", color: "var(--viz-sales)", label: "机会词", icon: "star", value: loaded.length ? String(opps) : "—", hint: "竞争指数 < 40 且月搜索 > 2,000", tone: opps ? "good" : undefined },
      { key: "loaded", label: loading > 0 ? "查询中" : "已加载", icon: "regenerate", value: loading > 0 ? String(loading) : `${loaded.length}/${keywords.length}` },
    ]} />
  );
}

// ── Insight panels ────────────────────────────────────────────────────────────

type InsightItem = { keyword: string; val: string };

function InsightPanel({ title, tone, items, emptyText, hint }: {
  title: string; tone: "good" | "info" | "bad"; items: InsightItem[]; emptyText: string; hint: string;
}) {
  return (
    <section className="dsx-card kw-ins">
      <div className="kw-ins-hd">
        <i className={"dsx-dot " + tone} />
        <span className="kw-ins-title">{title}</span>
        <span className="kw-ins-n dsx-num">{items.length}</span>
      </div>
      <div className="kw-ins-hint">{hint}</div>
      {items.length === 0
        ? <div className="kw-ins-empty">{emptyText}</div>
        : <ul className="kw-ins-list">
            {items.slice(0, 5).map(it => (
              <li key={it.keyword}><span className="kw-ins-kw">{it.keyword}</span><span className="kw-ins-v dsx-num">{it.val}</span></li>
            ))}
          </ul>}
    </section>
  );
}

function InsightPanels({ keywords, states }: { keywords: string[]; states: Record<string, CardState> }) {
  const loaded = keywords
    .filter(k => states[k]?.kind === "ok")
    .map(k => {
      const data = (states[k] as any).data;
      const d = parseDetail(data.detail);
      return { keyword: k, detail: d, dir: trendDir(parseTrend(data.trend)) };
    });

  if (loaded.length === 0) return null;

  const opportunities = loaded
    .filter(p => (p.detail?.competition ?? 101) < 40 && (p.detail?.searchVolume ?? 0) > 2000)
    .sort((a, b) => (b.detail?.searchVolume ?? 0) - (a.detail?.searchVolume ?? 0))
    .map(p => ({ keyword: p.keyword, val: fmtVol(p.detail?.searchVolume ?? null) }));

  const rising = loaded
    .filter(p => p.dir === "up")
    .sort((a, b) => (b.detail?.searchVolume ?? 0) - (a.detail?.searchVolume ?? 0))
    .map(p => ({ keyword: p.keyword, val: fmtVol(p.detail?.searchVolume ?? null) }));

  const alerts = loaded
    .filter(p => (p.detail?.competition ?? 0) > 70)
    .sort((a, b) => (b.detail?.competition ?? 0) - (a.detail?.competition ?? 0))
    .map(p => ({ keyword: p.keyword, val: `竞争 ${Math.round(p.detail?.competition ?? 0)}` }));

  return (
    <div className="dsx-grid c3">
      <InsightPanel title="低竞争机会词" tone="good" items={opportunities} emptyText="暂时没有低竞争、高搜索量的词" hint="竞争 < 40 且月搜索 > 2,000" />
      <InsightPanel title="趋势上升" tone="info" items={rising} emptyText="暂时没有趋势上升的词" hint="近几个月搜索量在涨" />
      <InsightPanel title="竞争预警" tone="bad" items={alerts} emptyText="当前没有高竞争词" hint="竞争指数 > 70" />
    </div>
  );
}

// ── Opportunity scatter plot ───────────────────────────────────────────────────

type PlotPoint = { keyword: string; competition: number; searchVolume: number };

const QUAD = [
  { key: "opp", label: "低竞高量 · 机会", color: "var(--x-good)" },
  { key: "war", label: "高量高竞 · 激战", color: "var(--x-warn)" },
  { key: "niche", label: "低竞低量 · 细分", color: "var(--x-info)" },
  { key: "avoid", label: "高竞低量 · 避开", color: "var(--x-bad)" },
];

function ScatterPlot({ points }: { points: PlotPoint[] }) {
  // 按实际宽度画（不靠 viewBox 等比缩放）：缩放会把 11px 的字放大成 18px
  const wrapRef = useRef<HTMLDivElement>(null);
  const [cw, setCw] = useState(640);
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((es) => { const w = es[0]?.contentRect.width; if (w && w > 0) setCw(Math.round(w)); });
    ro.observe(el);
    return () => ro.disconnect();
  }, [points.length >= 2]);
  if (points.length < 2) return null;

  const VW = cw, VH = 260;
  const L = 16, R = 16, T = 22, B = 26;
  // 点位离象限边缘留出余量：极值点原来正好落在边框上，和角上的轴说明叠在一起。
  const INSET = 16;
  const PW = VW - L - R, PH = VH - T - B;
  const midX = L + PW / 2, midY = T + PH / 2;

  const vols = points.map(p => Math.max(p.searchVolume, 200));
  const logMin = Math.log10(Math.min(...vols));
  const logMax = Math.log10(Math.max(...vols));
  const logRange = logMax - logMin || 1;

  const toX = (c: number) => L + INSET + (Math.min(Math.max(c, 0), 100) / 100) * (PW - INSET * 2);
  const toY = (v: number) => T + PH - INSET - ((Math.log10(Math.max(v, 200)) - logMin) / logRange) * (PH - INSET * 2);
  const quad = (cx: number, cy: number) => (cx < midX ? (cy < midY ? 0 : 2) : (cy < midY ? 1 : 3));

  return (
    <Card title="机会象限" desc="横轴竞争指数，纵轴月搜索量（对数）；左上角是值得做的词"
          actions={<div className="dsx-legend">{QUAD.map(q => <span key={q.key} className="dsx-legend-item"><i className="kw-q-dot" style={{ background: q.color }} />{q.label}</span>)}</div>}>
      <div ref={wrapRef} className="kw-scatter-wrap">
      <svg width={VW} height={VH} viewBox={`0 0 ${VW} ${VH}`} className="kw-scatter" role="img" aria-label="关键词机会象限">
        <rect x={L} y={T} width={PW} height={PH} rx="8" fill="none" stroke="var(--x-line)" />
        <line x1={midX} y1={T} x2={midX} y2={T + PH} stroke="var(--x-line-2)" strokeDasharray="4 4" />
        <line x1={L} y1={midY} x2={L + PW} y2={midY} stroke="var(--x-line-2)" strokeDasharray="4 4" />
        <text x={L} y={T - 8} className="kw-axis">搜索量 ↑</text>
        <text x={L} y={T + PH + 17} className="kw-axis">低竞争</text>
        <text x={L + PW} y={T + PH + 17} className="kw-axis" textAnchor="end">高竞争 →</text>
        {points.map(p => {
          const cx = toX(p.competition), cy = toY(p.searchVolume);
          const color = QUAD[quad(cx, cy)].color;
          const label = p.keyword.length > 18 ? p.keyword.slice(0, 17) + "…" : p.keyword;
          const right = cx > L + PW * 0.78;
          return (
            <g key={p.keyword}>
              <title>{`${p.keyword} · 竞争 ${Math.round(p.competition)} · 月搜 ${fmtVol(p.searchVolume)}`}</title>
              <circle cx={cx} cy={cy} r={6.5} fill={color} stroke="var(--x-card)" strokeWidth="2" />
              <text x={right ? cx - 10 : cx + 10} y={cy + 4} className="kw-label" textAnchor={right ? "end" : "start"}>{label}</text>
            </g>
          );
        })}
      </svg>
      </div>
    </Card>
  );
}

// ── Keyword card ──────────────────────────────────────────────────────────────

function KeywordRow({ keyword, state, marketplace, dataSource, onRemove, onRefresh, onAdd, isMonitored }: {
  keyword: string; state: CardState; marketplace: string;
  dataSource: DataSourceId;
  onRemove: () => void; onRefresh?: () => void;
  onAdd?: (kw: string) => void; isMonitored?: (kw: string) => boolean;
}) {
  const detail = state.kind === "ok" ? parseDetail(state.data.detail) : null;
  const trend  = state.kind === "ok" ? parseTrend(state.data.trend)   : [];
  const comp   = compLevel(detail?.competition ?? null);
  const dir    = trendDir(trend);
  const busy   = state.kind === "loading";
  const sourceName = dataSourceMeta(dataSource).name;

  const [open, setOpen] = useState(false);
  const [ext, setExt] = useState<KeywordExtendItem[] | null>(null);
  const [extBusy, setExtBusy] = useState(false);
  const [deepBusy, setDeepBusy] = useState(false);

  const toggleExt = async () => {
    const next = !open;
    setOpen(next);
    if (next && ext === null) {
      try { const c = await fetchKeywordExtendsCached(keyword, marketplace, dataSource); setExt(c.items ?? []); }
      catch { setExt([]); }
    }
  };
  const pullExt = async () => {
    setExtBusy(true);
    try { const r = await pulseKeywordExtends(keyword, marketplace, dataSource); setExt(r.items ?? []); }
    catch { /* ignore */ } finally { setExtBusy(false); }
  };
  const deepExt = async () => {
    setDeepBusy(true);
    try { const r = await deepKeywordExtendSales(keyword, marketplace, dataSource); setExt(r.items ?? []); }
    catch { /* ignore */ } finally { setDeepBusy(false); }
  };

  const ok = state.kind === "ok";
  const {direct, historyOnly} = dataSourceMeta(dataSource);
  const extra = state.kind==="ok" && (direct || historyOnly) ? state.data.detail : null;
  return (
    <>
      <tr className={open ? "kw-open" : undefined}>
        <td>
          <div className="kw-name">
            {!dataSource.startsWith("web:") && <button className={"ads-toggle" + (open ? " open" : "")} onClick={toggleExt} aria-expanded={open} title="拓展词">
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2l3 3-3 3" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
            </button>}
            <span className="kw-text">{keyword}</span>
            {dir && dir !== "flat" && <span className={"kw-dir " + dir} title={dir === "up" ? "近几个月在涨" : "近几个月在跌"}><Icon name={dir === "up" ? "trend-up" : "trend-down"} size={13} /></span>}
          </div>
        </td>
        {state.kind === "idle" ? (
          <td colSpan={5} className="kw-idle">
            <span>{historyOnly ? "本机暂无记录" : "还没拉过数据"}</span>
            {!historyOnly && <Button size="sm" icon="regenerate" onClick={onRefresh}>{dataSource.startsWith("web:") ? "查这一条" : "拉取（1 次调用）"}</Button>}
          </td>
        ) : state.kind === "loading" ? (
          <td colSpan={5}><div className="kw-loading"><i /><i /><i /></div></td>
        ) : state.kind === "err" ? (
          <td colSpan={5} className="kw-err">{state.msg}</td>
        ) : (
          <>
            <td className="num"><b>{fmtVol(detail?.searchVolume ?? null)}</b>
              {extra?.purchases!=null && <div className="muted">月购 {fmtVol(extra.purchases)}</div>}</td>
            <td className="kw-comp">
              {detail?.competition != null
                ? <Meter value={detail.competition / 100} tone={comp === "high" ? "bad" : comp === "mid" ? "warn" : "good"} label={String(Math.round(detail.competition))} />
                : <span className="muted">—</span>}
            </td>
            <td className="num">{detail?.cpc != null ? (extra?"": "$")+detail.cpc.toFixed(2) : "—"}</td>
            <td className="num">{detail?.purchaseRate != null ? `${(detail.purchaseRate * 100).toFixed(1)}%` : "—"}</td>
            <td>{trend.length >= 2 ? <span className="kw-trend"><Sparkline values={trend} /><small>{trend.length} 个月</small></span> : <span className="muted">—</span>}</td>
          </>
        )}
        <td className="kw-when">{ok && historyOnly ? new Date(state.ts).toLocaleDateString() : ok ? <>{state.cached ? "缓存 · " : ""}{new Date(state.ts).toLocaleString("zh-CN", {
          ...(dataSource.startsWith("web:") ? {month:"numeric", day:"numeric"} as const : {}), hour:"2-digit", minute:"2-digit"
        })}</> : ""}</td>
        {!historyOnly && <td className="kw-act">
          {onRefresh && state.kind !== "idle" && (
            <button className="ac-icon" onClick={onRefresh} disabled={busy} title={dataSource.startsWith("web:") ? "按所选网页来源的授权查询这一条" : `实时刷新（消耗 1 次 ${sourceName} 调用）`} aria-label="刷新">
              <Icon name="regenerate" size={15} className={busy ? "ac-spin" : undefined} />
            </button>
          )}
          <button className="ac-icon" onClick={onRemove} title="移除" aria-label="移除"><Icon name="close" size={15} /></button>
        </td>}
      </tr>

      {open && (
        <tr className="kw-ext-row">
          <td colSpan={8}>
            <div className="kw-ext">
              <div className="kw-ext-hd">
                <span className="kw-ext-title">「{keyword}」的拓展词</span>
                <span className="kw-ext-actions">
                  <Button size="sm" onClick={pullExt} disabled={extBusy}>{extBusy ? "拉取中…" : (ext && ext.length ? "刷新拓展词" : "拉取拓展词")}</Button>
                  <Button size="sm" kind="ghost" onClick={deepExt} disabled={deepBusy || !ext || !ext.length}
                    title={dataSource === "sellersprite" ? "用卖家精灵月购买量补充出单佐证" : "对前若干拓展词查 TOP 产品月销量作为出单佐证（每词消耗 1 次 Sorftime）"}>
                    {deepBusy ? "评估中…" : "深度出单佐证"}
                  </Button>
                </span>
              </div>
              {ext === null ? <Skeleton rows={3} /> : ext.length === 0 ? (
                <div className="kw-ext-none">还没有拓展词。点「拉取拓展词」，消耗 1 次 {sourceName} 调用。</div>
              ) : (
                <>
                  <table className="kw-ext-tbl">
                    <thead><tr><th>关键词</th><th className="num">月搜</th><th className="num">CPC</th><th>机会分</th><th className="num">出单佐证</th><th></th></tr></thead>
                    <tbody>
                      {ext.map(it => {
                        const monitored = isMonitored?.(it.keyword) ?? false;
                        return (
                          <tr key={it.keyword}>
                            <td title={it.keyword}>{it.related && <i className="kw-rel" title="高相关" />}{it.keyword}</td>
                            <td className="num">{it.monthly_search != null ? fmtVol(it.monthly_search) : "—"}</td>
                            <td className="num">{it.cpc != null ? `$${it.cpc.toFixed(2)}` : "—"}</td>
                            <td><Meter value={(it.score || 0) / 100} label={String(it.score)} /></td>
                            <td className="num">{it.evidence_sales != null ? fmtVol(it.evidence_sales) : "—"}</td>
                            <td className="kw-ext-add">
                              {onAdd && (monitored
                                ? <Pill tone="good" dot>已监控</Pill>
                                : <Button size="sm" kind="ghost" icon="plus" onClick={() => onAdd(it.keyword)}>监控</Button>)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <div className="kw-ext-foot">机会分 ≈ 需求（月搜）× 商业意图（CPC）；出单佐证 = 这个词 TOP 产品月销量的中位数（深度评估后才有）</div>
                </>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

// ── Main ──────────────────────────────────────────────────────────────────────

const SUGGESTED = ["wireless earbuds", "yoga mat", "phone stand", "led strip lights", "air fryer", "ring light"];

export default function KeywordMonitor({ marketplace, dataSource }: { marketplace: string; dataSource: DataSourceId }) {
  const [items, setItems] = useState<KeywordItem[]>([]);
  const [states, setStates] = useState<Record<string, CardState>>({});
  const [input, setInput] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const notify = useToast();
  const sourceName = dataSourceMeta(dataSource).name;

  const {direct, historyOnly} = dataSourceMeta(dataSource);
  const keywords = items.filter(it => it.marketplace === marketplace).map(it => it.keyword);
  const idByKw = (kw: string) => items.find(it => it.keyword === kw && it.marketplace === marketplace)?.id;

  // Cache-first load (+ one-time migration of legacy localStorage list). No
  // Provider call on open — cards render from source-isolated server cache.
  const request = useRef(0);
  const [watchVersion, setWatchVersion] = useState(0);
  const loadCache = async () => {
    const seq = ++request.current;
    try {
      // Migrate any legacy localStorage keywords to the server (list only).
      const legacy = historyOnly ? [] : loadLegacyKeywords();
      if (legacy.length > 0) {
        const existing = await listKeywords(dataSource);
        const have = new Set(existing.filter(e => e.marketplace === marketplace).map(e => e.keyword));
        for (const kw of legacy) {
          if (!have.has(kw)) await apiAddKeyword(kw, marketplace, dataSource).catch(() => {});
        }
        try { localStorage.removeItem(STORAGE_KEY); } catch {}
      }
      const list = await listKeywords(dataSource);
      if (seq !== request.current) return;
      setItems(list);
      const next: Record<string, CardState> = {};
      for (const it of list.filter(e => e.marketplace === marketplace)) {
        next[it.keyword] = it.data
          ? { kind: "ok", data: it.data, ts: it.data_ts ?? it.ts, cached: true }
          : { kind: "idle" };
      }
      setStates(next);
      setWatchVersion(v => v || 1);
    } catch { if (seq === request.current) notify("error", "无法读取关键词监控记录，请刷新重试"); }
  };

  useEffect(() => { loadCache(); /* eslint-disable-next-line */ }, [marketplace, dataSource]);

  // Live pulse one keyword (spends quota) — explicit only.
  const web = dataSource.startsWith("web:");
  const fetchOne = async (kw: string, batch = false, force=false) => {
    setStates(p => ({ ...p, [kw]: { kind: "loading" } }));
    try {
      const card = await workbenchCard(dataSource, "keyword", kw, marketplace, {batch,force});
      if (card) {
        setStates(p => ({ ...p, [kw]: { kind: "ok", data: card.data as KeywordData,
          ts: Date.parse(card.fetched_at), cached: card.cached } }));
        return;
      }
      const data = await pulseKeyword(kw, marketplace, dataSource);
      setStates(p => ({ ...p, [kw]: { kind: "ok", data, ts: Date.now(), cached: false } }));
    } catch (e: any) {
      setStates(p => ({ ...p, [kw]: { kind: "err", msg: e?.message || "请求失败" } }));
    }
  };

  const refreshAll = async () => {
    if (keywords.length === 0) return;
    setRefreshing(true);
    await runPool(keywords, kw => fetchOne(kw, true));
    setRefreshing(false);
  };

  const addOne = async (raw: string) => {
    const kw = raw.trim().toLowerCase();
    if (!kw || keywords.includes(kw)) return;
    try {
      const created = await apiAddKeyword(kw, marketplace, dataSource);
      setItems(p => [...p, { id: created.id, keyword: kw, marketplace, data_source: dataSource, label: "", ts: Date.now(), data: null, data_ts: null }]);
      if (direct) setWatchVersion(v => v+1);
      else void fetchOne(kw);
    } catch (e: any) {
      notify("error", `添加关键词失败：${e?.message || "请求失败"}`);
    }
  };

  const addKeyword = async () => {
    const kw = input.trim().toLowerCase();
    if (!kw || keywords.includes(kw)) { setInput(""); return; }
    setInput("");
    await addOne(kw);
    inputRef.current?.focus();
  };

  const removeKeyword = async (kw: string) => {
    const id = idByKw(kw);
    if (id) await deleteKeyword(id).catch(() => notify("warn", `「${kw}」服务端删除失败，刷新后可能回来`));
    setItems(p => p.filter(it => !(it.keyword === kw && it.marketplace === marketplace)));
    setStates(p => { const n = { ...p }; delete n[kw]; return n; });
  };

  // Sort: ok (by search vol desc) → loading → idle/err
  const sorted = useMemo(() => [...keywords].sort((a, b) => {
    const sa = states[a], sb = states[b];
    if (sa?.kind === "ok" && sb?.kind === "ok") {
      const da = parseDetail((sa as any).data.detail);
      const db = parseDetail((sb as any).data.detail);
      return (db?.searchVolume ?? 0) - (da?.searchVolume ?? 0);
    }
    if (sa?.kind === "ok") return -1;
    if (sb?.kind === "ok") return 1;
    if (sa?.kind === "loading") return -1;
    if (sb?.kind === "loading") return 1;
    return 0;
  }), [keywords, states]);

  // Scatter data: only keywords with both competition + searchVolume
  const scatterPoints = useMemo((): PlotPoint[] =>
    sorted.flatMap(k => {
      if (states[k]?.kind !== "ok") return [];
      const d = parseDetail((states[k] as any).data.detail);
      if (d?.competition == null || d?.searchVolume == null) return [];
      return [{ keyword: k, competition: d.competition, searchVolume: d.searchVolume }];
    }),
  [sorted, states]);

  const addBox = (
    <span className="mt-add">
      <Icon name="plus" size={14} />
      <input ref={inputRef} className="dsx-input" value={input}
        onChange={e => setInput(e.target.value)} onKeyDown={e => e.key === "Enter" && addKeyword()}
        placeholder="添加关键词，回车" aria-label="添加关键词" />
    </span>
  );

  return (
    <div className="dsx-stack">
      {direct && watchVersion > 0 && <WarehouseRefresh key={watchVersion} scope="keyword" site={marketplace} reload={loadCache}/>}
      {keywords.length === 0 ? (
        <Card>
          <EmptyState icon="search" title={historyOnly ? "本站暂无监控关键词" : "添加你关注的关键词"}
            desc={web ? dataSourceMeta(dataSource).note : "自动拉取搜索量、竞争指数、CPC 和月度趋势，并按机会象限归类。打开页面看的是缓存，刷新才消耗数据源调用。"}
            action={!historyOnly &&
              <div className="kw-onboard">
                <div className="mt-onboard-add">{addBox}<Button kind="primary" onClick={addKeyword} disabled={!input.trim()}>添加</Button></div>
                <div className="kw-examples">
                  <span>试试</span>
                  {SUGGESTED.map(ex => (
                    <button key={ex} onClick={() => { setInput(ex); inputRef.current?.focus(); }}>{ex}</button>
                  ))}
                </div>
              </div>
            } />
        </Card>
      ) : (
        <>
          {!historyOnly && <div className="ads-toolbar">
            <div className="dsx-toolbar-start">
              {addBox}
              <Button onClick={addKeyword} disabled={!input.trim()}>添加</Button>
            </div>
            <div className="dsx-toolbar-end">
              {web ? <span className="ads-asof">{dataSourceMeta(dataSource).note}</span> :
                <span className="ads-asof am-hint">打开页面看的是缓存<InfoTip>点「全部刷新」或行尾的刷新才实时拉取：每个词消耗 1 次 {sourceName} 调用。</InfoTip></span>}
              {!direct && <Button icon="regenerate" onClick={refreshAll} disabled={refreshing || keywords.length === 0}>{refreshing ? "查询中…" : web ? "全部仅读库" : "全部刷新"}</Button>}
            </div>
          </div>}

          <SummaryBar keywords={keywords} states={states} />
          <InsightPanels keywords={keywords} states={states} />
          <ScatterPlot points={scatterPoints} />

          <Card flush title="关键词" desc={web ? "按月搜索量排序，未提供的指标显示为横线" : "按月搜索量从高到低；点行首的箭头看拓展词"}>
            <div className="dsx-table-wrap">
              <table className="dsx-table kw-tbl">
                <thead>
                  <tr>
                    <th>关键词</th><th className="num">月搜索量</th><th>竞争指数</th><th className="num">CPC</th>
                    <th className="num">购买率</th><th>走势</th><th>更新</th>{!historyOnly && <th></th>}
                  </tr>
                </thead>
                <tbody>
                  {sorted.map(kw => (
                    <KeywordRow key={kw} keyword={kw} state={states[kw] ?? { kind: "idle" }} marketplace={marketplace} dataSource={dataSource}
                      onRemove={() => removeKeyword(kw)} onRefresh={() => fetchOne(kw,false,true)}
                      onAdd={addOne} isMonitored={(w) => keywords.includes(w.toLowerCase())} />
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
