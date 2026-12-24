/**
 * 对话里的一格：用户那句话 / 一轮回答。纯展示 —— 状态和动作全由 Console 传进来。
 * 从 Console.tsx 拆出（2026-12-09），各段为什么这么摆的说明跟着搬过来了。
 */
import Icon from "../../../components/Icon";
import TurnBody from "../../../components/console/TurnBody";
import AnswerActions from "../../../components/console/AnswerActions";
import AnswerFiles from "../../../components/console/AnswerFiles";
import ApprovalCard, { ApprovalReceipt, groupApprovals } from "../../../components/console/ApprovalCard";
import QuestionCard from "../../../components/console/QuestionCard";
import GoalCard from "../../../components/console/GoalCard";
import type { ConsoleFile } from "../../../api/consoleSessions";
import type { IvyeaPermissionRequest, IvyeaQuestionRequest } from "../../../api/ivyeaAgent";
import { openLightbox } from "../../../lib/lightbox";
import { effortLabel } from "../../../components/console/EffortPicker";
import { clockText } from "../../../lib/turnStats";
import { turnClockText, type Turn } from "../consoleModel";

export function UserTurnView({ turn: t, canRewind, onRewind }: {
  turn: Turn;
  /** 有会话、这句有字、当前没在跑 —— 才给「回到这里」 */
  canRewind: boolean;
  onRewind: (t: Turn) => void;
}) {
  return (
    <div className="cc-user" data-turn={t.id}>
      <div className="cc-user-col">
        {/* 我发的图。在气泡**上面**：先看到发了什么图，再看到问了什么。图被清理掉
            （只留最近 200 张）时不留一块碎图，直接把这一格摘掉。 */}
        {!!t.images?.length && (
          <div className="cc-user-imgs">
            {t.images.map((src, i) => (
              <img key={i} src={src} alt="附图" loading="lazy" title="点击查看原图"
                   onClick={() => openLightbox((t.images ?? []).map((u) => ({ src: u, alt: "附图" })), i)}
                   onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }} />
            ))}
          </div>
        )}
        {/* 我带的附件：只显示文件名（正文是注入给模型的几万字）。有原件就能下回来，
            老会话没有原件句柄 —— 显示成纯文字，而不是一个点了 404 的链接。 */}
        {!!t.docs?.length && (
          <div className="cc-user-docs">
            {t.docs.map((d, i) => (d.url ? (
              <a key={i} className="cc-user-doc" href={`${d.url}?filename=${encodeURIComponent(d.name)}`}
                 download={d.name} title={`会话附件（未入知识库），点击下载：${d.name}`}>
                <Icon name="file" size={12} />{d.name}
              </a>
            ) : (
              <span key={i} className="cc-user-doc" title={`会话附件（未入知识库）：${d.name}`}>
                <Icon name="file" size={12} />{d.name}
              </span>
            )))}
          </div>
        )}
        {!!t.text && <div className="cc-bubble">{t.text}</div>}
        {/* 发出这句话的时刻：回看会话时最先要找的坐标。 */}
        {(!!t.at || canRewind) && (
          <div className="cc-user-time">
            {canRewind && (
              <button type="button" className="cc-rewind" onClick={() => onRewind(t)}
                      title="回到这句话之前：后面的对话删掉，Agent 在那之后改过的文件恢复原样">
                <Icon name="rewind" size={12} /> 回到这里
              </button>
            )}
            {!!t.at && <time className="cc-user-clock">{clockText(t.at, true)}</time>}
          </div>
        )}
      </div>
    </div>
  );
}

/** 一轮里有几项是替用户定的：按 agent 给的 reason 分开说（主动跳过的别冤枉成「没人选」）。 */
function autoDecisionWhy(decisions: NonNullable<Turn["autoDecisions"]>): string {
  if (decisions.every((d) => d.reason === "skipped")) return "你跳过了这几问，交给它按推荐项决定";
  if (decisions.some((d) => d.reason === "skipped")) return "有的是你跳过的，有的是没人在超时前选";
  return "弹了选项卡但没人在超时前选";
}

export function AssistantTurnView({
  turn: t, files, onRegenerate, onPickImage, onOpenFile, onDecide, onAnswer, onSwitchToAsk,
}: {
  turn: Turn;
  files: ConsoleFile[];
  /** 没有可重发的提问（或正在跑）时不给 —— 别放一个点了没反应的按钮 */
  onRegenerate?: () => void;
  onPickImage: (e: React.MouseEvent<HTMLDivElement>) => void;
  onOpenFile: (f: ConsoleFile) => void;
  onDecide: (req: IvyeaPermissionRequest, choice: string) => void;
  onAnswer: (req: IvyeaQuestionRequest, answers: Record<string, string>) => void;
  onSwitchToAsk: () => void;
}) {
  return (
    <div className="cc-ai wb-enter">
      {t.reasoningEffort && <div className="cc-turn-tuning">
        {t.runModel && t.runModel + " · "}推理 {effortLabel(t.reasoningEffort)}（{t.reasoningEffort}）
      </div>}
      {/* 目标模式的验收清单摆在这一轮最上面：它是总纲（什么时候才算完）。 */}
      {!!t.goal?.criteria?.length && <GoalCard goal={t.goal} />}
      {/* 正文与执行过程按发生顺序交错，见 components/console/TurnBody。 */}
      <TurnBody
        turnKey={t.id}
        text={t.text}
        segments={t.segments}
        steps={t.steps || []}
        thoughts={t.thoughts || []}
        skills={t.skills || []}
        memoryRecall={t.memoryRecall || []}
        elapsedMs={t.elapsedMs}
        running={t.running}
        failed={t.failed}
        liveThought={t.reasoning}
        stage={t.stage}
        onPickImage={onPickImage}
      />
      {/* 这一轮跑出来的文件：一落盘就能拿走，不必等整轮说完。 */}
      <AnswerFiles files={files} onOpen={onOpenFile} />
      {/* 跑完了才给「复制 / 重新生成」：正在写的一段话底下挂复制，等于请人复制半截。 */}
      {t.text && !t.running && !t.failed && (
        <AnswerActions text={t.text} meta={turnClockText(t)} onRegenerate={onRegenerate} />
      )}
      {/* 只读档挡下了写操作 —— 不是出错，也不会有待审批项。说清楚、给换档的按钮。 */}
      {!!t.readonlyBlocked && (
        <div className="cc-blocked">
          <span className="cc-blocked-mark">⊘</span>
          <span>
            这一轮有 {t.readonlyBlocked} 个写操作被「只读」档挡下了。
            只读档只分析、不改动，**也不会产生待审批项** —— 待审批页看不到东西是正常的。
            要真执行，把档位换成「审批放行」（每次写入问你一下）再发一遍。
          </span>
          <button type="button" className="cc-blocked-btn" onClick={onSwitchToAsk}>
            换成「审批放行」
          </button>
        </div>
      )}
      {/* 已决策的回执合并成一行（见 groupApprovals）。 */}
      {groupApprovals(t.approvals || []).map((g) => (
        g.kind === "done"
          ? <ApprovalReceipt key={g.key} decision={g.decision} label={g.label} count={g.count} />
          : <ApprovalCard key={g.key} request={g.req} onDecide={(choice) => onDecide(g.req, choice)} />
      ))}
      {/* 这一轮跑到一半时用户补的话：不是执行步骤，必须一直看得见。 */}
      {!!t.injected?.length && (
        <div className="cc-injected">
          {t.injected.map((it) => (
            <div className="cc-injected-row" key={it.id || it.text}>
              <span className="cc-injected-mark">↳</span>
              <span className="cc-injected-text">{it.text}</span>
              <span className="cc-injected-meta">
                {it.ts ? `${clockText(it.ts * 1000, true)} · ` : ""}收到追加指令，已插入本轮
              </span>
            </div>
          ))}
        </div>
      )}
      {/* 选项卡：模型拿不准，把岔路摆出来让人点。没人点到点按推荐项继续。 */}
      {(t.questions || []).map(({ req, answers, auto }) => (
        <QuestionCard key={req.request_id} request={req} answered={answers} autoChosen={auto}
                      onAnswer={(picked) => onAnswer(req, picked)} />
      ))}
      {/* 这一轮有哪几项是替用户定的 —— 界面自己说，模型经常不在总结里提。 */}
      {!!t.autoDecisions?.length && (
        <div className="cc-autodec">
          <span className="cc-autodec-mark">⏱</span>
          <div>
            <b>这一轮有 {t.autoDecisions.length} 项是按推荐项自动定的</b>
            （{autoDecisionWhy(t.autoDecisions)}）：
            {t.autoDecisions.map((d) => (
              <div key={d.question} className="cc-autodec-row">
                {d.header ? `【${d.header}】` : ""}{d.question} → <b>{d.chosen}</b>
              </div>
            ))}
            <div className="cc-autodec-tip">想换一个做法，直接说一句就行。</div>
          </div>
        </div>
      )}
      {/* 收尾时刻与时长。正常在「复制 / 重新生成」那排里，这里只兜失败的和只有过程没正文的。 */}
      {!t.running && !(t.text && !t.failed) && (t.endedAt || t.elapsedMs) && (
        <div className="cc-turn-clock">{turnClockText(t)}</div>
      )}
    </div>
  );
}
