// ivyea-agent 对话：一次性 / 流式对话、会话、权限与追问、改写回退。
import { api } from "./client";
import type { ConsoleSource } from "./consoleSessions";

export type IvyeaChatResult = {
  ok: boolean;
  session_id?: string;
  text?: string;
  events?: { type: string; text?: string }[];
  error?: string;
  detail?: string;
  model?: any;
};

export type IvyeaChatSession = {
  id: string;
  updated?: number;
  turns?: number;
  preview?: string;
};

export type IvyeaChatSessionDetail = {
  id: string;
  created?: number;
  updated?: number;
  model?: string;
  usage?: any;
  /**
   * 本页的消息。assistant 行带 `tool_calls`（id + 工具名）、tool 行带 `tool_call_id` ——
   * 它们是把落盘的执行步骤挂回对应轮次的锚点（agent ≥ v1.10.3）。
   */
  messages: {
    role: string;
    content: string;
    tool_calls?: { id: string; name: string }[];
    tool_call_id?: string;
  }[];
  /** 本页涉及的执行步骤（agent ≥ v1.10.3；老版本没有这个字段）。 */
  steps?: IvyeaStepEvent[];
  /** 本页涉及的技能命中，anchor 是该轮第一个 call_id。 */
  skill_matches?: { anchor: string; skills: MatchedSkillRow[] }[];
  /**
   * 这条会话现在占多少上下文（agent ≥ v1.16）。**按整份存档算，不是按这一页** ——
   * 打开历史会话时进度条就靠它，不必等用户再问一句才长出来。
   */
  context?: IvyeaContextUsage;
  /** 按轮分页的游标。老 agent 不回这个字段 —— 那就当成"只有这一页"。 */
  turns?: { total: number; from: number; to: number; has_more: boolean };
  /**
   * 本页每轮的时刻表（agent ≥ v1.16.0）：`turn` 与上面的分页同源（都数"第几条真实
   * 用户消息"），`started_at`/`ended_at` 是秒、`ms` 是挂钟毫秒。
   *
   * 刷新之后"发送于 09:46 / 结束于 09:49 · 用时 3 分"靠它 —— 客户端自己掐的表在
   * 断链、换标签页、换机器之后就没了，而这一轮跑完前端还会重新拉一次存档。
   * 老 agent 不回这个字段 → 那两行不显示，而不是编一个数出来。
   */
  turn_times?: { turn: number; started_at: number; ended_at: number; ms: number }[];
};

export type MatchedSkillRow = { id: string; title: string; domain?: string; score?: number };

export async function ivyeaAgentChat(payload: {
  message: string;
  session_id?: string;
  ops_context?: Record<string, any>;
  max_steps?: number;
  plan_mode?: boolean;
  persist?: boolean;
  /** 只读本机 API 历史汇总，需关闭持久化和检索，不附带会话、工作区或额外上下文。 */
  local_summary_only?: boolean;
  inject_retrieval?: boolean;
  /** false = 纯文本轮次，不给模型任何工具（跟进建议这类小活用它，便宜且快）。 */
  use_tools?: boolean;
  skill?: string;
  system?: string;
}) {
  // 复杂任务一轮可跑 10 分钟以上；180s 会掐断仍在健康生成的轮次。
  const { data } = await api.post<IvyeaChatResult>("/ivyea-agent/chat", payload, { timeout: 600000 });
  return data;
}

// 流式中断后的恢复：serve 端的轮次独立于浏览器连接继续执行，收尾时把完整会话
// 落盘。这里轮询会话详情，等 sentAt 之后落盘的 assistant 回复出现——绝不重发
// 消息（重发会把同一个 8 分钟的 agentic 轮次再跑一遍）。
export async function ivyeaAwaitSessionAnswer(
  sessionId: string,
  sentAtEpochSeconds: number,
  opts?: { deadlineMs?: number; intervalMs?: number },
): Promise<string | null> {
  const deadline = Date.now() + (opts?.deadlineMs ?? 12 * 60 * 1000);
  const interval = opts?.intervalMs ?? 5000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, interval));
    try {
      // 只要最后一条回答，别每 5 秒把整页历史拖回来（最长要轮询 12 分钟）。
      const data = await ivyeaChatSession(sessionId, { turns: 1 });
      const session = data?.session;
      if (!session) continue;
      if ((session.updated ?? 0) < sentAtEpochSeconds) continue; // 还没落盘
      const answers = (session.messages || []).filter(
        (m) => m.role === "assistant" && m.content && m.content.trim() && m.content.trim() !== "None",
      );
      if (answers.length) return answers[answers.length - 1].content.trim();
    } catch {
      // 后端重启/瞬时网络失败：继续等下一轮
    }
  }
  return null;
}

/** 一次 agent 轮次的入参。字段与 agent serve 的 /v1/chat/stream 一一对应。 */
/**
 * 上下文占用快照（agent 的 context 事件 / final.context）。
 *
 * used 是**估算**（estimated=true）：服务商回报的 prompt_tokens 只说得清"上一次
 * 调用花了多少"，而进度条要在这一轮发出去之前就说得出话。分三档是因为满了之后
 * 该动的地方完全不同：系统提示词大 = 人设太长，工具大 = 挂了全量工具，
 * 对话消息大 = 该压缩历史了。
 */
export type IvyeaContextUsage = {
  used: number;
  window: number;
  percent: number;
  breakdown: { system: number; tools: number; messages: number };
  estimated?: boolean;
  model?: string;
};

/** 一张附图在这一轮里的样子：读出来的文字 + 原图句柄，图片本体留在 ops 服务器上。 */
export type IvyeaChatAttachment = {
  /**
   * `image` = 用户贴的图（正文是视觉模型代读出来的字）；
   * `document` = 会话附件，只这轮用、**没进知识库**的文档（正文是抽出来的原文）。
   *
   * agent 按这个字段分流成两段注入，各有各的份数和字数上限 —— 文档几万字，图片
   * 描述几百字，共用一个池子的话贴几张图就能把文档挤没。**不带 kind 的一律当图**
   * （老前端只发图且不带这个字段）。
   */
  kind: "image" | "document";
  /** ops 侧的 `ivyea-ref://` 原图句柄，也是会话记录里那张缩略图的来源。 */
  ref?: string;
  /** 代读这张图的视觉模型。 */
  by?: string;
  /** 文件名。document 必给 —— 会话记录里那枚附件小标就是它。 */
  name?: string;
  /** image：视觉模型读出的正文；document：从文件里抽出来的正文。 */
  text: string;
};

export type IvyeaChatPayload = {
  message: string;
  session_id?: string;
  ops_context?: Record<string, any>;
  max_steps?: number;
  plan_mode?: boolean;
  persist?: boolean;
  /** 只读本机 API 历史汇总，需关闭持久化和检索，不附带会话、工作区或额外上下文。 */
  local_summary_only?: boolean;
  inject_retrieval?: boolean;
  /** 显式指定本轮必须遵循的 skill id。 */
  skill?: string;
  /**
   * 本轮用哪个主脑模型（agent ≥ v1.15.4），形如 `openrouter:x-ai/grok-4.6`。
   * 留空 = agent 的全局主脑。老 agent 会忽略它。
   */
  model?: string;
  reasoning_effort?: string;
  /** 让 serve 按用户问题自动匹配 skill 并回发 skill_match 事件。 */
  auto_skill?: boolean;
  /**
   * 审批三档（线上语义，界面档位见 lib/approvalModes）：
   * "none"=只读（默认）；"remote"=写操作弹前端审批卡；"auto"=完全放行、不再弹卡。
   * **必须和 plan_mode 成对**：agent 那边 execute = 放开 && !plan_mode。
   */
  approval?: "none" | "remote" | "auto";
  /** 工作区（沙箱目录 / 上下文分组）。 */
  workspace?: string;
  turn_id?: string;
  /** false = 纯文本轮次，不给模型任何工具。 */
  use_tools?: boolean;
  /**
   * 这条流的另一端**有人在看、并且画得出选项卡**（agent ≥ v1.16.0）。
   *
   * 只有它为 true 时，模型拿不准才会把选项弹过来（`question_request`）。默认不带 ——
   * 服务端自己读流的那几处没有人能点，弹了只会让那一轮白等一个超时。
   */
  interactive?: boolean;
  /**
   * 目标模式（agent ≥ v1.16.8）：把这一句当成**要达成的目标**，不是一次问答。
   *
   * agent 先把它拆成可验收的标准，然后规划 → 执行 → 真实测试 → 修 → 再测，
   * 直到逐条验收通过、用户喊停、或撞成本闸才收尾。**只在 plan_mode=false 时生效**：
   * 只读档里什么都写不了，目标自然达不成。老 agent 不认识这个字段会直接忽略。
   */
  goal_mode?: boolean;
  /** 追加到本轮系统提示的额外上下文（@ 引用的资料就走这里）。 */
  system?: string;
  /**
   * 本轮附图（agent ≥ v1.15.3）。图片本体不进模型：ops 先用视觉模型把图读成文字，
   * 连同原图句柄一起走这个字段 —— agent 会把它并进**这一轮的 user 消息**，于是
   * 它跟着历史和存档走。**别再塞回 system**：system 每轮重建、落盘时被本轮那份
   * 覆盖，下一轮用户问"你刚才怎么看到那张图的"，模型手里一个字都没有，只能否认
   * 自己看过图（真实投诉）。
   */
  attachments?: IvyeaChatAttachment[];
  /**
   * 要模型的思考流（agent ≥ v1.10.3）。默认不要 —— agent 侧同样默认关，
   * 因为老前端会把未知事件当自由文本渲染。老 agent 收到这个多余字段直接忽略。
   */
  stream_reasoning?: boolean;
  stream_cards?: boolean;
  /** 会话开在哪个板块。ops 自用（左栏来源标记），不会下发给 agent。 */
  source?: ConsoleSource;
};

/**
 * 一次文件改动。step 事件里虽然有 `path`，但它只说明"调用了 write_file"，
 * 说不出**改了什么** —— diff 那一格靠这个事件。
 */
export type IvyeaFileChange = {
  path: string;
  action: "create" | "overwrite" | "edit" | string;
  /**
   * "file" = 整文件前后对比（write_file）；
   * "fragment" = 只有被替换的那一段（edit_file），**行号是片段内的相对行号**，
   * 别拿去对文件行号。
   */
  scope: "file" | "fragment" | string;
  diff: string;
  /** 服务端截断过（超大文件）。 */
  truncated?: boolean;
  session_id?: string;
  turn_id?: string;
};

/**
 * 结构化步骤事件（agent serve ≥ v1.9 才会发；旧版本只有自由文本 event）。
 * 契约见 ivyea_agent/stream_json.py:step_event。
 * - phase "plan" = todo_write/progress_update 这类规划汇报调用，UI 折起来
 * - status "blocked" = 被前置护栏拦下的流程纠偏，不是工具出错
 */
/** 板块结果的可视化描述（ops 的 services/capabilities/cards.py 生成）。 */
export type ResultCardData = {
  kind: "table";
  name: string;
  title: string;
  page?: string;
  columns: { key: string; label: string; fmt: "text" | "img" | "int" | "num" | "money" | "pct" | "day" | "time" }[];
  rows: Record<string, any>[];
  total: number;
  chart?: { type: "line" | "bar"; x: string; y: string[] } | null;
  currency?: string;
};

export type IvyeaStepEvent = {
  receipt_checked?: boolean;
  outcome?: "cancelled";
  cards?: ResultCardData[];
  type: "step";
  id: string;
  seq: number;
  phase: "tool" | "mcp" | "board" | "subagent" | "knowledge" | "plan";
  name: string;
  tool?: string;
  server?: string;
  args?: Record<string, any>;
  status: "running" | "ok" | "error" | "blocked" | "unknown" | "submitted" | "partial" | "timeout" | "pending" | "cancelled" | "permission_denied" | "bad_arguments" | "rate_limited";
  ms?: number | null;
  session_id?: string;
  turn_id?: string;
};

export type IvyeaSkillMatch = {
  skills: { id: string; title: string; domain?: string; score?: number }[];
};

/** 写操作审批请求 —— 对应 agent 侧 permission.request_intent 的那张确认卡。 */
export type IvyeaPermissionRequest = {
  request_id: string;
  session_id?: string;
  op_type: string;
  title: string;
  preview: string;
  options: { key: string; label: string }[];
  destructive?: boolean;
  /** 工具凭据的风险级别（R0–R3）。R3 = 影响真实店铺或外部的人。 */
  risk?: string;
  expires_at?: number;
};

/**
 * 这条 `answer_reset` 该不该把已经流出来的正文**丢掉**。
 *
 * 分两类，因为它们的性质完全不同：
 *   - `gate:*`（引用校验/自验证/阶段汇报没过）：模型被明确要求**整篇重写**，
 *     旧的那一稿作废。不丢就是"同一张表连出三遍"。
 *   - `tool_call`（这一段之后模型又去调工具了）：这段话**没有被作废**，只是还没
 *     说完。实测过一轮：模型在早轮写完了整篇答案、又去调了几个工具、最后只补
 *     一句"上面已经给了完整回答，这里补一句收尾" —— 这时候丢掉早轮那段，用户
 *     就只剩一句没头没尾的收尾。所以这类只断段，不丢字。
 */
export function answerResetDiscards(reason?: string): boolean {
  return String(reason || "").startsWith("gate:");
}

/**
 * 一条 agent 事件流的处理器。**直连（POST /chat/stream）和接进活轮
 * （GET /chat/sessions/{id}/live）共用这一套** —— 两条路必须把同一轮任务渲染成
 * 同一个东西，共用类型和共用分发是第一道保证。
 */
export type IvyeaStreamHandlers = {
    onStart?: (data: any) => void;
    onToken?: (text: string) => void;
    onFinal?: (data: any) => void;
    onEvent?: (data: any) => void;
    onError?: (data: any) => void;
    /** 结构化步骤（工具/MCP/板块能力调用的开始与收尾）。 */
    onStep?: (data: IvyeaStepEvent) => void;
    /** 本轮命中的 skill。 */
    onSkillMatch?: (data: IvyeaSkillMatch) => void;
    onMemoryRecall?: (data: { count?: number; names?: string[] }) => void;
    /** 需要人工确认的写操作。 */
    onPermission?: (data: IvyeaPermissionRequest) => void;
    /** 某一步的板块结果，画成表格/图（要 payload 里带 stream_cards）。 */
    onResultCard?: (data: { id: string; card: ResultCardData }) => void;
    /** Agent 改过一个文件（带 diff）。 */
    onFileChange?: (data: IvyeaFileChange) => void;
    /** 审批超时被自动拒绝。 */
    onPermissionTimeout?: (data: { request_id: string }) => void;
    /**
     * 前面已经流出来的正文**作废**了，从下一个 token 起是新一稿（agent ≥ v1.10.2）。
     * 一轮里模型会把正文吐好几遍——工具前的开场白、门禁打回后的整篇重写——
     * 不接这条就会把三份草稿首尾拼在同一个气泡里（"同一张表连出三遍"）。
     * reason: tool_call | gate:verify | gate:progress | gate:citation。
     */
    onAnswerReset?: (data: { reason?: string }) => void;
    /**
     * 本轮的上下文占用（agent ≥ v1.16）：进度条画的就是它。
     * 老 agent 不发这条 —— 进度条整块不出现，而不是画一个编出来的百分比。
     */
    onContext?: (data: IvyeaContextUsage) => void;
    /**
     * 准备阶段的进展（agent ≥ v1.16.6）。
     *
     * 第一个 token 之前，serve 要载入会话历史、召回记忆、组工具清单（可能要连 MCP）、
     * 匹配技能 —— 加起来动辄几十秒，此前**一个字节都不发**，界面上只有一句干巴巴的
     * "正在准备"（用户原话："有点黑盒的感觉…不知道在准备什么"）。
     * 老 agent 不发这条：界面退回原来那句"正在准备"，不白屏也不假装知道。
     */
    onStage?: (data: { stage?: string; label?: string; elapsed_ms?: number }) => void;
    /**
     * Agent 自己排的计划变了（agent ≥ v1.16.1，每次 todo_write 落地后播一份）。
     * 老 agent 不发这条 —— 计划只能等 final 那一份，界面上"接下来要干什么"
     * 在这一轮跑完前就是空的，而不是编一条出来。
     */
    onTodos?: (data: { todos?: any[] }) => void;
    /**
     * 模型的思考流（agent ≥ v1.10.3，且 payload 里带 stream_reasoning）。
     * 只有会思考的模型（deepseek-reasoner / claude / codex / gemini）才有；
     * 主脑不吐思考时这条永远不来，活动行退回显示工具步骤。
     */
    onReasoning?: (data: { text?: string }) => void;
    /**
     * 接进一条**已经在跑**的轮次时，回放开始（agent ≥ v1.15.17）。
     * data.running 说这一轮还在不在跑，seq 是回放到哪一条 —— 断线重连时带回去。
     */
    onLiveBegin?: (data: { running?: boolean; seq?: number; dropped?: number;
                           started_ms?: number; reasoning?: string }) => void;
    /** 活轮日志播完了（这一轮已经收尾）。 */
    onLiveEnd?: (data: { ended_ms?: number }) => void;
    /**
     * 一条**追加指令**已经插进当前这一轮（agent ≥ v1.16.0）。
     * 用户在轮次跑着的时候补的那句话，模型从下一步起就看得见了。
     * 老 agent 不发这条 —— 前端据此把那条指令留在待发队列里，本轮结束后当下一轮发出去。
     */
    onInjected?: (data: { id?: string; text?: string; ts?: number }) => void;
    /**
     * 模型拿不准，把选项弹给用户选（agent ≥ v1.16.0）。
     * 没人在 timeout_s 内选就按标了 recommended 的那项继续（agent 侧自己收敛），
     * 所以这张卡片永远不会把一轮任务挂死。
     */
    onQuestion?: (data: IvyeaQuestionRequest) => void;
    /**
     * 目标模式的进度（agent ≥ v1.16.8）。
     * phase: start=立约 · judged=判了一轮还差几条 · achieved=全部达成 · stopped=停了。
     * 老 agent 不发这条 —— 验收清单整块不出现，而不是画一个编出来的进度。
     */
    onGoal?: (data: { phase?: string; note?: string; goal?: IvyeaGoalState }) => void;
    /** 选项卡超时，已按推荐项继续。 */
    onQuestionTimeout?: (data: { request_id: string }) => void;
    /**
     * 这一轮被用户停掉了（agent ≥ v1.16.0）。**这是正常结局，不是错误** ——
     * 已经跑出来的正文和执行过程都已落盘，`injected_pending` 里是还没被读到的追加指令。
     */
    onCancelled?: (data: { session_id?: string; text?: string;
                           injected_pending?: { id: string; text: string }[] }) => void;
};

/** 一张选项卡（ask_user_question）。 */
export type IvyeaQuestionOption = {
  label: string;
  description?: string;
  recommended?: boolean;
};

export type IvyeaQuestion = {
  question: string;
  header?: string;
  multi_select?: boolean;
  options: IvyeaQuestionOption[];
};

export type IvyeaQuestionRequest = {
  request_id: string;
  session_id?: string;
  questions: IvyeaQuestion[];
  timeout_s?: number;
  expires_at?: number;
};

/**
 * 目标模式的验收清单（agent ≥ v1.16.8）。
 *
 * **确定性投影**：进度由 agent 的运行时判定后播过来，前端只负责画 ——
 * 不去解析正文猜"它是不是做完了"（那正是目标模式要消灭的东西）。
 */
export type IvyeaGoalCriterion = {
  index: number;
  text: string;
  verify?: string;
  /** pending=还没判 · met=有真实证据 · unmet=没做到 · unverifiable=这个环境验不了 */
  status: "pending" | "met" | "unmet" | "unverifiable";
  reason?: string;
};

export type IvyeaGoalState = {
  objective?: string;
  /** active=还在做 · achieved=全部达成 · stopped=停了（撞预算/熔断/用户退出） */
  status?: "active" | "achieved" | "stopped";
  stop_reason?: string;
  criteria?: IvyeaGoalCriterion[];
  out_of_scope?: string[];
  met?: number;
  total?: number;
  rounds?: number;
};

/** 本轮里**替用户定的**那些选择（没人在超时前选，按推荐项走了）。 */
export type IvyeaAutoDecision = {
  question: string;
  header?: string;
  chosen: string;
  reason?: string;
};

export async function ivyeaAgentChatStream(
  payload: IvyeaChatPayload,
  handlers: IvyeaStreamHandlers,
  opts?: { signal?: AbortSignal },
) {
  const res = await fetch("/api/ivyea-agent/chat/stream", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: opts?.signal,
  });
  return pumpSse(res, handlers);
}

/**
 * 接进这条会话**正在跑的那一轮**：先把已经发生的事件回放一遍，再实时跟随。
 *
 * 为什么必须有这条路：一轮任务的执行过程此前只活在发起它的那个标签页的内存里。
 * 切到别的会话/板块再切回来、刷新、换台机器打开同一条会话 —— 进度全都看不到，
 * 只剩自己发的那句话干挂着，得等整轮跑完再刷新一次才"一下子全出来"。
 *
 * 轮次本身与这条连接无关（agent 侧独立跑完并落盘），所以随便接、随便断。
 */
export async function ivyeaAgentSessionLive(
  sessionId: string,
  handlers: IvyeaStreamHandlers,
  opts?: { signal?: AbortSignal; from?: number },
) {
  const res = await fetch(
    `/api/ivyea-agent/chat/sessions/${encodeURIComponent(sessionId)}/live?from=${Math.max(0, opts?.from || 0)}`,
    { method: "GET", credentials: "include", signal: opts?.signal },
  );
  return pumpSse(res, handlers);
}

async function pumpSse(res: Response, handlers: IvyeaStreamHandlers) {
  if (!res.ok || !res.body) {
    let detail = "";
    try {
      const body = await res.json();
      detail = body.detail || body.error || "";
    } catch {
      detail = await res.text().catch(() => "");
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const emit = (block: string) => {
    let event = "message";
    const dataLines: string[] = [];
    for (const raw of block.split(/\r?\n/)) {
      if (raw.startsWith("event:")) event = raw.slice(6).trim();
      else if (raw.startsWith("data:")) dataLines.push(raw.slice(5).trimStart());
    }
    if (dataLines.length === 0) return;
    let data: any = dataLines.join("\n");
    try { data = JSON.parse(data); } catch { /* keep raw string */ }
    if (event === "start") handlers.onStart?.(data);
    else if (event === "token") handlers.onToken?.(typeof data === "string" ? data : data.text || "");
    else if (event === "final") handlers.onFinal?.(data);
    else if (event === "error") handlers.onError?.(data);
    // 结构化事件（agent serve ≥ v1.9）。老版本不发这些，走下面的自由文本兜底，
    // 所以升级前后前端都不会白屏。
    // answer_reset 必须显式分流：落进下面的 onEvent 就会被当成自由文本叙述，
    // 而它没有 text 字段，等于这条边界被静默丢掉，重复照旧。
    else if (event === "answer_reset") handlers.onAnswerReset?.(typeof data === "string" ? {} : data || {});
    // 思考流同样必须显式分流：落进 onEvent 就会被当成"老 agent 的自由文本叙述"，
    // 一段思考几百个碎片，注记那条路只留最近 12 行，等于把真正的执行叙述挤没了。
    else if (event === "reasoning") {
      handlers.onReasoning?.(typeof data === "string" ? { text: data } : data || {});
    }
    else if (event === "context") handlers.onContext?.(data);
    // 准备阶段进展。必须显式分流：落进下面的 onEvent 兜底会被当成"老 agent 的自由
    // 文本叙述"，于是一串 {"stage":"tools",...} 直接印在对话里。
    else if (event === "stage") handlers.onStage?.(typeof data === "string" ? {} : data || {});
    // todos 同样要显式分流：落进 onEvent 会被当成老 agent 的自由文本叙述。
    else if (event === "todos") handlers.onTodos?.(typeof data === "string" ? {} : data || {});
    // 目标模式的验收进度。同样必须显式分流 —— 落进 onEvent 会被当成自由文本叙述，
    // 于是一串 {"phase":"judged",...} 直接印在对话里。
    else if (event === "goal") handlers.onGoal?.(typeof data === "string" ? {} : data || {});
    else if (event === "step") handlers.onStep?.(data);
    else if (event === "skill_match") handlers.onSkillMatch?.(data);
    // 记忆召回同样必须显式分流：落进下面的 onEvent 兜底会被当成"老 agent 的自由
    // 文本叙述"，于是一串 {"count":3,...} 直接印在对话里。
    else if (event === "memory_recall") handlers.onMemoryRecall?.(typeof data === "string" ? {} : data || {});
    else if (event === "result_card") handlers.onResultCard?.(data);
    else if (event === "file_change") handlers.onFileChange?.(data);
    else if (event === "permission_request") handlers.onPermission?.(data);
    else if (event === "permission_timeout") handlers.onPermissionTimeout?.(data);
    // 活轮回放的边界事件。同样必须显式分流 —— 落进 onEvent 会被当成老 agent 的
    // 自由文本叙述，在时间线上凭空多出两行没有正文的注记。
    // 追加指令与选项卡同样必须显式分流：落进 onEvent 兜底会被当成"老 agent 的
    // 自由文本叙述"，于是一串 JSON 直接印在对话里。
    // 用户按了停止 —— **正常结局**，不是 error（画成红色的失败会让人以为出了问题）。
    else if (event === "cancelled") handlers.onCancelled?.(typeof data === "string" ? {} : data || {});
    else if (event === "injected") handlers.onInjected?.(typeof data === "string" ? {} : data || {});
    else if (event === "question_request") handlers.onQuestion?.(data);
    else if (event === "question_timeout") handlers.onQuestionTimeout?.(data);
    else if (event === "live_begin") handlers.onLiveBegin?.(typeof data === "string" ? {} : data || {});
    else if (event === "live_end") handlers.onLiveEnd?.(typeof data === "string" ? {} : data || {});
    else handlers.onEvent?.(data);
  };
  while (true) {
    const { value, done } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: !done });
      let idx = buffer.indexOf("\n\n");
      while (idx >= 0) {
        emit(buffer.slice(0, idx));
        buffer = buffer.slice(idx + 2);
        idx = buffer.indexOf("\n\n");
      }
    }
    if (done) break;
  }
  if (buffer.trim()) emit(buffer);
}

export type RewindResult = {
  ok: boolean; error?: string; detail?: string; dry_run?: boolean; turn?: number; prompt?: string;
  restore?: { path: string; action: string }[];
  conflicts?: { path: string; reason: string }[];
  skipped?: { path: string; reason: string }[];
  restored?: string[]; failed?: { path: string; reason: string }[];
};

/** 回到某一轮之前。dry_run 只说会发生什么。 */
export async function ivyeaChatRewind(body: {
  session_id: string; turn: number; expect: string; dry_run?: boolean; files?: boolean; force?: boolean;
}) {
  const { data } = await api.post<RewindResult>("/ivyea-agent/chat/rewind", body);
  return data;
}

export async function ivyeaChatSessions(limit = 30) {
  const { data } = await api.get<{ ok: boolean; sessions: IvyeaChatSession[] }>("/ivyea-agent/chat/sessions", {
    params: { limit },
  });
  return data;
}

/**
 * 历史会话详情，**按轮**分页。
 *
 * turns = 这一页要几轮；before = 从第几轮往前取（翻更早的对话时传上一页的 from）。
 * 别改回按条数取：一次提问能产生几十条消息，按条切会把用户自己发的那句话挤出窗口 ——
 * 这正是"刷新之后我发的指令不见了"的成因。
 */
/** 这条会话现在有没有一轮正在跑（agent ≥ v1.15.17）。老 agent 不回报 → undefined。 */
export type IvyeaLiveStatus = { running?: boolean; seq?: number; started_ms?: number };

export async function ivyeaChatSession(
  sessionId: string, opts?: { turns?: number; before?: number },
) {
  const { data } = await api.get<{ ok: boolean; session: IvyeaChatSessionDetail;
                                   live?: IvyeaLiveStatus }>(
    `/ivyea-agent/chat/sessions/${encodeURIComponent(sessionId)}`,
    { params: { turns: opts?.turns, before: opts?.before } },
  );
  return data;
}

export async function ivyeaChatSessionDelete(sessionId: string) {
  const { data } = await api.delete<{ ok: boolean; deleted: string }>(
    `/ivyea-agent/chat/sessions/${encodeURIComponent(sessionId)}`,
  );
  return data;
}

/**
 * 回送一次写操作审批决策，解开 agent 侧阻塞的那一步。
 * choice 与 permission_request 事件里的 options[].key 对应
 * （approve / session / deny / abort，部分场景还有 edit）。
 */
export async function ivyeaChatPermission(params: {
  request_id: string;
  session_id?: string;
  choice: string;
  edits?: Record<string, any>;
}) {
  const { data } = await api.post<{ ok: boolean; error?: string; detail?: string }>(
    "/ivyea-agent/chat/permission",
    params,
    { timeout: 20000 },
  );
  return data;
}

/**
 * 把一条**追加指令**送进正在跑的那一轮（agent ≥ v1.16.0）。
 *
 * 回包里的 `accepted` 才是答案：false = 这条会话此刻没有活轮（或 agent 太老），
 * 调用方要把这句话当成下一轮发出去。**别把 accepted 当成"发送成功"** ——
 * 那会让用户以为说过的话进去了，实际谁也没读到。
 */
export async function ivyeaChatInject(params: { session_id: string; text: string }) {
  const { data } = await api.post<{
    ok: boolean; accepted?: boolean; reason?: string;
    item?: { id: string; text: string; ts: number }; pending?: number;
  }>("/ivyea-agent/chat/inject", params, { timeout: 20000 });
  return data;
}

/**
 * 真的停掉这条会话正在跑的那一轮（agent ≥ v1.16.0）。
 *
 * 回包里的 `cancelled` 才是答案：false = 这条会话本来就没有在跑的轮次（多半刚好
 * 收尾了）。**别把请求成功当成停住了** —— 那会显示"已停止"而它其实还在烧 token。
 */
export async function ivyeaChatCancel(params: { session_id: string }) {
  const { data } = await api.post<{ ok: boolean; cancelled?: boolean; reason?: string }>(
    "/ivyea-agent/chat/cancel", params, { timeout: 20000 });
  return data;
}

/**
 * 回送一次选项卡的选择。
 *
 * `session_id` **必填**：ops 按会话归属放行（那份归属落在库里，ops 重启还在），
 * 而不是靠内存里的 request_id 登记表 —— 后者一重启，用户面前那张卡就点不动了。
 */
export async function ivyeaChatQuestion(params: {
  request_id: string;
  session_id: string;
  answers: Record<string, string>;
}) {
  const { data } = await api.post<{ ok: boolean; error?: string }>(
    "/ivyea-agent/chat/question", params, { timeout: 20000 });
  return data;
}

/**
 * 此刻真的有一轮在跑的会话（只回自己的）。左栏的闪烁标记读它。
 *
 * `available: false` = agent 没起或版本太老。**这不等于"一条都没在跑"** ——
 * 调用方遇到它应当保持上一次的显示/不显示标记，而不是把正在执行的会话画成已停。
 */
export async function ivyeaLiveSessions() {
  const { data } = await api.get<{
    ok: boolean; available?: boolean;
    sessions: { id: string; started_ms?: number; seq?: number }[];
  }>("/ivyea-agent/chat/live-sessions", { timeout: 8000 });
  return data;
}

/** 一条待审批（跨会话列表用，字段来自 console_approvals 表）。 */
export type PendingApproval = {
  request_id: string;
  session_id: string;
  title: string;
  op_type: string;
  requested_at: number;
};

/** 我名下所有还没决定的审批，跨会话 —— 手机上审批的入口。 */
export async function ivyeaPendingApprovals() {
  const { data } = await api.get<{ ok: boolean; approvals: PendingApproval[] }>(
    "/ivyea-agent/console/approvals/pending");
  return data.approvals || [];
}
