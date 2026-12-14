/** AI 命令行多账号（服务器监控 → AI 额度）。后端 /api/monitor/accounts*，见 server/app/services/cli_accounts。只给管理员。 */
import { api } from "./client";
import type { QuotaProvider } from "./quota";

export interface CliAccount {
  id: string;
  /** 用户起的备注名；没起就是空 */
  name: string;
  /** 页面上显示的名字：备注名 > 打码邮箱 > 编号 */
  label: string;
  email: string;
  active: boolean;
  quota: QuotaProvider | null;
  quota_at: number;
  /** 5 小时和本周里剩得少的那个（%）；读不到是 null */
  usable_left: number | null;
  added_at: number;
}
export interface AccountSwitch {
  from: string; to: string; at: number; auto: boolean; reason: string;
  from_label: string; to_label: string;
  /** 切过去之后当前账号又不是它了（被正在跑的进程写回旧登录，或在终端里换了号） */
  reverted: boolean;
}
export interface AccountProvider {
  id: string; label: string;
  /** 这台机器上做不了多账号的原因；能做是空串 */
  unsupported: string;
  /** 当前生效的登录（没登录是 null）；managed = 已在账号库里 */
  live: { label: string; managed: boolean } | null;
  accounts: CliAccount[];
  active: string | null;
  last_switch: AccountSwitch | Record<string, never>;
  /** 当前账号快用完了、建议切过去的账号编号 */
  suggest: string | null;
}
export interface AccountsView {
  providers: AccountProvider[];
  auto_switch: boolean; switch_at: number;
  refreshed_at: number; next_at: number; logins_open: number;
  added?: string; same_as_live?: boolean;
}

const base = "/monitor/accounts";

export async function getAccounts(): Promise<AccountsView> {
  return (await api.get(base)).data;
}
export async function refreshAccounts(): Promise<AccountsView> {
  // 每个账号起一次官方命令行，并行；最慢的一个最多 60 秒
  return (await api.post(`${base}/refresh`, null, { timeout: 90_000 })).data;
}
export async function saveAccountSettings(body: { auto?: boolean; at_left?: number }): Promise<AccountsView> {
  return (await api.post(`${base}/settings`, body)).data;
}
export async function startLogin(provider: string): Promise<{ login_id: string; url: string }> {
  return (await api.post(`${base}/${provider}/login`, {}, { timeout: 45_000 })).data;
}
export async function finishLogin(provider: string, loginId: string, code: string, name: string): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/login`, { login_id: loginId, code, name }, { timeout: 150_000 })).data;
}
export async function cancelLogin(loginId: string): Promise<AccountsView> {
  return (await api.delete(`${base}/login/${encodeURIComponent(loginId)}`)).data;
}
export async function switchAccount(provider: string, id: string): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/${id}/switch`, null, { timeout: 120_000 })).data;
}
export async function renameAccount(provider: string, id: string, name: string): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/${id}/name`, { name })).data;
}
export async function removeAccount(provider: string, id: string): Promise<AccountsView> {
  return (await api.delete(`${base}/${provider}/${id}`)).data;
}
