/**
 * 任务台 —— 全站的「一个任务入口」。
 *
 * 它把散在 25 个板块里的能力收到一句话后面：说需求 → Agent 匹配技能 → 调板块
 * 能力/MCP 拿真实数据 → 出结论 → 需要动线上数据时停下来问你。板块本身一个没动，
 * 只是从"用户要自己找的入口"变成"Agent 可以调用的能力"。
 *
 * 流式契约见 api/ivyeaAgent.ts：
 *   start / token / final / error          —— 一直都有
 *   step / skill_match / permission_request —— agent serve ≥ v1.9 才有；
 *                                              没有时自动退回自由文本叙述，不白屏。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../App";
import { imageRef } from "../../api/assistant";
import { restoreSession } from "../../lib/sessionRestore";
import { useConfirm } from "../../components/ConfirmDialog";
import { ToastProvider, useToast } from "../../components/toast";
import { CONSOLE_NEW_EVENT, sceneChips } from "../../lib/navRegistry";
import Icon from "../../components/Icon";
import { useStickToBottom } from "../../lib/useStickToBottom";
import { createTurnStream } from "../../lib/turnStream";
import type { ServerStats } from "../../lib/turnStats";
import StatsBar from "../../components/console/StatsBar";
import CollapseAllFeeds from "../../components/console/CollapseAllFeeds";
import SourceViewer from "../../components/console/SourceViewer";
import ContextMeter from "../../components/console/ContextMeter";
import DockMeta from "../../components/console/DockMeta";
import FolderPicker from "../../components/console/FolderPicker";
import Composer, { approvalPayload, type ComposerRef, type ComposerValue } from "../../components/console/Composer";
import ArtifactRail, { type RailApproval, type RailTodo } from "../../components/console/ArtifactRail";
import FollowUps from "../../components/console/FollowUps";
import FilePreview from "../../components/console/FilePreview";
import LiveDock from "../../components/console/LiveDock";
import {
  ivyeaAgentChatStream,
  ivyeaAgentSessionLive,
  ivyeaAwaitSessionAnswer,
  ivyeaChatCancel,
  ivyeaChatPermission,
  ivyeaChatQuestion,
  ivyeaChatRewind,
  ivyeaChatSession,
  type IvyeaChatAttachment,
  type IvyeaContextUsage,
  type IvyeaFileChange,
  type IvyeaPermissionRequest,
  type IvyeaQuestionRequest,
} from "../../api/ivyeaAgent";
import {
  consoleSessionApprovals,
  consoleSessionFiles,
  notifyConsoleSessionsChanged,
  type ConsoleFile,
} from "../../api/consoleSessions";
import { visionDescribe } from "../../api/ivyeaAgentAdmin";
import { ivyeaKnowledgeFile } from "../../api/ivyeaKnowledge";
import { splitModelId } from "../../components/console/ModelPicker";
import { getSettings, patchSettings } from "../../api/settings";
import { errText } from "../../lib/errText";
import { openSettings } from "../../lib/settingsNav";
import { PREFS_KEY, loadPrefs, uid, type Prefs, type Turn } from "./consoleModel";
import {
  assignFilesToTurns,
  previousQuestion,
  rewindConfirmMessage,
  sessionStatsOf,
  withApprovalDecision,
  isExternalSession,
} from "./console/derive";
import { useConsoleCatalog } from "./console/useConsoleCatalog";
import { useFollowUps } from "./console/useFollowUps";
import { useFollowUpQueue } from "./console/useFollowUpQueue";
import { useSessionAttachments } from "./console/useSessionAttachments";
import { useLegacyAssistantImport } from "./console/useLegacyAssistantImport";
import { AssistantTurnView, UserTurnView } from "./console/TurnViews";

/**
 * 嵌入模式（右下角悬浮球用）。
 *
 * 悬浮球以前是**另一份**简化实现：只有流式正文和一行工具叙述，没有审批档位、
 * 没有确认卡、没有步骤流、没有模型切换……而任务台这边一直在长。两份各自演化的
 * 结果就是"同一个 Agent，在两个入口下能力差一大截"。
 *
 * 所以不再补功能，而是**让悬浮球直接渲染这一份**。embedded 只关掉三件与"页面"
 * 绑定的事：读写地址栏、右侧产物栏、大 Hero。其余全部照旧 —— 以后任务台加什么，
 * 悬浮球自动就有。
 */
export type ConsoleEmbedProps = {
  embedded?: boolean;
  /** 嵌入模式下要打开的历史会话（外壳的历史列表选中的那条）。 */
  sessionId?: string;
  /** 会话 id 变化时回传给外壳（它要拿来高亮历史列表）。 */
  onSessionChange?: (id: string) => void;
  /** 数字一变就开新会话。嵌入模式专用 —— 见下面为什么不走全局事件。 */
  resetSignal?: number;
};

function ConsoleInner({ embedded = false, sessionId: embedSession = "",
                        onSessionChange, resetSignal = 0 }: ConsoleEmbedProps = {}) {
  const notify = useToast();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const location = useLocation();
  const { role, permissions } = useAuth();
  const visibility = useMemo(() => ({ isAdmin: role === "admin", permissions }), [role, permissions]);
  const scenes = useMemo(() => sceneChips(visibility), [visibility]);

  const prefs = useRef<Prefs>(loadPrefs());
  const [composer, setComposer] = useState<ComposerValue>({ text: "", ...prefs.current });
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  // 正在请求 agent 停这一轮（按钮转成"正在停止…"，防连点）。
  const [stopping, setStopping] = useState(false);
  const stoppingRef = useRef(false);
  /** 这一轮是被停掉的 —— 收尾时据此跳过跟进建议。 */
  const cancelledRef = useRef(false);
  const [sessionId, setSessionId] = useState("");
  // 技能 / 预设 / 主脑与 agent 版本能力 / @ 资料 / 工作区：见 console/useConsoleCatalog
  const catalog = useConsoleCatalog(notify);
  const { model, setModel, modelSwitchable, agentTakesAttachments, workspaces } = catalog;
  /**
   * 本会话选中的主脑（`provider:model`），逐轮下发。"" = 跟随 agent 的全局主脑。
   *
   * 刻意**不改全局**：agent 的模型是全局设置，真按全局切会把 ops 的其他用户和
   * 正在跑的定时任务一起换掉。想改全局走模型面板里的「设为默认」。
   */
  const [modelPick, setModelPick] = useState(prefs.current.model || "");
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
  /** 点开预览的那个产物。抽屉只有一个，和 SourceViewer 同理。 */
  const [previewFile, setPreviewFile] = useState<ConsoleFile | null>(null);
  // 跟进建议（见 console/useFollowUps）
  const follow = useFollowUps(prefs.current.followUps !== false);
  const { setItems: setFollowUps } = follow;
  // 会话附件；报告页「在任务台追问」带着 ?insight= 进来时那份报告也走这里。
  // 地址栏参数在下面那个预填 effect 里会被抹掉，所以首个渲染时就先记下来。
  const [insightToAttach] = useState(() => (embedded ? "" : new URLSearchParams(location.search).get("insight") || ""));
  const attachments = useSessionAttachments(notify, insightToAttach);
  const { docs, setDocs } = attachments;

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

  /** 产物归到哪一轮（按时间，见 console/derive.assignFilesToTurns）。 */
  const filesByTurn = useMemo(() => assignFilesToTurns(turns, sessionFiles), [turns, sessionFiles]);

  // 历史会话按轮分页：`from` 是本页最早的轮号，取更早一页时当游标传回去。
  const [earlier, setEarlier] = useState<{ hasMore: boolean; from: number; loading: boolean }>(
    { hasMore: false, from: 0, loading: false });

  const isAdmin = role === "admin";
  const [picked, setPicked] = useState<ComposerRef[]>([]);
  const [images, setImages] = useState<string[]>([]);
  const [loadingSession, setLoadingSession] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const started = turns.length > 0;
  // 底部统计条的数。执行中每 250ms 会随 elapsedMs 重算一次 —— 只是遍历轮次求和，
  // 比一次 markdown 重解析便宜好几个数量级。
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

  // ── 偏好持久化 ───────────────────────────────────────────────────────────
  useEffect(() => {
    // followUps 必须带上。这个 effect 是**整体覆盖**写回，漏一个字段就等于
    // 每次改工作区/档位都顺手把那个开关重置回默认。
    const next: Prefs = {
      workspace: composer.workspace,
      approval: composer.approval,
      skill: composer.skill,
      model: modelPick,
      followUps: follow.enabled,
      preset: composer.preset || "",
      system: composer.system || "",
    };
    prefs.current = next;
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(next)); } catch { /* ignore */ }
  }, [composer.workspace, composer.approval, composer.skill, composer.preset, composer.system,
      modelPick, follow.enabled]);

  useLegacyAssistantImport();

  // ── 跟随滚动 ─────────────────────────────────────────────────────────────
  //
  // 判据在 lib/useStickToBottom：**按用户意图（wheel/touch/键）判，不按滚动位置判**。
  // 位置判据在流式输出下必输 —— scroll 事件是异步派发的，每个 token 都会抢先把
  // scrollTop 拍回底部，用户往上翻的那一下永远量不到，手一松就被扯下来。
  const { atBottom, scrollToBottom, scrollTo, setFollow } =
    useStickToBottom(bodyRef, [turns, follow.items]);

  // 新一轮发出后，把那条问题滚到视野顶端（只做一次）。
  const pendingTopRef = useRef<string>("");
  useEffect(() => {
    const id = pendingTopRef.current;
    if (!id) return;
    const el = bodyRef.current;
    const node = el?.querySelector(`[data-turn="${id}"]`) as HTMLElement | null;
    if (!el || !node) return;
    pendingTopRef.current = "";
    // 走 scrollTo 而不是直接写 scrollTop：直接写会被 scroll 监听当成"用户翻上去了"，
    // 跟随就此关掉，后面的回答一个字都不跟。
    scrollTo(node.offsetTop - el.offsetTop - 8);
    setFollow(true);              // 之后照常跟随，直到用户自己往上翻
  }, [turns, scrollTo, setFollow]);

  // ── 新建工作区（从输入框那个下拉里进来）──────────────────────────────────
  //
  // 放在这里而不是只留在左栏：用户想换工作区时点的是输入框那个 chip，
  // 在那儿给出路，比让他去左栏找一个「+」自然得多。
  // 选一个目录就够了，名字取目录名 —— 原来连弹两个浏览器原生输入框，还要人手敲绝对路径。
  const [pickingWs, setPickingWs] = useState(false);
  const newWorkspace = useCallback(() => setPickingWs(true), []);
  const createWorkspace = (path: string) =>
    catalog.createWorkspace(path, (name) => setComposer((c) => ({ ...c, workspace: name })));

  // ── 侧边栏「新建任务」────────────────────────────────────────────────────
  const resetSession = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setTurns([]);
    setSessionId("");
    setTodos([]);
    setRailApprovals([]);
    setFileChanges([]);
    setSessionFiles([]);
    setFollowUps([]);
    setUsage(null);
    setCtxUsage(null);
    setServerStats(null);
    setBusy(false);
    setEarlier({ hasMore: false, from: 0, loading: false });
    setComposer((c) => ({ ...c, text: "" }));
  }, []);

  useEffect(() => {
    const handler = () => {
      resetSession();
      // 地址栏还留着 ?session= 的话，下面那个 effect 会立刻把旧会话又拉回来。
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

  // ?session= 打开左栏点选的历史会话。**不同于 ?q/?skill，它留在地址栏里** ——
  // 左栏靠它高亮当前会话，刷新/分享链接也要能回到同一条。
  // 打开哪条历史会话：页面模式看地址栏（左栏高亮、刷新、分享链接都靠它），
  // 嵌入模式听外壳传进来的 prop（悬浮球有自己的历史列表）。
  const urlSession = embedded
    ? embedSession
    : (new URLSearchParams(location.search).get("session") || "");
  useEffect(() => {
    if (!urlSession) return;
    if (urlSession === sessionId) return;      // 已经是当前会话，别重复拉
    let alive = true;
    setLoadingSession(true);
    abortRef.current?.abort();
    // 切会话先把上一条的数**清掉**再拉新的。留着不清是最糟的一种错：进度条和用量
    // 看起来有效，其实说的是刚才那条会话 —— 用户不会怀疑一个显示着数字的控件。
    setCtxUsage(null);
    setUsage(null);
    setServerStats(null);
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
        notify("error", e?.response?.status === 403
          ? "这条会话不属于你"
          : (errText(e, "打开会话失败")));
        if (embedded) onSessionChange?.("");
        else navigate("/console", { replace: true });
      })
      .finally(() => { if (alive) setLoadingSession(false); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlSession]);

  // ── 加载更早的对话 ───────────────────────────────────────────────────────
  //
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
  }, [sessionId, earlier.hasMore, earlier.from, earlier.loading, scrollTo, notify]);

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
      patch({ text: t.text });
      notify("success", out.restored?.length ? `已回退，恢复了 ${out.restored.length} 个文件` : "已回退");
    } catch (e) {
      notify("error", errText(e, "没法回退"));
    }
  }, [sessionId, turns, earlier.from, notify, confirm]);

  // ── 单条 assistant 轮次的原地更新 ────────────────────────────────────────
  const patchTurn = useCallback((id: string, patch: Partial<Turn> | ((t: Turn) => Partial<Turn>)) => {
    setTurns((prev) => prev.map((t) => (t.id === id ? { ...t, ...(typeof patch === "function" ? patch(t) : patch) } : t)));
  }, []);

  // ── 事件流 → 界面状态（直连与"接进活轮"共用同一份，见 lib/turnStream）──────
  const makeTurnStream = useCallback((aiId: string, extra?: {
    onSessionId?: (id: string) => void;
    onFinal?: (d: any) => void;
    onCancelled?: (d: any) => void;
  }) => createTurnStream({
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
  }), [patchTurn, notify]);

  /**
   * 接进一条**已经在跑**的轮次，把进度补进 aiId 这一格。
   *
   * 用在两处：断链之后（管子断了但轮次没断），以及打开一条正在跑的会话时。
   * 回 false = 接不上（老 agent 没有这个端点 / 这一轮已经收尾）。
   */
  const followLive = useCallback(async (
    sid: string, aiId: string, signal?: AbortSignal,
  ): Promise<boolean> => {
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
      // 同上：本地 abort（停不掉时的兜底、或离开这条会话）不代表那一轮结束了。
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
  }, [followLive, patchTurn]);

  // ── 审批决策 ─────────────────────────────────────────────────────────────
  const decide = useCallback(async (turnId: string, req: IvyeaPermissionRequest, choice: string) => {
    // 先乐观落地，避免用户以为没点上；失败再回退成未决。
    patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, choice));
    try {
      await ivyeaChatPermission({ request_id: req.request_id, session_id: req.session_id || sessionId, choice });
      setRailApprovals((prev) => [...prev, { title: req.title || req.op_type, decision: choice, at: Date.now() }]);
    } catch (e: any) {
      const status = e?.response?.status;
      // 409 = 这条已经被处理过了（多半是另一个页签点的）。**不能退回"未决"** ——
      // 那一步确实已经执行/拒绝了，把卡片变回可点只会让人再点一次、再撞一次 409。
      if (status === 409) {
        setRailApprovals((prev) => [...prev, { title: req.title || req.op_type, decision: choice, at: Date.now() }]);
        notify("info", errText(e, "这条审批已经被处理过了"));
        return;
      }
      // 404 = 已超时失效或 ops 重启丢了登记。同样不该退回未决 —— 它永远不会成功了。
      if (status === 404) {
        patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, "abort"));
        notify("error", "这条审批已失效（超时或服务重启），那一步没有执行。");
        return;
      }
      patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, undefined));
      notify("error", errText(e, "提交审批失败，请重试"));
    }
  }, [patchTurn, sessionId, notify]);

  // ── 发一轮 ───────────────────────────────────────────────────────────────
  const send = useCallback(async (raw?: string) => {
    const text = (raw ?? composer.text).trim();
    if (!text || busy) return;

    setFollowUps([]);
    setComposer((c) => ({ ...c, text: "" }));
    // 图和 @ 引用都是**这一轮**的东西，和文字一起清空。
    // 原来清在这个函数的末尾，于是：一轮动辄几分钟，这几分钟里图还挂在输入框上
    // （用户原话："文字出去了，但是图还显示在输入框里面"）；而中止/断链那两个
    // 分支中途 return，压根走不到那行清理，图就一直粘在下一轮上。
    // 后面用的是这两个局部快照，清 state 不影响这一轮要发的内容。
    const sentImages = images;
    const sentDocs = docs;
    const sentPicked = picked;
    setImages([]);
    setDocs([]);          // 同理：附件也别粘在下一轮上
    setPicked([]);
    const userTurn: Turn = {
      id: uid(), role: "user", text, images: sentImages,
      // 本轮发出去的附件名留在这一格里。刷新之后是从存档里按注入段落还原的
      // （sessionRestore.attachedDocs），两条路要显示成同一个样子。
      ...(sentDocs.length ? { docs: sentDocs.map((d) => ({ name: d.name, url: d.url })) } : {}),
      at: Date.now(),
    };
    const aiId = uid();
    const aiTurn: Turn = {
      id: aiId, role: "assistant", text: "", steps: [], skills: [], approvals: [], running: true,
      metrics: { startedAt: Date.now() },
    };
    // 顺手把这一轮之前的上下文抓下来 —— agent 掉线时兜底通道要靠它把对话接上。
    // 从更新函数里取而不是读 turns：send 的依赖里没有 turns，闭包读到的是旧值。
    setTurns((prev) => [...prev, userTurn, aiTurn]);
    setBusy(true);
    // **把刚发出的问题顶到视野上方**，答案在它下面生长 —— 这是主流对话产品的
    // 做法，也是"我发的问题看不到了"的正解：原先直接钉在最底部，长回答一出来
    // 就把问题和执行过程顶出屏幕，而那时候滚动又被强制拽回底部，翻都翻不上去。
    pendingTopRef.current = userTurn.id;

    // @ 引用：把选中条目的正文取出来随本轮带下去。取不到的跳过并说明，
    // 不要让用户以为引用了、实际什么都没带。
    let refSystem = "";
    if (sentPicked.length) {
      const parts: string[] = [];
      const failed: string[] = [];
      for (const r of sentPicked) {
        try {
          const d = await ivyeaKnowledgeFile(r.path);
          const body = String(d?.content || "").slice(0, 12000);
          if (body.trim()) parts.push(`### ${r.title}\n${body}`);
          else failed.push(r.title);
        } catch {
          failed.push(r.title);
        }
      }
      if (parts.length) {
        refSystem = "[用户显式引用的资料 —— 优先据此作答]\n" + parts.join("\n\n");
      }
      if (failed.length) notify("warn", `这些引用读不到，已跳过：${failed.join("、")}`);
    }

    // 图片有两条完全不同的用途，分开处理，不要互相拖累：
    //
    //   看图 —— ops 侧视觉旁路读成文字再带下去（主脑没有视觉，图直接发过去会被
    //           agent 拒）。只有 data URL 走得通：/vision/describe 明确只收
    //           data:image/。
    //   作图 —— 图**不进模型**。先在 ops 这边换成 ivyea-ref:// 短句柄，只把句柄
    //           告诉 agent，它拿句柄调 image_generate 就是图生图。让 base64 穿过
    //           工具参数是不可能的：光是抄一遍就能撑爆上下文，抄错一位图还废了。
    //           远程地址（比如上一轮出的图）本来就能直接当原图，原样带过去。
    let visionSystem = "";
    let imageRefSystem = "";
    const attachments: IvyeaChatAttachment[] = [];
    if (sentImages.length) {
      const local = sentImages.filter((u) => u.startsWith("data:"));
      const remote = sentImages.filter((u) => !u.startsWith("data:"));
      // **一张一张读**，不是一次把几张图丢过去拿回一整段文字：那样句柄和描述对不上
      // 号，模型下一轮说"第 2 张里的表格"就会张冠李戴。
      const failed: any[] = [];
      const read = await Promise.all(local.map(async (u) => {
        const [desc, handle] = await Promise.all([
          visionDescribe([u])
            .then((d) => ({ text: String(d?.text || "").trim(), by: String(d?.provider || "") }))
            .catch((e: any) => { failed.push(e); return { text: "", by: "" }; }),
          // 拿不到句柄就当没有 —— 把 undefined 拼进提示词，模型会拿着
          // "第 1 张：undefined" 去调作图，然后报一个谁也看不懂的错。
          imageRef(u).then(({ ref }) => (typeof ref === "string" ? ref.trim() : "")).catch(() => ""),
        ]);
        return { ...desc, ref: handle };
      }));
      if (failed.length) {
        const why = errText(failed[0], "图片没能读出来，这一轮按纯文字继续。可在「系统配置 → AI 服务」配一个视觉模型。");
        notify("error", failed.length > 1 ? `${failed.length} 张图没读出来：${why}` : why);
      }
      for (const r of read) {
        if (r.text) attachments.push({ kind: "image", ref: r.ref, by: r.by, text: r.text });
      }
      // 老 agent（< v1.15.3）不认识 attachments —— 那就还按老路子把这段文字塞进
      // system。**新 agent 上不要重复塞**：同一段描述在一轮里出现两遍纯属浪费上下文。
      if (!agentTakesAttachments && attachments.length) {
        visionSystem = "[用户附图 —— 由视觉模型读出的内容]\n" +
          attachments.map((a, i) => `第 ${i + 1} 张${a.by ? `（${a.by}）` : ""}：\n${a.text}`).join("\n\n");
      }
      const handles = [...read.map((r) => r.ref).filter(Boolean), ...remote];
      if (handles.length) {
        imageRefSystem =
          "[用户附图的原图句柄]\n" +
          handles.map((h, idx) => `第 ${idx + 1} 张：${h}`).join("\n") +
          "\n要以这些图为原图作图/改图时，把对应句柄原样填进 image_generate 的 image_urls。";
      }
    }

    // 会话附件（文档）。**放在图片那个 if 之外** —— 只传文档不传图也要带下去。
    // agent 按 kind 分流成独立的一段，有自己的份数和字数上限，不跟图片挤同一个池子。
    for (const d of sentDocs) {
      if (d.text) attachments.push({ kind: "document", name: d.name, ref: d.url, text: d.text });
    }

    const startedAt = Date.now();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let liveSid = sessionId;
    /** 断链后从落盘里捞回来的回答（正常路径下是空的，正文在 stream.text()）。 */
    let recovered = "";
    const sentAt = Math.floor(Date.now() / 1000);
    const { plan_mode, approval } = approvalPayload(composer.approval);

    const tick = window.setInterval(
      () => patchTurn(aiId, { elapsedMs: Date.now() - startedAt }),
      250,
    );

    // 事件 → 界面状态只此一份（lib/turnStream）。**从别处接进这一轮时走的是同一份**
    // —— 自己发起看到的过程，和切回来看到的过程，必须是同一个东西。
    const stream = makeTurnStream(aiId, {
      onSessionId: (id) => {
        // 新会话要**立刻**进左栏。原来只在整轮跑完时广播一次，而一轮动辄几分钟 ——
        // 这段时间里左栏看不见这条会话，用户只能刷新整页才看到它。
        if (id !== liveSid) notifyConsoleSessionsChanged(id);
        liveSid = id;
        setSessionId(id);
        // 新会话的 id 此前只存进内存 state，没进网址。切换页面再切回时组件重建，
        // 找不到该恢复哪条会话，界面回空白 —— 用户会以为指令没发出去，然后把同一句
        // 话再打一遍（真实投诉就是这么来的）。把 id 同步写进 URL，让「新建会话」和
        // 「点历史会话」走同一套 ?session= 恢复逻辑。
        //
        // replace 不污染后退历史；读的是 window.location 而不是渲染闭包里的
        // urlSession —— 这个回调活在流里，闭包是发消息那一刻的旧值。
        if (embedded) {
          onSessionChange?.(id);
        } else if (new URLSearchParams(window.location.search).get("session") !== id) {
          navigate(`/console?session=${encodeURIComponent(id)}`, { replace: true });
        }
      },
      onFinal: (d) => {
        if (d?.session_id) setSessionId(d.session_id);
        if (d?.usage) setUsage(d.usage);
      },
      onCancelled: () => { cancelledRef.current = true; },
    });

    try {
      await ivyeaAgentChatStream(
        {
          message: text,
          session_id: sessionId || undefined,
          workspace: composer.workspace && composer.workspace !== "默认工作区" ? composer.workspace : undefined,
          skill: composer.skill || undefined,
          auto_skill: !composer.skill,
          // 本轮主脑。老 agent 不认识这个字段会直接忽略，且没选模型时 ops 后端
          // 会整个剔除它 —— 两个方向都安全。
          model: modelSwitchable && modelPick ? modelPick : undefined,
          plan_mode,
          approval,
          // 目标模式：达成之前不收尾。只在打开时下发 —— 关着的时候整个字段消失，
          // 老 agent 收到的 payload 与加这个开关之前逐字一致。
          goal_mode: composer.goal || undefined,
          // 人设排最前：它定义"以什么身份、什么判断标准作答"，逻辑上先于本轮材料。
          system: [
            composer.system ? "[角色设定 —— 按这个身份和判断标准作答]\n" + composer.system : "",
            visionSystem,
            imageRefSystem,
            refSystem,
          ].filter(Boolean).join("\n\n") || undefined,
          // 附图走 attachments，agent 会把它并进**这一轮的 user 消息**（跟着历史和
          // 存档走）；塞在 system 里的话，system 每轮重建、落盘时被本轮那份覆盖，
          // 下一轮模型手里一个字都没有，只能否认自己看过图。
          attachments: attachments.length ? attachments : undefined,
          persist: true,
          inject_retrieval: true,
          // 要模型的思考流：活动行上"它在想什么"比"它在调哪个工具"更贴近现在发生了什么。
          // 老 agent 不认识这个字段会直接忽略，老前端根本不会发它 —— 两个方向都安全。
          stream_reasoning: true,
          stream_cards: true,
          // 这一端有人在看，也画得出选项卡 —— 模型拿不准时才该把岔路弹过来。
          // 不带这个字段的调用方（服务端自己读流的那几处）不会收到选项卡。
          interactive: true,
          ops_context: { board: "console", pathname: "/console" },
        },
        stream.handlers,
        { signal: ctrl.signal },
      );
    } catch (e: any) {
      stream.finish();
      if (ctrl.signal.aborted) {
        patchTurn(aiId, (t) => ({ running: false, text: t.text || "（已停止）" }));
        window.clearInterval(tick);
        setBusy(false);
        abortRef.current = null;
        return;
      }
      // serve 明说失败（模型报错/额度不足）不走这里：那是 error 事件，由 turnStream 的
      // onError 当场写进气泡。到这里的都是传输层的问题。
      if (liveSid) {
        // 传输断链，但 serve 端的轮次独立继续执行 —— 不重发（重发会把同一个多分钟的
        // agentic 轮次再跑一遍），**改为接回活轮日志**：断的只是这根管子，进度一条
        // 都没丢，重新接上就能继续看它跑，而不是干等一个结果。
        // 接不上（老 agent 没有这个端点）才退回轮询落盘的回答。
        const followed = await followLive(liveSid, aiId, ctrl.signal);
        if (!followed) {
          patchTurn(aiId, { text: "连接中断，但模型仍在后台继续，正在等待结果…" });
          const answer = await ivyeaAwaitSessionAnswer(liveSid, sentAt);
          if (answer) { recovered = answer; patchTurn(aiId, { text: answer }); }
          else patchTurn(aiId, { failed: true, text: "这轮时间较长，后台仍在处理；完成后可在会话历史里查看。" });
        }
      } else {
        // 连会话都没建起来、一个字也没出来：把原因和去处写清楚，不悄悄换别的模型顶替。
        const why = String(e?.message || "请求失败");
        patchTurn(aiId, { failed: true, running: false, text: /fetch|network|HTTP 50[234]/i.test(why)
          ? `IvyeaAgent 没连上，这句话没发出去。到 [系统配置 → AI 模型](/hub-settings#conn:ai) 看它的状态。\n\n（${why}）` : why });
      }
    } finally {
      stream.finish();         // 没落地的那一帧 + 最后一批思考，收尾时补进去
      window.clearInterval(tick);
      // 这一轮完了通知左栏再取一次：预览、时间要更新，而标题是服务端跑完这一轮才
      // 由模型起的（SessionRail 收到这条会延后再补取一次，正好接住它）。
      if (liveSid) notifyConsoleSessionsChanged(liveSid);
      patchTurn(aiId, (t) => ({
        running: false,
        elapsedMs: Date.now() - startedAt,
        // 收尾时刻只在这一轮**真的结束**时才记。按停止走的是 /chat/cancel，agent
        // 确认停住后这条流会正常收尾（照写）；而"停不掉、只好断流"那条兜底路径下
        // 轮次还在 agent 那边跑，那时候写一行"结束于 09:49"就是在撒谎。
        ...(ctrl.signal.aborted ? {} : { endedAt: Date.now() }),
        // 断链/取消的轮次也把测到的部分留下 —— 半截数据仍然能说明"卡在哪"，
        // 整轮丢弃反而让统计条在最需要解释的那一轮上变成空白。
        metrics: {
          ...(t.metrics || { startedAt }),
          firstTokenAt: stream.firstTokenAt() || undefined,
          lastTokenAt: stream.lastTokenAt() || undefined,
          usage: stream.usage() || t.metrics?.usage,
        },
      }));
      setBusy(false);
      abortRef.current = null;
    }

    notifyConsoleSessionsChanged();     // 新会话进左栏 / 已有会话更新时间
    const answered = recovered || stream.text();
    // 被用户停掉的轮次不跑跟进建议：那是**又一次模型调用**，而他刚说的是"别做了"。
    if (answered.trim() && !cancelledRef.current) void follow.load(text, answered);
    cancelledRef.current = false;
    // images / picked 必须在依赖里：send 里读了它们。漏掉的话这个回调会闭包住
    // 旧值 —— 贴完图不打字直接发，图就丢了（之前靠"总会先打字"侥幸没暴露）。
  }, [composer, busy, sessionId, images, docs, picked, agentTakesAttachments,
      patchTurn, notify, follow.load]);

  /**
   * 点正文里的图 → 收进输入框，作为下一轮的原图。
   *
   * 用事件委托而不是给 MarkdownReport 传回调：那个渲染器是七八个板块共用的纯展示
   * 组件，不该认识任务台。它只在图上留了 `data-md-img`，谁想用谁自己接。
   */
  const pickAnswerImage = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const src = (e.target as HTMLElement)?.dataset?.mdImg;
    if (!src) return;
    setImages((prev) => {
      if (prev.includes(src)) return prev;
      if (prev.length >= 4) {
        notify("warn", "最多带 4 张图，先去掉一张再选。");
        return prev;
      }
      notify("success", "已把这张图放进输入框，说一下要怎么改。");
      return [...prev, src];
    });
  }, [notify]);



  // 轮次跑着的时候用户又说的话：插进当前这一轮或排到下一轮（见 console/useFollowUpQueue）
  const followQueue = useFollowUpQueue({ sessionId, busy, turns, send, notify });
  const { queue } = followQueue;

  /** 回答一张选项卡。答不上去（超时/已被别的页签答了）就照实说，别装作点成功了。 */
  const answerQuestion = useCallback(async (
    turnId: string, req: IvyeaQuestionRequest, answers: Record<string, string>,
  ) => {
    try {
      // session_id 是**归属凭据**，不是可选的补充信息：ops 按"这条会话是不是你的"
      // 放行（那份归属落在库里，ops 重启还在）。req.session_id 是 agent 发卡时带的，
      // 优先用它 —— 页面上的 sessionId 在极少数时序下还没落定。
      await ivyeaChatQuestion({
        request_id: req.request_id,
        session_id: req.session_id || sessionId,
        answers,
      });
      patchTurn(turnId, (t) => ({
        questions: (t.questions || []).map((q) =>
          q.req.request_id === req.request_id ? { ...q, answers } : q),
      }));
    } catch (e: any) {
      notify("warn", errText(e, "这张选项卡已经失效（多半是超时后按推荐项继续了）"));
      patchTurn(turnId, (t) => ({
        questions: (t.questions || []).map((q) =>
          q.req.request_id === req.request_id ? { ...q, auto: true } : q),
      }));
    }
  }, [sessionId, notify, patchTurn]);

  /**
   * 真·停止。
   *
   * 此前这里只有一行 `abortRef.current?.abort()` —— 那不是停止，是"我不看了"：
   * 轮次在 agent 那边照跑照烧 token（用户原话："有的任务不想做了却无法终止，
   * 难道要一直烧 token 吗"）。现在先让 agent 真停下来，再收尾。
   *
   * 三条路都必须说实话：
   *   · 停住了 → 等 agent 的 `cancelled` 事件把这一轮收尾（正文和落盘都在里面）；
   *   · 这条会话本来就没在跑（刚好收尾了）→ 断流即可，别显示"已停止"；
   *   · 停不掉（老 agent 没这个端点 / agent 挂了）→ 明说后台可能还在跑，
   *     绝不能让界面显示"已停止"而它其实还在花钱。
   */
  const stop = useCallback(async () => {
    if (stoppingRef.current) return;             // 连点两下不该发两次
    const sid = sessionId;
    if (!sid) {
      abortRef.current?.abort();                 // 会话还没建起来，只能断流
      return;
    }
    stoppingRef.current = true;
    setStopping(true);
    try {
      const out = await ivyeaChatCancel({ session_id: sid });
      if (out?.cancelled) {
        // 排着的追加指令一并作废：任务都不想做了，那几句话更不该自己跑起来。
        const dropped = followQueue.clear();
        notify("info", dropped
          ? `已停止这一轮，${dropped} 条待发的追加指令也一并取消。已经跑出来的内容都留着。`
          : "已停止这一轮。已经跑出来的内容都留着。");
        // 不立刻 abort：`cancelled` 事件里带着这一轮的正文，而且 agent 要在那之前
        // 把执行过程和时间账落盘。给它 6 秒，超时再断流兜底。
        //
        // **只掐这一轮那个 controller**，不是"6 秒后 abort 当时的 abortRef" ——
        // 用户停完马上又发了一句的话，那个引用早换成新一轮的了，会把刚发的这轮掐掉。
        const stoppingCtrl = abortRef.current;
        window.setTimeout(() => stoppingCtrl?.abort(), 6000);
      } else {
        abortRef.current?.abort();
        notify("info", "这一轮刚好已经结束了。");
      }
    } catch (e: any) {
      abortRef.current?.abort();
      notify("warn", errText(e, "没能停掉这一轮（agent 版本过旧或没连上）：已停止查看，但后台可能还在跑"));
    } finally {
      stoppingRef.current = false;
      setStopping(false);
    }
  }, [sessionId, followQueue.clear, notify]);


  /**
   * 把选中的模型写成**全局默认**（写 ops 的系统配置，再由后端下推给 agent）。
   *
   * 换 provider 时必须把 ops 存的那把 key 一起清空 —— sync_model_settings 会把
   * `ivyea_agent_api_key` 推成**新 provider** 对应的环境变量：拿 A 家的 key 覆盖
   * B 家的，B 家原本配好的 key 就这么没了，而且毫无征兆。清空只是"不再下推"，
   * agent 自己 .env 里各家已有的 key 一个都不动。
   */
  const setModelAsDefault = useCallback(async (id: string) => {
    const { provider, model: picked } = splitModelId(id);
    if (!provider || !picked) return;
    try {
      const cur = await getSettings();
      const changingProvider = String(cur?.settings?.ivyea_agent_provider || "") !== provider;
      await patchSettings({
        ivyea_agent_provider: provider,
        ivyea_agent_model: picked,
        ...(changingProvider ? { ivyea_agent_api_key: "", ivyea_agent_base_url: "" } : {}),
      });
      // 已经是默认了，就不该再逐轮覆盖 —— 留着的话用户以后改了默认却不生效。
      setModelPick("");
      setModel(picked);
      notify("success", `已把 ${picked} 设为默认主脑（对所有用户和定时任务生效）`);
    } catch (e: any) {
      notify("error", errText(e, "设为默认失败"));
    }
  }, [notify]);

  const patch = (p: Partial<ComposerValue>) => setComposer((c) => ({ ...c, ...p }));

  const composerNode = (compact: boolean) => (
    <Composer
      value={composer}
      onChange={patch}
      onSubmit={() => void send()}
      onFollowUp={(text) => void followQueue.followUp(text)}
      stopping={stopping}
      queue={queue}
      onQueueRemove={followQueue.remove}
      onStop={stop}
      onAttach={attachments.attach}
      busy={busy}
      attaching={attachments.attaching}
      skills={catalog.skills}
      workspaces={workspaces}
      workspacePaths={catalog.wsPaths}
      onNewWorkspace={isAdmin ? newWorkspace : undefined}
      references={catalog.references}
      picked={picked}
      onPickedChange={setPicked}
      scenes={scenes}
      presets={catalog.presets}
      onNewTask={resetSession}
      images={images}
      docs={docs}
      onDocsChange={setDocs}
      onDocToKnowledge={attachments.toKnowledge}
      onImagesChange={setImages}
      modelLabel={model}
      modelValue={modelPick}
      onModelChange={setModelPick}
      modelSwitchable={modelSwitchable}
      onModelSettings={() => openSettings()}
      onModelDefault={setModelAsDefault}
      autoFocus={!compact}
      compact={compact}
    />
  );

  return (
    <div className={"cc-page" + (embedded ? " cc-embedded" : "")}>
      <div className="cc-main">
        {loadingSession ? (
          <div className="cc-hero">
            <div className="cc-thinking"><span className="spin" /> 正在打开会话…</div>
          </div>
        ) : !started ? (
          /* ── Hero 态 ───────────────────────────────────────────────── */
          /* Hero 版式对标 DeepSeek Harness：**只有 logo + 一行标题**。
             原来那两行副标题（"说一句需求就行 —— Ivyea 会挑技能、调板块能力…"）
             是写给第一次来的人看的，但首页是每天都要经过的地方 —— 一句每天都
             要读一遍、读完什么也不用做的话，就是噪音。它的内容已经在使用手册里。 */
          <div className="cc-hero">
            {/* 嵌入模式（悬浮球）里 Hero 只留一行小字：面板本来就只有几百像素高，
                44px 的 logo + 24px 大标题会把输入框顶到看不见的地方。 */}
            <div className="cc-hero-brand">
              {!embedded && <img src="/ivyea-logo.png" alt="Ivyea" className="cc-hero-logo" />}
              <h1 className="cc-hero-title">{embedded ? "有什么可以帮你？" : "意念所至，行动随行"}</h1>
            </div>
            <div className="cc-hero-composer">{composerNode(false)}</div>
            {/* 悬浮窗里也给常用场景：空白窗口里只有一句问候，用户不知道能问什么 */}
            {scenes.length > 0 && (
              <div className="cc-scenes">
                {scenes.map((s) => (
                  <button
                    key={s.label}
                    type="button"
                    className="cc-scene"
                    onClick={() => { patch({ text: s.prompt }); }}
                    title={s.prompt}
                  >
                    <Icon name={s.icon} size={15} />{s.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          /* ── 会话态 ────────────────────────────────────────────────── */
          <>
            {/*
              * `scrolled` = 还没滚到底。底部那层渐隐（静谧/琉璃皮肤的
              * .cc-thread-wrap::after）只在这时候才该出现 —— 它的意思是"下面还有，
              * 正滚过去"。已经到底了还罩着，就变成把**最后那点内容**（回答的末行、
              * 「复制/重新生成」那一行）蒙上一层灰，看起来像渲染糊了。
              * 用户原话：复制按钮好像有点模糊。
              */}
            <div className={"cc-thread-wrap" + (atBottom ? "" : " scrolled")}>
              <div className="cc-thread scroll-thin" ref={bodyRef}>
                {/*
                  * 内层这一圈是为了**把内容顶到底部**（margin-top:auto）。
                  * 对话短的时候，内容原本贴在页面最上面，中间空出一大片 —— 而正在跑
                  * 的执行叙述恰恰长在最下面，于是用户盯着的输入框上方是一片空白，
                  * 要抬头去屏幕顶上找状态。内容不满一屏时贴底，超过一屏时 auto 失效、
                  * 照常滚动，两种情况都对。
                  */}
                <div className="cc-thread-inner">
                {earlier.hasMore && (
                  <div className="cc-earlier">
                    <button type="button" onClick={() => void loadEarlier()} disabled={earlier.loading}>
                      {earlier.loading ? "正在取…" : `加载更早的对话（还有 ${earlier.from} 轮）`}
                    </button>
                  </div>
                )}
                {turns.map((t, ti) => {
                  if (t.role === "user") {
                    return <UserTurnView key={t.id} turn={t} onRewind={(x) => void rewindTo(x)}
                                         canRewind={!!sessionId && !isExternalSession(sessionId) && !!t.text && !busy} />;
                  }
                  // 重新生成 = 重发最近那条提问；正在跑、或恢复出来的半截会话找不到提问时不给
                  const q = busy ? null : previousQuestion(turns, ti);
                  return (
                    <AssistantTurnView
                      key={t.id}
                      turn={t}
                      files={filesByTurn.get(t.id) || []}
                      onRegenerate={q === null ? undefined : () => void send(q)}
                      onPickImage={pickAnswerImage}
                      onOpenFile={setPreviewFile}
                      onDecide={(req, choice) => void decide(t.id, req, choice)}
                      onAnswer={(req, picked) => void answerQuestion(t.id, req, picked)}
                      onSwitchToAsk={() => patch({ approval: "ask" })}
                    />
                  );
                })}
                {!busy && (
                  <FollowUps
                    items={follow.items}
                    loading={follow.loading}
                    enabled={follow.enabled}
                    onToggle={follow.toggle}
                    onPick={(q) => void send(q)}
                  />
                )}
                </div>
              </div>
              {/* 脱离底部才出现 —— 跟随已经关掉了，得给一条回去的路。 */}
              {!atBottom && (
                <button type="button" className="cc-tobottom" onClick={scrollToBottom}
                        title="回到最新内容">
                  ↓ 回到底部
                </button>
              )}
            </div>
            <div className="cc-dock">
              {/* 跑起来之后，"现在在干什么 / 接下来干什么"钉在输入框上方，不随对话滚走。
                  长任务里对话区早就滚出去几屏了，把状态留在那上面等于没有状态。 */}
              <LiveDock
                running={busy && !atBottom}
                steps={liveTurn?.steps || []}
                reasoning={liveTurn?.reasoning || ""}
                elapsedMs={liveTurn?.elapsedMs}
                todos={todos}
                onStop={stop}
              />
              {composerNode(true)}
              {/* 进度条和统计条同一行：它们回答的是同一类问题（这轮花了多少），
                  分两行钉在输入框底下会把对话区又压掉一截。DockMeta 保证这一行
                  **永远不换行**（装不下就缩字号）—— 折行会把输入框整块往上顶。 */}
              <DockMeta>
                <ContextMeter usage={ctxUsage} />
                <StatsBar stats={sessionStats} />
                {/* 一键收起所有轮次的执行过程。摆在这一行是因为它从头到尾都在视野里 ——
                    放滚动区顶部的话，人往下翻着看过程时它就滚没了。 */}
                <CollapseAllFeeds />
              </DockMeta>
            </div>
          </>
        )}
      </div>

      {/* 引用来源里的站内原文查看器。挂在这里而不是每条引用各自持有一个：
          一屏可能有十几条引用，浮层只该有一个。 */}
      <SourceViewer />

      {pickingWs && <FolderPicker onClose={() => setPickingWs(false)} onPick={(p) => void createWorkspace(p)} />}

      {/* 产物预览抽屉。和引用查看器一样只该有一个：一屏可能有十几张文件卡片。 */}
      {previewFile && (
        <FilePreview file={previewFile} onClose={() => setPreviewFile(null)} />
      )}

      {/* 产物栏在悬浮球里放不下，也不该放：面板的价值是"不离开当前页面问一句"，
          真要看产物/待办/审批留痕，点开任务台。 */}
      {!embedded && <ArtifactRail
        answers={turns.filter((t) => t.role === "assistant" && !t.failed).map((t) => t.text)}
        todos={todos}
        fileChanges={fileChanges}
        files={sessionFiles}
        approvals={railApprovals}
        sessionId={sessionId}
        model={model}
        readOnly={readOnly}
        usage={usage}
      />}
    </div>
  );
}

export default function Console(props: ConsoleEmbedProps = {}) {
  return (
    <ToastProvider>
      <ConsoleInner {...props} />
    </ToastProvider>
  );
}
