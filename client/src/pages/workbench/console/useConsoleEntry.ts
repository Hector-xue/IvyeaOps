/**
 * 任务台从外面进来的几条路：侧边栏「新建任务」、悬浮球的「新会话」、别的板块带着 ?q= / ?skill= 预填、
 * 以及要打开哪条历史会话（页面模式看地址栏，嵌入模式听外壳）。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCurrentEntry } from "../../../lib/useCurrentEntry";
import { useCallback, useEffect, useRef } from "react";
import type { Location, NavigateFunction } from "react-router-dom";
import type { ComposerValue } from "../../../components/console/Composer";
import { CONSOLE_NEW_EVENT } from "../../../lib/navRegistry";

export function useConsoleEntry(opts: {
  embedded: boolean;
  /** 嵌入模式下要打开的历史会话（外壳的历史列表选中的那条） */
  embedSession: string;
  /** 数字一变就开新会话（嵌入模式专用） */
  resetSignal: number;
  onSessionChange?: (id: string) => void;
  location: Location;
  navigate: NavigateFunction;
  /** 清成一条新会话（会话状态 + 跟进建议 + 输入框文字） */
  resetSession: () => void;
  setComposer: React.Dispatch<React.SetStateAction<ComposerValue>>;
}) {
  const { embedded, embedSession, resetSignal, onSessionChange, location, navigate, resetSession, setComposer } = opts;
  const isCurrent = useCurrentEntry();

  useEffect(() => {
    const handler = () => {
      resetSession();
      // 地址栏还留着 ?session= 的话，打开会话那个 effect 会立刻把旧会话又拉回来。
      // 嵌入模式下这一份没有自己的地址栏（外壳可能停在任意板块），一律不碰。
      if (!embedded && window.location.search) navigate("/console", { replace: true });
    };
    // 嵌入模式**不听这个全局事件**：它是侧边栏「新建任务」按下时广播的，说的是
    // "页面那一份开一轮新的"。两份都听，就会出现"在悬浮球里点新会话，页面上正跑着
    // 的那轮也被清掉"这种互相干扰。嵌入模式改用 resetSignal（点对点）。
    if (!embedded) window.addEventListener(CONSOLE_NEW_EVENT, handler);
    return () => window.removeEventListener(CONSOLE_NEW_EVENT, handler);
  }, [resetSession, navigate, embedded]);

  const resetSeenRef = useRef(resetSignal);
  useEffect(() => {
    if (!embedded || resetSignal === resetSeenRef.current) return;
    resetSeenRef.current = resetSignal;
    resetSession();
  }, [embedded, resetSignal, resetSession]);

  // 从别的板块带过来的预填：?q= 提示词、?skill= 预选技能（能力市场「用这个技能」
  // 走的就是它）。用完即从地址栏抹掉，免得刷新时又套一遍。
  useEffect(() => {
    if (embedded) return;      // 地址栏是页面那一份的，嵌入模式不掺和
    const sp = new URLSearchParams(location.search);
    const q = sp.get("q");
    const skill = sp.get("skill");
    if (!q && !skill) return;
    setComposer((c) => ({ ...c, ...(q ? { text: q } : {}), ...(skill ? { skill } : {}) }));
    navigate("/console" + (sp.get("session") ? `?session=${encodeURIComponent(sp.get("session")!)}` : ""),
             { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 打开哪条历史会话：页面模式看地址栏（左栏高亮、刷新、分享链接都靠它），
  // 嵌入模式听外壳传进来的 prop（悬浮球有自己的历史列表）。
  const urlSession = embedded ? embedSession : (new URLSearchParams(location.search).get("session") || "");

  /**
   * 新会话的 id 定下来了。此前只存进内存 state，没进网址：切换页面再切回时组件重建，
   * 找不到该恢复哪条会话，界面回空白 —— 用户会以为指令没发出去，然后把同一句话再打一遍
   * （真实投诉就是这么来的）。同步写进 URL，让「新建会话」和「点历史会话」走同一套恢复逻辑。
   *
   * replace 不污染后退历史；读的是 window.location 而不是渲染闭包里的 urlSession ——
   * 这个回调活在流里，闭包是发消息那一刻的旧值。
   */
  const onNewSessionId = useCallback((id: string) => {
    if (embedded) onSessionChange?.(id);
    else if (isCurrent() && new URLSearchParams(window.location.search).get("session") !== id) {
      navigate(`/console?session=${encodeURIComponent(id)}`, { replace: true });
    }
  }, [embedded, onSessionChange, navigate, isCurrent]);

  /** 打不开那条会话：离开它。 */
  const leaveSession = useCallback(() => {
    if (embedded) onSessionChange?.("");
    else if (isCurrent()) navigate("/console", { replace: true });
  }, [embedded, onSessionChange, navigate, isCurrent]);

  return { urlSession, onNewSessionId, leaveSession };
}
