import { contextFetch as fetch } from "./sessionContext";
import { saved, removed } from "./historyReceipt";

export type PlaybookMode = "keyword" | "asin";

export interface HistoryEntry {
  id: string;
  version?: string;
  expected_version?: string;
  mode: PlaybookMode;
  query: string;
  marketplace: string;
  price: string;
  cost: string;
  provider: string;
  data_source: string;
  elapsed_s: number;
  ts: number;
  report: string;
}

export async function fetchHistory(): Promise<HistoryEntry[]> {
  const r = await fetch("/api/playbook/history", { credentials: "include" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function saveHistoryEntry(entry: HistoryEntry) {
  return saved(await fetch("/api/playbook/history", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(entry),
  }));
}

export async function deleteHistoryEntry(id: string, version?: string): Promise<void> {
  return removed(await fetch(`/api/playbook/history/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: { "X-Ops-History": version || "missing" },
    credentials: "include",
  }));
}

export async function clearHistory(rows: readonly HistoryEntry[]): Promise<void> {
  const versions = rows.map(row => row.version || "missing").join(",") || "-";
  return removed(await fetch("/api/playbook/history", {
    method: "DELETE", credentials: "include", headers: { "X-Ops-History": versions },
  }));
}

export interface PlaybookReq {
  mode: PlaybookMode;
  query: string;
  marketplace: string;
  price: string;
  cost: string;
  data_source: string;
  /** 交叉验证再比哪几家（空 = 只用 data_source 一家） */
  cross_sources?: string[];
  /** 写报告的智能体；"" = 跟随全局 */
  agent?: string;
}

export type SseEvent =
  | { type: "phase"; phase: string }
  | { type: "progress"; step: string; done: number; total: number }
  | { type: "attempt"; provider: string }
  | { type: "source"; requested: string; actual: string; label: string; cross?: string[] }
  | { type: "crosscheck"; phase: "start"; sources: string[] }
  | { type: "crosscheck"; phase: "source"; source: string; ok: boolean; error?: string | null }
  | { type: "crosscheck"; phase: "done"; counts: { agree: number; differ: number; diverge: number }; compared: number }
  | { type: "token"; text: string; provider: string }
  | { type: "warn"; detail: string }
  | { type: "error"; detail: string }
  | { type: "done"; provider: string; elapsed_s: number; data_source?: string; data_source_label?: string };

export function streamPlaybook(
  req: PlaybookReq,
  onEvent: (evt: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return fetch("/api/playbook/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(req),
    signal,
  }).then(async (resp) => {
    if (!resp.ok) {
      const text = await resp.text().catch(() => "");
      throw new Error(`HTTP ${resp.status}: ${text}`);
    }
    const reader = resp.body!.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() ?? "";
      for (const part of parts) {
        const line = part.trim();
        if (!line.startsWith("data:")) continue;
        const raw = line.slice(5).trim();
        try {
          onEvent(JSON.parse(raw) as SseEvent);
        } catch {
          // ignore malformed SSE
        }
      }
    }
  });
}
