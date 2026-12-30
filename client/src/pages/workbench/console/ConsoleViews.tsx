/**
 * 任务台的两种版面：还没开聊的 Hero，和会话进行中的对话区 + 底部坞。
 * 只管怎么画，数据和动作都从 Console.tsx 传进来。从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import ConsoleToBots from "./ConsoleToBots";
import NativeSession from "./NativeSession";
import type { ConsoleAgent } from "../../../api/globalAgent";
import type { ReactNode, RefObject } from "react";
import Icon from "../../../components/Icon";
import CollapseAllFeeds from "../../../components/console/CollapseAllFeeds";
import ContextMeter from "../../../components/console/ContextMeter";
import DockMeta from "../../../components/console/DockMeta";
import FollowUps from "../../../components/console/FollowUps";
import LiveDock from "../../../components/console/LiveDock";
import StatsBar from "../../../components/console/StatsBar";
import type { RailTodo } from "../../../components/console/ArtifactRail";
import type { ConsoleFile } from "../../../api/consoleSessions";
import type { IvyeaContextUsage, IvyeaPermissionRequest, IvyeaQuestionRequest } from "../../../api/ivyeaAgent";
import type { Turn } from "../consoleModel";
import { isExternalSession, previousQuestion } from "./derive";
import { AssistantTurnView, UserTurnView } from "./TurnViews";
import type { Earlier } from "./useSessionState";
import BrandLogo from "../../../components/BrandLogo";

type Scene = { label: string; prompt: string; icon: string };

export function ConsoleHero({ embedded, composer, scenes, onScene }: {
  embedded: boolean; composer: ReactNode; scenes: Scene[]; onScene: (prompt: string) => void;
}) {
  /* Hero 版式对标 DeepSeek Harness：**只有 logo + 一行标题**。
     原来那两行副标题是写给第一次来的人看的，但首页是每天都要经过的地方 —— 一句每天都
     要读一遍、读完什么也不用做的话，就是噪音。它的内容已经在使用手册里。 */
  return (
    <div className="cc-hero">
      {/* 嵌入模式（悬浮球）里 Hero 只留一行小字：面板本来就只有几百像素高，
          44px 的 logo + 24px 大标题会把输入框顶到看不见的地方。 */}
      <div className="cc-hero-brand">
        {!embedded && <BrandLogo alt="Ivyea" className="cc-hero-logo" />}
        <h1 className="cc-hero-title">{embedded ? "有什么可以帮你？" : "意念所至，行动随行"}</h1>
      </div>
      <div className="cc-hero-composer">{composer}</div>
      {/* 悬浮窗里也给常用场景：空白窗口里只有一句问候，用户不知道能问什么 */}
      {scenes.length > 0 && (
        <div className="cc-scenes">
          {scenes.map((s) => (
            <button key={s.label} type="button" className="cc-scene" onClick={() => onScene(s.prompt)} title={s.prompt}>
              <Icon name={s.icon as any} size={15} />{s.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export type ThreadActions = {
  loadEarlier: () => void;
  rewind: (t: Turn) => void;
  send: (q: string) => void;
  pickImage: (e: React.MouseEvent<HTMLDivElement>) => void;
  openFile: (f: ConsoleFile) => void;
  decide: (turnId: string, req: IvyeaPermissionRequest, choice: string) => void;
  answer: (turnId: string, req: IvyeaQuestionRequest, answers: Record<string, string>) => void;
  switchToAsk: () => void;
  stop: () => void;
  scrollToBottom: () => void;
};

export function ConsoleThread({ turns, earlier, sessionId, agent, busy, filesByTurn, follow, atBottom, bodyRef,
                                liveTurn, todos, ctxUsage, sessionStats, composer, act }: {
  turns: Turn[];
  earlier: Earlier;
  sessionId: string;
  agent?: ConsoleAgent;
  busy: boolean;
  filesByTurn: Map<string, ConsoleFile[]>;
  follow: { items: string[]; loading: boolean; enabled: boolean; toggle: (v: boolean) => void };
  atBottom: boolean;
  bodyRef: RefObject<HTMLDivElement>;
  liveTurn: Turn | undefined;
  todos: RailTodo[];
  ctxUsage: IvyeaContextUsage | null;
  sessionStats: any;
  composer: ReactNode;
  act: ThreadActions;
}) {
  return (
    <>
      {/*
        * `scrolled` = 还没滚到底。底部那层渐隐（静谧/琉璃皮肤的 .cc-thread-wrap::after）只在
        * 这时候才该出现 —— 它的意思是"下面还有，正滚过去"。已经到底了还罩着，就变成把**最后
        * 那点内容**（回答的末行、「复制/重新生成」那一行）蒙上一层灰，看起来像渲染糊了。
        */}
      <div className={"cc-thread-wrap" + (atBottom ? "" : " scrolled")}>
        <div className="cc-thread scroll-thin" ref={bodyRef}>
          {/*
            * 内层这一圈是为了**把内容顶到底部**（margin-top:auto）。对话短的时候，正在跑的
            * 执行叙述长在最下面，内容不满一屏时贴底，超过一屏时 auto 失效、照常滚动。
            */}
          <div className="cc-thread-inner">
            {earlier.hasMore && (
              <div className="cc-earlier">
                <button type="button" onClick={act.loadEarlier} disabled={earlier.loading}>
                  {earlier.loading ? "正在取…" : `加载更早的对话（还有 ${earlier.from} 轮）`}
                </button>
              </div>
            )}
            {turns.map((t, ti) => {
              if (t.role === "user") {
                return <UserTurnView key={t.id} turn={t} onRewind={act.rewind}
                                     canRewind={!!sessionId && !isExternalSession(sessionId) && !!t.text && !busy} />;
              }
              // 重新生成 = 重发最近那条提问；正在跑、或恢复出来的半截会话找不到提问时不给
              const q = busy ? null : previousQuestion(turns, ti);
              return (
                <AssistantTurnView
                  key={t.id}
                  turn={t}
                  files={filesByTurn.get(t.id) || []}
                  onRegenerate={q === null ? undefined : () => act.send(q)}
                  onPickImage={act.pickImage}
                  onOpenFile={act.openFile}
                  onDecide={(req, choice) => act.decide(t.id, req, choice)}
                  onAnswer={(req, picked) => act.answer(t.id, req, picked)}
                  onSwitchToAsk={act.switchToAsk}
                />
              );
            })}
            {!busy && (
              <FollowUps items={follow.items} loading={follow.loading} enabled={follow.enabled}
                         onToggle={follow.toggle} onPick={act.send} />
            )}
            {/* 这段对话交给 Bot 工作台（ADR-0084）：放在最后一轮之后 —— 会话默认滚到底，放顶上看不见 */}
            {!busy && sessionId && agent?.native_session_id && (
              <NativeSession key={sessionId} id={agent.native_session_id} agent={agent} />
            )}
            {!busy && <ConsoleToBots turns={turns} sessionId={sessionId} busy={busy} />}
          </div>
        </div>
        {/* 脱离底部才出现 —— 跟随已经关掉了，得给一条回去的路。 */}
        {!atBottom && (
          <button type="button" className="cc-tobottom" onClick={act.scrollToBottom} title="回到最新内容">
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
          onStop={act.stop}
        />
        {composer}
        {/* 进度条和统计条同一行：它们回答的是同一类问题（这轮花了多少）。DockMeta 保证这一行
            **永远不换行**（装不下就缩字号）—— 折行会把输入框整块往上顶。 */}
        <DockMeta>
          <ContextMeter usage={ctxUsage} />
          <StatsBar stats={sessionStats} />
          {/* 一键收起所有轮次的执行过程。摆在这一行是因为它从头到尾都在视野里。 */}
          <CollapseAllFeeds />
        </DockMeta>
      </div>
    </>
  );
}
