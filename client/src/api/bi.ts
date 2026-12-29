// 经营分析（BI）。字段与 server/app/services/bi/{query,sync}.py 一一对应。
import { api } from "./client";

/** 一行聚合结果：求和项 + 后端算好的比率（比率都是「总和 ÷ 总和」）。 */
export interface BiMetrics {
  volume: number | null;
  order_items: number | null;
  amount: number | null;
  net_amount: number | null;
  sessions_total: number | null;
  page_views_total: number | null;
  impressions: number | null;
  clicks: number | null;
  spend: number | null;
  ad_sales_amount: number | null;
  ad_order_quantity: number | null;
  gross_profit: number | null;
  predict_gross_profit: number | null;
  return_count: number | null;
  aov: number | null;
  cvr: number | null;
  ad_cvr?: number | null;
  ctr: number | null;
  cpc: number | null;
  acos: number | null;
  tacos: number | null;
  roas: number | null;
  ad_order_share: number | null;
  margin: number | null;
  settled_margin: number | null;
  refund_rate: number | null;
  buy_box: number | null;
}

interface FieldCoverage {
  missing_fields?: string[];
  metric_quality?: "partial" | "complete" | "missing";
}

export interface BiDay extends BiMetrics, FieldCoverage {
  quality?:string; fetched?:number;
  day: string;
  /** 这一天所有选中的店铺都同步到了。false 时 0 可能只是「还没拉到」。 */
  complete: boolean;
  synced_stores: number;
}

export interface BiRow extends BiMetrics, FieldCoverage {
  previous_only?:boolean;
  point_day?:string;
  sid: number;
  store: string;
  country: string;
  asin?: string;
  parent_asin?: string;
  item_name?: string;
  image?: string;
  avg_star?: number | null;
  reviews_count?: number | null;
  cate_rank?: number | null;
  afn_fulfillable_quantity?: number | null;
  available_days?: number | null;
  amount_prev?: number;
  volume_prev?: number | null;
  predict_gross_profit_prev?: number | null;
  gross_profit_prev?: number | null;
  refund_rate_prev?: number | null;
  parent_changed?: boolean;
  amount_delta?: number;
  amount_change?: number | null;
}

export interface BiOverview extends FieldCoverage {
  source_warning?: string;
  fx?: {source:string;target:string;missing:number;quotes:{day:string;original:string;rate_day:string|null;rate:string|null}[]};
  quality?:string;
  missing_dates?:string[];
  start: string;
  end: string;
  currency: string;
  totals: BiMetrics & FieldCoverage;
  prev?: { start: string; end: string; totals: BiMetrics & FieldCoverage; series: BiDay[] };
  series: BiDay[];
  stores: BiRow[];
  movers?: { up: BiRow[]; down: BiRow[] };
  complete_days: number;
  days: number;
}

export interface BiTable extends FieldCoverage {
  quality?: string;
  dim: "asin" | "parent" | "store";
  total: number;
  rows: BiRow[];
  currency: string;
  start: string;
  end: string;
}

export interface BiStatus {
  business_end?:string;
  scope_id?:string;
  actor_id?:string;
  currencies?:string[];
  currency_dates?:Record<string,string[]>;
  targets?:string[];
  account_id?:string;
  pending_dates?:string[];
  source?: "api" | "web";
  dates?: string[];
  fetched?: number;
  enabled: boolean;
  lingxing_configured: boolean;
  lingxing_enabled: boolean;
  connection: { ok: boolean | null; error: string; checked_at: number; hint: string };
  currency: string;
  backfill_days: number;
  progress: { running: boolean; done: number; total: number; started_at: number; finished_at: number; last_error: string; trigger: string };
  coverage: {
    stores: { sid: number; first: string; last: string; days: number; synced_at: number }[];
    rows: number;
    currency: string;
    last_error: { sid: number; day: string; error: string; synced_at: number } | null;
  };
  stores: { today?:string; sid: number; name: string; country: string; currency: string; group_key?: string; group_name?: string; erp_name?: string }[];
}

export type BiFilter = { currency?: string; report_currency?:string; start: string; end: string; sids: number[]; compare: boolean; revision?: string; scope_id?: string };

// 网页授权版本始终随查询发送。API 老书签保持原参数。
const source = (revision?:string) => revision ? {source:"web",revision} : {};
const qp = (f: BiFilter) => ({
  ...source(f.revision), currency:f.currency, report_currency:f.report_currency,
  ...(!f.revision && f.scope_id ? {scope_id: f.scope_id} : {}),
  start: f.start, end: f.end, sids: f.sids.join(","), compare: f.compare,
});

export async function biStatus(revision?:string) {
  const { data } = await api.get<BiStatus>("/bi/status",{params:source(revision)});
  return data;
}

export async function updateRates() {
  return (await api.post<{through:string}>("/bi/exchange-rates")).data;
}

export async function biSync(enable = false) {
  const { data } = await api.post<{ ok: boolean; status: BiStatus }>("/bi/sync", { enable });
  return data;
}

export async function biOverview(f: BiFilter) {
  const { data } = await api.get<BiOverview>("/bi/overview", { params: qp(f) });
  // 兼容旧接口或缓存。任一期有缺口时，保留已取得的数据，隐藏环比和涨跌归因。
  if (!f.compare || (data.quality && data.quality !== "complete") ||
      data.complete_days !== data.days || data.series.length !== data.days || !data.series.every(d=>d.complete) ||
      data.prev?.series.length !== data.days || !data.prev.series.every(d=>d.complete)) {
    return {...data,prev:undefined,movers:undefined};
  }
  return data;
}

type DetailOptions = { dim: BiTable["dim"]; sort: string; desc: boolean; q?: string };

function detailParams(f: BiFilter, { dim, sort, desc, q }: DetailOptions) {
  return { ...qp(f), dim, sort, desc, q: dim === "store" ? undefined : q || undefined };
}

export async function biTable(f: BiFilter, opts: DetailOptions & { limit?: number; offset?:number }) {
  const { data } = await api.get<BiTable>("/bi/table", {
    params: { ...detailParams(f, opts), limit: opts.limit ?? 200, offset:opts.offset },
  });
  return data;
}

export async function biExport(f: BiFilter, opts: DetailOptions, signal: AbortSignal) {
  const { data } = await api.get<Blob>("/bi/export", {
    params: detailParams(f, opts), responseType: "blob", signal,
  });
  return data;
}
