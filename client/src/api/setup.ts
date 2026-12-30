import { api } from "./client";

export interface SetupChecks {
  password_set: boolean;
  any_agent_found: boolean;
  agents: Record<string, boolean>;
  image_set: boolean;
  image_source?: "agent" | "api";
  image_api_set?: boolean;
}

export interface SetupStatusResp {
  needs_setup: boolean;
  setup_done: boolean;
  checks: SetupChecks;
}

export async function getSetupStatus(): Promise<SetupStatusResp> {
  const { data } = await api.get<SetupStatusResp>("/setup/status");
  return data;
}

export async function completeSetup(): Promise<void> {
  await api.post("/setup/complete", {});
}

// Returns the EventSource URL for streaming agent install logs.
export function installAgentStreamUrl(agent: string): string {
  return `/api/setup/install-stream?agent=${encodeURIComponent(agent)}`;
}

// ── 应用自更新 ────────────────────────────────────────────────────────────

export type UpdateInfo = {
  current: string;
  latest: string;
  update_available: boolean;
  release_url: string;
  platform_update_supported: boolean;
  detail: string;
};

export type UpdateProgress = {
  phase: string;
  percent: number;
  downloaded: number;
  total: number;
  error: string;
  target: string;
};

export async function getUpdateInfo(timeout = 8000): Promise<UpdateInfo> {
  const { data } = await api.get<UpdateInfo>("/setup/update-info", { timeout, headers: { "Cache-Control": "no-cache" } });
  return data;
}

/** 开始下载新版；返回下载目标（版本号 / 文件名）。 */
export async function startUpdateDownload(target: string): Promise<{ target?: string }> {
  const { data } = await api.post<{ target?: string }>("/setup/update/download", null, { params: { target } });
  return data;
}

export async function getUpdateProgress(): Promise<UpdateProgress> {
  const { data } = await api.get<UpdateProgress>("/setup/update/progress");
  return data;
}

/** 安装并重启。成功时后端多半会被更新器杀掉，请求以网络错误结束 —— 调用方要分辨。 */
export async function installUpdate(target: string): Promise<void> {
  await api.post("/setup/update/install", null, { params: { target } });
}

// ── 使用手册 ──────────────────────────────────────────────────────────────

export type HelpDocMeta = { name: string; title: string };

export async function listHelpDocs(): Promise<HelpDocMeta[]> {
  const { data } = await api.get("/help/docs");
  return data.docs || [];
}

export async function getHelpDoc(name: string): Promise<string> {
  const { data } = await api.get(`/help/doc/${name}`);
  return data.markdown || "";
}
