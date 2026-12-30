import { useSyncExternalStore } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../App";
import { currentContext } from "../../api/sessionContext";

export type HandoffSource = { name: string; text: string; href: string };
type Draft = { key: string; goal: string; sources: HandoffSource[] };

// 只在同一文档、同一个登录上下文里交接。路由、浏览器历史和持久存储都没有正文。
let draft: Draft | null = null;
let owner = "";
let serial = 0;
const listeners = new Set<() => void>();
function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function clearHandoff(key: string) {
  if (!draft || draft.key !== key) return;
  draft = null;
  owner = "";
  listeners.forEach(fn => fn());
}
window.addEventListener("ivyea-auth-change", () => { if (draft) clearHandoff(draft.key); });

function useOwner() {
  const { username, role } = useAuth();
  try { return JSON.stringify([username, role, currentContext()]); }
  catch { return ""; }
}

export function useHandoff() {
  const who = useOwner();
  return useSyncExternalStore(subscribe, () => who && owner === who ? draft : null);
}

export function useStartBranch() {
  const navigate = useNavigate();
  const who = useOwner();
  return (goal: string, sources: HandoffSource[]) => {
    if (!who) return;
    if (draft && owner === who && !window.confirm("工作台还有未处理的引用。用这次选择替换它吗？")) return;
    owner = who;
    draft = {
      key: String(++serial), goal,
      sources: sources.map(({ name, text, href }) => ({
        name, text, href: /^\/bots\/[\w-]+(?:\?[^#]*)?$/.test(href) ? href : "/bots",
      })),
    };
    listeners.forEach(fn => fn());
    navigate("/bots?new=1");
  };
}
