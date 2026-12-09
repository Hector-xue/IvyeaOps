import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/**
 * React.lazy 的替代品：分块（chunk）加载失败时先原地重试，再整页刷新一次。
 *
 * **为什么不能直接用 React.lazy。** 它会把第一次 import() 的结果缓存死：
 * 一旦失败，之后每次渲染都立刻抛同一个错，错误页上的「重试」按钮永远不会成功，
 * 只能手动刷新。而这个错误在 ops.ivyea.com 上有两个常见来源：
 *
 *   ① 发了新版本：标签页还开着旧的 index.html，它要的旧哈希文件
 *      （如 BiPage-CzIT6vog.js）已经不在了 → 404。只有刷新拿到新 index.html 才能好。
 *   ② 跨境链路丢包：文件明明在、服务端也 200 发出去了，浏览器却没收到
 *      （2026-12-08 17:08 的 Terminal-VtHNUjuF.js 就是这种）。隔一会儿再拉一次通常就好。
 *
 * 所以策略是：先原地重试一次，不行就整页刷新一次。
 * 实测（无头 Chrome，封锁分块请求）：Chrome 会把同一页面里失败的模块请求缓存住，
 * 原地重试根本不发请求，真正起作用的是刷新；原地重试只对不缓存失败的浏览器有用，
 * 所以只留一次、间隔很短。刷新代价很小：index.html 不缓存，其余带哈希的文件都走强缓存。
 * 刷新带防抖（同一个标签页 20 秒内只自动刷一次），避免真的断网时无限刷新；
 * 那种情况会落到 ErrorBoundary，由用户点「刷新页面」。
 */

const RELOAD_KEY = "ivyea-ops.chunk-reload-at";
const RELOAD_COOLDOWN_MS = 20_000;
const RETRY_DELAYS_MS = [600];

const CHUNK_ERROR_RE =
  /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS|Loading (CSS )?chunk [\w-]+ failed|ChunkLoadError/i;

/** 是不是「分块没加载下来」这一类错误（各浏览器措辞不同）。 */
export function isChunkLoadError(err: unknown): boolean {
  if (!err) return false;
  const e = err as { name?: unknown; message?: unknown };
  const text = `${String(e.name ?? "")} ${String(e.message ?? err)}`;
  return CHUNK_ERROR_RE.test(text);
}

/**
 * 整页刷新一次（带冷却）。返回 true 表示已经发起刷新。
 * sessionStorage 不可用（隐私模式等）时不自动刷新 —— 宁可让用户手点，也不冒无限刷新的险。
 */
export function reloadOnceForChunkError(): boolean {
  try {
    const last = Number(sessionStorage.getItem(RELOAD_KEY) || 0);
    if (Date.now() - last < RELOAD_COOLDOWN_MS) return false;
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
  } catch {
    return false;
  }
  window.location.reload();
  return true;
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

async function loadWithRetry<T>(factory: () => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await factory();
    } catch (err) {
      if (!isChunkLoadError(err)) throw err;
      if (attempt < RETRY_DELAYS_MS.length) {
        await sleep(RETRY_DELAYS_MS[attempt]);
        continue;
      }
      // 页面马上要刷新了：返回一个永不完成的 promise，让 Suspense 保持加载态，
      // 而不是在刷新前闪一下错误页。
      if (reloadOnceForChunkError()) return new Promise<T>(() => {});
      throw err;
    }
  }
}

export function lazyRetry<T extends ComponentType<any>>(
  factory: () => Promise<{ default: T }>,
): LazyExoticComponent<T> {
  return lazy(() => loadWithRetry(factory));
}
