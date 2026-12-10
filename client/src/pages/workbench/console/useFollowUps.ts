/**
 * 跟进建议：一轮答完，用一次无工具的廉价文本轮次猜「接下来最可能想问的 3 句」。
 * 锦上添花 —— 出错一律静默。开关存进任务台偏好。
 *
 * 从 Console.tsx 拆出（2026-12-09），顺手修了一个闭包旧值：loadFollowUps 原来是
 * useCallback(..., [])，读到的 followEnabled 永远是第一次渲染时的值 —— 关掉开关后
 * 每轮照样多花一次模型调用。现在经 ref 读最新值。
 */
import { useCallback, useRef, useState } from "react";
import { ivyeaAgentChat } from "../../../api/ivyeaAgent";
import { PREFS_KEY } from "../consoleModel";
import { parseFollowUpLines } from "./derive";

export function useFollowUps(initialEnabled: boolean) {
  const [items, setItems] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [enabled, setEnabled] = useState(initialEnabled);
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  const load = useCallback(async (question: string, answer: string) => {
    if (!answer.trim() || !enabledRef.current) return;
    setLoading(true);
    try {
      const res = await ivyeaAgentChat({
        message:
          "下面是一轮亚马逊运营对话。请只输出 3 条用户接下来最可能想问的问题，" +
          "每行一条、不要编号、不要解释，每条不超过 20 个字。\n\n" +
          `【用户问】${question.slice(0, 500)}\n【回答摘要】${answer.slice(0, 1500)}`,
        use_tools: false,
        persist: false,
        inject_retrieval: false,
        plan_mode: true,
      });
      setItems(enabledRef.current ? parseFollowUpLines(String(res?.text || "")) : []);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  const toggle = useCallback((next: boolean) => {
    setEnabled(next);
    if (!next) setItems([]);
    try {
      const raw = localStorage.getItem(PREFS_KEY);
      const cur = raw ? JSON.parse(raw) : {};
      localStorage.setItem(PREFS_KEY, JSON.stringify({ ...cur, followUps: next }));
    } catch { /* 存不下就只影响这一次会话，不值得打扰用户 */ }
  }, []);

  return { items, setItems, loading, enabled, load, toggle };
}
