/**
 * 任务台的纯计算：从轮次 / 服务端数据推出界面要显示的东西。
 *
 * 从 Console.tsx 拆出来（2026-12-09）：这些原来散在组件体和 JSX 里，没法单测，
 * 改一处要在 1700 行里找。这里不碰 React、不发请求，用例见 e2e/console-derive.mjs。
 */
import { aggregateStats, mergeStats, type ServerStats } from "../../../lib/turnStats";
import type { ConsoleFile } from "../../../api/consoleSessions";
import type { Turn, QueuedFollowUp } from "../consoleModel";
import type { Round } from "../../../components/console/ArtifactRail";

export type { Round };

/**
 * 产物归到哪一轮 —— 按时间，不按 id。
 *
 * 库里虽然记了 turn_id，但页面上的轮次 id 是前端自己生成的（uid()），
 * 恢复历史会话时更是重新缝出来的，两边对不上。而每一轮的结束时刻是有的：
 * 一个文件属于**第一个"结束时刻不早于它"的回答**。正在跑的那一轮没有
 * endedAt，于是刚写出来的文件自然落到它下面 —— 这正是最常见的那一幕：
 * 跑完当场就想把东西拿走。
 */
export function assignFilesToTurns(turns: Turn[], files: ConsoleFile[]): Map<string, ConsoleFile[]> {
  const map = new Map<string, ConsoleFile[]>();
  const answers = turns.filter((t) => t.role === "assistant");
  if (!answers.length || !files.length) return map;
  const last = answers[answers.length - 1];
  for (const f of [...files].sort((a, b) => a.last_seen - b.last_seen)) {
    const at = f.last_seen * 1000;
    // 3 秒宽容：落库时刻和轮次结束时刻来自不同的时钟读数，卡死会把
    // 收尾那一刻写出来的文件推到下一轮去。
    const owner = answers.find((t) => (t.endedAt ?? Infinity) + 3000 >= at) || last;
    const arr = map.get(owner.id);
    if (arr) arr.push(f); else map.set(owner.id, [f]);
  }
  return map;
}

/**
 * 统计条的数 = **服务端落盘的整会话累计** + **本次页面自己跑的那些轮**。
 *
 * 两边不能重叠：恢复出来的轮次身上没有计时/用量（那些数只在当时那个浏览器里
 * 存在过），把它们混进本地聚合只会让轮数和步数翻倍。所以本地只聚合 live 的轮，
 * 已落盘的那些由 serverStats 代表。
 *
 * 这条会话没有落盘的累计账（老会话、老 agent）时退回老算法（恢复出来的轮也算上），
 * 否则打开一条旧会话，统计条会从"几轮几步"直接变成空白。
 */
export function sessionStatsOf(turns: Turn[], serverStats: ServerStats | null) {
  const hasServer = !!serverStats && (serverStats.turns || 0) > 0;
  const live = aggregateStats(turns.filter((t) => t.role === "assistant" && (!hasServer || !t.restored)));
  return hasServer ? mergeStats(serverStats, live) : live;
}

/** 跟进建议：模型回的几行 → 最多 3 条、去编号、4~40 字。 */
export function parseFollowUpLines(text: string): string[] {
  return String(text || "")
    .split("\n")
    .map((s) => s.replace(/^[\s\-*•\d.、)]+/, "").trim())
    .filter((s) => s.length >= 4 && s.length <= 40)
    .slice(0, 3);
}

/** 把某张审批卡的决定改成 decision（undefined = 退回未决）。 */
export function withApprovalDecision(t: Turn, requestId: string, decision: string | undefined): Partial<Turn> {
  return {
    approvals: (t.approvals || []).map((a) => (a.req.request_id === requestId ? { ...a, decision } : a)),
  };
}

/** 「重新生成」要重发的那句：往回找**最近的**提问（一次提问常常对应好几个 assistant 轮次）。 */
export function previousQuestion(turns: Turn[], index: number): string | null {
  for (let i = index - 1; i >= 0; i--) {
    if (turns[i].role === "user") return turns[i].text;
  }
  return null;
}

/** 回退确认框的正文：会恢复哪些文件、哪些之后又被改过所以不动、哪些外部动作撤不回。 */
export function rewindConfirmMessage(restore: { path: string }[], untouched: { path: string }[]): string {
  const base = (p: string) => p.split(/[\\/]/).pop() || p;
  const list = (rows: { path: string }[]) =>
    rows.slice(0, 5).map((x) => base(x.path)).join("、") + (rows.length > 5 ? ` 等 ${rows.length} 个` : "");
  return "这句话和它后面的对话会删掉，这句话会放回输入框。"
    + (restore.length ? `\n\n这些文件恢复到当时的样子：${list(restore)}。` : "")
    + (untouched.length ? `\n\n这些文件之后又被改过，不会动：${list(untouched)}。` : "")
    + "\n\n已经发出去的邮件、改过的广告、工作台里的数据不会跟着撤销。";
}

/**
 * 一轮结束后还要当成下一轮发出去的追加指令：没被这一轮读到的那些。
 * 认领靠 agent 回的 id（`injected` 事件里的那个），不靠文本比对 —— 事件里的文本
 * 经过脱敏，可能和用户打的字不完全一样，比文本会漏认，漏认就是重复发一遍。
 */
export function leftoverFollowUps(queue: QueuedFollowUp[], turns: Turn[]): QueuedFollowUp[] {
  const consumed = new Set(turns.flatMap((t) => (t.injected || []).map((i) => i.id).filter(Boolean)));
  return queue.filter((q) => !q.agentId || !consumed.has(q.agentId));
}

/** 从盘上读回的待发队列里挑出还没在当前队列里的（按文本去重），重新编 id、一律算「排队」。 */
export function mergeRestoredQueue(cur: QueuedFollowUp[], saved: unknown, makeId: () => string): QueuedFollowUp[] {
  if (!Array.isArray(saved) || !saved.length) return cur;
  const seen = new Set(cur.map((q) => q.text));
  const back = saved
    .filter((q: any) => q && typeof q.text === "string" && q.text.trim() && !seen.has(q.text))
    .map((q: any) => ({ id: makeId(), text: q.text as string, state: "queued" as const }));
  return back.length ? [...cur, ...back] : cur;
}

/**
 * 外部智能体（Claude Code / Codex …）跑的会话：ops 自己存，id 以 `ext-` 开头。
 * 它们没有文件快照，「回到这里」那种按轮回退做不了，按钮就不摆出来。
 */
export function isExternalSession(sessionId: string | null | undefined): boolean {
  return String(sessionId || "").startsWith("ext-");
}


/**
 * 轮次 → 一问一答。存档恢复的会话里一问常常对应好几条 assistant（每次调工具前说的那段话
 * 各算一条）：以前右侧「报告」把它们全拼起来，一条会话数出 17 份「报告」，其实只问了两句。
 */
export function roundsOf(turns: Turn[]): Round[] {
  const out: Round[] = [];
  let cur: (Round & { _at?: number; _end?: number; _ms: number; _timed: boolean }) | null = null;
  const close = () => {
    if (!cur) return;
    const { _at, _end, _ms, _timed, ...r } = cur;
    r.ms = _timed ? _ms : (_at && _end && _end > _at ? _end - _at : undefined);
    out.push(r);
  };
  for (const t of turns) {
    if (t.role === "user") {
      close();
      cur = { n: out.length + 1, id: t.id, question: t.text, answer: "", steps: 0, running: false, failed: false,
              _at: t.at, _ms: 0, _timed: false };
      continue;
    }
    if (!cur) continue;                       // 开头没有提问的回答（老会话的开场白）不成一问
    if (t.text?.trim() && !t.failed) cur.answer = t.text;
    cur.steps += (t.steps || []).filter((s) => s.phase !== "note" && s.phase !== "plan").length;
    if (typeof t.elapsedMs === "number" && t.elapsedMs > 0) { cur._ms += t.elapsedMs; cur._timed = true; }
    if (t.endedAt) cur._end = t.endedAt;
    const m = t.metrics;
    if (cur.firstTokenMs === undefined && m && Number.isFinite(m.firstTokenAt) && Number.isFinite(m.startedAt)) {
      cur.firstTokenMs = Math.max(0, (m.firstTokenAt as number) - m.startedAt);
    }
    if (t.running) cur.running = true;
    if (t.failed || (!t.running && t.steps?.some(s => s.status !== "ok"))) cur.failed = true;
  }
  close();
  return out;
}
