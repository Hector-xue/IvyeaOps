import { api } from "./client";

// 自定义数据源（MCP / REST）的增删改 / 探测 / 试跑，以及数据仓。
// 内置三家（Sorftime / 卖家精灵 / SIF）不走这里，它们的 key 仍在 settings.ts。

export type AuthMode = "auto" | "none" | "query" | "header" | "bearer" | "oauth";

export type CapabilitySpec = {
  tool?: string;
  args?: Record<string, unknown>;
  record?: string;
  rows?: string;
  fields?: Record<string, string>;
  row_fields?: Record<string, string>;
  summary_fields?: Record<string, string>;
  steps?: { label: string; tool: string; args?: Record<string, unknown> }[];
};

export type CustomDataSource = {
  id: string;
  name: string;
  enabled: boolean;
  /** http / sse = MCP；rest = 普通 HTTP+JSON 接口（含自建数据网关），能力里的「工具」写成请求行 GET /路径 */
  transport: "http" | "sse" | "rest";
  url: string;
  auth: { mode: AuthMode; name: string; value: string; value_set?: boolean };
  headers: Record<string, string>;
  headers_set?: string[];
  handshake: boolean;
  envelope: string;
  timeout: number;
  surfaces: string[];
  capabilities: Record<string, CapabilitySpec>;
  note: string;
};

export type ProbeResult = {
  ok: boolean;
  error?: string;
  count: number;
  note?: string;
  tools: { name: string; description: string; params: string[]; required: string[] }[];
};

export type TestResult = {
  ok: boolean;
  errors: string[];
  filled_fields?: number;
  result: unknown;
};

export async function listDataSources(): Promise<{
  sources: CustomDataSource[];
  member_views?: {id:string;name:string;on_demand?:boolean;direct?:boolean;history_only?:boolean;
    history_reason?:HistoryReason;requires_login?:boolean}[];
  capabilities: string[];
  surfaces: string[];
  surface_requires: Record<string, string[]>;
}> {
  const r = await api.get("/data-sources");
  return r.data;
}

/** 某个板块下哪些数据源已经能用（内置源要填了 Key、自定义源要配好）。 */
export type ConfiguredSource = { id: string; label: string; modes?: string[] };

export async function listConfiguredSources(surface: string): Promise<ConfiguredSource[]> {
  const { data } = await api.get("/data-sources/configured", { params: { surface } });
  return Array.isArray(data?.sources) ? data.sources : [];
}

export async function saveDataSource(source: CustomDataSource): Promise<CustomDataSource> {
  const r = await api.post("/data-sources", { source });
  return r.data.source;
}

export async function deleteDataSource(id: string): Promise<void> {
  await api.delete(`/data-sources/${encodeURIComponent(id)}`);
}

// 探测和试跑都要真打一次外部服务器，30 秒的全局默认不够用。
const SLOW = { timeout: 120000 };
// 自动配置会连着真调十几个工具（每个都可能几秒），120 秒不够；
// 这里放宽到 5 分钟，进度由界面上的忙态负责交代。
const AUTOCONFIG = { timeout: 300000 };

export async function probeDataSource(source: CustomDataSource): Promise<ProbeResult> {
  const r = await api.post("/data-sources/probe", { source }, SLOW);
  return r.data;
}

export type AutoReport = {
  ok: boolean;
  error?: string;
  tools: number;
  surfaces: string[];
  auth?: string;
  capabilities: CapabilityOutcome[];
};

export type CapabilityOutcome = {
  id: string; label: string; ok: boolean;
  tool?: string; matched?: number; missing?: string[]; error?: string;
  // 没配上时说清是哪一种：这台服务器真没有这类工具 / 有但必填参数认不出 /
  // 有而且参数没问题、只是名字认不出 / 调用失败 / 调通了但返回里没有需要的字段
  reason?: "no_tool" | "unfillable" | "not_recognized" | "call_failed" | "no_data";
  // reason 是 not_recognized 或试过仍不成时，还能用的工具 —— 让用户自己指一个
  candidates?: { tool: string; description: string; args: Record<string, unknown> }[];
};

export async function remapCapability(
  source: CustomDataSource, capability: string, tool: string,
  sampleKeyword: string, sampleAsin: string, marketplace = "US",
): Promise<{ ok: boolean; spec: CapabilitySpec | null; matched?: number;
             missing?: string[]; error?: string | null }> {
  const r = await api.post("/data-sources/remap", {
    source, capability, tool,
    sample_keyword: sampleKeyword, sample_asin: sampleAsin, marketplace,
  }, SLOW);
  return r.data;
}

export async function autoconfigDataSource(
  source: CustomDataSource, sampleKeyword: string, sampleAsin: string, marketplace: string,
): Promise<{ source: CustomDataSource | null; report: AutoReport }> {
  const r = await api.post("/data-sources/autoconfig", {
    source, sample_keyword: sampleKeyword, sample_asin: sampleAsin, marketplace,
  }, AUTOCONFIG);
  return r.data;
}

export async function testDataSource(
  source: CustomDataSource, capability: string, query: string, marketplace: string,
): Promise<TestResult> {
  const r = await api.post("/data-sources/test",
    { source, capability, query, marketplace }, SLOW);
  return r.data;
}

// ── 登录授权（OAuth）：Helium 10 这类不发 key、只能用账号登录的源 ──────────────

export type OAuthStatus = {
  connected: boolean; issuer?: string; scope?: string; expires_at?: number;
  can_refresh?: boolean; expired?: boolean;
};

export async function oauthStatus(url: string): Promise<OAuthStatus> {
  const r = await api.get("/data-sources/oauth/status", { params: { url } });
  return r.data;
}

/** 开始登录：返回授权页地址，调用方在新窗口打开。回调落在本站，用浏览器自己的 origin 拼。 */
export async function oauthStart(url: string): Promise<{ authorize_url: string; state: string; issuer: string }> {
  const r = await api.post("/data-sources/oauth/start", { url, origin: window.location.origin }, SLOW);
  return r.data;
}

export async function oauthLogout(url: string): Promise<void> {
  await api.post("/data-sources/oauth/logout", { url, origin: window.location.origin });
}

/** 常用数据源预设：一键带出端点和鉴权方式。只放查证过真实端点的。 */
export const SOURCE_PRESETS: {
  id: string; name: string; url: string; auth: AuthMode; note: string; login?: string;
}[] = [
  {
    id: "helium10", name: "Helium 10", url: "https://mcp.helium10.com/mcp", auth: "oauth",
    login: "用 Helium 10 账号登录",
    note: "Helium 10 官方 MCP。用 Helium 10 账号登录授权，不需要密钥；需要 Diamond 及以上套餐。登录后点「自动配置」，按它实际提供的工具对接。",
  },
];


// ── 数据仓（services/warehouse）：有效期内同样的查询复用已取的数据、不再扣点 ──────────
export interface WarehouseStat { source: string; hits: number; fetches: number; saved: number; entries: number; bytes: number }
export interface WarehouseInfo { enabled: boolean; stats: WarehouseStat[]; ttl: { source: string; tool: string; days: number }[] }

export async function warehouseInfo(): Promise<WarehouseInfo> {
  return (await api.get("/data-sources/warehouse")).data;
}

export async function warehouseSwitch(enabled: boolean): Promise<boolean> {
  return (await api.post("/data-sources/warehouse", { enabled })).data.enabled;
}

export async function warehouseClear(): Promise<number> {
  return (await api.delete("/data-sources/warehouse")).data.cleared;
}

export type GatewayCatalog = {
  capabilities: {key: string; label: string; kind: "asin" | "keyword"; definition: string; days: number}[];
  sources: {id: string; name: string; capabilities: string[]}[];
  enabled: boolean;
  recent: StoredQuery[];
};
export type StoredQuery = {
  source: string; name: string; capability: string; query: string; shop: string; site: string;
  fetched_at: string; fresh: boolean;
};
export type ShopBridge = {enabled:boolean; endpoint:string; has_token:boolean};
export type GrantState = "saved" | "paired" | "paused" | "missing" | "disabled";
export const grantLabels:Record<GrantState,string> = {
  saved:"网页授权已保存 · 会话待验证",
  paired:"电脑已登记 · 会话待验证",
  paused:"网页授权已暂停",
  missing:"网页授权缺失",
  disabled:"网页未授权",
};
export type HistoryReason = "expired" | "review" | "";
export function historyLabel(reason?:HistoryReason) {
  return (reason==="review" ? "权限待核对" : reason==="expired" ? "登录过期" : "授权已暂停")+" · 仅查本机历史";
}
export type MemberSource = {
  grant_state?: GrantState;
  history_only?: boolean;
  history_reason?: HistoryReason;
  last_read_at?: number;
  source: string; label: string; task_type: string; enabled: boolean; node: string; cap?: number|null; reason: string;
  today: number; attempts: number; monthly: number; reused: number; saved: number; retry_in: number;
  on_demand: boolean; builtin?: boolean; rev?:string;
};
export type WarehouseFiles = Partial<Record<"guide" | "windows", {bytes:number; sha256:string}>>;
export type MemberState = {channels: MemberSource[]; nodes: import("./desk").DeskNode[]; bridge:ShopBridge; downloads?:WarehouseFiles};
export type GatewayResult = {
  source: string; source_name: string; site: string; query: string; capability: string; channel: string;
  definition: string; fetched_at: string; ttl_days: number; cached: boolean; coalesced: boolean;
  warnings: string[]; data: unknown; persisted: boolean;
};
export type ShopProduct = {
  shop:string; site:string; asin:string; msku:string; fetched_at:string;
  fba_available?:number; units_30d?:number; price?:number;
};
export type ShopProducts = {
  enabled:boolean; api_ready:boolean; days:number; sites:string[];
  account:MemberSource & {rev:string}; rows:ShopProduct[];
};
const listingPath = "/data-sources/lingxing-products";
export const campaignScopes = {1:"campaign_1d",7:"campaign_7d",14:"campaign_14d",30:"campaign_30d"} as const;
export type CampaignDays = keyof typeof campaignScopes;
export type CampaignScope = typeof campaignScopes[CampaignDays];
export type AdDetailScope = `${"terms"|"keywords"|"products"|"queries"|"targets"}_${CampaignDays}d`;
export type StoreReportKind = CampaignScope | AdDetailScope | "settlement"|"fba"|"campaign"|"promotion"|"promotion_calendar";
export type StoreRow = Record<string,number|string|undefined>;
export type StoreReport = {
  quality?: string; note?: string; missing_fields?: Record<string,number>;
  kind:StoreReportKind; rows:StoreRow[]; fetched:number; stale?:boolean; period?:[string,string]|null;
  pages?:number; origin?:"visible-grid"|"import"|"order-codes"|"activities"; skipped?:number; total?:number;
};
export async function shopReport(kind:StoreReportKind,revision:string):Promise<StoreReport> {
  return (await api.get("/data-sources/lingxing-reports/"+kind,{params:{revision}})).data;
}
export type ShopBoardKind = "inventory" | "profit" | "ads" | "promo";
export async function shopBoard<T>(kind:ShopBoardKind,revision:string,params:object):Promise<T> {
  return (await api.get<T>("/data-sources/lingxing-boards/"+kind,{params:{...params,revision}})).data;
}
export async function importReport(kind:"campaign"|"promotion",revision:string,upload:File) {
  const form=new FormData();
  form.append("upload",upload);
  return (await api.post("/data-sources/lingxing-reports/"+kind+"/import",form,{params:{revision},timeout:90000})).data;
}
export type WebRefreshScope = CampaignScope | AdDetailScope | "performance"|"promotion_calendar"|"listing"|"settlement"|"fba"|"competitor"|"own"|"keyword"|"market";
export type MarketRow = {rank:number;parent_asin:string;asin:string;title:string;brand:string;price:number|null;units:number;
  revenue:number|null;reviews:number|null;rating:number|null;share?:number|null;category_name?:string;bsr?:number;reason?:string};
export type MarketPanel = {
  fetched?:number; points?:import("./home").MarketPoint[];
  own?:import("./home").SeriesPoint[]; competitor?:import("./home").SeriesPoint[];
  category?:Pick<import("./home").CategoryResult, "summary"|"changes"|"bands">;
  sample?:MarketRow[]; related?:MarketRow[];
  coverage?:{pages:number; scanned:number; available:number; positions?:number; missing?:number[]; changing?:boolean};
};
export type WebRefresh = MarketPanel & {
  history_only?: boolean;
  scope:WebRefreshScope; site:string; rev:string; enabled:boolean; clock:string; zone:string; due:number;
  status:"idle"|"queued"|"running"|"done"|"partial"|"failed"|"stopped"; updated?:number;
  total?:number; done?:number; failed?:number; detail?:string;
  query?:string; expired?:boolean; complete?:boolean; missing_only?:boolean;
  plan_query?:string; job_query?:string;
  node_id?:string; node_path?:string; category_name?:string; exact?:MarketPanel;
  choices?:Array<{path:string;name:string;count:number}>;
};
export const loadRefresh = async (scope:WebRefreshScope,site:string,query?:string):Promise<WebRefresh> =>
  (await api.get("/data-sources/refresh",{params:{scope,site,query}})).data;
export const saveRefresh = async (value:WebRefresh,action:"run"|"enable"|"disable"|"stop"|"ensure",clock:string,zone:string,query?:string,category_path?:string):Promise<WebRefresh> =>
  (await api.post("/data-sources/refresh",{scope:value.scope,site:value.site,revision:value.rev,action,clock,zone,query,category_path})).data;
export async function ensureStoreReport(scope: WebRefreshScope, revision: string, query?:string): Promise<WebRefresh> {
  return (await api.post("/data-sources/refresh", {scope, revision, action:"ensure",query})).data;
}
export const shopProducts = async ():Promise<ShopProducts> => (await api.get(listingPath)).data;
export const readProducts = async (revision:string):Promise<ShopProducts & {imported:number; skipped:number}> =>
  (await api.post(listingPath, {revision, approved:true}, {timeout:120000})).data;
export const gatewayCatalog = async ():Promise<GatewayCatalog> => (await api.get("/data-sources/gateway")).data;
export const gatewayDays = async (days: Record<string,number>) => (await api.post("/data-sources/gateway", {days})).data;
export const members = async ():Promise<MemberState> => (await api.get("/data-sources/members")).data;
export const setupBridge = async (body:{enabled:boolean; endpoint?:string; token?:string}):Promise<ShopBridge> =>
  (await api.post("/data-sources/shop-bridge",body)).data;
export const setupMember = async (source:string, body:{enabled:boolean;approved:boolean;node:string;on_demand:boolean}):Promise<MemberState> =>
  (await api.post("/data-sources/members/" + encodeURIComponent(source),body)).data;
export async function lookupData(name: string, params: Record<string,string|boolean>, signal?: AbortSignal): Promise<GatewayResult> {
  const path = "/data/" + encodeURIComponent(name);
  const { cache_only, ...query } = params;
  if (!cache_only && (String(query.source).startsWith("web:") || query.source==="rest:lingxing")) {
    return (await api.post(path, query, { timeout: 120000, signal })).data;
  }
  return (await api.get(path, { params, timeout: 120000, signal })).data;
}

export type LoginView = { id:string; ready:boolean; native:boolean; domain:string; image?:string; pending?:boolean; connected?:boolean; revision?:string };
export type LoginEvent = ["click"|"down"|"move"|"up", [number,number]] | ["text"|"key", string] | ["scroll", number];
export const websiteLogin = async (source:string, body:
  {action:"start";mobile:boolean} | {action:"cancel";id:string} | {action:"view";id:string;events:LoginEvent[]} |
  {action:"approve";id:string;on_demand:boolean;approved:true}): Promise<LoginView> =>
  (await api.post("/data-sources/members/" + encodeURIComponent(source) + "/login", body, {timeout:55000})).data;
export const registerHelium = async () => (await api.post("/data-sources/helium10")).data;


export async function currentStorePreference() {
  const {data}=await api.get<{source:"api"|"web"}>("/data-sources/store-preference");
  if(data?.source!=="web"&&data?.source!=="api")throw new Error("未能读取店铺来源");
  return data.source;
}
export async function storePreference(source:"web"|"api") {
  await api.post("/data-sources/store-preference",{source});
}

export interface PairedPlan {
  rev:string;
  status:WebRefresh["status"];
  job_query?:string;
  detail?:string;
  total?:number;
  done?:number;
  snapshot?:{query:string;site:string;kind:string;rows:unknown[];count:number;scanned:number;available:number;fetched:number};
}
export async function pairedPlan(kind:string,site:string,query?:string):Promise<PairedPlan>{
  return (await api.get("/data-sources/refresh",{params:{scope:"paired_"+kind,site,query}})).data;
}
export async function pairedBatch(kind:string,site:string,revision:string,items?:string[]):Promise<PairedPlan>{
  return (await api.post("/data-sources/refresh",{scope:"paired_"+kind,site,revision,items,
    action:items?"paired_batch":"stop"})).data;
}
