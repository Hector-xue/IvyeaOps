/** 额度面板的纯函数：剩余档位、倒计时文字。 */
import type { QuotaWindow } from "../../api/quota";

export type Level = "ok" | "warn" | "bad";

/** 按用户设的提醒阈值分档：跌进最低一档 = bad，跌进其余档 = warn。 */
export function levelOf(left: number | null | undefined, thresholds: number[]): Level {
  if (left == null) return "ok";
  const sorted = [...thresholds].sort((a, b) => a - b);
  if (sorted.length && left <= sorted[0]) return "bad";
  if (sorted.length && left <= sorted[sorted.length - 1]) return "warn";
  return "ok";
}

/** 「6 天 4 小时后重置」「38 分钟后重置」；时间已过 = 「等下一次刷新」。 */
export function resetIn(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return "重置时间没读到";
  const s = Math.round(ts - now);
  if (s <= 0) return "已到重置时间，等下一次刷新";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return (d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : `${Math.max(1, m)} 分钟`) + "后重置";
}

export function clock(ts: number | null | undefined): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export function ago(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return "还没读过";
  const s = Math.max(0, Math.round(now - ts));
  return s < 60 ? "刚刚" : s < 3600 ? `${Math.floor(s / 60)} 分钟前` : s < 86400 ? `${Math.floor(s / 3600)} 小时前` : `${Math.floor(s / 86400)} 天前`;
}

/** 最紧的那个窗口（剩余最少）——仪表盘显示它。 */
export function tightest(ws: QuotaWindow[]): QuotaWindow | null {
  return ws.reduce<QuotaWindow | null>((a, w) => (!a || w.left_pct < a.left_pct ? w : a), null);
}
