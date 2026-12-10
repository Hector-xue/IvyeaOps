/**
 * 任务台一条会话的全部状态：轮次、会话 id、执行中、产物 / 待办 / 审批留痕、用量和上下文占用、分页游标。
 *
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。这里只放「状态 + 由状态推出来的数」，
 * 怎么变（发一轮、接活轮、打开历史、停止）在各自的 hook 里。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { RailApproval, RailTodo } from "../../../components/console/ArtifactRail";
import { consoleSessionFiles, type ConsoleFile } from "../../../api/consoleSessions";
import type { IvyeaContextUsage, IvyeaFileChange } from "../../../api/ivyeaAgent";
import type { ServerStats } from "../../../lib/turnStats";
import type { Turn } from "../consoleModel";
import { assignFilesToTurns, sessionStatsOf } from "./derive";

/** 历史会话按轮分页：`from` 是本页最早的轮号，取更早一页时当游标传回去。 */
export type Earlier = { hasMore: boolean; from: number; loading: boolean };
export const NO_EARLIER: Earlier = { hasMore: false, from: 0, loading: false };

export type TurnPatch = Partial<Turn> | ((t: Turn) => Partial<Turn>);

export function useSessionState() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [busy, setBusy] = useState(false);
  const [readOnly, setReadOnly] = useState(true);
  const [usage, setUsage] = useState<any>(null);
  // 本会话的上下文占用。agent 每轮发两次（开跑前 + 收尾），老 agent 一次都不发 ——
  // 那就整块不显示，绝不自己编一个百分比。
  const [ctxUsage, setCtxUsage] = useState<IvyeaContextUsage | null>(null);
  /** 这条会话此前累计的账（服务端落盘）。切会话必须跟着换，新建必须清空 ——
   *  留着上一条的数是最糟的一种错：它看起来有效，其实说的是别人。 */
  const [serverStats, setServerStats] = useState<ServerStats | null>(null);
  const [todos, setTodos] = useState<RailTodo[]>([]);
  const [railApprovals, setRailApprovals] = useState<RailApproval[]>([]);
  // 本会话 Agent 改过的文件。同一路径被改多次时**保留每一次** —— 折叠成一条会让
  // "先写后改"的过程消失，而那恰恰是用户想复盘的东西。
  const [fileChanges, setFileChanges] = useState<IvyeaFileChange[]>([]);
  /**
   * 服务端记下的产物索引。**这一条才让"下载"在刷新之后还成立** ——
   * 上面那个 fileChanges 是实时事件，页面一卸载就没了（历史会话恢复时也会被清空）。
   */
  const [sessionFiles, setSessionFiles] = useState<ConsoleFile[]>([]);
  const [earlier, setEarlier] = useState<Earlier>(NO_EARLIER);
  /** 当前这一轮（或接进来的活轮）的流。新建 / 切会话 / 停止都要掐它。 */
  const abortRef = useRef<AbortController | null>(null);

  /**
   * 一有文件写出来就把服务端索引取回来（拿的是 id / 大小 / 还在不在 —— 下载按钮要用）。
   *
   * 为什么不能只等恢复会话时取一次：最常见的用法恰恰是**跑完当场就想下载**，
   * 那时候页面还没刷新过，索引却已经在服务端了。防抖 700ms 是因为一轮里
   * 写十个文件会发十条事件，没必要请求十次。
   */
  useEffect(() => {
    if (!sessionId || fileChanges.length === 0) return;
    const t = window.setTimeout(() => {
      void consoleSessionFiles(sessionId)
        .then(setSessionFiles)
        .catch(() => void 0);
    }, 700);
    return () => window.clearTimeout(t);
  }, [sessionId, fileChanges.length]);

  /** 产物归到哪一轮（按时间，见 derive.assignFilesToTurns）。 */
  const filesByTurn = useMemo(() => assignFilesToTurns(turns, sessionFiles), [turns, sessionFiles]);
  /**
   * 统计条的数 = **服务端落盘的整会话累计** + **本次页面自己跑的那些轮**。
   *
   * 两边不能重叠：恢复出来的轮次身上没有计时/用量（那些数只在当时那个浏览器里
   * 存在过），把它们混进本地聚合只会让轮数和步数翻倍。所以本地只聚合 live 的轮，
   * 已落盘的那些由 serverStats 代表。老 agent 没有 stats 时行为与改动前一致。
   */
  const sessionStats = useMemo(() => sessionStatsOf(turns, serverStats), [turns, serverStats]);
  /** 正在跑的那一轮 —— 状态坞的数据源。流式期间它永远是最后一条。 */
  const liveTurn = useMemo(
    () => [...turns].reverse().find((t) => t.role === "assistant" && t.running),
    [turns],
  );

  /** 单条轮次的原地更新。 */
  const patchTurn = useCallback((id: string, patch: TurnPatch) => {
    setTurns((prev) => prev.map((t) => (t.id === id ? { ...t, ...(typeof patch === "function" ? patch(t) : patch) } : t)));
  }, []);

  /** 切会话先把上一条的数**清掉**再拉新的。留着不清是最糟的一种错：进度条和用量
   *  看起来有效，其实说的是刚才那条会话 —— 用户不会怀疑一个显示着数字的控件。 */
  const clearMeters = useCallback(() => {
    setCtxUsage(null);
    setUsage(null);
    setServerStats(null);
  }, []);

  /** 清空成一条新会话（掐掉正在看的流）。 */
  const reset = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setTurns([]);
    setSessionId("");
    setTodos([]);
    setRailApprovals([]);
    setFileChanges([]);
    setSessionFiles([]);
    clearMeters();
    setBusy(false);
    setEarlier(NO_EARLIER);
  }, [clearMeters]);

  return {
    turns, setTurns, sessionId, setSessionId, busy, setBusy, readOnly, setReadOnly,
    usage, setUsage, ctxUsage, setCtxUsage, serverStats, setServerStats,
    todos, setTodos, railApprovals, setRailApprovals, fileChanges, setFileChanges,
    sessionFiles, setSessionFiles, earlier, setEarlier, abortRef,
    filesByTurn, sessionStats, liveTurn, patchTurn, clearMeters, reset,
  };
}

export type ConsoleSession = ReturnType<typeof useSessionState>;
