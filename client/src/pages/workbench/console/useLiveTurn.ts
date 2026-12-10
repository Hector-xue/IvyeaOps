/**
 * 事件流 → 某一格 assistant 轮次；以及接进一条**已经在跑**的轮次。
 *
 * 直连（自己发的那一轮）和接进去（断链重接 / 打开一条正在跑的会话）用的是同一份
 * lib/turnStream —— 自己发起看到的过程，和切回来看到的过程，必须是同一个东西。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCallback } from "react";
import { ivyeaAgentSessionLive } from "../../../api/ivyeaAgent";
import { notifyConsoleSessionsChanged } from "../../../api/consoleSessions";
import { createTurnStream } from "../../../lib/turnStream";
import { uid } from "../consoleModel";
import type { Notify } from "./useConsoleCatalog";
import type { ConsoleSession } from "./useSessionState";

export type TurnStreamExtra = {
  onSessionId?: (id: string) => void;
  onFinal?: (d: any) => void;
  onCancelled?: (d: any) => void;
};

export function useLiveTurn(session: ConsoleSession, notify: Notify, setModel: (m: string) => void) {
  const { patchTurn, setFileChanges, setTodos, setCtxUsage, setReadOnly, setTurns, setBusy, abortRef } = session;

  const makeTurnStream = useCallback((aiId: string, extra?: TurnStreamExtra) => createTurnStream({
    patch: (patch) => patchTurn(aiId, patch as any),
    notify,
    setFileChanges,
    setTodos,
    setCtxUsage,
    setModel,
    setReadOnly,
    onSessionId: extra?.onSessionId,
    onFinal: extra?.onFinal,
    onCancelled: extra?.onCancelled,
  }), [patchTurn, notify, setFileChanges, setTodos, setCtxUsage, setModel, setReadOnly]);

  /**
   * 接进一条**已经在跑**的轮次，把进度补进 aiId 这一格。
   *
   * 用在两处：断链之后（管子断了但轮次没断），以及打开一条正在跑的会话时。
   * 回 false = 接不上（老 agent 没有这个端点 / 这一轮已经收尾）。
   */
  const followLive = useCallback(async (sid: string, aiId: string, signal?: AbortSignal): Promise<boolean> => {
    const stream = makeTurnStream(aiId);
    let attached = false;
    try {
      await ivyeaAgentSessionLive(sid, {
        ...stream.handlers,
        // 接上了。**要接着往下调 stream 自己那个** —— 断链重接时它要把这一格里
        // 那半截旧正文清掉（回放会从头再给一遍，见 turnStream 的 onLiveBegin）。
        // 这里直接覆盖成 `() => { attached = true; }` 就把那件事悄悄吃掉了。
        onLiveBegin: (d) => { attached = true; stream.handlers.onLiveBegin?.(d); },
      }, { signal });
    } catch {
      return attached;      // 404 = 这条会话没有活轮；其余按接不上处理
    } finally {
      stream.finish();
    }
    return attached;
  }, [makeTurnStream]);

  /**
   * 打开会话时发现它正在跑 —— 造一格 assistant 轮次接住进度。
   *
   * 这就是"切走再切回来 / 刷新 / 换台机器"能看到执行过程的那条路。此前这些情况下
   * 页面上只剩用户自己发的那句话（它在轮次开始时就落盘了），执行过程和正文要等
   * 整轮跑完再刷新一次才"一下子全出来"。
   */
  const attachLiveTurn = useCallback(async (sid: string, startedMs?: number) => {
    const aiId = uid();
    const startedAt = startedMs || Date.now();
    setTurns((prev) => [...prev, {
      id: aiId, role: "assistant", text: "", steps: [], skills: [], approvals: [],
      running: true, metrics: { startedAt },
    }]);
    setBusy(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const tick = window.setInterval(
      () => patchTurn(aiId, { elapsedMs: Date.now() - startedAt }), 250);
    const ok = await followLive(sid, aiId, ctrl.signal);
    window.clearInterval(tick);
    patchTurn(aiId, (t) => ({
      running: false,
      elapsedMs: Date.now() - startedAt,
      // 本地 abort（停不掉时的兜底、或离开这条会话）不代表那一轮结束了。
      ...(ctrl.signal.aborted ? {} : { endedAt: Date.now() }),
      // 走到这里的 abort 是"不看了"，不是"停了" —— 真停止走 /chat/cancel，
      // 那条路上流会正常收尾。说成"已停止"会让人以为任务被掐了，然后对着还在
      // 动的会话发懵。
      ...(ctrl.signal.aborted && !t.text
        ? { text: "（已停止查看，这一轮仍在后台继续；回到这条会话可以再接上）" }
        : {}),
    }));
    setBusy(false);
    abortRef.current = null;
    if (!ok) {
      // 一格都没接到（这一轮刚好在我们接进去之前收尾了）：把空壳撤掉，
      // 别在时间线上留一格什么都没有的空回答。
      setTurns((prev) => prev.filter((t) => t.id !== aiId || t.text || (t.steps || []).length));
    }
    notifyConsoleSessionsChanged(sid);
  }, [followLive, patchTurn, setTurns, setBusy, abortRef]);

  return { makeTurnStream, followLive, attachLiveTurn };
}

export type LiveTurn = ReturnType<typeof useLiveTurn>;
