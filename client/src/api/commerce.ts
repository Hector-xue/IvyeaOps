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
export const publishOptions = async (id: string): Promise<PublishOptions> => (await api.get(publishUrl(id))).data;
export const productFields = async (id: string, params: {sid: string; name: string; product_type: string}): Promise<ProductFields> =>
  (await api.get(publishUrl(id) + "/fields", { params, timeout: 200000 })).data;
export const previewPublication = async (id: string, draft: PublishDraft): Promise<PublishOrder> =>
  (await api.post(publishUrl(id) + "/preview", draft, { timeout: 390000 })).data;
export const publicationAction = async (id: string, oid: string, action: "submit" | "check" | "reconcile" | "restore-preview",
  confirmation = "", note = ""): Promise<PublishOrder> =>
  (await api.post(publishUrl(id) + "/" + encodeURIComponent(oid) + "/" + action, { confirmation, note }, { timeout: 200000 })).data;
