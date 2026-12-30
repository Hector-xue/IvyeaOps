/**
 * Bot 中控台的假后端（server/app/services/bots）。有状态：批准、再做一次、开始、追加都真的改数据，
 * 验证台里点完能看到卡片换列 —— 只回固定 JSON 的话，验的只是按钮长什么样。
 *
 * 一个工作单把白板的每一列都占上（需要你 ×2 / 待执行 / 执行中 / 待验收 / 完成 / 失败），
 * 另有一个已完成带汇报的、一个待确认的、一个正在拆的。
 *
 * 工作台重设计（ADR-0082）：名册带两个分身（中控自建的「审查员」、你建的「文案」，都跑在 IvyeaAgent 上）；
 * 卡片带步骤记录（trace），在跑的两张同时出步骤（并排视图），其中一张中途换过号。
 */
import { botsExtrasMock, memoryCount, resetExtras } from "./mockBotsExtras";
import { employeePersonas } from "./mockDigital";

const now = () => Date.now() / 1000;
const T0 = now() - 1800;

const ROSTER = [
  { id: "ops", engine: "ops", label: "IvyeaOps 程序", kind: "program", ready: true, problem: "", caps: {}, primary: false,
    role: "直接调 ops 已有功能取数据：类目、竞品、关键词、店铺报表", enabled: true },
  { id: "ivyea", engine: "ivyea", label: "IvyeaAgent", kind: "agent", ready: true, problem: "", caps: { text: true, isolated_text: true, tools: true, vision: true }, primary: true,
    role: "亚马逊运营分析、报告撰写", enabled: true, model: "deepseek-chat" },
  { id: "claude", engine: "claude", label: "Claude Code", kind: "agent", ready: true, problem: "", caps: { text: true, isolated_text: true, tools: true, vision: true }, primary: false,
    role: "写代码、做网页和表格", enabled: true, model: "sonnet" },
  { id: "codex", engine: "codex", label: "Codex", kind: "agent", ready: true, problem: "", caps: { text: true, isolated_text: true, public_research: true, workspace_write: true, tools: true }, primary: false,
    role: "", enabled: true, model: "gpt-5-codex" },
  { id: "hermes", engine: "hermes", label: "Hermes", kind: "agent", ready: true, problem: "", caps: { text: true, tools: true },
    primary: false, role: "", enabled: true },
  { id: "gemini", engine: "gemini", label: "Gemini CLI", kind: "agent", ready: false, problem: "没登录", fix: "在终端里跑 gemini 登录一次", caps: { text: true, tools: true },
    primary: false, role: "", enabled: true },
];
const PERSONAS: any[] = [];
function resetPersonas() {
  PERSONAS.length = 0;
  PERSONAS.push(
    { id: "p-reviewer01", label: "审查员", role: "按验收标准逐条核对结果", brief: "只按标准核对，引用原文作依据；不替执行者重做",
      engine: "", created_by: "ivyea", auto: true, created_at: T0 - 100 },
    { id: "p-writer0001", label: "文案", role: "写结论、报告和对外文字", brief: "短句，先结论后依据；不写没有依据的数字",
      engine: "ivyea", created_by: "you", auto: false, created_at: T0 - 3600 },
  );
}
/** 名册行：分身借引擎的 ready / caps / model（和后端 roster._persona_rows 一个形状） */
function personaRows() {
  return [...PERSONAS,...employeePersonas()].map((p) => {
    const eng = ROSTER.find((b) => b.id === (p.engine || "ivyea"))!;
    return { id: p.id, engine: eng.id, label: p.label, kind: "agent", ready: eng.ready, problem: eng.problem, caps: eng.caps, primary: false,
      role: p.role, enabled: true, model: (eng as any).model,
      persona: { brief: p.brief, engine: p.engine, engine_note: "", engine_label: eng.label, created_by: p.created_by, auto: p.auto, created_at: p.created_at } };
  });
}
const TEMPLATES = [
  { key: "reviewer", name: "审查员", role: "按验收标准逐条核对结果", brief: "只按标准核对，引用原文作依据；不替执行者重做" },
  { key: "tester", name: "测试验证员", role: "跑测试、复现问题、核对改动", brief: "先跑再说，报告里写清命令和输出" },
  { key: "researcher", name: "调研员", role: "查资料、取数据、整理出处", brief: "每条结论带出处；查不到就说查不到" },
  { key: "writer", name: "文案", role: "写结论、报告和对外文字", brief: "短句，先结论后依据" },
  { key: "rootcause", name: "根因分析员", role: "从现象倒推原因，给能验证的假设", brief: "先列证据再下判断；每个假设写怎么验证" },
  { key: "patroller", name: "运营巡检员", role: "定时看店铺和广告数据，挑出该处理的", brief: "只报异常和变化，附数字；不改任何东西" },
];

/** 一步（和后端 agent_backends/steps.describe 一个形状） */
const step = (verb: string, label: string, target: string, o: Record<string, unknown> = {}) =>
  ({ id: "s" + Math.random().toString(36).slice(2, 8), verb, label, target, add: 0, del: 0, status: "ok", note: "", ...o });

let seq = 0;
const card = (o: Record<string, unknown>) => ({
  id: "c" + String(++seq).padStart(10, "0"), title: "", goal: "", accept: [], deps: [], assignee: "ivyea", assign_reason: "角色匹配「运营分析」",
  program: null, write: false, write_ok: false, status: "ready", attempts: 0, outputs: [], summary: "", reviews: [], needs: null, notes: [],
  cost_usd: 0, cost_cny: 0, runs: 0, started_at: null, finished_at: null, updated_at: T0, last_step: "", ...o,
});

const REVIEW_OK = (by: string) => ({ pass: true, reason: "三条标准都满足，数据来源写清楚了", fix: "", by, at: T0 + 600,
  checks: [{ criterion: "列出前 20 个 ASIN", ok: true, why: "表里 20 行" }, { criterion: "含价格与月销", ok: true, why: "" }] });

function mkMain() {
  const c1 = card({ title: "拉露营椅类目 TOP 榜", goal: "用 Sorftime 取美国站 Camping Chairs 类目前 20 个 ASIN", assignee: "ops", assign_reason: "程序卡只交给 ops",
    program: { tool: "sorftime_category_products", args: { node_id: "3400371", site: "US" } }, status: "done", attempts: 1,
    accept: ["列出前 20 个 ASIN", "含价格与月销"], summary: "| ASIN | 价格 | 月销 |\n|---|---|---|\n| B0CHAIR001 | 39.99 | 8200 |\n| B0CHAIR002 | 54.99 | 6100 |\n| B0CHAIR003 | 29.99 | 5400 |",
    outputs: [{ name: "结果.json", rel: "结果.json", kind: "json", size: 18342, mtime: T0 + 400 }, { name: "TOP20.xlsx", rel: "TOP20.xlsx", kind: "sheet", size: 9120, mtime: T0 + 400 }],
    reviews: [REVIEW_OK("claude")], started_at: T0 + 60, finished_at: T0 + 610,
    trace: [step("data", "取数", "sorftime_category_products · Camping Chairs", { note: "20 行" })] });
  const c2 = card({ title: "挑 5 个竞品拆卖点", goal: "从 TOP 榜里挑价格带 30-60 美元的 5 个，读五点和差评，归纳卖点和痛点", deps: [c1.id], assignee: "claude",
    status: "running", attempts: 2, runs: 1, last_step: "读 B0CHAIR002 的差评", started_at: T0 + 700,
    accept: ["5 个竞品各有卖点 3 条", "痛点有出处"],
    reviews: [{ pass: false, reason: "第 4 个竞品不在价格带里", fix: "换成 30-60 美元之间的", by: "codex", at: T0 + 900, checks: [{ criterion: "价格带 30-60", ok: false, why: "B0CHAIR009 是 89.99" }] }] });
  const c3 = card({ title: "画价格带分布图", goal: "把 TOP 20 的价格做成分布图网页", deps: [c1.id], assignee: "claude", write: true, write_ok: false, status: "needs_you",
    needs: { kind: "approve_write", text: "这张卡要在磁盘上生成文件（网页、图片），开始前要你点一下批准。", at: now() - 120 } });
  const c4 = card({ title: "查竞品类目的退货率", goal: "到领星看同类目退货率", assignee: "ops", program: { tool: "lingxing_return_rate", args: {} }, status: "needs_you",
    needs: { kind: "denied", text: "这一步会改领星的设置，Bot 不能自己做。请到页面上做完再回来点「我做完了」。", link: "/lingxing", at: now() - 60 } });
  const c5 = card({ title: "写一页进场建议", goal: "基于前面几张卡写进场建议", deps: [c2.id, c3.id], assignee: "p-writer0001", accept: ["给出进不进的结论", "列 3 条风险"] });
  const c6 = card({ title: "核对关键词搜索量", goal: "用 SIF 查 camping chair 的搜索量", assignee: "codex", status: "running", attempts: 1, runs: 1, started_at: now() - 95,
    summary: "" });
  const c7 = card({ title: "抓 1688 同款价格", goal: "找供应链价格", assignee: "ivyea", status: "failed", attempts: 3,
    last_step: "1688 打不开", needs: { kind: "failed", text: "试了 3 次都没成：网络超时", at: now() - 300 } });
  return {
    id: "m0000000001", title: "露营椅市场调研", goal: "调研美国站露营椅市场：拉类目数据、挑 5 个竞品拆卖点，最后给我一页进场建议",
    owner: "ad***@example.com", status: "needs_you", error: "", plan_note: "拆成 7 张：先拉数据，再并行分析，最后汇总。",
    cards: [c1, c2, c3, c4, c5, c6, c7], report: null, followups: [], budget: { max_runs: 18, runs: 6 }, needs: null,
    workspace: "",
    created_at: T0, updated_at: now() - 60, started_at: T0 + 30, finished_at: null,
    live: { [c2.id]: { step: "读 B0CHAIR002 的差评", text: "B0CHAIR001：卖点 = 承重 300 磅、带杯架、收纳袋……\nB0CHAIR002：差评集中在扶手松动（23 条里 9 条）",
              trace: [step("data", "取数", "sorftime product_content · B0CHAIR001"), step("data", "取数", "sorftime product_content · B0CHAIR002"),
                      step("account", "换号", "已换到账号「个人账号」接着做"),
                      step("search", "搜索", "扶手 松动 site:amazon.com", { note: "9 条" }),
                      step("read", "读取", "差评/B0CHAIR002.json", { status: "run" })] },
            [c6.id]: { step: "调用 sif keyword_volume", text: "",
              trace: [step("tool", "调用", "sif keyword_volume · camping chair", { note: "41.2 万" }),
                      step("tool", "调用", "sif keyword_volume · folding camping chair", { status: "run" })] } },
  };
}

const REPORT = `## 结论
可以进，但只进 **30-60 美元** 价格带，主打「承重 + 扶手稳」。

## 数据
| 指标 | 数值 |
|---|---|
| TOP20 中位价 | $44.99 |
| TOP20 月销合计 | 86,400 |

## 做了什么
- **拉键盘类目数据**（完成）
  - 取了 TOP 20，带价格和月销
  - 中位价 $44.99

## 风险
1. 头部 3 家占了 41% 销量
2. 扶手松动是普遍差评，做不好会一样被骂
3. 旺季在 4-7 月，现在备货偏晚`;

function mkDone() {
  const a = card({ title: "拉键盘类目数据", status: "done", assignee: "ops", program: { tool: "sorftime_category_products", args: {} },
    summary: "已取 20 个 ASIN", reviews: [REVIEW_OK("ivyea")], started_at: T0, finished_at: T0 + 200 });
  const b = card({ title: "写结论", status: "done", deps: [a.id], summary: "见汇报", started_at: T0 + 200, finished_at: T0 + 500,
    reviews: [{ ...REVIEW_OK("p-reviewer01"), note: "同一个引擎换了角色复查（新开上下文），不是另一家独立验收" }],
    trace: [step("read", "读取", "拉键盘类目数据/结果.md"), step("write", "新建", "结论.md", { add: 38 })] });
  return { id: "m0000000002", title: "机械键盘进场评估", goal: "评估机械键盘能不能做", owner: "ad***@example.com", status: "done", error: "", plan_note: "",
    cards: [a, b], report: { text: REPORT, at: T0 + 520, partial: false, by: "ivyea" }, followups: [], budget: { max_runs: 6, runs: 4 }, needs: null,
    created_at: T0 - 86400, updated_at: T0 + 520, started_at: T0, finished_at: T0 + 520, live: {} };
}

function mkDraft() {
  const a = card({ title: "拉上周广告报表", assignee: "ops", program: { tool: "lingxing_ad_report", args: { days: 7 } }, accept: ["含花费、销售额、ACOS"] });
  const b = card({ title: "找浪费的词", deps: [a.id], accept: ["列出点击≥15 且 0 单的词"] });
  const c = card({ title: "整理成表", deps: [b.id], assignee: "claude", write: true, accept: ["Excel 一张"] });
  return { id: "m0000000003", title: "广告浪费词排查", goal: "把上周广告数据过一遍，找出浪费最多的词和该加价的词，整理成表", owner: "ad***@example.com",
    status: "draft", error: "", plan_note: "拆成 3 张。", cards: [a, b, c], report: null, followups: [], budget: { max_runs: 0, runs: 0 }, needs: null,
    created_at: now() - 600, updated_at: now() - 600, started_at: null, finished_at: null, live: {} };
}

const DIFF = `diff --git a/src/price.ts b/src/price.ts
index 1a2b3c4..5d6e7f8 100644
--- a/src/price.ts
+++ b/src/price.ts
@@ -1,6 +1,9 @@
 export function band(price: number): string {
-  if (price < 30) return "low";
+  if (!Number.isFinite(price)) return "unknown";
+  if (price < 30) return "low";
   if (price <= 60) return "mid";
   return "high";
 }
+
+export const BANDS = ["low", "mid", "high"] as const;
diff --git a/README.md b/README.md
index 0000001..0000002 100644
--- a/README.md
+++ b/README.md
@@ -3,3 +3,4 @@
 ## 价格带
 
 low / mid / high
+unknown：价格不是数字
`;

/** 代码类工作单（ADR-0081）：等你回答的提问、几家同时做、代码改动、跑着时等你批准的一步。 */
function mkCode() {
  const q = card({ title: "确认价格带口径", goal: "按什么划价格带", assignee: "codex", status: "needs_you", attempts: 1,
    needs: { kind: "question", text: "价格带按含税价还是不含税价划？两种算出来第 2 档差 4 个 ASIN。", options: ["含税价", "不含税价"], at: now() - 90 } });
  const race = card({ title: "写价格带函数", goal: "实现 band(price)", assignee: "claude", race: ["claude", "codex"], status: "done", attempts: 1,
    race_winner: "claude", summary: "加了非数字保护，见改动。",
    race_entries: [{ bot: "claude", ok: true, text: "加了 `Number.isFinite` 保护，非数字返回 unknown。", error: "" },
                   { bot: "codex", ok: true, text: "直接 `parseFloat` 后比较，没处理 NaN。", error: "" }],
    reviews: [{ pass: true, reason: "Claude Code 那份处理了非数字，Codex 那份没有", fix: "", by: "ivyea", at: T0 + 700, checks: [], ranking: ["claude", "codex"] }],
    write: true, write_ok: true,
    git: { branch: "bot/m0000000004/c-race", base: "main", path: "/tmp/wt/c-race", commit: "a1b2c3d4e5", changed: true, merged: "", pr: "",
           files: [{ path: "src/price.ts", add: 4, del: 1, binary: false }, { path: "README.md", add: 1, del: 0, binary: false }] },
    started_at: T0 + 300, finished_at: T0 + 434,
    trace: [step("read", "读取", "src/price.ts", { by: "claude" }), step("read", "读取", "src/price.ts", { by: "codex" }),
            step("edit", "编辑", "src/price.ts", { add: 4, del: 1, by: "claude" }), step("edit", "编辑", "src/price.ts", { add: 1, del: 1, by: "codex" }),
            step("edit", "编辑", "README.md", { add: 1, by: "claude" }),
            step("run", "运行", "pnpm test", { note: "8 passed", by: "claude" }), step("run", "运行", "pnpm test", { status: "error", note: "1 failed", by: "codex" })] });
  const run = card({ title: "补单测", goal: "给 band 写单测", deps: [race.id], assignee: "claude", status: "running", attempts: 1, runs: 1,
    write: true, write_ok: true, step_approve: true, last_step: "写 tests/price.test.ts", started_at: now() - 200,
    summary: "参考：https://vitest.dev/guide/ 的写法" });
  const kid = card({ title: "边界值用例", goal: "0、30、60、NaN", parent: run.id, depth: 1, assignee: "codex", status: "ready" });
  return { id: "m0000000004", title: "价格带函数修复", goal: "修 src/price.ts 的价格带划分，补单测", owner: "ad***@example.com",
    status: "needs_you", error: "", plan_note: "", workspace: "/root/demo-repo", attachments: [{ name: "复现录屏.mp4", kind: "video", video: "v000000000001" }],
    trigger: null, cards: [q, race, run, kid], report: null, followups: [], budget: { max_runs: 12, runs: 4 }, needs: null,
    created_at: T0 - 3600, updated_at: now() - 900, started_at: T0 - 3500, finished_at: null,
    codes: { [q.id]: "0004-1", [race.id]: "0004-2", [run.id]: "0004-3", [kid.id]: "0004-4" },
    live_caps: { claude: { inject: true, permissions: true, questions: true }, codex: { inject: false, permissions: false, questions: false } },
    live: { [run.id]: { step: "写 tests/price.test.ts", text: "import { band } from \"../src/price\";\n…",
      trace: [step("read", "读取", "src/price.ts"), step("plan", "更新计划", "3 项"), step("write", "新建", "tests/price.test.ts", { add: 46 }),
              step("run", "运行", "npx vitest run tests/price.test.ts", { status: "run" })],
      asks: [{ id: "p1", tool: "Bash", title: "运行 npx vitest run tests/price.test.ts", input: { command: "npx vitest run tests/price.test.ts" }, at: now() - 20 }] } } };
}

/** ADR-0084：派活前先给你看 / 撞额度等重置 / PR 检查没过 */
function mkExtras() {
  const prompt = card({ title: "写否词清单", goal: "按搜索词报告列出该否的词", assignee: "claude", status: "needs_you",
    needs: { kind: "prompt", text: "这张要交给 Claude Code 了。下面是要发给它的话，看过可以照原样发，也可以改了再发。", at: now() - 60,
      draft: "你在 Bot 工作台里做一张任务卡。\n\n## 目标\n按搜索词报告列出该否的词\n\n## 验收标准\n- 点击 ≥15 且 0 单\n- 附花费" } });
  const wait = card({ title: "汇总竞品价格", goal: "把 5 个竞品价格整理成表", assignee: "codex", status: "needs_you", attempts: 1,
    needs: { kind: "limit", text: "Codex 撞到额度上限了（5 小时窗口）。", at: now() - 300, resume_at: now() + 5400 } });
  const ci = card({ title: "修价格带边界", goal: "band(60) 应返回 mid", assignee: "claude", status: "needs_you", attempts: 1, write: true, write_ok: true,
    git: { branch: "bot/m0000000005/c-ci", base: "main", path: "/tmp/wt/c-ci", commit: "c0ffee1234", changed: true, merged: "",
      pr: "https://github.com/example/demo-repo/pull/9", files: [{ path: "src/price.ts", add: 1, del: 1, binary: false }],
      ci: { state: "failed", since: now() - 900, checked: now() - 60, failed: ["test (ubuntu)"], pushed: "c0ffee1234",
        log: "FAIL tests/price.test.ts > band > 60 是 mid\nAssertionError: expected 'high' to be 'mid'" } },
    needs: { kind: "ci", text: "PR 的检查没过：test (ubuntu)。", at: now() - 60, link: "https://github.com/example/demo-repo/pull/9" },
    summary: "改了 band 的边界判断。" });
  const rv = card({ title: "导出带表头", goal: "CSV 导出加表头", assignee: "codex", status: "needs_you", attempts: 1, write: true, write_ok: true,
    git: { branch: "bot/m0000000005/c-rv", base: "main", path: "/tmp/wt/c-rv", commit: "beef5678", changed: true, merged: "",
      pr: "https://github.com/example/demo-repo/pull/10", files: [{ path: "src/export.ts", add: 6, del: 0, binary: false }],
      ci: { state: "changes", since: now() - 7200, checked: now() - 60, failed: [], pushed: "beef5678", log: "", passed_at: now() - 3600,
        feedback: [{ who: "amy", text: "", at: now() - 600, where: "", kind: "changes" },
                   { who: "amy", text: "金额列要保留两位小数", at: now() - 590, where: "src/export.ts:42", kind: "line" }] } },
    needs: { kind: "ci", text: "PR 上有 2 条新的评审意见（amy）。可以让它照意见改好再推，或者自己去看。", at: now() - 60,
      link: "https://github.com/example/demo-repo/pull/10" }, summary: "导出加了表头。" });
  return { id: "m0000000005", title: "广告否词与价格带", goal: "排查否词、修价格带边界", owner: "ad***@example.com", status: "needs_you", error: "", plan_note: "",
    cards: [prompt, wait, ci, rv], report: null, followups: [], budget: { max_runs: 12, runs: 3 }, needs: null, confirm_prompts: true, external: true,
    requested_by: { kind: "github", name: "octocat", id: "42", url: "https://github.com/example/demo-repo/issues/42" },
    created_at: T0 - 600, updated_at: T0 - 400, started_at: T0 - 500, finished_at: null, live: {} };
}

const TRIGGERS: any[] = [];
function resetTriggers() {
  TRIGGERS.length = 0;
  TRIGGERS.push(
    { id: "t1", kind: "schedule", name: "每日销量早报", goal: "整理昨天各店铺销量和广告花费，标出异常", cron: "0 9 * * *", cron_text: "每天 09:00",
      auto_start: true, enabled: true, owner: "ad***@example.com", created_at: T0, last_fired: now() - 3600 * 5, last_mission: "m0000000002",
      fired: 12, last_error: "", next_at: now() + 3600 * 19 },
    { id: "t2", kind: "feishu", name: "飞书", goal: "", cron: "", auto_start: true, enabled: true, owner: "ad***@example.com", created_at: T0,
      last_fired: null, last_mission: "", fired: 0, last_error: "", next_at: null, token_tail: "x9Qa" },
  );
}

/** 不在 /bots/ 下、但 Bot 页面会用到的：网页快照 */
export function botsExtraMock(full: string, method: string, body: any): unknown {
  if (full.startsWith("/preview/web") && method === "post") {
    return { id: "s000000000001", url: body.url, title: "Vitest 指南", image: "/ivyea-logo.png" };
  }
  return undefined;
}

const S: { missions: any[]; events: Record<string, any[]> } = { missions: [], events: {} };
function reset() {
  seq = 0;
  S.missions = [mkMain(), mkDone(), mkDraft(), mkCode(), mkExtras()];
  if ((window as any).__longBotHistory) {
    for (let n = 0; n < 36; ++n) {
      const sample = mkDone();
      sample.cards[0].status = "failed";
      sample.cards[1].status = "skipped";
      S.missions.push({ ...sample, id: "m10" + String(n).padStart(8, "0"), title: "显卡调研 " + n, updated_at: T0 - 90000 - n });
    }
  }
  resetTriggers();
  resetExtras();
  resetPersonas();
  const m = S.missions[0];
  S.events = {
    [m.id]: [
      { seq: 1, ts: T0, kind: "plan", text: "拆好了 7 张卡" },
      { seq: 2, ts: T0 + 60, kind: "start", text: "IvyeaOps 程序 开始「拉露营椅类目 TOP 榜」", card: m.cards[0].id, bot: "ops" },
      { seq: 3, ts: T0 + 610, kind: "pass", text: "Claude Code 验收通过", card: m.cards[0].id, bot: "claude" },
      { seq: 4, ts: T0 + 900, kind: "rework", text: "Codex 验收没通过：第 4 个竞品不在价格带里", card: m.cards[1].id, bot: "codex" },
      { seq: 5, ts: now() - 120, kind: "needs", text: "「画价格带分布图」要写文件，等你批准", card: m.cards[2].id },
    ],
  };
}
reset();

const progress = (m: any) => {
  const p: any = { total: m.cards.length, ready: 0, running: 0, review: 0, needs_you: 0, done: 0, failed: 0, skipped: 0 };
  for (const c of m.cards) p[c.status] += 1;
  return p;
};
const view = (m: any) => {
  const snapshot = { ...m, progress: progress(m), estimate: m.cards.length * 2, looping: m.status === "running", seq: (S.events[m.id] || []).length };
  // 模拟 HTTP 的独立快照，撤回排队问题等后续操作不能反过来修改组件已收到的消息。
  return m.manager ? structuredClone(snapshot) : snapshot;
};
/** 「此刻」一行（后端 service._now_line：最近一张在跑的卡的最后一步） */
const nowLine = (m: any) => {
  for (const c of m.cards) {
    if (c.status !== "running" && c.status !== "review") continue;
    const tr = m.live?.[c.id]?.trace || [];
    const last = tr[tr.length - 1];
    return last ? `${last.label} ${last.target}` : m.live?.[c.id]?.step || c.last_step || "";
  }
  return "";
};
const summary = (m: any) => ({ manager_busy: !!m.manager?.busy,
  manager_discussion: !!(m.manager && m.status === "draft" && !m.manager.proposal), id: m.id, title: m.title, status: m.status, goal: m.goal, progress: progress(m),
  needs: m.cards.filter((c: any) => c.status === "needs_you").length, created_at: m.created_at, updated_at: m.updated_at, error: m.error, owner: m.owner,
  now: nowLine(m), running: m.cards.filter((c: any) => c.status === "running" || c.status === "review").length,
  workspace: m.workspace ? String(m.workspace).split("/").filter(Boolean).pop() : "" });

const SHEET = { sheets: [{ name: "TOP20", total_rows: 4, truncated: false, cols: 3, cols_truncated: false,
  rows: [["ASIN", "价格", "月销"], ["B0CHAIR001", "39.99", "8200"], ["B0CHAIR002", "54.99", "6100"], ["B0CHAIR003", "29.99", "5400"]] }] };

function event(m: any, text: string, cid?: string, kind = "note") {
  const list = (S.events[m.id] ||= []);
  list.push({ seq: list.length + 1, ts: now(), kind, text, card: cid });
}

/** 新建一张工作单（目标框、巡视建议、讨论结论都走这里）：1.5 秒后拆好 */
function newMission(goal: string, extra: any = {}, autoStart = false) {
  const m: any = { ...mkDraft(), id: "m" + String(Date.now()).slice(-10), title: String(goal).slice(0, 14), goal, status: "planning", cards: [], ...extra };
  S.missions.unshift(m);
  event(m, "收到目标，准备拆任务", undefined, "plan");
  event(m, "IvyeaAgent 正在拆任务…", undefined, "plan");
  // 目标里带「【慢】」：一直停在拆任务中（截拆任务画面用）
  if (String(goal).includes("【慢】")) return view(m);
  setTimeout(() => { const d = mkDraft(); m.cards = d.cards; m.status = autoStart ? "running" : "draft"; event(m, "拆好了 3 张卡", undefined, "plan"); }, 1500);
  return view(m);
}

/** 返回 undefined = 不归这里管 */
export function botsMock(full: string, method: string, body: any): unknown {
  if (!full.startsWith("/bots/")) return undefined;
  const [path, qs] = full.split("?");
  const q = new URLSearchParams(qs || "");
  const parts = path.split("/").filter(Boolean); // bots, missions, mid, cards, cid, x
  const ex = botsExtrasMock(path, method, body, newMission);
  if (ex !== undefined) return ex;
  if (parts[1] === "roster") {
    const busy: Record<string, number> = {};
    const doing: Record<string, any[]> = {};
    for (const m of S.missions) for (const c of m.cards) if (c.status === "running" || c.status === "review") {
      busy[c.assignee] = (busy[c.assignee] || 0) + 1;
      const tr = m.live?.[c.id]?.trace || [];
      const last = tr[tr.length - 1];
      (doing[c.assignee] ||= []).push({ mission: m.id, mission_title: m.title, card: c.id, card_title: c.title, status: c.status,
        step: last ? `${last.label} ${last.target}` : m.live?.[c.id]?.step || "", since: c.started_at });
    }
    const primary=new URLSearchParams(location.search).get("mockPrimary");
    return { bots: [...ROSTER, ...personaRows()].map((b) => ({ ...b, primary:primary?b.id===primary:b.primary, busy: busy[b.id] || 0, doing: doing[b.id] || [],
      memory: b.kind === "agent" ? memoryCount(b.id) : 0 })) };
  }
  if (parts[1] === "personas") {
    if (parts[2] === "templates") return { templates: TEMPLATES, max: 12 };
    const pp = PERSONAS.find((x) => x.id === parts[2]);
    if (parts[2] === "from-draft") {
      const n = { id: "p-" + Date.now().toString(36), label: body.name, role: body.role || "", brief: body.brief || "", engine: body.engine || "",
        created_by: "you", auto: false, created_at: now() };
      PERSONAS.push(n);
      return { persona: { ...n, name: n.label } };  // 后端分身记录叫 name（personas.create）
    }
    if (method === "post") {
      const n = { id: "p-" + Date.now().toString(36), label: body.name, role: body.role || "", brief: body.brief || "", engine: body.engine || "",
        created_by: "you", auto: false, created_at: now() };
      PERSONAS.push(n);
      return { persona: n };
    }
    if (!pp) return {};
    if (method === "delete") { PERSONAS.splice(PERSONAS.indexOf(pp), 1); return { ok: true }; }
    Object.assign(pp, { label: body.name ?? pp.label, role: body.role ?? pp.role, brief: body.brief ?? pp.brief, engine: body.engine ?? pp.engine, auto: false });
    return { persona: pp };
  }
  if (parts[1] === "triggers") {
    const t = TRIGGERS.find((x) => x.id === parts[2]);
    if (parts.length === 2 && method === "post") {
      const n = { id: "t" + Date.now(), owner: "ad***@example.com", created_at: now(), last_fired: null, last_mission: "", fired: 0, last_error: "",
        next_at: body.kind === "schedule" ? now() + 3600 : null, enabled: true, cron_text: body.cron ? "按 " + body.cron : "", token_tail: body.kind === "schedule" ? "" : "Ab12", ...body };
      TRIGGERS.push(n);
      return { trigger: n, token: n.kind === "schedule" ? "" : "tok_demo_Ab12", feishu: n.kind === "feishu" ? { pushed: true } : {} };
    }
    if (parts.length === 2) return { items: TRIGGERS, hook_path: "/api/bot-hooks/" };
    if (!t) return {};
    if (parts[3] === "token") return { trigger: t, token: "tok_new_Zz99", feishu: t.kind === "feishu" ? { pushed: true } : {} };
    if (parts[3] === "fire") { t.fired += 1; t.last_fired = now(); t.last_mission = "m0000000003"; return { mission: "m0000000003" }; }
    if (method === "delete") { TRIGGERS.splice(TRIGGERS.indexOf(t), 1); return { ok: true }; }
    Object.assign(t, body);
    return { trigger: t };
  }
  if (parts[1] === "manager" && method === "post") {
    const proposal = {goal: "核对美国站广告花费", scope: "只分析已上传的报表，不调整出价或预算。",
      checks: ["按站点和币种分开汇总", "从销售额和花费复算 ACOS，标记分母为零的记录"]};
    (window as any).__managerBody = body;
    const g = { public_query: body.public_query, business: body.business,
      leader_source: body.leader ? "manual" : "global", leader: body.leader || "ivyea", executor: body.executor || "claude", revision: 1, confirmed: 0,
      messages: [{role: "user", text: body.goal, at: now()}], busy: "处理中", rounds: [], proposal: null };
    const x: any = { ...mkDraft(), id: "mmanager002", title: proposal.goal, goal: body.goal, manager: g, cards: [] };
    S.missions.unshift(x);
    event(x, "开始讨论");
    S.events[x.id].push({seq:2, ts:now(), kind:"note", stage:"讨论", model:"demo-research-model",
      effort:"high", bot:g.leader, text:"讨论 · 测试引擎 · demo-research-model · 推理 high"});
    const respond = () => {
      Object.assign(g, { proposal, busy: "" });
      x.cards = [card({ title: "复算广告成本销售比", goal: "按站点复算", accept: proposal.checks, assignee: g.executor })];
      if ((window as any).__longManagerReply) {
        Object.assign(g, {proposal:null});
        x.cards = [];
        g.messages.push({role:"research", by:"研究未取得资料", text:"HTTP 402，配额不足。", at:now()} as any);
        g.messages.push({role:"manager", text:"## 核实情况\n公开查询失败。请保留现有配置。\n\n" +
          "先核实客户端版本和设备支持范围，再对照桌面端的连接状态。\n\n".repeat(24), at:now()});
      } else {
        g.messages.push({role: "manager", text: "建议先确认归因窗口。最近几天的订单可能还没计入，直接据此否词会误判。", at: now()});
      }
      event(x, "已有初步方案");
    };
    // 浏览器测试需要先检查等待状态，避免首次加载页面慢于模拟回复。
    if ((window as any).__holdManagerReply) window.addEventListener("qa-manager-reply", respond, { once: true });
    else setTimeout(respond, 1400);
    return view(x);
  }
  if (parts[1] !== "missions") return {};
  if (parts.length === 2) {
    if (method === "post") {
      (window as any).__mission = body;
      return newMission(body.goal, { reasoning_effort: body.reasoning_effort, confirm_prompts: !!body.confirm_prompts, attachments: body.attachments || [],
        requested_by: body.from_session ? { kind: "console", name: "任务台" } : null }, !!body.auto_start);
    }
    return { items: S.missions.map(summary) };
  }
  const m = S.missions.find((x) => x.id === parts[2]);
  if (!m) return {};
  const touch = () => { m.updated_at = now(); return view(m); };
  if (parts.length === 3) {
    if (method === "delete") { S.missions = S.missions.filter((x) => x !== m); return { ok: true }; }
    return view(m);
  }
  const sub = parts[3];
  if (sub === "manager" && m.manager) {
    const g = m.manager, c = m.cards[0];
    const say = (role: string, text: string) => g.messages.push({role, text, at: now()});
    if (body.action === "enqueue") g.queue = body.text;
    if (body.action === "dequeue") g.queue = "";
    if (body.action === "say") {
      g.revision++;
      say("user", body.text);
      say("manager", "已排除最近 7 天。销售额为零的记录单列，保留实际花费。");
      g.proposal.scope = "仅复核美国站美元报表，排除最近 7 天。";
    }
    if (body.action === "confirm") {
      g.confirmed = g.revision;
      m.status = c.status = "running";
      m.live[c.id] = {step: "核对广告花费", text: "按站点汇总"};
      say("user", "确认执行第 " + g.revision + " 版");
    }
    if (body.action === "pause") m.status = "paused";
    if (body.action === "resume") {
      m.status = c.status = "done";
      const result = "广告花费 20 美元，销售额 100 美元，复算 ACOS 为 20%。";
      const row = {revision: g.revision, card: c.id, by: g.executor, reviewer:g.leader, instruction:c.goal, commands:[]};
      g.rounds.push({...row, attempt:1, passed:false, reason:"未区分归因窗口", fix:"排除尚未成熟的 7 天数据，重新复算"},
        {...row, attempt:2, passed:true, reason:"按原始报表复算一致", checks:g.proposal.checks, summary:result});
      g.proposal.goal = "修复 Bot 短编号解析函数 find_code 的上标数字转换异常，复核广告工作单、卡片定位和排序兼容性，保留原有编号的路由规则和回归测试。";
      m.title = g.proposal.goal.slice(0, 60);
      const proof = "已核对 server/app/services/bots/model.py 中的编号路由。最终提交为 aabbccddffeeaabbccddffeeaabbccddffeeaabb。";
      m.report = {text:result + "\n\n" + proof + "\n\n## 验收依据\n\n- 核对 `campaign_attribution_window_regression_check_us_202612` 的复算结果。", partial:false, at:now()};
      c.summary = result;
      say("decision", result);
    }
    event(m, body.action);
    return touch();
  }
  if (sub === "knowledge") return { ok: true, title: `Bot 工作单：${m.title}` };
  if (sub === "events") {
    const after = Number(q.get("after") || 0);
    const list = S.events[m.id] || [];
    return { events: list.filter((e) => e.seq > after), seq: list.length, live: m.live };
  }
  if (sub === "followup") {
    const c = card({ title: "补：" + String(body.text).slice(0, 12), goal: body.text });
    m.cards.push(c);
    m.followups.push({ text: body.text, at: now(), cards: [c.id] });
    if (m.status === "done") m.status = "draft";
    event(m, "追加了 1 张卡");
    return touch();
  }
  if (sub === "cards" && parts.length === 4) { m.cards.push(card({ title: body.title || "新任务", goal: body.goal || "" })); return touch(); }
  if (sub === "cards") {
    const c = m.cards.find((x: any) => x.id === parts[4]);
    if (!c) return {};
    const act = parts[5];
    if (!act) {
      if (method === "delete") { m.cards = m.cards.filter((x: any) => x !== c); return touch(); }
      Object.assign(c, body);
      return touch();
    }
    if (act === "prompt") { c.needs = null; c.status = "ready"; c.prompt_ok = true; event(m, body.text ? "你改了要发的话，派出去了" : "你看过，照原样派出去了", c.id); return touch(); }
    if (act === "stop-waiting") { c.needs = { ...c.needs, no_wait: true, resume_at: null }; event(m, "你说别等额度了", c.id); return touch(); }
    if (act === "ci-fix") { c.needs = null; c.status = "ready"; c.git.ci = { ...c.git.ci, state: "fixing" }; event(m, "照失败日志修", c.id); return touch(); }
    if (act === "ci-stop") { c.needs = null; c.status = "done"; c.git.ci = { ...c.git.ci, state: "off" }; return touch(); }
    if (act === "approve") { c.write_ok = true; c.status = "ready"; c.needs = null; event(m, "你批准了写文件", c.id); return touch(); }
    if (act === "reply") {
      if (body.text && body.action !== "answer") c.notes.push({ text: body.text, at: now() });
      const asked = c.needs?.text || "";
      c.needs = null;
      if (body.action === "skip") c.status = "skipped";
      else if (body.action === "answer") { c.qa = [...(c.qa || []), { q: asked, a: body.text }]; c.status = "ready"; }
      else if (body.action === "pick") { c.race_winner = body.bot; c.status = "done"; }
      else if (body.action === "pass") { c.status = "done"; c.reviews.push({ pass: true, reason: "你判定通过", fix: "", by: "you", at: now(), checks: [] }); }
      else { c.status = "ready"; if (body.action === "reassign") c.assignee = body.bot; }
      event(m, `你选了：${body.action}`, c.id);
      return touch();
    }
    if (act === "steer") {
      // 开头 @ 另一个 Bot = 转给它（后端 service.steer → execution.hand_off）
      const all = [...ROSTER, ...personaRows()].filter((b) => b.kind === "agent");
      const to = all.find((b) => String(body.text).startsWith("@" + b.label.replace(/\s/g, "")) && b.id !== c.assignee);
      if (to) {
        c.notes.push({ text: body.text, at: now() });
        c.assignee = to.id;
        event(m, `你把「${c.title}」转给了 ${to.label}`, c.id);
        return { how: "handed", mission: touch() };
      }
      const how = m.live_caps?.[c.assignee]?.inject ? "injected" : "restarted";
      c.notes.push({ text: body.text, at: now() });
      event(m, how === "injected" ? "插话已送进去" : "停下来带着你的话重做", c.id);
      return { how, mission: touch() };
    }
    if (act === "permission") {
      const lv = m.live[c.id];
      if (lv?.asks) lv.asks = lv.asks.filter((a: any) => a.id !== body.id);
      event(m, `你对一步操作选了：${body.decision}`, c.id);
      touch();
      return { ok: true };
    }
    if (act === "split") {
      const kids = ["拆出来的一", "拆出来的二"].map((t) => card({ title: t, parent: c.id, depth: (c.depth || 0) + 1, assignee: c.assignee }));
      m.cards.push(...kids);
      c.integrator = true;
      c.deps = [...c.deps, ...kids.map((k: any) => k.id)];
      c.status = "ready";
      c.needs = null;
      return { n: kids.length, mission: touch() };
    }
    if (act === "diff") return { git: c.git, diff: DIFF, review_version: 2 };
    if (act === "merge") { c.git.merged = "f00dbabe12"; event(m, "合并进工作区", c.id); return touch(); }
    if (act === "pr") { c.git.pr = "https://github.com/example/demo-repo/pull/7"; return { url: c.git.pr, mission: touch() }; }
    if (act === "comments") {
      (window as any).__reviewBody = body;
      if ((window as any).__reviewConflict || body.expected_commit && body.expected_commit !== c.git?.commit)
        throw new Error("代码版本已更新，请重新核对批注对应的行");
      c.status = "ready";
      c.notes.push({ text: body.comments.map((x: any) => `${x.file}:${x.line} ${x.text}`).join("\n"), at: now() });
      event(m, `你写了 ${body.comments.length} 条意见，发回去改`, c.id);
      return touch();
    }
    if (act === "files") return { files: c.outputs };
    if (act === "preview") {
      const rel = q.get("rel") || "";
      return rel.endsWith(".xlsx") ? { kind: "sheet", size: 9120, ...SHEET } : { kind: "json", size: 100, text: '{"items": 20}', truncated: false };
    }
    return {};
  }
  // /{action}
  if (sub === "start") m.status = "running";
  else if (sub === "pause") m.status = "paused";
  else if (sub === "cancel") m.status = "cancelled";
  else if (sub === "continue") { m.budget.max_runs += 6; m.status = "running"; }
  else if (sub === "report") m.report = { text: REPORT, at: now(), partial: true, by: "ivyea" };
  else if (sub === "replan") m.status = "draft";
  event(m, `你点了：${sub}`);
  return touch();
}

/** e2e 之间重置 */
(window as any).__resetBots = reset;
