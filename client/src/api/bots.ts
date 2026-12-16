// Bot 中控台：名册、工作单、任务卡、动态、产出文件。字段照抄 server/app/services/bots。
import { api } from "./client";
import type { ArtifactPayload } from "../lib/artifactPreview";

export type BotCaps = Partial<Record<"text" | "vision" | "tools" | "sessions" | "permissions" | "questions", boolean>>;

export type Bot = {
  id: string;
  label: string;
  /** agent = 本机智能体；program = IvyeaOps 自己的功能 */
  kind: "agent" | "program";
  ready: boolean;
  problem: string;
  fix?: string;
  caps: BotCaps;
  primary: boolean;
  role: string;
  enabled: boolean;
  model?: string;
  provider?: string;
  /** 正在跑几张卡 */
  busy: number;
  /** 此刻在做的卡（只列你看得到的工作单） */
  doing: { mission: string; mission_title: string; card: string; card_title: string; status: string }[];
};

export type CardStatus = "ready" | "running" | "review" | "needs_you" | "done" | "failed" | "skipped";
export type MissionStatus = "planning" | "draft" | "running" | "paused" | "needs_you" | "reporting" | "done" | "failed" | "cancelled";

export type CardOutput = { name: string; rel: string; kind: string; size: number; mtime: number };
export type CardReview = {
  pass: boolean; reason: string; fix: string; by: string; at: number;
  checks: { criterion: string; ok: boolean; why: string }[];
};
export type CardNeeds = { kind: string; text: string; link?: string; at: number };

export type MissionCard = {
  id: string;
  title: string;
  goal: string;
  accept: string[];
  deps: string[];
  assignee: string;
  assign_reason: string;
  program: { tool: string; args: Record<string, unknown> } | null;
  write: boolean;
  write_ok: boolean;
  status: CardStatus;
  attempts: number;
  outputs: CardOutput[];
  summary: string;
  reviews: CardReview[];
  needs: CardNeeds | null;
  notes: { text: string; at: number }[];
  cost_usd: number;
  cost_cny: number;
  runs: number;
  started_at: number | null;
  finished_at: number | null;
  updated_at: number;
  last_step: string;
};

export type Progress = Record<CardStatus, number> & { total: number };

export type MissionSummary = {
  id: string; title: string; status: MissionStatus; goal: string; progress: Progress;
  needs: number; created_at: number; updated_at: number; error: string; owner: string;
};

export type Mission = {
  id: string;
  title: string;
  goal: string;
  owner: string;
  status: MissionStatus;
  error: string;
  plan_note: string;
  cards: MissionCard[];
  report: { text: string; at: number; partial: boolean; by: string } | null;
  followups: { text: string; at: number; note?: string; cards?: string[] }[];
  budget: { max_runs: number; runs: number };
  needs: CardNeeds | null;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
  progress: Progress;
  estimate: number;
  /** 执行中各卡的实时尾巴（不落盘） */
  live: Record<string, { text: string; step: string }>;
  looping: boolean;
  seq: number;
};

export type MissionEvent = { seq: number; ts: number; kind: string; text: string; card?: string; bot?: string };

export async function botRoster(fresh = false) {
  const { data } = await api.get<{ bots: Bot[] }>("/bots/roster", { params: fresh ? { fresh: 1 } : undefined });
  return data.bots || [];
}

export async function setBotPref(id: string, body: { role?: string; enabled?: boolean }) {
  const { data } = await api.put(`/bots/roster/${encodeURIComponent(id)}`, body);
  return data;
}

export async function listMissions() {
  const { data } = await api.get<{ items: MissionSummary[] }>("/bots/missions");
  return data.items || [];
}

export async function createMission(goal: string, autoStart: boolean) {
  const { data } = await api.post<Mission>("/bots/missions", { goal, auto_start: autoStart });
  return data;
}

export async function getMission(id: string) {
  const { data } = await api.get<Mission>(`/bots/missions/${encodeURIComponent(id)}`);
  return data;
}

/** 长轮询：有新动态立刻回，最多等 wait 秒。 */
export async function missionEvents(id: string, after: number, wait = 20, signal?: AbortSignal) {
  const { data } = await api.get<{ events: MissionEvent[]; seq: number; live: Mission["live"] }>(
    `/bots/missions/${encodeURIComponent(id)}/events`, { params: { after, wait }, signal, timeout: (wait + 15) * 1000 });
  return data;
}

export type MissionAction = "start" | "pause" | "cancel" | "replan" | "continue" | "report";

export async function missionAction(id: string, action: MissionAction) {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/${action}`);
  return data;
}

export async function deleteMission(id: string) {
  await api.delete(`/bots/missions/${encodeURIComponent(id)}`);
}

export async function missionFollowup(id: string, text: string) {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/followup`, { text });
  return data;
}

export type CardPatch = Partial<Pick<MissionCard, "title" | "goal" | "accept" | "deps" | "assignee" | "write">>;

export async function addCard(id: string, body: CardPatch) {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/cards`, body);
  return data;
}

export async function editCard(id: string, cid: string, body: CardPatch) {
  const { data } = await api.patch<Mission>(`/bots/missions/${encodeURIComponent(id)}/cards/${cid}`, body);
  return data;
}

export async function deleteCard(id: string, cid: string) {
  const { data } = await api.delete<Mission>(`/bots/missions/${encodeURIComponent(id)}/cards/${cid}`);
  return data;
}

export async function approveCard(id: string, cid: string) {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/cards/${cid}/approve`);
  return data;
}

export type ReplyAction = "retry" | "skip" | "pass" | "reassign";

export async function replyCard(id: string, cid: string, action: ReplyAction, text = "", bot = "") {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/cards/${cid}/reply`, { action, text, bot });
  return data;
}

export function cardFileRawUrl(id: string, cid: string, rel: string, download: boolean) {
  return `/api/bots/missions/${encodeURIComponent(id)}/cards/${cid}/raw?rel=${encodeURIComponent(rel)}&download=${download ? 1 : 0}`;
}

export async function cardFilePreview(id: string, cid: string, rel: string): Promise<ArtifactPayload> {
  const { data } = await api.get<ArtifactPayload>(`/bots/missions/${encodeURIComponent(id)}/cards/${cid}/preview`, { params: { rel } });
  return data;
}
