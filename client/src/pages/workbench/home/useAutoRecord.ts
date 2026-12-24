import { useEffect, useState } from "react";
import { getAutoRecord, setAutoRecord } from "../../../api/home";

/**
 * 市场看板「后台每日记录」开关的共享状态。
 *
 * 开关在「异动」栏上，竞品 / 自有 ASIN / 大盘的提示文字要跟着它变 —— 一处切了，
 * 别处不刷新页面也得看到。所以状态放模块里，组件订阅；只在第一次用时问一次服务端。
 * null = 还没问到（不显示开关，也不说开着还是关着）。
 */
let current: boolean | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<(v: boolean | null) => void>();

function publish(v: boolean | null) {
  current = v;
  listeners.forEach((fn) => fn(v));
}

function ensureLoaded() {
  if (current !== null || loading) return;
  loading = getAutoRecord()
    .then((r) => publish(!!r.enabled))
    .catch(() => { /* 问不到就不显示开关，别猜 */ })
    .finally(() => { loading = null; });
}

/** 切换；失败时退回原值并把错误抛给调用方提示。 */
export async function toggleAutoRecord(next: boolean): Promise<void> {
  const prev = current;
  publish(next);                               // 先变，点下去马上有反应
  try {
    const r = await setAutoRecord(next);
    publish(!!r.enabled);
  } catch (e) {
    publish(prev);
    throw e;
  }
}

export function useAutoRecord(): boolean | null {
  const [v, setV] = useState<boolean | null>(current);
  useEffect(() => {
    listeners.add(setV);
    setV(current);
    ensureLoaded();
    return () => { listeners.delete(setV); };
  }, []);
  return v;
}
