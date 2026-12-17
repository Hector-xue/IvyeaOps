/**
 * 工作单页（流程 / 并排 / 右栏 / 白板）共用的纯计算。不碰 React、不发请求。
 */
import type { Mission, MissionCard, TraceStep } from "../../../api/bots";
import { NEEDS_LABEL, duration } from "../labels";

export type Tone = "" | "warn" | "bad" | "good" | "info";

/** 这张卡的步骤：跑着看内存里的实时记录，停了看落进卡片的那份 */
export function cardTrace(m: Mission, c: MissionCard): TraceStep[] {
  const live = m.live[c.id]?.trace;
  return (live && live.length ? live : c.trace) || [];
}

export function isRunning(c: MissionCard): boolean {
  return c.status === "running" || c.status === "review";
}

/** 「15:41」 */
export function clock(ts: number | null | undefined): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** 卡片下面那行时间：「15:43 · 完成 · 2 分 14 秒」/「15:41 开始 · 已 3 分 2 秒」 */
export function timeLine(c: MissionCard): string {
  if (!c.started_at) return "";
  if (isRunning(c)) return `${clock(c.started_at)} 开始 · 已 ${duration(c.started_at)}`;
  if (c.finished_at && c.finished_at >= c.started_at) {
    const verb = c.status === "done" ? "完成" : c.status === "failed" ? "失败" : "交回";
    return `${clock(c.finished_at)} · ${verb} · ${duration(c.started_at, c.finished_at)}`;
  }
  return clock(c.started_at);
}

/**
 * 卡片「此刻」一行和它的语气：在干什么 / 卡在哪 / 等谁。白板卡片和流程视图共用这一份。
 */
export function cardLine(m: Mission, c: MissionCard): { text: string; tone: Tone } {
  const live = m.live[c.id];
  const byId = (id: string) => m.cards.find((x) => x.id === id);
  const lastReview = c.reviews[c.reviews.length - 1];
  const asks = live?.asks?.length || 0;
  if (c.status === "running" && asks) return { text: `等你批准：${live!.asks![0].title}`, tone: "warn" };
  if (c.status === "running") {
    const tr = cardTrace(m, c);
    const last = tr[tr.length - 1];
    return { text: last ? `${last.label} ${last.target}`.trim() : live?.step || c.last_step || "开始了…", tone: "info" };
  }
  if (c.status === "review") return { text: live?.step || "等验收", tone: "info" };
  if (c.status === "needs_you") return { text: NEEDS_LABEL[c.needs?.kind || ""] || c.needs?.text || "等你处理", tone: "warn" };
  if (c.status === "done") {
    return { text: lastReview ? (lastReview.by === "you" ? "你判定通过" : `验收通过：${lastReview.reason}`) : "完成", tone: "good" };
  }
  if (c.status === "failed") return { text: c.needs?.text || c.last_step || "失败", tone: "bad" };
  if (c.status === "skipped") return { text: "跳过了", tone: "" };
  const waiting = c.deps.map(byId).filter((d) => d && d.status !== "done" && d.status !== "skipped") as MissionCard[];
  if (waiting.length) return { text: `等「${waiting.map((w) => w.title).join("」「")}」`, tone: "" };
  if (c.write && !c.write_ok) return { text: "要写文件，开始前会问你", tone: "" };
  if (lastReview && !lastReview.pass) return { text: `返工：${lastReview.reason}`, tone: "warn" };
  // 引擎被别的工作单占着：说清在等谁，不然「排队中」一直不动看着像卡死了
  const queued = m.queued?.[c.id];
  if (queued) return { text: `排队 · 等 ${queued} 做完别的工作单`, tone: "info" };
  return { text: "排队中", tone: "" };
}

/** 依赖分层：没有依赖的在第 0 层，等第 0 层的在第 1 层……（委派图按它分批） */
export function layers(cards: MissionCard[]): Map<string, number> {
  const by = new Map(cards.map((c) => [c.id, c]));
  const depth = new Map<string, number>();
  const visit = (c: MissionCard, seen: Set<string>): number => {
    if (depth.has(c.id)) return depth.get(c.id)!;
    if (seen.has(c.id)) return 0;                     // 成环兜底（后端已清过，这里不死循环）
    seen.add(c.id);
    const ups = c.deps.map((d) => by.get(d)).filter(Boolean) as MissionCard[];
    const d = ups.length ? Math.max(...ups.map((u) => visit(u, seen) + 1)) : 0;
    depth.set(c.id, d);
    return d;
  };
  cards.forEach((c) => visit(c, new Set()));
  return depth;
}

export type FileChange = { card: MissionCard; path: string; add: number; del: number };

/** 全单的代码改动（来自各卡的 git 记录，是真 diff 的统计，不是步骤里估的） */
export function changes(m: Mission): { files: FileChange[]; add: number; del: number } {
  const files: FileChange[] = [];
  for (const c of m.cards) for (const f of c.git?.files || []) files.push({ card: c, path: f.path, add: f.add, del: f.del });
  return { files, add: files.reduce((n, f) => n + f.add, 0), del: files.reduce((n, f) => n + f.del, 0) };
}

/** 全单的产出文件（不含「结果.md / 结果.json」：那就是卡片正文，看卡片就行） */
export function outputs(m: Mission) {
  const internal = new Set(["结果.md", "结果.json"]);
  return m.cards.flatMap((c) => c.outputs.filter((o) => !internal.has(o.rel)).map((o) => ({ card: c, out: o })));
}

/** 改动合计（步骤里的编辑行数，给没有 git 的卡在卡片头上用） */
export function traceTotals(tr: TraceStep[]): { files: number; add: number; del: number } {
  const files = new Set(tr.filter((s) => (s.verb === "edit" || s.verb === "write") && s.target).map((s) => s.target));
  return { files: files.size, add: tr.reduce((n, s) => n + (s.add || 0), 0), del: tr.reduce((n, s) => n + (s.del || 0), 0) };
}
