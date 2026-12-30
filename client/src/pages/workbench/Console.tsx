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
 *
 * 这个文件只是**组装根**（2026-12-09 解耦复查，上限 400 行由 scripts/check-agent-neutral.mjs 守）：
 *   console/useSessionState   会话状态（轮次 / 产物 / 用量 / 分页）
 *   console/useComposerState  输入框、本会话主脑、附图、偏好落盘
 *   console/useLiveTurn       事件流 → 轮次；接进正在跑的轮次
 *   console/useSendTurn       发一轮（附件整理在 prepareTurnInput）
 *   console/useStopTurn       真·停止
 *   console/useTurnDecisions  审批卡 / 选项卡
 *   console/useSessionLoader  打开历史会话 / 翻更早 / 回退
 *   console/useConsoleEntry   新建任务 / 悬浮球重置 / 地址栏预填与会话 id
 *   console/ConsoleViews      Hero 与对话区两种版面
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../App";
import { useConfirm } from "../../components/ConfirmDialog";
import { ToastProvider, useToast } from "../../components/toast";
import { sceneChips, type SceneChip } from "../../lib/navRegistry";
import { useStickToBottom } from "../../lib/useStickToBottom";
import SourceViewer from "../../components/console/SourceViewer";
import FolderPicker from "../../components/console/FolderPicker";
import Composer from "../../components/console/Composer";
import ArtifactRail from "../../components/console/ArtifactRail";
import { roundsOf } from "./console/derive";
import FilePreview from "../../components/console/FilePreview";
import type { ConsoleFile } from "../../api/consoleSessions";
import { openSettings } from "../../lib/settingsNav";
import { useConsoleCatalog } from "./console/useConsoleCatalog";
import { useTurnTuning } from "./console/useTurnTuning";
import { useConsoleModel } from "./console/useConsoleModel";
import { useFollowUps } from "./console/useFollowUps";
import { useFollowUpQueue } from "./console/useFollowUpQueue";
import { useSessionAttachments } from "./console/useSessionAttachments";
import { useLegacyAssistantImport } from "./console/useLegacyAssistantImport";
import { useSessionState } from "./console/useSessionState";
import { useComposerState, usePersistPrefs } from "./console/useComposerState";
import { useLiveTurn } from "./console/useLiveTurn";
import { usePinNewQuestion, useSendTurn } from "./console/useSendTurn";
import { useStopTurn } from "./console/useStopTurn";
import { useTurnDecisions } from "./console/useTurnDecisions";
import { useSessionLoader } from "./console/useSessionLoader";
import { useBotHandoff } from "./console/useBotHandoff";
import { useConsoleEntry } from "./console/useConsoleEntry";
import { ConsoleHero, ConsoleThread, type ThreadActions } from "./console/ConsoleViews";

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
  /** 嵌入员工专属会话时，只能在指定会话内输入，不能转成空白任务。 */
  fixedChat?: { label: string; examples: SceneChip[]; draft?: string };
  /** 会话 id 变化时回传给外壳（它要拿来高亮历史列表）。 */
  onSessionChange?: (id: string) => void;
  /** 数字一变就开新会话。嵌入模式专用 —— 见下面为什么不走全局事件。 */
  resetSignal?: number;
};

function ConsoleInner({ embedded = false, sessionId: embedSession = "", fixedChat,
                        onSessionChange, resetSignal = 0 }: ConsoleEmbedProps = {}) {
  const notify = useToast();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const location = useLocation();
  const { role, permissions } = useAuth();
  const isAdmin = role === "admin";
  const visibility = useMemo(() => ({ isAdmin, permissions }), [isAdmin, permissions]);
  const scenes = useMemo(() => fixedChat?.examples ?? sceneChips(visibility), [fixedChat, visibility]);

  const session = useSessionState();
  const { turns, sessionId, busy } = session;
  const rounds = useMemo(() => roundsOf(turns), [turns]);
  // 技能 / 预设 / 主脑与 agent 版本能力 / @ 资料 / 工作区：见 console/useConsoleCatalog
  const catalog = useConsoleCatalog(notify);
  const { workspaces } = catalog;
  const agentModel = useConsoleModel(sessionId, busy);
  const { model, setModel, modelSwitchable, agentTakesAttachments } = agentModel;
  const input = useComposerState(notify, setModel);
  const { composer, setComposer, patch } = input;
  const tuning = useTurnTuning(sessionId, agentModel.brief, modelSwitchable, input.modelPick, input.setModelPick);
  // 跟进建议（见 console/useFollowUps）
  const follow = useFollowUps(input.prefs.current.followUps !== false);
  usePersistPrefs(input.prefs, composer, input.modelPick, follow.enabled);
  // 会话附件；报告页「在任务台追问」带着 ?insight= 进来时那份报告也走这里。
  // 地址栏参数在入口那个预填 effect 里会被抹掉，所以首个渲染时就先记下来。
  const [insightToAttach] = useState(() => (embedded ? "" : new URLSearchParams(location.search).get("insight") || ""));
  const attachments = useSessionAttachments(notify, insightToAttach);
  useLegacyAssistantImport();

  /** 点开预览的那个产物。抽屉只有一个，和 SourceViewer 同理。 */
  const [previewFile, setPreviewFile] = useState<ConsoleFile | null>(null);
  /** 这一轮是被停掉的 —— 收尾时据此跳过跟进建议。 */
  const cancelledRef = useRef(false);

  // ── 跟随滚动 ── 判据在 lib/useStickToBottom：**按用户意图（wheel/touch/键）判，不按滚动位置判**。
  const bodyRef = useRef<HTMLDivElement>(null);
  const { atBottom, scrollToBottom, scrollTo, setFollow } = useStickToBottom(bodyRef, [turns, follow.items, agentModel.brief?.native_session_id]);

  // ── 新建工作区（从输入框那个下拉里进来）── 选一个目录就够了，名字取目录名。
  const [pickingWs, setPickingWs] = useState(false);
  const newWorkspace = useCallback(() => setPickingWs(true), []);
  const createWorkspace = (path: string) =>
    catalog.createWorkspace(path, (name) => setComposer((c) => ({ ...c, workspace: name })));

  const { reset: resetState } = session;
  const { setItems: setFollowUps } = follow;
  const resetSession = useCallback(() => {
    resetState();
    setFollowUps([]);
    setComposer((c) => ({ ...c, text: "" }));
  }, [resetState, setFollowUps, setComposer]);
  const entry = useConsoleEntry({ embedded, embedSession, resetSignal, onSessionChange, location, navigate,
                                  resetSession, setComposer });

  const live = useLiveTurn(session, notify, setModel);
  const decisions = useTurnDecisions(session, notify);
  const setComposerText = useCallback((text: string) => patch({ text }), [patch]);
  const loader = useSessionLoader({
    session, urlSession: entry.urlSession, attachLiveTurn: live.attachLiveTurn, setFollowUps,
    onOpenFailed: entry.leaveSession, setComposerText, bodyRef, scrollTo, notify, confirm,
  });
  const seeded = useRef(false);
  useEffect(() => {
    if (seeded.current || !fixedChat?.draft || loader.loadingSession || !sessionId || sessionId !== embedSession) return;
    seeded.current = true;
    setComposer(c => c.text ? c : { ...c, text: fixedChat.draft! });
  }, [fixedChat, loader.loadingSession, sessionId, embedSession, setComposer]);
  const { send, pendingTopRef } = useSendTurn({
    session, live, notify, composer, setComposer, modelPick: tuning.modelPick,
    modelSwitchable: tuning.switchable, reasoningEffort: tuning.effort, agentTakesAttachments,
    images: input.images, setImages: input.setImages, docs: attachments.docs, setDocs: attachments.setDocs,
    picked: input.picked, setPicked: input.setPicked, loadFollowUps: follow.load, setFollowUps,
    cancelledRef, onNewSessionId: entry.onNewSessionId,
  });
  usePinNewQuestion(pendingTopRef, bodyRef, turns, scrollTo, setFollow);
  // 轮次跑着的时候用户又说的话：插进当前这一轮或排到下一轮（见 console/useFollowUpQueue）
  const followQueue = useFollowUpQueue({ sessionId, busy, turns, send, notify });
  const { stop, stopping } = useStopTurn(session, followQueue.clear, notify);

  const botAllowed = isAdmin || permissions.includes("agents");
  const bot = useBotHandoff({ sessionId, docs: attachments.docs, images: input.images, picked: input.picked,
                              attaching: !!attachments.attaching, notify, enabled: botAllowed, reasoningEffort: tuning.botEffort });
  const composerNode = (compact: boolean) => (
    <Composer
      value={composer}
      placeholder={fixedChat ? `给${fixedChat.label}发消息…` : !compact && !embedded ? "告诉 Ivyea 你想做什么…" : undefined}
      onChange={patch}
      onSubmit={() => void send()}
      onBot={(goal) => void bot.submit(goal)}
      botEnabled={botAllowed && !fixedChat}
      openingBot={bot.opening}
      onFollowUp={(text) => void followQueue.followUp(text)}
      stopping={stopping}
      queue={followQueue.queue}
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
      picked={input.picked}
      onPickedChange={input.setPicked}
      scenes={scenes}
      presets={catalog.presets}
      onNewTask={fixedChat ? undefined : resetSession}
      images={input.images}
      docs={attachments.docs}
      onDocsChange={attachments.setDocs}
      onDocToKnowledge={attachments.toKnowledge}
      onImagesChange={input.setImages}
      modelLabel={agentModel.brief?.tuning?.current || agentModel.brief?.chip || model}
      modelValue={tuning.modelPick}
      tuning={tuning}
      modelLockedHint={agentModel.modelLock.hint}
      onModelChange={tuning.setModelPick}
      modelSwitchable={tuning.switchable}
      onModelSettings={() => openSettings(agentModel.modelLock.section)}
      onModelDefault={input.setModelAsDefault}
      autoFocus={!compact}
      compact={compact}
    />
  );

  const act: ThreadActions = {
    loadEarlier: () => void loader.loadEarlier(),
    rewind: (t) => void loader.rewindTo(t),
    send: (q) => void send(q),
    pickImage: input.pickAnswerImage,
    openFile: setPreviewFile,
    decide: (id, req, choice) => void decisions.decide(id, req, choice),
    answer: (id, req, answers) => void decisions.answerQuestion(id, req, answers),
    switchToAsk: () => patch({ approval: "ask" }),
    stop: () => void stop(),
    scrollToBottom,
  };

  return (
    <div className={"cc-page" + (embedded ? " cc-embedded" : "")}>
      <div className="cc-main">
        {loader.loadingSession || (fixedChat && (!sessionId || sessionId !== embedSession)) ? (
          <div className="cc-hero">
            <div className="cc-thinking"><span className="spin" /> 正在打开会话…</div>
          </div>
        ) : turns.length === 0 ? (
          <ConsoleHero embedded={embedded} composer={composerNode(false)} scenes={scenes}
                       onScene={(prompt) => patch({ text: prompt })} />
        ) : (
          <ConsoleThread turns={turns} earlier={session.earlier} sessionId={sessionId} busy={busy}
                         agent={agentModel.brief}
                         filesByTurn={session.filesByTurn} follow={follow} atBottom={atBottom} bodyRef={bodyRef}
                         liveTurn={session.liveTurn} todos={session.todos} ctxUsage={session.ctxUsage}
                         sessionStats={session.sessionStats} composer={composerNode(true)} act={act} />
        )}
      </div>

      {/* 引用来源里的站内原文查看器。挂在这里而不是每条引用各自持有一个：
          一屏可能有十几条引用，浮层只该有一个。 */}
      <SourceViewer />

      {pickingWs && <FolderPicker onClose={() => setPickingWs(false)} onPick={(p) => void createWorkspace(p)} />}

      {/* 产物预览抽屉。和引用查看器一样只该有一个：一屏可能有十几张文件卡片。 */}
      {previewFile && <FilePreview file={previewFile} onClose={() => setPreviewFile(null)} />}

      {/* 产物栏在悬浮球里放不下，也不该放：面板的价值是"不离开当前页面问一句"，
          真要看产物/待办/审批留痕，点开任务台。 */}
      {!embedded && <ArtifactRail
        rounds={rounds}
        stats={session.sessionStats}
        todos={session.todos}
        fileChanges={session.fileChanges}
        files={session.sessionFiles}
        approvals={session.railApprovals}
        sessionId={sessionId}
        model={model}
        readOnly={session.readOnly}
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
