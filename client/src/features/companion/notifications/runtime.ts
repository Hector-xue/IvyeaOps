import { currentContext } from "../../../api/sessionContext";
import { deskOverview, type DeskOverview } from "../../../api/desk";
import { fetchInbox, type InboxResult } from "../../../api/insights";
import { listMissions } from "../../../api/bots";
import { consoleSessions, CONSOLE_SESSIONS_CHANGED } from "../../../api/consoleSessions";
import { advance, botNotices, DAY, defaults, deskNotices, inboxNotices, safeTarget, scopeKey, sessionChanges,
  type Cursor, type Feed, type Notice, type Scope, type Settings } from "./events";

export const CHANGE = "ivyea:device-alerts";
const feeds: Feed[] = ["inbox", "bots", "console", "desk"];
const deskListeners = new Set<(d: DeskOverview, user: string) => void>();
const inboxListeners = new Set<(d: InboxResult, user: string) => void>();
export function publishDeskSnapshot(d: DeskOverview, username: string) {
  deskListeners.forEach(fn => fn(d, username));
}
export function publishInboxSnapshot(d: InboxResult, username: string) {
  inboxListeners.forEach(fn => fn(d, username));
}

function read<T>(key: string, fallback: T): T {
  try { return JSON.parse(localStorage.getItem(key) || "null") ?? fallback; }
  catch { return fallback; }
}

export function preferences(key: string): Settings {
  const saved = read(key, defaults);
  return { enabled: saved.enabled === true, system: saved.system === true, progress: saved.progress === true,
    muted: Array.isArray(saved.muted) ? saved.muted : [] };
}

export function save(key: string, settings: Settings) {
  if (!settings.enabled || !preferences(key).enabled) {
    for (const feed of feeds) localStorage.removeItem(key + ":" + feed);
    localStorage.removeItem(key + ":tickets");
  }
  localStorage.setItem(key, JSON.stringify(settings));
  window.dispatchEvent(new Event(CHANGE));
}

// 系统弹窗不显示电脑名、任务标题或会话内容。随机票号只能在本机、当前登录账号下解析为站内路径。
type Ticket = { ticket: string; href: string; at: number };
export function takeLink(scope: Scope, ticket: string) {
  const key = scopeKey(scope) + ":tickets";
  const data = read<Ticket[]>(key, []);
  const found = data.find(t => t.ticket === ticket && Date.now() - t.at < DAY);
  if (!found) return "/inbox";
  localStorage.setItem(key, JSON.stringify(data.filter(t => t !== found)));
  return safeTarget(found.href, scope);
}

export async function systemAlert(scope: Scope, item?: Notice) {
  if (!("Notification" in window) || Notification.permission !== "granted") return false;
  try {
    const registration = await navigator.serviceWorker.getRegistration();
    if (!registration?.active || !registration.showNotification) return false;
    currentContext();
    const key = scopeKey(scope);
    if (item && !(preferences(key).enabled && preferences(key).system)) return false;
    const ticket = crypto.getRandomValues(new Uint32Array(4)).join("-");
    const prior = read<Ticket[]>(key + ":tickets", []).filter(t => Date.now() - t.at < DAY);
    const href = item ? safeTarget(item.href, scope) : "/devices";
    localStorage.setItem(key + ":tickets", JSON.stringify([...prior.slice(-19), {ticket, href, at: Date.now()}]));
    await registration.showNotification("IvyeaOps", {
      body: item?.label || "本机提醒已就绪", icon: "/pwa-192.png", data: { ticket },
      tag: "ivyea-" + (item?.kind || "test"),
    });
    return true;
  } catch { return false; }
}

// MainLayout 与设备页发布的成功快照优先。仅启用后才补拉，跨标签页共享游标和请求间隔。
export function start(scope: Scope, show: (item: Notice) => void) {
  const key = scopeKey(scope);
  const busy = new Set<Feed>();
  let alive = true;
  let pending: Notice[] = [];
  let timer = 0;
  const valid = () => {
    try { currentContext(); return alive && preferences(key).enabled; }
    catch { return false; }
  };

  // 隐藏页面没有可用的系统通知时不抢占其他窗口的游标。
  function canDeliver() {
    return !document.hidden || (preferences(key).system && "Notification" in window
      && Notification.permission==="granted" && "serviceWorker" in navigator);
  }

  function flush() {
    if (!pending.length || !valid()) return;
    const items = pending.splice(0);
    const first = items.find(item => item.kind === "attention") || items[0];
    const notice = items.length === 1 ? first : { ...first, detail: "另有 " + (items.length - 1) + " 条任务更新" };
    if (!document.hidden && (document.hasFocus() || !preferences(key).system)) {
      show(notice);
    } else if (preferences(key).system) {
      void systemAlert(scope, notice).then(ok => {
        if (ok || !valid()) return;
        pending.push(notice);
        if (!document.hidden) show(pending.pop()!);
      });
    } else {
      pending.push(notice);
    }
  }

  function receive(feed: Feed, derive: (cursor: Cursor | null) => {items: Notice[]; active?: Cursor["active"]}) {
    if (!valid() || !canDeliver()) return;
    const id = key + ":" + feed;
    const claim = () => {
      if (!valid() || !canDeliver()) return;
      const now = Date.now();
      const cursor = read<Cursor | null>(id, null);
      const { items, active } = derive(cursor);
      const { fresh, next } = advance(cursor, items, preferences(key), now);
      if (active) next.active = active;
      localStorage.setItem(id, JSON.stringify(next));
      if (!fresh.length) return;
      pending.push(...fresh);
      window.clearTimeout(timer);
      timer = window.setTimeout(flush, 350);
    };
    if (navigator.locks) void navigator.locks.request(id, claim).catch(() => {});
    else { try { claim(); } catch { /* 存储禁用时不重复发提醒。 */ } }
  }

  const desk = (data: DeskOverview, user: string) => {
    if (scope.admin && scope.user === user) receive("desk", () => ({items: deskNotices(data)}));
  };
  const inbox = (data: InboxResult, user: string) => {
    if (scope.user === user) receive("inbox", () => ({items: inboxNotices(data, scope)}));
  };

  async function update(feed: Feed, force = false) {
    if (!valid() || !canDeliver() || busy.has(feed)) return;
    if (feed === "desk" && !scope.admin) return;
    if ((feed === "bots" || feed === "console") && !scope.agents) return;
    const id = key + ":" + feed;
    const last = read<Cursor | null>(id, null)?.at || 0;
    const gap = force ? 3000 : (feed === "desk" && !document.hidden ? 26000 : 54000);
    if (Date.now() - last < gap) return;
    busy.add(feed);
    try {
      // 页面快照比补拉请求更新时，不能让慢响应覆盖最新状态。
      if (feed === "desk") {
        const data = await deskOverview();
        if ((read<Cursor | null>(id, null)?.at || 0) === last) desk(data, scope.user);
      }
      if (feed === "inbox") {
        const data = await fetchInbox();
        if ((read<Cursor | null>(id, null)?.at || 0) === last) inbox(data, scope.user);
      }
      if (feed === "bots") {
        const rows = await listMissions();
        receive("bots", () => ({items: botNotices(rows)}));
      }
      if (feed === "console") {
        const d = await consoleSessions("", 60, "console");
        if (d.ok && Array.isArray(d.sessions)) {
          receive("console", cursor => sessionChanges(
            d.agent_available === false ? d.sessions.filter(row => row.agent) : d.sessions, cursor?.active));
        }
      }
    } catch { /* 保留最后一次成功位置。断线和鉴权失败都不能算任务结束。 */ }
    finally { busy.delete(feed); }
  }

  const poll = () => { for (const feed of feeds) void update(feed); };
  let resumeTimer = 0;
  const resume = () => {
    if (document.hidden) return;
    flush();
    window.clearTimeout(resumeTimer);
    resumeTimer = window.setTimeout(() => { for (const feed of feeds) void update(feed, true); }, 1200);
  };
  let turnTimer = 0;
  const turn = () => {
    window.clearTimeout(turnTimer);
    turnTimer = window.setTimeout(() => void update("console", true), 1000);
  };
  deskListeners.add(desk);
  inboxListeners.add(inbox);
  const initial = window.setTimeout(poll, 1300);
  const tick = window.setInterval(poll, 30000);
  window.addEventListener("online", resume);
  document.addEventListener("visibilitychange", resume);
  window.addEventListener(CONSOLE_SESSIONS_CHANGED, turn);
  return () => {
    alive = false;
    deskListeners.delete(desk);
    inboxListeners.delete(inbox);
    window.clearInterval(tick);
    for (const id of [timer, initial, resumeTimer, turnTimer]) window.clearTimeout(id);
    window.removeEventListener("online", resume);
    document.removeEventListener("visibilitychange", resume);
    window.removeEventListener(CONSOLE_SESSIONS_CHANGED, turn);
  };
}
