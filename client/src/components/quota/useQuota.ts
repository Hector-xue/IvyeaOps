/** AI 额度的数据和动作：服务器监控里的整块面板、悬浮球旁的小标，用的是同一份。
 *  只读后端缓存（便宜，60 秒拉一次）；真正去问各家命令行是后台 20–40 分钟一次，或者点「刷新」。 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { getQuota, refreshQuota, saveQuotaSettings, type QuotaProvider, type QuotaView } from "../../api/quota";
import { errText } from "../../lib/errText";

const POLL_MS = 60_000;

export interface QuotaState {
  view: QuotaView | null;
  busy: boolean;
  err: string;
  refresh: () => Promise<void>;
  save: (body: { auto?: boolean; alert_pct?: number[] }) => Promise<boolean>;
  /** 只重读后端缓存（不起命令行）。切换账号后后端会自己重读当前账号，过几秒拉一下就是新数 */
  reload: () => void;
  /** 读到额度的几家，剩余最少的排前面 */
  live: QuotaProvider[];
  thresholds: number[];
}

export function useQuota(enabled = true): QuotaState {
  const [view, setView] = useState<QuotaView | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = useCallback(() => getQuota().then((v) => { setView(v); }).catch((e) => setErr(errText(e))), []);
  useEffect(() => {
    if (!enabled) return;
    void load();
    const t = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(t);
  }, [load, enabled]);

  const refresh = useCallback(async () => {
    setBusy(true); setErr("");
    try {
      const v = await refreshQuota();
      setView(v);
      if (v.cooldown) setErr(`刚刚刷新过，${Math.ceil(v.cooldown)} 秒后再试`);
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }, []);

  const save = useCallback(async (body: { auto?: boolean; alert_pct?: number[] }) => {
    try { setView(await saveQuotaSettings(body)); setErr(""); return true; } catch (e) { setErr(errText(e)); return false; }
  }, []);

  const live = useMemo(() => (view?.providers || [])
    .filter((p) => p.status === "ok" && p.windows.length)
    .sort((a, b) => (a.left_pct ?? 101) - (b.left_pct ?? 101)), [view]);

  const reload = useCallback(() => { void load(); }, [load]);

  return { view, busy, err, refresh, save, reload, live, thresholds: view?.thresholds || [20, 10, 5] };
}
