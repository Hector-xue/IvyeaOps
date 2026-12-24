/**
 * 任务台的数据模型：一轮（Turn）长什么样、偏好与未发出的追加指令怎么存、几个纯函数。
 * 从 Console.tsx 挪出来 —— 那边只留状态机与渲染。
 */
import type { ConsoleStep } from "../../lib/stepLabels";
import type { MatchedSkill } from "../../lib/turnStream";
import { clockText, fmtDuration, type TurnMetrics } from "../../lib/turnStats";
import type { RestoredDoc } from "../../lib/sessionRestore";
import type { Thought } from "../../components/console/ActivityFeed";
import type { ApprovalMode } from "../../components/console/Composer";
import type {
  IvyeaAutoDecision,
  IvyeaGoalState,
  IvyeaPermissionRequest,
  IvyeaQuestionRequest,
} from "../../api/ivyeaAgent";

export const PREFS_KEY = "ivyea-ops.console.prefs";
/**
 * 还没发出去的追加指令，按会话存一份。
 *
 * 它此前只活在内存里：轮次跑着的时候排了两句话，手一抖关了标签页 —— 那两句就没了，
 * 而用户以为自己已经说过了。这是"说出去的话必须有着落"这条承诺的最后一段缺口
 * （agent 侧的收件箱只在活轮期间有效，也不该替浏览器记这个）。
 */
export const QUEUE_KEY = "ivyea-ops.console.queue";

/**
 * `have >= want` 吗（纯数字点分版本）。取不到版本一律当成"老的"，宁可走兼容分支。
 */
export function atLeast(have: string, want: string): boolean {
  const a = have.replace(/^v/, "").split(".").map((x) => parseInt(x, 10));
  if (!a.length || Number.isNaN(a[0])) return false;
  const b = want.split(".").map(Number);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const p = a[i] || 0, q = b[i] || 0;
    if (p !== q) return p > q;
  }
  return true;
}

/** 老 AI 问答页遗留在浏览器里的历史，任务台接手搬家（那页已并入任务台）。 */
export const LEGACY_ASSISTANT_KEY = "ivyea-ops-assistant-sessions";
export const LEGACY_IMPORTED_KEY = "ivyea-ops-assistant-imported-v1";

export type Turn = {
  reasoningEffort?: string;
  runModel?: string;
  id: string;
  role: "user" | "assistant";
  text: string;
  /** assistant 专用 —— 这一轮的执行过程。 */
  steps?: ConsoleStep[];
  /**
   * 正文的分段：每段是"两次工具调用之间说的那段话"，seq = 说完时已有多少步。
   *
   * 有了它，一轮才能按发生顺序铺成「说一段 → 做几件事 → 再说一段」，而不是
   * 所有工具堆一坨、所有话拼一坨（用户原话："一大堆叠在一起"）。
   * 从存档恢复的轮次没有它 —— 那种情况下每条 assistant 消息本来就是独立一轮。
   */
  segments?: { seq: number; text: string }[];
  skills?: MatchedSkill[];
  /** 这一轮开口前自动召回了哪几条长期记忆（agent 回报的 memory_recall 事件）。
   *  界面必须自己说出来 —— 模型经常不提，用户会以为记忆压根没生效。 */
  memoryRecall?: string[];
  approvals?: { req: IvyeaPermissionRequest; decision?: string }[];
  elapsedMs?: number;
  running?: boolean;
  /** 这一轮是从存档里恢复出来的，不是这次页面跑的 —— 它身上没有计时/用量，
   *  统计条据此避免把它算两遍（落盘那份已经把它算进去了）。 */
  restored?: boolean;
  /**
   * 这一轮有几个写操作被「只读」档挡下了（agent ≥ v1.16.2 回报）。
   *
   * 它必须在界面上说出来：只读档下写操作是**直接拒绝**的，不会产生任何待审批项。
   * 用户看到的是模型转述的一句"被拦截"，然后跑去「待审批」页空等 —— 真实反馈是
   * "经常跑一半说被拦截，待审批那一页也从来没看到任何审批项"。
   */
  readonlyBlocked?: number;
  failed?: boolean;
  /**
   * 模型思考流的最近一段（agent ≥ v1.10.3 且本轮要了 stream_reasoning）。
   * 只喂活动行，不进气泡 —— 思考不是回答。只留尾部若干字符，
   * 一轮思考几万字全存进 state 会让每次 patch 都拷一遍大字符串。
   */
  reasoning?: string;
  /** 准备阶段在做什么（agent ≥ v1.16.6）。老 agent 没有这条，界面退回"正在准备"。 */
  stage?: string;
  /**
   * 思考按**批**成段：两次工具调用之间的所有思考合成一段人话。
   *
   * 不按句切 —— 模型的思考流是连续的，按句切会碎成几百条，铺出来是一面字墙。
   * 一批就是一个自然的单元："想完了，去做这几件事"，正好对上后面那一行工具摘要。
   * seq 记的是冲刷时已经有多少步，靠它和步骤穿插排序（时钟对不齐，见 ActivityFeed）。
   */
  thoughts?: Thought[];
  /** 这一轮的计时与用量，喂给底部统计条。 */
  metrics?: TurnMetrics;
  /**
   * 这一轮用户发出去的图（本次页面里是 data URL，从存档恢复时是 `ivyea-ref://`
   * 换来的地址）。**必须在气泡里显示**：图不进模型，会话记录此前完全看不出用户
   * 发过图 —— 用户原话："会话记录里面也没有展示我发送的图片"。
   */
  images?: string[];
  /** 这一轮带的会话附件（只这轮用、没进知识库）。只存名字和原件地址，不存正文。 */
  docs?: RestoredDoc[];
  /**
   * 这一格发生的时刻（毫秒）。user = 说出这句话的时刻，assistant = 这一轮收尾的时刻。
   * 界面上就是气泡旁的「09:46:12」和回答末尾的「结束于 09:49」。
   *
   * 本次页面跑的轮次由前端填；从存档恢复的轮次由 agent 的 turn_times 带回来
   * （客户端自己掐的表在刷新/换机器之后一个数都没有）。
   */
  at?: number;
  endedAt?: number;
  /** 本轮弹出的选项卡（模型拿不准，把岔路摆出来让人点）。 */
  questions?: { req: IvyeaQuestionRequest; answers?: Record<string, string>; auto?: boolean }[];
  /** 本轮里替用户定的那些选择（没人在超时前选，按推荐项走了）。 */
  autoDecisions?: IvyeaAutoDecision[];
  /** 用户在这一轮跑着的时候补的话（已插进当前上下文）。 */
  injected?: { id: string; text: string; ts?: number }[];
  /**
   * 目标模式的验收清单（agent ≥ v1.16.8）。运行时判定的结果，不是模型的自述。
   * 没开目标模式的轮次没有它 —— 那张卡整块不出现。
   */
  goal?: IvyeaGoalState;
};

/**
 * 一轮的收尾行：「结束于 09:31 · 用时 9.0秒」。两半各自可能缺（跑到一半被打断
 * 就没有 endedAt），缺哪半就少哪半，都没有就返回空串。
 *
 * 它跟着「复制 / 重新生成」那一排走，不再单占一行 —— 只有那排按钮不出现的时候
 * （回答失败、或只有执行过程没有正文）才退回独立的一行。
 */
export function turnClockText(t: Turn): string {
  const ended = t.endedAt ? `结束于 ${clockText(t.endedAt)}` : "";
  const took = t.elapsedMs ? `用时 ${fmtDuration(t.elapsedMs)}` : "";
  return ended && took ? `${ended} · ${took}` : ended || took;
}

/**
 * 一条说出去、但还没被这一轮读到的追加指令。
 *
 * `agentId` 是 agent 收下时给的编号 —— 一轮结束后靠它认领"哪几条真被读到了"，
 * 剩下的补发成下一轮。
 */
export type QueuedFollowUp = {
  id: string;
  text: string;
  state: "sending" | "injected" | "queued";
  agentId?: string;
};

export type Prefs = {
  workspace: string; approval: ApprovalMode; skill: string;
  /** 本会话选中的主脑模型（`provider:model`）；"" = 跟随 agent 的全局主脑。 */
  model: string;
  /** 跟进建议每轮额外跑一次模型调用，给个开关。默认开。 */
  followUps: boolean;
  /** 套用中的预设名与人设 —— 和工作区/档位一样，刷新后应该还在。 */
  preset: string;
  system: string;
};

export function loadPrefs(): Prefs {
  const fallback: Prefs = {
    workspace: "默认工作区", approval: "readonly", skill: "", model: "",
    followUps: true, preset: "", system: "",
  };
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return fallback;
    return { ...fallback, ...JSON.parse(raw) };
  } catch {
    return fallback;
  }
}

export function uid() {
  return Math.random().toString(36).slice(2, 10);
}
