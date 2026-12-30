import { useSyncExternalStore } from "react";
import { useAuth } from "../../App";
import { currentContext } from "../../api/sessionContext";

// 工作单路由切换时卸载。正文只存于本窗口内存，换号与关闭页面不保留。
const drafts = new Map<string, { text: string }>();
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
function emit() { for (const listener of listeners) listener(); }
if (typeof window !== "undefined") {
  window.addEventListener("ivyea-auth-change", () => { drafts.clear(); emit(); });
}

export function useManagerDraft(id: string) {
  const { username, role } = useAuth();
  function identity() {
    try { return JSON.stringify([username, role, currentContext(), id]); }
    catch { return ""; }
  }
  const key = identity();
  const draft = useSyncExternalStore(subscribe, () => drafts.get(key));
  function write(value: string) {
    if (!key || key !== identity()) return;
    if (value) drafts.set(key, { text: value });
    else drafts.delete(key);
    emit();
  }
  return {
    text: draft?.text ?? "",
    write,
    // 慢回执不能抹掉离开后重新输入的草稿，即使两次文字恰好相同。
    sent: () => { if (draft && drafts.get(key) === draft) write(""); },
    append: (value: string) => {
      const next = [drafts.get(key)?.text, value].filter(Boolean).join("\n\n");
      if (next.length > 6000) return false;
      write(next);
      return true;
    },
  };
}
