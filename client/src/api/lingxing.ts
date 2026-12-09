import { api } from "./client";

/**
 * 领星（LingXing）接口。后端 routers/lingxing*.py。
 *
 * 2026-12-08 解耦整改（ADR-0062）之前，8 个领星页面各自拿 axios 实例拼地址；接口一改只能全局搜字符串。
 * 现在页面只调这里的函数。返回的大多是后端原样的 JSON —— 领星的表结构由数据集决定、字段很散，
 * 页面本来就按 `any` 读，这里不假装给它们定死类型。
 */
type Json = Record<string, any>;

// ── 只读数据 ─────────────────────────────────────────────────────────────

/** 读一个数据集。force=true 跳过缓存。返回 { rows, count, synced_at, cached, … }。 */
export async function readDataset(key: string, params: Json = {}, force?: boolean): Promise<Json> {
  const body: Json = { params };
  if (force !== undefined) body.force = force;
  const { data } = await api.post(`/lingxing/read/${key}`, body);
  return data;
}

/** 当前凭据能看到的全部店铺（所有领星账号合起来）。 */
export async function listSellers<T = any>(): Promise<T[]> {
  const data = await readDataset("sellers");
  return (data?.rows as T[]) || [];
}

export async function getStatus<T = Json>(): Promise<T> {
  const { data } = await api.get("/lingxing/status");
  return data;
}

export async function listDatasets<T = any>(): Promise<T[]> {
  const { data } = await api.get("/lingxing/datasets");
  return data.datasets || [];
}

export async function getHelpMarkdown(): Promise<string> {
  const { data } = await api.get("/lingxing/help");
  return data.markdown || "";
}

export async function listAudit<T = any>(limit = 300): Promise<T[]> {
  const { data } = await api.get("/lingxing/audit", { params: { limit } });
  return data.rows || [];
}

/** 连通性测试（真调一次领星）。 */
export async function probe(): Promise<Json> {
  const { data } = await api.post("/lingxing/probe");
  return data;
}

/** 复核用的模型候选与人设。 */
export type ReviewProviders = {
  available?: any[]; personas?: any[]; review_providers?: string;
  analysis_provider?: string; rules_doc?: string; rules_doc_default?: string;
};

export async function getReviewProviders(): Promise<ReviewProviders> {
  const { data } = await api.get("/lingxing/review/providers");
  return data;
}

// ── 定时 AI 分析（自动化）─────────────────────────────────────────────────

export async function getAutoConfig(): Promise<Json> {
  const { data } = await api.get("/lingxing/auto/config");
  return data.config || {};
}

export async function saveAutoConfig(config: Json): Promise<Json> {
  const { data } = await api.patch("/lingxing/auto/config", { config });
  return data.config;
}

/** 立刻跑一次；返回后台运行的编号。 */
export async function startAutoRun(): Promise<string> {
  const { data } = await api.post("/lingxing/auto/run", {});
  return data.run_id;
}

export async function listAutoRuns<T = any>(): Promise<T[]> {
  const { data } = await api.get("/lingxing/auto/runs");
  return data.runs || [];
}

export async function getAutoRun(id: string): Promise<Json> {
  const { data } = await api.get(`/lingxing/auto/runs/${id}`);
  return data;
}

// ── 广告优化引擎 ──────────────────────────────────────────────────────────

export async function listOptimizerRuns<T = any>(sid: string | number, limit = 10): Promise<T[]> {
  const { data } = await api.get("/lingxing/optimizer/runs", { params: { sid, limit } });
  return data.runs || [];
}

export async function getOptimizerRun(id: string): Promise<Json> {
  const { data } = await api.get(`/lingxing/optimizer/runs/${id}`);
  return data;
}

/** 后台开跑；返回新建的运行记录（含 id）。 */
export async function startOptimizerRun(sid: string | number, days: number): Promise<Json> {
  const { data } = await api.post("/lingxing/optimizer/run", undefined, { params: { sid, days } });
  return data;
}

// ── 写操作工单 ────────────────────────────────────────────────────────────

export async function listTickets<T = any>(): Promise<T[]> {
  const { data } = await api.get("/lingxing/operate/tickets");
  return data.tickets || [];
}

export async function getTicket(id: string): Promise<Json> {
  const { data } = await api.get(`/lingxing/operate/tickets/${id}`);
  return data;
}

/** 工单上的动作（confirm / reject / …）；返回更新后的工单。 */
export async function ticketAction(id: string, action: string, body: Json = {}): Promise<Json> {
  const { data } = await api.post(`/lingxing/operate/tickets/${id}/${action}`, body);
  return data;
}

export async function batchTicketAction(action: string, ids: string[]): Promise<{ results?: any[]; done?: number; total?: number }> {
  const { data } = await api.post("/lingxing/operate/tickets/batch", { action, ids });
  return data;
}

/** 工单执行报告（HTML）。 */
export async function getTicketReport(id: string, download: boolean): Promise<Blob> {
  const { data } = await api.get(`/lingxing/operate/tickets/${id}/report`, {
    params: { download: download ? 1 : 0 }, responseType: "blob",
  });
  return data as Blob;
}

/** 手工建一张工单；返回工单（含 id）。 */
export async function createManualTicket(payload: Json): Promise<Json> {
  const { data } = await api.post("/lingxing/operate/manual", payload);
  return data;
}

/** 批量建工单；返回 { tickets: 工单编号[], errors: [{target, error}] }。 */
export async function createTickets(payloads: Json[]): Promise<{ tickets?: string[]; errors?: any[] }> {
  const { data } = await api.post("/lingxing/operate/batch-tickets", { payloads });
  return data;
}

/** 从一次 AI 分析运行生成工单；返回 { created }。 */
export async function ticketsFromRun(runId: string): Promise<{ created?: number }> {
  const { data } = await api.post(`/lingxing/operate/from-run/${runId}`);
  return data;
}

export async function listOpTypes<T = any>(): Promise<T[]> {
  const { data } = await api.get("/lingxing/operate/op-types");
  return data.op_types || [];
}

/** 写开关。打开时带有效期（分钟），到期自动恢复只读。 */
export async function setOperateSwitch(on: boolean, ttlMinutes?: number): Promise<void> {
  await api.post(`/lingxing/operate/${on ? "enable" : "disable"}`, on ? { ttl_minutes: ttlMinutes } : undefined);
}

// ── 多领星账号（ADR-0057）─────────────────────────────────────────────────

export type LxConn = { ok: boolean | null; error?: string; hint?: string; checked_at?: number };
export type LxAccount = {
  id: string; index: number; name: string; provider: string; host: string; appid: string;
  has_secret: boolean; enabled: boolean; primary: boolean; configured: boolean; connection: LxConn;
};
export type LxAccountsView = { accounts: LxAccount[]; multi: boolean };
export type LxVerify = { ok: boolean; error?: string; hint?: string; probe_seller_count?: number | null };
export type LxAccountForm = { id: string; name: string; appid: string; secret: string; host: string; enabled: boolean };

export async function getAccounts(): Promise<LxAccountsView> {
  const { data } = await api.get<LxAccountsView>("/lingxing/accounts");
  return data;
}

/** 新增或保存（id 为空 = 新增）。保存后服务端会立刻验一次连接，结果在 verify。 */
export async function saveAccount(form: LxAccountForm): Promise<LxAccountsView & { verify?: LxVerify }> {
  const { data } = await api.post<LxAccountsView & { verify?: LxVerify }>("/lingxing/accounts", form);
  return data;
}

export async function testAccount(id: string): Promise<LxAccountsView & { verify?: LxVerify }> {
  const { data } = await api.post<LxAccountsView & { verify?: LxVerify }>(`/lingxing/accounts/${encodeURIComponent(id)}/test`);
  return data;
}

export async function deleteAccount(id: string): Promise<LxAccountsView> {
  const { data } = await api.delete<LxAccountsView>(`/lingxing/accounts/${encodeURIComponent(id)}`);
  return data;
}

export async function setPrimaryName(name: string): Promise<LxAccountsView> {
  const { data } = await api.post<LxAccountsView>("/lingxing/accounts/primary-name", { name });
  return data;
}
