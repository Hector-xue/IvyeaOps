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
  offline_import?: boolean;
  source?: string;
  code?: string;
  retry_at?: number;
  detail: string;
};

export type UpdateProgress = {
  phase: string;
  percent: number;
  downloaded: number;
  source?: string;
  verifying?: boolean;
  total: number;
  error: string;
  target: string;
};

// Concurrent badge and dialog checks share the pending request. A later click always refreshes.
let checking: Promise<UpdateInfo> | null = null;
export function getUpdateInfo(timeout = 16000): Promise<UpdateInfo> {
  if (!checking) {
    checking = api.get<UpdateInfo>("/setup/update-info", { timeout, headers: { "Cache-Control": "no-cache" } })
      .then(response => response.data).finally(() => { checking = null; });
  }
  return checking;
}

export async function startUpdateDownload(target: string): Promise<{ target?: string }> {
  const { data } = await api.post<{ target?: string }>("/setup/update/download", null, { params: { target } });
  return data;
}

export async function importUpdate(files: File[], progress: (n: number) => void) {
  const zip = files.filter(f => /\.zip$/i.test(f.name));
  const json = files.filter(f => /\.json$/i.test(f.name));
  if (zip.length !== 1 || json.length > 1 || files.length !== zip.length + json.length)
    throw new Error("请选择一个 Windows ZIP，可同时选择对应的签名清单（JSON）。");
  if (zip[0].size > 2 * 1024 ** 3 || !zip[0].size || (json[0] && json[0].size > 2048))
    throw new Error("安装包或签名清单大小异常。");
  const headers: Record<string, string> = { "Content-Type": "application/zip" };
  if (json[0]) {
    try {
      headers["X-Ivyea-Manifest"] = JSON.stringify(JSON.parse(await json[0].text()));
    } catch {
      throw new Error("无法读取签名清单，请选择官网提供的 JSON 文件。");
    }
  }
  const { data } = await api.post<{target: string}>("/setup/update/import", zip[0], {
    headers, timeout: 600000, onUploadProgress: e => progress(Math.min(99, Math.floor(e.loaded * 100 / zip[0].size))),
  });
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
