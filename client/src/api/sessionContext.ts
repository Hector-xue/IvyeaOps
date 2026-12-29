import type { AxiosInstance } from "axios";

// 每个文档只绑定一次。换号后旧任务的回调仍然使用旧上下文，不能借新登录写入。
const contextHeader = "X-Ops-Context";
const changedKey = "ivyea-auth-change";
let bound = "";
let expired = false;

// 只统计未确认的编辑器，不复制正文。包括切走后仍挂载的报告页。
const editors = new Set<symbol>();

export function trackUnsavedReport() {
  const id = Symbol();
  editors.add(id);
  return () => { editors.delete(id); };
}

export function canSignOut() {
  return editors.size === 0 || window.confirm("报告正文还没有确认保存。退出后本窗口的草稿会丢失，仍要退出吗？");
}

export function announceLoginChange() {
  try {
    const channel = new BroadcastChannel(changedKey);
    channel.postMessage("changed");
    channel.close();
  } catch { /* 浏览器可能不支持或阻止广播。 */ }
  try { localStorage.setItem(changedKey, crypto.getRandomValues(new Uint32Array(2)).join("-")); }
  catch { /* 禁用存储时仍有请求头校验和窗口重新聚焦校验。 */ }
}

export function contextChanged() {
  if (expired) return;
  expired = true;
  window.dispatchEvent(new Event(changedKey));
}

// A delayed 401 can arrive after another window has already replaced the cookie.
// Keep the bound document closed until the user explicitly loads a new one.
export function expireBoundDocument() {
  if (!bound && !expired) return false;
  contextChanged();
  return true;
}

export function bindContext(value?: string) {
  if (bound && value !== bound) contextChanged();
  if (!expired && value) bound = value;
}

export function watchContext(clear: () => void, lock: (offline: boolean | null) => void) {
  let channel: BroadcastChannel | undefined;
  try {
    channel = new BroadcastChannel(changedKey);
    channel.onmessage = () => contextChanged();
  } catch { /* 存储事件及从后台恢复时的服务端核对仍有效。 */ }
  let sequence = 0;
  const storage = (e: StorageEvent) => { if (e.key === changedKey) contextChanged(); };
  const pause = () => {
    ++sequence;
    if (bound && !expired) lock(false);
  };
  const check = async () => {
    if (!bound || expired || document.hidden) return;
    const seq = ++sequence;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 10000);
    try {
      const response = await contextFetch("/api/auth/me", { cache: "no-store", signal: controller.signal });
      if (response.status === 401 || response.status === 403) return contextChanged();
      if (seq !== sequence) return;
      if (!response.ok || !response.headers.get(contextHeader)) return lock(true);
      bindContext(response.headers.get(contextHeader)!);
      if (!expired) lock(null);
    } catch {
      if (seq === sequence && !expired) lock(true);
    } finally {
      window.clearTimeout(timer);
    }
  };
  const visible = () => { if (document.hidden) pause(); else void check(); };
  if (expired) clear();
  window.addEventListener(changedKey, clear);
  window.addEventListener("storage", storage);
  document.addEventListener("visibilitychange", visible);
  window.addEventListener("focus", check);
  window.addEventListener("online", check);
  window.addEventListener("pagehide", pause);
  window.addEventListener("pageshow", check);
  return () => {
    ++sequence;
    channel?.close();
    window.removeEventListener(changedKey, clear);
    window.removeEventListener("storage", storage);
    document.removeEventListener("visibilitychange", visible);
    window.removeEventListener("focus", check);
    window.removeEventListener("online", check);
    window.removeEventListener("pagehide", pause);
    window.removeEventListener("pageshow", check);
  };
}

export function currentContext() {
  if (expired) throw new Error("登录状态已变化，请刷新页面");
  return bound;
}

export async function contextFetch(url: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers);
  const value = currentContext();
  if (value) headers.set(contextHeader, value);
  const response = await fetch(url, { ...options, headers });
  if (response.headers.get("X-Ops-Context-Changed")) contextChanged();
  currentContext();
  return response;
}

export function protectContext(api: AxiosInstance, paths: RegExp) {
  api.interceptors.request.use(config => {
    if (paths.test(config.url || "")) {
      const value = currentContext();
      if (value) config.headers.set(contextHeader, value);
    }
    return config;
  });
  api.interceptors.response.use(response => {
    if (paths.test(response.config.url || "")) currentContext();
    return response;
  }, err => {
    if (err.response?.headers?.["x-ops-context-changed"]) contextChanged();
    return Promise.reject(err);
  });
}
