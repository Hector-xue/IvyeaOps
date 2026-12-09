import { api } from "./client";

/** 全局智能体（系统配置 → 智能体）。后端：routers/global_agent.py。 */

export type AgentId = "ivyea" | "claude" | "codex" | "antigravity" | "hermes";

export interface AgentCaps {
  text: boolean; vision: boolean; tools: boolean; sessions: boolean; permissions: boolean;
  questions: boolean; rewind: boolean; inject: boolean; native_skills: boolean;
}

export interface AgentRow {
  id: AgentId;
  label: string;
  installed: boolean;
  path: string;
  version: string;
  /** null = 判断不了 */
  logged_in: boolean | null;
  account: string;
  model: string;
  ready: boolean;
  problem: string;
  fix: string;
  capabilities: AgentCaps;
  selected: boolean;
  model_override: string;
  /** null = 要跑它的命令行才知道，单独查 */
  shared_layer: boolean | null;
}

export interface VisionRoute {
  kind: "agent" | "ivyea" | "slot" | "none";
  tier: number;
  label: string;
  by: string;
}

export interface GlobalAgentOverview {
  current: AgentId;
  items: AgentRow[];
  vision: VisionRoute;
}

export interface SharedState { connected: boolean; builtin?: boolean; error?: string }

export interface ProbePart { ok: boolean; reply?: string; error?: string; kind?: string; seconds?: number; skipped?: boolean }
export interface ProbeResult { agent: AgentId; label: string; text: ProbePart; vision?: ProbePart }

export async function getGlobalAgent(fresh = false): Promise<GlobalAgentOverview> {
  return (await api.get("/global-agent", { params: fresh ? { fresh: true } : {} })).data;
}

export async function selectGlobalAgent(agent: AgentId): Promise<{
  selected: AgentId; shared_layer: SharedState | null; overview: GlobalAgentOverview;
}> {
  return (await api.post("/global-agent/select", { agent })).data;
}

export async function getSharedState(agent: AgentId): Promise<SharedState> {
  return (await api.get(`/global-agent/${agent}/shared`)).data;
}

export async function connectShared(agent: AgentId): Promise<SharedState> {
  return (await api.post(`/global-agent/${agent}/connect`)).data;
}

export async function disconnectShared(agent: AgentId): Promise<SharedState> {
  return (await api.post(`/global-agent/${agent}/disconnect`)).data;
}

export async function setAgentModel(agent: AgentId, model: string): Promise<void> {
  await api.post(`/global-agent/${agent}/model`, { model });
}

export async function probeAgent(agent: AgentId, vision: boolean): Promise<ProbeResult> {
  // 外部智能体一次冷启动 + 回答可能要半分钟以上
  return (await api.post(`/global-agent/${agent}/probe`, { vision }, { timeout: 400_000 })).data;
}

/** 执行器 / provider 名 → 显示名（报告历史里存的是 id）。 */
const LABELS: Record<string, string> = {
  ivyea: "IvyeaAgent", "ivyea-agent": "IvyeaAgent", claude: "Claude Code", codex: "Codex",
  antigravity: "Antigravity", hermes: "Hermes", global: "全局智能体",
};

export function agentLabel(id: string | undefined | null): string {
  if (!id) return "";
  return LABELS[id] || id;
}
