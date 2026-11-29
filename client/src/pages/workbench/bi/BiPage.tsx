import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  biExportUrl, biOverview, biStatus, biSync, biTable,
  type BiFilter, type BiOverview, type BiRow, type BiStatus, type BiTable,
} from "../../../api/bi";
import { errText } from "../../../lib/errText";
import { saveUrl } from "../../../lib/saveBlob";
import { AsinLink, Chips, fmtMoney } from "../../../components/insights/ui";
import { BiTableView, BiTrend, KpiGrid, M, type Col, type MetricDef } from "./biShared";

/**
 * 经营分析（BI）—— 生意整体怎么样、为什么这样。
 *
 * 和「我的店铺」的分工：店铺页回答「今天要做什么」，这里回答「这段时间做得怎么样」。
 * 数据只读本地数据仓（领星「产品表现」按天同步进来），打开页面不调用领星。
 * 口径说明在后端 services/bi/query.py 顶部，前端不重算任何比率。
 */

type Tab = "overview" | "sales" | "ads" | "profit" | "detail";
type RangeKey = "7" | "30" | "90" | "lastm" | "thism" | "custom";
const TABS: { key: Tab; label: string }[] = [
  { key: "overview", label: "总览" }, { key: "sales", label: "销售与流量" },
  { key: "ads", label: "广告" }, { key: "profit", label: "利润" }, { key: "detail", label: "明细" },
];

const iso = (d: Date) => {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
};

/** 时间范围 → 起止日。都截至**昨天**：今天的数据还在跑，放进来会把趋势尾巴拉低。 */
function rangeOf(key: RangeKey, custom: { start: string; end: string }): { start: string; end: string } {
  const today = new Date();
  const y = new Date(today); y.setDate(today.getDate() - 1);
  if (key === "custom") return custom;
  if (key === "thism") return { start: iso(new Date(today.getFullYear(), today.getMonth(), 1)), end: iso(y) };
  if (key === "lastm") {
    const s = new Date(today.getFullYear(), today.getMonth() - 1, 1);
    const e = new Date(today.getFullYear(), today.getMonth(), 0);
    return { start: iso(s), end: iso(e) };
  }
  const s = new Date(y); s.setDate(y.getDate() - (Number(key) - 1));
  return { start: iso(s), end: iso(y) };
}

const LS = "ivyea-ops.bi.v1";
function readPrefs(): { range: RangeKey; sids: number[]; compare: boolean } {
  try {
    const v = JSON.parse(localStorage.getItem(LS) || "{}");
    return { range: v.range || "30", sids: Array.isArray(v.sids) ? v.sids : [], compare: v.compare !== false };
  } catch { return { range: "30", sids: [], compare: true }; }
}

export default function BiPage() {
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS.find((t) => t.key === params.get("tab"))?.key) || "overview";
  const setTab = (t: Tab) => setParams((p) => { const n = new URLSearchParams(p); n.set("tab", t); return n; }, { replace: true });

  const prefs = useMemo(readPrefs, []);
  const [range, setRange] = useState<RangeKey>(prefs.range);
  const [custom, setCustom] = useState(() => rangeOf("30", { start: "", end: "" }));
  const [sids, setSids] = useState<number[]>(prefs.sids);
  const [compare, setCompare] = useState(prefs.compare);
  useEffect(() => { localStorage.setItem(LS, JSON.stringify({ range, sids, compare })); }, [range, sids, compare]);

  const r = rangeOf(range, custom);
  const filter: BiFilter = useMemo(() => ({ start: r.start, end: r.end, sids, compare }),
    [r.start, r.end, sids, compare]);

  const [status, setStatus] = useState<BiStatus | null>(null);
  const [statusErr, setStatusErr] = useState("");
  const loadStatus = useCallback(async () => {
    try { setStatus(await biStatus()); setStatusErr(""); }
    catch (e) { setStatusErr(errText(e, "读取同步状态失败")); }
  }, []);
  useEffect(() => { void loadStatus(); }, [loadStatus]);
  // 同步进行中时每 5 秒看一次进度，完了就停
  useEffect(() => {
    if (!status?.progress.running) return;
    const t = window.setInterval(() => { void loadStatus(); }, 5000);
    return () => window.clearInterval(t);
  }, [status?.progress.running, loadStatus]);

  const hasData = (status?.coverage.rows || 0) > 0;
  const storeList = status?.stores || [];
  // 同步跑完一轮时让各标签重新取数
  const [dataTick, setDataTick] = useState(0);
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !status?.progress.running) setDataTick((n) => n + 1);
    wasRunning.current = !!status?.progress.running;
  }, [status?.progress.running]);

  return (
    <div className="bi-page">
      <div className="bi-head">
        <h1 className="ptitle bi-title">经营分析</h1>
        {status && <SyncChip status={status} onSync={async () => { await biSync(false); await loadStatus(); }} />}
      </div>

      <div className="bi-filters">
        <Chips<RangeKey> value={range} onChange={setRange} options={[
          { value: "7", label: "近 7 天" }, { value: "30", label: "近 30 天" }, { value: "90", label: "近 90 天" },
          { value: "thism", label: "本月" }, { value: "lastm", label: "上月" }, { value: "custom", label: "自定义" },
        ]} />
        {range === "custom" && (
          <span className="bi-dates">
            <input type="date" className="inp" value={custom.start} max={custom.end}
                   onChange={(e) => setCustom((c) => ({ ...c, start: e.target.value }))} />
            <span>至</span>
            <input type="date" className="inp" value={custom.end} min={custom.start}
                   onChange={(e) => setCustom((c) => ({ ...c, end: e.target.value }))} />
          </span>
        )}
        <span className="ov-spacer" />
        {storeList.length > 1 && <StorePicker stores={storeList} value={sids} onChange={setSids} />}
        <label className="bi-compare">
          <input type="checkbox" checked={compare} onChange={(e) => setCompare(e.target.checked)} />
          对比上一期
        </label>
      </div>

      {statusErr && <div className="ov-error">{statusErr}</div>}
      {status && !hasData ? (
        <Onboarding status={status} onEnable={async () => { await biSync(true); await loadStatus(); }} />
      ) : status && (
        <>
          <div className="home-tabs bi-tabs">
            {TABS.map((t) => (
              <button key={t.key} className={"home-tab" + (tab === t.key ? " active" : "")} onClick={() => setTab(t.key)}>
                <span className="home-tab-label">{t.label}</span>
              </button>
            ))}
          </div>
          <div className="bi-body wb-enter" key={tab}>
            {tab === "overview" && <OverviewTab filter={filter} tick={dataTick} />}
            {tab === "sales" && <FocusTab filter={filter} tick={dataTick} focus="sales" />}
            {tab === "ads" && <FocusTab filter={filter} tick={dataTick} focus="ads" />}
            {tab === "profit" && <FocusTab filter={filter} tick={dataTick} focus="profit" />}
            {tab === "detail" && <DetailTab filter={filter} tick={dataTick} />}
          </div>
        </>
      )}
    </div>
  );
}

/* ── 同步状态 ─────────────────────────────────────────────────────────────── */

function SyncChip({ status, onSync }: { status: BiStatus; onSync: () => Promise<void> }) {
  const p = status.progress;
  const broken = status.connection.ok === false;
  const lasts = status.coverage.stores.map((s) => s.last).filter(Boolean).sort();
  const last = lasts[lasts.length - 1];
  const [busy, setBusy] = useState(false);
  return (
    <div className="bi-sync">
      {p.running ? (
        <span className="bi-sync-state">正在同步 {p.done}/{p.total}</span>
      ) : broken ? (
        <span className="bi-sync-state bad" title={`${status.connection.error}\n${status.connection.hint}`}>领星连不上，同步已暂停</span>
      ) : last ? (
        <span className="bi-sync-state">数据到 {last.slice(5)} · {status.coverage.stores.length} 个店{status.enabled ? "" : " · 自动同步已关"}</span>
      ) : null}
      {broken && <Link className="ov-link-btn" to="/store?panel=config">怎么修</Link>}
      <button className="cp-btn" disabled={busy || p.running}
              onClick={async () => { setBusy(true); try { await onSync(); } finally { setBusy(false); } }}>
        {p.running ? "同步中…" : "立即同步"}
      </button>
    </div>
  );
}

function Onboarding({ status, onEnable }: { status: BiStatus; onEnable: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const p = status.progress;
  const broken = status.connection.ok === false;
  if (!status.lingxing_configured || !status.lingxing_enabled) {
    return (
      <div className="bi-onboard">
        <h2>先接上领星</h2>
        <p>经营分析的数据来自领星的「产品表现」。在「我的店铺 → 领星工具 → 配置」里填好凭证、打开数据总开关后再回来。</p>
        <Link className="cp-btn primary" to="/store?panel=config">去配置领星</Link>
      </div>
    );
  }
  if (p.running) {
    return (
      <div className="bi-onboard">
        <h2>正在拉数据</h2>
        <p>先拉最近的日子，几分钟后就能看到最近一周；{status.backfill_days} 天全部拉完大约需要 {Math.ceil((status.stores.length * status.backfill_days * 1.4) / 60)} 分钟。</p>
        <div className="bi-progress"><i style={{ width: `${p.total ? (p.done / p.total) * 100 : 0}%` }} /></div>
        <p className="ov-muted">{p.done} / {p.total}</p>
      </div>
    );
  }
  return (
    <div className="bi-onboard">
      <h2>{status.enabled ? "数据仓还是空的" : "开启经营分析"}</h2>
      {broken ? (
        <p>
          领星现在连不上（{status.connection.error}）。{status.connection.hint}
          {status.enabled ? " 修好后会自动开始拉数据。" : " 可以先开启自动同步，修好后会自动开始拉数据。"}
        </p>
      ) : (
        <p>
          把领星「产品表现」按天存到本机，之后看趋势、做对比都不再调用领星。先拉最近的日子，
          最近 {status.backfill_days} 天约 {Math.ceil((Math.max(status.stores.length, 1) * status.backfill_days * 1.4) / 60)} 分钟拉完，之后每天自动补。
        </p>
      )}
      <p className="ov-muted">这个接口的调用配额是整个领星账号所有应用共享的，同步会和你其他接领星的系统一起排队。</p>
      <div className="bi-onboard-actions">
        {broken && <Link className="cp-btn primary" to="/store?panel=config">怎么修</Link>}
        {(!broken || !status.enabled) && (
          <button className={"cp-btn" + (broken ? "" : " primary")} disabled={busy}
                  onClick={async () => { setBusy(true); try { await onEnable(); } finally { setBusy(false); } }}>
            {status.enabled ? "立即同步" : "开启自动同步"}
          </button>
        )}
      </div>
    </div>
  );
}

function StorePicker({ stores, value, onChange }: {
  stores: BiStatus["stores"]; value: number[]; onChange: (v: number[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const label = value.length === 0 ? "全部店铺"
    : value.length === 1 ? (stores.find((s) => s.sid === value[0])?.name || "1 个店铺") : `${value.length} 个店铺`;
  const toggle = (sid: number) => onChange(value.includes(sid) ? value.filter((x) => x !== sid) : [...value, sid]);
  return (
    <div className="bi-stores" ref={ref}>
      <button className="cp-btn" onClick={() => setOpen((o) => !o)}>{label}</button>
      {open && (
        <div className="bi-stores-menu">
          <button className="bi-stores-all" onClick={() => onChange([])}>全部店铺</button>
          {stores.map((s) => (
            <label key={s.sid}>
              <input type="checkbox" checked={value.includes(s.sid)} onChange={() => toggle(s.sid)} />
              {s.name}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

/* ── 数据加载（事件驱动 + 序号防串）───────────────────────────────────────── */

function useLoad<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  useEffect(() => {
    const my = ++seq.current;
    setLoading(true);
    setErr("");
    fn().then((d) => { if (my === seq.current) setData(d); })
      .catch((e) => { if (my === seq.current) setErr(errText(e, "读取失败")); })
      .finally(() => { if (my === seq.current) setLoading(false); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, err, loading };
}

function Incomplete({ ov }: { ov: BiOverview }) {
  const missing = ov.days - ov.complete_days;
  if (missing <= 0) return null;
  return <div className="ov-muted bi-note">这段时间有 {missing} 天还没同步全（{ov.complete_days}/{ov.days} 天完整），图上这些天先不画。</div>;
}

/* ── 总览 ─────────────────────────────────────────────────────────────────── */

const TREND_CHOICES: MetricDef[] = [M.amount, M.order_items, M.sessions_total, M.spend, M.predict_gross_profit];

function OverviewTab({ filter, tick }: { filter: BiFilter; tick: number }) {
  const { data: ov, err, loading } = useLoad(() => biOverview(filter), [filter, tick]);
  const [trend, setTrend] = useState<string>("amount");
  if (err) return <div className="ov-error">{err}</div>;
  if (loading && !ov) return <Skeleton />;
  if (!ov) return null;
  const cur = ov.currency;
  const metric = TREND_CHOICES.find((m) => m.key === trend) || M.amount;
  return (
    <div className="bi-stack">
      <KpiGrid currency={cur} cur={ov.totals} prev={ov.prev?.totals}
               defs={[M.amount, M.order_items, M.aov, M.cvr, M.spend, M.tacos, M.predict_gross_profit, M.margin]} />
      {ov.prev && <div className="ov-muted bi-note">对比 {ov.prev.start} 至 {ov.prev.end}。金额单位 {cur}（领星按它的汇率折算）。</div>}
      <section className="bi-section">
        <div className="bi-section-hd">
          <h2>每日走势</h2>
          <Chips value={trend} onChange={setTrend} options={TREND_CHOICES.map((m) => ({ value: m.key, label: m.label }))} />
        </div>
        <BiTrend series={ov.series} metrics={[metric]} currency={cur} prev={ov.prev?.series} />
        <Incomplete ov={ov} />
      </section>
      {ov.movers && (ov.movers.up.length > 0 || ov.movers.down.length > 0) && (
        <div className="bi-grid2">
          <Movers title="拉动最多" rows={ov.movers.up} currency={cur} />
          <Movers title="拖累最多" rows={ov.movers.down} currency={cur} />
        </div>
      )}
      <section className="bi-section">
        <div className="bi-section-hd"><h2>按店铺</h2></div>
        <BiTableView rows={ov.stores} dim="store" sort="amount" desc onSort={() => undefined} currency={cur}
                     compare={filter.compare}
                     cols={[M.amount, M.order_items, M.cvr, M.spend, M.tacos, M.predict_gross_profit, M.margin, M.refund_rate]
                       .map((d) => ({ key: d.key, label: d.label, def: d, sortable: false }))} />
      </section>
    </div>
  );
}

function Movers({ title, rows, currency }: { title: string; rows: BiRow[]; currency: string }) {
  return (
    <section className="bi-section">
      <div className="bi-section-hd"><h2>{title}</h2><span className="ov-muted">按销售额变化</span></div>
      {rows.length === 0 ? <div className="ov-muted">没有。</div> : (
        <ul className="ad-list">
          {rows.map((r) => (
            <li key={`${r.sid}:${r.asin}`}>
              <span className="ad-list-when"><AsinLink asin={r.asin || ""} /></span>
              <span className="bi-mover-name" title={r.item_name}>{r.item_name || r.store}</span>
              <span className={"ad-list-v" + ((r.amount_delta || 0) < 0 ? " ov-neg" : "")}>
                {(r.amount_delta || 0) > 0 ? "+" : ""}{fmtMoney(r.amount_delta ?? null, currency)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/* ── 销售与流量 / 广告 / 利润：同一个骨架，不同的指标 ─────────────────────── */

const FOCUS: Record<"sales" | "ads" | "profit", {
  kpis: MetricDef[]; trend: MetricDef[]; cols: MetricDef[]; sort: string; desc: boolean; note?: string;
}> = {
  sales: {
    kpis: [M.amount, M.order_items, M.volume, M.aov, M.sessions_total, M.page_views_total, M.cvr, M.buy_box, M.refund_rate],
    trend: [M.sessions_total, M.cvr],
    cols: [M.amount, M.order_items, M.sessions_total, M.cvr, M.buy_box, M.refund_rate],
    sort: "amount", desc: true,
  },
  ads: {
    kpis: [M.spend, M.ad_sales_amount, M.acos, M.tacos, M.roas, M.cpc, M.ctr, M.ad_order_share],
    trend: [M.spend, M.tacos],
    cols: [M.spend, M.ad_sales_amount, M.acos, M.tacos, M.amount],
    sort: "spend", desc: true,
  },
  profit: {
    kpis: [M.predict_gross_profit, M.margin, M.gross_profit, M.settled_margin, M.amount, M.spend, M.return_count],
    trend: [M.predict_gross_profit, M.margin],
    cols: [M.amount, M.predict_gross_profit, M.margin, M.tacos, M.refund_rate],
    sort: "predict_gross_profit", desc: false,
    note: "订单毛利按下单时估算，当天就有数；结算毛利要等亚马逊结算，最近一两周会偏低。表格按订单毛利从低到高排，亏钱的在最前。",
  },
};

function FocusTab({ filter, tick, focus }: { filter: BiFilter; tick: number; focus: "sales" | "ads" | "profit" }) {
  const cfg = FOCUS[focus];
  const [sort, setSort] = useState(cfg.sort);
  const [desc, setDesc] = useState(cfg.desc);
  const ov = useLoad(() => biOverview(filter), [filter, tick]);
  const tb = useLoad(() => biTable(filter, { dim: "asin", sort, desc, limit: 50 }), [filter, tick, sort, desc]);
  const onSort = (k: string) => { if (k === sort) setDesc((d) => !d); else { setSort(k); setDesc(true); } };
  if (ov.err) return <div className="ov-error">{ov.err}</div>;
  if (ov.loading && !ov.data) return <Skeleton />;
  if (!ov.data) return null;
  const cur = ov.data.currency;
  return (
    <div className="bi-stack">
      <KpiGrid currency={cur} cur={ov.data.totals} prev={ov.data.prev?.totals} defs={cfg.kpis} />
      {cfg.note && <div className="ov-muted bi-note">{cfg.note}</div>}
      <section className="bi-section">
        <div className="bi-section-hd"><h2>{cfg.trend.map((m) => m.label).join(" 与 ")}</h2></div>
        <BiTrend series={ov.data.series} metrics={cfg.trend} currency={cur} />
        <Incomplete ov={ov.data} />
      </section>
      <section className="bi-section">
        <div className="bi-section-hd">
          <h2>ASIN</h2>
          <Link className="ov-link-btn" to="/bi?tab=detail">看全部明细</Link>
        </div>
        {tb.err ? <div className="ov-error">{tb.err}</div> : tb.data && (
          tb.data.rows.length === 0 ? <div className="ov-empty">这段时间没有数据。</div> : (
            <BiTableView rows={tb.data.rows} dim="asin" sort={sort} desc={desc} onSort={onSort} currency={cur}
                         compare={filter.compare} cols={cfg.cols.map((d) => ({ key: d.key, label: d.label, def: d }))} />
          )
        )}
      </section>
    </div>
  );
}

/* ── 明细 ─────────────────────────────────────────────────────────────────── */

const DETAIL_COLS: MetricDef[] = [
  M.amount, M.order_items, M.volume, M.aov, M.sessions_total, M.cvr, M.buy_box,
  M.spend, M.acos, M.tacos, M.predict_gross_profit, M.margin, M.refund_rate,
];

function DetailTab({ filter, tick }: { filter: BiFilter; tick: number }) {
  const [dim, setDim] = useState<BiTable["dim"]>("asin");
  const [sort, setSort] = useState("amount");
  const [desc, setDesc] = useState(true);
  // ASIN 详情页「在经营分析里看」带着 ?q=<ASIN> 进来
  const [q, setQ] = useState(() => new URLSearchParams(window.location.search).get("q") || "");
  const [qDeb, setQDeb] = useState(q);
  useEffect(() => { const t = window.setTimeout(() => setQDeb(q.trim()), 300); return () => window.clearTimeout(t); }, [q]);
  const tb = useLoad(() => biTable(filter, { dim, sort, desc, limit: 500, q: qDeb }), [filter, tick, dim, sort, desc, qDeb]);
  const onSort = (k: string) => { if (k === sort) setDesc((d) => !d); else { setSort(k); setDesc(true); } };
  const [exporting, setExporting] = useState(false);
  const cols: Col[] = [
    ...DETAIL_COLS.map((d) => ({ key: d.key, label: d.label, def: d })),
    ...(dim !== "store" ? [
      { key: "avg_star", label: "评分", sortable: false, render: (r: BiRow) => (r.avg_star ? r.avg_star.toFixed(1) : "—") },
      { key: "afn_fulfillable_quantity", label: "FBA 可售", sortable: false,
        render: (r: BiRow) => (r.afn_fulfillable_quantity == null ? "—" : String(Math.round(r.afn_fulfillable_quantity))) },
    ] : []),
  ];
  return (
    <div className="bi-stack">
      <div className="ov-filters">
        <Chips<BiTable["dim"]> value={dim} onChange={setDim} options={[
          { value: "asin", label: "按 ASIN" }, { value: "parent", label: "按父 ASIN" }, { value: "store", label: "按店铺" },
        ]} />
        <span className="ov-spacer" />
        {dim !== "store" && <input className="inp ov-search" placeholder="ASIN / 标题" value={q} onChange={(e) => setQ(e.target.value)} />}
        <button className="cp-btn" disabled={exporting} onClick={async () => {
          setExporting(true);
          try { await saveUrl(biExportUrl(filter, dim, sort, qDeb), `经营分析-${dim}-${filter.start}_${filter.end}.csv`); }
          finally { setExporting(false); }
        }}>{exporting ? "导出中…" : "导出 CSV"}</button>
      </div>
      {tb.err && <div className="ov-error">{tb.err}</div>}
      {tb.loading && !tb.data ? <Skeleton /> : tb.data && (
        tb.data.rows.length === 0 ? <div className="ov-empty">这段时间没有数据。</div> : (
          <>
            <BiTableView rows={tb.data.rows} dim={dim} sort={sort} desc={desc} onSort={onSort}
                         currency={tb.data.currency} compare={filter.compare} cols={cols} />
            <div className="ov-muted ov-more">
              共 {tb.data.total} 行{tb.data.total > tb.data.rows.length ? `，显示前 ${tb.data.rows.length} 行；导出 CSV 是全部` : ""}。
              金额单位 {tb.data.currency}。
            </div>
          </>
        )
      )}
    </div>
  );
}

function Skeleton() {
  return <div className="ov-skel">{[0, 1, 2, 3].map((i) => <div key={i} className="skeleton line lg" />)}</div>;
}
