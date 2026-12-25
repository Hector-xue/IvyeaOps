/* 选品分析 API：字段名逐字对应 server/app/services/selection（parse / sop / engine）。 */
import { api } from "./client";
import type { InsightChoice } from "./insight";

export type DiscoverMode = "name" | "top" | "filter" | "asin";
export type Verdict = "go" | "caution" | "no" | "insufficient";
export type StepStatus = "pending" | "running" | "ok" | "partial" | "nodata" | "error" | "skipped";
export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export interface Profile {
  price: number | null;
  price_min: number | null;
  price_max: number | null;
  target_margin: number;
  purchase_cny: number | null;
  freight: number | null;
  freight_ratio: number;
  referral_rate: number;
  ad_share: number;
  stock_months: number;
  voc_top: number;
  patents: boolean;
  /** 勾上的附加项（数据源登记的、要额外花钱的那些；老后端没有） */
  options?: string[];
  red_amazon_share: number;
  red_top3_share: number;
  red_min_margin: number;
  red_return_rate: number;
}

export interface Preset {
  key: string;
  label: string;
  desc: string;
  filters: Record<string, number>;
}

export interface SelectionConfig {
  primary: string | null;
  primary_label: string;
  /** option = 解锁这项能力的附加项（本来没有、勾上才有） */
  capabilities: { key: string; label: string; ok: boolean; option?: string | null }[];
  cross_sources: { id: string; label: string }[];
  /** 「数据源」选择器：每家都列出来，跑不了完整选品的灰掉并写明缺什么（老后端没有这个字段） */
  /** 第一项是「全部已接的」（id "all"，带 cross = 能核对的家数、primary_label = 选它时谁出报告） */
  sources?: (InsightChoice & { cross?: number; primary_label?: string })[];
  credit_left: number | null;
  /** 额度单位：Sorftime 点 / Helium 10 次 / 西柚 积分（老后端没有 = 点） */
  unit?: string;
  /** 机会池「月销」那一列的口径（各家不同） */
  units_label?: string;
  /** 这家和 Sorftime 口径不同 / 没有的项，每条一句 */
  notes?: string[];
  /** 这家要额外花钱、默认不取的数据（例：西柚「类目洞察」），界面照登记画勾选框 */
  options?: SourceOption[];
  profile: Profile;
  estimate: number;
  cost: { base: number; voc_each: number; patents: number; discover_page: number };
  currencies: Record<string, string>;
  presets: Preset[];
  filter_fields: { key: string; label: string }[];
  sites: string[];
  running: number;
}

export interface SourceOption { key: string; label: string; desc: string; cost: number }

/** 整个类目的洞察（附加项解锁）：服务端 category_insight.view 排好的行，界面只管画 */
export interface CategoryInsight {
  month: string;
  rows: { group: string; label: string; value: string; note: string }[];
  ratings: { lo: number | null; hi: number | null; count_share: number | null; sales_share: number | null }[];
}

export interface Candidate {
  node_id: string;
  name: string;
  top100_units?: number | null;
  top100_revenue?: number | null;
  avg_price?: number | null;
  avg_rating?: number | null;
  avg_reviews?: number | null;
  peak_season?: string;
  top3_product_share?: number | null;
  top3_brand_share?: number | null;
  top3_seller_share?: number | null;
  new3m_share?: number | null;
  china_share?: number | null;
  amazon_share?: number | null;
  score?: number | null;
  parts?: Record<string, number | null>;
  flags?: string[];
  notes?: string[];
}

export interface DiscoverResp {
  items: Candidate[];
  warnings: string[];
  spent: number;
  source: string;
  unit?: string;
  units_label?: string;
  keyword: string;
}

export interface JobStep {
  key: string;
  title: string;
  status: StepStatus;
  note: string;
}

export interface JobMeta {
  id: string;
  status: JobStatus;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  source: string;
  source_label: string;
  title: string;
  input: { node_id: string; name: string; keyword: string; site: string; currency: string; profile: Profile; candidate: Candidate | null };
  steps: JobStep[];
  spent: number;
  estimate: number;
  unit?: string;
  verdict: Verdict | null;
  total: number | null;
}

export interface ScorePart { label: string; value: string; score: number | null; rule: string }
export interface ScoreDim { key: string; label: string; weight: number; score: number | null; parts: ScorePart[] }
export interface RedLine { key: string; label: string; value: string; threshold: string }

export interface Product {
  rank: number;
  asin: string;
  title: string;
  brand: string;
  image: string;
  price: number | null;
  units: number | null;
  revenue: number | null;
  rating: number | null;
  reviews: number | null;
  online_date: string;
  fba_fee: number | null;
  variations: number | null;
  a_plus: boolean;
  video: boolean;
}

export interface PriceBand {
  lo: number; hi: number; count: number; units: number;
  share: number | null; efficiency: number | null; median_price: number | null; median_fba: number | null;
}

export interface Keyword {
  keyword: string; keyword_cn: string; kind: string; search_volume: number | null; cpc: number | null;
  click_conversion: number | null; acos: number | null; words: number;
}

export interface VocRow {
  topic: string; mention: number; positive: number; negative: number; products: number; sample: string; neg_rate: number | null;
}

export interface ProfitLine { key: string; label: string; value: number | null; basis: string; note: string }
export interface Scenario { key: string; label: string; units: number | null; revenue: number | null; monthly_profit: number | null; note: string }

export interface CrossRow {
  key: string; label: string; kind: string; values: Record<string, number | null>;
  level: "agree" | "differ" | "diverge" | "single" | "none"; gap: number | null;
}

export interface SelectionResult {
  source?: string;
  version: number;
  input: JobMeta["input"];
  source_label: string;
  generated_at: string | null;
  spent: number;
  unit?: string;
  source_notes?: string[];
  market: {
    top100_units: number | null; top100_revenue: number | null; avg_price: number | null; return_rate: number | null;
    product_total: number | null; category_yoy: number | null;
    new6m: { share: number | null; avg_units: number | null; products: number | null };
    new3m: { share: number | null; avg_units: number | null; products: number | null };
    trend: { month: string; units: number }[];
  };
  competition: {
    top3_product_share: number | null; top3_brand_share: number | null; top3_seller_share: number | null;
    amazon_share: number | null; china_share: number | null; avg_reviews: number | null; low_review_share: number | null;
    brands: { name: string; share: number | null; units: number | null; products: number | null }[];
    price_bands: PriceBand[]; main_band: PriceBand | null; a_plus_share: number | null; video_share: number | null;
  };
  competitors: Product[];
  /** 勾了「类目洞察」之类的附加项才有；老报告没有这个字段 */
  category_insight?: CategoryInsight | null;
  keywords: {
    main: string;
    detail: { search_volume?: number | null; cpc?: number | null; click_conversion?: number | null; keyword_cn?: string };
    trend: { month: string; volume: number }[];
    keyword_yoy: number | null;
    season: { ratio: number | null; peaks: number[]; strong: boolean; reason?: string };
    flow_value: number | null;
    long_tail_share: number | null;
    category_keywords: Keyword[];
  };
  voc: { pains: VocRow[]; drivers: VocRow[]; products_covered: number; asked?: number };
  sourcing: { term: string; items: { title: string; price_cny: number; sales_30d: number | null; moq: number | null; url: string }[];
              median_cny: number | null; fx: { rate: number | null; currency: string; updated: string; stale: boolean } };
  profit: {
    ok: boolean; missing: string[]; price: number | null; lines: ProfitLine[]; unit_profit: number | null; margin: number | null;
    landed_cost: number | null; scenarios: Scenario[]; first_batch_capital: number | null; payback_months: number | null; stock_months: number;
  };
  risk: { patents: { title: string; publication_no: string; applicant: string; publication_date: string }[];
          patents_checked: boolean; recent_patents: number | null };
  cross: { sources: { id: string; label: string; error: string | null }[]; rows: CrossRow[];
           counts: { agree: number; differ: number; diverge: number }; compared: number } | null;
  score: { dims: ScoreDim[]; total: number | null; red_lines: RedLine[]; verdict: Verdict; verdict_text: string };
  ai: { text: string; provider: string | null; error: string | null };
  warnings: string[];
}

export interface JobFull extends JobMeta {
  result: SelectionResult | null;
  report_md: string;
}

/** source = 页面选的数据源（换了要重取：额度、单位、扣费规则、能做哪几步都跟着这家） */
export async function selectionConfig(source?: string): Promise<SelectionConfig> {
  const { data } = await api.get("/selection/config", { timeout: 30000, params: source ? { source } : undefined });
  return data;
}

export async function selectionDiscover(req: {
  mode: DiscoverMode; query: string; site: string; filters?: Record<string, number>; pages?: number; profile?: Partial<Profile>;
  /** 主数据源；"" / 不传 = 后端默认那家 */
  source?: string;
}): Promise<DiscoverResp> {
  const { data } = await api.post("/selection/discover", req, { timeout: 120000 });
  return data;
}

export async function selectionStart(req: {
  node_id: string; name: string; keyword: string; site: string; profile: Partial<Profile>; candidate: Candidate | null;
  /** 写解读的智能体；"" = 跟随全局 */
  agent?: string;
  /** 主数据源：和出这一池机会时用的同一家 */
  source?: string;
}): Promise<JobMeta> {
  const { data } = await api.post("/selection/jobs", req);
  return data;
}

export async function selectionJobs(): Promise<JobMeta[]> {
  const { data } = await api.get("/selection/jobs");
  return Array.isArray(data) ? data : [];
}

export async function selectionJob(id: string): Promise<JobFull> {
  const { data } = await api.get(`/selection/jobs/${encodeURIComponent(id)}`);
  return data;
}

export async function selectionCancel(id: string): Promise<void> {
  await api.post(`/selection/jobs/${encodeURIComponent(id)}/cancel`);
}

export async function selectionDelete(id: string): Promise<void> {
  await api.delete(`/selection/jobs/${encodeURIComponent(id)}`);
}

export function selectionDownloadUrl(id: string, fmt: "html" | "md" | "xlsx" | "json"): string {
  return `/api/selection/jobs/${encodeURIComponent(id)}/download?fmt=${fmt}`;
}
