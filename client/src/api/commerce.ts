import { api } from "./client";
import type { DeskNode } from "./desk";
import type { AmazonMarketplace } from "./settings";

export interface RouteChoice { channel: string; label: string; skipped: {channel: string; reason: string}[] }
export interface PublishOptions {
  site: string; currency: string; fields: Record<string,string>;
  defaults: Partial<PublishDraft>; titles: string[]; bullets_b: string[];
  markets: (AmazonMarketplace & {reason: string})[]; nodes: DeskNode[];
  images: {index: number; url: string; role: string; ready: boolean}[]; origin_ready: boolean;
  history: PublishOrder[];
}
export interface PublishDraft {
  sid: string; node_id: string; app: "seller_central" | "lingxing"; shop: string;
  intent: "create" | "edit"; change: string[]; sku: string; product_type: string;
  name: string; bullets: string[]; description: string; keywords: string; brand: string;
  gtin_type: string; gtin: string; price: string | null; stock: number | null; images: number[];
  extra: Record<string, unknown[]>; reviewed: boolean;
}
export interface ProductFields {
  types?: {name: string; label: string}[];
  fields?: {key: string; label: string; options: string[]; required: boolean; parts: string[]; kind: string}[];
  required?: string[]; version?: string; conditional?: boolean;
}
export interface CommercePayload {
  title: string; confirm_text: string; route: RouteChoice; blockers: string[];
  target: Record<string, string>; site: string; node_id?: string;
}
interface Issue {severity: string; message: string; code: string}
export interface CommerceOrder<P extends CommercePayload> {
  id: string; status: string; actor: string; created: number; expires: number; payload: P;
  receipt: {
    manual_visibility?: {sid:string; asin:string};
    submission_id?: string; task_id?: string; error?: string; issues?: Issue[]; live_issues?: Issue[];
    summary?: {asin?: string; status?: string[]}; unverified_fields?: string[]; note?: string;
    receipts?: {resource: string; index: number; id: string}[];
    result?: {summary?: string; missing?: string[]; seen?: string[]; readback?: Record<string,string>};
  };
}
export interface PublishPayload extends CommercePayload {
  params: {sku: string; product_type: string; attributes: Record<string, unknown[]>};
  draft: PublishDraft; validation: {before?: Record<string, unknown>; issues?: Issue[]; status?: string};
}
export type PublishOrder = CommerceOrder<PublishPayload>;

const publishUrl = (id: string) => "/listing/projects/" + encodeURIComponent(id) + "/publish";
export const publishOptions = async (id: string, order_id?: string): Promise<PublishOptions> =>
  (await api.get(publishUrl(id),{params:{order_id}})).data;
export const productFields = async (id: string, params: {sid: string; name: string; product_type: string}): Promise<ProductFields> =>
  (await api.get(publishUrl(id) + "/fields", { params, timeout: 200000 })).data;
export const previewPublication = async (id: string, draft: PublishDraft): Promise<PublishOrder> =>
  (await api.post(publishUrl(id) + "/preview", draft, { timeout: 390000 })).data;
export const publicationAction = async (id: string, oid: string, action: "submit" | "check" | "reconcile" | "restore-preview",
  confirmation = "", note = ""): Promise<PublishOrder> =>
  (await api.post(publishUrl(id) + "/" + encodeURIComponent(oid) + "/" + action, { confirmation, note }, { timeout: 200000 })).data;

export interface LaunchDraft {
  sid: string; site: string; shop: string; node_id: string; sku: string; brand: string;
  price: string; daily: string; target_acos_pct: string; conversion_pct: string; keywords: string[];
  project?: string; listing_order?: string;
}
export interface LaunchCampaign {
  name: string; sku: string; bid: number; budget: number; match: "AUTO" | "PHRASE" | "EXACT";
  allocation: number; keywords: string[]; state: "PAUSED";
}
export type LaunchOrder = CommerceOrder<CommercePayload & {draft: LaunchDraft; params: LaunchCampaign}>;
export interface LaunchPreview {
  currency: string; daily: number; raw_bid: number; bid: number; campaigns: LaunchCampaign[]; orders: LaunchOrder[];
}
export interface AdOptions {
  markets: PublishOptions["markets"]; sites: string[]; scope: string[]; active: boolean; nodes: DeskNode[];
  history: LaunchOrder[];
}
export interface RuleSettings { active: boolean; permitted: boolean; locks: string[] }
export interface RuleBoard {
  settings: RuleSettings & { since: string; synced: number; promo: boolean; error: string };
  quota: { pct: number; cap: number; used: number; daily_average: number | null; currency: string };
  days: number; global_auto: boolean; fresh: boolean; run_id?: string; count?: number;
  rules: { rule: string; label: string; locked: boolean; samples: number; wins: number; rate: number | null;
    tier: "auto" | "recommend"; reasons: string[]; required_samples: number; required_rate: number }[];
}
export interface AdWeekly {
  from: string; to: string;
  rules: { rule: string; label: string; executions: number; mature: number; rate: number | null;
    rolled_back: number; saved: number | null; currency: string | null; orders_delta: number }[];
  changes: { rule: string; ts: number; reason: string; tier: string }[];
}
const launchUrl = "/lingxing/ads/start";
const ruleUrl = (sid: string) => "/lingxing/ads/rules/" + encodeURIComponent(sid);
export const adOptions = async (sid = "", listing_order?: string): Promise<AdOptions> =>
  (await api.get(launchUrl, {params:{sid,listing_order}})).data;
export const adPreview = async (draft: LaunchDraft): Promise<LaunchPreview> =>
  (await api.post(launchUrl + "/preview", draft, {timeout: 60000})).data;
export const adAction = async (sid: string, oid: string, action: "submit" | "reconcile", confirmation: string,
  note = ""): Promise<LaunchOrder> =>
  (await api.post(launchUrl + "/" + encodeURIComponent(oid) + "/" + action, {sid, confirmation, note}, {timeout: 240000})).data;
export const adRules = async (sid: string): Promise<RuleBoard> => (await api.get(ruleUrl(sid))).data;
export const adConfig = async (sid: string, body: RuleSettings & {confirmation: string}): Promise<RuleBoard> =>
  (await api.post(ruleUrl(sid), body)).data;
export const adSync = async (sid: string): Promise<RuleBoard> =>
  (await api.post(ruleUrl(sid) + "/sync", {}, {timeout: 900000})).data;
export const adWeekly = async (sid: string, weeks_ago: number): Promise<AdWeekly> =>
  (await api.get(ruleUrl(sid) + "/weekly", {params:{weeks_ago}})).data;
