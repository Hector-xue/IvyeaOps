import { useSyncExternalStore } from "react";

// 仅调整安装提示。权限和登录一律由服务端核对。
export function clientKind() {
  if (/\bIvyeaOpsDesktop\//.test(navigator.userAgent)) return "windows";
  if (/Android/i.test(navigator.userAgent) && /; wv\)/.test(navigator.userAgent)) return "android";
  if (window.matchMedia("(display-mode: standalone)").matches ||
      (navigator as Navigator & {standalone?:boolean}).standalone) return "standalone";
  return "browser";
}

interface Prompt extends Event {
  prompt(): Promise<unknown>;
  userChoice: Promise<{outcome:"accepted" | "dismissed"}>;
}
let pending: Prompt | undefined;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach(fn => fn());
window.addEventListener("beforeinstallprompt", event => {
  event.preventDefault();
  pending = event as Prompt;
  notify();
});
window.addEventListener("appinstalled", () => { pending = undefined; notify(); });
function subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; }
export function useInstall() {
  const prompt = useSyncExternalStore(subscribe, () => pending);
  return prompt ? async () => {
    pending = undefined; notify();
    await prompt.prompt();
    return (await prompt.userChoice).outcome;
  } : null;
}
