// 桌面操作员（本机节点）：管理端接口（server/app/routers/desk.py，ADR-0089）。
import { api } from "./client";

export interface DeskNode {
  id: string; name: string; created_at: number; last_seen: number | null; online: boolean; locked: boolean;
  platform: string; version: string; drivers: string[]; apps: string[]; types: string[]; member_scopes?: string[];
}
export type DeskStatus = "queued" | "dispatched" | "running" | "waiting_confirm" | "suspended" | "done" | "failed" | "cancelled" | "expired";
export interface DeskTask {
  id: string; node_id: string | null; type: string; params: Record<string, unknown>; status: DeskStatus; title: string;
  created_by: string; created_at: number; updated_at: number; dispatched_at: number | null; started_at: number | null;
  finished_at: number | null; result: unknown; error: string | null;
}
export interface DeskStep {
  seq: number; at: number; kind?: string; line?: string; action?: string; target?: string; value?: string;
  ok?: boolean; note?: string; risk?: string; summary?: string; window?: string; times?: Record<string, number>;
}
export interface DeskConfirm { readback?: Record<string,string>; id: string; task_id: string; deadline: number; summary?: string; action?: string; target?: string; window?: string }
export interface DeskCatalog {
  types: { key: string; label: string; risk: string; params: Record<string, string>; required: string[]; hint: string }[];
  apps: { key: string; label: string }[];
  modes: string[];
}
export interface DeskOverview { nodes: DeskNode[]; tasks: DeskTask[]; catalog: DeskCatalog; confirms: DeskConfirm[] }

export const deskOverview = async (): Promise<DeskOverview> => (await api.get("/desk")).data;
export const deskAddNode = async (name: string): Promise<{ node: DeskNode; token: string }> =>
  (await api.post("/desk/nodes", { name })).data;
export const deskRevokeNode = async (id: string) => { await api.delete(`/desk/nodes/${encodeURIComponent(id)}`); };
export const deskCreateTask = async (body: { type: string; params: Record<string, unknown>; node_id?: string }): Promise<DeskTask> =>
  (await api.post("/desk/tasks", body)).data;
export interface DeskDetail extends DeskTask {
  steps: DeskStep[];
  confirm_history: {id: string; body: DeskConfirm; asked_at: number; decision: string | null; decided_by: string | null}[];
}
export const deskResume = async (id: string) => (await api.post("/desk/tasks/" + encodeURIComponent(id) + "/resume")).data;
export const deskTask = async (id: string): Promise<DeskDetail> =>
  (await api.get(`/desk/tasks/${encodeURIComponent(id)}`)).data;
export const deskCancel = async (id: string): Promise<DeskTask> => (await api.post(`/desk/tasks/${encodeURIComponent(id)}/cancel`)).data;
export const deskDecide = async (cid: string, approve: boolean) => (await api.post(`/desk/confirms/${encodeURIComponent(cid)}`, { approve })).data;
