// 2026-11 整改新增：我的店铺·利润/库存、ASIN 详情、收件箱。
// 字段与 server/app/services/{store_insights_service,inbox_service}.py、routers/asin.py 一一对应。
import { api } from "./client";

// ── 库存 ─────────────────────────────────────────────────────────────────────

export type InventoryStatus = "unknown" | "reserved" | "inbound" | "transfer" | "dormant" | "unsellable" | "out" | "low" | "excess" | "ok";

export interface InventoryRow {
  detail?:import("./dataSources").StoreRow;
  sid: number;
  store: string;
  currency: string;
  msku: string;
  asin: string;
  name: string;
  image: string;
  fulfillable: number | null;
  inbound: number | null;
  reserved: number | null;
  unsellable: number | null;
  days_of_supply: number | null;
  daily_sales: number | null;
  cover_days: number | null;
  restock: number | null;
  excess: number;
  age_181_365: number | null;
  age_365_plus: number | null;
  storage_next_month: number | null;
  health: string;
  recommended_action: string;
  sell_through: number | null;
  status: InventoryStatus;
  pending_transfer?:number;
  dormant: boolean;
}

export interface StoreSummaryRow {
  sid: number;
  store: string;
  currency?: string;
  synced_at?: string;
  error?: string;
  [k: string]: unknown;
}

export interface InventoryResult {
  quality?: string;
  note?: string;
  rows: InventoryRow[];
  stores: StoreSummaryRow[];
  summary: { skus: number; out: number; low: number; excess: number; restock_skus: number; dormant: number };
  params: { target_days: number; warn_days: number };
  synced_at: string;
  /** 数据过期、读取失败或不完整时返回具体原因。 */
  stale: string;
}

export async function fetchInventory(opts: { targetDays?: number; warnDays?: number; force?: boolean } = {}) {
  const { data } = await api.get<InventoryResult>("/store/inventory", {
    params: { target_days: opts.targetDays ?? 60, warn_days: opts.warnDays ?? 21, force: opts.force ? 1 : 0 },
    timeout: 180000,
  });
  return data;
}

// ── 利润 ─────────────────────────────────────────────────────────────────────

export interface ProfitRow {
  sid: number;
  store: string;
  currency: string;
  asin: string;
  sales: number | null;
  ads_cost: number | null;
  profit: number | null;
  margin: number | null;
  tacos: number | null;
}

export interface ProfitResult {
  quality?: string;
  note?: string;
  incomplete?: number;
  provisional?:boolean;
  without_asin?: number;
  rows: ProfitRow[];
  stores: (StoreSummaryRow & {
    without_asin?: number; asins?: number; sales?: number | null; ads_cost?: number | null; profit?: number | null;
    margin?: number | null; tacos?: number | null; losing?: number;
  })[];
  summary: { asins: number; losing: number; stores: number };
  window: string;
  days: number;
  stale: string;
}

export async function fetchProfit(opts: { days?: number; force?: boolean } = {}) {
  const { data } = await api.get<ProfitResult>("/store/profit", {
    params: { days: opts.days ?? 7, force: opts.force ? 1 : 0 },
    timeout: 180000,
  });
  return data;
}

// ── ASIN 详情 ────────────────────────────────────────────────────────────────

export interface AsinHistoryPoint {
  ts: number;
  marketplace: string;
  data_source: string;
  price: number | null;
  bsr: number | null;
  est_sales: number | null;
  rating: number | null;
  review_count: number | null;
}

export interface AsinDetail {
  asin: string;
  marketplace: string;
  monitor: {
    watch: { id: string; asin: string; marketplace: string; data_source: string; kind: "own" | "competitor"; label: string; ts: number }[];
    history: AsinHistoryPoint[];
    latest: { ts?: number; marketplace?: string; data_source?: string; metrics?: Record<string, any> };
    changes: { ts: number; metric: string; from: number; to: number }[];
  };
  listing: { id: string; asin: string; marketplace: string; status: string; title: string | null; created_at: number; updated_at: number }[];
  analyses: { id: string; tool: string; title: string; query: string; country: string; ts: number }[];
  audits: { job_id: string; asin: string; marketplace: string; status: string; created_at: string; finished_at: string | null; mode: string }[];
  /** 只有管理员有。 */
  store?: { inventory: InventoryRow[]; profit: ProfitRow[]; inventory_synced_at: string; profit_synced_at: string };
  errors: Record<string, string>;
}

export async function fetchAsinDetail(asin: string, marketplace = "", web = false) {
  const { data } = await api.get<AsinDetail>(`/asin/${encodeURIComponent(asin)}`, {
    params: { marketplace: marketplace || undefined, store_source: web ? "web" : "api" },
  });
  return data;
}

// ── 收件箱 ───────────────────────────────────────────────────────────────────

export type InboxKind = "desk_confirm" | "approval" | "ticket" | "connection" | "alert" | "schedule" | "mail" | "quota" | "bot";

export interface InboxItem {
  id: string;
  kind: InboxKind;
  level: "crit" | "warn" | "info";
  title: string;
  body: string;
  ts: number;
  link: string;
  /** 必须处理的事（审批 / 工单 / 连接失败）：处理掉才会消失，标已读不算。 */
  sticky?: boolean;
  /** 服务端生成，标识本人、当前提醒及本次事件，与审批编号分开。 */
  reminder_key?: string;
  read: boolean;
}

export interface InboxResult {
  items: InboxItem[];
  ignored?: InboxItem[];
  unread: number;
  errors: Record<string, string>;
}

export async function fetchInbox() {
  const { data } = await api.get<InboxResult>("/inbox");
  return data;
}

export async function markInboxRead(ids: string[]) {
  const { data } = await api.post<{ ok: boolean; added: number }>("/inbox/read", { ids });
  return data;
}

export async function setInboxReminders(keys: string[], ignored: boolean) {
  const { data } = await api.post<{ ok: boolean; ignored: boolean }>("/inbox/read", { reminders: { keys, ignored } });
  if (!data.ok || data.ignored !== ignored) throw new Error("个人提醒未保存，请刷新后重试");
}

export async function markInboxAllRead() {
  const { data } = await api.post<{ ok: boolean; added: number }>("/inbox/read-all", {});
  return data;
}

/** 收件箱有变化（读了 / 处理了）时广播，侧栏徽标据此立刻刷新，而不是等下一轮轮询。 */
export const INBOX_CHANGED_EVENT = "ivyea-ops:inbox-changed";
