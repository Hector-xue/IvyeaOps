import { api } from "./client";

export type StepState = "normal" | "trial" | "off" | "stopped" | "error";
export type Verdict = "act" | "ok" | "nodata" | "error";

type Receipt = { done_at?: number; receipt_id?: string; receipt_state?: string; receipt_hint?: string };
export type ReportAction = Receipt & (
  | { type: "call"; label: string; name: string; args: Record<string, unknown>; detail?: string }
  | { type: "ticket"; label: string; intent: Record<string, unknown> }
  | { type: "link"; label: string; to: string });

export type ReportItem = {
  id: string; title: string; level: "high" | "mid" | "low"; why: string; group: string; image: string;
  facts: { label: string; value: string }[]; actions: ReportAction[]; streak?: number; is_new?: boolean;
};

export type Report = {
  verdict: Verdict; headline: string; stats: { label: string; value: string; sub: string }[]; items: ReportItem[];
  gone: string[]; notes: string[]; tables: { title: string; columns: string[]; rows: string[][] }[];
  body: string; fix: string; fix_link: string; at: number; muted?: number; new_count?: number;
};

/** 一次运行的摘要；报告正文点开才取。 */
export type AutoRun = {
  id: string; at: number; status: "done" | "error" | "running" | "skipped" | "stopped" | "timeout" | "partial" | "unknown" | "pending"; trigger?: string; seconds?: number;
  headline: string; verdict: Verdict; count: number; new: number; session_id?: string; live?: boolean; report?: Report | null;
};
export type AutoRunDetail = AutoRun & { report: Report | null; text: string; error: string };

export type AutoParam = { key: string; label: string; value: number; min: number; max: number; unit: string };

export type AutoStep = {
  id: string;
  lane: string;
  kind: "schedule" | "flag" | "neg" | "watch" | "custom";
  name: string;
  desc: string;
  state: StepState;
  state_word: string;
  done: number | null;
  pending: number;
  last_at: number;
  last: AutoRun | null;
  attention?: number;
  when: string;
  cron: string;
  link: string;
  note: string;
  blocked: string;
  error?: string;
  toggle: boolean;
  runnable: boolean;
  running: boolean;
  stoppable?: boolean;
  progress: string;
  writes: boolean;
  mode: "trial" | "normal" | null;
  task_id?: string;
  prompt?: string;
  runs: AutoRun[];
  params?: AutoParam[];
  muted?: { id: string; title: string }[];
  pending_items?: { title: string; link: string; at: number }[];
  /** 最近几次各几条（清单那一行的小走势） */
  trend?: { count: number; verdict: Verdict }[];
};

export type Reminder = {
  key: string; title: string; why?: string; level: string; ignored: boolean; link?: string; at?: number;
  actions?: number; streak?: number; is_new?: boolean;
};
export type ReminderGroup = { step: string; name: string; at: number; stopped: boolean; items: Reminder[] };

export type AutoOverview = {
  lanes: { id: string; name: string }[];
  steps: AutoStep[];
  header: {
    running: { label: string; link: string; progress: string }[];
    reminders?: ReminderGroup[];
    running_count: number; enabled: number; done_today: number; act: number;
    pending: number; pending_by: { approvals?: number; tickets?: number; mail?: number };
  };
  generated_at: number;
};

const step = (id: string) => `/automation/steps/${encodeURIComponent(id)}`;

export async function getAutomation(force = false) {
  return (await api.get<AutoOverview>("/automation/overview", { params: force ? { force: 1 } : {} })).data;
}
export async function setReminders(keys: string[], ignored: boolean) {
  return (await api.post<AutoOverview>("/automation/reminders", { keys, ignored })).data;
}
export async function getStep(id: string) {
  return (await api.get<AutoStep>(step(id))).data;
}
/** 常驻监控 / 同步类：打开就现读一份。 */
export async function getLiveReport(id: string) {
  return (await api.get<{ report: Report | null }>(`${step(id)}/live`)).data.report;
}
export async function getRun(id: string) {
  return (await api.get<AutoRunDetail>(`/automation/runs/${encodeURIComponent(id)}`)).data;
}
export async function enableStep(id: string, enabled: boolean) {
  return (await api.post<AutoStep>(`${step(id)}/enable`, { enabled })).data;
}
export async function setStepMode(id: string, mode: "trial" | "normal") {
  return (await api.post<AutoStep>(`${step(id)}/mode`, { mode })).data;
}
export async function runStep(id: string) {
  return (await api.post<{ ok: boolean }>(`${step(id)}/run`)).data;
}
export async function stopStep(id: string) {
  return (await api.post<{ ok: boolean }>(`${step(id)}/stop`)).data;
}
export async function configStep(id: string, body: { at?: string; weekday?: number; params?: Record<string, number> }) {
  return (await api.post<AutoStep>(`${step(id)}/config`, body)).data;
}
export async function muteItem(id: string, itemId: string, title: string, off = false) {
  return (await api.post<{ ok: boolean }>(`${step(id)}/mute`, { item_id: itemId, title, off })).data;
}
export async function actOnRun(runId: string, itemId: string, index: number, checkTask?: string) {
  // 只查已有回执。旧服务不理解 check_task 时也会因无效索引拒绝，不会误触发作图。
  const request = checkTask ? { item_id: itemId, index: -1, check_task: checkTask } : { item_id: itemId, index };
  return (await api.post<Receipt & { ok: boolean; message: string; link?: string }>(
    `/automation/runs/${encodeURIComponent(runId)}/act`, request, { timeout: 120000 })).data;
}

// ── 往深里看（automation_insight）────────────────────────────────────────────

export type TrendPoint = { id: string; at: number; status: string; verdict: Verdict; count: number; new: number; gone: number; seconds: number };
export type Health = {
  runs: number; done: number; failed: number; skipped: number; success_rate: number | null; avg_seconds: number | null;
  fail_streak: number; last_error: { at: number; message: string } | null;
};
export type LedgerRow = {
  id: string; title: string; level: "high" | "mid" | "low"; group: string; why: string; first_at: number; last_at: number;
  times: number; run_id: string; streak?: number; resolved_at?: number;
};
export type Ledger = { runs: number; since: number | null; open: LedgerRow[]; resolved: LedgerRow[]; resolved_total?: number; muted: number };
export type StepInsight = { has_runs: false } | { has_runs: true; trend: TrendPoint[]; health: Health; ledger: Ledger };

export type Digest = {
  todo: { step: string; step_name: string; run_id: string; id: string; title: string; level: "high" | "mid";
          why: string; streak: number; is_new: boolean; actions: number; at: number; stale: boolean }[];
  live: { step: string; step_name: string; headline: string; count: number }[];
  upcoming: { step: string; name: string; at: number }[];
  continuous: { step: string; name: string; when: string }[];
  health: ({ step: string; name: string; trend: { count: number; verdict: Verdict }[] } & Health)[];
  idle: { step: string; name: string; desc: string; lane: string; blocked: string }[];
  generated_at: number;
};

export async function getStepInsight(id: string) {
  return (await api.get<StepInsight>(`${step(id)}/insight`)).data;
}
export async function getDigest() {
  return (await api.get<Digest>("/automation/digest")).data;
}
