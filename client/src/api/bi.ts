// 经营分析（BI）。字段与 server/app/services/bi/{query,sync}.py 一一对应。
import { api } from "./client";

/** 一行聚合结果：求和项 + 后端算好的比率（比率都是「总和 ÷ 总和」）。 */
export interface BiMetrics {
  volume: number;
  order_items: number;
  amount: number;
  net_amount: number;
  sessions_total: number;
  page_views_total: number;
  impressions: number;
  clicks: number;
  spend: number;
  ad_sales_amount: number;
  ad_order_quantity: number;
  gross_profit: number;
  predict_gross_profit: number;
  return_count: number;
  aov: number | null;
  cvr: number | null;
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

export interface BiDay extends BiMetrics {
  day: string;
  /** 这一天所有选中的店铺都同步到了。false 时 0 可能只是「还没拉到」。 */
  complete: boolean;
  synced_stores: number;
}

export interface BiRow extends BiMetrics {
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
  amount_delta?: number;
  amount_change?: number | null;
}

export interface BiOverview {
  start: string;
  end: string;
  currency: string;
  totals: BiMetrics;
  prev?: { start: string; end: string; totals: BiMetrics; series: BiDay[] };
  series: BiDay[];
  stores: BiRow[];
  movers?: { up: BiRow[]; down: BiRow[] };
  complete_days: number;
  days: number;
}

export interface BiTable {
  dim: "asin" | "parent" | "store";
  total: number;
  rows: BiRow[];
  currency: string;
  start: string;
  end: string;
}

export interface BiStatus {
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
  stores: { sid: number; name: string; country: string; currency: string; group_key?: string; group_name?: string; erp_name?: string }[];
}

export type BiFilter = { start: string; end: string; sids: number[]; compare: boolean; revision?: string };

// 网页授权版本始终随查询发送。API 老书签保持原参数。
const source = (revision?:string) => revision ? {source:"web",revision} : {};
const qp = (f: BiFilter) => ({
  ...source(f.revision),
  start: f.start, end: f.end, sids: f.sids.join(","), compare: f.compare,
});

export async function biStatus(revision?:string) {
  const { data } = await api.get<BiStatus>("/bi/status",{params:source(revision)});
  return data;
}

export async function biSync(enable = false) {
  const { data } = await api.post<{ ok: boolean; status: BiStatus }>("/bi/sync", { enable });
  return data;
}

export async function biOverview(f: BiFilter) {
  const { data } = await api.get<BiOverview>("/bi/overview", { params: qp(f) });
  return data;
}

export async function biTable(f: BiFilter, opts: { dim: BiTable["dim"]; sort: string; desc: boolean; limit?: number; q?: string }) {
  const { data } = await api.get<BiTable>("/bi/table", {
    params: { ...qp(f), dim: opts.dim, sort: opts.sort, desc: opts.desc, limit: opts.limit ?? 200, q: opts.q || "" },
  });
  return data;
}

export function biExportUrl(f: BiFilter, dim: BiTable["dim"], sort: string, q = ""): string {
  const p = new URLSearchParams({ start: f.start, end: f.end, sids: f.sids.join(","), compare: String(f.compare), dim, sort, q });
  if(f.revision){p.set("source","web");p.set("revision",f.revision);}
  return `/api/bi/export?${p}`;
}
