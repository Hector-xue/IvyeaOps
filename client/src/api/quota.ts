/** AI 命令行订阅额度（服务器监控 → AI 额度）。后端 /api/monitor/quota*，见 server/app/services/quota。 */
import { api } from "./client";

export interface QuotaWindow {
  key: string; label: string; used_pct: number; left_pct: number;
  resets_at: number | null; scope: string;
}
export interface QuotaProvider {
  id: string; label: string;
  /** ok / no_quota（API Key 计费，没有订阅窗口）/ error / pending（还没读过） */
  status: "ok" | "no_quota" | "error" | "pending";
  plan?: string; account?: string; windows: QuotaWindow[]; left_pct: number | null;
  error_kind?: string; error?: string; next_step?: string; raw?: string;
  fetched_at?: number; took_ms?: number;
}
export interface QuotaView {
  providers: QuotaProvider[]; refreshed_at: number; next_at: number; auto: boolean;
  thresholds: number[]; interval_min: [number, number];
  low: { provider: string; key: string; threshold: number }[];
  cooldown?: number;
}

export async function getQuota(): Promise<QuotaView> {
  return (await api.get("/monitor/quota")).data;
}
export async function refreshQuota(): Promise<QuotaView> {
  // 四家命令行并行起，最慢的一家最多 60 秒
  return (await api.post("/monitor/quota/refresh", null, { timeout: 90_000 })).data;
}
export async function saveQuotaSettings(body: { auto?: boolean; alert_pct?: number[] }): Promise<QuotaView> {
  return (await api.post("/monitor/quota/settings", body)).data;
}
