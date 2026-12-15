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
  /** 撞上限后要等到几点（秒级时间戳；没撞上 / 已恢复是 null） */
  limited_until: number | null;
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
  /** 网页登录方式：code = 登录后贴回验证码；device = 在登录页输入这边给的一次性码，不用贴回 */
  login_kind: "code" | "device";
  /** 终端里开的会话撞上限也自动接着做（ops 的钩子装没装）；null = 这一家不支持 */
  terminal_hook: boolean | null;
}
export interface AccountsView {
  providers: AccountProvider[];
  auto_switch: boolean; switch_at: number;
  /** 撞上限后自动接着做（ops 跑的活：换号重跑，没号就等重置） */
  resume: boolean;
  refreshed_at: number; next_at: number; logins_open: number;
  added?: string; same_as_live?: boolean;
  /** 原来没有登录：刚加的账号直接生效了 */
  activated?: boolean;
  /** 设备码登录还没完成（再问一次） */
  pending?: boolean;
}

const base = "/monitor/accounts";

export async function getAccounts(): Promise<AccountsView> {
  return (await api.get(base)).data;
}
export async function refreshAccounts(): Promise<AccountsView> {
  // 每个账号起一次官方命令行，并行；最慢的一个最多 60 秒
  return (await api.post(`${base}/refresh`, null, { timeout: 90_000 })).data;
}
export type AccountSettingsBody = { auto?: boolean; at_left?: number; resume?: boolean };
export async function saveAccountSettings(body: AccountSettingsBody): Promise<AccountsView> {
  return (await api.post(`${base}/settings`, body)).data;
}
export interface LoginStart {
  login_id: string; url: string; kind?: "code" | "device"; user_code?: string;
  /** 这一家登录常见卡点的一句提示（后端适配器给） */
  hint?: string;
}
export async function startLogin(provider: string): Promise<LoginStart> {
  return (await api.post(`${base}/${provider}/login`, {}, { timeout: 45_000 })).data;
}
export async function finishLogin(provider: string, loginId: string, code: string, name: string): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/login`, { login_id: loginId, code, name }, { timeout: 150_000 })).data;
}
/** 设备码登录：问一下登录完成没（服务器最多等 20 秒；没完成回 pending） */
export async function pollLogin(provider: string, loginId: string, name: string): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/login`, { login_id: loginId, name }, { timeout: 60_000 })).data;
}
export async function setTerminalHook(provider: string, on: boolean): Promise<AccountsView> {
  return (await api.post(`${base}/${provider}/terminal-hook`, { on })).data;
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
