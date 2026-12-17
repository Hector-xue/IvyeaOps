/** AI 命令行订阅额度（服务器监控 → AI 额度）。后端 /api/monitor/quota*，见 server/app/services/quota。 */
import { api } from "./client";

export interface QuotaWindow {
  key: string; label: string; used_pct: number; left_pct: number;
  resets_at: number | null; scope: string;
  /** 照现在的用法预估（ADR-0084）：每小时涨几个点、什么时候用完、重置前够不够；样本不够时没有 */
  forecast?: { rate_per_h: number; exhaust_at: number; enough: boolean | null } | null;
}
/** 按量计费那几家的账户余额（金额是数字） */
export interface QuotaBalance { currency: string; total: number; granted: number; topped_up: number }
/** 分时计价表（后端 quota/tariff.py 的形状）：界面按它算「现在是高峰还是空闲、几点切换」 */
export interface QuotaTariff {
  tz_offset_h: number; tz_label: string;
  /** 只有这几天有高峰（周一 = 0） */
  weekdays: number[];
  /** 当天的分钟区间 [开始, 结束) */
  peak: [number, number][];
  peak_label: string; off_label: string; off_note?: string; note?: string;
}
export interface QuotaProvider {
  id: string; label: string;
  /** ok / no_quota（按量计费，没有订阅窗口）/ error / pending（还没读过）/ off（没配这一家，不显示） */
  status: "ok" | "no_quota" | "error" | "pending" | "off";
  balance?: QuotaBalance[];
  /** 余额还能不能调用（厂商说的）；null = 没这一项 */
  balance_ok?: boolean | null;
  tariff?: QuotaTariff | null;
  /** 现在的全局智能体用的就是这一家 */
  in_use?: boolean;
  plan?: string; account?: string; windows: QuotaWindow[]; left_pct: number | null;
  error_kind?: string; error?: string; next_step?: string; raw?: string;
  /** 读到了但要补一句的（比如「免费档另有读不到的短时限流」） */
  note?: string;
  /** 额度接口读不到、真跑时却撞上了的限制（最近一次）：at 撞上的时间，until 预计恢复（没有 = 不知道） */
  hit?: { at: number; what: string; until: number | null } | null;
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
