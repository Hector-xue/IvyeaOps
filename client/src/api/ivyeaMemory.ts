// ivyea-agent 记忆管理：条目、历史、待确认、统计、核心块与情节检索。
import { api } from "./client";

/**
 * 「这条记忆跟我问的没关系」。
 *
 * 每轮回忆了哪几条本来就画在活动行里，顺手点一下的成本几乎为零 —— 这是误召唯一
 * 可持续的发现渠道（靠人翻日志找误召不可能长期做下去）。agent 收到后会扣掉那次
 * 不该记的命中，并按次数在遗忘打分里给它降权。
 */
export async function ivyeaMemoryIrrelevant(key: string) {
  const { data } = await api.post<{ ok: boolean; error?: string }>(
    "/ivyea-agent/memory/irrelevant", { key }, { timeout: 15000 });
  return data;
}

export type MemoryEntry = {
  name: string;
  category: string;
  description?: string;
  keywords?: string;
  links?: string;
  created?: string;
  updated?: string;
  body?: string;
  scope?: string;
  valid?: boolean;
  valid_from?: string;
  valid_until?: string;
  /** 谁写的：user=你亲口说的 / manual=手写文件 / reflection=agent 推断的 */
  source?: string;
  confidence?: number;
  evidence?: string;
  /** 置信度低于"不确定线"，界面上必须标出来 —— 推断和你说过的话不能混为一谈 */
  uncertain?: boolean;
  /** 遗忘打分：in_index=false 表示它已退出常驻索引，但仍可被检索到 */
  decay?: { score?: number; in_index?: boolean };
  history_count?: number;
  backlinks?: string[];
  sightings?: number;
  promote_after?: number;
};

export type MemoryStats = {
  ok: boolean;
  store: { total: number; by_category: Record<string, number>; dir: string; index_chars: number };
  core: Record<string, { file: string; exists: boolean; chars: number; limit: number; crowded: boolean }>;
  reflect: { auto: boolean; last_reflect: string; pending_episodes: number; threshold: number; ready: boolean };
  episodes: { indexed?: number; tokenized?: number; db?: string };
  running?: boolean;
};

export async function ivyeaMemoryList(scope = "") {
  const { data } = await api.get<{ ok: boolean; entries: MemoryEntry[]; total: number }>(
    "/ivyea-agent/memory/list", { params: { scope } },
  );
  return data;
}

export async function ivyeaMemoryGet(name: string, category = "") {
  const { data } = await api.get<{ ok: boolean; entry?: MemoryEntry; message?: string }>(
    "/ivyea-agent/memory/get", { params: { name, category } },
  );
  return data;
}

export async function ivyeaMemoryHistory(name: string, category = "") {
  const { data } = await api.get<{ ok: boolean; versions: MemoryEntry[]; total: number }>(
    "/ivyea-agent/memory/history", { params: { name, category } },
  );
  return data;
}

export async function ivyeaMemoryPending() {
  const { data } = await api.get<{ ok: boolean; pending: MemoryEntry[]; total: number }>(
    "/ivyea-agent/memory/pending",
  );
  return data;
}

export async function ivyeaMemoryStats() {
  const { data } = await api.get<MemoryStats>("/ivyea-agent/memory/stats");
  return data;
}

export async function ivyeaMemoryCore(block = "") {
  const { data } = await api.get<{
    ok: boolean; limit: number;
    blocks?: { block: string; file: string; hint: string; text: string }[];
    block?: string; text?: string;
  }>("/ivyea-agent/memory/core", { params: { block } });
  return data;
}

export async function ivyeaMemoryEpisodes(query: string, limit = 30) {
  const { data } = await api.get<{ ok: boolean; episodes: { text: string; ts: number }[] }>(
    "/ivyea-agent/memory/episodes", { params: { query, limit } },
  );
  return data;
}

export async function ivyeaMemoryWrite(body: Partial<MemoryEntry> & { operation: string }) {
  const { data } = await api.post<{ ok: boolean; message?: string }>(
    "/ivyea-agent/memory/write", body,
  );
  return data;
}

export async function ivyeaMemoryDecide(name: string, action: "confirm" | "reject") {
  const { data } = await api.post<{ ok: boolean; message?: string }>(
    `/ivyea-agent/memory/${action}`, { name },
  );
  return data;
}

export async function ivyeaMemoryCoreWrite(body: {
  block: string; operation: string; content?: string; old?: string;
}) {
  const { data } = await api.post<{ ok: boolean; message?: string; drift?: boolean }>(
    "/ivyea-agent/memory/core", body,
  );
  return data;
}

export async function ivyeaMemoryReflect() {
  const { data } = await api.post<{ ok: boolean; started: boolean; message?: string }>(
    "/ivyea-agent/memory/reflect", {},
  );
  return data;
}
