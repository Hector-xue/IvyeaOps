import StoreSource, { useStoreSource } from "../home/StoreSource";
import WarehouseStore from "../home/WarehouseStore";
import WarehouseRefresh from "../home/WarehouseRefresh";
import { useLingXing } from "../home/lingxingContext";
import { groupedStoreOptions } from "../../../lib/storeGroups";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  biExportUrl, biOverview, biStatus, biSync, biTable,
  type BiFilter, type BiOverview, type BiRow, type BiStatus, type BiTable,
} from "../../../api/bi";
import { errText } from "../../../lib/errText";
import { saveUrl } from "../../../lib/saveBlob";
import Icon from "../../../components/Icon";
import {
  Button, Card, DateRangePicker, EmptyState, InfoTip, MetaItem, Meter, MultiSelect, Notice,
  PageHeader, ProductCell, Segmented, Skeleton, ShareBar,
} from "../../../components/ds";
import { BiMetricBoard, BiTableView, M, deltaOf, fmtHeadline, type Col, type MetricDef, type MetricGroup } from "./biShared";
import { seriesColor } from "../../../components/TrendChart";

/**
 * 经营分析（BI）—— 生意整体怎么样、为什么这样。
 *
 * 和「我的店铺」的分工：店铺页回答「今天要做什么」，这里回答「这段时间做得怎么样」。
 * 两种来源共用查询和展示。选用本机账号时，由工作台排队补齐产品表现日表。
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
  if (key === "thism") return { start: iso(new Date(y.getFullYear(), y.getMonth(), 1)), end: iso(y) };
  if (key === "lastm") {
    const s = new Date(today.getFullYear(), today.getMonth() - 1, 1);
    const e = new Date(today.getFullYear(), today.getMonth(), 0);
    return { start: iso(s), end: iso(e) };
  }
  const s = new Date(y); s.setDate(y.getDate() - (Number(key) - 1));
  return { start: iso(s), end: iso(y) };
}

const LS = "ivyea-ops.bi.v1";
function readPrefs(key:string): { range: RangeKey; sids: number[]; compare: boolean } {
  try {
    const v = JSON.parse(localStorage.getItem(key) || "{}");
    return { range: v.range || "30", sids: Array.isArray(v.sids) ? v.sids : [], compare: v.compare !== false };
  } catch { return { range: "30", sids: [], compare: true }; }
}

const PRESETS = [
  { key: "7", label: "近 7 天" }, { key: "30", label: "近 30 天" }, { key: "90", label: "近 90 天" },
  { key: "thism", label: "本月" }, { key: "lastm", label: "上月" }, { key: "custom", label: "自定义" },
];

export default function BiPage() {
  const {loading,web,initial}=useStoreSource();
  if(loading)return <Skeleton rows={5}/>;
  if(!web)return <Dashboard/>;
  return <WarehouseStore initial={initial}><LocalDashboard/></WarehouseStore>;
}

function LocalDashboard(){
  const {warehouse,reload}=useLingXing();
  if(!warehouse)return null;
  if(!warehouse.ready || !warehouse.builtin || !warehouse.revision) return <div className="bi-page dsx-enter">
    <PageHeader title="经营分析" actions={<StoreSource web/>}/>
    <div className="bi-scroll">{warehouse.ready && <Notice>请在工作台登录领星以读取产品表现。</Notice>}{warehouse.login}</div>
  </div>;
  return <Dashboard key={warehouse.revision} revision={warehouse.revision} checkAccount={reload}/>;
}

function Dashboard({revision,checkAccount}:{revision?:string;checkAccount?:()=>Promise<void>}) {
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS.find((t) => t.key === params.get("tab"))?.key) || "overview";
  const setTab = (t: Tab) => setParams((p) => { const n = new URLSearchParams(p); n.set("tab", t); return n; }, { replace: true });

  const prefsKey=revision ? LS+".web."+revision : LS;
  const prefs = useMemo(()=>readPrefs(prefsKey), [prefsKey]);
  const [range, setRange] = useState<RangeKey>(prefs.range);
  const [custom, setCustom] = useState(() => rangeOf("30", { start: "", end: "" }));
  const [sids, setSids] = useState<number[]>(prefs.sids);
  const [compare, setCompare] = useState(prefs.compare);
  useEffect(() => {
    try { localStorage.setItem(prefsKey, JSON.stringify({ range,sids,compare })); } catch { /* 会话仍可使用 */ }
  }, [prefsKey, range, sids, compare]);

  const r = rangeOf(range, custom);
  const filter: BiFilter = useMemo(() => ({ start:r.start,end:r.end,sids,compare,revision }),
    [r.start,r.end,sids,compare,revision]);
  const period=[r.start,r.end,compare?"1":"0"].join("/");

  const [status, setStatus] = useState<BiStatus | null>(null);
  const [statusErr, setStatusErr] = useState("");
  const statusSeq=useRef(0);
  const loadStatus = useCallback(async () => {
    const seq=++statusSeq.current;
    try {
      const result=await biStatus(revision);
      if(seq!==statusSeq.current)return;
      setStatus(result); setStatusErr("");
    } catch (e) {
      if(seq!==statusSeq.current)return;
      setStatus(null);setStatusErr(errText(e, "读取同步状态失败"));
    }
  }, [revision]);
  useEffect(() => { void loadStatus(); }, [loadStatus]);
  // 同步进行中时每 5 秒看一次进度，完了就停
  useEffect(() => {
    if (!status?.progress?.running) return;
    const t = window.setInterval(() => { void loadStatus(); }, 5000);
    return () => window.clearInterval(t);
  }, [status?.progress?.running, loadStatus]);

  const hasData = (status?.coverage.rows || 0) > 0;
  const storeList = status?.stores || [];
  // 同步跑完一轮时让各标签重新取数
  const [dataTick, setDataTick] = useState(0);
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !status?.progress?.running) setDataTick((n) => n + 1);
    wasRunning.current = !!status?.progress?.running;
  }, [status?.progress?.running]);

  const yesterday = rangeOf("7", custom).end;
  const showControls = !!revision || (!!status && hasData);
  const covered = status?.dates?.filter(d=>d>=r.start && d<=r.end).length ?? 0;
  const expected = Math.round((Date.parse(r.end)-Date.parse(r.start))/86400000)+1;
  const webRefresh=revision && <WarehouseRefresh key={revision+period} scope="performance" revision={revision}
    period={period} reload={()=>{void loadStatus();void checkAccount?.();setDataTick(n=>n+1);}}/>;

  return (
    <div className="bi-page dsx-enter">
      <PageHeader<Tab>
        title="经营分析"
        meta={status && <>
          {revision ? <MetaItem tone={covered===expected?"good":"idle"}>产品表现 · 已同步 {covered}/{expected} 天</MetaItem> : <SyncMeta status={status} />}
          {showControls && (
            // 金额单位是「这页数字怎么读」的状态，不是要操作的控件：放状态行，给页头那一行腾地方
            <span className="bi-currency">
              金额 {status.currency || status.coverage.currency || "CNY"}
              <InfoTip>各店铺的金额由领星按它的汇率折算成同一币种后再相加。比率一律按「总和 ÷ 总和」重算，不是把每天的比率求平均。</InfoTip>
            </span>
          )}
        </>}
        actions={<>
          <StoreSource web={!!revision}/>
          {!revision && status && <SyncButton status={status} onSync={async () => { await biSync(false); await loadStatus(); }} />}
        </>}
        tabs={showControls ? TABS : undefined} tab={tab} onTab={setTab}
        toolbar={showControls && (
          <>
            <DateRangePicker presets={PRESETS} value={range} start={r.start} end={r.end} maxDate={yesterday}
                             onChange={(k) => setRange(k as RangeKey)}
                             onCustom={(start, end) => { setCustom({ start, end }); setRange("custom"); }}
                             compare={compare} onCompare={setCompare} />
            {storeList.length > 1 && (
              <MultiSelect<number> icon="store" allLabel="全部店铺" unit="个店铺" value={sids} onChange={setSids}
                                   options={groupedStoreOptions(storeList, (s) => Number(s.sid))} />
            )}
            {webRefresh}
          </>
        )}
      />

      {/* 页头一行吸顶，其余整页滚（ds-craft §2 / §39） */}
      <div className="bi-scroll">
      {statusErr && <Notice tone="bad">{statusErr}</Notice>}
      {!status && !statusErr && <Card><Skeleton rows={4} /></Card>}
      {revision && status && covered>0 && covered<expected &&
        <Notice tone="warn">仅汇总已同步的 {covered} 天。历史数据补齐后自动更新。</Notice>}
      {revision && status && !covered ? (
        <Card><EmptyState icon="bi" title="所选日期暂无产品表现"
          desc="工作台会用已登录的领星账号按天读取，完成后自动显示。也可点刷新重试。"/></Card>
      ) : status && !hasData && !revision ? (
        <Onboarding status={status} onEnable={async () => { await biSync(true); await loadStatus(); }} />
      ) : status && (
        <div className="dsx-stack dsx-enter" key={revision ? tab+period+sids.join(",") : tab}>
          {tab === "overview" && <OverviewTab filter={filter} tick={dataTick} />}
          {tab === "sales" && <FocusTab filter={filter} tick={dataTick} focus="sales" />}
          {tab === "ads" && <FocusTab filter={filter} tick={dataTick} focus="ads" />}
          {tab === "profit" && <FocusTab filter={filter} tick={dataTick} focus="profit" />}
          {tab === "detail" && <DetailTab filter={filter} tick={dataTick} />}
        </div>
      )}
      </div>
    </div>
  );
}

/* ── 同步状态 ─────────────────────────────────────────────────────────────── */

function SyncMeta({ status }: { status: BiStatus }) {
  const p = status.progress;
  const broken = status.connection.ok === false;
  const lasts = status.coverage.stores.map((s) => s.last).filter(Boolean).sort();
  const last = lasts[lasts.length - 1];
  if (p.running) return <MetaItem tone="warn">正在同步 {p.done}/{p.total}</MetaItem>;
  if (broken) {
    return (
      <MetaItem tone="bad" title={`${status.connection.error}\n${status.connection.hint}`}>
        领星连不上，同步已暂停 · <Link className="bi-meta-link" to="/store?panel=config">怎么修</Link>
      </MetaItem>
    );
  }
  if (!last) return <MetaItem tone="idle">还没有数据</MetaItem>;
  return (
    <>
      <MetaItem tone={status.enabled ? "good" : "idle"}>数据到 {last.slice(5)}</MetaItem>
      <MetaItem>{status.coverage.stores.length} 个店铺</MetaItem>
      {!status.enabled && <MetaItem>自动同步已关</MetaItem>}
    </>
  );
}

function SyncButton({ status, onSync }: { status: BiStatus; onSync: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const running = status.progress.running;
  return (
    <Button icon="regenerate" disabled={busy || running} title="现在就从领星拉一轮（平时每 10 分钟自动跑）"
            onClick={async () => { setBusy(true); try { await onSync(); } finally { setBusy(false); } }}>
      {running ? "同步中…" : "同步"}
    </Button>
  );
}

function Onboarding({ status, onEnable }: { status: BiStatus; onEnable: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const p = status.progress;
  const broken = status.connection.ok === false;
  const minutes = Math.ceil((Math.max(status.stores.length, 1) * status.backfill_days * 1.4) / 60);
  if (!status.lingxing_configured || !status.lingxing_enabled) {
    return (
      <Card>
        <EmptyState icon="lingxing" title="先接上领星"
          desc="经营分析的数据来自领星的「产品表现」。在「我的店铺 → 领星工具 → 配置」里填好凭证、打开数据总开关后再回来。"
          action={<Link className="dsx-btn primary" to="/store?panel=config">去配置领星</Link>} />
      </Card>
    );
  }
  if (p.running) {
    const pct = p.total ? p.done / p.total : 0;
    return (
      <Card>
        <EmptyState icon="regenerate" title="正在拉数据"
          desc={`先拉最近的日子，几分钟后就能看到最近一周；${status.backfill_days} 天全部拉完大约需要 ${minutes} 分钟。`}
          action={<div className="bi-progress-wrap"><Meter value={pct} label={`${p.done} / ${p.total}`} /></div>} />
      </Card>
    );
  }
  return (
    <Card>
      <EmptyState icon="bi" title={status.enabled ? "数据仓还是空的" : "开启经营分析"}
        desc={broken
          ? `领星现在连不上（${status.connection.error}）。${status.connection.hint}${status.enabled ? " 修好后会自动开始拉数据。" : " 可以先开启自动同步，修好后会自动开始拉数据。"}`
          : `把领星「产品表现」按天存到本机，之后看趋势、做对比都不再调用领星。最近 ${status.backfill_days} 天约 ${minutes} 分钟拉完，之后每天自动补。`}
        action={
          <>
            {broken && <Link className="dsx-btn primary" to="/store?panel=config">怎么修</Link>}
            {(!broken || !status.enabled) && (
              <Button kind={broken ? "secondary" : "primary"} disabled={busy}
                      onClick={async () => { setBusy(true); try { await onEnable(); } finally { setBusy(false); } }}>
                {status.enabled ? "立即同步" : "开启自动同步"}
              </Button>
            )}
          </>
        } />
      <div className="bi-onboard-foot">这个接口的调用配额是整个领星账号所有应用共享的，同步会和你其他接领星的系统一起排队。</div>
    </Card>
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
  const parts: React.ReactNode[] = [];
  if (ov.prev) parts.push(<span key="p">虚线是上一期（{ov.prev.start.slice(5)} ~ {ov.prev.end.slice(5)}），按第几天对齐</span>);
  if (missing > 0) parts.push(<span key="m">有 {missing} 天还没同步全，这些天先不画</span>);
  if (!parts.length) return null;
  return <>{parts.map((x, i) => <span key={i}>{i > 0 && " · "}{x}</span>)}</>;
}

/* ── 总览 ─────────────────────────────────────────────────────────────────── */

const OVERVIEW_KPIS: MetricGroup[] = [
  { label: "销售", defs: [M.amount, M.order_items, M.aov, M.cvr] },
  { label: "广告与利润", defs: [M.spend, M.tacos, M.predict_gross_profit, M.margin] },
];

function OverviewTab({ filter, tick }: { filter: BiFilter; tick: number }) {
  const { data: ov, err, loading } = useLoad(() => biOverview(filter), [filter, tick]);
  if (err) return <Notice tone="bad">{err}</Notice>;
  if (loading && !ov) return <LoadingBoard />;
  if (!ov) return null;
  const cur = ov.currency;
  return (
    <>
      <OverviewHero ov={ov} />
      <BiMetricBoard groups={OVERVIEW_KPIS} cur={ov.totals} prev={ov.prev?.totals} series={ov.series}
                     prevSeries={ov.prev?.series} currency={cur} footnote={<Incomplete ov={ov} />} />
      {ov.movers && (ov.movers.up.length > 0 || ov.movers.down.length > 0) && (
        <div className="dsx-grid c2">
          <Movers title="拉动最多" desc="销售额比上一期增加最多的商品" rows={ov.movers.up} currency={cur} />
          <Movers title="拖累最多" desc="销售额比上一期减少最多的商品" rows={ov.movers.down} currency={cur} />
        </div>
      )}
      <Card title="按店铺" desc="各店本期表现，金额已折算成同一币种" flush>
        <ShareBar label="各店销售额占比" fmt={(v) => fmtHeadline(M.amount, v, cur)} parts={storeShare(ov.stores)} />
        <BiTableView rows={ov.stores} dim="store" sort="amount" desc onSort={() => undefined} currency={cur}
                     compare={filter.compare}
                     cols={[M.amount, M.order_items, M.cvr, M.spend, M.tacos, M.predict_gross_profit, M.margin, M.refund_rate]
                       .map((d) => ({ key: d.key, label: d.label, def: d, sortable: false }))} />
      </Card>
    </>
  );
}

/**
 * 总览顶部的汇总条：全站唯一一块深墨绿（参照 Helium 10 首屏的深海军蓝，ADR-0054）。
 * 只放这段时间最要紧的一个数（销售额）+ 环比 + 三个副数，右边一排按天的亮绿柱。
 * 全是 0 时柱子换成浅色占位并说一句「还没有销售数据」，不画一排贴底的线。
 */
function OverviewHero({ ov }: { ov: BiOverview }) {
  const cur = ov.currency, t = ov.totals, p = ov.prev?.totals;
  const d = deltaOf(M.amount, t.amount, p?.amount);
  const vals = ov.series.map((x) => (Number.isFinite(x.amount as number) ? (x.amount as number) : 0));
  const max = Math.max(0, ...vals);
  const empty = !(max > 0);
  const subs: [string, MetricDef][] = [["订单", M.order_items], ["订单毛利", M.predict_gross_profit], ["毛利率", M.margin]];
  return (
    <section className="bi-hero" aria-label="本期汇总">
      <div className="bi-hero-main">
        <div className="bi-hero-label">销售额 · {ov.start.slice(5)} ~ {ov.end.slice(5)}</div>
        <div className="bi-hero-row">
          <span className="bi-hero-num dsx-num">{fmtHeadline(M.amount, t.amount, cur)}</span>
          {d && <span className={"bi-hero-delta " + d.tone}>{d.tone !== "flat" && <Icon name={d.up ? "arrow-up" : "arrow-down"} size={13} />}{d.text}{d.tone !== "flat" && <small>比上一期</small>}</span>}
        </div>
        <div className="bi-hero-subs">
          {subs.map(([label, def]) => (
            <span key={def.key}><small>{label}</small><b className="dsx-num">{fmtHeadline(def, t[def.key as keyof typeof t] as number | null, cur)}</b></span>
          ))}
        </div>
      </div>
      <div className={"bi-hero-viz" + (empty ? " empty" : "")} aria-hidden>
        {vals.map((v, i) => (
          <i key={i} style={{ height: empty ? `${28 + 16 * Math.sin(i / 2.6) + 10 * Math.sin(i / 1.3 + 1)}%` : `${Math.max(3, (v / max) * 100)}%` }}
             className={!empty && i === vals.length - 1 ? "last" : undefined} />
        ))}
        {empty && <span className="bi-hero-empty">这段时间还没有销售数据</span>}
      </div>
    </section>
  );
}

/**
 * 店铺占比条的块：颜色按店铺 ID 的固定顺序取（不按销售额排名 —— 排名变了颜色不能跟着换）。
 * 分类色只有四个能保证彼此分得清：超过四家店时，销售额最小的几家并成「其他」（灰）。
 */
function storeShare(stores: BiRow[]) {
  const bySid = [...stores].sort((a, b) => a.sid - b.sid);
  const keep = new Set((stores.length > 4 ? [...stores].sort((a, b) => (b.amount || 0) - (a.amount || 0)).slice(0, 3) : stores).map((r) => r.sid));
  const parts = bySid.filter((r) => keep.has(r.sid)).map((r, i) => ({
    key: String(r.sid), label: r.store || String(r.sid), value: Math.max(0, r.amount || 0),
    color: seriesColor(i), ink: (i === 3 ? "light" : "dark") as "light" | "dark",
  }));
  const rest = stores.filter((r) => !keep.has(r.sid)).reduce((a, r) => a + Math.max(0, r.amount || 0), 0);
  if (rest > 0) parts.push({ key: "rest", label: "其他", value: rest, color: "var(--ds-series-prev)", ink: "dark" });
  return parts;
}

function Movers({ title, desc, rows, currency }: { title: string; desc: string; rows: BiRow[]; currency: string }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.amount_delta || 0)));
  return (
    <Card title={title} desc={desc} flush>
      {rows.length === 0 ? <EmptyState compact icon="bi" title="没有" /> : (
        <ul className="bi-movers">
          {rows.map((r) => {
            const d = r.amount_delta || 0;
            return (
              <li key={`${r.sid}:${r.asin}`}>
                <ProductCell image={r.image} title={r.item_name || r.asin} asin={r.asin} sub={r.store} size={36} />
                <div className="bi-mover-v">
                  <span className={"dsx-num " + (d < 0 ? "neg" : "pos")}>{d > 0 ? "+" : ""}{fmtHeadline(M.amount, d, currency)}</span>
                  <span className="bi-mover-bar"><i className={d < 0 ? "neg" : "pos"} style={{ width: `${(Math.abs(d) / max) * 100}%` }} /></span>
                  <small className="dsx-num">{fmtHeadline(M.amount, r.amount_prev ?? null, currency)} → {fmtHeadline(M.amount, r.amount, currency)}</small>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

/* ── 销售与流量 / 广告 / 利润：同一个骨架，不同的指标 ─────────────────────── */

const FOCUS: Record<"sales" | "ads" | "profit", {
  kpis: MetricGroup[]; cols: MetricDef[]; sort: string; desc: boolean; table: string; tableDesc: string; note?: string;
}> = {
  sales: {
    kpis: [
      { label: "销售", defs: [M.amount, M.order_items, M.volume, M.aov, M.refund_rate] },
      { label: "流量", defs: [M.sessions_total, M.page_views_total, M.cvr, M.buy_box] },
    ],
    cols: [M.amount, M.order_items, M.sessions_total, M.cvr, M.buy_box, M.refund_rate],
    sort: "amount", desc: true, table: "商品销售与流量", tableDesc: "按销售额从高到低",
  },
  ads: {
    kpis: [
      { label: "花费与回报", defs: [M.spend, M.ad_sales_amount, M.acos, M.tacos, M.roas] },
      { label: "点击与依赖度", defs: [M.cpc, M.ctr, M.ad_order_share] },
    ],
    cols: [M.spend, M.ad_sales_amount, M.acos, M.tacos, M.amount],
    sort: "spend", desc: true, table: "商品广告", tableDesc: "按广告花费从高到低",
  },
  profit: {
    kpis: [
      { label: "毛利", defs: [M.predict_gross_profit, M.margin, M.gross_profit, M.settled_margin] },
      { label: "影响毛利的", defs: [M.amount, M.spend, M.return_count] },
    ],
    cols: [M.amount, M.predict_gross_profit, M.margin, M.tacos, M.refund_rate],
    sort: "predict_gross_profit", desc: false, table: "商品毛利", tableDesc: "按订单毛利从低到高，亏钱的在最前",
    note: "订单毛利按下单时估算，当天就有数；结算毛利要等亚马逊结算，最近一两周会偏低。",
  },
};

function FocusTab({ filter, tick, focus }: { filter: BiFilter; tick: number; focus: "sales" | "ads" | "profit" }) {
  const cfg = FOCUS[focus];
  const [sort, setSort] = useState(cfg.sort);
  const [desc, setDesc] = useState(cfg.desc);
  const ov = useLoad(() => biOverview(filter), [filter, tick]);
  const tb = useLoad(() => biTable(filter, { dim: "asin", sort, desc, limit: 50 }), [filter, tick, sort, desc]);
  const onSort = (k: string) => { if (k === sort) setDesc((d) => !d); else { setSort(k); setDesc(true); } };
  if (ov.err) return <Notice tone="bad">{ov.err}</Notice>;
  if (ov.loading && !ov.data) return <LoadingBoard />;
  if (!ov.data) return null;
  const cur = ov.data.currency;
  return (
    <>
      <BiMetricBoard groups={cfg.kpis} cur={ov.data.totals} prev={ov.data.prev?.totals} series={ov.data.series}
                     prevSeries={ov.data.prev?.series} currency={cur}
                     footnote={<>{cfg.note && <span>{cfg.note} </span>}<Incomplete ov={ov.data} /></>} />
      <Card title={cfg.table} desc={cfg.tableDesc} flush
            actions={<Link className="dsx-btn ghost sm" to="/bi?tab=detail">全部明细<Icon name="arrow-right" size={14} /></Link>}>
        {tb.err ? <div className="bi-pad"><Notice tone="bad">{tb.err}</Notice></div>
          : tb.loading && !tb.data ? <div className="bi-pad"><Skeleton rows={5} /></div>
          : tb.data && (tb.data.rows.length === 0
            ? <EmptyState compact icon="bi" title="这段时间没有数据" desc="换一个时间范围，或者确认这几天已经同步完。" />
            : <BiTableView rows={tb.data.rows} dim="asin" sort={sort} desc={desc} onSort={onSort} currency={cur}
                           compare={filter.compare} cols={cfg.cols.map((d) => ({ key: d.key, label: d.label, def: d }))} />)}
      </Card>
    </>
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
    <Card flush title="明细" desc={tb.data ? `共 ${tb.data.total} 行${tb.data.total > tb.data.rows.length ? `，显示前 ${tb.data.rows.length} 行` : ""}` : undefined}
          actions={
            <>
              <Segmented<BiTable["dim"]> size="sm" value={dim} onChange={setDim} options={[
                { value: "asin", label: "按 ASIN" }, { value: "parent", label: "按父 ASIN" }, { value: "store", label: "按店铺" },
              ]} />
              {dim !== "store" && (
                <span className="dsx-search">
                  <Icon name="search" size={14} />
                  <input className="dsx-input" placeholder="搜 ASIN / 标题" value={q} onChange={(e) => setQ(e.target.value)} />
                </span>
              )}
              <Button icon="download" disabled={exporting} onClick={async () => {
                setExporting(true);
                try { await saveUrl(biExportUrl(filter, dim, sort, qDeb), `经营分析-${dim}-${filter.start}_${filter.end}.csv`); }
                finally { setExporting(false); }
              }}>{exporting ? "导出中…" : "导出 CSV"}</Button>
            </>
          }>
      {tb.err && <div className="bi-pad"><Notice tone="bad">{tb.err}</Notice></div>}
      {tb.loading && !tb.data ? <div className="bi-pad"><Skeleton rows={6} /></div> : tb.data && (
        tb.data.rows.length === 0 ? <EmptyState icon="search" title={qDeb ? `没有找到「${qDeb}」` : "这段时间没有数据"} desc={qDeb ? "试试 ASIN 的一部分，或者换个时间范围。" : "换一个时间范围，或者确认这几天已经同步完。"} /> : (
          <>
            <BiTableView rows={tb.data.rows} dim={dim} sort={sort} desc={desc} onSort={onSort}
                         currency={tb.data.currency} compare={filter.compare} cols={cols} />
            {tb.data.total > tb.data.rows.length && (
              <div className="dsx-table-foot"><span>只显示前 {tb.data.rows.length} 行</span><span>导出 CSV 是全部 {tb.data.total} 行</span></div>
            )}
          </>
        )
      )}
    </Card>
  );
}

function LoadingBoard() {
  return (
    <section className="dsx-card dsx-mboard" aria-busy>
      <div className="dsx-mboard-rail"><div className="bi-pad"><Skeleton rows={6} height={28} /></div></div>
      <div className="dsx-mboard-chart"><Skeleton rows={6} height={34} /></div>
    </section>
  );
}
