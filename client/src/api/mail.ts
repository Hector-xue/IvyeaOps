import { api } from "./client";

/** 买家来信。后端 services/mail_service.py。 */
export type MailStatus = "new" | "classified" | "drafted" | "replied" | "ignored" | "notice" | "done";

export interface MailRow {
  id: string;
  kind: "buyer" | "notice";
  from_addr: string;
  from_name: string;
  subject: string;
  received_at: number;
  /** 买家消息的 24 小时回复期限（秒级时间戳）；平台通知为 0。 */
  deadline: number;
  order_id: string;
  asin: string;
  category: string;
  urgency: "high" | "normal" | "low";
  summary: string;
  classified_by: "" | "ai" | "rule";
  status: MailStatus;
  draft: string;
  drafted_at: number;
  replied_at: number;
  replied_by: string;
}

export interface MailDetail extends MailRow {
  body: string;
  /** 从亚马逊转发格式里抠出来的买家原话。 */
  buyer_text: string;
  reply_to: string;
}

export interface MailProvider {
  supported: boolean;
  provider: string;
  label: string;
  via: "domain" | "mx" | "";
  imap_host?: string; imap_port?: number;
  smtp_host?: string; smtp_port?: number;
  hint: string;
}

export interface MailStats {
  received: number; classified: number; open: number; overdue_soon: number; replied: number;
  notices_high: number; last_sync: number; configured: boolean;
  last_error: { text: string; at: number };
}

export async function detectMailProvider(address: string): Promise<MailProvider> {
  const { data } = await api.post<MailProvider>("/mail/detect", { address }, { timeout: 20000 });
  return data;
}

export async function syncMail(): Promise<{ ok: boolean; added?: number; other?: number }> {
  const { data } = await api.post("/mail/sync", null, { timeout: 180000 });
  return data;
}

export async function getMailStats(days = 7): Promise<MailStats> {
  const { data } = await api.get<MailStats>("/mail/stats", { params: { days } });
  return data;
}

export async function listMail(params: { status?: string; kind?: string; limit?: number } = {}): Promise<MailRow[]> {
  const { data } = await api.get<{ items: MailRow[] }>("/mail/messages", { params });
  return data.items || [];
}

export async function getMail(id: string): Promise<MailDetail> {
  const { data } = await api.get<MailDetail>(`/mail/messages/${encodeURIComponent(id)}`);
  return data;
}

export async function patchMail(id: string, body: { draft?: string; status?: string }): Promise<MailDetail> {
  const { data } = await api.patch<MailDetail>(`/mail/messages/${encodeURIComponent(id)}`, body);
  return data;
}

export async function draftMail(id: string): Promise<MailDetail> {
  const { data } = await api.post<MailDetail>(`/mail/messages/${encodeURIComponent(id)}/draft`, null, { timeout: 180000 });
  return data;
}

export async function sendMail(id: string, text: string): Promise<MailDetail> {
  const { data } = await api.post<MailDetail>(`/mail/messages/${encodeURIComponent(id)}/send`, { text }, { timeout: 90000 });
  return data;
}
