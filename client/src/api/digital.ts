import { api } from "./client";

export type EmployeeKey = "scout" | "listing" | "ads" | "data";
export interface Employee {
  key: EmployeeKey; id: string; name: string; enabled: boolean; role: string; daily: string; channels: string;
  last?: { day: string; checked: number; summary: string; notes: string[] } | null;
}
export interface SpecReport { id: string; title: string; site: string; query: string; at: string }
export interface Dashboard { scheduled:boolean; employees: Employee[]; reports: SpecReport[] }
export type Phase = "selection" | "spec" | "supply" | "content" | "publish" | "verify" |
  "ads" | "activate" | "day14" | "day30" | "done" | "cancelled";
export interface Definition {
  positioning?: string;
  specs: { name: string; value: number | string; unit?: string; why?: string; evidence?: string[] }[];
  features?: { must?: string[]; differentiate?: string[] };
  risks?: string[]; price?: { target?: number }; inferences?: string[];
}
type Performance = Record<"orders" | "cost" | "sales" | "clicks" | "acos" | "conversion", number | null>;
export interface Recap {
  start: string; end: string; window: number; rows: number; expected_rows: number;
  absent: string[]; incomplete: string[]; partial: boolean;
  metrics: Performance;
  targets: {target_acos_pct:number; conversion_pct:number; currency:string};
  details: {name:string; campaign:string; rows:number; metrics:Performance; incomplete:string[]}[];
}
export interface Campaign { id: string; campaign: string; name: string; status: string; budget: number; channel: string }
export interface Workflow {
  kind: "new_product"; phase: Phase; query: string; site: string; message: string; version: number;
  reference?: string; report_id: string; reused: boolean; definition?: Definition; spent?: number; unit?: string;
  project?: string; choice?: string; images?: number;
  materials?: { own: boolean; copy: boolean; planned: number; rendered: number; reviewed: number; ready: boolean };
  product?: { order: string; sku: string; brand: string; price: string; site: string; sid: string; shop: string;
    asin: string; status: string; verified: "" | "platform" | "manual" };
  campaigns?: Campaign[]; tickets?: Record<string,{id: string; status: string}>;
  tracking?: { active: boolean; permitted: boolean; synced: number; error: string };
  start_day?: string; recaps: Record<string, Recap>;
}
export interface StepAction {
  action: "refresh" | "pause" | "resume" | "cancel" | "spec" | "supply" | "verify" | "campaign" | "propose";
  confirmed?: boolean; confirmation?: string; asin?: string; sid?: string; note?: string; oid?: string;
  choice?: string; mode?: "generate" | "existing"; images?: number; identity?: string;
}
export const dashboard = async () => (await api.get<Dashboard>("/digital")).data;
export const updateEmployees = async (action: "schedule" | "check", enabled?:boolean) =>
  (await api.post<Pick<Dashboard,"employees" | "scheduled">>("/digital/" + action, {enabled})).data;
export const createLaunch = async (body: {request_id: string; report_id?: string; query?: string; site?: string;
  sample?: number; review_top?: number; vision?: boolean; estimate?: number; confirmed?: boolean}) =>
  (await api.post<{id:string}>("/digital/launch", body)).data;
export const advanceLaunch = async (id: string, version: number, action: StepAction) =>
  (await api.post<{id:string; version:number}>("/digital/launch/" + encodeURIComponent(id), {version,...action})).data;
