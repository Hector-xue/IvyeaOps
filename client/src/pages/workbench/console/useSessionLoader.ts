/**
 * 打开一条历史会话、往前翻更早的对话、回到某一句话之前。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCallback, useEffect, useState } from "react";
import { consoleSessionApprovals, consoleSessionFiles } from "../../../api/consoleSessions";
import type { useConfirm } from "../../../components/ConfirmDialog";
import { ivyeaChatRewind, ivyeaChatSession, type IvyeaContextUsage } from "../../../api/ivyeaAgent";
import { errText } from "../../../lib/errText";
import { restoreSession } from "../../../lib/sessionRestore";
import { uid, type Turn } from "../consoleModel";
import { rewindConfirmMessage } from "./derive";
import type { Notify } from "./useConsoleCatalog";
import type { ConsoleSession } from "./useSessionState";

type Confirm = ReturnType<typeof useConfirm>;

export function useSessionLoader(opts: {
  session: ConsoleSession;
  /** 要打开的会话（页面模式来自地址栏，嵌入模式来自外壳） */
  urlSession: string;
  attachLiveTurn: (sid: string, startedMs?: number) => Promise<void>;
  setFollowUps: (v: string[]) => void;
  /** 打不开（不是你的 / 已删）：离开这条会话 */
  onOpenFailed: () => void;
  /** 回退之后把那句话放回输入框 */
  setComposerText: (text: string) => void;
  bodyRef: React.RefObject<HTMLDivElement>;
  scrollTo: (top: number) => void;
  notify: Notify;
  confirm: Confirm;
}) {
  const { session, urlSession, attachLiveTurn, setFollowUps, onOpenFailed, setComposerText,
          bodyRef, scrollTo, notify, confirm } = opts;
  const { sessionId, setSessionId, turns, setTurns, earlier, setEarlier, abortRef, clearMeters,
          setCtxUsage, setUsage, setServerStats, setTodos, setFileChanges, setSessionFiles,
          setRailApprovals } = session;
  const [loadingSession, setLoadingSession] = useState(false);

  // ?session= 打开左栏点选的历史会话。**不同于 ?q/?skill，它留在地址栏里** ——
  // 左栏靠它高亮当前会话，刷新/分享链接也要能回到同一条。
  useEffect(() => {
    if (!urlSession) return;
    if (urlSession === sessionId) return;      // 已经是当前会话，别重复拉
    let alive = true;
    setLoadingSession(true);
    abortRef.current?.abort();
    clearMeters();
    ivyeaChatSession(urlSession)
      .then((d) => {
        if (!alive) return;
        // 消息 + 落盘的执行步骤重新缝成轮次（缝合靠 call_id，见 lib/sessionRestore）。
        const page = restoreSession(d?.session);
        setTurns(page.turns.map((t) => ({ ...t, id: uid(), restored: true })));
        setEarlier({ hasMore: page.hasMore, from: page.from, loading: false });
        setSessionId(urlSession);
        // 这条会话正跑着一轮 —— 接进去把执行过程补上。没有这一句，切走再切回来
        // 看到的就是"只剩自己发的那句话"，而后台其实一直在干活。
        if (d?.live?.running) void attachLiveTurn(urlSession, d.live.started_ms);
        // 这条会话此前累计的用时/用量。老 agent 不回报 → null → 统计条只显示几轮几步。
        setServerStats(page.stats || null);
        // 历史会话的上下文占用由详情接口带回来（老 agent 没有这个字段 → 保持不显示）。
        setCtxUsage((d?.session?.context as IvyeaContextUsage | undefined) || null);
        if (d?.session?.usage) setUsage(d.session.usage);
        setFollowUps([]);
        setTodos([]);
        setFileChanges([]);
        // 产物索引同理落在服务端：跑出来的文件要在第二天还能点开、下下来。
        setSessionFiles([]);
        void consoleSessionFiles(urlSession)
          .then((list) => { if (alive) setSessionFiles(list); })
          .catch(() => void 0);   // 拿不到产物索引不影响会话本身
        // 审批留痕落在服务端，刷新/隔天回来都还在 —— 这是这套系统最该
        // 留下的一条记录，不能只活在内存里。
        setRailApprovals([]);
        void consoleSessionApprovals(urlSession)
          .then((list) => {
            if (!alive) return;
            setRailApprovals(list.map((a) => ({
              title: a.title || a.op_type || a.request_id,
              decision: a.decision || "pending",
              at: (a.decided_at || a.requested_at || 0) * 1000,
            })));
          })
          .catch(() => void 0);   // 拿不到留痕不影响会话本身
      })
      .catch((e: any) => {
        if (!alive) return;
        notify("error", e?.response?.status === 403 ? "这条会话不属于你" : errText(e, "打开会话失败"));
        onOpenFailed();
      })
      .finally(() => { if (alive) setLoadingSession(false); });
    return () => { alive = false; };
    // 只跟着要打开的会话走：其余都是稳定的 setter / 回调，或者正是这里要改的状态
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlSession]);

  // 长会话按轮分页取回来。翻页时**必须补偿滚动位置**：往顶上插内容会把当前视野
  // 整个推下去，用户刚读到的那一段就跑没了。补偿走 scrollTo 而不是直接写
  // scrollTop —— 直接写会被当成"用户翻上去了"，把跟随关掉。
  const loadEarlier = useCallback(async () => {
    if (!sessionId || earlier.loading || !earlier.hasMore) return;
    setEarlier((e) => ({ ...e, loading: true }));
    const el = bodyRef.current;
    const before = el ? el.scrollHeight - el.scrollTop : 0;
    try {
      const d = await ivyeaChatSession(sessionId, { before: earlier.from });
      const page = restoreSession(d?.session);
      setTurns((prev) => [...page.turns.map((t) => ({ ...t, id: uid(), restored: true })), ...prev]);
      setEarlier({ hasMore: page.hasMore, from: page.from, loading: false });
      requestAnimationFrame(() => {
        const node = bodyRef.current;
        if (node) scrollTo(node.scrollHeight - before);
      });
    } catch (e) {
      setEarlier((prev) => ({ ...prev, loading: false }));
      notify("error", errText(e, "更早的对话没能取回来"));
    }
  }, [sessionId, earlier.hasMore, earlier.from, earlier.loading, scrollTo, notify, bodyRef, setEarlier, setTurns]);

  /**
   * 回到某一句话之前。先 dry_run 问清楚会动哪些文件，列给用户看，确认了才动手。
   * 有文件在那之后被别人改过就不覆盖它们：只回退对话。
   */
  const rewindTo = useCallback(async (t: Turn) => {
    if (!sessionId) return;
    const mine = turns.filter((x) => x.role === "user");
    const turn = earlier.from + Math.max(0, mine.findIndex((x) => x.id === t.id));
    try {
      const plan = await ivyeaChatRewind({ session_id: sessionId, turn, expect: t.text, dry_run: true });
      if (!plan.ok) { notify("error", plan.detail || "没法回退"); return; }
      const restore = plan.restore || [];
      const bad = [...(plan.conflicts || []), ...(plan.skipped || [])];
      const go = await confirm({
        title: "回到这句话之前？",
        message: rewindConfirmMessage(restore, bad),
        confirmText: "回到这里", danger: true, icon: "↺",
      });
      if (!go) return;
      const out = await ivyeaChatRewind({
        session_id: sessionId, turn: plan.turn ?? turn, expect: t.text,
        files: !(plan.conflicts || []).length && restore.length > 0,
      });
      if (!out.ok) { notify("error", out.detail || "回退没有成功"); return; }
      const d = await ivyeaChatSession(sessionId);
      const page = restoreSession(d?.session);
      setTurns(page.turns.map((x) => ({ ...x, id: uid(), restored: true })));
      setEarlier({ hasMore: page.hasMore, from: page.from, loading: false });
      setComposerText(t.text);
      notify("success", out.restored?.length ? `已回退，恢复了 ${out.restored.length} 个文件` : "已回退");
    } catch (e) {
      notify("error", errText(e, "没法回退"));
    }
  }, [sessionId, turns, earlier.from, notify, confirm, setTurns, setEarlier, setComposerText]);

  return { loadingSession, loadEarlier, rewindTo };
}
