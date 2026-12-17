/** 额度面板的纯函数：剩余档位、倒计时文字。 */
import type { QuotaBalance, QuotaProvider, QuotaTariff, QuotaWindow } from "../../api/quota";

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

/** 「刚撞过」：额度接口显示有余量、真跑却被拦了的那一次。「12:09 真跑时撞上了免费档短时限流 · 约 12:11 恢复」 */
export function hitText(p: QuotaProvider): string {
  const h = p.hit;
  if (!h) return "";
  const hm = (ts: number) => clock(ts).slice(6);
  return `${hm(h.at)} 真跑时${h.what}` + (h.until ? ` · 约 ${hm(h.until)} 恢复` : "");
}

export function ago(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return "还没读过";
  const s = Math.max(0, Math.round(now - ts));
  return s < 60 ? "刚刚" : s < 3600 ? `${Math.floor(s / 60)} 分钟前` : s < 86400 ? `${Math.floor(s / 3600)} 小时前` : `${Math.floor(s / 86400)} 天前`;
}

/** 显示一律用「已用」（和各家官方页面一致）；剩余只用来分档和提醒。 */
export function usedText(w: { used_pct: number }): string {
  const u = Math.max(0, Math.min(100, w.used_pct));
  return `${u.toFixed(u % 1 && u < 10 ? 1 : 0)}%`;
}

/**
 * 5 小时那一档（会话窗口）。后端窗口键是稳定契约：`session` / `session:<范围>` = 5 小时，`weekly…` = 本周。
 * 一家可能有多个会话窗口（分模型），取用得最多的那个。
 */
export function sessionWindow(ws: QuotaWindow[]): QuotaWindow | null {
  return ws.filter((w) => w.key === "session" || w.key.startsWith("session:"))
    .reduce<QuotaWindow | null>((a, w) => (!a || w.used_pct > a.used_pct ? w : a), null);
}

/** 本周那一档里用得最多的。 */
export function weeklyWindow(ws: QuotaWindow[]): QuotaWindow | null {
  return ws.filter((w) => w.key === "weekly" || w.key.startsWith("weekly:"))
    .reduce<QuotaWindow | null>((a, w) => (!a || w.used_pct > a.used_pct ? w : a), null);
}

/** 一个账号卡上列哪几个窗口：管整个号的（键名不带「:」：5 小时、本周、Codex 免费版的 30 天……），按 5 小时、本周、其他排；
 *  一个都没有（Antigravity 全按模型分组）就列最紧的两个。和后端 cli_accounts/policy.usable_left 是同一条规矩。
 *  以前只认 5 小时 / 本周，免费版 Codex 的 30 天窗口用到 100% 也显示成「没读到额度」（2026-12-15）。 */
export function accountWindows(ws: QuotaWindow[]): QuotaWindow[] {
  const whole = ws.filter((w) => !w.key.includes(":"));
  if (!whole.length) return [...ws].sort((a, b) => a.left_pct - b.left_pct).slice(0, 2);
  const rank = (w: QuotaWindow) => (w.key === "session" ? 0 : w.key === "weekly" ? 1 : 2);
  return [...whole].sort((a, b) => rank(a) - rank(b));
}

/** 窗口在小卡上的短名：5 小时 / 本周，其他照它自己的名字。 */
export function windowShort(w: QuotaWindow): string {
  return w.key === "session" ? "5 小时" : w.key === "weekly" ? "本周" : w.label;
}

/** 最紧的那个窗口（剩余最少）——仪表盘显示它。 */
export function tightest(ws: QuotaWindow[]): QuotaWindow | null {
  return ws.reduce<QuotaWindow | null>((a, w) => (!a || w.left_pct < a.left_pct ? w : a), null);
}

// ── 排序、浮标显示谁、余额、分时计价（2026-12-15）─────────────────────────────


/** 这一家能不能接着用：订阅还有额度，或者按量计费的余额还能调用。 */
export function usable(p: QuotaProvider): boolean {
  if (p.status === "ok") return p.windows.length > 0 && (p.left_pct ?? 0) > 0;
  if (p.status === "no_quota") return p.balance_ok !== false && (p.balance?.length ? p.balance.some((b) => b.total > 0) : false);
  return false;
}

/** 没装、没配的不显示（不是问题，只是没有）。 */
export function hidden(p: QuotaProvider): boolean {
  return p.status === "off" || (p.status === "error" && p.error_kind === "not_installed");
}

/** 列表顺序：能用的在最前（在用的那家打头）→ 读到了但用完了 → 没有订阅窗口 / 还没读 → 没登录、登录失效、读不到的沉底。
 *  组内保持后端给的顺序（稳定，不会每次刷新跳来跳去）。 */
export function rankProviders(ps: QuotaProvider[]): QuotaProvider[] {
  const group = (p: QuotaProvider) => (usable(p) ? (p.in_use ? 0 : 1)
    : p.status === "ok" || (p.status === "no_quota" && p.balance?.length) ? 2
    : p.status === "error" ? 4 : 3);
  return ps.filter((p) => !hidden(p)).map((p, i) => ({ p, i, g: group(p) }))
    .sort((a, b) => a.g - b.g || a.i - b.i).map((x) => x.p);
}

/** 浮标上显示哪一家：全局智能体在用、而且还有额度的那家优先；否则是还有额度的几家里最紧的那家
 *  （提醒你快用完的是正在消耗的）；都没额度了才显示用完的那家。
 *  以前只取「剩余最少」，用完的 Antigravity 会一直霸着浮标，有额度的 Claude 反而看不到（2026-12-15）。 */
export function pickChip(ps: QuotaProvider[]): QuotaProvider | null {
  const subs = ps.filter((p) => p.status === "ok" && p.windows.length);
  const tight = (xs: QuotaProvider[]) => [...xs].sort((a, b) => (a.left_pct ?? 101) - (b.left_pct ?? 101))[0] || null;
  const live = subs.filter(usable);
  return live.find((p) => p.in_use) || tight(live) || tight(subs);
}

const SYMBOL: Record<string, string> = { CNY: "¥", USD: "$", EUR: "€" };

export function money(b: QuotaBalance): string {
  const sym = SYMBOL[b.currency];
  return sym ? `${sym}${b.total.toFixed(2)}` : `${b.total.toFixed(2)} ${b.currency}`;
}

/** 分时计价：现在是不是高峰、下一次切换的时刻（秒）。和后端 quota/tariff.period_at 同一算法。 */
export function tariffAt(t: QuotaTariff, now = Date.now() / 1000): { peak: boolean; until: number } {
  const off = (t.tz_offset_h || 0) * 3600;
  const days = new Set(t.weekdays || []);
  const spans = [...(t.peak || [])].sort((a, b) => a[0] - b[0]);
  const local = now + off;
  const day0 = local - (((local % 86400) + 86400) % 86400);
  for (let d = 0; d < 8; d++) {
    const start = day0 + d * 86400;
    const wd = ((Math.floor(start / 86400) + 3) % 7 + 7) % 7;   // 1970-01-01 是周四（=3），周一 = 0
    if (!days.has(wd)) continue;
    for (const [a, b] of spans) {
      const s = start + a * 60, e = start + b * 60;
      if (s <= local && local < e) return { peak: true, until: e - off };
      if (local < s) return { peak: false, until: s - off };
    }
  }
  return { peak: false, until: now + 7 * 86400 };
}

const WD = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

/** 「12:00」「明天 09:00」「周一 09:00」（按看的人本机时间）。 */
export function whenLocal(ts: number, now = Date.now() / 1000): string {
  const d = new Date(ts * 1000), n = new Date(now * 1000);
  const p = (x: number) => String(x).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
    - new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime()) / 86400000);
  return days === 0 ? hm : days === 1 ? `明天 ${hm}` : `${WD[d.getDay()]} ${hm}`;
}

/** 一句话：「空闲时段（半价）· 周一 09:00 转高峰」。 */
export function tariffText(t: QuotaTariff, now = Date.now() / 1000): { peak: boolean; text: string } {
  const r = tariffAt(t, now);
  const name = r.peak ? `${t.peak_label}时段` : `${t.off_label}时段${t.off_note ? `（${t.off_note}）` : ""}`;
  return { peak: r.peak, text: `${name} · ${whenLocal(r.until, now)} 转${r.peak ? t.off_label : t.peak_label}` };
}

/** 一行说清是哪种问题（细节在悬停提示 / 卡片正文里）：浮标和服务器监控的额度卡共用，别各写一份。 */
export function shortWhy(p: QuotaProvider): string {
  switch (p.error_kind) {
    case "not_logged_in": return "没登录";
    case "auth_expired": return "登录失效";
    case "bad_key": return "Key 失效";
    case "timeout": return "没回答";
    case "unsupported": return "版本读不了额度";
    case "network": return "连不上";
    default: return "读不到";
  }
}

/** 额度预估一句话（ADR-0084）：「照现在的用法 约 14:30 用完，重置前不够」。没有预估返回空串。 */
export function forecastText(w: Pick<QuotaWindow, "forecast" | "used_pct">, now = Date.now() / 1000): string {
  const f = w.forecast;
  if (!f || w.used_pct >= 100) return "";
  const left = f.exhaust_at - now;
  if (left <= 0) return "";
  if (f.enough === true) return `照现在的用法（每小时约 ${f.rate_per_h.toFixed(0)}%），重置前够用`;
  const h = Math.floor(left / 3600), m = Math.floor((left % 3600) / 60);
  const span = h >= 24 ? `${Math.floor(h / 24)} 天后` : h ? `${h} 小时 ${m} 分后` : `${Math.max(1, m)} 分钟后`;
  return `照现在的用法约 ${span}用完（${clock(f.exhaust_at).slice(6)}）${f.enough === false ? "，重置前不够" : ""}`;
}
