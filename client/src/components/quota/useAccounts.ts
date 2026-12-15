/** 多账号的数据和动作：服务器监控里的账号区、悬浮球小卡里的「切到…」，用的是同一份。
 *  只读后端缓存（60 秒拉一次）；接口只给管理员，不是管理员（403）就整块不露面。 */
import { useCallback, useEffect, useState } from "react";
import {
  getAccounts, refreshAccounts, saveAccountSettings, setTerminalHook, switchAccount,
  type AccountSettingsBody, type AccountsView,
} from "../../api/accounts";
import { errText } from "../../lib/errText";

const POLL_MS = 60_000;

export interface AccountsState {
  view: AccountsView | null;
  /** 接口不给看（不是管理员 / 老后端没有这个接口） */
  hidden: boolean;
  err: string;
  /** 正在做的事：refresh / switch:<账号编号> */
  busy: string;
  refresh: () => Promise<void>;
  switchTo: (provider: string, id: string) => Promise<AccountsView | null>;
  saveSettings: (body: AccountSettingsBody) => Promise<boolean>;
  /** 终端会话撞上限也自动接着做：装 / 卸那一家的钩子 */
  setHook: (provider: string, on: boolean) => Promise<boolean>;
  setView: (v: AccountsView) => void;
  setErr: (s: string) => void;
}

function statusOf(e: unknown): number | undefined {
  return (e as { response?: { status?: number } })?.response?.status;
}

export function useAccounts(enabled = true): AccountsState {
  const [view, setView] = useState<AccountsView | null>(null);
  const [hidden, setHidden] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(() => getAccounts().then((v) => { setView(v); setHidden(false); }).catch((e) => {
    const s = statusOf(e);
    if (s === 401 || s === 403 || s === 404) setHidden(true); else setErr(errText(e));
  }), []);

  useEffect(() => {
    if (!enabled) return;
    void load();
    const t = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(t);
  }, [load, enabled]);

  const refresh = useCallback(async () => {
    setBusy("refresh"); setErr("");
    try { setView(await refreshAccounts()); } catch (e) { setErr(errText(e)); } finally { setBusy(""); }
  }, []);

  const switchTo = useCallback(async (provider: string, id: string) => {
    setBusy("switch:" + id); setErr("");
    try { const v = await switchAccount(provider, id); setView(v); return v; }
    catch (e) { setErr(errText(e)); return null; }
    finally { setBusy(""); }
  }, []);

  const saveSettings = useCallback(async (body: AccountSettingsBody) => {
    try { setView(await saveAccountSettings(body)); setErr(""); return true; } catch (e) { setErr(errText(e)); return false; }
  }, []);

  const setHook = useCallback(async (provider: string, on: boolean) => {
    try { setView(await setTerminalHook(provider, on)); setErr(""); return true; } catch (e) { setErr(errText(e)); return false; }
  }, []);

  return { view, hidden, err, busy, refresh, switchTo, saveSettings, setHook, setView, setErr };
}
