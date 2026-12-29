/* 统一报告任务 API（市场调研 / 打法推荐 / 深度分析，Sorftime）。
   字段逐字对应 server/app/services/insight（doc.py 的文档结构、jobs.py 的任务元数据）。 */
import { contextFetch, currentContext } from "./sessionContext";
import { saveBlob } from "../lib/saveBlob";
import { api } from "./client";
import { errText } from "../lib/errText";
import type { JobStatus, StepStatus } from "./selection";

export type Tone = "good" | "warn" | "bad" | "brand" | "info" | "muted";

/** 表格单元格：v 显示文本，n 原始数值（Excel 用），可带色调、链接、副行；bar 0–1 画在数字下的细条，tip 悬停说明。纯字符串等同 {v}。 */
export type Cell = string | number | null | { v: string; n?: number | null; tone?: Tone; strong?: boolean; href?: string; sub?: string; bar?: number; tip?: string };

export interface Stat { label: string; value: string; hint?: string; tone?: Tone }

export type Block =
  | { t: "stats"; items: Stat[]; cols: number }
  | { t: "table"; head: string[]; rows: Cell[][]; num: number[]; nowrap: number[]; title?: string; muted?: string; sheet?: string; empty?: string; hide?: number[] }
  | { t: "bars"; rows: { label: string; value: number; text: string; sub?: string; tone?: Tone; on?: boolean }[]; title?: string; muted?: string; max?: number }
  | { t: "columns"; points: [string, number][]; unit: string; highlight: number[]; line?: boolean; title?: string; muted?: string }
  | { t: "note"; text: string; tone?: Tone }
  | { t: "md"; text: string }
  | { t: "list"; items: string[] }
  | { t: "two"; left: Block[]; right: Block[] };

export interface Section { title: string; n?: string; desc?: string; key?: string; blocks: Block[] }

export interface InsightDoc {
  title: string;
  kicker?: string;
  verdict?: { label: string; tone: Tone } | null;
  verdict_text?: string;
  meta?: string;
  sections: Section[];
}

export interface InsightStep { key: string; title: string; status: StepStatus; note: string }

export interface InsightJobMeta {
  id: string;
  kind: string;
  kind_label: string;
  group: "market" | "playbook" | "deep";
  status: JobStatus;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  title: string;
  params: Record<string, unknown>;
  steps: InsightStep[];
  estimate: number;
  spent: number;
  unit?: string;               // 花费单位（点 / 次额度 / 积分）；2026-12-15 之前的任务没有，按「点」
  verdict: { label: string; tone: Tone } | null;
}

export interface InsightJob extends InsightJobMeta {
  result: { doc: InsightDoc; warnings?: string[]; spent?: number; generated_at?: string } | null;
  report_md: string;
}

export interface InsightKind {
  key: string; label: string; group: string; steps: { key: string; title: string }[];
  /** 这份报告能选的数据源：不能用的也在里面（ready=false + note 写为什么） */
  sources?: InsightChoice[];
}

export async function insightKinds(): Promise<{ configured: boolean; kinds: InsightKind[] }> {
  const { data } = await api.get("/insight/kinds");
  return data;
}

/** 报告表单的选项：主数据源、补充词源、谁来做分析。后端 GET /insight/options。 */
export interface InsightChoice { id: string; label: string; ready: boolean; note: string; current?: boolean; unit?: string;
  /** 能选时下拉里的一行小字（如「全部已接的」写谁出报告、几家核对） */
  sub?: string }
export interface InsightOptions {
  sources: InsightChoice[]; default_source: string;
  /** 「全部已接的」时谁出报告 */
  default_ready?: string;
  /** 「全部已接的」会拿哪几家核对数字 */
  cross_sources?: { id: string; label: string }[];
  extra_sources: InsightChoice[];
  agents: InsightChoice[]; current_agent: string;
}

export async function insightOptions(): Promise<InsightOptions> {
  const { data } = await api.get("/insight/options");
  return data;
}

export async function insightEstimate(kind: string, params: Record<string, unknown>): Promise<number | null> {
  try {
    const { data } = await api.post("/insight/estimate", { kind, params });
    return typeof data?.estimate === "number" ? data.estimate : null;
  } catch {
    return null;
  }
}

export async function insightStart(kind: string, params: Record<string, unknown>): Promise<InsightJobMeta> {
  const { data } = await api.post("/insight/jobs", { kind, params });
  return data;
}

export async function insightJobs(q: { group?: string; kind?: string[] } = {}): Promise<InsightJobMeta[]> {
  const { data } = await api.get("/insight/jobs", {
    params: { ...(q.group ? { group: q.group } : {}), ...(q.kind?.length ? { kind: q.kind.join(",") } : {}) },
  });
  return Array.isArray(data) ? data : [];
}

export async function insightJob(id: string): Promise<InsightJob> {
  const { data } = await api.get(`/insight/jobs/${encodeURIComponent(id)}`);
  return data;
}

export async function insightCancel(id: string): Promise<void> {
  await api.post(`/insight/jobs/${encodeURIComponent(id)}/cancel`);
}

export async function insightDelete(id: string): Promise<void> {
  const { data } = await api.delete(`/insight/jobs/${encodeURIComponent(id)}`);
  if (data?.ok !== true) throw new Error("未确认删除");
}

export type InsightFormat = "html" | "md" | "xlsx" | "json";

export function insightDownloadUrl(id: string, fmt: InsightFormat): string {
  return `/api/insight/jobs/${encodeURIComponent(id)}/download?fmt=${fmt}`;
}

export async function downloadInsight(id: string, fmt: InsightFormat) {
  const response = await contextFetch(insightDownloadUrl(id, fmt));
  if (!response.ok) throw new Error("下载报告失败");
  const blob = await response.blob();
  // 大文件传输期间也可能注销或换号。真正交给浏览器前再核对一次。
  const session = await contextFetch("/api/auth/me", { cache: "no-store" });
  if (!session.ok || session.headers.get("X-Ops-Context") !== currentContext()) {
    throw new Error("请核对登录状态");
  }
  const encoded = response.headers.get("Content-Disposition")?.match(/filename\*=UTF-8''([^;]+)/i);
  saveBlob(blob, encoded ? decodeURIComponent(encoded[1]) : id + "." + fmt);
}

/** 后端 400/403/404 的 detail 拿出来给人看。 */
export function insightError(e: unknown, fallback = "请求失败"): string {
  // 走 errText：422 的 detail 是对象数组，自己读 detail 会漏掉真正的原因（门禁 check-errtext 也卡这条）
  return errText(e, fallback);
}
