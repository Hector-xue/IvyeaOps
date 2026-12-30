import { groupedStoreOptions } from "../../lib/storeGroups";
import { Suspense, useEffect, useMemo, useState, useRef } from "react";
import { lazyRetry } from "../../lib/lazyRetry";
import { Link, useNavigate, Navigate, useLocation, useSearchParams } from "react-router-dom";
import KeywordMonitor from "./home/KeywordMonitor";
import AsinMonitor from "./home/AsinMonitor";
import AlertStrip from "./home/AlertStrip";
import MarketTraffic from "./home/MarketTraffic";
import { historyLabel, campaignScopes, type CampaignDays } from "../../api/dataSources";
import StoreSource, { useStoreSource, StoreSourceError } from "./home/StoreSource";
import { LingXingProvider, useLingXing } from "./home/lingxingContext";
import WebCampaign from "./commerce/WebCampaign";
import { getDataSource, setDataSource, useWebsiteChoice, dataSourceMeta, useDataSources, type DataSourceId } from "../../lib/dataSource";
import DataSourcePicker from "../../components/DataSourcePicker";
import AppDialog from "../../components/AppDialog";
import { ReportWarnings, ReportNotice, RestoreWarnings } from "./home/ReportWarnings";
import MarketplacePicker from "../../components/MarketplacePicker";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Segmented, Select, Skeleton } from "../../components/ds";
import { ToastProvider } from "../../components/toast";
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
const PromoCalendar = lazyRetry(() => import("./home/PromoCalendar"));
const AdLaunch = lazyRetry(() => import("./commerce/AdLaunch"));
const AdsBoard = lazyRetry(() => import("./home/AdsBoard"));
const LingXingSuggest = lazyRetry(() => import("./LingXingSuggest"));
const LingXingOperate = lazyRetry(() => import("./LingXingOperate"));
const LingXingBrowse = lazyRetry(() => import("./LingXingBrowse"));
const LingXingAudit = lazyRetry(() => import("./LingXingAudit"));
// 「配置」页和系统配置里的「领星」连接卡是同一个组件：凭据只有一处表单。
const LingxingPanel = lazyRetry(() => import("./settings/LingxingPanel"));
const ProfitBoard = lazyRetry(() => import("./home/ProfitBoard"));
const WarehouseStore = lazyRetry(() => import("./home/WarehouseStore"));
const StoreReports = lazyRetry(() => import("./home/StoreReports"));
const InventoryBoard = lazyRetry(() => import("./home/InventoryBoard"));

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

type AdsSeg = "board" | "suggest" | "launch";

/** 这个 tab 属于哪一页。认不出来的返回 null。 */
function sideOf(v: string | null): TabGroup | null {
  return TABS.find((t) => t.key === v)?.group ?? null;
}


// Shown when the chosen data source has no backend wired yet.
function DataSourcePlaceholder({ name }: { name: string }) {
  return (
    <Card>
      <EmptyState icon="report" title={`数据源「${name}」当前不可用`}
        desc="请从数据源菜单进入本机数据仓检查授权，或手动切换来源。当前没有改用其他接口。" />
    </Card>
  );
}

function PanelFallback({ what }: { what: string }) {
  return <Card><div aria-label={`正在加载${what}`}><Skeleton rows={4} height={20} /></div></Card>;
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
function useOpsState() {
  const { status, warehouse } = useLingXing();
  const configured = !!status?.openapi_configured;
  const enabled = !!status?.master_enabled;
  const writable = !!status?.operate_active;
  // 凭证填了、开关开了，不等于连得上。领星后台把 AppSecret 一重置，这里以前照样亮
  // 绿点，底下每个面板却都在报 2001013。连接结果以后端最近一次真实换令牌为准。
  const conn = status?.connection;
  const broken = configured && enabled && conn?.ok === false;
  const state = !status ? "" : !configured ? "未配置凭证" : !enabled ? "数据未启用"
    : broken ? "连接失败" : writable ? "可写" : "只读";
  const tone: "good" | "warn" | "bad" | "idle" = !status ? "idle" : broken ? "bad" : !configured || !enabled ? "warn" : "good";
  const detail = status
    ? (broken ? `${conn?.error || "连接失败"}\n\n${conn?.hint || ""}\n\n` : "")
      + `OpenAPI：${configured ? "已配置" : "未配置"}\n数据总开关：${enabled ? "开" : "关"}\n操作开关：${writable ? "开（可写）" : "关（只读）"}`
    : "";
  return { warehouse, status, configured, enabled, writable, broken, state, tone, detail, conn };
}

/** 页头那句状态：领星接没接上、写开关开没开。正常时一句「领星 · 只读」，
 *  哪一环没接上就只说那一环；完整三项放悬浮提示里。 */
function OpsMeta() {
  const o = useOpsState();
  if (o.warehouse) return <MetaItem tone="idle">领星 · {o.warehouse.historyOnly?historyLabel(o.warehouse.historyReason):o.warehouse.ready?"本机授权已开启 · 网站会话待验证":"待登录"}</MetaItem>;
  if (!o.status) return null;
  return <MetaItem tone={o.tone} title={o.detail}>领星 · {o.state}</MetaItem>;
}

/** 页头右侧：修 / 启用 / 选店（只在按单店取数的 tab）/ 领星工具。 */
function OpsActions({ tab, adsSeg, onOpenConfig }: { tab: HomeTab; adsSeg: AdsSeg; onOpenConfig: () => void }) {
  const { sellers, storeSid, setStoreSid, enableMaster } = useLingXing();
  const o = useOpsState();
  // 店铺选择器只在**按单店取数**的 tab（优化建议 / 工单）出现。促销日历和广告看板
  // 有自己的店铺范围（可以看全部店铺），页头再放一个会让人以为两者联动。
  const perStore = tab === "tickets" || (tab === "ads" && adsSeg === "suggest");
  return (
    <div className="dsx-head-actions" data-tour="home-ops-status">
      {o.broken && <Button kind="primary" onClick={onOpenConfig} title={o.conn?.hint || ""}>怎么修</Button>}
      {o.status && !o.enabled && o.configured && (
        <Button kind="primary" onClick={() => { void enableMaster(); }}>启用数据（只读）</Button>
      )}
      {o.enabled && perStore && sellers.length > 0 && (
        <Select<string> icon="store" value={storeSid} onChange={setStoreSid}
          options={groupedStoreOptions(sellers, (x) => String(x.sid))} />
      )}
      <StoreSource web={!!o.warehouse} />
      {o.warehouse ? <Link className="dsx-btn" to="/warehouse?tab=connect&type=lingxing_item">管理领星账号</Link> :
        <Button icon="lingxing" onClick={onOpenConfig} title="数据浏览 / 审计 / 配置">领星工具</Button>}
    </div>
  );
}

/** 工单 tab 上的待确认徽标。**常驻**：不进工单页也得知道有几张等着。 */
function TicketBadge() {
  const { status } = useLingXing();
  const pending = status?.ticket_counts?.awaiting_human || 0;
  const reviewing = status?.ticket_counts?.reviewing || 0;
  if (pending > 0) return <span className="dsx-tab-badge" title={`${pending} 张工单待确认`}>{pending}</span>;
  if (reviewing > 0) return <span className="dsx-tab-badge soft" title={`${reviewing} 张工单复核中`}>{reviewing}</span>;
  return null;
}

function OpsTabBody({ tab, adsSeg:requestedSeg, setAdsSeg, onOpenConfig, focusTicket, onFocusConsumed, onGoTickets }: {
  tab: HomeTab;
  adsSeg: AdsSeg;
  setAdsSeg: (s: AdsSeg) => void;
  onOpenConfig: () => void;
  focusTicket: string;
  onFocusConsumed: () => void;
  onGoTickets: (id?: string) => void;
}) {
  const navigate=useNavigate();
  const { status, loading, error, storeSid, warehouse } = useLingXing();

  const [report,setReport] = useState<"settlement"|"campaign">("campaign");
  const [days,setDays] = useState<CampaignDays>(7);
  // 旧书签可能指向投放或建议。离线时只挂载同一来源的历史看板。
  const adsSeg = warehouse?.historyOnly ? "board" : requestedSeg;
  const adScope = warehouse && report==="settlement" ? "settlement" : campaignScopes[days];
  const seg = <>
    {!warehouse?.historyOnly && <Segmented<AdsSeg> value={adsSeg} onChange={setAdsSeg}
      options={[{value:"board",label:"看板"},{value:"suggest",label:"优化建议"},{value:"launch",label:"起步与规则"}]}/>}
    {warehouse && adsSeg!=="launch" && <Segmented<"settlement"|"campaign"> value={report} onChange={setReport}
      options={[{value:"campaign",label:"全部活动"},{value:"settlement",label:"商品广告"}]} />}
    {((warehouse && adsSeg!=="launch" && report==="campaign") || (!warehouse && adsSeg==="board")) &&
      <Segmented<string> value={String(days)} onChange={v=>setDays(Number(v) as CampaignDays)} options={[
        {value:"1",label:"昨天"},{value:"7",label:"近 7 天"},{value:"14",label:"近 14 天"},{value:"30",label:"近 30 天"},
      ]} />}
  </>;
  if (warehouse && !warehouse.ready) return <>{warehouse.login}</>;
  const history = warehouse?.historyOnly && <ReportNotice state={["history", warehouse.historyReason]}>{historyLabel(warehouse.historyReason)}。同步、分析建议和广告操作已暂停。</ReportNotice>;
  if (warehouse?.historyOnly && tab==="tickets") return <>{history}<Card><EmptyState icon="lingxing" title="工单已暂停" desc="可在广告看板查看本机已有的活动和投放明细。"/></Card></>;
  if (warehouse && tab === "ads" && adsSeg === "launch" && !new URLSearchParams(location.search).has("flow"))
    return <>{seg}<WebCampaign key={warehouse.revision} version={warehouse.version}/></>;
  if (tab === "ads" && adsSeg === "launch") return <Suspense fallback={<PanelFallback what="广告工具" />}>
    <AdLaunch lead={seg} onOpenConfig={warehouse?()=>navigate("/store?panel=config&tab=ads&seg=launch"):onOpenConfig}/></Suspense>;
  if (loading) return <PanelFallback what="领星状态" />;
  if (error) {
    return (
      <Card><EmptyState icon="lingxing" title="读不到领星状态" desc={`${error}（后端可能未重启，新接口未生效）`} /></Card>
    );
  }
  // 促销/广告自己会用 LingXingGate 判断并给出去处；建议/工单没有那层，在这里兜住。
  const needsData = tab === "tickets" || tab === "profit" || tab === "inventory"
    || (tab === "ads" && adsSeg === "suggest");
  if (!warehouse && !status?.master_enabled && needsData) {
    return (
      <Card>
        {tab === "ads" && seg}
        <EmptyState icon="lingxing" title="还没接上领星"
          desc="先填好 OpenAPI 凭证、测试连接，再打开数据总开关。写操作另有独立的「操作开关」和三重复核，默认全关。"
          action={<Button kind="primary" onClick={onOpenConfig}>去配置领星</Button>} />
      </Card>
    );
  }

  return (
    <Suspense key={warehouse && warehouse.revision+":"+!!warehouse.historyOnly} fallback={<PanelFallback what="面板" />}>
      {history}
      {tab === "ads" && (adsSeg === "board" ? <AdsBoard key={warehouse ? warehouse.revision : "api"} lead={seg} scope={adScope} days={days} />
        : <LingXingSuggest key={warehouse ? warehouse.revision : "api"} scope={adScope} lead={seg} storeSid={storeSid} onGoTickets={onGoTickets} />)}
      {tab === "profit" && <ProfitBoard />}
      {tab === "inventory" && <InventoryBoard />}
      {tab === "promo" && <PromoCalendar />}
      {warehouse && tab!=="tickets" && tab!=="promo" && (tab!=="ads" || adsSeg==="board") &&
        <StoreReports tab={tab==="inventory"?"fba":tab} warehouse={warehouse}/>}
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
          {panel === "config" && <LingxingPanel />}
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
  const { search, hash } = useLocation();
  const params = new URLSearchParams(search);
  const tab = normalizeTab(params.get("tab"));
  // 在店铺组件挂载前迁移旧书签，避免触发店铺读取或改写上次选中的标签。
  if (tab === "history") {
    const tool = TOOL_PANELS.some(([key]) => key === params.get("panel"));
    const section = params.get("section");
    params.delete("section");
    params.delete("tab");
    if (tool) params.set("tab", "ads");
    else if (section) params.set("tab", section);
    const query = params.toString();
    return (tool ? "/store" : "/bi") + (query ? "?" + query : "") + hash;
  }
  const belongs = sideOf(tab);
  if (!belongs || belongs === side) return null;
  return (belongs === "ops" ? "/store" : "/dashboard") + search;
}

/** 市场看板（/dashboard）：看别人。所有人可见。 */
export default function Home() {
  const { role } = useAuth();
  const redirect = useWrongSideRedirect("market");
  const [params] = useSearchParams();
  // 非管理员带着经营侧 tab 进来：那一页他进不去，留在市场看板即可。
  if (redirect && role === "admin") return <Navigate to={redirect} replace />;
  return (
    <ToastProvider>
      <Cockpit key={params.get("history") === "sellersprite" ? "history" : "market"} isAdmin={role === "admin"} side="market" />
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
  return <ToastProvider><StoreLanding /></ToastProvider>;
}

// 先核对当前用户选择，再加载对应店铺和后台轮询。
function StoreLanding() {
  const {loading,web,failed,retry}=useStoreSource();
  if(failed)return <StoreSourceError retry={retry}/>;
  if (loading) return <PanelFallback what="店铺账号" />;
  if (!web) {
    return <LingXingProvider><StoreCockpit/></LingXingProvider>;
  }
  return <Suspense fallback={<PanelFallback what="店铺账号" />}>
    <WarehouseStore><StoreCockpit/></WarehouseStore>
  </Suspense>;
}

function StoreCockpit() {
  const { username } = useAuth();
  const { warehouse } = useLingXing();
  return <ReportWarnings scope={["store", username, warehouse?.revision || "api"]}>
    <Cockpit isAdmin side="ops" />
  </ReportWarnings>;
}

function Cockpit({ isAdmin, side }: {
  isAdmin:boolean; side:TabGroup;
}) {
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
  const opsScroll=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    opsScroll.current?.scrollTo(0,0);
  },[tab]);
  const [preferredSource, setDataSourceState] = useState<DataSourceId>(getDataSource);
  const historyLink = side === "market" && params.get("history") === "sellersprite";
  const dataSource = historyLink ? "web:sellersprite" : preferredSource;
  useDataSources();
  useWebsiteChoice(setDataSourceState);
  const [alertReloadKey, setAlertReloadKey] = useState(0);
  // 收件箱里的工单条目带着 ?focus=<工单号> 进来，直接定位到那一张。
  const [focusTicket, setFocusTicket] = useState(() => params.get("focus") || "");
  const [adsSeg, setAdsSegRaw] = useState<AdsSeg>(() =>
    params.get("seg") === "launch" ? "launch" : params.get("tab") === "suggest" || params.get("seg") === "suggest"
      || (!params.get("tab") && localStorage.getItem(STORAGE_STORE_TAB) === "suggest")
      ? "suggest" : "board");
  const setAdsSeg = (v: AdsSeg) => {
    setAdsSegRaw(v);
    const next = new URLSearchParams(params);
    if (v !== "board") next.set("seg", v); else next.delete("seg");
    setParams(next, { replace: true });
  };
  // 齿轮对话框。深链 ?panel=config 会直接把它打开（领星板块的老书签就落在这儿）。
  const [toolPanel, setToolPanel] = useState<ToolPanel | null>(() => {
    const p = params.get("panel");
    return isAdmin && (p === "browse" || p === "audit" || p === "config") ? p : null;
  });
  // API 配置入口仅在对话框打开期间使用 API，关闭后恢复共享来源。
  const panelParam = params.get("panel");
  useEffect(() => {
    if (isAdmin && (panelParam === "browse" || panelParam === "audit" || panelParam === "config")) {
      setToolPanel(panelParam);
    }
  }, [panelParam, isAdmin]);

  function closePanel() {
    setToolPanel(null);
    if (panelParam) {
      const next = new URLSearchParams(params);
      next.delete("panel");
      setParams(next, { replace: true });
    }
  }

  // 第二道闸：tab 还能被 setTab 改动，而"经营组"这个判断的下游是**要不要调
  // useLingXing**，错一次就是白屏。所以既要 tab 属于经营组，也要这一页就是店铺页。
  const group: TabGroup = TABS.find((t) => t.key === tab)?.group ?? "market";
  const isOps = isAdmin && side === "ops" && group === "ops";

  // Persist + reload all data when the source changes (the tab body remounts
  // via its key, and AlertStrip re-fetches via reloadKey).
  const changeDataSource = (id: DataSourceId) => {
    if (id === dataSource && (!historyLink || marketSource.historyOnly)) return;
    if (historyLink) {
      const next = new URLSearchParams(params);
      next.delete("history");
      setParams(next, { replace: true });
    }
    setDataSource(id);
    setDataSourceState(id);
    setAlertReloadKey((k) => k + 1);
  };
  const marketSource = dataSourceMeta(dataSource, "home");
  // 旧链接即使在恢复登录后打开，也不能自动启动联网刷新或回退到其他来源。
  const dsReady = marketSource.ready && (!historyLink || marketSource.historyOnly);
  const marketBoard = marketSource.direct || marketSource.historyOnly;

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

  const currentMkt = MARKETPLACES.find((m) => m.code === marketplace) ?? MARKETPLACES[0];
  const openConfig = () => setToolPanel("config");

  return (
    <div className={"home-cockpit dsx-enter" + (isOps ? "" : " home-market")}>
      {/* ── 页头：标题 + 状态 + 操作 / 标签。站点与数据源只对市场侧有意义（经营侧按**店铺**取数），
           所以这一组随页面换掉，而不是两套控件并排让人猜哪个管哪边。 ── */}
      <PageHeader<HomeTab>
        title={side === "ops" ? "我的店铺" : "市场看板"}
        meta={isOps ? <><OpsMeta /><RestoreWarnings/></> : <MetaItem>{dataSourceMeta(dataSource, "home").name} · {currentMkt.name}站</MetaItem>}
        actions={isOps ? <OpsActions tab={tab} adsSeg={adsSeg} onOpenConfig={openConfig} /> : (
          <div className="dsx-head-actions" data-tour="home-source">
            <DataSourcePicker value={dataSource} onChange={changeDataSource} surface="home" />
            <MarketplacePicker value={marketplace} onChange={setMarketplace} options={MARKETPLACES} />
          </div>
        )}
        tabs={visibleTabs.map((t) => ({ key: t.key, label: t.label, badge: t.key === "tickets" && isOps ? <TicketBadge /> : undefined }))}
        tab={tab} onTab={setTab}
      />

      {/* ── 异动：市场侧的 ASIN 价格 / 排名 / 活动变化。经营组不显示 —— 它跳转的目标
           （竞品 / 自有 ASIN）都在市场组，挂在广告看板上方只会把人弹走。 ── */}
      {!isOps && dsReady && !marketBoard && (
        <AlertStrip
          reloadKey={alertReloadKey}
          dataSource={dataSource}
          marketplace={marketplace}
          onJump={(kind, mkt) => { setMarketplace(mkt); setTab(kind); }}
        />
      )}

      {/* ── Tab body ──
           市场侧按 数据源/站点 重挂载（换源要重新取数，也防上一个站点的在途请求
           串进新站点）；经营侧按**店铺**取数，不吃这两个 key。 */}
      <div className="home-tab-body wb-enter"
           key={isOps ? tab : tab + ":" + dataSource + ":" + marketplace + ":" + !!marketSource.historyOnly}>
        {isOps ? (
          // 经营侧每个标签都放进同一个滚动区：外壳 .home-cockpit 是 height:100% + overflow:hidden，
          // 不包这一层，超出一屏的部分直接被裁掉、滚轮也滚不动。以前广告 / 促销被当成「自带 .cp-page
          // 会自己滚」跳过了这一层，两个组件重做后根节点早就不是 .cp-page 了 —— 广告看板因此滚不动。
          <div ref={opsScroll} className="home-ops-scroll scroll-thin">
            <OpsTabBody tab={tab} adsSeg={adsSeg} setAdsSeg={setAdsSeg} onOpenConfig={openConfig} focusTicket={focusTicket}
                        onFocusConsumed={() => setFocusTicket("")}
                        onGoTickets={(id) => { if (id) setFocusTicket(id); setTab("tickets"); }} />
          </div>
        ) : !dsReady ? (
          <DataSourcePlaceholder name={dataSourceMeta(dataSource, "home").name} />
        ) : (
          // 四个标签都在同一个滚动区里。外壳 .home-cockpit 是 overflow:hidden（为了让经营侧的
          // 广告看板自己管滚动），以前只有「大盘」包了这一层，关键词 / 竞品 / 自有 ASIN 超出一屏
          // 的部分直接被裁掉、滚不动。
          <div className="home-merged-scroll scroll-thin" key={`${marketplace}:${dataSource}`}>
            {marketSource.historyOnly && <Notice tone="warn">
              当前仅显示本机历史。<Link to="/warehouse?tab=connect">登录卖家精灵后更新</Link>
            </Notice>}
            {tab === "keyword" && <KeywordMonitor marketplace={marketplace} dataSource={dataSource} />}
            {tab === "competitor" && (
              <AsinMonitor kind="competitor" marketplace={marketplace} dataSource={dataSource} onChanged={() => setAlertReloadKey((k) => k + 1)} />
            )}
            {tab === "own" && (
              <AsinMonitor kind="own" marketplace={marketplace} dataSource={dataSource} onChanged={() => setAlertReloadKey((k) => k + 1)} />
            )}
            {tab === "market" && dataSource.startsWith("web:") && !marketBoard && (
              <Card><EmptyState icon="report" title="网页来源提供单品和关键词"
                desc="选择「关键词」「竞品」或「自有 ASIN」查询。大盘需要另一类市场数据。"/></Card>
            )}
            {tab === "market" && (!dataSource.startsWith("web:") || marketBoard) && (
              // 两个组件各自是 .pulse-page（自带 height:100% 的滚动区）。叠在一起要由
              // 外层统一滚，否则就是一页里两个各滚各的框。
              <div className="dsx-stack">
                <MarketTraffic marketplace={marketplace} dataSource={dataSource} />
              </div>
            )}
          </div>
        )}
      </div>

      {isAdmin && toolPanel && (
        <LingXingToolsDialog panel={toolPanel} setPanel={setToolPanel}
                             onClose={closePanel} />
      )}

    </div>
  );
}
