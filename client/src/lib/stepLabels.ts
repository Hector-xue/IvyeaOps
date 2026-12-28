/**
 * 步骤芯片的文案层 —— 把 agent 的原始工具调用翻译成业务语言。
 *
 * 参考产品（beili / MyLevis）的关键体验差异不在动效，而在**过程说的是人话**：
 * 用户看到的是「生成市场调研报告 5.2s」而不是 `ivyea_ops_call_tool`。
 *
 * 文案有两个来源，优先级从高到低：
 *   1. 板块能力目录 `GET /api/ivyea-agent/ops-tools` —— 每条自带中文 `title`、
 *      `module`、`destructive`，是运行时注入的（`primeOpsToolLabels`）。
 *   2. 这里的内置动词表 —— agent 自带工具（读文件/搜索/联网…）的中文名，
 *      与 ivyea_agent/ui.py 的 `_TOOL_VERBS` 保持一致。
 * 都没命中时退回工具原名，绝不显示空白。
 */
import type { IvyeaStepEvent, ResultCardData } from "../api/ivyeaAgent";
import type { OpsToolInfo } from "../api/ivyeaAgentAdmin";

/** blocked = 被前置护栏拦下（流程纠偏），不是工具出错 —— 别画成红叉。 */
export type StepStatus = IvyeaStepEvent["status"];
export type StepPhase =
  | "skill" | "board" | "mcp" | "tool" | "subagent" | "knowledge" | "plan" | "note";

/** 时间线上的一行。结构化事件和自由文本兜底都归一到这个形状。 */
export type ConsoleStep = {
  receiptChecked?: boolean;
  key: string;
  seq: number;
  phase: StepPhase;
  /** 工具原名，用于调试与「查看原始参数」。 */
  name: string;
  /** 展示用中文名。 */
  title: string;
  icon: string;
  /** 参数摘要，如 `garden hose · US`。 */
  detail?: string;
  /** MCP 服务器名（phase === "mcp" 时有）。 */
  server?: string;
  status: StepStatus;
  reason?: string;
  ms?: number;
  destructive?: boolean;
  /**
   * 这一步和别的步**真的同时在跑**。
   *
   * 不是猜的：agent 的并行分支会先把本步所有工具的「开始」一次性发出来，再并发
   * 执行。所以一条 running 到达时若已有同类还在 running，两者必然重叠 ——
   * 顺序执行的话上一条早就收尾了。没有这个凭据就别在界面上写"并行"。
   */
  parallel?: boolean;
  args?: Record<string, any>;
  /** 板块结果的表格/图（agent ≥ v1.16.10）。 */
  cards?: ResultCardData[];
  /** 这一步**开始**的本地时刻（毫秒）。展开日志里的时刻列。 */
  at?: number;
};

// ── agent 自带工具的中文动词（对齐 ivyea_agent/ui.py:_TOOL_VERBS）──────────────
const TOOL_VERBS: Record<string, string> = {
  read_file: "读取文件", view_file: "读取文件",
  write_file: "写入文件", edit_file: "编辑文件",
  list_dir: "列目录", glob: "查找文件",
  grep: "搜索内容", search_code: "搜索代码", code_search: "搜索代码",
  code_symbols: "解析符号", code_impact: "评估影响面", code_apply_patch: "应用补丁",
  run_command: "执行命令", run_python: "执行 Python", run_tests: "运行测试",
  bash_output: "查看后台输出", kill_bash: "终止后台任务",
  web_search: "联网搜索", web_fetch: "抓取网页",
  knowledge_search: "查知识库", skill_search: "查技能", recall: "回忆记忆",
  remember: "记住结论",
  // 记忆那一组此前一个都没映射 —— 界面上显示的是英文原名，还被这一列的定宽
  // 截成 "memory..."（用户截图里就是它）。定宽是为了让整块对齐，不能因为一个
  // 没配文案的工具去改宽度；缺的是文案，补文案。
  memory_write: "记住", memory_search: "翻记忆", memory_read: "读记忆",
  core_memory_view: "看核心记忆", core_memory_edit: "改核心记忆",
  todo_write: "更新计划", progress_update: "汇报进度", self_critique: "自我复核",
  dispatch_subagent: "派发子任务",
  run_patrol: "跑巡检", run_account_diagnosis: "账户诊断", propose_actions: "生成调整建议",
  execute_actions: "执行调整", rollback: "回滚",
  run_listing_audit: "Listing 审计", run_review_audit: "评论审计",
  run_offer_audit: "Offer 审计", run_competitor_audit: "竞品审计",
  run_image_audit: "主图审计", run_image_ocr: "图片识字",
  mcp_list_tools: "列 MCP 工具", mcp_call_tool: "调用 MCP 工具",
  mcp_list_resources: "列 MCP 资源", mcp_read_resource: "读 MCP 资源",
  ivyea_ops_list_tools: "查板块能力", ivyea_ops_call_tool: "调用板块能力",
  apply_agent_changes: "合并子任务改动",
  ivyea_ops_read_result: "翻看完整结果", run_script: "批量取数汇总", tool_search: "载入工具",
  ask_user_question: "询问你的选择", skill_view: "读技能", skill_write: "写技能",
  web_images: "找配图", show_image: "展示图片",
  task_read: "读取任务", task_step: "推进任务", task_log: "记录任务", task_resume: "恢复任务",
};

/**
 * 每一步画什么图标。
 *
 * **值是 components/Icon 的登记名，不是字符**。以前这里存的是 ✦ ◧ ⚑ ⊙ ⑂ ▤ ☰ ·，
 * 直接塞进 JSX 当文字渲染 —— 粗细跟着正文字体走、基线和中文标签差一两像素，
 * 而 ⑂ ⌁ 这几个在 Windows 的默认中文字体里根本没有（用户截图里那个像 └ 的
 * 东西就是缺字回退出来的）。换成 lucide 之后一整列图标才是同一套笔画。
 */
const PHASE_ICONS: Record<StepPhase, string> = {
  skill: "step-skill",
  board: "step-board",
  mcp: "step-mcp",
  tool: "step-tool",
  subagent: "step-subagent",
  knowledge: "step-knowledge",
  plan: "step-plan",
  note: "step-note",
};

/**
 * 常用自带工具的专属形状。一屏几十行的时候，"这一步在联网还是在读文件"靠形状
 * 扫一眼就知道 —— 全用同一个扳手图标等于没有图标。没登记的照旧回落到 phase 图标。
 */
const TOOL_ICONS: Record<string, string> = {
  web_search: "tool-search", web_fetch: "tool-fetch",
  read_file: "tool-read", view_file: "tool-read",
  write_file: "tool-write", edit_file: "tool-write", code_apply_patch: "tool-write",
  run_command: "tool-shell", run_python: "tool-shell", run_tests: "tool-shell", run_script: "tool-shell",
  bash_output: "tool-shell", kill_bash: "tool-shell",
  grep: "tool-grep", search_code: "tool-grep", code_search: "tool-grep",
  glob: "tool-files", list_dir: "tool-files",
  knowledge_search: "step-knowledge", skill_search: "step-skill",
  recall: "tool-memory", remember: "tool-memory",
  memory_write: "tool-memory", memory_search: "tool-memory", memory_read: "tool-memory",
  core_memory_view: "tool-memory", core_memory_edit: "tool-memory",
  todo_write: "step-plan", progress_update: "step-plan", self_critique: "step-plan",
};

// ── 板块能力目录（运行时注入）─────────────────────────────────────────────────
let opsToolIndex: Record<string, OpsToolInfo> = {};

/** 任务台挂载时调一次，把板块能力的中文 title/destructive 灌进来。 */
export function primeOpsToolLabels(tools: OpsToolInfo[]): void {
  const next: Record<string, OpsToolInfo> = {};
  for (const t of tools) {
    if (t?.name) next[t.name] = t;
  }
  opsToolIndex = next;
}

export function opsToolInfo(name: string): OpsToolInfo | undefined {
  return opsToolIndex[name];
}

/** 已知的板块能力列表（用于任务台的「能力」提示）。 */
export function knownOpsTools(): OpsToolInfo[] {
  return Object.values(opsToolIndex);
}

// ── 参数摘要 ─────────────────────────────────────────────────────────────────
/** 挑出最能说明「这一步在干嘛」的几个参数值，拼成一行短摘要。 */
const DETAIL_KEYS = [
  "query", "q", "keyword", "asin", "pattern", "path", "url", "command",
  "name", "tool", "server", "marketplace", "country", "site", "mode",
  "project_id", "job_id", "sid", "days", "skill_name",
];

export function summarizeArgs(args?: Record<string, any>, skip: string[] = []): string {
  if (!args || typeof args !== "object") return "";
  const parts: string[] = [];
  for (const k of DETAIL_KEYS) {
    if (skip.includes(k)) continue;
    const v = (args as any)[k];
    if (v === undefined || v === null || v === "") continue;
    if (typeof v === "object") continue;
    const s = String(v).trim();
    if (!s) continue;
    parts.push(s.length > 42 ? s.slice(0, 42) + "…" : s);
    if (parts.length >= 3) break;
  }
  return parts.join(" · ");
}

// ── 结构化事件 → 时间线行 ────────────────────────────────────────────────────
/**
 * 把一条 `step` 事件翻译成时间线行。
 *
 * 三种需要特殊拆包的调用（agent 不把 MCP/板块工具扁平化进工具名空间，
 * 真实工具藏在参数里，所以必须提到顶层才能显示成人话）：
 *   - `ivyea_ops_call_tool` → 板块能力，中文名来自 ops-tools 目录
 *   - `mcp_call_tool`       → MCP 工具，标签是 `<server> · <tool>`
 *   - `dispatch_subagent`   → 子任务
 */
export function stepFromEvent(ev: IvyeaStepEvent): ConsoleStep {
  const args = ev.args || {};
  const status: StepStatus = ev.outcome === "cancelled" ? "cancelled" : ev.status === "ok" && !ev.receipt_checked && (ev.name === "ivyea_ops_call_tool" || ev.name === "ivyea_ops_read_result" || ev.name === "mcp_call_tool" || ev.name?.startsWith("mcp__")) ? "unknown" : ev.status || "running";
  const ms = typeof ev.ms === "number" ? ev.ms : undefined;
  // at 取**收到这条事件的本地时刻**。agent 的 step 事件不带时间戳，而展开的日志
  // 需要一列时刻（"卡在哪一步、卡了多久"靠它读）。用本地时钟是诚实的：它标的就是
  // "浏览器在这一刻看到了这一步"，不冒充服务端时间。
  const base = { receiptChecked: ev.receipt_checked, key: ev.id || `${ev.seq}`, seq: ev.seq ?? 0, status, ms, args, name: ev.name,
                 at: Date.now(), ...(ev.cards?.length ? { cards: ev.cards } : {}) };

  // 板块能力：serve 已把真实工具名提到 ev.tool；老事件里退回读 args.name。
  if (ev.name === "ivyea_ops_call_tool" || ev.phase === "board") {
    const toolName = ev.tool || String(args.name || "");
    const info = opsToolIndex[toolName];
    return {
      ...base,
      phase: "board",
      icon: PHASE_ICONS.board,
      title: info?.title || toolName || "板块能力",
      detail: summarizeArgs(args.arguments || args, ["name", "tool"]),
      destructive: info?.destructive,
    };
  }

  // MCP：server / tool 同样藏在参数里。
  if (ev.name === "mcp_call_tool" || ev.phase === "mcp") {
    const server = ev.server || String(args.server || "");
    const toolName = ev.tool || String(args.tool || "");
    // 活动栏的第一列只容纳四个汉字。服务名固定，用户需要先看到查了什么、查哪一段。
    if (/^ivyea-ops(?:-task\d*)?$/.test(server) && toolName) {
      const labels: Record<string, string> = {
        bi_query: "经营查询", bi_margin_diagnosis: "毛利诊断", bi_status: "数据状态",
        store_profit: "利润查询", store_inventory: "库存查询", keyword_strategy: "关键词策略",
        lingxing_read: "领星取数", lingxing_datasets: "数据目录", lingxing_dashboard: "领星看板",
        ivyea_ops_read_result: "读取结果", ivyea_ops_task: "领取任务",
        ivyea_datasource_call: "来源查询", ivyea_datasource_tools: "来源工具",
      };
      const fields = (args.arguments || args) as Record<string, unknown>;
      const range = [fields.start, fields.end].filter(v => typeof v === "string" && v).join(" 至 ");
      const info = opsToolIndex[toolName];
      const label = Object.prototype.hasOwnProperty.call(labels, toolName) ? labels[toolName] : undefined;
      return {
        ...base, phase: "mcp", icon: PHASE_ICONS.mcp, server,
        title: label || info?.title || "共享工具",
        detail: [toolName, range, summarizeArgs(fields, ["server"]), server].filter(Boolean).join(" · "),
      };
    }
    return {
      ...base,
      phase: "mcp",
      icon: PHASE_ICONS.mcp,
      server,
      title: [server, toolName].filter(Boolean).join(" · ") || "MCP 工具",
      detail: summarizeArgs(args.arguments || {}, []),
    };
  }

  if (ev.name === "dispatch_subagent" || ev.phase === "subagent") {
    // 子 agent 的**调研任务**才是有信息量的东西，"子任务"三个字等于没说。
    // 放进 title 而不是 detail：detail 在芯片里会被挤成一小截。
    const task = String(args.task || "").trim();
    return {
      ...base,
      phase: "subagent",
      icon: PHASE_ICONS.subagent,
      title: task || "子 agent 调研",
    };
  }

  const phase: StepPhase =
    ev.phase === "knowledge" ? "knowledge" : ev.phase === "plan" ? "plan" : "tool";
  return {
    ...base,
    phase,
    icon: TOOL_ICONS[ev.name] || PHASE_ICONS[phase],
    title: TOOL_VERBS[ev.name] || ev.name || "执行步骤",
    detail: summarizeArgs(args),
  };
}

/** 终端色码。agent 的叙述是照着终端输出写的，里面夹着 ANSI 转义序列
 *  （\x1b[36m⏺\x1b[0m 这种）。直接渲染到网页上就是一串乱码。 */
const ANSI = /\u001b\[[0-9;]*m/g;

/** 一行注记最多显示多少字。叙述里偶尔会带整段计划（实测最长 3685 字），
 *  一行铺开就把时间线撑没了。 */
const NOTE_MAX = 120;

/**
 * 自由文本兜底 —— agent serve < v1.9 只发人话叙述，没有结构化步骤。
 * 这时不做正则猜工具名（叙述文案一改就全错），老老实实渲染成一行注记，
 * 用户至少能看到「它正在做什么」，而不是一个不动的转圈。
 *
 * **新版 agent 两种都发**，那时候这条兜底就不该再渲染 —— 否则同一个动作
 * 会以「结构化步骤」和「终端叙述」两种形态各出现一次。判断在调用方。
 */
export function noteStep(text: string, seq: number): ConsoleStep {
  const line = text.replace(ANSI, "").trim().replace(/\s+/g, " ");
  return {
    key: `note-${seq}`,
    seq,
    phase: "note",
    name: "",
    icon: PHASE_ICONS.note,
    title: line.length > NOTE_MAX ? line.slice(0, NOTE_MAX) + "…" : line,
    status: "ok",
    at: Date.now(),
  };
}

/** 耗时显示：<1s 用毫秒，其余保留一位小数。 */
export function formatMs(ms?: number): string {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms <= 0) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

/** 把同一 id 的 running → ok/error 就地合并，保持时间线只有一行。 */
export function mergeStep(list: ConsoleStep[], next: ConsoleStep): ConsoleStep[] {
  const idx = list.findIndex((s) => s.key === next.key && s.phase !== "note");
  if (idx < 0) {
    // 新来的子 agent，若此刻已有同类在跑 —— 它们是真并行（见 ConsoleStep.parallel）。
    if (next.phase === "subagent" && next.status === "running") {
      const running = list.filter((s) => s.phase === "subagent" && s.status === "running");
      if (running.length) {
        return [
          ...list.map((s) => (running.includes(s) ? { ...s, parallel: true } : s)),
          { ...next, parallel: true },
        ];
      }
    }
    return [...list, next];
  }
  const prev = list[idx];
  const merged: ConsoleStep = {
    ...prev,
    ...next,
    // 收尾事件常常不再带参数，别把已经显示出来的明细擦掉。
    detail: next.detail || prev.detail,
    title: next.title || prev.title,
    args: next.args && Object.keys(next.args).length ? next.args : prev.args,
    destructive: next.destructive ?? prev.destructive,
    // 收尾事件不带这个标记，别把已经判定出来的并行关系擦掉
    parallel: next.parallel ?? prev.parallel,
    // 时刻要留**开始**那一下。合并时被收尾事件覆盖的话，日志里每一行都会变成
    // "它结束的时间"，一整列时刻就都往后挪了。
    at: prev.at ?? next.at,
  };
  const out = [...list];
  out[idx] = merged;
  return out;
}

// 1.17.1 的派发成功只表示函数返回了文本。仅在工具消息通道解包，
// 不把正文、知识库或工具参数中的字段当作状态。
export const issues = {
  error: "执行失败", partial: "部分完成，请核对缺项", timeout: "等待超时，请先查回执",
  unknown: "结果未确认，请先查回执", cancelled: "已取消", pending: "仍在处理",
  submitted: "已提交，等待回执", permission_denied: "权限不足，请检查授权",
  bad_arguments: "参数无效，请修改输入", rate_limited: "调用受限，请稍后再查",
};

export function withReceipt(s: ConsoleStep, content?: string): ConsoleStep {
  if (s.status !== "ok" && s.status !== "unknown") return s;
  const board = s.name === "ivyea_ops_call_tool" || s.name === "ivyea_ops_read_result";
  const mcp = s.name === "mcp_call_tool" || s.name.startsWith("mcp__");
  if (!board && !mcp) return s;
  const text = String(content ?? "").trim();
  if (/^(用户终止|已取消：|用户已终止)/.test(text)) return { ...s, status: "cancelled" };
  if (/^(已拦截：|已跳过：|计划模式（只读）|用户刚刚拒绝)/.test(text)) return { ...s, status: "blocked" };
  if (mcp && /^(未配置 MCP 服务器|MCP 错误（|MCP 调用出错（|需要 server 和 tool|arguments 不是合法|\S+ (缺必填参数|不认识参数|没有工具))/.test(text)) return { ...s, status: "error" };
  const marked = mcp && text.startsWith("[工具返回错误]");
  let data;
  try { data = JSON.parse(text.replace(/^\[工具返回错误\]\s*/, "")); }
  catch { /* 普通 MCP 可以返回文本。工具桥结果过长时可能截断。 */ }
  if (!text) return s.receiptChecked ? s : { ...s, status: "unknown" };
  const state = data?.state || data?.error;
  const failed = marked || data?.isError === true || (board && data?.ok === false);
  if (failed || board && data?.state && data.state !== "ok") {
    const status: StepStatus = Object.prototype.hasOwnProperty.call(issues, state) ? state : "error";
    return { ...s, status, reason: data?.error === "not_found" ? "未找到指定目标，请核对名称" : issues[status as keyof typeof issues] };
  }
  if (board && data?.pending) return { ...s, status: "pending" };
  if (board && data?.ok !== true) return { ...s, status: "unknown" };
  return { ...s, status: "ok" };
}

/** 实时 final 只有末 30 条，不带调用 ID。仅完整本轮且数量对齐时按派发顺序使用。 */
export function finalSteps(steps: ConsoleStep[], messages: unknown): ConsoleStep[] {
  const rows = Array.isArray(messages) ? messages : [];
  const start = rows.map(r => r?.role).lastIndexOf("user");
  const receipts = start < 0 ? [] : rows.slice(start + 1).filter(r => r?.role === "tool");
  const byId = new Map(receipts.filter(r => r.tool_call_id).map(r => [r.tool_call_id, r]));
  const aligned = receipts.length === steps.filter(s => s.phase !== "note").length;
  let index = 0;
  return steps.map(s => {
    if (s.phase === "note") return s;
    const row = byId.size ? byId.get(s.key) : aligned ? receipts[index++] : undefined;
    if (s.status === "running") return { ...s, status: "unknown" };
    return withReceipt(s, row?.content);
  });
}
