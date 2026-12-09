// ivyea-agent 的配置面：运行状态、模型 / provider、订阅登录、MCP、技能与工具清单。
import { api } from "./client";

export type IvyeaAgentStatus = {
  ok: boolean;
  available: boolean;
  base_url: string;
  token_configured: boolean;
  health?: any;
  error?: string;
};

export type AgentModelCatalog = {
  ok: boolean;
  provider_id?: string;
  label?: string;
  models: string[];
  default_model?: string;
  /** live = 刚从端点拉的；cache = 24h 内的缓存；builtin = 内置兜底清单。 */
  source?: string;
  error?: string;
};

/** 这家 provider 的密钥配好了吗。oauth 那几档的字符串形态不止一种，统一在这里判。 */
export function providerKeyReady(keyStatus: string): boolean {
  const s = String(keyStatus || "");
  if (!s || s.startsWith("missing:")) return false;
  // authenticated / authenticated+refresh 是**订阅登录成功**后的取值（Codex、
  // Claude 订阅、Gemini CLI、Qwen…）。漏掉它们的后果很别扭：系统配置里明明
  // 显示"已登录"，任务台的模型选择器却把它归到「未配置密钥 · 去登录」，
  // 点进去又发现已经登录了。
  // 注意原先连 expired+refresh（**已过期**、靠 refresh token 自动续）都算就绪，
  // 唯独刚登录成功的不算 —— 纯属遗漏。
  return s === "configured" || s.startsWith("configured:")
    || s === "authenticated" || s === "authenticated+refresh"
    || s === "none" || s === "aws_sdk" || s === "valid" || s === "expired+refresh";
}

// ── 订阅制 provider 的登录（agent ≥ v1.15.5，仅管理员）──────────────────────
// Claude 订阅 / Codex / Gemini / Qwen / Copilot 不是填 key 而是走 OAuth。
// 凭据全程留在 agent 那边：这些接口来回传的只有授权链接、user_code 和用户粘回来
// 的那段东西，**没有任何 token**。

export type AuthProviderRow = {
  id: string;
  label: string;
  /** device = 显示代码去输；paste = 粘回调内容；token = 直接填一个 token。 */
  kind: "device" | "paste" | "token";
  auth_type?: string;
  /** not-authenticated / authenticated[+refresh] / expired[+refresh] / configured:ENV */
  status: string;
  ready: boolean;
  expires_at?: number;
  source?: string;
  hint?: string;
  models?: string[];
};

export type AuthStartResp = {
  ok: boolean;
  provider?: string;
  kind?: "device" | "paste" | "token";
  session?: string;
  hint?: string;
  /** paste 流程的授权链接。 */
  url?: string;
  /** device 流程要用户输进去的代码。 */
  user_code?: string;
  verification_uri?: string;
  interval?: number;
  expires_in?: number;
  error?: string;
};

export type AuthPollResp = {
  ok: boolean;
  status?: "pending" | "ok" | "error";
  interval?: number;
  /** 暂时性问题（网关 5xx、网络抖动）。不是失败，但该让人知道在等什么。 */
  note?: string;
  error?: string;
  auth?: { providers: AuthProviderRow[] };
};

export async function ivyeaAuthStatus() {
  const { data } = await api.get<{ ok: boolean; providers: AuthProviderRow[] }>(
    "/ivyea-agent/auth", { timeout: 20000 });
  return data;
}

export async function ivyeaAuthStart(providerId: string) {
  const { data } = await api.post<AuthStartResp>(
    `/ivyea-agent/auth/${encodeURIComponent(providerId)}/start`, {}, { timeout: 60000 });
  return data;
}

export async function ivyeaAuthPoll(providerId: string, session: string) {
  const { data } = await api.post<AuthPollResp>(
    `/ivyea-agent/auth/${encodeURIComponent(providerId)}/poll`, { session }, { timeout: 60000 });
  return data;
}

export async function ivyeaAuthComplete(providerId: string, session: string, value: string) {
  const { data } = await api.post<AuthPollResp>(
    `/ivyea-agent/auth/${encodeURIComponent(providerId)}/complete`, { session, value },
    { timeout: 90000 });
  return data;
}

export async function ivyeaAuthLogout(providerId: string) {
  const { data } = await api.post<AuthPollResp>(
    `/ivyea-agent/auth/${encodeURIComponent(providerId)}/logout`, {}, { timeout: 30000 });
  return data;
}

/** 登录状态的中文说法。agent 那边的取值不止一种形态，统一在这里翻。 */
export function authStatusLabel(status: string): { text: string; tone: "ok" | "warn" | "off" } {
  const s = String(status || "");
  if (s.startsWith("configured:")) return { text: `已配置（来自 ${s.slice(11)}）`, tone: "ok" };
  if (s === "authenticated" || s === "authenticated+refresh") return { text: "已登录", tone: "ok" };
  if (s === "expired+refresh") return { text: "已过期（会自动续）", tone: "warn" };
  if (s === "expired") return { text: "已过期，需重新登录", tone: "warn" };
  return { text: "未登录", tone: "off" };
}

/** 内置 provider 的实时模型清单（agent 侧带 24h 缓存）。 */
export async function ivyeaProviderModels(providerId: string, refresh = false) {
  const { data } = await api.get<{ ok: boolean; catalog: AgentModelCatalog }>(
    `/ivyea-agent/model/providers/${encodeURIComponent(providerId)}/models`,
    { params: refresh ? { refresh: 1 } : undefined, timeout: 20000 });
  return data;
}

export async function ivyeaAgentStatus() {
  const { data } = await api.get<IvyeaAgentStatus>("/ivyea-agent/status");
  return data;
}

/**
 * 板块能力（ops-bridge 工具）目录。每条自带中文 title / module / destructive /
 * long_running —— 任务台的步骤芯片文案和「需要确认」判定都直接吃这份元数据，
 * 不再另建映射表。
 */
export type OpsToolInfo = {
  name: string;
  module: string;
  title: string;
  description: string;
  parameters?: any;
  destructive?: boolean;
  long_running?: boolean;
};

export async function ivyeaOpsTools(params?: { module?: string; query?: string }) {
  const { data } = await api.get<{ ok: boolean; tools: OpsToolInfo[]; modules: string[] }>(
    "/ivyea-agent/ops-tools",
    { params },
  );
  return data;
}

/**
 * 主脑 provider。
 * ⚠️ `models` 是**字符串数组**（["gpt-4.1", "gpt-4o", …]），不是对象数组 ——
 * 按对象取 m.id/m.name 会全取到 undefined，模型列表会静默变空。
 */
export type IvyeaProvider = {
  id: string;
  label?: string;
  models?: string[];
  default_model?: string;
  key_status?: string;
  model_count?: number;
  [k: string]: any;
};

/** 兼容字符串/对象两种形状，取出模型 id。 */
export function providerModelId(m: unknown): string {
  if (typeof m === "string") return m;
  if (m && typeof m === "object") {
    const o = m as Record<string, any>;
    return String(o.id || o.name || o.model || "");
  }
  return "";
}

export async function ivyeaModelProviders() {
  const { data } = await api.get<{ ok: boolean; providers?: IvyeaProvider[]; active?: any }>(
    "/ivyea-agent/model/providers",
  );
  return data;
}

/** agent 侧技能库（内置 + ~/.ivyea/skills）。 */
export type IvyeaSkillInfo = {
  id: string;
  title: string;
  domain?: string;
  version?: string;
  description?: string;
  triggers?: string[];
  score?: number;
};

export async function ivyeaSkills(query = "") {
  const path = query.trim()
    ? `/ivyea-agent/skills/search?q=${encodeURIComponent(query.trim())}`
    : "/ivyea-agent/skills";
  const { data } = await api.get<{ ok: boolean; skills: IvyeaSkillInfo[] }>(path);
  return data;
}

/**
 * 把图片读成文字（ops 侧视觉旁路）。
 * agent serve 在主脑没有视觉时会直接抛错，而本机主脑就没有视觉 —— 所以图片不能直接
 * 丢给 agent，得先在 ops 这边用配好的视觉链读成文字，再作为文本带进那一轮。
 */
export async function visionDescribe(images: string[], prompt = "") {
  const { data } = await api.post<{ ok: boolean; provider: string; text: string }>(
    "/ivyea-agent/vision/describe", { images, prompt }, { timeout: 180000 });
  return data;
}

/** agent 的 MCP 注册表（~/.ivyea/mcp.json）—— 决定 Agent 能连哪些数据源。 */
export type AgentMcpServer = {
  name: string;
  transport: string;
  trusted: boolean;
  /** true = 由「系统配置 → 数据源」的密钥自动同步，删了下次保存设置又会回来。 */
  managed: boolean;
  has_data_source: boolean;
  spec: Record<string, any>;
};

export async function ivyeaMcpServers() {
  const { data } = await api.get<{
    ok: boolean;
    servers: AgentMcpServer[];
    claude_servers: { name: string; transport: string; spec: Record<string, any> }[];
    managed: string[];
  }>("/ivyea-agent/mcp/servers");
  return data;
}

export async function ivyeaMcpUpsert(payload: {
  name: string;
  transport: "http" | "sse" | "stdio";
  url?: string;
  command?: string;
  args?: string[];
  headers?: Record<string, string>;
  env?: Record<string, string>;
  trusted?: boolean;
}) {
  const { data } = await api.post<{ ok: boolean; name: string }>("/ivyea-agent/mcp/servers", payload);
  return data;
}

export async function ivyeaMcpDelete(name: string) {
  const { data } = await api.delete<{ ok: boolean; removed: string }>(
    `/ivyea-agent/mcp/servers/${encodeURIComponent(name)}`,
  );
  return data;
}

export async function ivyeaServiceStart() {
  const { data } = await api.post<{ ok: boolean }>("/ivyea-agent/service/start", {}, { timeout: 25000 });
  return data;
}
