/**
 * Bot 借鉴清单那一批（ADR-0084）的有状态假后端：记忆 / 对话、巡视、任务来源、群聊讨论、互转。
 * 字段照抄 server/app/services/bots（patrol.view / sources.public / discuss），e2e 之间随 __resetBots 一起重置。
 */
import { employeeHome } from "./mockDigital";

const now = () => Date.now() / 1000;

const MEMORY: Record<string, any[]> = {};
const S: any = {};

export function resetExtras() {
  for (const k of Object.keys(MEMORY)) delete MEMORY[k];
  MEMORY.ivyea = [
    { id: "k1", text: "主做美国站，报价一律用美元", at: now() - 86400 * 3, source: { kind: "manual" } },
    { id: "k2", text: "目标毛利率 30%，低于 25% 的品不考虑", at: now() - 86400, source: { kind: "card", mission: "m0000000002" } },
    { id: "k3", text: "周报要先写结论再列数据", at: now() - 3600, source: { kind: "home" } },
  ];
  S.patrol = {
    settings: { enabled: false, cron: "0 10 * * 1-5", bot: "", focus: "", sensors: ["lingxing_ad_report", "store_health"] },
    sensors: [
      { tool: "lingxing_ad_report", title: "广告报表", allowed: true },
      { tool: "store_health", title: "店铺健康", allowed: true },
      { tool: "inventory_alerts", title: "库存预警", allowed: true },
      { tool: "market_watch", title: "市场监控", allowed: false },
    ],
    next_at: null, task_id: "task-patrol01", running: null,
    runs: [{
      id: "r1", at: now() - 3600 * 3, bot: "ivyea", error: "",
      summary: "广告整体平稳；有两个组花费上涨但没出单，一个 SKU 库存只够 9 天。",
      sensors: [{ tool: "lingxing_ad_report", title: "广告报表", ok: true, note: "" }, { tool: "store_health", title: "店铺健康", ok: false, note: "领星凭证失效" }],
      suggestions: [
        { id: "s1", title: "露营椅-自动组 3 天花了 $86 没出单", why: "点击 64、转化 0，最近 7 天 ACOS 从 31% 涨到 58%", goal: "排查露营椅自动组最近 7 天的搜索词，找出浪费的词并给出否词清单",
          priority: "high", status: "new", mission: "" },
        { id: "s2", title: "SKU CH-02 库存只够 9 天", why: "日均 23 单，可售 210，在途 0", goal: "核算 CH-02 补货量和最晚发货日", priority: "mid", status: "new", mission: "" },
        { id: "s3", title: "竞品 B0CHAIR002 降价 12%", why: "从 $54.99 降到 $48.39", goal: "", priority: "low", status: "dismissed", mission: "" },
      ],
    }],
  };
  S.sources = [{
    id: "src1", kind: "github", kind_label: "GitHub issue", name: "demo-repo 的 bot 单", cfg: { repo: "example/demo-repo", label: "bot", done_label: "bot-done" },
    cron: "*/30 * * * *", auto_start: false, enabled: true, workspace: "/root/demo-repo", created_at: now() - 86400 * 2, last_poll: now() - 900,
    last_error: "", taken: 2, next_at: now() + 900, task_id: "task-src1",
    recent: [
      { ref: "42", mission: "m0000000004", title: "价格带函数修复", at: now() - 3600, state: "working" },
      { ref: "37", mission: "m0000000002", title: "机械键盘进场评估", at: now() - 86400, state: "writeback_failed", error: "gh: 没有写权限" },
    ],
  }];
  S.kinds = [
    { kind: "github", label: "GitHub issue", fields: [
      { key: "repo", label: "仓库", default: "", required: true, hint: "owner/name" },
      { key: "label", label: "带这个标签的 issue 才接", default: "bot", required: false, hint: "" },
      { key: "done_label", label: "做完换成这个标签", default: "bot-done", required: false, hint: "" }] },
    { kind: "bitable", label: "飞书多维表格", fields: [
      { key: "url", label: "多维表格链接", default: "", required: true, hint: "浏览器地址栏里那个（带 table= 的）" },
      { key: "shop_field", label: "店铺列", default: "店铺", required: false, hint: "" },
      { key: "asin_field", label: "ASIN 列", default: "ASIN", required: false, hint: "" },
      { key: "owner_field", label: "负责人列", default: "负责人", required: false, hint: "" },
      { key: "title_field", label: "标题列", default: "标题", required: false, hint: "" },
      { key: "status_field", label: "状态列", default: "状态", required: false, hint: "" },
      { key: "todo_value", label: "状态是这个才接", default: "待办", required: false, hint: "" }] },
  ];
  S.discussions = [{
    id: "d1", topic: "月销 800、毛利 28% 的露营椅，现在进美国站值不值得？预算 3 万", bots: ["ivyea", "claude", "p-reviewer01"], rounds: 1, host: "ivyea",
    status: "done", error: "", mission: "", created_at: now() - 7200, calls: 4, done_calls: 4,
    entries: [
      { round: 1, bot: "ivyea", text: "值得试：头部 5 家占 41%，不算垄断；28% 毛利扣掉广告还剩 12% 左右。", error: "", at: now() - 7100 },
      { round: 1, bot: "claude", text: "风险在季节性：露营椅 11 月到次年 2 月销量掉一半，3 万备货要算好周转。", error: "", at: now() - 7050 },
      { round: 1, bot: "p-reviewer01", text: "两位都没给出处：月销 800 是哪个 ASIN、哪个月的？先核数据再下结论。", error: "", at: now() - 7000 },
    ],
    summary: { conclusion: "可以小批量试：先核实月销来源，按淡季周转算首批量，控制在 1.5 万以内。", disagreements: ["季节性影响有多大，没有数据支撑"],
      goal: "核实露营椅类目月销数据来源，按淡旺季算首批备货量和预计周转天数" },
  }];
}
resetExtras();

export const memoryCount = (bot: string) => (MEMORY[bot] || []).length;

const pick = (o: any, ks: string[]) => Object.fromEntries(ks.map((k) => [k, o[k]]));
const discRow = (d: any) => pick(d, ["id", "topic", "status", "bots", "rounds", "created_at", "mission", "error"]);

/** 新建工作单交给 mockBots（它有工作单状态）；这里只给回调 */
export function botsExtrasMock(path: string, method: string, body: any, newMission: (goal: string, extra?: any) => any): unknown {
  const parts = path.split("/").filter(Boolean); // bots, ...
  // ── 记忆 / 对话 ──
  if (parts[1] === "roster" && parts[3] === "memory") {
    const bot = parts[2];
    const list = (MEMORY[bot] ||= []);
    if (parts[4] === "tidy") return { items: list, max: 40, removed: 0 };
    if (parts[4] && method === "delete") { MEMORY[bot] = list.filter((x) => x.id !== parts[4]); return { items: MEMORY[bot], max: 40 }; }
    if (method === "delete") { MEMORY[bot] = []; return { items: [], max: 40 }; }
    if (method === "post") list.push({ id: "k" + Date.now(), text: body.text, at: now(), source: { kind: "manual" } });
    return { bot, items: list, max: 40 };
  }
  if (parts[1] === "roster" && parts[3] === "home") return employeeHome(parts[2]) ??
    { session_id: "ext-ivyea-a1b2c3d4", bot: parts[2], label: parts[2], engine: parts[2], new: false };
  // ── 巡视 ──
  if (parts[1] === "patrol") {
    const P = S.patrol;
    if (parts[2] === "suggestions") {
      const s = P.runs.flatMap((r: any) => r.suggestions).find((x: any) => x.id === parts[3]);
      if (parts[4] === "dismiss") { s.status = "dismissed"; return P; }
      const m = newMission(s.goal, { requested_by: { kind: "patrol", name: "巡视" } });
      Object.assign(s, { status: "done", mission: m.id });
      return m;
    }
    if (parts[2] === "run") {
      P.running = { run_id: "r2", progress: "正在看：广告报表", started: now() };
      setTimeout(() => { P.running = null; }, 2500);
      return P;
    }
    if (method === "put") {
      Object.assign(P.settings, body);
      P.next_at = P.settings.enabled ? now() + 3600 * 15 : null;
    }
    return P;
  }
  // ── 任务来源 ──
  if (parts[1] === "sources") {
    if (parts[2] === "preview" && body.cfg?.rule === "promo") return {count:0,note:"命中 0 项",examples:[]};
    if (parts[2] === "preview") return {
      count: 1, note:"命中 1 项，预览不会建单",
      examples:[{title:"旅行水杯 · 美国站",detail:"可售 32 件，在途 10 件，预计覆盖 14 天"}],
    };
    const src = S.sources.find((x: any) => x.id === parts[2]);
    if (parts.length === 2 && method === "post") {
      const n = { id: "src" + Date.now(), kind: body.kind, kind_label: S.kinds.find((k: any) => k.kind === body.kind)?.label, name: body.name || "新来源",
        cfg: body.kind === "bitable" ? { ...body.cfg, table_id: "tblDemo01" } : body.cfg, cron: body.cron, auto_start: !!body.auto_start, enabled: true,
        workspace: "", created_at: now(), last_poll: null, last_error: "", taken: 0, recent: [], next_at: now() + 1800, task_id: "task-new" };
      S.sources.push(n);
      return n;
    }
    if (parts.length === 2) return { items: S.sources, kinds: S.kinds, rules: [
      {"key":"inventory","label":"库存与断货","title":"生成补货分析","threshold":"覆盖天数低于","default":21,"unit":"天","description":"结合可售和在途估算库存覆盖天数，排除长期无库存、无动销的 SKU。"},
      {"key":"ads","label":"广告无转化","title":"排查广告浪费","threshold":"近 7 天花费至少","default":30,"unit":"店铺币种","description":"按广告活动检查花费达到门槛、归因订单为零的投放。"},
      {"key":"profit","label":"ASIN 亏损","title":"分析亏损原因","threshold":"毛利低于","default":0,"unit":"店铺币种","description":"按店铺、币种和 ASIN 汇总结算期毛利，检查低于门槛的商品。"},
      {"key":"promo","label":"促销即将结束","title":"准备促销复盘","threshold":"距结束不超过","default":3,"unit":"天","description":"只看有明确结束日期的活动。订单中的编码不参与临期判断。"},
      {"key":"listing","label":"Listing 待补齐","title":"补齐 Listing 素材与文案","threshold":"","default":0,"unit":"","description":"检查工作台项目的标题、五点和商品图，跳过正在处理的项目。"}
    ] };
    if (!src) return {};
    if (parts[3] === "poll") { src.last_poll = now(); return { source: src, made: [], error: "" }; }
    if (parts[3] === "writeback") { const r = src.recent.find((x: any) => x.ref === parts[4]); if (r) { r.state = "done"; delete r.error; } return src; }
    if (method === "delete") { S.sources = S.sources.filter((x: any) => x !== src); return { ok: true }; }
    Object.assign(src, body);
    return src;
  }
  // ── 群聊讨论 ──
  if (parts[1] === "discussions") {
    const d = S.discussions.find((x: any) => x.id === parts[2]);
    if (parts.length === 2 && method === "post") {
      const n = { id: "d" + Date.now(), topic: body.topic, bots: body.bots, rounds: body.rounds, host: body.host || body.bots[0], status: "running",
        error: "", mission: "", created_at: now(), calls: body.bots.length * body.rounds + 1, done_calls: 1,
        entries: [{ round: 1, bot: body.bots[0], text: "我先说：要看毛利和竞争度两头。", error: "", at: now() }], summary: null };
      S.discussions.unshift(n);
      setTimeout(() => { n.status = "done"; n.done_calls = n.calls; n.summary = { conclusion: "先小批量试。", disagreements: [], goal: "按讨论结论做一份试销计划" }; }, 3000);
      return n;
    }
    if (parts.length === 2) return { items: S.discussions.map(discRow), max_bots: 5, max_rounds: 3 };
    if (!d) return {};
    if (parts[3] === "cancel") { d.status = "cancelled"; return d; }
    if (parts[3] === "mission") {
      const m = newMission(body.goal || d.summary.goal, { attachments: [{ kind: "doc", name: "讨论纪要.md", text: "…" }] });
      d.mission = m.id;
      return m;
    }
    if (method === "delete") { S.discussions = S.discussions.filter((x: any) => x !== d); return { ok: true }; }
    return d;
  }
  // ── 互转 ──
  if (parts[1] === "personas" && parts[2] === "distill") {
    return { draft: { name: "选品参谋", role: "按毛利和竞争度筛品", brief: "先核数据来源再下结论；毛利低于 25% 的直接排除", memory: ["主做美国站", "预算 3 万以内"] }, by: "ivyea" };
  }
  return undefined;
}

(window as any).__botsExtras = S;
