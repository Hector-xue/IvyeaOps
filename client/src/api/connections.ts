import { api } from "./client";

/** 连接中心的一张卡。后端 services/connections.py 是唯一来源。 */
export type ConnState = "ok" | "error" | "off" | "unchecked";

export interface ConnItem {
  id: string;
  name: string;
  /** 没配的时候卡片上那一句：这张卡能带来什么。 */
  pitch: string;
  state: ConnState;
  summary: string;
  detail: string;
  /** auth / network / permission / quota / ratelimit / other */
  kind: string;
  kind_label: string;
  /** 出错时的下一步，人话。 */
  next: string;
  /** 秒级时间戳；0 = 没检查过。 */
  checked_at: number;
  /** 市场数据：每一家的结果。 */
  sources?: { key: string; label: string; ok: boolean; detail: string; kind?: string; kind_label?: string }[];
  /** 市场数据：数据源健康查出的「接口变了」还有几处没解决。 */
  health_problems?: number;
  /** 亚马逊：深查的逐步结果。 */
  steps?: { step: string; ok: boolean; detail?: string; hint?: string }[];
}

export interface ConnList {
  items: ConnItem[];
  /** 后台正在浅查的卡；前端过几秒再拉一次。 */
  checking: string[];
}

export async function getConnections(): Promise<ConnList> {
  const { data } = await api.get<ConnList>("/connections");
  return data;
}

/** 真去探测一次。deep=true：模型真回一句话、领星真读店铺列表、亚马逊真打接口。 */
export async function checkConnection(id: string, deep = true): Promise<ConnItem> {
  const { data } = await api.post<ConnItem>(`/connections/${encodeURIComponent(id)}/check`, null, {
    params: { deep }, timeout: 120000,
  });
  return data;
}

/** 数据源健康（services/source_health.py）：接口契约每天比一次，金丝雀每周一次（可关），运行时解析为空随时记。 */
export interface HealthProblem {
  key: string; tool: string; what: string; where: string;
  kind: "contract" | "canary" | "drift"; ts: number | null;
}
export interface SourceHealth {
  source: string; label: string; configured: boolean; problems: HealthProblem[];
  contract: { checked_at: number | null; error: string | null; tools: number | null };
  canary: { checked_at: number | null; error: string | null; checks: number | null; cost: number | null };
  canary_enabled: boolean;
}

export async function getSourceHealth(): Promise<SourceHealth> {
  const { data } = await api.get<SourceHealth>("/connections/source-health");
  return data;
}

/** 立刻比一次接口清单（不花点）；canary=true 再跑一次金丝雀（约 30 点）。 */
export async function checkSourceHealth(canary = false): Promise<SourceHealth> {
  const { data } = await api.post<SourceHealth>("/connections/source-health/check", null, {
    params: { canary }, timeout: 180000,
  });
  return data;
}
