import type { MissionSummary } from "../../../api/bots";
import type { ConsoleSessionRow } from "../../../api/consoleSessions";
import type { DeskOverview } from "../../../api/desk";
import type { InboxResult } from "../../../api/insights";

export type Scope = { admin: boolean; agents: boolean; user: string };
export type Settings = { enabled: boolean; system: boolean; progress: boolean; muted: string[] };
export type Notice = {
  id: string; href: string; kind: "attention" | "result" | "progress"; label: string;
  detail: string; node?: string;
};
export type Feed = "desk" | "inbox" | "bots" | "console";
type Active = Record<string, [number, number]>;
export type Cursor = { seen: string[]; at: number; active?: Active };
export const DAY = 86400000;
export const defaults: Settings = { enabled: false, system: false, progress: false, muted: [] };

// 每个浏览器、站点、账号独立。只保存本地偏好和事件编号，不保存标题、正文、审批内容或登录标记。
export function scopeKey(scope: Scope) {
  return "ivyea.device-alerts.v1:" + JSON.stringify([scope.user, scope.admin, scope.agents]);
}

const valid = (value: unknown): value is string => typeof value === "string" && /^[a-zA-Z0-9_:-]{1,160}$/.test(value);
export function safeTarget(href: unknown, scope: Scope): string {
  if (typeof href !== "string") return "/inbox";
  if (href === "/devices") return href;
  if (scope.admin && /^\/devices\?node=[\w-]+&task=[\w-]+$/.test(href)) return href;
  if (scope.agents && /^\/(?:approvals|bots\/[\w-]+(?:\?card=[\w-]+)?|console\?session=[\w-]+|automation\?step=[\w:-]+)$/.test(href)) return href;
  return "/inbox";
}

export function deskNotices(d: DeskOverview, now = Date.now()): Notice[] {
  const names = new Map(d.nodes.map(n => [n.id, n.name]));
  const list: Notice[] = [];
  for (const task of d.tasks) {
    const node = task.node_id;
    if (!valid(task.id) || !valid(node) || !names.has(node)) continue;
    const base = { node, href: "/devices?node=" + node + "&task=" + task.id,
      detail: (names.get(node) || "电脑") + " · " + task.title };
    const id = node + ":" + task.id + ":" + task.status;
    switch (task.status) {
      case "waiting_confirm":
        for (const c of d.confirms) {
          if (c.task_id === task.id && c.deadline * 1000 > now) {
            list.push({ ...base, id: id + ":" + c.id, kind: "attention", label: "电脑任务待确认" });
          }
        }
        break;
      case "running":
        list.push({ ...base, id, kind: "progress", label: "电脑已开始执行" });
        break;
      case "done":
        list.push({ ...base, id, kind: "result", label: "电脑任务已完成" });
        break;
      case "failed": case "expired": case "suspended": case "cancelled":
        list.push({ ...base, id, kind: "attention", label: ({
          failed: "电脑任务失败", expired: "电脑任务超时", suspended: "电脑任务待恢复", cancelled: "电脑任务已取消",
        })[task.status] });
    }
  }
  return list;
}

export function botNotices(missions: MissionSummary[]): Notice[] {
  const list: Notice[] = [];
  for (const m of missions.slice(0, 200)) {
    if (!valid(m.id)) continue;
    const base = { href: "/bots/" + m.id, detail: m.title };
    const id = m.id + ":" + m.status;
    if (m.status === "done" && !m.manager_busy && !m.running) {
      list.push({ ...base, id, kind: "result", label: "Bot 工作单已完成" });
    } else if (m.status === "failed") {
      list.push({ ...base, id, kind: "attention", label: "Bot 工作单失败" });
    } else if (m.status === "running" && m.progress?.total > 0 && !m.needs) {
      const count = m.progress.done || 0;
      list.push({ ...base, id: id + ":" + count, kind: "progress", label: "Bot 工作单进度 " + count + "/" + m.progress.total });
    }
  }
  return list;
}

// 收件箱已经按本人权限、已读和忽略过滤。电脑任务由带节点编号的快照负责，避免同一个确认提醒两次。
export function inboxNotices(inbox: InboxResult, scope: Scope): Notice[] {
  const list: Notice[] = [];
  for (const it of inbox.items) {
    if (it.read) continue;
    const id = it.reminder_key || it.id + ":" + it.ts;
    const base = { id, href: safeTarget(it.link, scope), detail: it.title };
    if (scope.agents && it.sticky && (it.kind === "approval" || it.kind === "bot")) {
      list.push({ ...base, kind: "attention", label: it.kind === "bot" ? "Bot 在等你处理" : "有新审批" });
    } else if (scope.agents && it.kind === "schedule") {
      list.push({ ...base, kind: it.level === "info" ? "result" : "attention", label: "定时任务有新结果" });
    } else if (scope.admin && it.sticky && it.kind === "ticket") {
      list.push({ ...base, kind: "attention", label: "有新工单" });
    }
  }
  return list;
}

// 仅「确实看过运行，后来同一会话明确停止且有新记录」算结束。列表缺页、旧响应、连接异常均不能推断成完成。
export function sessionChanges(rows: ConsoleSessionRow[], previous: Active = {}) {
  const active = new Map(Object.entries(previous));
  const items: Notice[] = [];
  for (const row of rows) {
    if (row.source !== "console" || !valid(row.id) || !Number.isFinite(row.updated)) continue;
    const last = active.get(row.id);
    if (last && (row.updated < last[0] || row.turns < last[1])) continue;
    if (row.running === true) active.set(row.id, [row.updated, row.turns]);
    if (last && row.running === false && (row.updated > last[0] || row.turns > last[1])) {
      active.delete(row.id);
      items.push({ id: row.id + ":" + row.updated, href: "/console?session=" + row.id,
        kind: "result", label: "任务台本轮已结束", detail: row.title });
    }
  }
  return { items, active: Object.fromEntries(Array.from(active).slice(-80)) as Active };
}

export function advance(cursor: Cursor | null, items: Notice[], settings: Settings, now: number) {
  const ready = cursor && now >= cursor.at && now - cursor.at <= DAY;
  const seen = new Set(ready ? cursor.seen : []);
  const fresh: Notice[] = [];
  for (const event of items) {
    if (ready && settings.enabled && !seen.has(event.id) &&
        (settings.progress || event.kind !== "progress") &&
        (!event.node || !settings.muted.includes(event.node))) fresh.push(event);
    seen.delete(event.id);
    seen.add(event.id);
  }
  return { fresh, next: { seen: [...seen].slice(-500), at: now } as Cursor };
}
