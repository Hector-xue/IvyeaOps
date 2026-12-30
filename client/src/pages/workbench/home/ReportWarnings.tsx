import { createContext, useContext, useState, type ComponentProps, type ReactNode } from "react";
import { BellOff, X } from "lucide-react";
import { Notice } from "../../../components/ds";
import { readPreference, writePreference } from "../../../lib/devicePrefs";
import "./report-warnings.css";

const ReadWarnings = createContext<{ ids: string[]; save: (ids: string[]) => void } | null>(null);

// 只记本机界面偏好，不写入原始提醒、店名或报表内容。状态变化后新提醒仍需展示。
function keyOf(value: unknown) {
  const text = JSON.stringify(value);
  let n = 2166136261;
  for (let i = 0; i < text.length; i++) n = Math.imul(n ^ text.charCodeAt(i), 16777619);
  return (n >>> 0).toString(36);
}

function read(key: string): string[] {
  try {
    const ids = JSON.parse(readPreference(key) || "[]");
    return Array.isArray(ids) ? ids.filter(id => typeof id === "string").slice(-64) : [];
  } catch { return []; }
}

export function ReportWarnings({ scope, children }: { scope: string[]; children: ReactNode }) {
  const storage = "ivyea-ops.read-warnings.v1." + keyOf(scope);
  return <Preferences key={storage} storage={storage}>{children}</Preferences>;
}

function Preferences({ storage, children }: { storage: string; children: ReactNode }) {
  const [ids, setIds] = useState(() => read(storage));
  function save(next: string[]) {
    const value = next.slice(-64);
    setIds(value);
    writePreference(storage, JSON.stringify(value));
  }
  return <ReadWarnings.Provider value={{ids, save}}>{children}</ReadWarnings.Provider>;
}

export function RestoreWarnings() {
  const prefs = useContext(ReadWarnings);
  if (!prefs?.ids.length) return null;
  return <button type="button" className="report-restore" aria-label="恢复本页已隐藏的提醒"
    title="恢复本页已隐藏的提醒" onClick={() => prefs.save([])}><BellOff size={14}/><span>显示提醒</span></button>;
}

export function useWarning(state: unknown) {
  const prefs = useContext(ReadWarnings);
  const id = keyOf(state);
  const close = prefs && <button type="button" className="report-hide" aria-label="已读，隐藏这条提醒"
    title="已读，隐藏这条提醒" onClick={() => prefs.save([...prefs.ids, id])}><X size={15}/></button>;
  return { hidden: !!prefs?.ids.includes(id), close };
}

export function ReportNotice({ state, children, tone = "warn", ...props }:
  ComponentProps<typeof Notice> & { state: unknown }) {
  const {hidden, close} = useWarning(state);
  if (tone !== "warn") return <Notice tone={tone} {...props}>{children}</Notice>;
  return hidden ? null : <Notice tone={tone} {...props}>{close}{children}</Notice>;
}
