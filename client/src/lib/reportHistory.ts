/**
 * 报告页历史记录的纯计算（components/ReportHistory 用）：一行长什么样、怎么筛、怎么按天分组、时间怎么写。
 *
 * 各页（市场调研 / 打法推荐 / 关键词策略）只把自己的记录整理成 HistoryRow，条目怎么画、怎么分组都在这里和组件里，
 * 不再三页各写一份 JSX。单测：e2e/report-history-lib.mjs。
 */

export type HistoryTone = "live" | "good" | "warn" | "bad" | "muted" | "plain";

export interface HistoryRow {
  key: string;
  /** 词 / ASIN：决定左边的小标签和「词 / ASIN」筛选；都不是（比如广告报告文件）就不给，用 badge */
  mode?: "keyword" | "asin";
  /** 自定义小标签（SP / SB / SD …），不给就按 mode 写「词」「ASIN」 */
  badge?: string;
  title: string;
  /** 站点代码（US / DE …），没有就不显示国旗 */
  site?: string;
  /** 结论或状态：「在涨」「失败」「生成中」；title = 悬停说明（失败原因） */
  status?: { label: string; tone: HistoryTone; title?: string };
  /** 醒目的一个数（选品的「总分 69」），放在第二行最右 */
  metric?: { label: string; value: string; tone?: HistoryTone };
  /** 勾选（选品分析勾 2~3 份并排对比） */
  select?: { checked: boolean; disabled: boolean; label: string; onToggle: () => void };
  /** 次要信息：价格、花费、智能体、数据源、用时 —— 一行写不下省略 */
  facts: string[];
  /** 毫秒 */
  ts: number;
  /** 正在看的这一份 */
  active?: boolean;
  /** 还在跑：不能删 */
  live?: boolean;
  onOpen: () => void;
  onDelete?: () => void;
}

export type ModeFilter = "all" | "keyword" | "asin";

/** 统一报告任务的状态 → 一行的状态标记。结论（verdict）优先，没有就写跑到哪了。 */
export function jobStatus(status: string, verdict?: { label: string; tone: string } | null): { label: string; tone: HistoryTone } {
  if (status === "queued" || status === "running") return { label: "生成中", tone: "live" };
  if (status === "failed") return { label: "失败", tone: "bad" };
  if (status !== "done") return { label: "已停止", tone: "muted" };
  if (!verdict) return { label: "已完成", tone: "plain" };
  const tone = (["good", "warn", "bad", "muted"] as const).find((t) => t === verdict.tone) || "plain";
  return { label: verdict.label, tone };
}

/** 后台任务（审计、广告诊断）的状态 → 一行的状态标记 */
export function taskStatus(status: string): { label: string; tone: HistoryTone } {
  const map: Record<string, { label: string; tone: HistoryTone }> = {
    queued: { label: "排队", tone: "live" }, running: { label: "运行中", tone: "live" },
    done: { label: "完成", tone: "plain" }, failed: { label: "失败", tone: "bad" },
    cancelled: { label: "已取消", tone: "muted" }, uploaded: { label: "待启动", tone: "muted" },
  };
  return map[status] || { label: status, tone: "plain" };
}

/** 分步任务的进度：「评估中 3/9」（完成、部分取到、没取到、出错、跳过都算走过了） */
export function stepProgress(label: string, steps: { status: string }[]): { label: string; tone: HistoryTone } {
  const done = steps.filter((s) => s.status !== "pending" && s.status !== "running").length;
  return { label: steps.length ? `${label} ${done}/${steps.length}` : label, tone: "live" };
}

/** 失败 / 已取消的份数（「清空失败」用） */
export function failedCount(statuses: string[]): number {
  return statuses.filter((s) => s === "failed" || s === "cancelled").length;
}

/** 按搜索词（标题、站点、次要信息里任一处，不分大小写）和「词 / ASIN」筛 */
export function filterRows(rows: HistoryRow[], q: string, mode: ModeFilter): HistoryRow[] {
  const needle = q.trim().toLowerCase();
  return rows.filter((r) => (mode === "all" || r.mode === mode)
    && (!needle || [r.title, r.site || "", r.badge || "", r.status?.label || "", ...r.facts].some((s) => s.toLowerCase().includes(needle))));
}

const DAY = 86_400_000;

function startOfDay(ms: number): number {
  const d = new Date(ms);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** 今天 / 昨天 / 近 7 天 / 近 30 天 / 更早；组内保持传进来的顺序（各页已经按时间倒序） */
export function groupRows(rows: HistoryRow[], now = Date.now()): { label: string; rows: HistoryRow[] }[] {
  const today = startOfDay(now);
  const buckets: [string, (ts: number) => boolean][] = [
    ["今天", (ts) => ts >= today],
    ["昨天", (ts) => ts >= today - DAY],
    ["近 7 天", (ts) => ts >= today - 6 * DAY],
    ["近 30 天", (ts) => ts >= today - 29 * DAY],
    ["更早", () => true],
  ];
  const out = buckets.map(([label]) => ({ label, rows: [] as HistoryRow[] }));
  for (const r of rows) out[buckets.findIndex(([, hit]) => hit(r.ts))].rows.push(r);
  return out.filter((g) => g.rows.length);
}

const pad = (n: number) => String(n).padStart(2, "0");

/**
 * 一小时内「刚刚 / N 分钟前」，今天写钟点，昨天写钟点（grouped=false 时前面带「昨天」——没有组标题说是哪天），
 * 再早写日期，跨年带年份。
 */
export function timeLabel(ts: number, now = Date.now(), grouped = true): string {
  const diff = now - ts;
  if (diff >= 0 && diff < 60_000) return "刚刚";
  if (diff >= 0 && diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  const d = new Date(ts);
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (ts >= startOfDay(now)) return hm;
  if (ts >= startOfDay(now) - DAY) return grouped ? hm : `昨天 ${hm}`;
  const md = `${d.getMonth() + 1}/${d.getDate()}`;
  return d.getFullYear() === new Date(now).getFullYear() ? md : `${d.getFullYear()}/${md}`;
}
