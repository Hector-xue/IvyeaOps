/** Bot 中控台的状态文案、颜色、白板分列。页面和侧栏共用这一份。 */
import type { CardStatus, MissionStatus, MissionSummary, MissionEvent } from "../../api/bots";

export type Tone = "neutral" | "good" | "warn" | "bad" | "info" | "brand";

export const CARD_STATUS: Record<CardStatus, { label: string; tone: Tone }> = {
  ready: { label: "待执行", tone: "neutral" },
  running: { label: "执行中", tone: "info" },
  review: { label: "待验收", tone: "brand" },
  needs_you: { label: "需要你", tone: "warn" },
  done: { label: "完成", tone: "good" },
  failed: { label: "失败", tone: "bad" },
  skipped: { label: "跳过", tone: "neutral" },
};

export const MISSION_STATUS: Record<MissionStatus, { label: string; tone: Tone }> = {
  planning: { label: "正在拆任务", tone: "info" },
  draft: { label: "待确认", tone: "brand" },
  running: { label: "进行中", tone: "info" },
  paused: { label: "已暂停", tone: "neutral" },
  needs_you: { label: "需要你", tone: "warn" },
  reporting: { label: "写汇报中", tone: "info" },
  done: { label: "已完成", tone: "good" },
  failed: { label: "没拆成", tone: "bad" },
  cancelled: { label: "已取消", tone: "neutral" },
};

// 名册中的是当前默认配置。优先展示该单最近的真实调度记录，兼容未记录结构化字段的旧工作单。
export function lastDispatch(events: MissionEvent[], stage: "讨论" | "拆解", leader?: string) {
  for (let n = events.length - 1; n >= 0; n--) {
    const e = events[n];
    if (e.kind !== "note" || e.card || !e.bot || (leader && e.bot !== leader)) continue;
    if (e.stage === stage) return { bot: e.bot, model: e.model, effort: e.effort };
    const old = e.text.match(/^(讨论|拆解) · .+? · (.+?) · 推理 ([^（]+)/);
    if (old?.[1] === stage) return { bot: e.bot, model: old[2], effort: old[3] };
  }
}

/** 总管问答和拟案共用 draft。只有拿到方案时才等待确认。 */
export function summaryStatus(m: MissionSummary): { label: string; tone: Tone } {
  if (m.manager_busy) return { label: "总管处理中", tone: "info" };
  if (m.manager_discussion) return m.error
    ? { label: "讨论中断", tone: "warn" } : { label: "对话", tone: "neutral" };
  return MISSION_STATUS[m.status];
}

/** 白板的列：「需要你」放最前面 —— 这是人唯一需要盯的一列。失败和跳过并成一列。 */
export const COLUMNS: { key: string; label: string; statuses: CardStatus[] }[] = [
  { key: "needs", label: "需要你", statuses: ["needs_you"] },
  { key: "ready", label: "待执行", statuses: ["ready"] },
  { key: "running", label: "执行中", statuses: ["running"] },
  { key: "review", label: "待验收", statuses: ["review"] },
  { key: "done", label: "完成", statuses: ["done"] },
  { key: "off", label: "失败 / 跳过", statuses: ["failed", "skipped"] },
];

/** 「需要你」的原因说人话（卡片上那条黄条的小标题）。 */
export const NEEDS_LABEL: Record<string, string> = {
  approve_write: "要写文件，等你批准",
  upstream_failed: "上游失败了",
  rework: "返工用尽还没通过",
  failed: "试了几次都没成",
  limit: "额度用完了",
  denied: "这一步会改东西",
  review: "没人能验收",
  no_bot: "没人能接",
  budget: "调用次数到上限",
  question: "它在问你",
  race_pick: "几家都交回了，等你挑",
  aborted: "你让它停下了",
  prompt: "派活前先给你看",
  ci: "PR 要处理",
};

/** 工作单是否「在动」：侧栏、监控墙上的活动标记。 */
export function isActive(s: MissionStatus): boolean {
  return s === "planning" || s === "running" || s === "reporting";
}

export function ago(ts: number | null | undefined): string {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

export function duration(from: number | null | undefined, to?: number | null): string {
  if (!from) return "";
  const s = Math.max(0, (to || Date.now() / 1000) - from);
  if (s < 60) return `${Math.round(s)} 秒`;
  if (s < 3600) return `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`;
  return `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`;
}

/** 插话之后怎么样了（后端 steer 返回的 how） */
export const STEER_HOW: Record<string, string> = {
  injected: "已送进正在跑的这一轮",
  restarted: "它停下了，带着这句重新做",
  noted: "记在卡上了，下次做时带上",
  handed: "已经转过去了，接手的带着已写的部分接着做",
};

const REQUESTED_KIND: Record<string, string> = {
  feishu: "飞书", webhook: "Webhook", schedule: "定时", github: "GitHub", bitable: "飞书多维表格",
  patrol: "巡视", console: "任务台", manual: "手动",
};

/** 「谁要的」一句话：「飞书 · 张三」（ADR-0084） */
export function requestedByText(rb: { kind: string; name: string; id?: string }): string {
  return `应 ${REQUESTED_KIND[rb.kind] || rb.kind} · ${rb.name || rb.id || ""} 要求`;
}

/** 时间戳 → 「14:30」（今天）/「12 月 17 日 09:00」 */
export function clockText(ts: number): string {
  const d = new Date(ts * 1000);
  const now = new Date();
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === now.toDateString() ? hm : `${d.getMonth() + 1} 月 ${d.getDate()} 日 ${hm}`;
}
