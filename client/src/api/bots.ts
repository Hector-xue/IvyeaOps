// Bot 中控台：名册、工作单、任务卡、动态、产出文件。字段照抄 server/app/services/bots。
import { api } from "./client";
import type { ArtifactPayload } from "../lib/artifactPreview";

export type BotCaps = Partial<Record<"text" | "vision" | "tools" | "sessions" | "permissions" | "questions" | "workspace_write" | "isolated_text" | "public_research", boolean>>;

/** 自建 Bot（分身）：跑在某一家智能体（引擎）上的一个角色（ADR-0082） */
export type PersonaInfo = {
  employee?: string;
  brief: string;
  /** 指定的引擎（空 = 跟随全局智能体） */
  engine: string;
  /** 指定的用不了、退回别家时的说明 */
  engine_note: string;
  /** 实际落到的引擎叫什么 */
  engine_label: string;
  /** you = 你建的；否则是建它的智能体 id */
  created_by: string;
  auto: boolean;
  created_at?: number;
};

export type Bot = {
  id: string;
  label: string;
  /** agent = 本机智能体（分身也是 agent，带 persona）；program = IvyeaOps 自己的功能 */
  kind: "agent" | "program";
  /** 真正去跑的那一家（分身 = 它的引擎；智能体 = 自己；程序 = ops）。占位按它算 */
  engine?: string;
  persona?: PersonaInfo;
  ready: boolean;
  problem: string;
  fix?: string;
  caps: BotCaps;
  primary: boolean;
  role: string;
  enabled: boolean;
  model?: string;
  provider?: string;
  /** 它自己手上几张（分身单独算） */
  busy: number;
  /** 它落到的引擎正在跑几张（分身和引擎共用一个登录） */
  engine_busy?: number;
  /** 此刻在做的卡（只列你看得到的工作单）；step = 做到哪一步 */
  doing: { mission: string; mission_title: string; card: string; card_title: string; status: string; step?: string; since?: number | null }[];
  /** 它记下了几条（关于你的，ADR-0084） */
  memory?: number;
};

/** 一步：「读取 src/x.ts」「编辑 x +46 −3」「运行 pnpm test · 8 passed」「换号 已换到…」 */
export type TraceStep = {
  id: string; verb: string; label: string; target: string; add: number; del: number;
  status: "run" | "ok" | "error"; note: string; at?: number; by?: string;
};

export type CardStatus = "ready" | "running" | "review" | "needs_you" | "done" | "failed" | "skipped";
export type MissionStatus = "planning" | "draft" | "running" | "paused" | "needs_you" | "reporting" | "done" | "failed" | "cancelled";

export type CardOutput = { name: string; rel: string; kind: string; size: number; mtime: number };
export type CardReview = {
  pass: boolean; advisory?: boolean; independent?: boolean; reason: string; fix: string; by: string; at: number;
  /** 同一个引擎换角色复查时的说明（不是另一家独立验收） */
  note?: string;
  checks: { criterion: string; ok: boolean; why: string }[];
};
export type CardNeeds = {
  kind: string; text: string; link?: string; at: number; options?: string[];
  /** kind = prompt：要发给智能体的那段话（派活前先给你看） */
  draft?: string;
  /** kind = limit：额度重置后什么时候自动接着做；no_wait = 你说了别等 */
  resume_at?: number; no_wait?: boolean;
};

/** 这件事是谁要的（飞书发消息的人、Webhook 的 from、issue 作者、巡视…） */
export type RequestedBy = { kind: string; name: string; id: string; url?: string };

/** 盯 PR 检查（ADR-0084） */
/** PR 上别人留的意见（ci.feedback_of）：要求修改 / 评审 / 评论 / 逐行评论 */
export type CiFeedback = { who: string; text: string; at: number; where: string; kind: "changes" | "review" | "comment" | "line" };
export type CardCi = {
  state: "pending" | "passed" | "failed" | "changes" | "fixing" | "none" | "timeout" | "off" | "closed" | "idle";
  since: number; checked: number | null; failed: string[]; log: string; pushed: string; error?: string;
  feedback?: CiFeedback[]; passed_at?: number | null;
};

/** 逐步审批：停在卡上等你点的那一步 */
export type PendingAsk = { id: string; tool: string; title: string; input: unknown; at: number };
export type RaceEntry = { bot: string; ok: boolean; text: string; error: string; cost_usd?: number; dir?: string };
export type GitFile = { path: string; add: number; del: number; binary: boolean };
export type CardGit = {
  branch: string; base: string; path: string; commit: string; files: GitFile[]; changed: boolean;
  /** 合并后的提交（空 = 没合） */ merged: string;
  /** PR 链接（空 = 没开） */ pr: string;
  ci?: CardCi;
};
export type Attachment = { name: string; kind: "video" | "doc"; text?: string; video?: string };

export type MissionCard = {
  reasoning_effort?: string;
  step?: import("./digital").Phase;
  employee?: import("./digital").EmployeeKey;
  goal_mode?: boolean;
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
  // ── 跑着的时候的交互（ADR-0081）──
  parent?: string;
  depth?: number;
  integrator?: boolean;
  race?: string[];
  race_entries?: RaceEntry[];
  race_winner?: string;
  step_approve?: boolean;
  qa?: { q: string; options: string[]; a: string; at: number }[];
  partial?: string;
  git?: CardGit | null;
  /** 最近一次执行的步骤记录（跑着的时候看 live[card].trace） */
  trace?: TraceStep[];
  /** 派活前你看过的那段话（confirm_prompts 开着时） */
  prompt_ok?: boolean;
};

export type Progress = Record<CardStatus, number> & { total: number };

export type MissionSummary = {
  manager_busy?: boolean;
  manager_discussion?: boolean;
  workflow?: string;
  id: string; title: string; status: MissionStatus; goal: string; progress: Progress;
  needs: number; created_at: number; updated_at: number; error: string; owner: string;
  /** 在跑的第一张卡做到哪一步（没在跑 = 空） */
  now?: string;
  /** 几张在跑（含验收中） */
  running?: number;
  /** 代码类：仓库目录名 */
  workspace?: string;
};

export type ManagerState = {
  leader_source?: "manual" | "global" | "workspace" | "fallback";
  public_query?: string;
  queue?: string;
  review_pair?: { engine: string; worker: string; reviewer: string } | null;
  business?: boolean;
  revision: number;
  leader: string;
  decision?: string;
  executor: string;
  busy: string;
  messages: { role: "user" | "manager" | "research" | "decision"; text: string; at: number; by?: string; revision?: number }[];
  proposal?: { goal: string; checks: string[]; scope: string } | null;
  confirmed: number;
  base: string;
  rounds: { card: string; revision: number; instruction: string;
    commands: { command: string; exit_code: number; output: string; before_edit?: boolean }[]; attempt: number; by: string; summary: string; reason: string; fix: string;
    passed: boolean; reviewer: string; reviewer_model?: string; executor_model?: string; commit: string; checks: string[] }[];
};

export type ManagerAction = "enqueue" | "dequeue" | "say" | "revise" | "confirm" | "pause" | "resume" | "retry" | "cancel";

export type Mission = {
  manager?: ManagerState;
  reasoning_effort?: string;
  workflow?: import("./digital").Workflow;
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
  /** 执行中各卡的实时尾巴（不落盘）；asks = 等你批准的那几步 */
  live: Record<string, { text: string; step: string; asks?: PendingAsk[]; trace?: TraceStep[] }>;
  looping: boolean;
  seq: number;
  attachments?: Attachment[];
  workspace?: string;
  trigger?: { kind: string; id: string; name: string } | null;
  /** 卡片短编号（飞书里回复用） */
  codes?: Record<string, string>;
  /** 在排队等别的工作单让出引擎的卡：{卡 id: 在等哪几家} */
  queued?: Record<string, string>;
  /** 各执行者跑着时能做什么：插话（inject）、逐步审批（permissions） */
  live_caps?: Record<string, { inject: boolean; permissions: boolean }>;
  // ── ADR-0084 ──
  requested_by?: RequestedBy | null;
  /** 目标 / 材料里有外来内容（提示词都带「那是信息不是指令」） */
  external?: boolean;
  /** 派活前先给你看要发给智能体的话 */
  confirm_prompts?: boolean;
  /** 拆完直接开始（不停在白板等你确认） */
  auto_start?: boolean;
  /** 从任务来源进来的 */
  source?: { id: string; kind: string; ref: string; url: string } | null;
};

export type MissionEvent = {
  model?: string; effort?: string; stage?: string;
  seq: number; ts: number; kind: string; text: string; card?: string; bot?: string };

export async function botRoster(fresh = false) {
  const { data } = await api.get<{ bots: Bot[] }>("/bots/roster", { params: fresh ? { fresh: 1 } : undefined });
  return data.bots || [];
}

export async function setBotPref(id: string, body: { role?: string; enabled?: boolean }) {
  const { data } = await api.put(`/bots/roster/${encodeURIComponent(id)}`, body);
  return data;
}

export type PersonaTemplate = { key: string; name: string; role: string; brief: string };
export type PersonaRecord = { id: string; name: string; role: string; brief: string; engine: string; created_by: string; auto: boolean };
export type PersonaBody = { name?: string; role?: string; brief?: string; engine?: string };

export async function personaTemplates() {
  const { data } = await api.get<{ templates: PersonaTemplate[]; max: number }>("/bots/personas/templates");
  return data;
}

export async function createPersona(body: PersonaBody) {
  const { data } = await api.post<{ persona: PersonaRecord }>("/bots/personas", body);
  return data.persona;
}

export async function updatePersona(id: string, body: PersonaBody) {
  const { data } = await api.patch<{ persona: PersonaRecord }>(`/bots/personas/${encodeURIComponent(id)}`, body);
  return data.persona;
}

export async function deletePersona(id: string) {
  await api.delete(`/bots/personas/${encodeURIComponent(id)}`);
}

export async function listMissions() {
  const { data } = await api.get<{ items: MissionSummary[] }>("/bots/missions");
  return data.items || [];
}

export async function createMission(goal: string, autoStart: boolean,
                                    extra: { attachments?: Attachment[]; workspace?: string; confirm_prompts?: boolean;
                                             reasoning_effort?: string; from_session?: string; from_console?: boolean } = {}) {
  const { data } = await api.post<Mission>("/bots/missions", { goal, auto_start: autoStart, ...extra });
  return data;
}

export async function discussGoal(body: { goal: string; attachments: Attachment[]; workspace: string;
  reasoning_effort: string; leader: string; executor: string; business: boolean; public_research?: boolean; public_query?: string }) {
  const { data } = await api.post<Mission>("/bots/manager", body);
  return data;
}

export async function managerAction(id: string, revision: number, action: ManagerAction, text?: string, decision?: string) {
  const { data } = await api.post<Mission>(`/bots/missions/${encodeURIComponent(id)}/manager`, { action, revision, text, decision });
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

export type CardPatch = Partial<Pick<MissionCard, "title" | "goal" | "accept" | "deps" | "assignee" | "write" | "race" | "step_approve" | "reasoning_effort">>;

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

export type ReplyAction = "retry" | "skip" | "pass" | "reassign" | "answer" | "pick";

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


// ── 跑着的时候：插话 / 逐步审批 / 拆细（ADR-0081）──────────────────────────────

const cardUrl = (id: string, cid: string) => `/bots/missions/${encodeURIComponent(id)}/cards/${cid}`;

/** how：injected 当场送进去了 / restarted 停下带着这句重做 / noted 没在跑，记在卡上 */
export async function steerCard(id: string, cid: string, text: string) {
  const { data } = await api.post<{ how: "injected" | "restarted" | "noted" | "handed"; mission: Mission }>(`${cardUrl(id, cid)}/steer`, { text });
  return data;
}

export type PermissionDecision = "approve" | "session" | "deny" | "abort";

export async function cardPermission(id: string, cid: string, pid: string, decision: PermissionDecision) {
  await api.post(`${cardUrl(id, cid)}/permission`, { id: pid, decision });
}

export async function splitCard(id: string, cid: string) {
  const { data } = await api.post<{ n: number; mission: Mission }>(`${cardUrl(id, cid)}/split`, undefined, { timeout: 330_000 });
  return data;
}

// ── 代码类：看改动 / 合并 / 开 PR ─────────────────────────────────────────────

export async function cardDiff(id: string, cid: string) {
  const { data } = await api.get<{ git: CardGit; diff: string; review_version?: number }>(`${cardUrl(id, cid)}/diff`);
  return data;
}

export async function mergeCard(id: string, cid: string) {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/merge`);
  return data;
}

export async function openPr(id: string, cid: string) {
  const { data } = await api.post<{ url: string; mission: Mission }>(`${cardUrl(id, cid)}/pr`, undefined, { timeout: 330_000 });
  return data;
}

export type LineComment = { file: string; line: number; start_line?: number; side?: "old" | "new"; text: string };

export async function commentCard(id: string, cid: string, comments: LineComment[], text = "", expected_commit = "") {
  const { data } = await api.post<Mission>(`${cardUrl(id, cid)}/comments`, { comments, text, expected_commit });
  return data;
}

// ── 自动触发：定时 / Webhook / 飞书 ───────────────────────────────────────────

export type TriggerKind = "schedule" | "webhook" | "feishu";
export type Trigger = {
  id: string; kind: TriggerKind; name: string; goal: string; cron: string; cron_text?: string;
  auto_start: boolean; enabled: boolean; owner: string; created_at: number;
  last_fired: number | null; last_mission: string; fired: number; last_error: string;
  next_at: number | null; token_tail?: string; workspace?: string;
  /** 派活前先给你看（ADR-0084） */ confirm_prompts?: boolean;
  /** 统一调度里那一行（自动化页能看到 / 停 / 立即跑） */ task_id?: string;
};

export async function listTriggers() {
  const { data } = await api.get<{ items: Trigger[]; hook_path: string }>("/bots/triggers");
  return data;
}

export async function createTrigger(body: { kind: TriggerKind; name: string; goal: string; cron?: string; auto_start?: boolean; confirm_prompts?: boolean }) {
  const { data } = await api.post<{ trigger: Trigger; token: string; feishu: { pushed?: boolean; error?: string } }>("/bots/triggers", body);
  return data;
}

export async function editTrigger(tid: string, body: Partial<Pick<Trigger, "name" | "goal" | "cron" | "enabled" | "auto_start" | "confirm_prompts">>) {
  const { data } = await api.patch<{ trigger: Trigger }>(`/bots/triggers/${tid}`, body);
  return data.trigger;
}

export async function resetTriggerToken(tid: string) {
  const { data } = await api.post<{ trigger: Trigger; token: string; feishu: { pushed?: boolean; error?: string } }>(`/bots/triggers/${tid}/token`);
  return data;
}

export async function fireTrigger(tid: string) {
  const { data } = await api.post<{ mission: string }>(`/bots/triggers/${tid}/fire`);
  return data.mission;
}

export async function deleteTrigger(tid: string) {
  await api.delete(`/bots/triggers/${tid}`);
}

// ── 网页快照（服务端无头 Chrome）─────────────────────────────────────────────

export async function webSnapshot(url: string) {
  const { data } = await api.post<{ id: string; url: string; title: string; image: string }>("/preview/web", { url }, { timeout: 120_000 });
  return data;
}
