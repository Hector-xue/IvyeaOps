import { api } from "./client";

/** 自动化页。后端 services/automation.py。 */
export type StepState = "normal" | "trial" | "off" | "stopped" | "error";

export interface StepRun { at: number; status: string; summary: string; trigger: string }

export interface AutoStep {
  id: string;
  lane: string;
  kind: "schedule" | "flag" | "job" | "watch" | "neg" | "custom";
  name: string;
  desc: string;
  writes: boolean;
  link: string;
  when: string;
  state: StepState;
  state_word: string;
  /** 近 7 天完成数；null = 这一项没有可数的「完成」。 */
  done: number | null;
  pending: number;
  last_at: number;
  note: string;
  /** 前置连接没连：「先连领星」。 */
  blocked: string;
  toggle: boolean;
  mode: "trial" | "normal" | null;
  error?: string;
  running?: boolean;
  task_id?: string;
  // 详情才有
  runs: StepRun[];
  prompt?: string;
  cron?: string;
  pending_items?: { title: string; link: string; at: number }[];
}

export interface AutoOverview {
  lanes: { id: string; name: string }[];
  steps: AutoStep[];
  header: {
    running: { label: string; link: string }[];
    running_count: number;
    done_today: number;
    pending: number;
    pending_by: Record<string, number>;
  };
  funnels: Record<string, { label: string; value: number }[]>;
  generated_at: number;
}

export async function getAutomation(force = false): Promise<AutoOverview> {
  const { data } = await api.get<AutoOverview>("/automation/overview", { params: force ? { force: 1 } : {} });
  return data;
}

export async function getStep(id: string): Promise<AutoStep> {
  const { data } = await api.get<AutoStep>(`/automation/steps/${encodeURIComponent(id)}`);
  return data;
}

export async function enableStep(id: string, enabled: boolean): Promise<AutoStep> {
  const { data } = await api.post<AutoStep>(`/automation/steps/${encodeURIComponent(id)}/enable`, { enabled });
  return data;
}

export async function setStepMode(id: string, mode: "trial" | "normal"): Promise<AutoStep> {
  const { data } = await api.post<AutoStep>(`/automation/steps/${encodeURIComponent(id)}/mode`, { mode });
  return data;
}

export async function runStep(id: string): Promise<{ ok: boolean }> {
  const { data } = await api.post(`/automation/steps/${encodeURIComponent(id)}/run`);
  return data;
}
