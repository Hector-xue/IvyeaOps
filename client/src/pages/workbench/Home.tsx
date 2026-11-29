import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Navigate, useLocation, useSearchParams } from "react-router-dom";
import KeywordMonitor from "./home/KeywordMonitor";
import AsinMonitor from "./home/AsinMonitor";
import AlertStrip from "./home/AlertStrip";
import CategoryWatch from "./home/CategoryWatch";
import MarketTraffic from "./home/MarketTraffic";
import { LingXingProvider, useLingXing } from "./home/lingxingContext";
import { getDataSource, setDataSource, dataSourceMeta, type DataSourceId } from "../../lib/dataSource";
import DataSourcePicker from "../../components/DataSourcePicker";
import SheetSelect from "../../components/SheetSelect";
import AppDialog from "../../components/AppDialog";
import { FLAG_URL } from "../../lib/marketplaces";
import { ToastProvider } from "../../components/toast";
import { inputStyle } from "./lingxingUi";
import { useAuth } from "../../App";

/*
 * 市场看板（/dashboard）与我的店铺（/store）。
 *
 * 2026-11 拆成两页：原来一行 11 个 tab、两组数据源，右上角的控件还会随 tab 组整个
 * 换掉 —— 同一个页面里藏着两件事。现在一组一页，各自不超过 5 个 tab：
 *   - 市场看板：看别人（Sorftime / 卖家精灵），按站点取数
 *   - 我的店铺：看自己（领星），按店铺取数，只有管理员
 * 原「大盘流量」和「类目大盘」合成一个「大盘」（趋势在上、类目快照在下）。
 *
 * 下面这段是合并时的历史说明，仍然成立：
 *
 * 运营驾驶舱 —— 市场侧（看别人）与经营侧（看自己）合在一个板块里。
 *
 * 经营侧那几个 tab 原本是独立的「领星 ERP」板块。合并的理由是它们本来就是同一件事
 * 被切成了两半：驾驶舱负责"看"，领星负责"数据从哪来 + 怎么落地"。最刺眼的一处是
 * 工单 —— 在广告看板点「调预算」生成的工单，此前必须切到另一个板块才能确认，
 * 而两个板块之间连一个跳转都没有。
 *
 * 两件必须守住的事：
 *
 * 1. **经营侧一律 lazy。** 这个文件是 eager 的（App.tsx 里 Home 属于 shell，
 *    和 Login/Setup 一起进首屏包）。领星那几个组件加起来三千多行，直接 import
 *    会让每个人 —— 包括永远看不到这些 tab 的非管理员 —— 都下载一遍。
 * 2. **经营侧的 provider 只包管理员。** 非管理员看不到那几个 tab，也就不该有人
 *    替他们去打管理员专属接口（后端会 403，前端不该主动撞上去）。
 */

// 经营侧：全部 lazy，理由见上。
const PromoCalendar = lazy(() => import("./home/PromoCalendar"));
const AdsBoard = lazy(() => import("./home/AdsBoard"));
const LingXingSuggest = lazy(() => import("./LingXingSuggest"));
const LingXingOperate = lazy(() => import("./LingXingOperate"));
const LingXingBrowse = lazy(() => import("./LingXingBrowse"));
const LingXingAudit = lazy(() => import("./LingXingAudit"));
const LingXingConfig = lazy(() => import("./LingXingConfig"));
const ProfitBoard = lazy(() => import("./home/ProfitBoard"));
const InventoryBoard = lazy(() => import("./home/InventoryBoard"));

const STORAGE_MKT = "ivyea-ops-pulse-marketplace";
const STORAGE_TAB = "ivyea-ops-home-tab";
const STORAGE_STORE_TAB = "ivyea-ops-store-tab";
const STORAGE_DATASET = "ivyea-ops-home-dataset";
const MARKETPLACES = [
  { code: "US", name: "美国" }, { code: "UK", name: "英国" },
  { code: "DE", name: "德国" }, { code: "JP", name: "日本" },
  { code: "CA", name: "加拿大" }, { code: "FR", name: "法国" },
  { code: "AU", name: "澳大利亚" }, { code: "IT", name: "意大利" },
];

type HomeTab =
  | "market" | "keyword" | "competitor" | "own"                 // 市场侧
  | "ads" | "profit" | "inventory" | "promo" | "tickets";       // 经营侧
type TabGroup = "market" | "ops";

/** 齿轮里的三块。低频、工具性，不该和「广告看板」抢主 tab 行。 */
type ToolPanel = "browse" | "audit" | "config";
const TOOL_PANELS: [ToolPanel, string][] = [
  ["browse", "数据浏览"], ["audit", "审计"], ["config", "配置"],
];

// group:"ops" 的读的是自家店铺经营数据（领星），且广告看板能发起真会改线上投放的
// 调整 —— 非管理员不显示，后端 /api/cockpit 与 /api/lingxing 也有真闸。
const TABS: { key: HomeTab; label: string; group: TabGroup }[] = [
  { key: "market", label: "大盘", group: "market" },
  { key: "keyword", label: "关键词", group: "market" },
  { key: "competitor", label: "竞品", group: "market" },
  { key: "own", label: "自有 ASIN", group: "market" },
  // 我的店铺五个：广告（看板 / 优化建议两段）、利润、库存、促销、工单。
  // 「优化建议」原来是单独一个 tab，它本来就是广告的优化，收进广告 tab 的分段里。
  { key: "ads", label: "广告", group: "ops" },
  { key: "profit", label: "利润", group: "ops" },
  { key: "inventory", label: "库存", group: "ops" },
  { key: "promo", label: "促销", group: "ops" },
  { key: "tickets", label: "工单", group: "ops" },
];
const TAB_KEYS = new Set(TABS.map((t) => t.key));

/** 老书签 / 老 localStorage 里的 tab → 现在的去处。「类目大盘」并进了「大盘」，
 *  「优化建议」并进了「广告」（由 adsSegFromUrl 落到对应分段）。 */
function normalizeTab(v: string | null): string | null {
  if (v === "category") return "market";
  if (v === "suggest") return "ads";
  return v;
}

type AdsSeg = "board" | "suggest";

/** 这个 tab 属于哪一页。认不出来的返回 null。 */
function sideOf(v: string | null): TabGroup | null {
  return TABS.find((t) => t.key === v)?.group ?? null;
}

/** 促销/广告这两块自带 .cp-page（内部已有滚动与内边距）；领星那几块是普通文档流。 */
const SELF_SCROLLING: HomeTab[] = ["promo", "ads"];

// Shown when the chosen data source has no backend wired yet.
function DataSourcePlaceholder({ name }: { name: string }) {
  return (
    <div className="pulse-onboard" style={{ textAlign: "center", padding: "48px 24px" }}>
      <div className="pulse-onboard-title">数据源「{name}」即将支持</div>
      <div className="pulse-onboard-desc" style={{ marginTop: 8 }}>
        当前仅 <b>Sorftime</b> 已接入。{name} 的数据客户端还在开发中——
        在「系统配置 → 数据源」填好 {name} 密钥后，接入完成即可在此切换使用。
      </div>
    </div>
  );
}

function PanelFallback({ what }: { what: string }) {
  return <div className="cp-loading" style={{ padding: "40px 20px", textAlign: "center" }}>正在加载{what}…</div>;
}

/* ── 经营侧：状态条 / 徽标 / 内容（都在 LingXingProvider 里） ──────────────── */

/** 顶栏在经营组时显示的那一条：接没接上、写开关开没开、当前哪家店。
 *
 * 三个状态原来是三个并排的彩点（OpenAPI / 数据 / 操作开关），正常情况下三个都是
 * 绿的，读起来是噪音。合成一个标记：正常时一句「领星 · 只读」，哪一环没接上就
 * 只说那一环；完整三项放悬浮提示里。
 *
 * 店铺选择器只在**按单店取数**的 tab（优化建议 / 工单）出现。促销日历和广告看板
 * 有自己的店铺范围（可以看全部店铺），顶栏再放一个会让人以为两者联动。 */
function OpsContextBar({ tab, adsSeg, onOpenConfig }: { tab: HomeTab; adsSeg: AdsSeg; onOpenConfig: () => void }) {
  const { status, sellers, storeSid, setStoreSid, enableMaster } = useLingXing();
  const configured = !!status?.openapi_configured;
  const enabled = !!status?.master_enabled;
  const writable = !!status?.operate_active;
  // 凭证填了、开关开了，不等于连得上。领星后台把 AppSecret 一重置，这里以前照样亮
  // 绿点，底下每个面板却都在报 2001013。连接结果以后端最近一次真实换令牌为准。
  const conn = status?.connection;
  const broken = configured && enabled && conn?.ok === false;
  const state = !status ? "" : !configured ? "未配置凭证" : !enabled ? "数据未启用"
    : broken ? "连接失败" : writable ? "可写" : "只读";
  const tone = !status ? "" : broken ? "bad" : !configured || !enabled ? "warn" : writable ? "hot" : "ok";
  const detail = status
    ? (broken ? `${conn?.error || "连接失败"}\n\n${conn?.hint || ""}\n\n` : "")
      + `OpenAPI：${configured ? "已配置" : "未配置"}\n数据总开关：${enabled ? "开" : "关"}\n操作开关：${writable ? "开（可写）" : "关（只读）"}`
    : "";
  const perStore = tab === "tickets" || (tab === "ads" && adsSeg === "suggest");
  return (
    <div className="home-ops-bar" data-tour="home-ops-status">
      {status && (
        <span className={"home-ops-state " + tone} title={detail}>
          <i className="home-ops-dot" />领星<span className="home-ops-sep">·</span>{state}
        </span>
      )}
      {broken && (
        <button className="cp-btn" onClick={onOpenConfig} title={conn?.hint || ""}>怎么修</button>
      )}
      {status && !enabled && configured && (
        <button className="cp-btn primary" onClick={() => { void enableMaster(); }}>启用数据（只读）</button>
      )}
      {enabled && perStore && (
        <SheetSelect value={storeSid} onChange={setStoreSid} title="选择店铺" placeholder="（加载中/无）"
          style={{ ...inputStyle, minWidth: 160 }}
          options={sellers.map((s) => ({ value: String(s.sid), label: String(s.name || s.sid), sub: String(s.sid) }))} />
      )}
      <button className="cp-btn" onClick={onOpenConfig} title="数据浏览 / 审计 / 配置">领星工具</button>
    </div>
  );
}

/** 工单 tab 上的待确认徽标。**常驻**：不进工单页也得知道有几张等着。 */
function TicketBadge() {
  const { status } = useLingXing();
  const pending = status?.ticket_counts?.awaiting_human || 0;
  const reviewing = status?.ticket_counts?.reviewing || 0;
  if (pending > 0) return <span className="lx-badge" title={`${pending} 张工单待确认`}>{pending}</span>;
  if (reviewing > 0) return <span className="lx-badge lx-badge-soft" title={`${reviewing} 张工单复核中`}>{reviewing}</span>;
  return null;
}

function OpsTabBody({ tab, adsSeg, setAdsSeg, onOpenConfig, focusTicket, onFocusConsumed, onGoTickets }: {
  tab: HomeTab;
  adsSeg: AdsSeg;
  setAdsSeg: (s: AdsSeg) => void;
  onOpenConfig: () => void;
  focusTicket: string;
  onFocusConsumed: () => void;
  onGoTickets: (id?: string) => void;
}) {
  const { status, loading, error, storeSid } = useLingXing();

  if (loading) return <PanelFallback what="领星状态" />;
  if (error) {
    return (
      <div className="cp-empty">
        <div className="cp-empty-title">读不到领星状态</div>
        <div className="cp-empty-desc">{error}（后端可能未重启，新接口未生效）</div>
      </div>
    );
  }
  // 促销/广告自己会用 LingXingGate 判断并给出去处；建议/工单没有那层，在这里兜住。
  const needsData = tab === "tickets" || tab === "profit" || tab === "inventory"
    || (tab === "ads" && adsSeg === "suggest");
  if (!status?.master_enabled && needsData) {
    return (
      <div className="cp-empty">
        <div className="cp-empty-title">还没接上领星</div>
        <div className="cp-empty-desc">
          先填好 OpenAPI 凭证、测试连接，再打开数据总开关。
          <br />写操作另有独立的「操作开关」+ 三重复核，默认全关。
        </div>
        <div style={{ marginTop: 12 }}>
          <button className="cp-btn primary" onClick={onOpenConfig}>去配置领星</button>
        </div>
      </div>
    );
  }

  return (
    <Suspense fallback={<PanelFallback what="面板" />}>
      {tab === "ads" && (
        <>
          <div className="ov-seg-row">
            <button className={"cap-scope-btn" + (adsSeg === "board" ? " active" : "")} onClick={() => setAdsSeg("board")}>看板</button>
            <button className={"cap-scope-btn" + (adsSeg === "suggest" ? " active" : "")} onClick={() => setAdsSeg("suggest")}>优化建议</button>
          </div>
          {adsSeg === "board" ? <AdsBoard /> : <LingXingSuggest storeSid={storeSid} onGoTickets={onGoTickets} />}
        </>
      )}
      {tab === "profit" && <ProfitBoard />}
      {tab === "inventory" && <InventoryBoard />}
      {tab === "promo" && <PromoCalendar />}
      {tab === "tickets" && (
        <LingXingOperate focusTicket={focusTicket} onFocusConsumed={onFocusConsumed} />
      )}
    </Suspense>
  );
}

/** 齿轮对话框：数据浏览 / 审计 / 配置。 */
function LingXingToolsDialog({ panel, setPanel, onClose }: {
  panel: ToolPanel; setPanel: (p: ToolPanel) => void; onClose: () => void;
}) {
  const { datasets, storeSid } = useLingXing();
  const [dataset, setDataset] = useState<string>(
    () => localStorage.getItem(STORAGE_DATASET) || "sellers");
  useEffect(() => { localStorage.setItem(STORAGE_DATASET, dataset); }, [dataset]);

  return (
    <AppDialog
      title="领星工具"
      onClose={onClose}
      nav={
        <nav className="app-dialog-nav-list">
          {TOOL_PANELS.map(([id, label]) => (
            <button key={id} className={"app-dialog-nav-item" + (panel === id ? " active" : "")}
                    onClick={() => setPanel(id)}>{label}</button>
          ))}
        </nav>
      }
    >
      {/* 滚动区必须由内容方自己开：.app-dialog-body 是 overflow:hidden 的 flex 容器
          （对话框外壳不替内容决定怎么滚，表格类面板可能要自己接管）。这三个面板都是
          普通流式内容，统一在这一层滚 —— 少了它，配置页从「③ 总开关」往下够不着。 */}
      <div className="lx-tools-body">
        <Suspense fallback={<div className="app-dialog-loading">加载中…</div>}>
          {panel === "browse" && (
            <LingXingBrowse datasets={datasets} active={dataset} setActive={setDataset} storeSid={storeSid} />
          )}
          {panel === "audit" && <LingXingAudit />}
          {panel === "config" && <LingXingConfig />}
        </Suspense>
      </div>
    </AppDialog>
  );
}

/* ── 板块本体 ─────────────────────────────────────────────────────────────── */

/**
 * 带着 ?tab= 进错了页（老书签 /dashboard?tab=ads、Agent 回答里的旧链接）时，
 * 把整串 query 原样搬到正确的那一页 —— 直接 Navigate 会把 panel/focus 等参数丢掉。
 */
function useWrongSideRedirect(side: TabGroup): string | null {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  const tab = normalizeTab(params.get("tab"));
  const belongs = sideOf(tab);
  if (!belongs || belongs === side) return null;
  return (belongs === "ops" ? "/store" : "/dashboard") + search;
}

/** 市场看板（/dashboard）：看别人。所有人可见。 */
export default function Home() {
  const { role } = useAuth();
  const redirect = useWrongSideRedirect("market");
  // 非管理员带着经营侧 tab 进来：那一页他进不去，留在市场看板即可。
  if (redirect && role === "admin") return <Navigate to={redirect} replace />;
  return (
    <ToastProvider>
      <Cockpit isAdmin={role === "admin"} side="market" />
    </ToastProvider>
  );
}

/**
 * 我的店铺（/store）：看自己，数据来自领星，只有管理员。
 *
 * LingXingProvider 只包这一页 —— 以前它包着整个驾驶舱，在「大盘流量」上也会去拉
 * 领星店铺列表，凭证失效时每切一个市场 tab 都要吃一次 400。
 */
export function Store() {
  const { role } = useAuth();
  const redirect = useWrongSideRedirect("ops");
  if (role !== "admin") return <Navigate to="/dashboard" replace />;
  if (redirect) return <Navigate to={redirect} replace />;
  return (
    <ToastProvider>
      <LingXingProvider><Cockpit isAdmin side="ops" /></LingXingProvider>
    </ToastProvider>
  );
}

function Cockpit({ isAdmin, side }: { isAdmin: boolean; side: TabGroup }) {
  const [params, setParams] = useSearchParams();
  const [marketplace, setMarketplace] = useState(() => localStorage.getItem(STORAGE_MKT) || "US");
  const visibleTabs = useMemo(
    () => TABS.filter((t) => t.group === side && (isAdmin || t.group === "market")), [isAdmin, side]);
  const storageKey = side === "ops" ? STORAGE_STORE_TAB : STORAGE_TAB;

  // **初始值就要过权限和页面归属**：经营组的组件在渲染时就会 useLingXing()，
  // 而市场看板上没有 provider —— 一个经营侧 tab 漏进来就是整页白屏。
  const [tab, setTab] = useState<HomeTab>(() => {
    const ok = (v: string | null): v is HomeTab =>
      !!v && TAB_KEYS.has(v as HomeTab) && sideOf(v) === side
      && (isAdmin || sideOf(v) === "market");
    const fromUrl = normalizeTab(params.get("tab"));
    if (ok(fromUrl)) return fromUrl;
    const saved = normalizeTab(localStorage.getItem(storageKey));
    return ok(saved) ? saved : (side === "ops" ? "ads" : "market");
  });
  const [dataSource, setDataSourceState] = useState<DataSourceId>(getDataSource);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [alertReloadKey, setAlertReloadKey] = useState(0);
  // 收件箱里的工单条目带着 ?focus=<工单号> 进来，直接定位到那一张。
  const [focusTicket, setFocusTicket] = useState(() => params.get("focus") || "");
  const [adsSeg, setAdsSegRaw] = useState<AdsSeg>(() =>
    params.get("tab") === "suggest" || params.get("seg") === "suggest"
      || (!params.get("tab") && localStorage.getItem(STORAGE_STORE_TAB) === "suggest")
      ? "suggest" : "board");
  const setAdsSeg = (v: AdsSeg) => {
    setAdsSegRaw(v);
    const next = new URLSearchParams(params);
    if (v === "suggest") next.set("seg", "suggest"); else next.delete("seg");
    setParams(next, { replace: true });
  };
  // 齿轮对话框。深链 ?panel=config 会直接把它打开（领星板块的老书签就落在这儿）。
  const [toolPanel, setToolPanel] = useState<ToolPanel | null>(() => {
    const p = params.get("panel");
    return isAdmin && (p === "browse" || p === "audit" || p === "config") ? p : null;
  });
  const pickerRef = useRef<HTMLDivElement>(null);

  // 第二道闸：tab 还能被 setTab 改动，而"经营组"这个判断的下游是**要不要调
  // useLingXing**，错一次就是白屏。所以既要 tab 属于经营组，也要这一页就是店铺页。
  const group: TabGroup = TABS.find((t) => t.key === tab)?.group ?? "market";
  const isOps = isAdmin && side === "ops" && group === "ops";

  // Persist + reload all data when the source changes (the tab body remounts
  // via its key, and AlertStrip re-fetches via reloadKey).
  const changeDataSource = (id: DataSourceId) => {
    if (id === dataSource) return;
    setDataSource(id);
    setDataSourceState(id);
    setAlertReloadKey((k) => k + 1);
  };
  const dsReady = dataSourceMeta(dataSource, "home").ready;

  useEffect(() => { localStorage.setItem(STORAGE_MKT, marketplace); }, [marketplace]);

  // tab 同时写进 localStorage 和 URL：前者记住"上次停在哪"，后者让深链和
  // 「在工单里看」这类跳转可以被分享、可以后退。
  useEffect(() => {
    localStorage.setItem(storageKey, tab);
    if (params.get("tab") !== tab) {
      const next = new URLSearchParams(params);
      next.set("tab", tab);
      setParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  // 上次停在管理员标签、这次换成普通用户登录时，别让他停在一个只会 403 的页面上。
  useEffect(() => {
    if (!visibleTabs.some((t) => t.key === tab)) setTab(visibleTabs[0]?.key ?? (side === "ops" ? "ads" : "market"));
  }, [visibleTabs, tab]);

  useEffect(() => {
    if (!pickerOpen) return;
    const handler = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) setPickerOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [pickerOpen]);

  const today = new Date().toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
  const currentMkt = MARKETPLACES.find((m) => m.code === marketplace) ?? MARKETPLACES[0];
  const openConfig = () => setToolPanel("config");

  return (
    <div className="home-cockpit">
      {/* ── Top bar: title + date + 随组切换的上下文 ── */}
      <div className="home-topbar">
        <h1 className="home-title">
          {side === "ops" ? "我的店铺" : "市场看板"}
          <span className="home-date">{today}</span>
        </h1>
        {/* 站点/数据源只对市场侧有意义（经营侧按**店铺**取数），所以这一条随组换掉，
            而不是把两套控件并排堆在一起让人猜哪个管哪边。 */}
        {isOps ? (
          <OpsContextBar tab={tab} adsSeg={adsSeg} onOpenConfig={openConfig} />
        ) : (
          <div data-tour="home-source" style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <DataSourcePicker value={dataSource} onChange={changeDataSource} surface="home" />
            <div className="market-mkt-wrap" ref={pickerRef}>
              <button className="market-mkt-btn" onClick={() => setPickerOpen((o) => !o)} title="选择站点">
                <span className="market-mkt-flag"><img src={FLAG_URL(currentMkt.code)} alt={currentMkt.code} style={{ width: 16, height: 12, verticalAlign: "middle" }} /></span>
                <span className="market-mkt-code">{currentMkt.code}</span>
                <span className="market-mkt-arrow">{pickerOpen ? "▴" : "▾"}</span>
              </button>
              {pickerOpen && (
                <div className="market-mkt-dropdown hide-mobile-picker">
                  {MARKETPLACES.map((m) => (
                    <button
                      key={m.code}
                      className={"market-mkt-option" + (marketplace === m.code ? " active" : "")}
                      onClick={() => { setMarketplace(m.code); setPickerOpen(false); }}
                    >
                      <span><img src={FLAG_URL(m.code)} alt={m.code} style={{ width: 16, height: 12, verticalAlign: "middle" }} /></span>
                      <span className="market-mkt-option-code">{m.code}</span>
                      <span className="market-mkt-option-name">{m.name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ── Alert strip：市场侧的 ASIN 异动。经营组不显示 —— 它跳转的目标
           （竞品/自有 ASIN）都在市场组，挂在广告看板上方只会把人弹走。 ── */}
      {!isOps && dsReady && (
        <AlertStrip
          reloadKey={alertReloadKey}
          dataSource={dataSource}
          marketplace={marketplace}
          onJump={(kind, mkt) => { setMarketplace(mkt); setTab(kind); }}
        />
      )}

      {/* ── Tabs：一页一组，各自不超过 5 个。 ── */}
      <div className="home-tabs">
        {visibleTabs.map((t) => (
          <button key={t.key} className={"home-tab" + (tab === t.key ? " active" : "")}
                  onClick={() => setTab(t.key)}>
            <span className="home-tab-label">{t.label}</span>
            {t.key === "tickets" && <TicketBadge />}
          </button>
        ))}
      </div>

      {/* ── Tab body ──
           市场侧按 数据源/站点 重挂载（换源要重新取数，也防上一个站点的在途请求
           串进新站点）；经营侧按**店铺**取数，不吃这两个 key。 */}
      <div className="home-tab-body wb-enter"
           key={isOps ? tab : tab + ":" + dataSource + ":" + marketplace}>
        {isOps ? (
          // 领星那几块是普通文档流，塞进 .home-cockpit（height:100%;overflow:hidden）
          // 会撑破外壳；促销/广告自带 .cp-page，自己会滚。
          (SELF_SCROLLING.includes(tab) && !(tab === "ads" && adsSeg === "suggest")) ? (
            <OpsTabBody tab={tab} adsSeg={adsSeg} setAdsSeg={setAdsSeg} onOpenConfig={openConfig} focusTicket={focusTicket}
                        onFocusConsumed={() => setFocusTicket("")}
                        onGoTickets={(id) => { if (id) setFocusTicket(id); setTab("tickets"); }} />
          ) : (
            <div className="home-ops-scroll">
              <OpsTabBody tab={tab} adsSeg={adsSeg} setAdsSeg={setAdsSeg} onOpenConfig={openConfig} focusTicket={focusTicket}
                          onFocusConsumed={() => setFocusTicket("")}
                          onGoTickets={(id) => { if (id) setFocusTicket(id); setTab("tickets"); }} />
            </div>
          )
        ) : !dsReady ? (
          <DataSourcePlaceholder name={dataSourceMeta(dataSource, "home").name} />
        ) : (
          <>
            {tab === "keyword" && <KeywordMonitor marketplace={marketplace} dataSource={dataSource} />}
            {tab === "competitor" && (
              <AsinMonitor kind="competitor" marketplace={marketplace} dataSource={dataSource} onChanged={() => setAlertReloadKey((k) => k + 1)} />
            )}
            {tab === "own" && (
              <AsinMonitor kind="own" marketplace={marketplace} dataSource={dataSource} onChanged={() => setAlertReloadKey((k) => k + 1)} />
            )}
            {tab === "market" && (
              // 两个组件各自是 .pulse-page（自带 height:100% 的滚动区）。叠在一起要由
              // 外层统一滚，否则就是一页里两个各滚各的框。
              <div className="home-merged-scroll scroll-thin">
                <MarketTraffic marketplace={marketplace} dataSource={dataSource} />
                {/* 原「类目大盘」：一次性的类目快照（头部卖家、价格带），接在趋势下面。 */}
                <div className="home-section-divider">类目快照</div>
                <CategoryWatch marketplace={marketplace} dataSource={dataSource} />
              </div>
            )}
          </>
        )}
      </div>

      {isAdmin && toolPanel && (
        <LingXingToolsDialog panel={toolPanel} setPanel={setToolPanel}
                             onClose={() => setToolPanel(null)} />
      )}

      {/* ── Mobile bottom-sheet marketplace picker ── */}
      {pickerOpen && (
        <div className="show-mobile-picker">
          <div className="market-sheet-backdrop" onClick={() => setPickerOpen(false)} />
          <div className="market-sheet">
            <div className="market-sheet-handle" />
            <div className="market-sheet-title">选择站点</div>
            <div className="market-sheet-grid">
              {MARKETPLACES.map((m) => (
                <button
                  key={m.code}
                  className={"market-sheet-item" + (marketplace === m.code ? " active" : "")}
                  onClick={() => { setMarketplace(m.code); setPickerOpen(false); }}
                >
                  <span className="market-sheet-flag"><img src={FLAG_URL(m.code)} alt={m.code} style={{ width: 16, height: 12, verticalAlign: "middle" }} /></span>
                  <span className="market-sheet-code">{m.code}</span>
                  <span className="market-sheet-name">{m.name}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
