/**
 * 轮次跑着的时候用户又说的话（追加指令）。
 *
 * 两条去处，界面上分得很清（用户必须知道自己那句话什么时候起作用）：
 *   · 这条会话此刻有活轮 → agent 收下，在两个工具步之间插进**当前这一轮**；
 *   · 没有活轮（老 agent、或这一轮刚好收尾了）→ 排队，本轮一结束就当下一轮发出去。
 *
 * `accepted` 才算送达，收到 agent 的 `injected` 事件（带同一个 id）才算真被读到。
 * 没被读到的，收尾时一律补发 —— 宁可晚一轮，也不能无声吞掉一句用户说过的话。
 *
 * 队列按会话落盘（关标签页 / 刷新之后还在）；**只恢复还没进 agent 的**。
 * 从 Console.tsx 拆出（2026-12-09）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ivyeaChatInject } from "../../../api/ivyeaAgent";
import { errText } from "../../../lib/errText";
import { QUEUE_KEY, uid, type QueuedFollowUp, type Turn } from "../consoleModel";
import { leftoverFollowUps, mergeRestoredQueue } from "./derive";
import type { Notify } from "./useConsoleCatalog";

export function useFollowUpQueue(opts: {
  sessionId: string;
  busy: boolean;
  turns: Turn[];
  send: (text: string) => Promise<void> | void;
  notify: Notify;
}) {
  const { sessionId, busy, turns, send, notify } = opts;
  const [queue, setQueue] = useState<QueuedFollowUp[]>([]);
  /** 已经从盘上恢复过待发队列的那个会话格子。没恢复完不许写盘。 */
  const restoredRef = useRef<string>("");

  const followUp = useCallback(async (raw: string) => {
    const text = raw.trim();
    if (!text) return;
    const id = uid();
    setQueue((q) => [...q, { id, text, state: "sending" }]);
    if (!sessionId) {
      setQueue((q) => q.map((it) => (it.id === id ? { ...it, state: "queued" } : it)));
      return;
    }
    try {
      const out = await ivyeaChatInject({ session_id: sessionId, text });
      setQueue((q) => q.map((it) => (it.id === id
        ? (out?.accepted
            ? { ...it, state: "injected" as const, agentId: String(out?.item?.id || "") }
            : { ...it, state: "queued" as const })
        : it)));
      if (!out?.accepted && out?.reason && out.reason !== "no_live_turn") {
        notify("warn", `这句话没能插进当前这一轮（${out.reason}），已排到下一轮。`);
      }
    } catch (e: any) {
      // 送不进去不等于这句话作废 —— 排队，本轮结束后照发。
      setQueue((q) => q.map((it) => (it.id === id ? { ...it, state: "queued" } : it)));
      notify("warn", errText(e, "追加指令没送进这一轮，已排到下一轮"));
    }
  }, [sessionId, notify]);

  // 一轮结束：没被这一轮读到的追加指令当成下一轮发出去。
  useEffect(() => {
    if (busy || !queue.length) return;
    const leftovers = leftoverFollowUps(queue, turns);
    setQueue([]);
    if (leftovers.length) void send(leftovers.map((q) => q.text).join("\n"));
  }, [busy, queue, turns, send]);

  // 读盘：打开/切到一条会话时，把上次没发出去的接回来（补发交给上面那条 effect）。
  useEffect(() => {
    const key = QUEUE_KEY + ":" + (sessionId || "new");
    let saved: unknown = [];
    try { saved = JSON.parse(localStorage.getItem(key) || "[]"); } catch { /* 读不出就当没有 */ }
    setQueue((cur) => mergeRestoredQueue(cur, saved, uid));
    // **恢复完才允许写盘。** 顺序反过来的话，挂载时那次"队列是空的"会先把盘上
    // 那份删掉，紧接着才去读 —— 关页面前排的那几句每次都恰好在恢复前一刻被自己抹掉。
    restoredRef.current = key;
  }, [sessionId]);

  // 写盘：队列一变就存（按会话分格；没有会话 id 时用一个通用格子）。
  useEffect(() => {
    const key = QUEUE_KEY + ":" + (sessionId || "new");
    if (restoredRef.current !== key) return;
    try {
      // 已经被这一轮收下的（injected）属于那一轮，不进待发盘 —— 留着的话刷新之后会再发一遍。
      const keep = queue.filter((q) => q.state !== "injected");
      if (keep.length) localStorage.setItem(key, JSON.stringify(keep));
      else localStorage.removeItem(key);
    } catch { /* 存不下就退回内存态 */ }
  }, [queue, sessionId]);

  const remove = useCallback((id: string) => setQueue((q) => q.filter((it) => it.id !== id)), []);
  /** 停掉这一轮时一并作废排着的追加指令；返回作废了几条。 */
  const clear = useCallback(() => { const n = queue.length; setQueue([]); return n; }, [queue.length]);

  return { queue, followUp, remove, clear };
}
