// Bot 中控台借鉴清单那一批（ADR-0084）：记忆 / 对话、巡视、任务来源、群聊讨论、互转。字段照抄 server/app/services/bots。
import { api } from "./client";
import type { Mission, PersonaRecord } from "./bots";

const enc = encodeURIComponent;

// ── 记忆 / 对话 ──────────────────────────────────────────────────────────────

export type MemoryItem = { id: string; text: string; at: number; source?: { kind: string; mission?: string; card?: string; session?: string } };

export async function botMemory(bot: string) {
  const { data } = await api.get<{ bot: string; items: MemoryItem[]; max: number }>(`/bots/roster/${enc(bot)}/memory`);
  return data;
}

export async function addBotMemory(bot: string, text: string) {
  const { data } = await api.post<{ items: MemoryItem[]; max: number }>(`/bots/roster/${enc(bot)}/memory`, { text });
  return data;
}

export async function removeBotMemory(bot: string, id: string) {
  const { data } = await api.delete<{ items: MemoryItem[]; max: number }>(`/bots/roster/${enc(bot)}/memory/${enc(id)}`);
  return data;
}

export async function clearBotMemory(bot: string) {
  const { data } = await api.delete<{ items: MemoryItem[]; max: number }>(`/bots/roster/${enc(bot)}/memory`);
  return data;
}

export async function tidyBotMemory(bot: string) {
  const { data } = await api.post<{ items: MemoryItem[]; max: number; removed: number }>(`/bots/roster/${enc(bot)}/memory/tidy`);
  return data;
}

/** 这个人和这个 Bot 的固定对话（任务台的一条会话）：没有就开一条 */
export async function openBotHome(bot: string) {
  const { data } = await api.post<{ session_id: string; bot: string; label: string; engine: string; new: boolean }>(`/bots/roster/${enc(bot)}/home`);
  if (data?.bot !== bot || !data.session_id) throw new Error("对话与所选成员不匹配，请重新打开。");
  return data;
}

export const botHomeUrl = (sessionId: string) => `/console?session=${enc(sessionId)}`;

// ── 巡视 ─────────────────────────────────────────────────────────────────────

export type PatrolSettings = { source?:""|"api"|"web"; enabled: boolean; cron: string; bot: string; focus: string; sensors: string[] };
export type PatrolSuggestion = {
  id: string; title: string; why: string; goal: string; priority: "high" | "mid" | "low";
  status: "new" | "done" | "dismissed"; mission: string;
};
export type PatrolRun = {
  source?:"web"|"api";
  id: string; at: number; bot: string; summary: string; error: string; suggestions: PatrolSuggestion[];
  sensors: { tool: string; title: string; ok: boolean; note: string }[];
};
export type PatrolView = {
  settings: PatrolSettings;
  sensors: { tool: string; title: string; allowed: boolean }[];
  next_at: number | null;
  task_id: string;
  running: { run_id: string; progress: string; started: number } | null;
  runs: PatrolRun[];
};

export async function patrolView() {
  const { data } = await api.get<PatrolView>("/bots/patrol");
  return data;
}

export async function savePatrol(body: Partial<PatrolSettings>) {
  const { data } = await api.put<PatrolView>("/bots/patrol", body);
  return data;
}

export async function runPatrol() {
  const { data } = await api.post<PatrolView>("/bots/patrol/run");
  return data;
}

export async function patrolToMission(sid: string) {
  const { data } = await api.post<Mission>(`/bots/patrol/suggestions/${enc(sid)}/mission`);
  return data;
}

export async function dismissPatrol(sid: string) {
  const { data } = await api.post<PatrolView>(`/bots/patrol/suggestions/${enc(sid)}/dismiss`);
  return data;
}

// ── 任务来源 ─────────────────────────────────────────────────────────────────

export type SourceField = { key: string; label: string; default: string; required: boolean; hint: string };
export type SourceKind = { kind: string; label: string; fields: SourceField[] };
export type OperationRule = {key:string; label:string; title:string; description:string; threshold:string; default:number; unit:string};
export type RulePreview = {count:number; note:string; examples:{title:string;detail:string}[]};
export async function previewRule(cfg: Record<string,string>) {
  const { data } = await api.post<RulePreview>("/bots/sources/preview", {kind:"operation",cfg}, {timeout:120_000});
  return data;
}
export type SourceLedgerRow = { ref: string; mission: string; title: string; at: number; state: string; url?: string; error?: string };
export type TaskSource = {
  id: string; kind: string; kind_label: string; name: string; cfg: Record<string, string>; cron: string;
  auto_start: boolean; enabled: boolean; workspace: string; created_at: number; last_poll: number | null;
  last_error: string; last_note?:string; taken: number; recent: SourceLedgerRow[]; next_at: number | null; task_id: string;
};

export async function listSources() {
  const { data } = await api.get<{ items: TaskSource[]; kinds: SourceKind[]; rules:OperationRule[] }>("/bots/sources");
  return data;
}

export async function createSource(body: { kind: string; name: string; cfg: Record<string, string>; cron?: string; auto_start?: boolean; workspace?: string }) {
  const { data } = await api.post<TaskSource>("/bots/sources", body);
  return data;
}

export async function editSource(sid: string, body: Partial<Pick<TaskSource, "name" | "cron" | "auto_start" | "enabled">> & { cfg?: Record<string, string> }) {
  const { data } = await api.patch<TaskSource>(`/bots/sources/${enc(sid)}`, body);
  return data;
}

export async function deleteSource(sid: string) {
  await api.delete(`/bots/sources/${enc(sid)}`);
}

export async function pollSource(sid: string) {
  const { data } = await api.post<{ source: TaskSource; made: string[]; error: string }>(`/bots/sources/${enc(sid)}/poll`, undefined, { timeout: 180_000 });
  return data;
}

export async function retryWriteback(sid: string, ref: string) {
  const { data } = await api.post<TaskSource>(`/bots/sources/${enc(sid)}/writeback/${enc(ref)}`, undefined, { timeout: 120_000 });
  return data;
}

// ── 群聊讨论 ─────────────────────────────────────────────────────────────────

export type DiscussEntry = { round: number; bot: string; text: string; error: string; at: number };
export type Discussion = {
  id: string; topic: string; bots: string[]; rounds: number; host: string;
  status: "running" | "done" | "failed" | "cancelled"; entries: DiscussEntry[];
  summary: { conclusion: string; disagreements: string[]; goal: string } | null;
  error: string; mission: string; created_at: number; calls: number; done_calls: number;
};
export type DiscussionRow = Pick<Discussion, "id" | "topic" | "status" | "bots" | "rounds" | "created_at" | "mission" | "error">;

export async function listDiscussions() {
  const { data } = await api.get<{ items: DiscussionRow[]; max_bots: number; max_rounds: number }>("/bots/discussions");
  return data;
}

export async function startDiscussion(body: { topic: string; bots: string[]; rounds: number; host?: string }) {
  const { data } = await api.post<Discussion>("/bots/discussions", body);
  return data;
}

export async function getDiscussion(id: string) {
  const { data } = await api.get<Discussion>(`/bots/discussions/${enc(id)}`);
  return data;
}

export async function cancelDiscussion(id: string) {
  const { data } = await api.post<Discussion>(`/bots/discussions/${enc(id)}/cancel`);
  return data;
}

export async function deleteDiscussion(id: string) {
  await api.delete(`/bots/discussions/${enc(id)}`);
}

export async function discussionToMission(id: string, goal = "") {
  const { data } = await api.post<Mission>(`/bots/discussions/${enc(id)}/mission`, { goal });
  return data;
}

// ── 卡片上的新动作 ───────────────────────────────────────────────────────────

const cardUrl = (id: string, cid: string) => `/bots/missions/${enc(id)}/cards/${cid}`;

/** 派活前先给你看的那段话：text 空 = 照原样放行 */
export async function approvePrompt(id: string, cid: string, text = "") {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/prompt`, { text });
  return data;
}

/** 撞额度在等重置：别等了 */
export async function stopWaiting(id: string, cid: string) {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/stop-waiting`);
  return data;
}

export async function ciFix(id: string, cid: string) {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/ci-fix`);
  return data;
}

export async function ciStop(id: string, cid: string) {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/ci-stop`);
  return data;
}

// ── 互转 ─────────────────────────────────────────────────────────────────────

/** 工作单汇报（或一张卡的结果）存进知识库 */
export async function saveToKnowledge(id: string, card = "") {
  const { data } = await api.post<{ ok: boolean; title: string }>(`/bots/missions/${enc(id)}/knowledge`, { card }, { timeout: 60_000 });
  return data;
}

export type BotDraft = { name: string; role: string; brief: string; memory: string[] };

/** 任务台对话 → Bot 草稿（不建） */
export async function distillBot(transcript: string, bot = "") {
  const { data } = await api.post<{ draft: BotDraft; by: string }>("/bots/personas/distill", { transcript, bot }, { timeout: 330_000 });
  return data;
}

export async function createBotFromDraft(body: BotDraft & { engine?: string }) {
  const { data } = await api.post<{ persona: PersonaRecord }>("/bots/personas/from-draft", body);
  return data.persona;
}
