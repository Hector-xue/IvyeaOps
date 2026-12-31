import { api } from "./client";

export const kindLabels = {
  category: "品类需求", scene: "使用场景", budget: "预算", feature: "功能",
  pain: "痛点", compare: "竞品对比", accuracy: "商品认知", combo: "多条件组合",
};
export const modeLabels = { natural: "自然购物", control: "对照测试", asin: "指定 ASIN" };
export const frequencyLabels = { off: "关闭", daily: "每天", weekly: "每周" };
export const statusLabels = { running: "采集中", done: "已完成", stopped: "已停止", failed: "失败" };

export type Question = { prompt: string; kind: keyof typeof kindLabels; mode: keyof typeof modeLabels };
export type Draft = {
  id?: string; version?: number; name: string; asin: string; site: string; brand: string;
  competitors: string[]; facts: string; questions: Question[]; repeats: number;
  frequency: keyof typeof frequencyLabels; next_run?: number; archived?: boolean;
};
export type Task = Draft & { id: string; version: number };
export type Run = {
  id: string; task_id: string; status: keyof typeof statusLabels; created: number;
  total: number; completed: number; failed: number; spent: number; error: string; version: number;
};
export type Settings = {
  configured: boolean; env: boolean; balance: number | null; daily_limit: number;
  unit_cost: number; reserve: number; today: number; spent: number;
  warning: string; checked: number; sites: string[];
};
export type Stats = {
  valid: number; failed: number; hits: number; first: number; mentions: number; avg_position: number | null;
};
export type Product = {
  asin: string; title: string; price: string | number | null; rating: string | number | null;
  reviews: string | number | null; reason: string; position: number;
};
export type Competitor = Product & { own_card?:Product|null; count: number; prompts: string[]; reasons: string[]; sample_ids: string[] };
export type Sample = Question & {
  id: string; task_id: string; asin: string; site: string; version: number; run_id: string;
  created: number; content: string; position: number | null; mention: boolean; ok: boolean;
  cost: number; error: string; cards: Product[];
};
export type Change = {mode: string; id: string; before: string; after: string; changed: number; version: number; pre: Stats; post: Stats; total: number};
export type Board = {
  summary: Stats; by_mode: Partial<Record<Question["mode"], Stats>>;
  scenes: (Question & Stats & {change: "new" | "lost" | ""; competitors: string[]})[];
  trend: (Stats & { date: string })[]; competitors: Competitor[]; runs: Run[];
  samples: Sample[]; total: number; page_size: number; spent: number;
  reports: {id: string; report: string; created: number; version: number}[];
  changes: Change[];
};
export type Query = {
  task_id: string; mode?: string; kind?: string; start?: string; end?: string;
  run_id?: string; page?: number; prompt?: string;
};
export type TaskList = { tasks: Task[]; active: Run | null };
type Detail = Sample & {raw: unknown; before?:number; after?:number; held?:number};
type Start = {task_id: string; version: number; request_id: string; retry_run_id?: string; change_id?: string};

const get = async <T>(path: string, params?: object) => (await api.get<T>("/shopping/" + path, {params})).data;
const post = async <T>(path: string, body: object, timeout = 45000) =>
  (await api.post<T>("/shopping/" + path, body, {timeout})).data;

export const shopping = {
  settings: () => get<Settings>("settings"),
  saveSettings: (body: Pick<Settings, "daily_limit" | "reserve"> & {api_key?: string}) => post<Settings>("settings", body),
  check: () => post<Settings>("check", {}),
  tasks: () => get<TaskList>("tasks"),
  save: (task: Draft) => post<Task>("tasks", task),
  questions: (task: Draft) => post<{questions: Question[]}>("questions", task, 300000),
  run: (body: Start) => post<Run>("run", body),
  stop: (run_id: string) => post<Run>("stop", {run_id}),
  change: (body: Pick<Change, "before" | "after" | "changed"> & {task_id: string}) => post("changes", body),
  analyze: (task_id: string) => post<{report: string}>("analyze", {task_id}, 300000),
  board: (params: Query) => get<Board>("board", params),
  sample: (id: string) => get<Detail>("samples/" + encodeURIComponent(id)),
};
