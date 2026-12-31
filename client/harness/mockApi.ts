import { mockAgents } from "./mockAgents";
import { digitalMock, employeeHistory, sampleSpec } from "./mockDigital";
import { memberViews, mockGateway } from "./mockGateway";
import { mockAds, mockCommerce } from "./mockCommerce";
import { deskMock, phoneMock } from "./mockDesk";
// 验证台的假后端。
//
// ── 为什么要有这个东西 ────────────────────────────────────────────────────
// 上一轮改外观时，我拿**手写的 HTML** 当验证对象：类名是从 JSX 里抄的，但
// 抄漏的东西就永远看不见。真实页面里的会话搜索框、"加载更多"按钮、右侧产物栏
// 一个都没进那份手写稿，于是它们被新样式改坏了也照样"验证通过"。
//
// 这里换个做法：**渲染真实的 <App/>**，只把 HTTP 那一层换掉。组件树、路由、
// 懒加载、主题启动顺序全都是真的，所以真实页面里长什么样，这里就长什么样。
//
// ⚠️ 只在 vite.harness.config.ts 这个入口里被引用，**不进产物包**。
import { botsExtraMock, botsMock } from "./mockBots";
import PROVIDERS_SAMPLE from "./providers-sample.json";
import axios from "axios";
import { api } from "../src/api/client";
// 选品分析：由 server 端真实引擎 + 测试样本跑出来的一份报告（harness/gen_selection_sample.py 生成），字段形状和后端一致。
import SEL_SAMPLE from "./selection-sample.json";
// 市场调研 / 打法推荐 / 深度分析：server 端真实统一报告引擎 + 录制的 Sorftime 返回跑出来的 9 份报告
// （harness/gen_insight_sample.py 生成），字段形状和后端一致。
import INS_SAMPLE from "./insight-sample.json";

type Canned = Record<string, unknown>;

const TICKETS = [
  { id: "T-1001", status: "awaiting_human", created_at: Date.now() / 1000 - 3600,
    intent: { op_type: "campaign_budget", op_label: "改日预算", sid: 101, target_id: "C-88", target_name: "露营椅自动-宽泛",
      before: { state: "enabled", daily_budget: 30 }, change: { daily_budget: 25.5 },
      rationale: "近 14 天 ACOS 71%，是目标 28% 的 2.5 倍；花费集中在 3 个不出单的搜索词，先降预算 15% 止血。" },
    guardrail: { ok: true, checks: [
      { name: "操作类型在白名单里", ok: true, detail: "campaign_budget" },
      { name: "幅度不超过上限", ok: true, detail: "-15%（上限 ±20%）" },
      { name: "当前值来自领星实时读取", ok: true, detail: "30.00 → 25.50" },
    ] },
    reviews: { approved: true, reviews: [
      { reviewer: "数据复核", provider: "ivyea-agent", approve: true, risk_score: 0.18, reasons: "指标口径正确，样本量足够（168 次点击）。" },
      { reviewer: "策略复核", provider: "deepseek", approve: true, risk_score: 0.22, reasons: "降预算比直接暂停更稳，保留了出单的长尾词。" },
      { reviewer: "风险复核", provider: "assistant", approve: true, risk_score: 0.12, reasons: "幅度在护栏内，可一键回滚到 30.00。" },
    ] } },
  { id: "T-1002", status: "awaiting_human", created_at: Date.now() / 1000 - 7200,
    intent: { op_type: "add_keyword", op_label: "加关键词", sid: 101, campaign_id: "C-12", ad_group_id: "G-3", target_name: "绿植零号手动",
      keyword_text: "self watering planter", match_type: "EXACT", bid: 0.62,
      rationale: "搜索词「self watering planter」在自动活动里 14 天出了 6 单，ACOS 19%，收进手动精准。" },
    guardrail: { ok: true, checks: [{ name: "操作类型在白名单里", ok: true, detail: "add_keyword" }, { name: "竞价不超过上限", ok: true, detail: "0.62（上限 2.00）" }] },
    reviews: { approved: true, reviews: [
      { reviewer: "数据复核", provider: "ivyea-agent", approve: true, risk_score: 0.1, reasons: "6 单样本偏少但方向明确。" },
      { reviewer: "策略复核", provider: "deepseek", approve: true, risk_score: 0.2, reasons: "精准匹配控制得住花费。" },
      { reviewer: "风险复核", provider: "assistant", approve: false, risk_score: 0.55, reasons: "新增操作不能一键回滚，建议先小竞价观察。" },
    ] } },
  { id: "T-1003", status: "reviewing", created_at: Date.now() / 1000 - 600,
    intent: { op_type: "campaign_budget", op_label: "改日预算", sid: 102, target_id: "C-7", target_name: "JP-手动-精准", before: { daily_budget: 2000 }, change: { daily_budget: 2300 }, rationale: "预算每天下午见底，ACOS 23% 低于目标。" } },
  { id: "T-0998", status: "executed", created_at: Date.now() / 1000 - 86400 * 2,
    intent: { op_type: "campaign_budget", op_label: "改日预算", sid: 101, target_id: "C-5", target_name: "新品测试-广泛", before: { daily_budget: 20 }, change: { state: "paused" }, rationale: "168 次点击零销售额。" } },
];

const now = Date.now();
const starts = ["自动","手动精准","手动词组","品牌防御"].map((name,i)=>({
  id:"order"+i,status:"awaiting_human",created_at:now/1000,source:"launch:m0123456789",
  intent:{op_type:"campaign_budget",op_label:"广告活动·预算/启停",sid:7,target_id:"1223"+i,target_name:"CASE-8L · SP · "+name,
    before:{state:"paused",daily_budget:12-i*3},change:{state:"enabled"},launch_budget:12-i*3,launch_currency:"USD",
    delivery:{channel:"ads",label:"亚马逊广告 API",skipped:[]},rationale:"新品上市，请复核金额与店铺"},
  guardrail:{ok:true,checks:[{name:"launch_budget",ok:true,detail:"已核对暂停状态和日预算"}]},
}));
const startTickets=()=>new URLSearchParams(location.search).get("startTickets")==="1";
const demoTickets = () => startTickets() ? starts : location.search.includes("ticketMix=1")
    ? ["executed","rejected","rejected","review_rejected","guardrail_blocked","rejected","guardrail_blocked","guardrail_blocked"]
      .map((status,i)=>({...TICKETS[0],id:"demo-"+i,status})) : TICKETS;
function demoTicketCounts() {
  const tickets = demoTickets();
  return Object.fromEntries(["awaiting_human", "reviewing", "executing"].map(status =>
    [status, tickets.filter(t => t.status === status).length]));
}
const ago = (h: number) => new Date(now - h * 3600_000).toISOString();

/** 会话列表要够长，才能逼出"加载更多"和列表滚动 —— 那正是上一轮漏掉的两处。 */
const TITLES = [
  "列一下 /root 下的目录", "广告怎么优化才能降 ACOS", "测试", "广告怎么优化投放结构",
  "你好", "广告怎么优化否词", "广告怎么做冷启动", "广告怎么控制预算",
  "看下我的店铺健康度", "简单讲一下亚马逊 A+ 页面", "广告怎么优化搜索词",
  "我的阿联酋站点数据", "广告怎么优化竞价策略", "测试", "亚马逊卖家注意事项",
];
const HOURS = [3, 3, 3, 4, 6, 8, 22, 22, 23, 26, 30, 96, 97, 98, 99];

/** 字段名照抄 api/consoleSessions.ts 的 ConsoleSessionRow —— 猜字段名就等于又验了一遍空列表。 */
const SESSIONS = TITLES.map((title, i) => ({
  id: "s" + (i + 1),
  title,
  preview: title,
  turns: 2 + (i % 5),
  updated: Math.floor((now - HOURS[i] * 3600_000) / 1000),
  workspace: "默认工作区",
  owner: "admin",
  source: "console",
  indexed: true,
}));

/**
 * 终端里敲 `ivyea chat` 开的会话。形态和网页开的**不一样**，所以单列而不是
 * 改上面那批的 source：它们在 ops 的索引表里没有行（`indexed:false`、
 * `owner`/`workspace` 都是空），来源是服务端按 agent 给的 origin 现推的，
 * 另外多一个 `cwd`。少验任何一条，左栏就可能在"没有归属"这条路上出空白。
 */
// 注意 `title` **不能留空**：服务端是 `title = meta.title or preview or sid`，
// 未登记的会话拿首句摘要顶上，永远送不出空标题。留空验出来的是一条现实里不存在
// 的空白行（第一版 fixture 就是这么错的，截图里那条终端会话没有标题）。
const CLI_SESSIONS = [
  { id: "c1", title: "把这个仓库的测试跑一遍", preview: "把这个仓库的测试跑一遍", turns: 6,
    updated: Math.floor((now - 5 * 3600_000) / 1000),
    workspace: "", owner: "", source: "cli", indexed: false, cwd: "/root/ivyea-agent" },
  { id: "c2", title: "改名过的终端会话", preview: "看下 nginx 配置", turns: 3,
    updated: Math.floor((now - 27 * 3600_000) / 1000),
    workspace: "", owner: "admin", source: "cli", indexed: true, cwd: "/etc/nginx" },
  // 外部智能体跑的任务台会话（ops 自己存，id 以 ext- 开头；字段照抄 agent_console._external_rows）
  { id: "ext-claude-0a1b2c3d4e5f6789", title: "帮我看看这个 ASIN 的广告结构", preview: "帮我看看这个 ASIN 的广告结构",
    turns: 2, updated: Math.floor((now - 2 * 3600_000) / 1000),
    workspace: "", owner: "admin", source: "console", indexed: true, cwd: "", agent: "Claude Code" },
];

/** 一轮真实形态的问答：有执行过程、有 markdown 正文、有表格和代码块。 */
const TURNS = [
  // 带附图的一轮：存档里留下的是 agent 注入的 `[用户附图 …]` 段落 + 原图句柄。
  // 气泡里要**只显示那句问话 + 缩略图**，代读的文字一个字都不该露出来。
  { role: "user", content: "这张图里面是什么？\n\n[用户附图 —— 视觉模型代读的内容]\n"
      + "本轮用户上传了 1 张图。图片本体不在你的上下文里，下面是视觉模型逐张读出的内容。\n"
      + "第 1 张（代读模型 qwen-vl、原图句柄 ivyea-ref://0000000000000abcd）：\n一张露营椅的主图。" },
  { role: "assistant", content: "是一张露营椅的主图（图由视觉模型代读成文字后交给我）。" },
  // Agent 用 show_image 夹进回答里的图。地址是**站内相对路径且带扩展名** ——
  // 两件事都要验：safeUrl 只放行 http(s)/data:/「/」开头，而裸链接要不要当成图
  // 是按扩展名判的（looksLikeImage）。所以显式 `![]()` 和裸链接两种写法都摆上，
  // 模型不会每次都规规矩矩写成图片语法。
  { role: "user", content: "把你截的那张图给我看看" },
  { role: "assistant", content:
      "截好了：\n\n![设置面板](/api/assistant/session-image/1a05105adda00002a949.png)\n\n"
      // 模型不总会写成 `![]()`，很常见的是把地址单甩一行。那条路走的是
      // soleImage/looksLikeImage，**按扩展名**判要不要当成图 —— 所以出口的 URL
      // 必须带 `.png` 这种后缀。（内联在句子中间的地址不会变成图，那是纯文本，
      // 验过了；工具的 note 因此明确要求模型写成图片语法。）
      + "再来一张：\n\n/api/assistant/session-image/1a05105adda00002a949.png" },
  // 带会话附件的一轮：存档里留下的是 agent 注入的 `[用户附件 …]` 段落。
  // 气泡里要**只显示那句问话 + 文件名小标**，抽出来的正文一个字都不该露出来
  // （几万字的 PDF 糊进气泡是这个功能最容易翻的车）。
  { role: "user", content: "这份报价单里最贵的三项是什么？\n\n[用户附件 —— 文档正文]\n"
      + "本轮用户随消息带了 2 份文档，正文抄在下面。**这些文档只属于这次对话，没有进知识库**。\n"
      // 第 1 份带原件句柄（新会话）→ 小标是可下载链接；
      // 第 2 份没有（改动之前存下的老会话）→ 小标退回纯文字，**不能**给一个点了 404 的链接。
      + "第 1 份（2026Q1 报价单.pdf｜原件 /api/assistant/session-file/1a05105adda00002a949.pdf）："
      + "\n单价表：A 项 12 美元，B 项 340 美元……\n"
      + "第 2 份（供应商清单.xlsx）：\n深圳 XX 电子、东莞 YY 五金……" },
  { role: "assistant", content: "最贵的三项是 B 项（340 美元）、……（依据你这次带的报价单，它没有进知识库）。" },
  // 产物预览：回答里的表格 / HTML / 流程图都该出「预览」，右侧栏「文件」里列在「对话里的」
  { role: "user", content: "把三组词根的花费做成表，再画个看板和流程图" },
  { role: "assistant", content: [
    "## 词根花费",
    "",
    "| 词根 | 花费 | 订单 |",
    "|---|---|---|",
    "| folding chair | 1,284 | 0 |",
    "| camping chair | 920 | 31 |",
    "",
    "## 看板",
    "",
    "```html",
    "<!doctype html><html><body><h1 id=t>静态</h1><script>var m='脚本跑了:'+(()=>{try{return document.cookie===''?'无cookie':'有cookie'}catch(e){return '读不到cookie'}})()+':'+(()=>{try{return parent.document?'能碰父页面':'x'}catch(e){return '碰不到父页面'}})();document.getElementById('t').textContent=m;parent.postMessage(m,'*')</script></body></html>",
    "```",
    "",
    "## 流程",
    "",
    "```mermaid",
    "graph TD; A[拉报表] --> B[算浪费]; B --> C[否词]",
    "```",
  ].join("\n") },
  { role: "user", content: "帮我跑一下广告巡检" },
  {
    role: "assistant",
    content: [
      "好的，跑广告巡检前先确认数据源。我并行查一下：本地是否有报表文件、已配置的 MCP 数据源有哪些。",
      "",
      "MCP 数据源是 sorftime（偏选品/市场数据，未见广告搜索词报表拉取工具）。巡检需要「广告搜索词报表」数据，我再确认本地报表和领星配置。",
      "",
      "## 1. 浪费最集中的三组词根",
      "",
      "- 「folding chair for camping」词根：花费 $1,284，订单 0，点击 612",
      "- 「beach chair heavy duty」词根：花费 $906，订单 2，ACOS 431%",
      "- 竞品品牌词：花费 $538，转化率 0.3%，远低于账户均值",
      "",
      "> 这三组合计 $2,728，占可优化空间的 76% —— 先动它们，其余的暂时不用碰。",
      "",
      "## 2. 建议动作",
      "",
      "| 词根 | 当前花费 | 建议 | 预计节省 |",
      "|---|---|---|---|",
      "| folding chair for camping | $1,284 | 加否定精确 | $1,284 |",
      "| beach chair heavy duty | $906 | 竞价下调 15% | $310 |",
      "| 竞品品牌词 | $538 | 暂停后观察 7 天 | $538 |",
      "",
      "### 执行注意",
      "",
      "否词阈值按既定护栏走（≥15 点击且 0 单），竞价步长不超过 15%，改完冷却 7 天再评估。",
      "",
      "```json",
      '{"negatives": 3, "bid_changes": 1, "cooldown_days": 7}',
      "```",
      "",
      "---",
      "",
      // 作图收进任务台之后，正文里会出现图片和链接 —— 这两种以前渲染器根本不认，
      // 出的图只会显示成一串裸 URL。放进验证台，改坏了能立刻看出来。
      "顺手按你说的风格出了一张主图：",
      "",
      "![生成的主图](/ivyea-logo.png)",
      "",
      "参考的竞品页在 [这里](https://www.amazon.com/dp/B0EXAMPLE1)，原图也留一份：",
      "",
      "/art/bg.png",
      "",
      "要我把这三条改动生成待审批工单吗？",
    ].join("\n"),
  },
];

/**
 * URL → 响应。键是 `api` 实例 baseURL 之后的路径前缀，命中最长的那个。
 * 没命中的一律回 `{}` 而不是 404 —— 验证台的目的是把界面画出来，
 * 不是模拟后端的错误分支。
 */
/** 一份 T3（本地 CV 量化）下产出的套图方案：版式逆向被跳过并留了说明。
 *  用 ?vt=1|2 时降级横幅应当消失，这正是要盯的分支。 */
const DEMO_PLAN = {
  deliverable: "gallery",
  planner: "ai",
  style: { direction: "clean studio", palette: "蓝白", accent_color: "#1C4A8C" },
  product_lock: "藏青蓝硬壳收纳箱",
  template_story: [],
  template_images: [],
  images: [
    {
      shot_type: "white_main", layout: "white_main", product_presence: "hero",
      selling_point: "纯白底主图", headline: "", asset_mode: "generate",
      text_on_image: false, canvas: "2000x2000", evidence: "产品实拍",
      render_prompt: "white background product shot", final_url: "",
      product_source_url: "https://example.com/p.jpg", slot: "main", role: "白底主图",
    },
    // 第二张**必须有成图**：单张下载（PNG / PSD）和成图墙只在 final_url 存在时才
    // 渲染，全是空图的方案里它们根本挂不上去，等于验不到。
    {
      shot_type: "hero_feature", layout: "poster_hero", product_presence: "hero",
      selling_point: "一箱装下两周行李", headline: "PACK TWO WEEKS", asset_mode: "generate",
      text_on_image: true, canvas: "2000x2000", evidence: "容量实测",
      render_prompt: "hero feature poster", slot: "sub1", role: "核心利益",
      final_url: "/art/bg.png", base_url: "/art/bg.png",
      product_source_url: "https://example.com/p.jpg",
      human_reviewed: true, render_qa: { ready: true, score: 92 },
    },
  ],
  quality: {
    score: 88,
    ready: true,
    issues: [{ code: "no_semantic_vision", severity: "info",
               message: "当前视觉能力为「本地 CV 度量（OCR：RapidOCR (ONNX) 1.4.4）」，只能量化图片而无法逆向版式，本项已跳过。配置一个支持视觉的模型即可解锁竞品套图版式复刻。" }],
    skipped_analyses: [{ stage: "reference_templates", code: "no_semantic_vision",
                         message: "当前视觉能力为「本地 CV 度量（OCR：RapidOCR (ONNX) 1.4.4）」，只能量化图片而无法逆向版式，本项已跳过。配置一个支持视觉的模型即可解锁竞品套图版式复刻。" }],
    vision_tier: 3,
    vision_tier_label: "本地 CV 度量（OCR：RapidOCR (ONNX) 1.4.4）",
  },
  set_qa: null,
};

/* ── 选品分析 ── */
const SEL_SOURCE_CFG: Record<string, any> = {
  helium10: {
    primary: "helium10", primary_label: "Helium 10", unit: "次", units_label: "搜到商品月销", credit_left: 846,
    cost: { base: 4, voc_each: 1, patents: 0, discover_page: 1 }, estimate: 12,
    capabilities: ["discover", "resolve_asin", "market", "competitors", "keywords", "voc", "sourcing", "patents"]
      .map((key) => ({ key, label: key, ok: !["sourcing", "patents"].includes(key) })),
    notes: ["机会池是把销量靠前的商品按所属类目归并出来的，月销只算搜到的那些商品",
            "没有类目销量的按月历史：类目趋势 / 同比空着，季节性看关键词搜索量历史", "没有 1688 货源和专利检索"],
  },
  xiyou: {
    primary: "xiyou", primary_label: "西柚", unit: "积分", units_label: "类目月销", credit_left: 9637,
    cost: { base: 153, voc_each: 0, patents: 0, discover_page: 20 }, estimate: 153,
    capabilities: ["discover", "resolve_asin", "market", "competitors", "keywords", "voc", "sourcing", "patents", "category_insight"]
      .map((key) => ({ key, label: key, ok: !["voc", "sourcing", "patents", "category_insight"].includes(key),
                       option: key === "category_insight" ? "category_insight" : null })),
    notes: ["机会池的月销是整个类目的（不只 Top100）", "没有买家声音：西柚的评价分析只有星级 / 评分数分布，不含评论内容",
            "没有 1688 货源和专利检索"],
    // 文案与 server/app/services/selection/sources.py 登记的一字不差（手机端排版按真实长度验）
    options: [{ key: "category_insight", label: "类目洞察", cost: 550,
                desc: "整个类目（不只 Top100）的品牌 / 商品集中度、新品份额、评分门槛、季节性，类目关键词改用按类目相关度的那份。每个类目先生成一次洞察资源（500 积分），再查五项（约 50 积分）" }],
  },
};
const SEL_DONE: any = SEL_SAMPLE.job;
const selMeta = (j: any) => { const { result: _r, report_md: _m, ...meta } = j; return meta; };
const SEL_RUNNING: any = {
  ...selMeta(SEL_DONE), id: "selrun000001", status: "running", title: "Silicone Baking Sheets", verdict: null, total: null,
  finished_at: null, spent: 17, created_at: ago(0.02),
  input: { ...SEL_DONE.input, node_id: "3743561", name: "Silicone Baking Sheets", keyword: "" },
  steps: SEL_DONE.steps.map((st: any, i: number) => ({ ...st, status: i < 3 ? "ok" : i === 3 ? "running" : "pending", note: i < 3 ? st.note : "" })),
};
const SEL_FAILED: any = {
  ...selMeta(SEL_DONE), id: "selfail00001", status: "failed", title: "Pastry Boards", verdict: null, total: null, spent: 2,
  error: "类目报告和竞品列表都没取到，没法评估：category_report: 超时；category_products 超时", created_at: ago(30),
  input: { ...SEL_DONE.input, node_id: "3736941", name: "Pastry Boards" },
  steps: SEL_DONE.steps.map((st: any, i: number) => ({ ...st, status: i === 0 ? "error" : "skipped", note: i === 0 ? "超时" : "" })),
};
const SEL_DONE2: any = {
  ...SEL_DONE, id: "seldone00002", title: "Pastry Mats", created_at: ago(48),
  input: { ...SEL_DONE.input, node_id: "3736931", name: "Pastry Mats" },
  verdict: "no", total: 48,
  result: { ...SEL_DONE.result, input: { ...SEL_DONE.result.input, node_id: "3736931", name: "Pastry Mats" },
    competition: { ...SEL_DONE.result.competition, amazon_share: 56.2, top3_product_share: 61.5 },
    profit: { ...SEL_DONE.result.profit, margin: 8.4, unit_profit: 1.02, payback_months: 9.5 },
    score: { ...SEL_DONE.result.score, total: 48, verdict: "no", verdict_text: "踩到红线，不建议立项",
      red_lines: [{ key: "amazon_share", label: "亚马逊自营占比", value: "56.2%", threshold: "> 50%" },
                  { key: "margin", label: "基准毛利率", value: "8.4%", threshold: "< 10%" }],
      dims: SEL_DONE.result.score.dims.map((d: any) => ({ ...d, score: d.score == null ? null : Math.max(0, d.score - 22) })) } },
};
// 西柚 + 勾了「类目洞察」的一份：多一步「整个类目洞察」、报告多一张卡（数据由 gen_selection_sample.py 用真实函数排好）
const SEL_XY: any = (() => {
  const steps: any[] = [];
  for (const st of SEL_DONE.steps) {
    steps.push(st);
    if (st.key === "competition") steps.push({ key: "insight", title: "整个类目洞察", status: "ok", note: "" });
  }
  return {
    ...SEL_DONE, id: "selxiyou0001", title: "Baking Mats", source: "xiyou", source_label: "西柚", unit: "积分",
    spent: 703, estimate: 703, created_at: ago(5), steps,
    result: { ...SEL_DONE.result, source: "xiyou", source_label: "西柚", unit: "积分", spent: 703,
      source_notes: SEL_SOURCE_CFG.xiyou.notes, category_insight: (SEL_SAMPLE as any).category_insight },
  };
})();
const SEL_ALL: any[] = [SEL_RUNNING, SEL_XY, SEL_DONE, SEL_FAILED, SEL_DONE2];

const INS_DONE: any[] = (INS_SAMPLE as any).jobs;
if(new URLSearchParams(location.search).get("kwdemo")==="1"){
  INS_DONE.unshift({...INS_DONE[0],id:"aabbccddeeff",kind:"keyword_strategy",kind_label:"关键词策略",status:"done",
    title:"桌面灯广告示例",params:{site:"US",mode:"asin",query:"B0DEMO0002",source:"web:sellersprite"}});
}
const insMeta = (j: any) => { const { result: _r, report_md: _m, ...m } = j; return m; };
// ?insrun=1：再加一份「还在跑」的市场调研（验进度视图 + 回到页面自动接上）
const INS_RUNNING: any = (() => {
  const base = INS_DONE.find((j) => j.kind === "market_keyword");
  return { ...base, id: "insrun000001", status: "running", finished_at: null, verdict: null, spent: 9, title: "wireless earbuds · US",
    params: { ...base.params, keyword: "wireless earbuds" }, created_at: "2026-12-02T09:30:00+00:00",
    steps: base.steps.map((st: any, i: number) => ({ ...st, status: i < 2 ? "ok" : i === 2 ? "running" : "pending", note: i < 2 ? "已取到" : "" })),
    result: null, report_md: "" };
})();
const insAll = () => (new URLSearchParams(location.search).get("insrun") === "1" ? [INS_RUNNING, ...INS_DONE] : INS_DONE);

// 两个审计各一条「在跑」的历史：从历史打开就是运行态，点「停止」后下一拍轮询回 cancelled。
const auditStop: Record<string, boolean> = {};
const auditJob = (id: string, extra: Record<string, unknown>) => () => ({
  job_id: id, marketplace: "US", created_at: "2026-12-03T10:51:20+00:00", started_at: "2026-12-03T10:51:21+00:00",
  runner_pref: "auto", runner_used: "ivyea-agent", ...extra,
  ...(auditStop[id]
    ? { status: "cancelled", progress: "已停止", finished_at: "2026-12-03T10:52:00+00:00", error: "已手动停止（已经调用过的数据源点数不退）" }
    : { status: "running", progress: "正在调用 mcp_call_tool…", finished_at: null, error: null }),
});
const ASIN_RUN = auditJob("audrun000001", { asin: "B07H9PZGSP", mode: "full" });
const AD_RUN = auditJob("adrun0000001", { file_name: "sp_search_term_demo.xlsx", ad_type: "SP", date_range: "2026-11-01", row_count: 20,
  goal: "profit", asin: "", protected_keywords: ["yoga mat"], product_notes: "", sources: [] });

// 数据源接口健康（server/app/routers/connections.py _health_view）：一条每周实测发现的问题，能单独重新检查；
// 「让智能体修」起一个修复任务（契约同 autofix_service.Job.public），第一次轮询就排查完给出 diff。
const SH = { fixed: false };
const SH_VIEW = () => ({
  source: "sorftime", label: "Sorftime", configured: true,
  problems: SH.fixed ? [] : [{ key: "canary:category_trend:类目走势解析为空", tool: "category_trend", what: "类目走势解析为空",
                               ts: 1796877843, kind: "canary", where: "选品分析", recheck: true }],
  contract: { checked_at: 1797407046, error: null, tools: 133 },
  canary: { checked_at: 1796877843, error: null, checks: 13, cost: 60 }, canary_enabled: true,
});
const FIX_JOB = (status: string) => ({
  id: "fx0000000001", status, needs_restart: true, needs_rebuild: false, error_detail: "",
  summary: status === "diagnosed" ? "Sorftime 把 category_trend 从 [\"2024-12=306590\"] 换成了扁平数组 [202412, 113552, …]，解析改成两种都认，补了测试。" : "",
  diff: status === "diagnosed" ? "--- a/server/app/services/selection/parse.py\n+++ b/server/app/services/selection/parse.py\n@@ -187,3 +187,6 @@\n-    for item in data:\n+    if not any(\"=\" in str(x) for x in data):\n+        return flat_month_series(data)\n" : "",
  changed_files: status === "diagnosed" ? ["server/app/services/selection/parse.py", "server/tests/test_selection.py"] : [],
  error: { feature: "Sorftime 接口 category_trend", endpoint: "sorftime:category_trend", method: "", status: null, detail: "类目走势解析为空" },
  created_at: 1797408000, updated_at: 1797408060,
});

const ROUTES: Array<[string, Canned | ((url: string) => Canned)]> = [
  ["/connections/source-health/fix", () => FIX_JOB("running")],
  ["/connections/source-health/recheck", () => ((SH.fixed = true), { ...SH_VIEW(), result: { tool: "category_trend", ok: true } })],
  ["/connections/source-health", SH_VIEW],
  // 智能体的 MCP（server/app/services/agent_mcp.list_servers）：地址长的那台在手机上要能在卡片里横滑，页面本身不横向溢出
  ["/ivyea-agent/mcp/servers", { ok: true, managed: ["ivyea-ops", "sorftime", "sif_mcp", "sellersprite"], claude_servers: [{ name: "ivyea-ops", transport: "http", spec: {} }], servers: [
    { name: "ivyea-ops", transport: "http", trusted: true, managed: true, has_data_source: false, spec: { url: "http://127.0.0.1:8001/api/mcp" } },
    { name: "lingxing", transport: "http", trusted: false, managed: false, has_data_source: false, spec: { url: "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp" } },
    { name: "sorftime", transport: "http", trusted: true, managed: true, has_data_source: false, spec: { url: "https://mcp.sorftime.com?key=***" } },
  ] }],
  // 数据源总清单（server/app/services/source_catalog.py）：内置几家 + 自己接的 Helium 10 / 西柚
  ["/connections/sources", { checking: [], items: [
    { id: "sorftime", label: "Sorftime", kind: "builtin", use: "市场调研、关键词、类目、评论", auth: "API Key", configured: true, enabled: true,
      status: "ok", status_label: "可用", agent: { ivyea: "direct:sorftime", others: "relay" } },
    { id: "sellersprite", label: "卖家精灵", kind: "builtin", use: "选品与流量词", auth: "API Key", configured: true, enabled: true,
      status: "bad", status_label: "凭证错误", detail: "密钥不合法（卖家精灵 MCP 拒绝该 key）", agent: { ivyea: "direct:sellersprite", others: "relay" } },
    { id: "sif", label: "SIF", kind: "builtin", use: "关键词与流量补充数据", auth: "MCP 密钥", configured: false, enabled: true,
      status: "unset", status_label: "未配置", agent: { ivyea: "none", others: "none" } },
    { id: "lingxing", label: "领星 ERP", kind: "builtin", use: "店铺、广告、利润数据（写操作另有开关）", auth: "OpenAPI 应用凭证", configured: true, enabled: true,
      status: "ok", status_label: "可用", agent: { ivyea: "direct:lingxing", others: "none" } },
    { id: "amazon", label: "亚马逊官方 API", kind: "builtin", use: "店铺订单、库存、广告（实时）", auth: "卖家授权", configured: null, enabled: true,
      status: "unknown", status_label: "还没检查过", agent: { ivyea: "native", others: "none" } },
    { id: "custom:helium10", label: "Helium 10", kind: "custom", use: "ASIN 监控卡片、关键词监控卡片、关键词采集、ASIN 采集 等 8 项", auth: "账号登录授权",
      configured: true, enabled: true, status: "ok", status_label: "可用", agent: { ivyea: "relay", others: "relay" } },
    { id: "custom:xydc-mcp", label: "西柚", kind: "custom", use: "ASIN 监控卡片、关键词监控卡片、关键词采集、ASIN 采集 等 9 项", auth: "请求头令牌",
      configured: true, enabled: true, status: "ok", status_label: "可用", agent: { ivyea: "relay", others: "relay" } },
  ] }],
  ["/autofix/status", { enabled: false, job: null }],
  ["/autofix/fx0000000001", () => FIX_JOB("diagnosed")],
  // 「自动」= 跟随全局智能体（audit_runner._auto_label）；后端的标签原样显示
  ["/amazon/audit/runners", { runners: [{ name: "auto", label: "跟随全局（IvyeaAgent）", available: true, auto_resolved_to: "ivyea-agent" },
                                       { name: "ivyea-agent", label: "IvyeaAgent", available: true }] }],
  // 契约见 server/app/services/audit_sources.options()
  ["/amazon/audit/sources", { sources: [
    { id: "", label: "全部已接的", ready: true, note: "" },
    { id: "sorftime", label: "Sorftime", ready: true, note: "" },
    { id: "helium10", label: "Helium 10", ready: true, note: "" },
    { id: "xiyou", label: "西柚", ready: false, note: "到「系统配置 → 数据源」添加西柚（填 MCP Token）" },
  ] }],
  ["/amazon/audit/list", () => ({ items: [ASIN_RUN()], busy: !auditStop.audrun000001 })],
  ["/amazon/audit/audrun000001", ASIN_RUN],
  ["/amazon/audit/audrun000001/cancel", () => ((auditStop.audrun000001 = true), { cancelling: true })],
  ["/ad-audit/list", () => ({ items: [AD_RUN()], busy: !auditStop.adrun0000001 })],
  ["/ad-audit/adrun0000001", AD_RUN],
  ["/ad-audit/adrun0000001/cancel", () => ((auditStop.adrun0000001 = true), { cancelling: true })],
  // 深度分析的数据源选项：竞品反查 / Listing 改写三家都能选；其余只能 Sorftime，别家灰掉写原因
  ["/insight/kinds", (() => {
    const all = (only?: string) => [
      { id: "sorftime", label: "Sorftime", unit: "点", ready: true, note: "" },
      { id: "helium10", label: "Helium 10", unit: "次额度", ready: !only, note: only ? `这项分析${only}` : "" },
      { id: "xiyou", label: "西柚", unit: "积分", ready: false,
        note: only ? `这项分析${only}` : "到「系统配置 → 数据源」添加西柚（填 MCP Token）" },
    ];
    const k = (key: string, label: string, only?: string) => ({ key, label, group: "deep", steps: [], sources: all(only) });
    return { configured: new URLSearchParams(location.search).get("specDemo")!=="missing", kinds: [
      k("deep_keyword", "关键词竞争", "要 Sorftime 的关键词趋势和首页前 20 商品（Helium 10 / 西柚没有一一对应的数据）"),
      k("deep_competitor", "竞品反查"), k("deep_traffic", "流量异动", "要 Sorftime 的按天销量 / 价格 / 排名走势"),
      k("deep_reviews", "评论聚类", "要 Sorftime 的评论原文"), k("deep_listing", "Listing 改写"),
      k("deep_spec", "产品定义（规格级选品）", "要商品属性表原文和评论原文，目前只有 Sorftime 给"),
    ] };
  })()],
  // 报告表单的三个选择器：没就绪的也要列出来并灰掉（e2e/keyword-strategy-form.mjs 钉住）
  ["/insight/options", {
    sources: [{ id: "sorftime", label: "Sorftime", ready: true, note: "", unit: "点" },
              { id: "helium10", label: "Helium 10", ready: true, note: "", unit: "次额度" },
              { id: "xiyou", label: "西柚", ready: false, note: "到「系统配置 → 数据源」添加西柚（填 MCP Token）", unit: "积分" }],
    default_source: "sorftime", default_ready: "sorftime",
    // 「全部已接的」会拿来核对数字的几家（server/routers/insight.options，ADR-0072）
    cross_sources: [{ id: "sorftime", label: "Sorftime" }, { id: "custom:helium10", label: "Helium 10" }, { id: "custom:xydc-mcp", label: "西柚" }],
    extra_sources: [{ id: "sif", label: "西柚", ready: true, note: "" },
                    { id: "sellersprite", label: "卖家精灵", ready: false, note: "没配 API Key（系统配置 → 数据源）" }],
    agents: [{ id: "ivyea", label: "Ivyea Agent", ready: true, note: "", current: true },
             { id: "claude", label: "Claude Code", ready: true, note: "" },
             { id: "codex", label: "Codex", ready: false, note: "本机没装 codex 命令" }],
    current_agent: "ivyea",
  }],
  ["/insight/jobs", (url: string) => {
    const q = new URLSearchParams(url.split("?")[1] || "");
    const kinds = (q.get("kind") || "").split(",").filter(Boolean);
    const group = q.get("group");
    return insAll().filter((j) => (!kinds.length || kinds.includes(j.kind)) && (!group || j.group === group)).map(insMeta) as any;
  }],
  ["/insight/jobs/", (url: string) => {
    const id = url.split("/")[3]?.split("?")[0];
    return sampleSpec(id) ?? insAll().find((x) => x.id === id) ?? INS_DONE[0];
  }],
  // 契约见 server/app/services/selection/service.config：换数据源（?source=）额度、单位、能力、口径说明都跟着变
  ["/selection/config", (url: string) => {
    const base = {
    primary: "sorftime", primary_label: "Sorftime",
    capabilities: [
      { key: "discover", label: "找细分市场（品类词 / 大类 / 条件海选）", ok: true },
      { key: "market", label: "类目报告、24 个月趋势、长尾分层", ok: true },
      { key: "competitors", label: "Top100 竞品", ok: true }, { key: "keywords", label: "关键词", ok: true },
      { key: "voc", label: "竞品买家声音", ok: true }, { key: "sourcing", label: "1688 同款货源价", ok: true },
      { key: "patents", label: "专利检索", ok: true },
    ],
    cross_sources: [{ id: "sorftime", label: "Sorftime" }, { id: "sif", label: "西柚" }, { id: "sellersprite", label: "卖家精灵" }], credit_left: 241197, running: 1,
    // 契约见 server/app/services/selection/source_choice：第一项「全部已接的」（all_option），其余 options()
    sources: [
      { id: "all", label: "全部已接的", ready: true, note: "", cross: 3, primary_label: "Sorftime" },
      { id: "sorftime", label: "Sorftime", ready: true, note: "" },
      { id: "helium10", label: "Helium 10", ready: true, note: "" },
      { id: "xiyou", label: "西柚", ready: true, note: "" },
    ],
    profile: SEL_DONE.input.profile, estimate: 91,
    cost: { base: 23, voc_each: 1, patents: 60, discover_page: 1 },
    currencies: { US: "USD", UK: "GBP", DE: "EUR", JP: "JPY", CA: "CAD" },
    presets: [
      { key: "steady", label: "稳健入门", desc: "价格适中、头部不垄断、自营少", filters: { price_min: 15, price_max: 60, top3_max: 50, amazon_max: 20, reviews_max: 1500, units_min: 3000 } },
      { key: "newcomer", label: "新品友好", desc: "近 3 个月新品拿得到销量、评论门槛低", filters: { new_min: 10, reviews_max: 800, top3_max: 60 } },
      { key: "bigmarket", label: "大盘资金型", desc: "体量大、客单高，适合有资金和供应链的团队", filters: { units_min: 50000, price_min: 30 } },
    ],
    filter_fields: [
      { key: "price_min", label: "均价下限" }, { key: "price_max", label: "均价上限" },
      { key: "units_min", label: "Top100 月销量下限" }, { key: "units_max", label: "Top100 月销量上限" },
      { key: "top3_max", label: "头部 3 品销量占比上限 %" }, { key: "amazon_max", label: "自营占比上限 %" },
      { key: "new_min", label: "近 3 个月新品销量占比下限 %" }, { key: "reviews_max", label: "平均评论数上限" },
    ],
    sites: ["US", "UK", "DE", "JP", "CA"],
  };
    const src = new URL(url, "http://x").searchParams.get("source") || "sorftime";
    if(location.search.includes("gw=direct")){
      base.sources.push({id:"web:sellersprite",label:"本机数据仓 · 卖家精灵",ready:true,note:""});
      if(src==="web:sellersprite")return {...base,primary:src,primary_label:"本机数据仓 · 卖家精灵",credit_left:null,
        notes:["选产品当前页样本，父体销量去重。"],unit:"次网页访问"};
    }
    return { ...base, ...(SEL_SOURCE_CFG[src] || {}) };
  }],
  ["/selection/discover", { items: SEL_SAMPLE.candidates, warnings: [], spent: 1, source: "sorftime", keyword: "silicone baking mat" }],
  ["/selection/jobs", () => SEL_ALL.map(selMeta)],
  ["/selection/jobs/", (url: string) => {
    const id = url.split("/")[3]?.split("?")[0];
    const j = SEL_ALL.find((x) => x.id === id) ?? SEL_DONE;
    return j.result ? j : { ...j, result: null, report_md: "" };
  }],
  /* ── 运营驾驶舱 / 用户管理 ────────────────────────────────────────────────
     这几条以前没有，兜底的 `{}` 让 MarketTraffic 的 `items.filter` 直接把整页
     炸成「页面渲染出错」—— 于是驾驶舱和用户管理在验证台上根本画不出来，
     排版问题也就无从验起。字段名照抄 api/home.ts 的 interface，不是编的。 */
  ["/home/market-watch", () => location.search.includes("noBaselines=1") ? [] : [
    { id: "mw1", query: "wireless earbuds", marketplace: "US", data_source: "sorftime", label: "无线耳机", ts: 1780000000 },
    { id: "mw2", query: "yoga mat", marketplace: "US", data_source: "sorftime", label: "瑜伽垫", ts: 1780100000 },
    { id: "mw3", query: "desk lamp", marketplace: "DE", data_source: "sorftime", label: "台灯", ts: 1780200000 },
  ]],
  ["/home/market-series", (() => {
    // MarketSeries 的字段是 market / own / competitor（见 api/home.ts）。
    const days = Array.from({ length: 30 }, (_, i) =>
      new Date(1780300000000 - (29 - i) * 86400000).toISOString().slice(0, 10));
    return {
      query: "wireless earbuds", marketplace: "US", data_source: "sorftime",
      market: days.map((day, i) => ({
        day,
        search_volume: 42000 + Math.round(Math.sin(i / 4) * 6000) + i * 180,
        total_sales: 8600 + Math.round(Math.cos(i / 5) * 900) + i * 40,
        avg_price: 26.5 + Math.sin(i / 7) * 1.8,
      })),
      own: days.map((day, i) => ({ day, value: 320 + Math.round(Math.sin(i / 3) * 40) + i * 3 })),
      competitor: days.map((day, i) => ({ day, value: 480 + Math.round(Math.cos(i / 3) * 55) + i * 2 })),
    };
  })()],
  ["/home/keywords", [
    { id: "k1", keyword: "wireless earbuds", marketplace: "US", data_source: "sorftime", label: "", ts: 1780000000, data: null, data_ts: null },
    { id: "k2", keyword: "bluetooth headphones", marketplace: "US", data_source: "sorftime", label: "", ts: 1780100000, data: null, data_ts: null },
  ]],
  ["/home/keyword-pulse", []],
  ["/home/keyword-extends", { items: [
    { keyword: "wireless earbuds for running", monthly_search: 18400, cpc: 1.12, score: 78, evidence_sales: 2300, related: true },
    { keyword: "earbuds with mic", monthly_search: 9600, cpc: 0.86, score: 61, evidence_sales: null, related: true },
    { keyword: "cheap earbuds", monthly_search: 22100, cpc: 0.41, score: 44, evidence_sales: 900, related: false },
  ], ts: Date.now() }],
  // 竞品 / 自有 ASIN 表格：**七个竞品**才逼得出「超过一屏要能滚」；一半有图一半没有，
  // 占位图和真图并排时的对齐才验得到。
  ["/home/watch-snapshots", () => WATCH().map((w, i) => ({
    ...w, ts: Date.now() - (i + 1) * 3600_000,
    metrics: i === 6 ? {} : {
      title: ["WOSODA 2 Pack Trail Cameras with Night Vision Motion Activated Waterproof 48MP",
              "WOSPORTS Mini Trail Camera, 30MP 1080P HD Game Camera Motion Activated",
              "SPYPOINT Flex-M Twin, Cellular Trail Camera, 28MP",
              "MAXDONE Solar Trail Camera, 4K 64MP WiFi Bluetooth",
              "GardePro E6 WiFi Trail Camera, Stable WiFi with App",
              "Meidase P70 Trail Camera (Non-Cellular, Non-WiFi)",
              ""][i] || null,
      brand: ["WOSODA", "WOSPORTS", "SPYPOINT", "MAXDONE", "GardePro", "Meidase", ""][i] || null,
      image: i % 2 === 0 ? "/ivyea-logo.png" : null,
      price: [56.98, 19.19, 74.99, 51.29, 61.99, 46.99][i], bsr: [12, 55, 88, 140, 23, 61][i],
      bsr_category: "Game & Trail Cameras", est_sales: [2047, 574, 3100, 2300, 1600, 436][i],
      rating: [4.3, 4.1, 4.0, 4.3, 4.0, 4.3][i], review_count: [2948, 3561, 2800, 997, 5000, 857][i],
      variations: [3, 0, 3, 4, 4, 2][i], coupon: i === 1 ? 1 : 0,
    },
  }))],
  ["/home/watch", () => WATCH()],
  ["/home/alerts", [
    { asin: "B09WH71D3H", marketplace: "US", kind: "competitor", label: "", metric: "review_count", from: 2946, to: 2948, diff: 2, ts: 1780300000 },
    { asin: "B081ZYLZSX", marketplace: "US", kind: "competitor", label: "", metric: "est_sales", from: 587, to: 574, diff: -13, ts: 1780300000 },
    { asin: "B0D1TM82LK", marketplace: "US", kind: "competitor", label: "", metric: "est_sales", from: 2900, to: 3100, diff: 200, ts: 1780300000 },
    { asin: "B0FDB6TS3P", marketplace: "US", kind: "competitor", label: "", metric: "review_count", from: 992, to: 997, diff: 5, ts: 1780300000 },
    { asin: "B0CJ91FFSL", marketplace: "US", kind: "own", label: "", metric: "est_sales", from: 36, to: 38, diff: 2, ts: 1780310000 },
    { asin: "B08VRDFSNL", marketplace: "US", kind: "competitor", label: "", metric: "price", from: 64.99, to: 61.99, diff: -3, ts: 1780310000 },
    { asin: "B0D5LCW4SM", marketplace: "US", kind: "competitor", label: "", metric: "bsr", from: 70, to: 61, diff: -9, ts: 1780310000 },
  ]],
  /* ── 驾驶舱 · 促销日历 / 广告看板 ────────────────────────────────────────
     字段名照抄 api/cockpit.ts 的 interface。倒计时用**相对现在**的时刻生成，
     否则钉死的时间戳过两天就全变成"已结束"，验证台上永远看不到红色的紧急态。 */
  ["/cockpit/promotions", (() => {
    const iso = (h: number) => new Date(now + h * 3600_000).toISOString();
    const local = (h: number) => new Date(now + h * 3600_000).toISOString().slice(0, 19).replace("T", " ");
    const mk = (o: Record<string, unknown>) => ({
      currency_icon: "£", status_raw: "ACTIVE", status_label: "进行中",
      country: "英国", tz: "Europe/London", discount: "",
      sales_amount: 0, sales_volume: 0, budget: null, cost: null,
      budget_used_pct: null, last_sync_time: iso(-2), sync_age_hours: 2,
      asins: [], asin_count: 0, seconds_to_start: -3600, ...o,
    });
    return {
      generated_at: iso(0), source: "lingxing",
      scope: { sids: [1863, 1872], store_count: 2, horizon_days: 30, include_ended: false },
      stores: [{ sid: 1863, name: "欧洲-UK", code: "UK", currency: "GBP" },
               { sid: 1872, name: "日本-JP", code: "JP", currency: "JPY" }],
      items: [
        mk({ id: "coupon:1863:c1", promotion_id: "c1", kind: "coupon", kind_label: "优惠券",
             name: "Save £2 on 折叠露营椅", sid: 1863, store: "欧洲-UK", marketplace: "UK",
             start_at: iso(-40), end_at: iso(3.2), start_local: local(-40), end_local: local(3.2),
             seconds_to_end: 3.2 * 3600, phase: "running", discount: "£2.00",
             budget: 1000, cost: 870, budget_used_pct: 87, sales_amount: 2140, sales_volume: 96,
             asin_count: 2, asins: [
               { asin: "B0CXXXX111", title: "折叠露营椅 便携带靠背", msku: "CH-001",
                 image: "", url: "https://www.amazon.co.uk/dp/B0CXXXX111", sales_price: 28.99, stock: 412 },
               { asin: "B0CXXXX112", title: "折叠露营椅 双人款", msku: "CH-002",
                 image: "", url: "https://www.amazon.co.uk/dp/B0CXXXX112", sales_price: 46.5, stock: 88 },
             ] }),
        mk({ id: "seckill:1872:s1", promotion_id: "s1", kind: "seckill", kind_label: "秒杀",
             name: "アウトドアチェア タイムセール", sid: 1872, store: "日本-JP", marketplace: "JP",
             currency_icon: "JP¥", tz: "Asia/Tokyo", country: "日本",
             start_at: iso(-6), end_at: iso(19), start_local: local(-6), end_local: local(19),
             seconds_to_end: 19 * 3600, phase: "running", type_label: "Lightning Deal",
             product_quantity: 3, sold_rate: 0.62, sales_amount: 184000, sales_volume: 41,
             asin_count: 1, asins: [{ asin: "B0JPPPP777", title: "アウトドアチェア 軽量", msku: "JP-CH-1",
               image: "", url: "https://www.amazon.co.jp/dp/B0JPPPP777", sales_price: 4480, stock: 156 }] }),
        mk({ id: "manage:1863:m1", promotion_id: "m1", kind: "manage", kind_label: "管理促销",
             name: "买二免一 · 秋季清仓", sid: 1863, store: "欧洲-UK", marketplace: "UK",
             status_raw: "APPROVED", status_label: "已通过·未开始",
             start_at: iso(52), end_at: iso(220), start_local: local(52), end_local: local(220),
             seconds_to_start: 52 * 3600, seconds_to_end: 220 * 3600, phase: "upcoming",
             product_quantity: 12 }),
        mk({ id: "vip_discount:1863:v1", promotion_id: "v1", kind: "vip_discount",
             kind_label: "会员折扣", name: "Prime 专享 15% OFF", sid: 1863, store: "欧洲-UK",
             marketplace: "UK", start_at: iso(-100), end_at: iso(96),
             start_local: local(-100), end_local: local(96), seconds_to_end: 96 * 3600,
             phase: "running", discount: "15%" }),
      ],
      summary: { total: 4, running: 3, upcoming: 1, ending_24h: 2, ending_72h: 2,
                 budget_risk: 1, with_asin: 2 },
      freshness: { known: true, stale: false, age_hours: 2,
                   hint: "促销数据由「LINGXING助手」浏览器插件同步。最近一次同步在 2 小时前。" },
      errors: [],
    };
  })()],
  ["/cockpit/ads", (() => {
    const m = (spend: number, sales: number, orders: number, clicks: number, impressions: number) => ({
      spend, sales, orders, clicks, impressions,
      acos: sales ? +(spend / sales).toFixed(4) : null,
      roas: spend ? +(sales / spend).toFixed(2) : null,
      ctr: impressions ? +(clicks / impressions).toFixed(4) : null,
      cvr: clicks ? +(orders / clicks).toFixed(4) : null,
      cpc: clicks ? +(spend / clicks).toFixed(2) : null,
    });
    const camp = (o: Record<string, unknown>) => ({
      marketplace: "UK", currency: "GBP", state: "enabled", serving_status: "DELIVERING",
      targeting_type: "manual", breakeven_acos: 0.4, target_acos: 0.28,
      prev: null, spend_change_pct: null, anomalies: [], ...o,
    });
    return {
      generated_at: new Date(now).toISOString(), source: "lingxing",
      scope: { sids: [1863, 1872], days: 7, store_count: 2,
               skipped: [{ sid: 1870, name: "欧洲-TR", reason: "该店未开通广告" },
                         { sid: 1871, name: "欧洲-PL", reason: "该店未开通广告" }] },
      totals: m(1284.4, 4630.2, 173, 2416, 148900),
      prev_totals: m(1102.0, 4890.0, 191, 2288, 151200),
      delta: { spend_pct: 16.6, sales_pct: -5.3, orders_pct: -9.4, acos_delta: 0.0524 },
      by_store: [
        { sid: 1863, store: "欧洲-UK", marketplace: "UK", currency: "GBP", ...m(902.1, 3410.5, 128, 1702, 101300),
          target: { margin: 0.4, breakeven_acos: 0.4, target_acos: 0.28,
                    note: "毛利率≈40%(店铺均值)，目标ACOS=28%(=0.7×毛利)；6 个活动用各自产品毛利单独定目标" } },
        { sid: 1872, store: "日本-JP", marketplace: "JP", currency: "JPY", ...m(382.3, 1219.7, 45, 714, 47600),
          target: { margin: 0.33, breakeven_acos: 0.33, target_acos: 0.23, note: "毛利率≈33%(店铺均值)，目标ACOS=23%" } },
      ],
      by_campaign: [
        camp({ sid: 1863, store: "欧洲-UK", campaign_id: "125876403477002", name: "绿植零号手动",
               daily_budget: 20, today_spend: 19.5, budget_used_pct: 97.5,
               ...m(412.6, 1680.0, 62, 806, 42100), acos_vs_target: -0.033, health: "good",
               spend_change_pct: 12.4,
               anomalies: [{ code: "ads.budget_capped", severity: "info", label: "今日预算见底",
                             detail: "今天已花掉日预算的 98%，接近停投。",
                             intent: { op_type: "campaign_budget", sid: 1863, target_id: "125876403477002",
                                       target_name: "绿植零号手动", cur_value: 20, new_value: 23,
                                       rationale: "今日预算见底，小幅提预算" } }] }),
        camp({ sid: 1863, store: "欧洲-UK", campaign_id: "125876403477010", name: "露营椅自动-宽泛",
               serving_status: "CAMPAIGN_OUT_OF_BUDGET", daily_budget: 10, today_spend: 10,
               budget_used_pct: 100, ...m(286.9, 402.1, 11, 512, 31800),
               acos_vs_target: 0.433, health: "bad", spend_change_pct: 41.2,
               anomalies: [
                 { code: "ads.acos_breach", severity: "crit", label: "ACOS 破位",
                   detail: "ACOS 71% 已是目标 28% 的 2.5 倍，且高于盈亏平衡线 —— 每卖一单都在亏。",
                   intent: { op_type: "campaign_budget", sid: 1863, target_id: "125876403477010",
                             target_name: "露营椅自动-宽泛", cur_value: 10, new_value: 8.5,
                             rationale: "ACOS 71% 超目标 28%，降预算止血" } },
                 { code: "ads.out_of_budget", severity: "info", label: "预算已耗尽停投",
                   detail: "预算已花完，今天不再出广告。ACOS 未达目标，先别急着加预算。", intent: null },
               ] }),
        camp({ sid: 1872, store: "日本-JP", campaign_id: "225876403499001", name: "JP-手动-精准",
               marketplace: "JP", currency: "JPY", target_acos: 0.23, breakeven_acos: 0.33,
               daily_budget: 30, today_spend: 12.4, budget_used_pct: 41.3,
               ...m(382.3, 1219.7, 45, 714, 47600), acos_vs_target: 0.084, health: "watch" }),
        camp({ sid: 1863, store: "欧洲-UK", campaign_id: "125876403477033", name: "新品测试-广泛",
               daily_budget: 8, today_spend: 3.1, budget_used_pct: 38.8,
               ...m(202.6, 0, 0, 168, 12600), acos_vs_target: null, health: "bad",
               anomalies: [{ code: "ads.spend_no_sales", severity: "crit", label: "有花费零销售额",
                             detail: "168 次点击、花了 202.60，一单没出。",
                             intent: { op_type: "campaign_budget", sid: 1863, target_id: "125876403477033",
                                       target_name: "新品测试-广泛", cur_value: 8, new_value: 6.8,
                                       rationale: "168 次点击零转化，先降预算止血" } }] }),
      ],
      campaign_count: 4,
      trend: Array.from({ length: 7 }, (_, i) => ({
        date: new Date(now - (6 - i) * 86400000).toISOString().slice(0, 10),
        ...m(160 + i * 9, 600 + i * 22, 22 + i, 330 + i * 12, 20000 + i * 700),
      })),
      anomalies: [
        { code: "ads.spend_no_sales", severity: "crit", label: "有花费零销售额",
          detail: "168 次点击、花了 202.60，一单没出。", intent: null,
          sid: 1863, store: "欧洲-UK", campaign_id: "125876403477033", name: "新品测试-广泛" },
        { code: "ads.acos_breach", severity: "crit", label: "ACOS 破位",
          detail: "ACOS 71% 已是目标 28% 的 2.5 倍。", intent: null,
          sid: 1863, store: "欧洲-UK", campaign_id: "125876403477010", name: "露营椅自动-宽泛" },
        { code: "ads.budget_capped", severity: "info", label: "今日预算见底",
          detail: "今天已花掉日预算的 98%。", intent: null,
          sid: 1863, store: "欧洲-UK", campaign_id: "125876403477002", name: "绿植零号手动" },
      ],
      errors: [],
    };
  })()],
  ["/cockpit/ads/hourly", {
    sid: 1863, date: new Date(now).toISOString().slice(0, 10),
    series: [{ campaign_id: "125876403477002", currency: "GBP",
      points: Array.from({ length: 18 }, (_, h) => {
        const spend = 0.4 + Math.abs(Math.sin(h / 3)) * 1.9;
        return { hour: h, currency: "GBP", spend: +spend.toFixed(2), sales: +(spend * 3.8).toFixed(2),
                 clicks: 3 + (h % 5), impressions: 120 + h * 14, orders: h % 3,
                 acos: 0.26, cpc: 0.52,
                 spend_cumulative: +(Array.from({ length: h + 1 },
                   (_, k) => 0.4 + Math.abs(Math.sin(k / 3)) * 1.9)
                   .reduce((a, b) => a + b, 0)).toFixed(2) };
      }), spend_total: 19.5 }],
    truncated: false, max_campaigns: 12, errors: [],
  }],
  ["/cockpit/status", {
    lingxing_enabled: true, operate_active: false,
    fast_lane: { enabled: true, max_pct: 15, require_human: true },
    sync: { enabled: true, interval_minutes: 30, days: 7,
            last_started_at: ago(0.4), last_finished_at: ago(0.3),
            age_minutes: 18, last_result: { ok: true, seconds: 41.2 }, running: false },
    op_types: [{ key: "campaign_budget", label: "广告活动·预算/启停", category: "modify" }],
  }],
  // 领星配置页。**必须给 openapi_configured / master_enabled 都填 true** ——
  // 两者任一为假，LingXing 会直接落到"未启用"的空态，④ 驾驶舱预热那张卡就渲染不到。
  // ?lx=bad：模拟领星后台把 AppSecret 重置之后的样子（凭证填着、开关开着、但换不到令牌）。
  // 工单（我的店铺 → 工单）：两张待确认（一张改预算、一张加词）+ 一张复核中 + 一张已执行
  ["/lingxing/operate/tickets/T-1001", () => TICKETS[0]],
  ["/lingxing/operate/tickets/T-1002", () => TICKETS[1]],
  ["/lingxing/operate/tickets/order", (path:string) => starts.find(t=>path.endsWith("/"+t.id))],
  ["/lingxing/operate/tickets", () => ({ tickets: demoTickets() })],
  ["/lingxing/operate/op-types", { op_types: [
    { key: "campaign_budget", label: "改活动日预算", category: "modify", fields: [{ name: "target_id", label: "活动 ID", type: "text", required: true }, { name: "new_value", label: "新预算", type: "number", required: true }] },
    { key: "add_keyword", label: "加关键词", category: "add", reversible: false, fields: [{ name: "keyword_text", label: "关键词", type: "text", required: true }, { name: "match_type", label: "匹配", type: "select", options: ["EXACT", "PHRASE", "BROAD"] }] },
  ] }],
  ["/lingxing/auto/runs", { runs: [
    { id: "R-1", started_at: new Date(Date.now() - 86400e3).toISOString(), status: "done", trigger: "scheduled", summary: "3 个活动建议调整预算，1 个建议暂停" },
  ] }],
  // 定时任务：一条在跑的模板任务 + 一条停用的自写任务，带两次运行记录
  ["/schedules/preview-cron", { ok: true, next: ["11-30 09:00", "12-01 09:00", "12-02 09:00"], timezone: "Asia/Shanghai" }],
  ["/schedules/S-1/runs", { ok: true, runs: [
    { id: "SR-2", task_id: "S-1", trigger: "schedule", status: "done", started: Date.now() / 1000 - 3600 * 5, finished: Date.now() / 1000 - 3600 * 5 + 80, session_id: "", error: "",
      output: "## 昨日广告巡检\n\n- **露营椅自动-宽泛**：ACOS 71%，建议日预算从 30 降到 25.5\n- **新品测试-广泛**：168 次点击 0 单，建议暂停" },
    { id: "SR-1", task_id: "S-1", trigger: "manual", status: "error", started: Date.now() / 1000 - 86400 * 1.2, finished: 0, session_id: "", output: "", error: "领星接口超时（30s），这一轮没拿到数据。" },
  ] }],
  ["/schedules", { ok: true, timezone: "Asia/Shanghai", tasks: [
    { id: "S-1", name: "每日广告巡检", cron: "0 9 * * *", prompt: "拉一下我所有店铺昨天的 SP 广告数据，找出花费高但 0 单的关键词和搜索词、ACOS 明显高于目标的活动，给出可执行的调整建议。只读。",
      skill: "", workspace: "", enabled: true, principal: "admin", created: 0, updated: 0, last_run: Date.now() / 1000 - 3600 * 5, next_run: 0, next_text: "明天 09:00" },
    { id: "S-2", name: "竞品价格周报", cron: "0 10 * * 5", prompt: "汇总我监控的竞品这一周的价格、排名和评论变化，挑出最值得注意的三个。",
      skill: "amazon.market_research", workspace: "", enabled: false, principal: "admin", created: 0, updated: 0, last_run: Date.now() / 1000 - 86400 * 8, next_run: 0, next_text: "周五 10:00" },
  ] }],
  // ?ap=1：待审批页有两条等确认的操作（默认保持空，别的验证依赖空态）
  ["/ivyea-agent/console/approvals/pending", () => (new URLSearchParams(location.search).get("ap") === "1"
    ? { ok: true, approvals: [
        { request_id: "A-1", session_id: "s-1", op_type: "改广告预算", title: "把「露营椅自动-宽泛」的日预算从 30.00 降到 25.50", requested_at: Date.now() / 1000 - 180 },
        { request_id: "A-2", session_id: "s-2", op_type: "执行命令", title: "在 /root/ivyea-ops 运行 npm run build", requested_at: Date.now() / 1000 - 1500 },
      ] }
    : { ok: true, approvals: [] })],
  ["/skill/trash", [
    { id: "t-1", original_name: "custom/old_bid_rules", trashed_at: new Date(Date.now() - 86400e3 * 2).toISOString(), expires_at: new Date(Date.now() + 86400e3 * 5).toISOString(), size_bytes: 4200, file_count: 2 },
    { id: "t-2", original_name: "custom/test_skill", trashed_at: new Date(Date.now() - 86400e3 * 6).toISOString(), expires_at: new Date(Date.now() + 86400e3 * 0.5).toISOString(), size_bytes: 980, file_count: 1 },
  ]],
  ["/lingxing/status", () => ({
    master_enabled: true, operate_active: startTickets(), openapi_configured: true,
    ticket_counts: demoTicketCounts(),
    connection: new URLSearchParams(location.search).get("lx") === "bad"
      ? { ok: false, error: "令牌接口错误 2001013: app authentication failed", checked_at: now / 1000,
          hint: "AppId / AppSecret 不对或已在领星后台被重置：到领星开放平台核对后，在「领星工具 → 配置」重新填写。" }
      : { ok: true, error: "", checked_at: now / 1000, hint: "" },
  })],
  // ?multi=1 —— 接了两个领星账号、每个账号底下几家店（卖家账号）× 多站点：验店铺选择器的分组
  ["/lingxing/read/sellers", () => (new URLSearchParams(location.search).get("multi") === "1" ? { rows: [
    { sid: 101, name: "Ivyea-US", account_name: "Ivyea", marketplace: "US", country: "US", currency: "USD", has_ads_setting: 1, erp_account: "main", erp_account_name: "主账号" },
    { sid: 102, name: "Ivyea-CA", account_name: "Ivyea", marketplace: "CA", country: "CA", currency: "CAD", has_ads_setting: 1, erp_account: "main", erp_account_name: "主账号" },
    { sid: 103, name: "欧洲-UK", account_name: "欧洲", marketplace: "UK", country: "UK", currency: "GBP", has_ads_setting: 1, erp_account: "main", erp_account_name: "主账号" },
    { sid: 104, name: "欧洲-DE", account_name: "欧洲", marketplace: "DE", country: "DE", currency: "EUR", has_ads_setting: 0, erp_account: "main", erp_account_name: "主账号" },
    { sid: 105, name: "欧洲-FR", account_name: "欧洲", marketplace: "FR", country: "FR", currency: "EUR", has_ads_setting: 0, erp_account: "main", erp_account_name: "主账号" },
    { sid: 100000201, name: "Northpeak-US", account_name: "Northpeak", marketplace: "US", country: "US", currency: "USD", has_ads_setting: 1, erp_account: "b2", erp_account_name: "二号公司" },
    { sid: 100000202, name: "Northpeak-JP", account_name: "Northpeak", marketplace: "JP", country: "JP", currency: "JPY", has_ads_setting: 1, erp_account: "b2", erp_account_name: "二号公司" },
  ], count: 7, cached: false, synced_at: new Date(now).toISOString() } : { rows: [
    { sid: 101, name: "Ivyea-US", marketplace: "US", currency: "USD", has_ads_setting: 1 },
    { sid: 102, name: "Ivyea-UK", marketplace: "UK", currency: "GBP", has_ads_setting: 1 },
    { sid: 103, name: "Ivyea-DE", marketplace: "DE", currency: "EUR", has_ads_setting: 0 },
  ], count: 3, cached: false, synced_at: new Date(now).toISOString() })],
  ["/lingxing/accounts", () => {
    const multi = new URLSearchParams(location.search).get("multi") === "1";
    const conn = (ok: boolean | null, error = "") => ({ ok, error, hint: ok === false ? "AppId / AppSecret 不对或已在领星后台被重置。" : "", checked_at: now / 1000 });
    return { multi, providers: ["lingxing"], accounts: [
      { id: "main", index: 0, name: multi ? "主账号" : "", provider: "lingxing", host: "https://openapi.lingxing.com", appid: "ak_8Fq2…", has_secret: true, enabled: true, primary: true, configured: true, connection: conn(true) },
      ...(multi ? [
        { id: "b2", index: 1, name: "二号公司", provider: "lingxing", host: "https://openapi.lingxing.com", appid: "ak_Zt7m…", has_secret: true, enabled: true, primary: false, configured: true, connection: conn(true) },
        { id: "b3", index: 2, name: "代运营客户 A", provider: "lingxing", host: "https://openapi.lingxing.com", appid: "ak_Q0pd…", has_secret: true, enabled: false, primary: false, configured: true, connection: conn(false, "令牌接口错误 2001013: app authentication failed") },
      ] : []),
    ] };
  }],
  ["/data-sources/oauth/status", () => (new URLSearchParams(location.search).get("h10") === "1"
    ? { connected: true, issuer: "https://h10api.pacvue.com/authhub/api/scenarios/mcp", scope: "mcp:tools", expires_at: now / 1000 + 3000, can_refresh: true, expired: false }
    : { connected: false })],
  ["/lingxing/datasets", { datasets: [
    { key: "sellers", label: "店铺列表", group: "基础", params: [], columns: [
      { key: "sid", label: "SID" }, { key: "name", label: "店铺" },
      { key: "marketplace", label: "站点" }, { key: "currency", label: "币种" }] },
    { key: "sp_campaigns", label: "SP 广告活动", group: "广告", params: [
      { name: "sid", type: "int", required: true, label: "店铺SID" },
      { name: "length", type: "int", default: 200, label: "条数" },
      { name: "offset", type: "int", default: 0, label: "偏移" }], columns: [
      { key: "campaign_id", label: "活动ID" }, { key: "name", label: "活动名" },
      { key: "daily_budget", label: "日预算" }, { key: "state", label: "状态" }] },
  ] }],
  ["/lingxing/review/providers", {
    available: [
      { id: "ivyea-agent", label: "IvyeaAgent（内置）", ok: true },
      { id: "deepseek", label: "DeepSeek", ok: true },
      { id: "assistant", label: "全局兜底大模型", ok: true },
      { id: "hermes", label: "Hermes CLI", ok: false },
    ],
    personas: ["保守派", "增长派", "魔鬼代言人"],
    review_providers: "ivyea-agent,deepseek,assistant",
    analysis_provider: "ivyea-agent",
    rules_doc: "# 广告优化方法论\n\n- 数据不够不动手\n- 否词：≥15 次点击且 0 单\n",
    rules_doc_default: "# 广告优化方法论（默认）\n",
  }],
  ["/home/category-result", null],
  ["/home/category", []],
  ["/home/pulse", []],
  ["/auth/admin/users", [
    { id: 1, email: "admin@ivyea.com", role: "admin", status: "active",
      created_at: 1779000000, approved_at: 1779000000, position: "运营负责人",
      permissions: ["dashboard", "market", "playbook", "listing", "lingxing"] },
    { id: 2, email: "operator-zhang@ivyea.com", role: "user", status: "active",
      created_at: 1779500000, approved_at: 1779600000, position: "广告优化师",
      permissions: ["lingxing", "market"] },
    { id: 3, email: "newcomer@ivyea.com", role: "user", status: "pending",
      created_at: 1780400000, approved_at: null, position: "", permissions: [] },
    { id: 4, email: "left-the-company@ivyea.com", role: "user", status: "suspended",
      created_at: 1778000000, approved_at: 1778100000, position: "选品", permissions: ["market"] },
  ]],
  ["/auth/admin/permissions-catalog", {
    modules: [
      { key: "dashboard", label: "运营驾驶舱", sensitive: false },
      { key: "market", label: "市场调研", sensitive: false },
      { key: "playbook", label: "打法推荐", sensitive: false },
      { key: "listing", label: "Listing 工作台", sensitive: false },
      { key: "lingxing", label: "领星广告", sensitive: true },
      { key: "hub-settings", label: "系统配置", sensitive: true },
    ],
    positions: {
      "运营负责人": ["dashboard", "market", "playbook", "listing", "lingxing"],
      "广告优化师": ["lingxing", "market"],
      "选品": ["market"],
    },
  }],

  // ?as=user —— 换成一个没被授予任何模块的注册用户。
  // 权限相关的界面（能力市场里哪些格子该出现）只有用非管理员身份打开才验得到：
  // require_module 对 admin 无条件放行，管理员视角下永远看不见问题。
  ["/auth/me", () => (new URLSearchParams(location.search).get("as") === "operator"
    ? {username:"operator",role:"user",permissions:["agents"]}
    : new URLSearchParams(location.search).get("as") === "user"
    ? { username: "zhang", role: "user", permissions: [] }
    : { username: "admin", role: "admin", permissions: [] })],
  // ?setup=1 —— 装成首次安装，进首启向导（连接那一步用的是系统配置同一套连接卡）。
  ["/setup/status", () => (new URLSearchParams(location.search).get("setup") === "1"
    ? { needs_setup: true, setup_done: false,
        checks: { password_set: true, any_agent_found: true, agents: { "ivyea-agent": true }, image_set: false } }
    : { needs_setup: false, checks: {} })],
  ["/setup/update-info", () => location.search.includes("longVersion=1") ? {
    current: "1.14.2+dsh.37c3f689", latest: "", update_available: false,
    release_url: "", platform_update_supported: true, offline_import: true, detail: "",
  } : {
    current: "1.6.1", latest: "1.7.0", update_available: true,
    release_url: "", platform_update_supported: true, detail: "发现新版本 1.7.0",
  }],
  ["/budget/summary", {
    known: true, total_tokens: 13_900_000, spend_usd: 42.7, enabled: false,
    limit_usd: 0, ratio: 0, level: "ok", age_seconds: 30,
  }],
  // 两个工作区 + count，才验得到"折叠了不该冒加载更多"和"计数不是本页条数"这两条。
  // count 是**真实**条数（服务端分页前数的），故意和 SESSIONS 的长度不一致。
  // 会话附件：抽正文、**不进知识库**。字段照抄 routers/ivyea_agent.session_file_extract。
  // 视频给智能体看（routers/media.py）：上传回 queued，之后每问一次往前走一步，第 4 次 done
  ["/media/video/", (url: string) => {
    const id = url.split("/media/video/")[1]?.split(/[/?]/)[0] || "";
    const n = (VIDEO_POLLS[id] = (VIDEO_POLLS[id] || 0) + 1);
    const steps = ["抽关键帧", "看画面（第 1/2 批）", "转写语音"];
    const done = n >= 4;
    return { ...VIDEO_JOB(id), status: done ? "done" : "running", step: done ? "看完了" : steps[n - 1],
             frames: done || n >= 2 ? VIDEO_JOB(id).frames : [], transcript_chars: done ? 1834 : 0,
             dossier: done ? "【视频档案】复现录屏.mp4，时长 01:12\n[00:00.5] 商品详情页，价格显示 $NaN\n…\n【语音转写】点进去以后价格就不对了……" : "" };
  }],
  ["/media/video", () => VIDEO_JOB("v" + String(Date.now()).slice(-12))],
  ["/ivyea-agent/session-files", {
    ok: true, name: "2026Q1 报价单.pdf", text: "单价表：A 项 12 美元……",
    chars: 8421, truncated: false, warnings: [],
    url: "/api/assistant/session-file/1a05105adda00002a949.pdf",
  }],
  /*
   * 任务台产物：文件列表 / 预览文本。字段照抄 routers/ivyea_agent 的 _file_view。
   * 五条覆盖五种归宿：markdown（渲染）/ csv（表格）/ 图片 / 二进制（只能下载）/
   * 已被删掉的（按钮该禁用）。少了最后两条，"点不动的时候长什么样"就没验过。
   */
  ["/ivyea-agent/console/sessions/s3/files", {
    ok: true,
    files: [
      { id: "f1", name: "广告复盘.md", path: "/root/工作区/广告复盘.md", action: "create",
        changes: 2, last_seen: Date.now() / 1000 - 60, kind: "markdown",
        exists: true, size: 4213, mtime: Date.now() / 1000 - 60, previewable: true },
      { id: "f2", name: "关键词.csv", path: "/root/工作区/关键词.csv", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 120, kind: "csv",
        exists: true, size: 18_442, mtime: Date.now() / 1000 - 120, previewable: true },
      { id: "f3", name: "趋势图.png", path: "/root/工作区/趋势图.png", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 180, kind: "image",
        exists: true, size: 220_133, mtime: Date.now() / 1000 - 180, previewable: true },
      { id: "f4", name: "明细.xlsx", path: "/root/工作区/明细.xlsx", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 240, kind: "sheet",
        exists: true, size: 1_402_331, mtime: Date.now() / 1000 - 240, previewable: true },
      { id: "f6", name: "汇报.pptx", path: "/root/工作区/汇报.pptx", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 250, kind: "slides",
        exists: true, size: 40_331, mtime: Date.now() / 1000 - 250, previewable: true },
      { id: "f7", name: "看板.html", path: "/root/工作区/看板.html", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 260, kind: "html",
        exists: true, size: 1_331, mtime: Date.now() / 1000 - 260, previewable: true },
      { id: "f8", name: "压缩包.zip", path: "/root/工作区/压缩包.zip", action: "create",
        changes: 1, last_seen: Date.now() / 1000 - 270, kind: "binary",
        exists: true, size: 9_331, mtime: Date.now() / 1000 - 270, previewable: false },
      { id: "f5", name: "草稿.md", path: "/root/工作区/草稿.md", action: "overwrite",
        changes: 3, last_seen: Date.now() / 1000 - 300, kind: "markdown",
        exists: false, size: 0, mtime: 0, previewable: false },
    ],
  }],
  ["/ivyea-agent/console/files/", (url: string) => {
    const id = (url.split("/ivyea-agent/console/files/")[1] || "").split("/")[0];
    // 字段照抄 services/file_preview.payload
    if (id === "f4") {
      return { ok: true, name: "明细.xlsx", path: "/root/工作区/明细.xlsx", kind: "sheet", text: "", truncated: false, size: 1_402_331,
        sheets: [
          { name: "销量", rows: [["ASIN", "月销", "日期"], ["B0X1", 1234, "2026-12-01"], ["B0X2", 98.5, "2026-12-02"]],
            total_rows: 1200, truncated: true, cols: 3, cols_truncated: false },
          { name: "汇总", rows: [["合计", 1332.5]], total_rows: 1, truncated: false, cols: 2, cols_truncated: false },
        ] };
    }
    if (id === "f6") {
      return { ok: true, name: "汇报.pptx", path: "/root/工作区/汇报.pptx", kind: "slides", text: "", truncated: false, size: 40_331,
        slides: [{ index: 1, title: "结论", texts: ["ACOS 降到 24%", "  否词 15 个"], notes: "讲 2 分钟" },
                 { index: 2, title: "", texts: [], notes: "" }] };
    }
    if (id === "f7") {
      const html = "<!doctype html><html><body><h1 id=t>静态</h1><script>document.getElementById('t').textContent='脚本跑了'</script></body></html>";
      return { ok: true, name: "看板.html", path: "/root/工作区/看板.html", kind: "html", text: html, truncated: false, size: html.length };
    }
    const text = id === "f2"
      ? "关键词,搜索量,转化率\ncamping chair,12800,4.1%\nfolding chair,9400,3.2%"
      : "# 广告复盘\n\n本周只动出价，不动结构。\n\n- ACOS 从 31% 降到 24%\n- 否掉 15 次点击 0 单的词\n";
    return { ok: true, name: id === "f2" ? "关键词.csv" : "广告复盘.md",
             path: "/root/工作区/x", kind: id === "f2" ? "csv" : "markdown",
             text, truncated: false, size: text.length };
  }],
  ["/ivyea-agent/console/sessions", {
    // 服务端是按 updated 倒序端出来的，这里也排一遍 —— 让终端会话夹在网页会话
    // 中间，而不是整齐地垫在最后。"夹在中间"才验得到来源小标在混排下的对齐。
    ok: true,
    sessions: [...SESSIONS, ...CLI_SESSIONS].sort((a, b) => b.updated - a.updated),
    agent_available: true,
    workspaces: [
      { name: "默认工作区", path: "/root", builtin: true, count: 189 },
      { name: "Amazon", path: "/root/amazon-image-workflow", builtin: false, count: 0 },
    ],
    total: 189, offset: 0, has_more: true,
  }],
  // 谁在跑（左栏的闪烁标记）。字段照抄 routers/ivyea_agent.chat_live_sessions。
  // 挑第 3 条（"测试"）是故意的：它不是列表里的第一条，验的是"标记跟着 id 走"
  // 而不是"第一行永远在闪"。
  ["/ivyea-agent/chat/live-sessions", {
    ok: true, available: true, sessions: [{ id: "s3", started_ms: Date.now() - 42_000, seq: 12 }],
  }],
  // 目录选择器。字段名照抄 server/app/agents/routers/files.py 的 browse_filesystem。
  ["/agents/browse-filesystem", {
    path: "/root", parent: "/",
    suggestions: [
      { path: "/root/amazon-image-workflow", name: "amazon-image-workflow", type: "directory" },
      { path: "/root/backups", name: "backups", type: "directory" },
      { path: "/root/brain", name: "brain", type: "directory" },
      { path: "/root/claudecodeui", name: "claudecodeui", type: "directory" },
      { path: "/root/dev-history", name: "dev-history", type: "directory" },
      { path: "/root/dsh-workspace", name: "dsh-workspace", type: "directory" },
      { path: "/root/feishu-claude-relay", name: "feishu-claude-relay", type: "directory" },
      { path: "/root/harness", name: "harness", type: "directory" },
      { path: "/root/ivyea-agent", name: "ivyea-agent", type: "directory" },
      { path: "/root/ivyea-ops", name: "ivyea-ops", type: "directory" },
      { path: "/root/.cache", name: ".cache", type: "directory" },
    ],
  }],
  ["/ivyea-agent/console/presets", { ok: true, presets: [] }],

  // ── 记忆面板 ──────────────────────────────────────────────────────────────
  // 假数据要**覆盖每一种视觉分支**，否则验证台看着好看、真实数据一来就露馅：
  // 推断/你说过的、不常用（已退出常驻目录）、已过期、待确认的观察次数。
  ["/ivyea-agent/memory/pending", {
    ok: true, total: 2,
    pending: [
      { name: "汇报偏好", category: "feedback", description: "从行为推断的：他似乎更想先看结论再看过程",
        body: "多次在长回答后要求「先说结论」。", source: "reflection", confidence: 0.49,
        uncertain: true, evidence: "3 条支撑 · 取自 2026-08-01~08-14 的 120 条经历",
        sightings: 2, promote_after: 3 },
      { name: "发版节奏", category: "user", description: "（反思建议修改一条你亲口定的规矩，需你确认）",
        body: "他习惯开发完就发版。", source: "reflection", confidence: 0.56, uncertain: true,
        evidence: "3 条支撑", sightings: 1, promote_after: 3 },
    ],
  }],
  ["/ivyea-agent/memory/list", {
    ok: true, total: 4,
    entries: [
      { name: "发版纪律", category: "feedback", description: "未经批准绝不 push / 发版",
        source: "user", confidence: 1.0, uncertain: false, updated: "2026-08-26",
        decay: { score: 0.91, in_index: true }, valid: true },
      { name: "领星广告方法论", category: "domain", description: "规则引擎 + LLM 复核，数据不够不动手",
        source: "user", confidence: 1.0, uncertain: false, updated: "2026-08-22",
        decay: { score: 0.74, in_index: true }, valid: true },
      { name: "汇报语言", category: "user", description: "推断：日常沟通用中文",
        source: "reflection", confidence: 0.62, uncertain: true, updated: "2026-08-10",
        decay: { score: 0.31, in_index: false }, valid: true },
      { name: "旧活动预算表", category: "project", description: "2026 上半年的预算安排",
        source: "manual", confidence: 1.0, uncertain: false, updated: "2026-06-30",
        decay: { score: 0.12, in_index: false }, valid: false },
    ],
  }],
  ["/ivyea-agent/memory/core", {
    ok: true, limit: 4000,
    blocks: [
      { block: "user", file: "USER.md", hint: "关于用户本人的长期事实：身份、角色、偏好、说话/汇报方式、绝对红线。",
        text: "# 用户画像（USER.md）\n\n- [2026-08-20] 汇报一律用中文，先结论后过程。\n- [2026-08-22] 未经我明确批准，绝不 push / 发版。\n" },
      { block: "agents", file: "AGENTS.md", hint: "账户运营打法与边界：目标 ACoS、保护词、否词/调价阈值、禁区。",
        text: "# 账户运营指令（AGENTS.md）\n\n- [2026-08-18] 品牌词永远不否。\n- [2026-08-18] 单次调价不超过 15%，冷却 7 天。\n" },
    ],
  }],
  ["/ivyea-agent/memory/stats", {
    ok: true, running: false,
    store: { total: 4, by_category: { feedback: 1, domain: 1, user: 1, project: 1 },
             dir: "/root/.ivyea/memory", index_chars: 1322 },
    core: { user: { file: "USER.md", exists: true, chars: 128, limit: 4000, crowded: false },
            agents: { file: "AGENTS.md", exists: true, chars: 96, limit: 4000, crowded: false } },
    reflect: { auto: true, last_reflect: "2026-08-27 20:35", pending_episodes: 5, threshold: 8, ready: false },
    episodes: { indexed: 427, tokenized: 427, db: "/root/.ivyea/memory.db" },
  }],
  // 能力市场的三个数据源。真实部署里 /skill/* 和 /skill-market/* 都挂在
  // require_module("skill-hub") 后面，没这个模块的用户会 403 —— 前端要在
  // 请求之前就把对应区块收起来，这里给的是**有权限时**该看到的样子。
  // Skill 中心并入能力市场后，「技能」标签下的三段各自要的数据。
  // 字段名照抄 server/app/routers/skill_tools.py 的 SkillToolListResponse / SkillToolMeta。
  // **categories 不能漏** —— 少一个字段就是整页白屏（SkillTools 直接 Object.entries 它）。
  ["/skill-tools/list", {
    tools: [
      { name: "amazon/search-term", category: "amazon", description: "Search term report analysis",
        description_zh: "搜索词报表分析", icon: "⚡", pinned: false, has_execution: true,
        inputs: [{ name: "asin", label: "ASIN", required: true }],
        kind: "report", runtime: "llm-only", output_format: "markdown",
        exportable: true, sample_params: {} },
      { name: "amazon/market-research", category: "amazon", description: "Market research",
        description_zh: "市场调研", icon: "◎", pinned: false, has_execution: true,
        inputs: [], kind: "report", runtime: "llm-only", output_format: "markdown",
        exportable: false, sample_params: {} },
    ],
    categories: { amazon: 2 },
  }],
  ["/skill-tools/runs", []],
  ["/skill/stats", { total_skills: 98, total_size_bytes: 1048576,
                     categories: { amazon: 5, research: 12 }, recently_edited: [] }],
  ["/skill/agent-sync", { domains: ["amazon"], roots: ["/root/ivyea-ops/data/skills/amazon"],
                          registered: true, count: 5 }],
  // 字段名照抄 server/app/services/skill_repo.py 的 SkillMeta。
  // updated_at 漏了的话界面上是「Invalid Date」—— 猜字段名就是这么露馅的。
  ["/skill/list", { skills: [
    { name: "amazon/ad_negative_guard", category: "amazon", description: "Negative keyword guard",
      description_zh: "否词护栏：低效搜索词批量加否", pinned: false, editable: true,
      source: "user", updated_at: ago(6), size_bytes: 4096, file_count: 3 },
    { name: "custom/weekly_review", category: "custom", description: "Weekly account review",
      description_zh: "账户周检清单", pinned: false, editable: true,
      source: "user", updated_at: ago(30), size_bytes: 2048, file_count: 1 },
  ], total: 2 }],
  ["/skill-market/status", { enabled: true, reachable: true, base_url: "https://mendao.example" }],
  // **简介长短必须拉开差距。** 卡片"有的高有的矮"只有在同一行里既有一句话的
  // 简介、又有三行的简介时才看得见；清一色一句话的假数据永远验不出这个问题。
  ["/skill-market/skills", { total: 6, items: [
    { slug: "ops/keyword-cluster", name: "关键词聚类", version: "1.0.0",
      summary: "把搜索词报表聚成可执行的词簇", author: "门道社区", installed: false },
    { slug: "ops/negative-guard", name: "否词护栏", version: "2.1.0",
      summary: "按点击、花费、转化三条线扫全部搜索词，挑出连续两周零单且花费超过阈值的低效词，生成可直接导入广告后台的否定精准/否定词组清单，并附上每一条的判定依据和回滚方式。",
      author: "门道社区", installed: true },
    { slug: "ops/bid-tuner", name: "竞价调优", version: "0.9.3",
      summary: "按 ACOS 目标推荐竞价步长", author: "Hector", installed: false },
    { slug: "ops/listing-audit", name: "Listing 体检", version: "1.4.2",
      summary: "标题、五点、A+、图片、后台关键词逐项对照类目 Top 10 做差距分析，输出优先级排序的整改清单。",
      author: "门道社区", installed: false },
    { slug: "ops/review-digest", name: "评论摘要", version: "1.0.1",
      summary: "把差评聚成产品问题清单", author: "门道社区", installed: false },
    { slug: "ops/season-forecast", name: "季节性预测", version: "3.0.0",
      summary: "按历史同期搜索量与出货量拟合季节曲线，给出未来 12 周的备货建议区间；数据不足 8 周时只给趋势方向，不给数值，避免拿噪声当预测。",
      author: "Hector", installed: false },
  ] }],
  // 附图换句柄：任务台发送前会调它，图生图靠这个句柄把原图交给作图链路。
  ["/assistant/status", () => ({
    agent_label:"Codex", image_label:"Codex 内置生图", image_source:"agent", api_ready:true,
    image_ready:!location.search.includes("noimage=1"), agent_problem:location.search.includes("noimage=1")?"请重新登录":""
  })],
  ["/assistant/image", {task_id:"draw_0123456789abcdef"}],
  ["/assistant/image/history", {total:1,items:[{task_id:"draw_0123456789abcdef",ts:1798600600,
     prompt:"白底保温杯，杯身有绿色叶子图案",size:"1024x1024",status:"completed",count:1,preview:"",remote:false}]}],
  ["/assistant/image/status", {status:"completed",images:["data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="]}],
  ["/assistant/image/ref", { ref: "ivyea-ref://0000000000000abcd", bytes: 1234 }],
  ["/ivyea-agent/vision/describe", { ok: true, provider: "qwen-vl", text: "一张露营椅的主图。" }],
  // 会话详情：/ivyea-agent/chat/sessions/<id>。**必须比列表那条更长**才会先命中
  // （match() 按前缀长度排序），否则打开一条会话拿到的是空列表，永远验不到会话态。
  // 会话详情带 context：真 agent 在这里回一份"整条会话占了多少上下文"
  // （service._public_session_detail），进度条打开历史会话时就靠它。
  // used 按会话 id 派生，好让"切会话要换成另一条的数"这件事在验证台里看得出来。
  ["/ivyea-agent/chat/sessions/", (url: string) => {
    const id = decodeURIComponent((url.split("/ivyea-agent/chat/sessions/")[1] || "").split("?")[0]);
    if (employeeHistory.has(id)) return {ok:true,session:{id,messages:employeeHistory.get(id)}};
    const seed = [...id].reduce((n, c) => n + c.charCodeAt(0), 0);
    const messages = 4000 + (seed % 40) * 700;
    return {
      ok: true,
      session: {
        id: id || "s3", model: "deepseek-v4-pro", messages: id==="multi" ? [
          {role:"user",content:"帮我从选品到上架新品，再出广告方案"},
          {role:"assistant",content:"先调研细分市场，再出规格和文案。上架以后确认广告预算，最后复盘。"}
        ] : TURNS,
        total_turns: 2, has_more: false,
        // 整条会话的累计账（agent ≥ v1.16.1 落盘的那份）。**历史会话的统计条全靠它**
        // ——恢复出来的轮次身上没有计时/用量，不铺这条就永远验不到"打开旧会话也看得见
        // 用时/输入/输出"。
        // ?nostats=1 —— 装成**这次改动之前存下的老会话**（没有累计账）。统计条这时
        // 必须退回"几轮几步"，而不是整块空白：为了新增一项弄丢已有的那项是最糟的。
        ...(new URLSearchParams(location.search).get("nostats") === "1" ? {} : {
          stats: { turns: 2, steps: 5, elapsed_ms: 78_400,
                   usage: { prompt_tokens: 24_600, completion_tokens: 1_180,
                            prompt_cache_hit_tokens: 12_300, llm_ms: 31_500 } },
        }),
        // 逐轮时刻表。**不铺这条，回答末尾那行「结束于 09:31 · 用时 9.0秒」在
        // 验证台里就一次都出不来** —— 恢复出来的轮次身上没有前端自己掐的表，
        // 时刻全靠 agent 落盘的 turn_times 带回来（见 lib/sessionRestore）。
        // 四轮各给一个不同的时长：1 秒以内 / 几秒 / 一分多 / 二十多分钟，
        // 四种量级的文案长度都不一样，排版只在最长的那种上才看得出问题。
        turn_times: [
          { turn: 0, started_at: now - 96 * 60_000, ended_at: now - 96 * 60_000 + 800, ms: 800 },
          { turn: 1, started_at: now - 94 * 60_000, ended_at: now - 94 * 60_000 + 9_000, ms: 9_000 },
          { turn: 2, started_at: now - 90 * 60_000, ended_at: now - 90 * 60_000 + 78_000, ms: 78_000 },
          { turn: 3, started_at: now - 60 * 60_000, ended_at: now - 60 * 60_000 + 1_412_000, ms: 1_412_000 },
        ],
        context: {
          used: 1520 + 6910 + messages, window: 128000,
          percent: Number((((1520 + 6910 + messages) * 100) / 128000).toFixed(2)),
          estimated: true, model: "deepseek-v4-pro",
          breakdown: { system: 1520, tools: 6910, messages },
        },
      },
      // ?live=1 —— 装成"这条会话正跑着一轮"。真 agent 在会话详情里回这一行
      // （service.chat_session_detail 的 live），前端据此接进活轮日志。
      // 不铺这条，"切走再切回来能看到进度"这条链路在验证台里一次都验不到 ——
      // 而它恰恰是这次要修的那个毛病。
      ...(new URLSearchParams(location.search).get("live") === "1"
        ? { live: { running: true, seq: 3, started_ms: Date.now() - 42_000 } }
        : {}),
    };
  }],
  ["/ivyea-agent/chat/sessions", { ok: true, sessions: [] }],
  // health.version 决定附图走哪条路：≥ 1.15.3 的 agent 认识 attachments（附图的
  // 文字版进 user 消息、跟着历史走），老的只能退回塞 system。?oldagent=1 验后者。
  ["/ivyea-agent/status", () => ({
    ok: true, available: true, model: "deepseek-v4-pro", ready: true,
    // ≥ 1.15.4 才认 payload.model —— 模型芯片能不能真的切就看它。
    // ?oldagent=1 装成老 agent，验"退回只跳系统配置、不给假开关"那条路。
    health: { version: new URLSearchParams(location.search).get("oldagent") === "1" ? "1.15.1" : "1.15.4",
              model: { model: "deepseek-v4-pro" } },
  })],
  // 版本卡片 + 一键更新。**默认装成 Windows 内置（frozen）且有新版** —— 这一档的
  // 结果文案最长（"内置 IvyeaAgent 随 IvyeaOps 一起更新——请用左下角的「更新」…"），
  // 版式一旦收不住，就是它把「版本与更新」这张卡撑得老高、连带拉高同排两张。
  // ?agentfrozen=0 换成可独立升级的源码装（结果文案很短，验的是另一端）。
  ["/ivyea-agent/version", () => {
    const frozen = new URLSearchParams(location.search).get("agentfrozen") !== "0";
    return { version: "1.16.3", installed: "1.16.3", latest: "1.16.4", latest_known: true,
             frozen, update_available: true, available: true };
  }],
  ["/ivyea-agent/upgrade", { started: true }],
  // 进度直接给终局（done）：要验的是"结果文案怎么排版"，不是进度条动画。
  ["/ivyea-agent/upgrade/progress", () => {
    const frozen = new URLSearchParams(location.search).get("agentfrozen") !== "0";
    return frozen
      ? { phase: "done", percent: 100, before: "1.16.3", after: "1.16.3", ok: true,
          note: "内置 IvyeaAgent 随 IvyeaOps 一起更新——请用左下角的「更新」升级 IvyeaOps 即可。" }
      : { phase: "done", percent: 100, before: "1.16.3", after: "1.16.4", ok: true, note: "" };
  }],
  // 模型选择器的数据源。**必须有没配 key 的那几家**：面板把它们收进「未配置密钥」
  // 分组，那一段的样式只在这种数据下才渲染得出来。
  // 订阅登录：**三种流程各留一个**（device / paste / token），还要留"已登录"和
  // "未登录"两种状态 —— 面板的按钮、徽标、流程面板都只在特定状态下才渲染得出来。
  ["/ivyea-agent/auth", {
    ok: true,
    providers: [
      { id: "anthropic-oauth", label: "Claude 订阅 OAuth", kind: "paste",
        status: "not-authenticated", ready: false,
        hint: "授权后页面会显示一段 `code#state`，整段复制粘回来。" },
      { id: "openai-codex", label: "OpenAI Codex OAuth", kind: "device",
        status: "authenticated+refresh", ready: true, source: "device-code",
        hint: "打开页面后输入下面的代码并确认授权，这里会自动完成。" },
      { id: "google-gemini-cli", label: "Gemini Code Assist OAuth", kind: "paste",
        status: "expired", ready: false,
        hint: "授权后浏览器会跳到一个打不开的 127.0.0.1 地址（正常现象）—— 把地址栏里那条完整 URL 复制粘回来。" },
      { id: "qwen-oauth", label: "Qwen OAuth / Portal", kind: "device",
        status: "not-authenticated", ready: false,
        hint: "在打开的页面上确认授权即可，这里会自动完成。" },
      { id: "copilot", label: "GitHub Copilot / GitHub Models", kind: "token",
        status: "configured:COPILOT_GITHUB_TOKEN", ready: true,
        hint: "填一个有 Copilot 权限的 GitHub Token。" },
    ],
  }],
  ["/ivyea-agent/auth/", (url: string) => {
    const parts = (url.split("/ivyea-agent/auth/")[1] || "").split("/");
    const pid = parts[0] || "";
    const action = (parts[1] || "").split("?")[0];
    if (action === "start") {
      if (pid === "qwen-oauth" || pid === "openai-codex") {
        return { ok: true, provider: pid, kind: "device", session: "sess-1",
                 user_code: "PR7X-NERO", verification_uri: "https://example.invalid/activate",
                 interval: 2, expires_in: 900, hint: "在打开的页面上确认授权即可。" };
      }
      if (pid === "copilot") {
        return { ok: true, provider: pid, kind: "token", session: "sess-1",
                 hint: "填一个有 Copilot 权限的 GitHub Token。" };
      }
      return { ok: true, provider: pid, kind: "paste", session: "sess-1",
               url: "https://example.invalid/oauth/authorize?code=true",
               expires_in: 900, hint: "授权后把回调内容整段粘回来。" };
    }
    if (action === "poll") return { ok: true, status: "pending", interval: 2, note: "" };
    return { ok: true };
  }],
  // 主脑可选的服务商：本机 IvyeaAgent 真实返回的能力矩阵（只有分组 / 能力 / key 状态，没有密钥），
  // 前 6 家的模型与 key 状态沿用原来的假数据（别的用例按它断言）。重生成见 harness/providers-sample.json。
  ["/ivyea-agent/model/providers", PROVIDERS_SAMPLE],
  ["/ivyea-agent/model/providers/", (url: string) => {
    const pid = (url.split("/ivyea-agent/model/providers/")[1] || "").split("/")[0];
    return { ok: true, catalog: { ok: true, provider_id: pid, label: pid, source: "live",
                                  models: ["刷新到的-模型-1", "刷新到的-模型-2"], default_model: "刷新到的-模型-1" } };
  }],
  // 系统配置：**必须给几个槽位填上 provider**，否则 LLMModelBlock 的模型名那一块
  // 根本不渲染（它只在选了 provider 之后才出现）—— 模型下拉就永远验不到。
  ["/settings", {
    settings: {
      ivyea_agent_url: "http://127.0.0.1:8765", ivyea_agent_auto_start: true,
      ivyea_agent_provider: "deepseek", ivyea_agent_model: "deepseek-v4-flash",
      ivyea_agent_api_key: "sk-demo-agent", ivyea_agent_base_url: "",
      vision_provider: "siliconflow", vision_model: "Qwen/Qwen3-VL-30B-A3B-Instruct",
      vision_api_key: "sk-demo-vision", vision_base_url: "https://api.siliconflow.cn/v1",
      image_source:"agent", image_model: "gpt-image-2", image_api_key: "sk-demo-image", image_base_url: "https://img.example.com/v1",
      // ?nocred=1 —— 装成"agent 那边配好了、ops 这边空着"，专验那条红字提示
      ...(new URLSearchParams(location.search).get("nocred") === "1"
        ? { alert_app_id: "", alert_app_secret: "" }
        : { alert_app_id: "cli_demo0336427e785d", alert_app_secret: "demo-secret" }),
      // ?sorftime=1 —— 填了 Sorftime Key：连接中心才出「数据源接口健康」那块（e2e/source-health-fix.mjs）
      ...(new URLSearchParams(location.search).get("sorftime") === "1" ? { sorftime_key: "••••", source_canary_enabled: true } : {}),
      alert_chat_id: "oc_demo7a0933a4af7e82980367a", alert_feishu_domain: "feishu",
      alert_webhook: "", alert_threshold: 80, alert_sustain: 5, alert_cooldown: 30,
      // 领星：凭证已配（secret 非空 = 界面显示"已配置，留空不改"）
      lingxing_openapi_host: "https://openapi.lingxing.com",
      lingxing_openapi_appid: "ak_demo_12345", lingxing_openapi_secret: "••••",
      lingxing_mcp_key: "", lingxing_enabled: true,
      lingxing_operate_require_human: true,
      lingxing_fast_lane_enabled: true, lingxing_fast_lane_max_pct: 15,
      lingxing_target_acos_factor: 0.7, lingxing_max_change_pct: 20,
      lingxing_bid_step_pct: 15, lingxing_neg_min_clicks: 15,
      lingxing_cooldown_days: 7, lingxing_opt_window_days: 30,
      lingxing_scope_stores: "", lingxing_custom_models: "[]",
      // 驾驶舱预热：开着，且 /cockpit/status 的 sync 段与这里一致
      cockpit_sync_enabled: true, cockpit_sync_minutes: 30, cockpit_sync_days: 7,
    },
    secret_keys: ["image_api_key", "ivyea_agent_api_key", "vision_api_key", "alert_app_secret",
                  "alert_webhook"],
  }],
  // 亚马逊官方 API。**故意给"凭据配好了、站点只配了一半"**：
  // 全绿的话，未配置态和逐步自检那两条分支根本渲染不到。
  // 每个字段旁边的「测试」。detail **必须够长**：短句在哪种排版下都好看，只有长句
  // 才逼得出结果条的换行 —— .hs-key-inline 那一档（密钥输入框和按钮挤在同一排）
  // 只剩几十像素给结果条，验的就是它到底会换行还是把这一排顶出去。
  ["/settings/test", { ok: true, detail: "连通正常：img.example.com，模型 gpt-image-2 可用（耗时 1.2s）" }],
  // 自定义 MCP 数据源。**故意给一条"配了一半"的**：勾了首页板块、能力只配了
  // ASIN 卡片 —— 半配态才验得到"哪些板块还点不亮"的提示，全配的话那行永远不出现。
  // 交叉验证要「真配了两家以上」才出现 —— 默认给两家，?xc=1 改成只有一家，验「什么都不问」那一档
  ["/data-sources/configured", () => (new URLSearchParams(location.search).get("xc") === "1"
    ? { sources: [{ id: "sorftime", label: "Sorftime" }] }
    : { sources: [{ id: "sorftime", label: "Sorftime" }, { id: "sellersprite", label: "卖家精灵" }] })],
  ["/data-sources", () => ({
    member_views: memberViews(),
    sources: [{
      id: "myerp", name: "我的 ERP", enabled: true, transport: "http",
      url: "https://mcp.example.com/mcp",
      auth: { mode: "query", name: "key", value: "", value_set: true },
      headers: {}, headers_set: [], handshake: true, envelope: "", timeout: 40,
      surfaces: ["home"],
      capabilities: {
        home_asin_pulse: {
          tool: "product_detail",
          args: { asin: "{asin}", site: "{marketplace}" },
          fields: { title: "productName", price: "priceInfo.amount", bsr: "rank.main" },
        },
      },
      note: "",
    }],
    capabilities: ["keyword_pipeline", "asin_pipeline", "home_asin_pulse"],
    surfaces: ["market", "playbook", "home"],
    surface_requires: { market: ["keyword_pipeline"], playbook: ["keyword_pipeline"], home: ["home_asin_pulse"] },
  })],
  ["/data-sources/probe", {
    ok: true, count: 2,
    note: "工具清单通常不需要鉴权即可读取，能列出工具不代表密钥有效；请用「试跑」验证。",
    tools: [
      { name: "product_detail", description: "按 ASIN 查商品详情，返回标题/价格/BSR/评分等字段",
        params: ["asin", "site"], required: ["asin"] },
      { name: "keyword_detail", description: "关键词搜索量与竞价",
        params: ["keyword", "site"], required: ["keyword"] },
    ],
  }],
  // 自动配置的报告。**故意留两项没配成** —— 全绿的话"没配上会怎样"那段提示
  // 和「高级设置」的引导永远渲染不到。
  ["/data-sources/autoconfig", {
    source: null,
    report: {
      ok: true, tools: 7, surfaces: ["home", "market", "playbook"],
      capabilities: [
        { id: "home_asin_pulse", label: "ASIN 监控卡片", ok: true, tool: "item_lookup",
          matched: 12, missing: ["coupon", "deal", "inventory"] },
        { id: "home_keyword_pulse", label: "关键词监控卡片", ok: true, tool: "term_metrics",
          matched: 3, missing: ["competition_index"] },
        { id: "home_keyword_trend_series", label: "关键词趋势", ok: true, tool: "term_history",
          matched: 2, missing: [] },
        { id: "home_keyword_extends", label: "拓展词", ok: true, tool: "term_related",
          matched: 5, missing: [] },
        { id: "home_category", label: "类目大盘", ok: true, tool: "category_top",
          matched: 9, missing: [] },
        { id: "keyword_pipeline", label: "关键词采集（市场调研 / 打法推荐）", ok: true,
          tool: "term_metrics、term_history、term_related", matched: 3, missing: [] },
        { id: "asin_pipeline", label: "ASIN 采集（市场调研 / 打法推荐）", ok: true,
          tool: "item_lookup、item_sales_history", matched: 2, missing: [] },
        { id: "home_market_metrics", label: "大盘指标", ok: false, reason: "no_data",
          error: "category_top 调通了，但返回里认不出需要的字段",
          candidates: [{ tool: "market_overview", description: "类目大盘概览", args: {} }] },
        { id: "home_keyword_purchase_evidence", label: "关键词购买佐证", ok: false,
          reason: "not_recognized",
          error: "有 2 个吃「关键词」的工具，但从名字和描述认不出哪个是干这件事的",
          candidates: [{ tool: "f_001", description: "接口一", args: {} },
                       { tool: "f_002", description: "接口二", args: {} }] },
        { id: "home_product_trend_series", label: "ASIN 销量趋势", ok: false,
          reason: "no_tool", error: "这台服务器没有吃「ASIN」的工具", candidates: [] },
      ],
    },
  }],
  ["/data-sources/remap", {
    ok: true, matched: 11, missing: ["coupon"],
    spec: { tool: "f_001", args: { asin: "{asin}" },
            fields: { title: "productName", price: "sellPrice" } },
  }],
  ["/data-sources/test", {
    ok: true, errors: [], filled_fields: 7,
    result: { asin: "B0DEMO1234", title: "Demo Widget", price: 19.99, bsr: 1234,
              rating: 4.5, review_count: 88, data_source: "custom:myerp", error: null },
  }],
  ["/settings/amazon", () => ({
    ok: true, configured: true, ads_configured: false, ads_uses_own_app: false,
    region: "eu", spapi_host: "https://sellingpartnerapi-eu.amazon.com",
    ads_host: "https://advertising-api-eu.amazon.com",
    seller_id: "A23SU2M9XL8R0O",
    marketplaces: [
      { sid: "1863", marketplace_id: "A1F83G8C2ARO7P", name: "欧洲-UK",
        country: "UK", region: "eu", ads_profile_id: "3344556677" },
      { sid: "1864", marketplace_id: "APJ6JRA9NG5V4", name: "欧洲-IT",
        country: "IT", region: "eu", ads_profile_id: "" },
    ],
    marketplace_count: 2, with_ads_profile: 1,
    catalog: [
      { marketplace_id: "ATVPDKIKX0DER", country: "US", region: "na" },
      { marketplace_id: "A1F83G8C2ARO7P", country: "UK", region: "eu" },
      { marketplace_id: "APJ6JRA9NG5V4", country: "IT", region: "eu" },
      { marketplace_id: "A1VC38T7YXB528", country: "JP", region: "fe" },
    ],
  })],
  // 飞书配置向导。**故意给一个"配了一半"的状态**：全绿的话，未完成步骤和
  // 能力矩阵里的 blockers 那两条分支根本渲染不到，等于没验。
  ["/settings/feishu", () => ({
    ok: true,
    app: { app_id: "cli_demo0336427e785d", app_id_masked: "cli_de…5d", configured: true,
           secret_configured: true, domain: "feishu", source: "env" },
    chat: { chat_id: "oc_demo7a0933a4af7e82980367a", configured: true },
    webhook: { configured: false, url_masked: "" },
    gates: { allowed_senders: [], allowed_chats: [] },
    // ?relay=off —— 装机第一天的样子：接收端没装、触发器没启用。
    // 全绿的话那两个「一键安装」按钮根本渲染不到，等于没验。
    relay: new URLSearchParams(location.search).get("relay") === "off"
      ? { state: "inactive", running: false, sdk: false, can_install: true,
          detail: "接收端未运行 —— 先装 SDK：pip install \"ivyea-agent[feishu]\"，再 `ivyea relay install`" }
      : { state: "active", running: true, sdk: true, detail: "ivyea-feishu-relay.service 运行中" },
    patrol: {
      jobs: [{ name: "patrol-l1", task: "store_l1", enabled: true, every_minutes: 60,
               channel: "feishu_app", notify: true, scope: "all", sids: [], sid: "",
               last_run: 0 }],
      any_enabled: true, pushing_to_feishu: 1,
      defaults: {
        l1: { task: "store_l1", label: "实时层 L1", every_minutes: 60,
              desc: "库存断货 / 活动被暂停 / 预算被外部改动 / listing 上下架" },
        l2: { task: "store_l2", label: "日内层 L2", every_minutes: 720,
              desc: "当日花费突增 / 曝光归零 / 点击暴涨零转化" },
        daily: { task: "store_daily", label: "每日早报", every_minutes: 1440,
                 desc: "昨日指标 + 环比 + 待你决定的建议（带按钮）" },
        weekly: { task: "store_weekly", label: "每周周报", every_minutes: 10080,
                  desc: "本周 vs 上周 + 本周批了/执行了什么（只回顾，无按钮）" },
        monthly: { task: "store_monthly", label: "每月月报", every_minutes: 43200,
                   desc: "本月 vs 上月，同样只回顾" },
      },
      timer: new URLSearchParams(location.search).get("relay") === "off"
        ? { state: "inactive", running: false, can_install: true,
            detail: "ivyea-schedule.timer 未启用 —— 注册的 3 个任务不会被触发" }
        : { state: "active", running: true, detail: "ivyea-schedule.timer 运行中（3 个任务在册）" },
    },
    probe: { ran: false },
    channels: {
      text_alert: { ready: true, blockers: [], note: "" },
      cards: { ready: true, blockers: [], note: "" },
      approval: { ready: false, blockers: ["审批白名单为空 —— 按安全默认，此时没有人能点按钮"], note: "" },
      chat: new URLSearchParams(location.search).get("relay") === "off"
        ? { ready: false, blockers: ["relay 未运行"], note: "" }
        : { ready: true, blockers: [], note: "" },
      patrol_push: new URLSearchParams(location.search).get("relay") === "off"
        ? { ready: false, blockers: ["触发器未启用，注册的巡检任务不会被触发"], note: "" }
        : { ready: true, blockers: [], note: "" },
    },
    steps: [
      { key: "app", title: "创建自建应用，填 App ID / App Secret", done: true, detail: "cli_de…5d", hint: "" },
      { key: "permission", title: "开权限并发布版本", done: false, detail: "未验证", hint: "需要 im:message 等权限" },
      { key: "chat", title: "选一个接收会话（群）", done: true, detail: "oc_demo7a0933a4af7e82980367a", hint: "" },
      { key: "whitelist", title: "指定谁能点审批按钮", done: false, detail: "空 —— 按安全默认，没有人能点", hint: "" },
      ...(new URLSearchParams(location.search).get("relay") === "off"
        ? [{ key: "relay", title: "启动长连接接收端 relay", done: false,
             detail: "接收端未运行", hint: "不装的话卡片按钮点了不会有任何反应" },
           { key: "patrol", title: "打开店铺巡检并推到飞书", done: false,
             detail: "触发器未启用", hint: "" }]
        : [{ key: "relay", title: "启动长连接接收端 relay", done: true,
             detail: "ivyea-feishu-relay.service 运行中", hint: "" },
           { key: "patrol", title: "打开店铺巡检并推到飞书", done: true,
             detail: "1 条任务在推", hint: "" }]),
      { key: "test", title: "发一条测试消息确认真能收到", done: false, detail: "未测试", hint: "" },
    ],
    last_test_at: 0,
  })],
  // ?catalogfail=1 —— 装成中转商问不到清单（实测 Apimart 余额不足会返回 402）。
  // 那条降级路径（"常见模型名"兜底 + 说清原因 + 仍可手输）只有这种数据下才渲染得出来。
  ["/settings/model-catalog", () => (
    new URLSearchParams(location.search).get("catalogfail") === "1"
      ? { ok: false, error: "", catalog: { ok: false, source: "builtin", models: [],
            error: 'HTTP 402: {"error":{"message":"insufficient balance"}}' } }
      : { ok: true, catalog: { ok: true, source: "live", label: "硅基流动",
            default_model: "Qwen/Qwen3-VL-30B-A3B-Instruct",
            models: ["Qwen/Qwen3-VL-30B-A3B-Instruct", "deepseek-ai/DeepSeek-V4-Flash",
                     "zai-org/GLM-5.2", "Tongyi-MAI/Z-Image-Turbo"] } }
  )],
  ["/ivyea-agent/skills", { ok: true, skills: [] }],
  ["/ivyea-agent/ops-tools", { ok: true, tools: [] }],
  ["/skill-tools/pinned", []],
  // ── Listing 工作台 ──────────────────────────────────────────────────────
  // 键是 "/listing/..."（见 reply()：按 baseURL+url 匹配）。
  // 这里只铺到"能打开视觉步骤并看到一份方案"为止——目的就是验降级横幅这类
  // 只在特定状态下才出现的界面，它们此前在验证台里根本渲染不出来。
  // ?lst=full：多张产品真值（带角色）+ 分析里的看图失败原因 + 文案里的竞品拆解
  ["/listing/projects/p-demo/reference-images", () => (lstFull() ? LST_REFS_VIEW() : { uploaded: [], scraped: [] })],
  ["/listing/projects/p-demo/jobs", { active: null, jobs: [] }],
  ["/listing/projects/p-demo", () => ({
    id: "p-demo", asin: "B0DEMO0001", marketplace: "US", status: "planned",
    title: "便携旅行收纳箱", created_at: Date.now() / 1000, updated_at: Date.now() / 1000,
    // 采集只拿到 1 张白底图 + 本机没浏览器 —— 这正是 ProductStep 那条兜底提示的
    // 触发条件（Docker 按钮拆掉后，这里要能验出取代它的是重试 + 浏览器提示）。
    scrape_data: JSON.stringify({
      title: "便携旅行收纳箱", bullets: ["硬壳防摔", "可扩容 8L"], images: [],
      reference_images: ["/art/bg.png"], scrape_source: "sorftime",
      full_images_available: false, browser_available: false,
      scrape_notes: ["Amazon 直连 5 次都被反爬拦截", "本机没装 Chrome / Chromium，跳过浏览器渲染"],
    }),
    analysis_data: lstFull() ? JSON.stringify({
      ai_analysis: "{\"usp\": [\"硬壳防摔\"]}", image_insights: "图 1：白底正面，硬壳 + 双拉链。\n图 2：侧面厚度约 9cm。",
      vision_label: "Claude Code 直接看", vision_errors: ["1 张图读取/下载失败，没参与看图"],
    }) : null,
    copy_result: lstFull() ? JSON.stringify(LST_COPY) : null, copy_job_id: null,
    creative_sets: JSON.stringify({ gallery: DEMO_PLAN }),
  })],
  ["/listing/projects", [{
    id: "p-demo", asin: "B0DEMO0001", marketplace: "US", status: "planned",
    title: "便携旅行收纳箱", created_at: Date.now() / 1000, updated_at: Date.now() / 1000,
    active_jobs: [],
  }]],
  // 「系统状态与更多设置」折叠区里的通知与 MCP 两块。缺了它们整棵子树会在
  // Object.entries(undefined) / tokens.length 上炸掉——而系统状态卡就在同一棵
  // 子树里，于是根本验不到。这是 harness 的坑，不是产品的。
  ["/notify/config", {
    events: { task_done: "任务完成", task_failed: "任务失败", budget_warn: "预算告警" },
    default_events: ["task_failed"], enabled_events: ["task_failed"],
    webhook_set: false, channel: "",
  }],
  ["/notify/budget/summary", { month: "2026-08", limit_usd: 0, spend_usd: 0, total_tokens: 0, ratio: 0, level: "ok", exceeded: false }],
  ["/notify/budget", { month: "2026-08", limit_usd: 0, spend_usd: 0, total_tokens: 0, ratio: 0, level: "ok", exceeded: false }],
  ["/mcp-admin/tokens", { tokens: [], scopes: ["read", "write"] }],
  ["/mcp-admin/config", { config: "{}" }],
  // 系统状态卡。视觉那行是三档链（1 主脑直读 / 2 旁路 / 3 本地 CV），
  // 用 ?vt=1|2|3 切档来验徽标与文案——默认给 T3，因为它是最容易被误当成
  // "功能坏了"的那一档，也是最需要盯住渲染的。
  // 使用手册对话框：文档目录 + 正文。
  // 服务器终端：两列栅格（终端列表 + 终端）。第三栏「会话内容快照」已移除，
  // 这里要能验出终端确实铺满了右边、没留白。
  ["/terminal/live/sessions", { sessions: [
    { id: "s-1", title: "默认终端", user_id: "qa", shell: "/bin/bash", workdir: "~",
      status: "live", archived: false, last_preview: "", created_at: "2026-01-01", updated_at: "2026-01-01" },
  ] }],
  // 字段名照抄 server/app/routers/terminal.py 的 get_live_history —— 少一个 items
  // 前端就是 `data.items.length` 直接崩，整页变「页面渲染出错」。
  ["/terminal/live/sessions/s-1/history", { items: [], total: 0 }],
  ["/terminal/status", { active: true, running: true, url: "" }],
  ["/terminal/bash-history", { items: [] }],
  // 知识库工作台：页头统计 + 四个标签。
  // 字段名照抄 client.ts 的 BrainFileItem —— 这里原来写的是 `title`，组件读的是
  // `name`，于是文件名整列都是空的（渲染出来只剩一个删除叉），漏验了一整块。
  // **名字必须掺进真实的长条目**：手机端窄栏里"长到放不下的标题/路径"才是会撑破
  // 布局的那一类，清一色四个字的短名字什么都验不出来。
  ["/brain/files", { root: "~/brain", total: 5, files: [
    { path: "amazon/ads/negative.md", name: "否词护栏", category: "ads", size: 2048, mtime: 1755300000, summary: "低效搜索词批量否定" },
    { path: "amazon/ads/sp-structure-cold-start-playbook.md", name: "SP 广告投放结构与冷启动打法（美国站 2026 版）", category: "ads", size: 8192, mtime: 1755301000, summary: "冷启动分阶段预算与竞价" },
    { path: "amazon/listing/main-image.md", name: "主图合规", category: "listing", size: 1024, mtime: 1755310000, summary: "主图白底与占比要求" },
    { path: "amazon/policy/vat.md", name: "VAT 税务", category: "policy", size: 4096, mtime: 1755320000, summary: "欧洲站 VAT 申报" },
    { path: "amazon/policy/eu-vat-jct-registration-and-filing-checklist.md", name: "欧盟 VAT / 日本 JCT 注册与申报核对清单", category: "policy", size: 6144, mtime: 1755321000, summary: "跨站点税务注册与申报" },
  ] }],
  ["/brain/uploads", { uploads: [] }],
  // 与 brain_chat_service.chat_model_status 同形：home = 由知识库的家答，label 给人看
  ["/brain/chat/status", { configured: true, home: true, label: "IvyeaAgent 内置知识库", provider: "ivyea-agent",
                           model: "deepseek-v4-pro", mode: "native" }],
  ["/brain/overview", { ready: { db_ready: true, embed_ready: true, actions: [], hint: "" }, counts: {} }],
  // 服务器监控 / 资讯 / 分析工具：字段名照抄各自的 response model。
  // 这三个页面此前在验证台里整页崩溃 —— 那是 mock 缺字段，不是页面坏了；
  // 但也说明它们在真实降级场景下同样脆弱（见 CHANGELOG 的加固条目）。
  // AI 额度（components/quota）。照 2026-12-15 本机真跑的结果摆：Claude 是全局智能体在用、有额度；Antigravity
  // 周额度用完（以前它会霸着浮标）；DeepSeek 按量计费给余额和峰谷；Codex 登录失效、Grok 没登录（沉底）。
  // 账号是虚构的（真实账号是用户的私人邮箱）。时间按「现在」往后推，倒计时才是活的。
  ["/monitor/quota", () => {
    const now = Date.now() / 1000;
    const win = (key: string, label: string, used: number, inH: number, scope = "") =>
      ({ key, label, used_pct: used, left_pct: Math.round((100 - used) * 100) / 100, resets_at: now + inH * 3600, scope });
    return {
      providers: [
        { id: "claude", label: "Claude Code", status: "ok", plan: "Pro", account: "ab***@example.com", left_pct: 17, in_use: true,
          // ADR-0084 预估：照现在每小时 9% 的速度，会话窗口约 1.9 小时后用完（重置还要 2.6 小时）
          windows: [{ ...win("session", "当前会话（5 小时）", 83, 2.6), forecast: { rate_per_h: 9, exhaust_at: now + 1.9 * 3600, enough: false } },
                    { ...win("weekly", "本周（全部模型）", 56, 129, "全部模型"), forecast: { rate_per_h: 0.3, exhaust_at: now + 146 * 3600, enough: true } }],
          fetched_at: now - 420, took_ms: 4800 },
        { id: "codex", label: "Codex", status: "error", windows: [], left_pct: null, error_kind: "auth_expired",
          error: "Codex 的登录失效了", next_step: "在服务器终端运行 codex login 重新登录",
          raw: "failed to fetch codex rate limits: GET https://chatgpt.com/backend-api/wham/usage failed: 401 Unauthorized; content-type=application/json; body={\"error\":{\"message\":\"Could not parse your authentication token. Please try signing in again.\"}}",
          fetched_at: now - 420, took_ms: 2700 },
        { id: "antigravity", label: "Antigravity", status: "ok", plan: "", account: "", left_pct: 0,
          windows: [win("weekly:gemini models", "本周 · Gemini Models", 100, 9.4, "Gemini 4 Hydrogen")],
          fetched_at: now - 420, took_ms: 5700 },
        { id: "grok", label: "Grok", status: "error", windows: [], left_pct: null, error_kind: "not_logged_in",
          error: "Grok 没登录", next_step: "在服务器终端运行 grok login", raw: "Authentication required",
          fetched_at: now - 420, took_ms: 8300 },
        // 与 quota/providers/deepseek.py 同形（余额是数字、峰谷表照官方定价页）
        { id: "deepseek", label: "DeepSeek", status: "no_quota", plan: "按量计费", windows: [], left_pct: null,
          balance: [{ currency: "CNY", total: 3.4, granted: 0, topped_up: 3.4 }], balance_ok: true,
          tariff: { tz_offset_h: 8, tz_label: "北京时间", weekdays: [0, 1, 2, 3, 4], peak: [[540, 720], [840, 1080]],
                    peak_label: "高峰", off_label: "空闲", off_note: "半价",
                    note: "北京时间工作日 9–12 点、14–18 点是高峰，其余时间（含周末）空闲、半价。法定节假日全天也是空闲价，这里没排节假日。" },
          fetched_at: now - 420, took_ms: 600 },
        // 没装的不显示
        { id: "nowhere", label: "Nowhere", status: "error", windows: [], left_pct: null, error_kind: "not_installed",
          error: "本机没装 Nowhere", fetched_at: now - 420, took_ms: 1 },
      ],
      refreshed_at: now - 420, next_at: now + 23 * 60, auto: true, thresholds: [20, 10, 5], interval_min: [20, 40],
      low: [{ provider: "claude", key: "session", threshold: 20 }],
    };
  }],
  ["/monitor/snapshot", {
    cpu: { percent: 12.5, count: 2, load_1m: 0.4, load_5m: 0.3, load_15m: 0.2 },
    memory: { total: 3999997952, used: 2200000000, available: 1700000000, percent: 55.1, percent_used_raw: 58.2 },
    disk: { mount: "/", fstype: "ext4", status: "ok", total: 52000000000, used: 31000000000,
            free: 21000000000, percent: 59.6, total_hardware: 53687091200, percent_hardware: 57.7 },
    disk_scope: "local", disk_scan_failed: false,
    disks: [
      { mount: "/", fstype: "ext4", status: "ok", total: 52000000000, used: 31000000000,
        free: 21000000000, percent: 59.6, total_hardware: 53687091200, percent_hardware: 57.7 },
      { mount: "/data", fstype: "xfs", status: "low_space", total: 100000000000, used: 94000000000,
        free: 6000000000, percent: 94, total_hardware: 100000000000, percent_hardware: 94 },
      { mount: "/media/archive", fstype: "ext4", status: "unmounted", total: null, used: null,
        free: null, percent: null, total_hardware: null, percent_hardware: null },
    ],
    network: { bytes_sent_total: 12000000, bytes_recv_total: 34000000,
               bytes_sent_rate: 1200, bytes_recv_rate: 3400, interface: "eth0" },
    uptime_seconds: 864000,
  }],
  ["/monitor/services", []],
  ["/monitor/processes", []],
  ["/monitor/logs", { lines: [] }],
  // Token 统计面板。**数据是真机 /api/monitor/token-usage 的真实快照**，不是编的：
  // 这一屏要验的恰恰是量级关系（缓存占了 99%，总计必然远大于输入+输出），
  // 随手编一组"好看"的数只会把口径 bug 验没了。
  ["/monitor/token-usage", {
    "totals": {
      "sessions": 2036,
      "input_tokens": 2415083805,
      "output_tokens": 126179342,
      "cache_read_tokens": 35334591515,
      "cache_write_tokens": 635824502,
      "total_tokens": 38511679164,
      "cost_usd": 27240.7241
    },
    "daily": [
      {"day": "2026-08-21", "sessions": 6, "input_tokens": 5902, "output_tokens": 2373095, "cache_read_tokens": 746586632, "cache_write_tokens": 5336637, "total_tokens": 754302266, "cost_usd": 543.0976},
      {"day": "2026-08-20", "sessions": 4, "input_tokens": 22214, "output_tokens": 885569, "cache_read_tokens": 327830563, "cache_write_tokens": 1697365, "total_tokens": 330435711, "cost_usd": 237.9137},
      {"day": "2026-08-19", "sessions": 1, "input_tokens": 1016, "output_tokens": 306921, "cache_read_tokens": 127520185, "cache_write_tokens": 729204, "total_tokens": 128557326, "cost_usd": 92.5613},
      {"day": "2026-08-18", "sessions": 6, "input_tokens": 106483, "output_tokens": 1678110, "cache_read_tokens": 1024843147, "cache_write_tokens": 5791556, "total_tokens": 1032419296, "cost_usd": 743.3419},
      {"day": "2026-08-17", "sessions": 1, "input_tokens": 670, "output_tokens": 377509, "cache_read_tokens": 41812978, "cache_write_tokens": 1261216, "total_tokens": 43452373, "cost_usd": 31.2857},
      {"day": "2026-08-16", "sessions": 6, "input_tokens": 73525, "output_tokens": 1949377, "cache_read_tokens": 981840601, "cache_write_tokens": 4567539, "total_tokens": 988431042, "cost_usd": 711.6704},
      {"day": "2026-08-15", "sessions": 2, "input_tokens": 1488, "output_tokens": 657583, "cache_read_tokens": 140928349, "cache_write_tokens": 2109447, "total_tokens": 143696867, "cost_usd": 103.4617},
      {"day": "2026-08-14", "sessions": 1, "input_tokens": 1260, "output_tokens": 427344, "cache_read_tokens": 182176767, "cache_write_tokens": 958079, "total_tokens": 183563450, "cost_usd": 132.1657},
      {"day": "2026-08-13", "sessions": 1, "input_tokens": 81840, "output_tokens": 837736, "cache_read_tokens": 412802027, "cache_write_tokens": 3694725, "total_tokens": 417416328, "cost_usd": 300.5398},
      {"day": "2026-08-12", "sessions": 1, "input_tokens": 81155, "output_tokens": 628242, "cache_read_tokens": 207330536, "cache_write_tokens": 2225344, "total_tokens": 210265277, "cost_usd": 151.391},
      {"day": "2026-08-11", "sessions": 1, "input_tokens": 81155, "output_tokens": 628242, "cache_read_tokens": 207330536, "cache_write_tokens": 2225344, "total_tokens": 210265277, "cost_usd": 151.391},
      {"day": "2026-08-10", "sessions": 4, "input_tokens": 425, "output_tokens": 112057, "cache_read_tokens": 10971154, "cache_write_tokens": 827631, "total_tokens": 11911267, "cost_usd": 8.5761},
      {"day": "2026-08-09", "sessions": 1, "input_tokens": 663, "output_tokens": 25698, "cache_read_tokens": 2494257, "cache_write_tokens": 115923, "total_tokens": 2636541, "cost_usd": 1.8983},
      {"day": "2026-08-08", "sessions": 1, "input_tokens": 4431, "output_tokens": 1925938, "cache_read_tokens": 1036208062, "cache_write_tokens": 14692718, "total_tokens": 1052831149, "cost_usd": 758.0384},
      {"day": "2026-08-07", "sessions": 3, "input_tokens": 18125, "output_tokens": 44118, "cache_read_tokens": 20396244, "cache_write_tokens": 1209677, "total_tokens": 21668164, "cost_usd": 15.6011},
      {"day": "2026-08-06", "sessions": 11, "input_tokens": 341802, "output_tokens": 807605, "cache_read_tokens": 260464933, "cache_write_tokens": 3210300, "total_tokens": 264824640, "cost_usd": 190.6737},
      {"day": "2026-08-05", "sessions": 14, "input_tokens": 266170, "output_tokens": 963489, "cache_read_tokens": 415717261, "cache_write_tokens": 4933958, "total_tokens": 421880878, "cost_usd": 303.7542},
      {"day": "2026-08-04", "sessions": 12, "input_tokens": 109904, "output_tokens": 604043, "cache_read_tokens": 287351952, "cache_write_tokens": 1338776, "total_tokens": 289404675, "cost_usd": 208.3714},
      {"day": "2026-08-03", "sessions": 13, "input_tokens": 192236, "output_tokens": 254052, "cache_read_tokens": 14644453, "cache_write_tokens": 565375, "total_tokens": 15656116, "cost_usd": 11.2724},
      {"day": "2026-08-02", "sessions": 2, "input_tokens": 16414, "output_tokens": 309374, "cache_read_tokens": 109430411, "cache_write_tokens": 616956, "total_tokens": 110373155, "cost_usd": 79.4687},
      {"day": "2026-08-01", "sessions": 3, "input_tokens": 49039, "output_tokens": 761233, "cache_read_tokens": 315627623, "cache_write_tokens": 1430191, "total_tokens": 317868086, "cost_usd": 228.865},
      {"day": "2026-07-31", "sessions": 6, "input_tokens": 142913, "output_tokens": 792344, "cache_read_tokens": 362339458, "cache_write_tokens": 2467060, "total_tokens": 365741775, "cost_usd": 263.3341},
      {"day": "2026-07-30", "sessions": 7, "input_tokens": 172742, "output_tokens": 56936, "cache_read_tokens": 9773963, "cache_write_tokens": 748844, "total_tokens": 10752485, "cost_usd": 7.7418},
      {"day": "2026-07-29", "sessions": 6, "input_tokens": 182339, "output_tokens": 338999, "cache_read_tokens": 122339600, "cache_write_tokens": 693234, "total_tokens": 123554172, "cost_usd": 88.959},
      {"day": "2026-07-28", "sessions": 8, "input_tokens": 308197, "output_tokens": 636543, "cache_read_tokens": 246393015, "cache_write_tokens": 4504724, "total_tokens": 251842479, "cost_usd": 181.3266},
      {"day": "2026-07-27", "sessions": 6, "input_tokens": 95979, "output_tokens": 1188015, "cache_read_tokens": 294188475, "cache_write_tokens": 5447559, "total_tokens": 300920028, "cost_usd": 216.6624},
      {"day": "2026-07-26", "sessions": 7, "input_tokens": 21685, "output_tokens": 604032, "cache_read_tokens": 76034342, "cache_write_tokens": 1902635, "total_tokens": 78562694, "cost_usd": 56.5651},
      {"day": "2026-07-25", "sessions": 6, "input_tokens": 66, "output_tokens": 17482, "cache_read_tokens": 1144435, "cache_write_tokens": 362498, "total_tokens": 1524481, "cost_usd": 1.0976},
      {"day": "2026-07-24", "sessions": 6, "input_tokens": 77106, "output_tokens": 302372, "cache_read_tokens": 32595736, "cache_write_tokens": 1265007, "total_tokens": 34240221, "cost_usd": 24.653},
      {"day": "2026-07-23", "sessions": 10, "input_tokens": 261374, "output_tokens": 986833, "cache_read_tokens": 202651166, "cache_write_tokens": 23120240, "total_tokens": 227019613, "cost_usd": 163.4541},
      {"day": "2026-07-22", "sessions": 6, "input_tokens": 159336, "output_tokens": 853679, "cache_read_tokens": 118475130, "cache_write_tokens": 2610592, "total_tokens": 122098737, "cost_usd": 87.9111},
      {"day": "2026-07-21", "sessions": 6, "input_tokens": 142258, "output_tokens": 354034, "cache_read_tokens": 59459568, "cache_write_tokens": 774110, "total_tokens": 60729970, "cost_usd": 43.7256},
      {"day": "2026-07-20", "sessions": 7, "input_tokens": 194573, "output_tokens": 2829110, "cache_read_tokens": 967371197, "cache_write_tokens": 14192691, "total_tokens": 984587571, "cost_usd": 708.9031},
      {"day": "2026-07-19", "sessions": 3, "input_tokens": 13939, "output_tokens": 970068, "cache_read_tokens": 139799764, "cache_write_tokens": 3913934, "total_tokens": 144697705, "cost_usd": 104.1823},
      {"day": "2026-07-18", "sessions": 4, "input_tokens": 36762, "output_tokens": 264428, "cache_read_tokens": 23117686, "cache_write_tokens": 1089380, "total_tokens": 24508256, "cost_usd": 17.6459},
      {"day": "2026-07-17", "sessions": 5, "input_tokens": 207710, "output_tokens": 184121, "cache_read_tokens": 13358555, "cache_write_tokens": 787604, "total_tokens": 14537990, "cost_usd": 10.4674},
      {"day": "2026-07-16", "sessions": 7, "input_tokens": 438447, "output_tokens": 624964, "cache_read_tokens": 85941267, "cache_write_tokens": 2349207, "total_tokens": 89353885, "cost_usd": 64.3348},
      {"day": "2026-07-15", "sessions": 3, "input_tokens": 41174, "output_tokens": 237225, "cache_read_tokens": 24613525, "cache_write_tokens": 604334, "total_tokens": 25496258, "cost_usd": 18.3573},
      {"day": "2026-07-14", "sessions": 7, "input_tokens": 155661, "output_tokens": 1568661, "cache_read_tokens": 349715616, "cache_write_tokens": 5362418, "total_tokens": 356802356, "cost_usd": 256.8977},
      {"day": "2026-07-13", "sessions": 16, "input_tokens": 148779, "output_tokens": 1376381, "cache_read_tokens": 427989275, "cache_write_tokens": 7377307, "total_tokens": 436891742, "cost_usd": 314.5621},
      {"day": "2026-07-12", "sessions": 4, "input_tokens": 4, "output_tokens": 6276, "cache_read_tokens": 14752, "cache_write_tokens": 29526, "total_tokens": 50558, "cost_usd": 0.0364},
      {"day": "2026-07-11", "sessions": 6, "input_tokens": 24373, "output_tokens": 18649, "cache_read_tokens": 2963078, "cache_write_tokens": 313649, "total_tokens": 3319749, "cost_usd": 2.3902},
      {"day": "2026-07-10", "sessions": 5, "input_tokens": 55258, "output_tokens": 926668, "cache_read_tokens": 256464432, "cache_write_tokens": 5889888, "total_tokens": 263336246, "cost_usd": 189.6021},
      {"day": "2026-07-09", "sessions": 4, "input_tokens": 49097, "output_tokens": 357156, "cache_read_tokens": 47528929, "cache_write_tokens": 709513, "total_tokens": 48644695, "cost_usd": 35.0242},
      {"day": "2026-07-08", "sessions": 8, "input_tokens": 212366, "output_tokens": 29647, "cache_read_tokens": 2105088, "cache_write_tokens": 0, "total_tokens": 2347101, "cost_usd": 1.6899},
      {"day": "2026-07-07", "sessions": 2, "input_tokens": 47030, "output_tokens": 178504, "cache_read_tokens": 13445402, "cache_write_tokens": 509392, "total_tokens": 14180328, "cost_usd": 10.2098},
      {"day": "2026-07-06", "sessions": 7, "input_tokens": 91587452, "output_tokens": 199602, "cache_read_tokens": 1306752, "cache_write_tokens": 0, "total_tokens": 93093806, "cost_usd": 67.0275},
      {"day": "2026-07-05", "sessions": 14, "input_tokens": 49814735, "output_tokens": 3618542, "cache_read_tokens": 924951516, "cache_write_tokens": 15816473, "total_tokens": 994201266, "cost_usd": 715.8249},
      {"day": "2026-07-04", "sessions": 5, "input_tokens": 241421, "output_tokens": 2120323, "cache_read_tokens": 579568550, "cache_write_tokens": 11950190, "total_tokens": 593880484, "cost_usd": 427.5939},
      {"day": "2026-07-03", "sessions": 6, "input_tokens": 133607, "output_tokens": 73661, "cache_read_tokens": 5554703, "cache_write_tokens": 508236, "total_tokens": 6270207, "cost_usd": 4.5145},
      {"day": "2026-07-02", "sessions": 2, "input_tokens": 276572, "output_tokens": 3940264, "cache_read_tokens": 1498044968, "cache_write_tokens": 15395562, "total_tokens": 1517657366, "cost_usd": 1092.7133},
      {"day": "2026-07-01", "sessions": 4, "input_tokens": 164647, "output_tokens": 818319, "cache_read_tokens": 167568731, "cache_write_tokens": 3055993, "total_tokens": 171607690, "cost_usd": 123.5575},
      {"day": "2026-06-30", "sessions": 4, "input_tokens": 102807281, "output_tokens": 883176, "cache_read_tokens": 177902738, "cache_write_tokens": 1319568, "total_tokens": 282912763, "cost_usd": 203.6972},
      {"day": "2026-06-29", "sessions": 6, "input_tokens": 167308921, "output_tokens": 3933450, "cache_read_tokens": 1410025200, "cache_write_tokens": 33390597, "total_tokens": 1614658168, "cost_usd": 1162.5539},
      {"day": "2026-06-28", "sessions": 2, "input_tokens": 95889737, "output_tokens": 157962, "cache_read_tokens": 0, "cache_write_tokens": 0, "total_tokens": 96047699, "cost_usd": 69.1543},
      {"day": "2026-06-27", "sessions": 3, "input_tokens": 239924, "output_tokens": 3606417, "cache_read_tokens": 1409690352, "cache_write_tokens": 33390597, "total_tokens": 1446927290, "cost_usd": 1041.7876},
      {"day": "2026-06-26", "sessions": 2, "input_tokens": 193580, "output_tokens": 3049396, "cache_read_tokens": 1244972286, "cache_write_tokens": 26155049, "total_tokens": 1274370311, "cost_usd": 917.5466},
      {"day": "2026-06-25", "sessions": 7, "input_tokens": 461132, "output_tokens": 2757623, "cache_read_tokens": 1086632464, "cache_write_tokens": 15778519, "total_tokens": 1105629738, "cost_usd": 796.0534},
      {"day": "2026-06-24", "sessions": 11, "input_tokens": 449352757, "output_tokens": 2056216, "cache_read_tokens": 93436402, "cache_write_tokens": 954113, "total_tokens": 545799488, "cost_usd": 392.9756},
      {"day": "2026-06-23", "sessions": 3, "input_tokens": 402766075, "output_tokens": 1219585, "cache_read_tokens": 787200, "cache_write_tokens": 0, "total_tokens": 404772860, "cost_usd": 291.4365},
      {"day": "2026-06-22", "sessions": 5, "input_tokens": 209587510, "output_tokens": 644687, "cache_read_tokens": 377856, "cache_write_tokens": 0, "total_tokens": 210610053, "cost_usd": 151.6392},
      {"day": "2026-06-21", "sessions": 5, "input_tokens": 129112411, "output_tokens": 426453, "cache_read_tokens": 1396736, "cache_write_tokens": 0, "total_tokens": 130935600, "cost_usd": 94.2736},
      {"day": "2026-06-20", "sessions": 6, "input_tokens": 88203900, "output_tokens": 309256, "cache_read_tokens": 1742720, "cache_write_tokens": 0, "total_tokens": 90255876, "cost_usd": 64.9842},
      {"day": "2026-06-19", "sessions": 5, "input_tokens": 35989482, "output_tokens": 132437, "cache_read_tokens": 1467776, "cache_write_tokens": 0, "total_tokens": 37589695, "cost_usd": 27.0646},
      {"day": "2026-06-18", "sessions": 4, "input_tokens": 17140450, "output_tokens": 1150060, "cache_read_tokens": 379549888, "cache_write_tokens": 18176061, "total_tokens": 416016459, "cost_usd": 299.5319},
      {"day": "2026-06-17", "sessions": 4, "input_tokens": 149752, "output_tokens": 194319, "cache_read_tokens": 8216235, "cache_write_tokens": 701575, "total_tokens": 9261881, "cost_usd": 6.6686},
      {"day": "2026-06-16", "sessions": 8, "input_tokens": 771472, "output_tokens": 5367357, "cache_read_tokens": 1872320655, "cache_write_tokens": 50567863, "total_tokens": 1929027347, "cost_usd": 1388.8997},
      {"day": "2026-06-15", "sessions": 13, "input_tokens": 911042, "output_tokens": 4497387, "cache_read_tokens": 1449900531, "cache_write_tokens": 43192443, "total_tokens": 1498501403, "cost_usd": 1078.921},
      {"day": "2026-06-14", "sessions": 6, "input_tokens": 356481, "output_tokens": 3562712, "cache_read_tokens": 1289174243, "cache_write_tokens": 37973883, "total_tokens": 1331067319, "cost_usd": 958.3685},
      {"day": "2026-06-13", "sessions": 5, "input_tokens": 103792, "output_tokens": 29006, "cache_read_tokens": 1332096, "cache_write_tokens": 0, "total_tokens": 1464894, "cost_usd": 1.0547},
      {"day": "2026-06-12", "sessions": 9, "input_tokens": 480109, "output_tokens": 3256167, "cache_read_tokens": 1123343307, "cache_write_tokens": 29869653, "total_tokens": 1156949236, "cost_usd": 833.0034},
      {"day": "2026-06-11", "sessions": 8, "input_tokens": 350732, "output_tokens": 2259949, "cache_read_tokens": 755845297, "cache_write_tokens": 13941447, "total_tokens": 772397425, "cost_usd": 556.1261},
      {"day": "2026-06-10", "sessions": 10, "input_tokens": 53954730, "output_tokens": 1254984, "cache_read_tokens": 314478839, "cache_write_tokens": 2020674, "total_tokens": 371709227, "cost_usd": 267.6306},
      {"day": "2026-06-09", "sessions": 9, "input_tokens": 5669725, "output_tokens": 104550, "cache_read_tokens": 2990303, "cache_write_tokens": 0, "total_tokens": 8764578, "cost_usd": 6.3105},
      {"day": "2026-06-08", "sessions": 8, "input_tokens": 1287642, "output_tokens": 4475815, "cache_read_tokens": 1736636825, "cache_write_tokens": 16174575, "total_tokens": 1758574857, "cost_usd": 1266.1739},
      {"day": "2026-06-07", "sessions": 19, "input_tokens": 419781, "output_tokens": 164311, "cache_read_tokens": 6428708, "cache_write_tokens": 163250, "total_tokens": 7176050, "cost_usd": 5.1668},
      {"day": "2026-06-06", "sessions": 17, "input_tokens": 371252, "output_tokens": 56611, "cache_read_tokens": 2942754, "cache_write_tokens": 28945, "total_tokens": 3399562, "cost_usd": 2.4477},
      {"day": "2026-06-05", "sessions": 14, "input_tokens": 653687, "output_tokens": 2792229, "cache_read_tokens": 783244527, "cache_write_tokens": 7913243, "total_tokens": 794603686, "cost_usd": 572.1147},
      {"day": "2026-06-04", "sessions": 24, "input_tokens": 465139, "output_tokens": 1864967, "cache_read_tokens": 473277670, "cache_write_tokens": 9084227, "total_tokens": 484692003, "cost_usd": 348.9782},
      {"day": "2026-06-03", "sessions": 23, "input_tokens": 426152, "output_tokens": 2020675, "cache_read_tokens": 631656129, "cache_write_tokens": 5961885, "total_tokens": 640064841, "cost_usd": 460.8467},
      {"day": "2026-06-02", "sessions": 27, "input_tokens": 84053, "output_tokens": 1926, "cache_read_tokens": 261723, "cache_write_tokens": 45631, "total_tokens": 393333, "cost_usd": 0.2832},
      {"day": "2026-06-01", "sessions": 17, "input_tokens": 364337, "output_tokens": 1261156, "cache_read_tokens": 239051141, "cache_write_tokens": 9557474, "total_tokens": 250234108, "cost_usd": 180.1686},
      {"day": "2026-05-31", "sessions": 6, "input_tokens": 74964, "output_tokens": 1008891, "cache_read_tokens": 319722254, "cache_write_tokens": 7207799, "total_tokens": 328013908, "cost_usd": 236.17},
      {"day": "2026-05-30", "sessions": 10, "input_tokens": 297844, "output_tokens": 5795574, "cache_read_tokens": 52497842, "cache_write_tokens": 17715191, "total_tokens": 76306451, "cost_usd": 54.9406},
      {"day": "2026-05-29", "sessions": 13, "input_tokens": 228582, "output_tokens": 4154977, "cache_read_tokens": 384966492, "cache_write_tokens": 14957209, "total_tokens": 404307260, "cost_usd": 291.1012},
      {"day": "2026-05-28", "sessions": 4, "input_tokens": 257677, "output_tokens": 33319, "cache_read_tokens": 604608, "cache_write_tokens": 0, "total_tokens": 895604, "cost_usd": 0.6448},
      {"day": "2026-05-27", "sessions": 5, "input_tokens": 1997027, "output_tokens": 114602, "cache_read_tokens": 82279552, "cache_write_tokens": 0, "total_tokens": 84391181, "cost_usd": 60.7617},
      {"day": "2026-05-26", "sessions": 13, "input_tokens": 1125266, "output_tokens": 2406112, "cache_read_tokens": 701572080, "cache_write_tokens": 14695463, "total_tokens": 719798921, "cost_usd": 518.2552},
      {"day": "2026-05-25", "sessions": 5, "input_tokens": 1004207, "output_tokens": 41855, "cache_read_tokens": 2095104, "cache_write_tokens": 0, "total_tokens": 3141166, "cost_usd": 2.2616},
      {"day": "2026-05-24", "sessions": 5, "input_tokens": 153570, "output_tokens": 1559307, "cache_read_tokens": 176689714, "cache_write_tokens": 4154175, "total_tokens": 182556766, "cost_usd": 131.4409},
      {"day": "2026-05-23", "sessions": 11, "input_tokens": 359036, "output_tokens": 663234, "cache_read_tokens": 50513055, "cache_write_tokens": 1820526, "total_tokens": 53355851, "cost_usd": 38.4162}
    ],
    "weekly": [
      {
        "week": "2026-W33",
        "sessions": 14,
        "input_tokens": 121977,
        "output_tokens": 4037304,
        "cache_read_tokens": 1661931656,
        "cache_write_tokens": 12042418,
        "total_tokens": 1678133355,
        "cost_usd": 1003.1438
      },
      {
        "week": "2026-W32",
        "sessions": 19,
        "input_tokens": 330249,
        "output_tokens": 8157921,
        "cache_read_tokens": 3635834593,
        "cache_write_tokens": 27544531,
        "total_tokens": 3671867294,
        "cost_usd": 2195.2972
      },
      {
        "week": "2026-W31",
        "sessions": 62,
        "input_tokens": 1035853,
        "output_tokens": 5048994,
        "cache_read_tokens": 2183986936,
        "cache_write_tokens": 28001637,
        "total_tokens": 2218073420,
        "cost_usd": 1349.014
      },
      {
        "week": "2026-W30",
        "sessions": 110,
        "input_tokens": 2587335,
        "output_tokens": 6937470,
        "cache_read_tokens": 2326010445,
        "cache_write_tokens": 26009907,
        "total_tokens": 2361545157,
        "cost_usd": 1470.8641
      }
    ],
    "monthly": [
      {
        "month": "2026-08",
        "sessions": 124,
        "input_tokens": 2001314,
        "output_tokens": 18901910,
        "cache_read_tokens": 8056500927,
        "cache_write_tokens": 71819785,
        "total_tokens": 8149223936,
        "cost_usd": 4897.7832
      },
      {
        "month": "2026-07",
        "sessions": 477,
        "input_tokens": 262579055,
        "output_tokens": 30695423,
        "cache_read_tokens": 7941615051,
        "cache_write_tokens": 143180609,
        "total_tokens": 8378070138,
        "cost_usd": 7504.5993
      },
      {
        "month": "2026-06",
        "sessions": 519,
        "input_tokens": 1806827837,
        "output_tokens": 55126096,
        "cache_read_tokens": 16602722047,
        "cache_write_tokens": 356361272,
        "total_tokens": 18821037252,
        "cost_usd": 12272.4768
      },
      {
        "month": "2026-05",
        "sessions": 739,
        "input_tokens": 275558827,
        "output_tokens": 20200009,
        "cache_read_tokens": 2458477544,
        "cache_write_tokens": 64462836,
        "total_tokens": 2818699216,
        "cost_usd": 2391.3362
      }
    ],
    "models": [
      {
        "model": "claude-opus-4-8",
        "sessions": 49,
        "total_tokens": 15350110742,
        "cost_usd": 10998.7078
      },
      {
        "model": "claude-opus-5",
        "sessions": 57,
        "total_tokens": 9766636384,
        "cost_usd": 5978.7952
      },
      {
        "model": "claude-code",
        "sessions": 7,
        "total_tokens": 5511397017,
        "cost_usd": 735.4627
      },
      {
        "model": "gpt-5.5",
        "sessions": 282,
        "total_tokens": 2578600314,
        "cost_usd": 4525.4664
      },
      {
        "model": "claude-fable-5",
        "sessions": 13,
        "total_tokens": 2186249495,
        "cost_usd": 3116.5281
      },
      {
        "model": "claude-opus-4-7",
        "sessions": 87,
        "total_tokens": 1024330898,
        "cost_usd": 1234.1318
      }
    ],
    "agents": [
      {
        "sessions": 140,
        "input_tokens": 4668048,
        "output_tokens": 109288627,
        "cache_read_tokens": 33943066040,
        "cache_write_tokens": 631912029,
        "total_tokens": 34688934744,
        "cost_usd": 21921.9762,
        "credits": 0.0,
        "agent": "Claude Code",
        "sources": [
          "Claude Code"
        ]
      },
      {
        "sessions": 59,
        "input_tokens": 2117096535,
        "output_tokens": 5872918,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 2122969453,
        "cost_usd": 4292.9225,
        "credits": 0.0,
        "agent": "Codex",
        "sources": [
          "Codex"
        ]
      },
      {
        "sessions": 1805,
        "input_tokens": 290156787,
        "output_tokens": 10888150,
        "cache_read_tokens": 1387072739,
        "cache_write_tokens": 3912473,
        "total_tokens": 1692030149,
        "cost_usd": 1023.1785,
        "credits": 0.0,
        "agent": "Hermes",
        "sources": [
          "Hermes/Feishu Codex Relay",
          "Hermes/cli",
          "Hermes/cron",
          "Hermes/feishu"
        ]
      },
      {
        "sessions": 4,
        "input_tokens": 94005,
        "output_tokens": 83416,
        "cache_read_tokens": 4452736,
        "cache_write_tokens": 0,
        "total_tokens": 4630157,
        "cost_usd": 0.2374,
        "credits": 0.0,
        "agent": "DeepSeek Harness",
        "sources": [
          "DeepSeek Harness"
        ]
      },
      {
        "sessions": 26,
        "input_tokens": 3056966,
        "output_tokens": 46231,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 3103197,
        "cost_usd": 2.3978,
        "credits": 0.0,
        "agent": "Ivyea Agent",
        "sources": [
          "Ivyea Agent"
        ]
      },
      {
        "sessions": 2,
        "input_tokens": 11464,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 11464,
        "cost_usd": 0.0115,
        "credits": 0.128151,
        "agent": "Kiro",
        "sources": [
          "Kiro CLI estimate"
        ]
      }
    ],
    "today_agents": [
      {
        "sessions": 3,
        "input_tokens": 1582,
        "output_tokens": 789975,
        "cache_read_tokens": 139934767,
        "cache_write_tokens": 2563077,
        "total_tokens": 143289401,
        "cost_usd": 105.7439,
        "credits": 0.0,
        "agent": "Claude Code",
        "sources": [
          "Claude Code"
        ]
      }
    ],
    "coverage": [
      {
        "source": "Hermes",
        "path": "/root/.hermes/state.db",
        "status": "included",
        "sessions": 1783,
        "total_tokens": 1681975008,
        "credits": 0.0
      },
      {
        "source": "Kiro Gateway",
        "path": "(unconfigured)",
        "status": "missing",
        "sessions": 0,
        "total_tokens": 0,
        "credits": 0.0
      },
      {
        "source": "Kiro CLI sessions",
        "path": "/root/.kiro/sessions/cli",
        "status": "estimated-from-context-usage",
        "sessions": 2,
        "total_tokens": 11464,
        "credits": 0.128151
      },
      {
        "source": "Codex",
        "path": "/root/.codex/state_5.sqlite",
        "status": "included",
        "sessions": 51,
        "total_tokens": 1092573972,
        "credits": 0.0
      },
      {
        "source": "Hermes/Feishu Codex Relay",
        "path": "/root/feishu-codex-relay/.codex-home/state_5.sqlite",
        "status": "included",
        "sessions": 22,
        "total_tokens": 10055141,
        "credits": 0.0
      },
      {
        "source": "Claude Code",
        "path": "/root/.claude/projects",
        "status": "included",
        "sessions": 76,
        "total_tokens": 10644841336,
        "credits": 0.0
      },
      {
        "source": "Ivyea Agent",
        "path": "/root/.ivyea/sessions",
        "status": "included",
        "sessions": 26,
        "total_tokens": 3103197,
        "credits": 0.0
      },
      {
        "source": "DeepSeek Harness",
        "path": "/root/.dsh/sessions",
        "status": "included",
        "sessions": 4,
        "total_tokens": 4630157,
        "credits": 0.0
      },
      {
        "source": "Claude Code (归档)",
        "path": "token_archive.sqlite3",
        "status": "from-archive",
        "sessions": 0,
        "total_tokens": 24044093408,
        "credits": 0
      },
      {
        "source": "Codex (归档)",
        "path": "token_archive.sqlite3",
        "status": "from-archive",
        "sessions": 0,
        "total_tokens": 1030395481,
        "credits": 0
      }
    ],
    "timezone": "Asia/Shanghai"
  }],
  ["/deep-analysis/history", { items: [] }],
  // ── 2026-11 整改：我的店铺·利润/库存、ASIN 详情、收件箱 ───────────────────
  // ?stale=1：装成领星连不上、退回旧缓存的样子。
  ["/store/inventory", () => {
    const stale = new URLSearchParams(location.search).get("stale") === "1";
    const mk = (i: number, o: Record<string, unknown>) => ({
      sid: 101, store: "Ivyea-US", currency: "USD", msku: `IV-LAMP-${i}`, asin: `B0DEMO000${i}`,
      name: ["折叠台灯 暖光", "桌面收纳盒 三层", "旅行收纳袋 6 件套", "硅胶厨房铲", "便携风扇 USB"][i % 5],
      image: "", fulfillable: 0, inbound: 0, reserved: 0, unsellable: 0, days_of_supply: null,
      daily_sales: null, cover_days: null, restock: null, excess: 0, age_181_365: 0, age_365_plus: 0,
      storage_next_month: 1.2, health: "", recommended_action: "", sell_through: null, status: "ok", dormant: false, ...o });
    return {
      rows: [
        mk(1, { fulfillable: 0, inbound: 0, status: "out", daily_sales: null }),
        mk(2, { fulfillable: 42, inbound: 0, days_of_supply: 6, daily_sales: 7, cover_days: 6, restock: 378, status: "low" }),
        mk(3, { fulfillable: 120, inbound: 200, days_of_supply: 30, daily_sales: 4, cover_days: 80, restock: 0, status: "ok" }),
        mk(4, { fulfillable: 900, days_of_supply: 300, daily_sales: 3, cover_days: 300, restock: 0, excess: 520,
                age_365_plus: 80, status: "excess", recommended_action: "Create removal order" }),
        mk(5, { store: "Ivyea-UK", currency: "GBP", sid: 102, fulfillable: 60, inbound: 30, days_of_supply: 15,
                daily_sales: 4, cover_days: 22.5, restock: 150, status: "ok" }),
        mk(6, { dormant: true, status: "out" }),
      ],
      stores: [
        { sid: 101, store: "Ivyea-US", currency: "USD", skus: 4, dormant: 1, out: 1, low: 1, excess: 1, storage_next_month: 38.4, synced_at: "2026-11-28T08:00:00+00:00" },
        { sid: 102, store: "Ivyea-UK", currency: "GBP", skus: 1, dormant: 0, out: 0, low: 0, excess: 0, storage_next_month: 6.1, synced_at: "2026-11-28T08:00:00+00:00" },
      ],
      summary: { skus: 5, out: 1, low: 1, excess: 1, restock_skus: 2, dormant: 1 },
      params: { target_days: 60, warn_days: 21 },
      synced_at: stale ? "2026-09-04T07:03:53+00:00" : "2026-11-28T08:00:00+00:00",
      stale: stale ? "令牌接口错误 2001013: app authentication failed" : "",
    };
  }],
  ["/store/profit", {
    rows: [
      { sid: 101, store: "Ivyea-US", currency: "USD", asin: "B0DEMO0004", sales: 820.5, ads_cost: 310.2, profit: -64.8, margin: -0.079, tacos: 0.378 },
      { sid: 101, store: "Ivyea-US", currency: "USD", asin: "B0DEMO0002", sales: 2410, ads_cost: 260, profit: 612.4, margin: 0.254, tacos: 0.108 },
      { sid: 102, store: "Ivyea-UK", currency: "GBP", asin: "B0DEMO0005", sales: 640, ads_cost: 88, profit: 141.2, margin: 0.221, tacos: 0.1375 },
    ],
    stores: [
      { sid: 101, store: "Ivyea-US", currency: "USD", asins: 2, sales: 3230.5, ads_cost: 570.2, profit: 547.6, margin: 0.1695, tacos: 0.1765, losing: 1, synced_at: "2026-11-28T08:00:00+00:00" },
      { sid: 102, store: "Ivyea-UK", currency: "GBP", asins: 1, sales: 640, ads_cost: 88, profit: 141.2, margin: 0.221, tacos: 0.1375, losing: 0, synced_at: "2026-11-28T08:00:00+00:00" },
    ],
    summary: { asins: 3, losing: 1, stores: 2 }, window: "近 7 天（不含今天）", days: 7, stale: "",
  }],
  // ── 经营分析：?bi=off（没开同步）/ ?bi=broken（领星连不上、仓库空）/ 默认有 30 天数据 ──
  ["/bi/status", () => {
    const mode = new URLSearchParams(location.search).get("bi") || "";
    const empty = mode === "off" || mode === "broken";
    return {
      enabled: mode !== "off", lingxing_configured: true, lingxing_enabled: true,
      connection: mode === "broken"
        ? { ok: false, error: "令牌接口错误 2001013: app authentication failed", checked_at: now / 1000,
            hint: "AppId / AppSecret 不对或已在领星后台被重置：到领星开放平台核对后，在「领星工具 → 配置」重新填写。" }
        : { ok: true, error: "", checked_at: now / 1000, hint: "" },
      currency: "CNY", targets:["USD","CNY","JPY","AUD"], backfill_days: 90,
      progress: { running: false, done: 0, total: 0, started_at: 0, finished_at: 0, last_error: "", trigger: "" },
      coverage: empty ? { stores: [], rows: 0, currency: "", last_error: null } : {
        stores: [{ sid: 101, first: "2026-08-31", last: "2026-11-28", days: 90, synced_at: now / 1000 },
                 { sid: 102, first: "2026-08-31", last: "2026-11-28", days: 90, synced_at: now / 1000 }],
        rows: 5400, currency: "CNY", last_error: null },
      stores: new URLSearchParams(location.search).get("multi") === "1" ? [
        { sid: 101, name: "Ivyea-US", country: "US", currency: "USD", group_name: "Ivyea", erp_name: "主账号" },
        { sid: 102, name: "Ivyea-CA", country: "CA", currency: "CAD", group_name: "Ivyea", erp_name: "主账号" },
        { sid: 103, name: "欧洲-UK", country: "UK", currency: "GBP", group_name: "欧洲", erp_name: "主账号" },
        { sid: 104, name: "欧洲-DE", country: "DE", currency: "EUR", group_name: "欧洲", erp_name: "主账号" },
        { sid: 100000201, name: "Northpeak-US", country: "US", currency: "USD", group_name: "Northpeak", erp_name: "二号公司" },
      ] : [{ sid: 101, name: "Ivyea-US", country: "US", currency: "USD" },
           { sid: 102, name: "Ivyea-UK", country: "UK", currency: "GBP" }],
    };
  }],
  ["/bi/sync", { ok: true }],
  ["/bi/overview", () => {
    const day = (i: number) => new Date(now - i * 86400000).toISOString().slice(0, 10);
    const mk = (amount: number, k = 1) => {
      const orders = Math.round(amount / 168), sessions = Math.round(orders / 0.11);
      const spend = amount * 0.14 * k, adSales = amount * 0.42, profit = amount * 0.19 * k;
      return { volume: orders + 3, order_items: orders, amount, net_amount: amount * 0.96, sessions_total: sessions,
        page_views_total: sessions * 1.6, impressions: sessions * 30, clicks: sessions * 0.4, spend, ad_sales_amount: adSales,
        ad_order_quantity: orders * 0.4, gross_profit: profit * 0.8, predict_gross_profit: profit, return_count: Math.round(orders * 0.03),
        aov: amount / Math.max(orders, 1), cvr: orders / Math.max(sessions, 1), ctr: 0.013, cpc: spend / Math.max(sessions * 0.4, 1),
        acos: spend / adSales, tacos: spend / amount, roas: adSales / spend, ad_order_share: 0.4,
        margin: profit / amount, settled_margin: profit * 0.8 / amount, refund_rate: 0.028, buy_box: 0.94 };
    };
    // ?bi=zero：同步开着但拉回来全是 0（生产上领星凭证失效时就是这样），比率类为 null
    const zero = new URLSearchParams(location.search).get("bi") === "zero";
    const series = Array.from({ length: 30 }, (_, i) => {
      const a = zero ? 0 : 9000 + Math.sin(i / 4) * 1400 + i * 60;
      // ?bi=neg：每 6 天有一天亏钱（订单毛利为负），验柱图的负值画法
      const neg = new URLSearchParams(location.search).get("bi") === "neg" && i % 6 === 2
        ? { predict_gross_profit: -a * 0.12, margin: -0.12 } : {};
      return { ...mk(a), ...neg, day: day(30 - i), complete: i < 29, synced_stores: i < 29 ? 2 : 1 };
    });
    const prevSeries = Array.from({ length: 30 }, (_, i) => ({ ...mk(8200 + Math.cos(i / 5) * 900), day: day(60 - i), complete: true, synced_stores: 2 }));
    const sum = (arr: any[]) => mk(arr.reduce((s, d) => s + d.amount, 0));
    const store = (sid: number, name: string, share: number, prevShare: number) => ({
      ...mk(series.reduce((s, d) => s + d.amount, 0) * share), sid, store: name, country: "",
      amount_prev: prevSeries.reduce((s, d) => s + d.amount, 0) * prevShare,
      amount_delta: 0, amount_change: share / prevShare - 1 });
    const asinRow = (asin: string, name: string, amount: number, delta: number) => ({
      ...mk(amount), sid: 101, store: "Ivyea-US", country: "US", asin, item_name: name, image: "",
      amount_prev: amount - delta, amount_delta: delta, amount_change: delta / (amount - delta) });
    if (zero) {
      const nul = (o: any) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === "number" && !Number.isFinite(v) ? null : v]));
      const zs = series.map(nul), zp = prevSeries.map((d) => nul({ ...mk(0), day: d.day, complete: true, synced_stores: 2 }));
      return { start: day(30), end: day(1), currency: "CNY", totals: nul(mk(0)), prev: { start: day(60), end: day(31), totals: nul(mk(0)), series: zp },
        series: zs, complete_days: 29, days: 30, stores: [{ ...nul(mk(0)), sid: 101, store: "Ivyea-US", country: "", amount_prev: 0, amount_delta: 0, amount_change: null }],
        movers: { up: [], down: [] } };
    }
    return {
      start: day(30), end: day(1), currency: "CNY", totals: sum(series),
      prev: { start: day(60), end: day(31), totals: sum(prevSeries), series: prevSeries },
      series, complete_days: 29, days: 30,
      stores: [store(101, "Ivyea-US", 0.72, 0.68), store(102, "Ivyea-UK", 0.28, 0.32)],
      movers: {
        up: [asinRow("B0DEMO0002", "旅行收纳袋 6 件套", 48200, 12800), asinRow("B0DEMO0003", "硅胶厨房铲", 21000, 5100)],
        down: [asinRow("B0DEMO0004", "便携风扇 USB", 9100, -7400), asinRow("B0DEMO0001", "折叠台灯 暖光", 33000, -2100)],
      },
    };
  }],
  ["/bi/table", (url: string) => {
    const p = new URLSearchParams(url.split("?")[1] || "");
    const dim = p.get("dim") || "asin";
    const base = (amount: number, k = 1) => {
      const orders = Math.round(amount / 168), sessions = Math.round(orders / 0.11), spend = amount * 0.14 * k;
      const profit = amount * (k > 1.5 ? -0.05 : 0.2);
      return { volume: orders, order_items: orders, amount, net_amount: amount, sessions_total: sessions, page_views_total: sessions * 1.6,
        impressions: 0, clicks: 0, spend, ad_sales_amount: amount * 0.4, ad_order_quantity: 0, gross_profit: profit, predict_gross_profit: profit,
        return_count: 2, aov: 168, cvr: 0.11, ctr: null, cpc: null, acos: spend / (amount * 0.4), tacos: spend / amount, roas: 2.8,
        ad_order_share: 0.4, margin: profit / amount, settled_margin: null, refund_rate: 0.03, buy_box: 0.95 };
    };
    const rows = dim === "store"
      ? [{ ...base(196000), sid: 101, store: "Ivyea-US", country: "US", amount_prev: 170000, amount_delta: 26000, amount_change: 0.153 },
         { ...base(76000), sid: 102, store: "Ivyea-UK", country: "UK", amount_prev: 80000, amount_delta: -4000, amount_change: -0.05 }]
      : [["B0DEMO0002", "旅行收纳袋 6 件套", 48200, 1], ["B0DEMO0001", "折叠台灯 暖光", 33000, 1],
         ["B0DEMO0003", "硅胶厨房铲", 21000, 1], ["B0DEMO0004", "便携风扇 USB", 9100, 2.2]].map(([asin, name, amt, k]) => ({
          ...base(amt as number, k as number), sid: 101, store: "Ivyea-US", country: "US", asin, parent_asin: asin,
          item_name: name, image: "", avg_star: 4.4, reviews_count: 812, cate_rank: 1820, afn_fulfillable_quantity: 320,
          available_days: 41, amount_prev: (amt as number) * 0.9, amount_delta: (amt as number) * 0.1, amount_change: 0.111 }));
    // ?bi=many：30 行、标题长度和真实 listing 一样长 —— 量「一屏能看几行」和长标题省略用
    if (new URLSearchParams(location.search).get("bi") === "many" && dim !== "store") {
      const names = ["Collapsible Silicone Food Storage Containers with Airtight Lids, 6 Pack", "折叠台灯 暖光 三档调光 USB 充电 护眼阅读灯",
        "Portable Neck Fan, Hands Free Bladeless Personal Fan, 4000mAh", "硅胶厨房铲 耐高温 不粘锅专用 一体成型 5 件套"];
      const many = Array.from({ length: 30 }, (_, i) => {
        const amt = Math.round(52000 / (1 + i * 0.35)); const asin = `B0DEMO${String(100 + i).padStart(4, "0")}`;
        return { ...base(amt, i % 7 === 6 ? 2.2 : 1), sid: 101 + (i % 3), store: ["欧洲-UK", "欧洲-DE", "日本-JP"][i % 3], country: ["UK", "DE", "JP"][i % 3],
          asin, parent_asin: asin, item_name: names[i % 4], image: "", avg_star: 4.4, reviews_count: 812, cate_rank: 1820,
          afn_fulfillable_quantity: 320 - i * 7, available_days: 41, amount_prev: amt * 0.9, amount_delta: amt * 0.1, amount_change: 0.111 };
      });
      return { dim, total: 30, rows: many, currency: "CNY", start: "", end: "" };
    }
    return { dim, total: rows.length, rows, currency: "CNY", start: "", end: "" };
  }],
  ["/inbox/read", { ok: true, added: 1 }],
  ["/inbox/read-all", { ok: true, added: 3 }],
  ["/inbox", {
    unread: 4, errors: {},
    items: [
      { id: "mail:m1", kind: "mail", level: "warn", title: "买家来信 · 产品问题：椅子到货一条腿弯了，要求换货",
        body: "还剩 5 小时回复 · 订单 112-1234567-7654321 · 草稿已写好", ts: now - 19 * 3600000,
        link: "/inbox?mail=m1", sticky: true, read: false },
      { id: "mail:m2", kind: "mail", level: "info", title: "买家来信 · 物流：问包裹什么时候到",
        body: "还剩 21 小时回复 · 订单 113-7654321-1234567", ts: now - 3 * 3600000,
        link: "/inbox?mail=m2", sticky: true, read: false },
      { id: "conn:lingxing:x", kind: "connection", level: "crit", title: "领星连不上",
        body: "令牌接口错误 2001013: app authentication failed。AppId / AppSecret 不对或已在领星后台被重置：到领星开放平台核对后，在「领星工具 → 配置」重新填写。",
        ts: now - 600000, link: "/store?panel=config", sticky: true, read: false },
      { id: "ticket:t1", kind: "ticket", level: "warn", title: "工单等你确认：否词(加否定关键词) · 低质流量词",
        body: "该词 ACOS 90% 纯烧钱，否定", ts: now - 3600000, link: "/store?tab=tickets&source=api&focus=t1", sticky: true, read: false },
      { id: "alert:1", kind: "alert", level: "warn", title: "自有 折叠台灯 · 大类排名变了", body: "1820 → 2540（US）",
        ts: now - 7200000, link: "/asin/B0DEMO0001?marketplace=US", read: false },
      // 额度提醒：形状照 quota.service.inbox_items（剩 17% → 落在 20% 档）
      { id: "quota:claude:session:556000:20", kind: "quota", level: "warn", title: "Claude Code 当前会话（5 小时）额度只剩 17%",
        body: "约 2 小时 35 分后重置（12-10 01:30）。", ts: now - 420000, link: "/servmon#quota", sticky: false, read: false },
      { id: "run:1", kind: "schedule", level: "info", title: "定时任务「每日广告巡检」跑完了",
        body: "3 个活动 ACOS 超目标，建议降低 2 个关键词竞价。", ts: now - 86400000, link: "/schedules", read: false },
      { id: "alert:2", kind: "alert", level: "info", title: "竞品 B0DEMO0009 · 价格变了", body: "29.99 → 24.99（US）",
        ts: now - 2 * 86400000, link: "/asin/B0DEMO0009?marketplace=US", read: true },
    ],
  }],
  ["/asin/", () => {
    const hist = Array.from({ length: 30 }, (_, i) => ({
      ts: now - (29 - i) * 86400000, marketplace: "US", data_source: "sorftime",
      price: i < 20 ? 29.99 : 24.99, bsr: 1800 + Math.round(Math.sin(i / 3) * 300) + i * 10,
      est_sales: 480 + Math.round(Math.cos(i / 4) * 60), rating: 4.3, review_count: 2010 + i,
    }));
    return {
      asin: "B0DEMO0001", marketplace: "US", errors: {},
      monitor: {
        watch: [{ id: "w1", asin: "B0DEMO0001", marketplace: "US", data_source: "sorftime", kind: "own", label: "折叠台灯", ts: now }],
        history: hist,
        latest: { ts: now, marketplace: "US", data_source: "sorftime", metrics: {
          brand: "Ivyea Home", image: "", price: 24.99, bsr: 2140, bsr_category: "Home & Kitchen",
          sub_category: "Desk Lamps", sub_rank: 38, est_sales: 512, rating: 4.3, review_count: 2039, variations: 3 } },
        changes: [
          { ts: now - 9 * 86400000, metric: "price", from: 29.99, to: 24.99 },
          { ts: now - 2 * 86400000, metric: "bsr", from: 1910, to: 2140 },
        ],
      },
      listing: [{ id: "p-demo", asin: "B0DEMO0001", marketplace: "US", status: "copywritten", title: "折叠台灯 Listing 重写", created_at: now / 1000 - 86400 * 3, updated_at: now / 1000 - 3600 }],
      analyses: [{ id: "a1", tool: "competitor", title: "竞品反查", query: "B0DEMO0001", country: "US", ts: now / 1000 - 86400 * 5 }],
      audits: [{ job_id: "j1", asin: "B0DEMO0001", marketplace: "US", status: "done", created_at: "2026-11-20T10:00:00", finished_at: "2026-11-20T10:09:00", mode: "full" }],
      store: {
        inventory: [{ sid: 101, store: "Ivyea-US", currency: "USD", msku: "IV-LAMP-1", asin: "B0DEMO0001", name: "折叠台灯 暖光", image: "",
          fulfillable: 42, inbound: 0, reserved: 3, unsellable: 0, days_of_supply: 6, daily_sales: 7, cover_days: 6, restock: 378,
          excess: 0, age_181_365: 0, age_365_plus: 0, storage_next_month: 2.1, health: "", recommended_action: "", sell_through: null, status: "low", dormant: false }],
        profit: [{ sid: 101, store: "Ivyea-US", currency: "USD", asin: "B0DEMO0001", sales: 2410, ads_cost: 260, profit: 612.4, margin: 0.254, tacos: 0.108 }],
        inventory_synced_at: "2026-11-28T08:00:00+00:00", profit_synced_at: "2026-11-28T08:00:00+00:00",
      },
    };
  }],
  // 图片翻译：独立 axios 实例（baseURL /api/image-translate）。
  ["/image-translate/langs", { langs: [
    { code: "de", lang: "German", locale: "de-DE", label: "德国" },
    { code: "fr", lang: "French", locale: "fr-FR", label: "法国" },
    { code: "ja", lang: "Japanese", locale: "ja-JP", label: "日本" },
  ] }],
  ["/image-translate/workspace", () => ({ images: location.search.includes("manyImages=1")
    ? Array.from({length:144}, (_,i) => ({id:"demo-"+i,source:"listing",original_name:"示例 "+(i+1),
        url:"/pwa-192.png",folder_id:"",lang:""})) : [] })],
  ["/image-translate/folders", () => ({ folders: [], unfiled_count: location.search.includes("manyImages=1") ? 144 : 0 })],
  // 知识库治理（ivyea-agent 透传）。
  ["/ivyea-agent/knowledge/search", {ok:true,results:[{id:"guide-demo",title:"示例资料 · 商品变体关系核对清单"}]}],
  ["/ivyea-agent/knowledge/governance", {
    ok: true, healthy: false,
    summary: { pending_reviews: 3, approved_not_published: 1, coverage_gaps: 0, stale_cards: 0,
               monitor_errors: 0, monitor_overdue: 0, conflicts: 1 },
    reviews: { summary: { pending: 3 }, changes: [] },
    coverage: { summary: { requirements: 53, covered: 53, gaps: 0, coverage_rate: 1 }, requirements: [] },
    freshness: { summary: { cards: 149, card_freshness: { fresh: 149 }, monitor_sources: 12,
                            monitor_status: { ok: 12 } }, cards_requiring_review: [], sources: [] },
    conflicts: [],
  }],
  ["/help/docs", { docs: [
    { name: "usage", title: "使用手册" },
    { name: "config", title: "配置说明" },
    { name: "troubleshooting", title: "故障排查" },
  ] }],
  ["/help/doc/", (url: string) => ({
    markdown: `# ${url.split("/").pop()}\n\n这是验证台里的示例文档正文。\n\n- 一条\n- 两条\n`,
  })],
  ["/settings/self-check", { ok: 5, err: 1, skip: 2, total: 8, results: [
    { key: "ivyea_agent", label: "IvyeaAgent", status: "ok", detail: "127.0.0.1:8765 回复正常，用时 0.4 秒" },
    { key: "brain", label: "主脑", status: "ok", detail: "deepseek-flash 回复正常" },
    { key: "vision", label: "看图模型", status: "ok", detail: "Qwen3-VL 读图正常" },
    { key: "image", label: "生图", status: "ok", detail: "接口可达" },
    { key: "sorftime", label: "Sorftime", status: "ok", detail: "keyword_detail 返回正常" },
    { key: "sellersprite", label: "卖家精灵", status: "err", detail: "secret-key 无效：到卖家精灵后台重新复制一份" },
    { key: "feishu", label: "飞书告警", status: "skip", detail: "没配" },
    { key: "search", label: "网页搜索", status: "skip", detail: "用内置的，不需要配" },
  ] }],
  ["/settings/health", () => {
    const tier = Number(new URLSearchParams(location.search).get("vt") || 3) as 0 | 1 | 2 | 3;
    const label = { 1: "主脑直读", 2: "视觉旁路 · Qwen/Qwen3-VL-30B-A3B-Instruct",
                    3: "本地 CV 度量（OCR：RapidOCR (ONNX) 1.4.4）", 0: "无视觉能力" }[tier];
    const detail = {
      1: "主脑直读：主脑模型自带视觉，全部图片分析可用",
      2: "视觉旁路：主脑不支持图片，已由独立视觉模型代读，全部图片分析可用",
      3: "本地 CV 度量：未配置视觉模型，图片走本地量化——合规/比例/主体占比/配色/图上文字照常分析；版式逆向与审美判断需配置一个支持视觉的模型",
      0: "不可用：IvyeaAgent 未连接且未配置视觉模型（影响 Listing 图片识别 / 视觉 Skill）",
    }[tier];
    return {
      version: { ok: true, detail: "1.6.1" },
      ivyea_agent: { ok: true, detail: "127.0.0.1:8765" },
      image: { ok: true, detail: "已配置" },
      sorftime: { ok: true, detail: "已配置（API Key 已设置）" },
      sellersprite: { ok: true, detail: "已配置（API Key 已设置）" },
      ollama: { ok: false, detail: "未安装" },
      brain_root: { ok: true, detail: "~/.ivyea/knowledge" },
      ai_chain: {
        text: { ok: true, detail: "主脑可用" },
        vision: { ok: tier > 0, tier, tier_label: label, detail },
      },
      runners: {
        hermes: { ok: true, detail: "/root/.local/bin/hermes" },
        codex: { ok: true, detail: "/usr/local/lib/node_modules/@openai/codex/bin/codex.js" },
        claude: { ok: true, detail: "/root/.local/share/claude/versions/2.1.332/claude" },
        kiro: { ok: false, detail: "未安装" },
      },
    };
  }],
  // 买家来信（P2）。m1 是有草稿、快到期的；m2 刚收到还没起草。
  ["/mail/detect", { supported: true, provider: "qq", label: "QQ 邮箱", via: "domain",
    imap_host: "imap.qq.com", imap_port: 993, smtp_host: "smtp.qq.com", smtp_port: 465,
    hint: "QQ 邮箱网页版 → 设置 → 账号 → 开启「IMAP/SMTP 服务」→ 按提示发短信后生成授权码。" }],
  ["/mail/sync", { ok: true, added: 2, other: 37 }],
  ["/mail/stats", { received: 12, classified: 12, open: 2, overdue_soon: 1, replied: 9, notices_high: 0,
    last_sync: Date.now() / 1000 - 120, configured: true, last_error: { text: "", at: 0 } }],
  ["/mail/messages/", (url: string) => {
    const id = url.split("/mail/messages/")[1]?.split(/[/?]/)[0] || "m1";
    return MAILS().find((m) => m.id === id) || MAILS()[0];
  }],
  ["/mail/messages", (url: string) => ({
    items: MAILS().filter((m) => !url.includes("status=drafted") || m.status === "drafted"),
  })],
  // 自动化页（P3）。各种状态都给一个：正常 / 试运行 / 未启用 / 已停用 / 异常 / 被前置连接挡住。
  ["/automation/runs/", (url: string) => {
    const id = decodeURIComponent(url.split("/automation/runs/")[1]?.split(/[/?]/)[0] || "");
    const run = AUTO().steps.flatMap((s: any) => s.runs).find((r: any) => r.id === id) as any;
    return { ...(run || {}), report: run?.report || AUTO_REPORT, text: "", error: "" };
  }],
  ["/automation/steps/", (url: string) => {
    const id = decodeURIComponent(url.split("/automation/steps/")[1]?.split(/[/?]/)[0] || "");
    if (url.includes("/live")) return { report: AUTO_REPORT };
    if (url.includes("/insight")) return AUTO_INSIGHT(id);
    return AUTO().steps.find((x) => x.id === id) || AUTO().steps[0];
  }],
  ["/automation/overview", () => AUTO()],
  // 旧格式（流式生成、存整段 Markdown）的历史记录各给一条：点开走的是另一套报告视图，要有收起按钮
  ["/market/history", () => [...[["wireless earbuds", 0.3], ["led desk lamp", 26], ["B0D1TM82LK", 50], ["air fryer liners", 72], ["yoga block", 200], ["camping lantern", 900]]
    .map(([q, h], i) => ({ id: "oldx" + i, mode: String(q).startsWith("B0") ? "asin" : "keyword", query: q, marketplace: i % 3 ? "US" : "DE", provider: "deepseek",
      data_source: i % 2 ? "xiyou" : "sorftime", elapsed_s: 30 + i * 7, ts: Date.now() - Number(h) * 3600_000, report: `## ${q}\n\n示例报告。` })), { id: "old1", mode: "keyword", query: "folding camping chair", marketplace: "US", provider: "deepseek", data_source: "sorftime",
    elapsed_s: 48, ts: 1796000000000, report: "## 市场概况\n\n月搜索量约 12 万，头部 3 个品牌占 41%。\n\n## 竞争\n\n- 新品 90 天内进前 50 的有 6 个" }]],
  ["/playbook/history", () => [{ id: "old2", mode: "keyword", query: "folding camping chair", marketplace: "US", price: "39.99", cost: "12", provider: "deepseek",
    data_source: "sorftime", elapsed_s: 52, ts: 1796000000000, report: "## 推荐打法\n\n先打精准长尾，再放宽泛。" }]],
  ["/automation/digest", () => AUTO_DIGEST()],
  // 连接中心。**五张卡故意各给一种状态**：已连接 / 出错（附下一步）/ 未连接 / 部分可用 /
  // 未选群 —— 全绿的话，出错条、未连接的引导语、市场数据每一家的结果都渲染不到。
  // ?cx=off：全新安装，五张全是「未连接」。
  ["/connections/", (url: string) => {
    const id = url.split("/connections/")[1]?.split("/")[0] || "";
    return { ...(CONNS().find((c) => c.id === id) || CONNS()[0]), checked_at: Date.now() / 1000 };
  }],
  ["/connections", () => ({ items: CONNS(), checking: [] })],
  // 系统配置 → 智能体。五家各给一种状态：全局就绪 / 就绪能看图 / 没登录 / 就绪但共享层没接 / 没装。
  ["/global-agent/", (url: string) => {
    const id = url.split("/global-agent/")[1]?.split("/")[0] || "";
    if (url.includes("/shared")) return { connected: !!GA.shared[id], builtin: false };
    if (url.includes("/probe")) {
      return { agent: id, label: id, text: { ok: true, reply: "可用", seconds: 2.3 },
               ...(id === "claude" || id === "antigravity" ? { vision: { ok: true, reply: "红色", seconds: 1.8 } } : {}) };
    }
    return {};
  }],
  ["/global-agent", () => GA_VIEW()],
  // 更多命令行智能体（ADR-0081）：预设里装了两家（一家已接入），一家没装
  ["/global-agent-custom", { presets: [
    { key: "gemini", id: "cli-gemini", label: "Gemini CLI", bin: "gemini", home: "https://github.com/google-gemini/gemini-cli", installed: true, enabled: true },
    { key: "qwen", id: "cli-qwen", label: "Qwen Code", bin: "qwen", home: "https://github.com/QwenLM/qwen-code", installed: true, enabled: false },
    { key: "opencode", id: "cli-opencode", label: "opencode", bin: "opencode", home: "https://opencode.ai", installed: false, enabled: false },
  ], custom: [] }],
  // 任务台模型位（与后端 global_agent.console_brief 同形）：跟着 GA.current 变，验「切了智能体模型位马上变」
  ["/ivyea-agent/console/agent", () => {
    const cur = GA_VIEW().items.find((r) => r.selected)!;
    const model = GA.models[cur.id] || String(cur.model || "");
    const codexDefault = location.search.includes("wideModel=1") ? "gpt-6.3-astra" : "demo-main";
    return { agent: cur.id, label: cur.label, chip: model || cur.label, display: model ? `${cur.label} · ${model}` : cur.label,
             tuning: cur.id === "codex" ? {
               levels: ["low","medium","high","xhigh","max"], current:codexDefault, default_effort:"max",
               models: {[codexDefault]:["low","medium","high","xhigh","max"],"demo-fast":["low","medium"],"demo-fixed":[]},
             } : {levels: [], current: model, default_effort:"", models:{}},
             per_turn_model: !!cur.capabilities.native_console, ready: cur.ready };
  }],
  ["/health", () => ({ version: location.search.includes("longVersion=1") ? "1.14.2+dsh.37c3f689" : "1.6.1" })],
];

const VIDEO_POLLS: Record<string, number> = {};
const VIDEO_JOB = (id: string) => ({
  id, name: "复现录屏.mp4", status: "queued", step: "排队", error: "", duration: 72, width: 1280, height: 720, has_audio: true,
  frames: [0.5, 9.3, 31.0, 58.2].map((t) => ({ t, url: "/ivyea-logo.png?f=" + t })), transcript_chars: 0,
  transcriber: "siliconflow", asr_note: "", look_error: "", dossier: "", source_url: `/api/media/video/${id}/source`,
});

/** 全局智能体假状态（选中谁、谁接了共享层），POST 会改它，验证台里切换才看得到效果。 */
const GA = { current: new URLSearchParams(location.search).get("ga")==="codex" ? "codex" : "ivyea", shared: { claude: true, antigravity: false } as Record<string, boolean>,
             models: {} as Record<string, string>,
             // ?ga=unready：IvyeaAgent 还没配模型（新用户 / 首启向导的样子），全局智能体卡里就地展开它的设置
             ivyeaUnready: new URLSearchParams(location.search).get("ga") === "unready" };

// AI 命令行多账号（components/quota/AccountsSection）。三个虚构账号：当前在用的快见底、一个剩得多（会被建议切过去）、
// 一个登录失效。切换 / 添加都会改这份状态，点下去能看到真实的界面变化。?accts=0 = 还没添加过账号。
const ACCT = (() => {
  const now = Date.now() / 1000;
  const win = (key: string, label: string, used: number, inH: number) =>
    ({ key, label, used_pct: used, left_pct: 100 - used, resets_at: now + inH * 3600, scope: key === "weekly" ? "全部模型" : "" });
  const ok = (s: number, w: number, sh: number, wh: number) => ({ id: "claude", label: "Claude Code", status: "ok", plan: "Pro",
    windows: [win("session", "当前会话（5 小时）", s, sh), win("weekly", "本周（全部模型）", w, wh)], left_pct: 100 - Math.max(s, w), fetched_at: now - 300 });
  const left = (q: any) => q?.status === "ok" ? Math.min(...q.windows.map((w: any) => w.left_pct)) : null;
  const rows = [
    { id: "a1b2c3d4", name: "", label: "ab***@example.com", email: "ab***@example.com", quota: ok(97, 64, 1.8, 40), added_at: now - 86400 * 9 },
    { id: "e5f6a7b8", name: "二号", label: "二号", email: "cd***@example.com", quota: ok(4, 22, 4.9, 101), added_at: now - 86400 * 3 },
    { id: "c9d0e1f2", name: "", label: "ef***@example.net", email: "ef***@example.net", added_at: now - 86400,
      quota: { id: "claude", label: "Claude Code", status: "error", error_kind: "not_logged_in", windows: [], left_pct: null,
               error: "这个账号的登录失效了", next_step: "点「重新登录」再登一次", fetched_at: now - 300 } },
  ].map((r) => ({ ...r, quota_at: now - 300, usable_left: left(r.quota), limited_until: null as number | null }));
  // ?accts=limit：一号刚撞上限、自动换到二号的样子
  const limit = new URLSearchParams(location.search).get("accts") === "limit";
  if (limit) rows[0] = { ...rows[0], quota: ok(100, 64, 1.8, 40), usable_left: 0, limited_until: now + 1.8 * 3600 };
  return { active: limit ? "e5f6a7b8" : "a1b2c3d4", rows, auto: false, at: 5, resume: true, hook: false,
           last: (limit ? { from: "a1b2c3d4", to: "e5f6a7b8", at: now - 120, auto: true, reason: "ab***@example.com 额度用完了",
                            from_label: "ab***@example.com", to_label: "二号", reverted: false } : {}) as any,
           empty: ["0", "real"].includes(new URLSearchParams(location.search).get("accts") || ""),
           // ?accts=real：2026-12-15 维护者截图的样子 —— Claude、Antigravity 都是终端里登录的、库里没有号；
           // Codex 原来没登录，在这里添加账号（设备码，第一次轮询就登录完），登上的是免费版，只有一个用完了的 30 天窗口
           real: new URLSearchParams(location.search).get("accts") === "real", codex: [] as any[] };
})();

function ACCT_VIEW() {
  const rows = ACCT.empty ? [] : ACCT.rows.map((r) => ({ ...r, active: r.id === ACCT.active }));
  const act = rows.find((r) => r.active);
  const others = rows.filter((r) => !r.active && r.usable_left != null && r.usable_left > 30);
  const suggest = act && (act.usable_left ?? 100) <= 20 && others.length
    ? others.sort((a, b) => (b.usable_left ?? 0) - (a.usable_left ?? 0))[0].id : null;
  return {
    providers: [{ id: "claude", label: "Claude Code", unsupported: "", live: { label: "ab***@example.com", managed: !ACCT.empty },
                  accounts: rows.sort((a, b) => Number(b.active) - Number(a.active)), active: act?.id || null,
                  last_switch: ACCT.last, suggest, login_kind: "code", terminal_hook: ACCT.hook },
                { id: "codex", label: "Codex", unsupported: "", live: ACCT.codex.length ? { label: ACCT.codex[0].label, managed: true } : null,
                  accounts: ACCT.codex, active: ACCT.codex[0]?.id || null,
                  last_switch: {}, suggest: null, login_kind: "device", terminal_hook: null },
                ...(ACCT.real ? [{ id: "antigravity", label: "Antigravity", unsupported: "", live: { label: "lx***@example.com", managed: false },
                                   accounts: [], active: null, last_switch: {}, suggest: null, login_kind: "code", terminal_hook: null }] : [])],
    auto_switch: ACCT.auto, switch_at: ACCT.at, resume: ACCT.resume,
    refreshed_at: Date.now() / 1000 - 300, next_at: 0, logins_open: 0,
  };
}

function GA_VIEW() {
  // 与后端 Capabilities.to_dict() 同形：随 ops 打包的那一家自带共享层 / 知识库 / 视觉链、模型在 ops 的 AI 模型里配
  const caps = (vision: boolean, builtin = false) => ({ text: true, vision, tools: true, sessions: true, permissions: true,
    questions: builtin, rewind: builtin, inject: builtin, native_skills: builtin, builtin_shared: builtin,
    model_override: !builtin, native_console: builtin, native_knowledge: builtin, vision_chain: builtin });
  const row = (id: string, label: string, over: Record<string, unknown>) => ({
    id, label, installed: true, path: `/usr/local/bin/${id}`, version: "", logged_in: true, account: "", model: "",
    ready: true, problem: "", fix: "", capabilities: caps(true), selected: GA.current === id,
    model_override: GA.models[id] || "", shared_layer: id === "ivyea" ? true : null, ...over,
  });
  const items = [
    row("ivyea", "IvyeaAgent", { version: "1.16.12", model: "deepseek-flash", provider: "DeepSeek",
                                 settings_panel: "ivyea-agent", capabilities: caps(true, true),
                                 ...(GA.ivyeaUnready ? { ready: false, problem: "IvyeaAgent 还没配主脑模型", problem_kind: "setup",
                                                         model: "", provider: "", fix: "系统配置 → IvyeaAgent 设置 → 模型" } : {}) }),
    row("claude", "Claude Code", { version: "2.1.337", account: "Claude 账号" }),
    row("codex", "Codex", { version: "0.142.5", logged_in: false, ready: false,
                            problem: "装好了，还没登录", fix: "在服务器终端运行 codex login" }),
    row("antigravity", "Antigravity", { version: "1.5.27" }),
    row("grok", "Grok", { version: "1.0.112", model: "grok-4.7" }),
    row("hermes", "Hermes", { installed: false, ready: false, path: "", problem: "没安装", fix: "按 Hermes 官方说明安装",
                              capabilities: caps(false) }),
  ];
  const cur = items.find((r) => r.selected)!;
  const vision = cur.capabilities.vision_chain
    ? { kind: "chain", tier: 2, label: "看图模型代看 · Qwen/Qwen3-VL-32B-Instruct", by: cur.label, agent: cur.id }
    : { kind: "agent", tier: 1, label: `主脑直读 · ${cur.label}`, by: cur.label, agent: cur.id };
  return { current: GA.current, items, vision };
}

function CONNS() {
  const t = Date.now() / 1000 - 600;
  const fresh = new URLSearchParams(location.search).get("cx") === "off";
  const base = (id: string, name: string, pitch: string) => ({
    id, name, pitch, state: "off", summary: "", detail: "", kind: "", kind_label: "", next: "", checked_at: 0,
  });
  const items = [
    base("ai", "全局智能体", "全站 AI 都跟它走：任务台、分析、写文案"),
    base("lingxing", "领星", "广告、利润、库存数据从这里来"),
    base("amazon", "亚马逊官方 API", "库存、订单、广告的一手数据"),
    base("market", "市场数据", "Sorftime / SIF / 卖家精灵，做选品和调研"),
    base("mail", "邮箱", "买家来信自动分类、起草回复，24 小时内回"),
    base("feishu", "飞书", "告警、巡检卡片、在飞书里点按钮审批"),
  ] as Record<string, unknown>[];
  if (fresh) return items;
  const cur = GA_VIEW().items.find((r) => r.selected)!;
  Object.assign(items[0], { state: "ok", summary: [cur.label, cur.model].filter(Boolean).join(" · "), detail: "回复正常，用时 1.4 秒", checked_at: t });
  Object.assign(items[1], { state: "error", kind: "auth", kind_label: "凭证错误", checked_at: t,
    next: "AppID / AppSecret 不对或已在领星后台被重置：到领星 ERP → 设置 → 开放接口核对后重新填。",
    detail: "令牌接口错误 2001013: authentication failed" });
  Object.assign(items[3], { state: "ok", summary: "Sorftime", detail: "卖家精灵 凭证错误", checked_at: t,
    sources: [
      { key: "sorftime_key", label: "Sorftime", ok: true, detail: "密钥有效（12 个工具可用）" },
      { key: "sellersprite_key", label: "卖家精灵", ok: false, detail: "密钥不合法（卖家精灵 MCP 拒绝该 key）", kind: "auth", kind_label: "凭证错误" },
    ] });
  Object.assign(items[4], { state: "ok", summary: "shop@qq.com · 2 封待回复", detail: "近 30 天亚马逊来信 41 封", checked_at: t });
  Object.assign(items[5], { state: "ok", summary: "已连接 · 服务器告警没配", checked_at: t - 86400,
    detail: "飞书应用只配在 IvyeaAgent 那边：巡检卡片、审批、飞书对话正常；服务器 CPU 告警读的是这边，点开把同一个应用填进来。" });
  return items;
}

const AUTO_REPORT = {
  verdict: "act", headline: "2 个词值得看：搜索量在涨，前十还没被品牌占满", at: Date.now() / 1000 - 3 * 3600, new_count: 1,
  stats: [{ label: "扫了", value: "3 个种子词", sub: "" }, { label: "候选词", value: "46", sub: "" }, { label: "过线", value: "2", sub: "" }],
  items: [
    { id: "kw:folding stool", title: "folding step stool", level: "high", group: "机会词", image: "", why: "四周搜索量涨 38%，前十里 6 个店铺评论不到 500 条。",
      facts: [{ label: "月搜索量", value: "41,200" }, { label: "CPC", value: "$0.86" }, { label: "点击集中度", value: "31%" }], streak: 1, is_new: true,
      actions: [{ type: "link", label: "看市场报告", to: "/market?mode=keyword&q=folding+step+stool" },
        { type: "call", label: "加进监控", name: "watch.add", args: { asin: "B000000001" }, detail: "ASIN=B000000001" }] },
    { id: "kw:foot rest", title: "under desk foot rest", level: "mid", group: "机会词", image: "", why: "搜索量平稳，广告位便宜。",
      facts: [{ label: "月搜索量", value: "22,800" }, { label: "CPC", value: "$0.54" }], streak: 3, actions: [] },
  ],
  gone: ["desk organizer"], notes: ["1 个种子词没取到数据：接口超时"], tables: [], body: "", fix: "", fix_link: "", muted: 0,
};

const hiddenReminders = new Set<string>();
function AUTO(command?: {keys: string[]; ignored: boolean}) {
  command?.keys.forEach(key=>command.ignored ? hiddenReminders.add(key) : hiddenReminders.delete(key));
  const todos = AUTO_DIGEST().todo;
  const reminders = [...new Set(todos.map(r=>r.step))].map(step=>{
    const items = todos.filter(r=>r.step===step).map(r=>({...r,key:r.id,ignored:hiddenReminders.has(r.id)}));
    return {step,name:items[0].step_name,at:items[0].at,stopped:items[0].stale,items};
  });
  const t = Date.now() / 1000;
  const word: Record<string, string> = { normal: "正常", trial: "试运行", off: "未启用", stopped: "已停用", error: "异常" };
  const run = (id: string, verdict: string, headline: string, ago: number, count = 0, report: unknown = null) =>
    ({ id, at: t - ago, status: verdict === "error" ? "error" : "done", trigger: "scheduled", seconds: 11, headline, verdict, count, new: count ? 1 : 0, report });
  const st = (id: string, lane: string, kind: string, name: string, desc: string, state: string, extra: Record<string, unknown> = {}) => ({
    id, lane, kind, name, desc, writes: false, link: "", when: "", cron: "", state, state_word: word[state], done: null, pending: 0,
    last_at: 0, last: null, note: "", blocked: "", toggle: true, runnable: true, running: false, progress: "", mode: null, runs: [] as any[],
    params: [], muted: [], pending_items: [], ...extra,
  });
  const scan = run("r1", "act", AUTO_REPORT.headline, 3 * 3600, 2, AUTO_REPORT);
  // 类目扫描给一串历史：清单上的小走势、运行记录页、走势页都要有东西可画（数量起伏 + 两次失败）
  const SCAN_COUNTS = [5, 6, 4, -1, 7, 8, 6, 3, -1, 4, 3, 2];
  const scanRuns = [scan, ...SCAN_COUNTS.slice(1).map((c, i) => c < 0
    ? run("r1-" + i, "error", "没跑成：Sorftime 超时", (i + 1) * 86400 + 3 * 3600)
    : run("r1-" + i, "act", `${c} 个词值得看`, (i + 1) * 86400 + 3 * 3600, c))];
  const trendOf = (rs: any[]) => [...rs].reverse().map((r) => ({ count: r.count, verdict: r.verdict }));
  const patrol = run("r2", "nodata", "领星这几个店铺昨天没有广告数据", 5 * 3600);
  const bad = run("r3", "error", "没跑成：领星凭证错误", 6 * 3600);
  return {
    lanes: [{ id: "market", name: "选品与市场" }, { id: "ads", name: "广告" }, { id: "inventory", name: "库存" },
      { id: "service", name: "售后" }, { id: "custom", name: "自己写的" }, { id: "sync", name: "数据同步" }],
    steps: [
      st("category_scan", "market", "schedule", "每日类目机会扫描", "在你监控的关键词里找搜索量涨、竞争还不高的细分词和新品。", "normal",
        { when: "每天 08:00", cron: "0 8 * * *", last: scan, runs: scanRuns, trend: trendOf(scanRuns.slice(0, 8)), task_id: "t0", params: [{ key: "min_volume", label: "月搜索量至少", value: 5000, min: 0, max: 1000000, unit: "" }] }),
      st("category_weekly", "market", "schedule", "每周类目周报", "监控的关键词和竞品上周有什么变化。", "normal", { when: "每周一 09:00", running: true, stoppable: true, progress: "正在看第 2 / 3 个词" }),
      st("listing_watch", "market", "schedule", "自有 Listing 变动监控", "标题、主图、价格、Buy Box 被改或被跟卖时提醒。", "off", { when: "每天 10:00" }),
      st("ad_patrol", "ads", "schedule", "每日广告巡检", "找出昨天花费高、没出单、超预算的活动和词。", "normal", { when: "每天 09:00", last: patrol, runs: [patrol, run("r2b", "act", "3 个活动 ACOS 破位", 29 * 3600, 3), run("r2c", "act", "5 个活动 ACOS 破位", 53 * 3600, 5)],
        trend: [{ count: 5, verdict: "act" }, { count: 3, verdict: "act" }, { count: 0, verdict: "nodata" }] }),
      st("neg_cleanup", "ads", "neg", "否词周清理", "规则引擎找出点击够多却 0 单的词，建否词工单。", "trial", { writes: true, mode: "trial", when: "每周一 10:00", pending: 3,
        pending_items: [{ title: "否词 · cheap folding stool", link: "/store?tab=tickets&source=api", at: t - 3600 }] }),
      st("lx_advisory", "ads", "flag", "领星自动建议", "每周按广告数据出调预算 / 暂停建议。", "stopped", { when: "每周一 09:00" }),
      st("stock_alert", "inventory", "schedule", "每日库存预警", "快断货、该补货、压库龄的 SKU。", "error", { when: "每天 08:30", last: bad, runs: [bad], error: "领星凭证错误",
        trend: [{ count: 2, verdict: "act" }, { count: 0, verdict: "error" }, { count: 0, verdict: "error" }] }),
      st("mail_sync", "service", "flag", "买家来信分类", "收亚马逊买家消息并分类。", "normal", { when: "每 5 分钟", pending: 2, last_at: t - 120 }),
      st("bi_sync", "sync", "flag", "经营分析同步", "每天把领星的销售、广告、利润存到本机。", "off", { blocked: "先连领星", toggle: false, runnable: false }),
    ],
    header: { running: [{ label: "每周类目周报", link: "/automation?step=category_weekly", progress: "正在看第 2 / 3 个词" }], running_count: 1,
      enabled: 6, reminders, act: reminders.filter(g=>g.items.some(i=>!i.ignored)).length, done_today: 9, pending: 6, pending_by: { approvals: 1, tickets: 3, mail: 2 } },
    generated_at: t,
  };
}

/** 自动化总览（/automation/digest）：四块都给内容，空态另由 ?digest=empty 验 */
function AUTO_DIGEST() {
  const t = Date.now() / 1000;
  const empty = new URLSearchParams(location.search).get("digest") === "empty";
  const day0 = new Date(); day0.setHours(0, 0, 0, 0);
  const at = (d: number, h: number, m = 0) => day0.getTime() / 1000 + d * 86400 + h * 3600 + m * 60;
  return {
    todo: empty ? [] : [
      { step: "category_scan", step_name: "每日类目机会扫描", run_id: "r1", id: "i1", title: "camping chair lightweight：搜索量 30 天涨 42%，头部只有 3 个品牌",
        level: "high", why: "", streak: 4, is_new: false, actions: 1, at: t - 3 * 3600, stale: false },
      { step: "ad_patrol", step_name: "每日广告巡检", run_id: "r2b", id: "i2", title: "露营椅自动-宽泛：花费 $86 零成交", level: "high", why: "", streak: 1, is_new: true, actions: 1, at: t - 14 * 86400, stale: true },
      { step: "category_scan", step_name: "每日类目机会扫描", run_id: "r1", id: "i3", title: "新面孔 B0NEWASIN1：上架 40 天，评论 12 条，BSR 进前 500", level: "mid", why: "", streak: 2, is_new: false, actions: 1, at: t - 3 * 3600, stale: false },
    ],
    live: empty ? [] : [{ step: "asin_alert", step_name: "ASIN 异动", headline: "近 7 天 17 处异动，3 处是自有", count: 17 }],
    upcoming: empty ? [] : [
      { step: "stock_alert", name: "每日库存预警", at: at(1, 8, 30) }, { step: "category_scan", name: "每日类目机会扫描", at: at(1, 8) },
      { step: "ad_patrol", name: "每日广告巡检", at: at(1, 9) }, { step: "category_scan", name: "每日类目机会扫描", at: at(2, 8) },
      { step: "ad_patrol", name: "每日广告巡检", at: at(2, 9) }, { step: "neg_cleanup", name: "否词周清理", at: at(6, 10) },
    ].sort((a, b) => a.at - b.at),
    continuous: empty ? [] : [{ step: "mail_sync", name: "买家来信分类", when: "每 5 分钟" }],
    health: empty ? [] : [
      { step: "category_scan", name: "每日类目机会扫描", runs: 12, done: 10, failed: 2, skipped: 0, success_rate: 0.833, avg_seconds: 48, fail_streak: 0, last_error: null,
        trend: [4, 3, 2, -1, 4, 3, 6, 8, 7, -1, 4, 6].map((c) => ({ count: Math.max(c, 0), verdict: c < 0 ? "error" : "act" })) },
      { step: "stock_alert", name: "每日库存预警", runs: 3, done: 1, failed: 2, skipped: 0, success_rate: 0.333, avg_seconds: 12, fail_streak: 2,
        last_error: { at: t - 6 * 3600, message: "领星凭证错误" }, trend: [{ count: 2, verdict: "act" }, { count: 0, verdict: "error" }, { count: 0, verdict: "error" }] },
    ],
    idle: [
      { step: "listing_watch", name: "自有 Listing 变动监控", desc: "标题、主图、价格、Buy Box 被改或被跟卖时提醒。", lane: "market", blocked: "" },
      { step: "lx_advisory", name: "领星自动建议", desc: "每周按广告数据出调预算 / 暂停建议。", lane: "ads", blocked: "" },
      { step: "bi_sync", name: "经营分析同步", desc: "每天把领星的销售、广告、利润存到本机。", lane: "sync", blocked: "先连领星" },
    ],
    generated_at: t,
  };
}

/** 一个环节的走势 / 台账 / 健康（/automation/steps/{id}/insight）：拿 AUTO() 里它的运行记录现算 */
function AUTO_INSIGHT(id: string) {
  const s: any = AUTO().steps.find((x: any) => x.id === id);
  if (!s || !s.runs?.length) return { has_runs: false };
  const rs = [...s.runs].reverse();
  const done = rs.filter((r: any) => r.status === "done"), failed = rs.filter((r: any) => r.status === "error");
  const day = 86400, now = Date.now() / 1000;
  return {
    has_runs: true,
    trend: rs.map((r: any, i: number) => ({ id: r.id, at: r.at, status: r.status, verdict: r.verdict, count: r.count, new: r.count ? (i % 3) : 0, gone: i % 4 === 1 ? 2 : 0, seconds: 30 + i * 3 })),
    health: { runs: rs.length, done: done.length, failed: failed.length, skipped: 0, success_rate: rs.length ? done.length / (done.length + failed.length) : null,
              avg_seconds: 48, fail_streak: rs[rs.length - 1]?.status === "error" ? 1 : 0, last_error: failed.length ? { at: failed[failed.length - 1].at, message: "Sorftime 超时" } : null },
    ledger: {
      runs: done.length, since: rs[0].at, muted: 1, resolved_total: 4,
      open: [
        { id: "i1", title: "camping chair lightweight：搜索量 30 天涨 42%，头部只有 3 个品牌", level: "high", group: "", why: "", first_at: now - 9 * day, last_at: now - 3 * 3600, times: 7, streak: 4, run_id: "r1" },
        { id: "i3", title: "新面孔 B0NEWASIN1：上架 40 天，评论 12 条，BSR 进前 500", level: "mid", group: "", why: "", first_at: now - 2 * day, last_at: now - 3 * 3600, times: 2, streak: 2, run_id: "r1" },
        { id: "i4", title: "folding stool for camping：竞价两周涨 18%", level: "low", group: "", why: "", first_at: now - 3 * 3600, last_at: now - 3 * 3600, times: 1, streak: 1, run_id: "r1" },
      ],
      resolved: [
        { id: "i5", title: "beach chair heavy duty：头部集中度降到 38%", level: "mid", group: "", why: "", first_at: now - 11 * day, last_at: now - 4 * day, times: 5, run_id: "r1-2", resolved_at: now - 3 * day },
        { id: "i6", title: "camping table：月搜索量回落到 1.2 万", level: "low", group: "", why: "", first_at: now - 8 * day, last_at: now - 6 * day, times: 2, run_id: "r1-5", resolved_at: now - 5 * day },
      ],
    },
  };
}

function WATCH() {
  const asins = ["B09WH71D3H", "B081ZYLZSX", "B0D1TM82LK", "B0FDB6TS3P", "B08VRDFSNL", "B0D5LCW4SM", "B0NEWASIN1"];
  return asins.map((asin, i) => ({ id: "w" + i, asin, marketplace: "US", data_source: "sorftime",
    kind: "competitor", label: "", ts: 1780000000 + i }));
}

function MAILS() {
  const t = Date.now() / 1000;
  const body1 = "Order ID: 112-1234567-7654321\n------------- Begin message -------------\n"
    + "Hi, the camping chair arrived today but one of the legs is bent and it wobbles when I sit on it. "
    + "Can you send me a replacement? I really like the color.\n------------- End message -------------\n"
    + "To respond to this customer, please reply to this e-mail or visit your seller account.";
  return [
    { id: "m1", kind: "buyer", from_addr: "q7x9@marketplace.amazon.com", from_name: "Jane - Amazon Marketplace",
      reply_to: "q7x9@marketplace.amazon.com", subject: "Inquiry from Amazon customer Jane (Order: 112-1234567-7654321)",
      received_at: t - 19 * 3600, deadline: t + 5 * 3600, order_id: "112-1234567-7654321", asin: "",
      category: "产品问题", urgency: "normal", summary: "椅子到货一条腿弯了，要求换货", classified_by: "ai",
      status: "drafted", drafted_at: t - 600, replied_at: 0, replied_by: "", body: body1,
      buyer_text: "Hi, the camping chair arrived today but one of the legs is bent and it wobbles when I sit on it. Can you send me a replacement? I really like the color.",
      draft: "Hi Jane,\n\nThank you for letting us know, and we're sorry the chair arrived with a bent leg. "
        + "We'll send you a replacement right away at no cost — you don't need to return the damaged one.\n\n"
        + "You'll receive a shipping confirmation once it's on the way.\n\nBest regards,\nCustomer Service" },
    { id: "m2", kind: "buyer", from_addr: "k2m4@marketplace.amazon.com", from_name: "Tom - Amazon Marketplace",
      reply_to: "k2m4@marketplace.amazon.com", subject: "Inquiry from Amazon customer Tom",
      received_at: t - 3 * 3600, deadline: t + 21 * 3600, order_id: "113-7654321-1234567", asin: "",
      category: "物流", urgency: "normal", summary: "问包裹什么时候到", classified_by: "rule",
      status: "classified", drafted_at: 0, replied_at: 0, replied_by: "", draft: "",
      body: "Where is my package? Tracking hasn't updated for 3 days.", buyer_text: "Where is my package? Tracking hasn't updated for 3 days." },
  ];
}

/** 选品换成 Helium 10 / 西柚时配置里变的那几项（数字照后端 sources.REGISTRY / cost_rules） */

function match(url: string): Canned {
  if (location.search.includes("qaTable=1") && ["/market/history", "/playbook/history"].includes(url)) {
    return [{ id: "qa", mode: "keyword", query: "qa-table", marketplace: "US", provider: "offline",
        price: "34.50", cost: "10", elapsed_s: 5, data_source: "sellersprite",
        ts: 1796000000000, report: "# Q5, US\n\n| 商品 | 净额 | 币种 |\n| --- | ---: | ---" + (location.search.includes("qaPipe=1") ? "\n" : " |\n")
        + "| lamp \\| LED | 12.34 | USD |\n| stand | 0.00 | USD\n| test | | CAD |"
        + (location.search.includes("qaFence=1") ? "\n\n```text\n| Example | Units |\n| --- | --- |\n| demo | 500 |\n```" : "") }];
  }
  const hit = ROUTES
    .filter(([p]) => url.startsWith(p))
    .sort((a, b) => b[0].length - a[0].length)[0];
  if (!hit) return {};
  return typeof hit[1] === "function" ? hit[1](url) : hit[1];
}

/**
 * **这几个接口的假响应必须慢一点。**
 *
 * 假后端默认在一个微任务里就 resolve —— 比 React 的重渲染还早。于是"响应回来时
 * 组件已经重渲染过一轮"这个真实网络下的常态，在验证台里永远复现不出来。
 * 实测漏掉过一个死锁：effect 里 setLoading(true) 让依赖变化，React 先跑 cleanup 把
 * 回调作废，请求回来时状态一个都没落地，面板永远停在"正在取模型清单…"，而验证台
 * 一路绿灯。给这类"开面板才去取"的接口加几百毫秒，那个顺序才验得到。
 */
const SLOW_PATHS: [string, number][] = [
  ["/ivyea-agent/model/providers", 320],
  ["/settings/model-catalog", 320],
  // 利润 / 库存 / 收件箱 / ASIN 详情：都是「打开才去取」，同类死锁要验得到。
  ["/store/", 320],
  ["/inbox", 320],
  ["/asin/", 320],
  ["/bi/", 320],
];

const delayFor = (url: string): number => {
  if (url.endsWith("/insight/jobs/abc123de4567") && location.search.includes("specDemo=slow")) return 950;
  if (location.search.includes("slowOps=1") && /\/(assistant\/status|bots\/sources|digital|data-sources\/(gateway|members|lingxing-products|lingxing-boards|lingxing-reports)|data\/)/.test(url)) return 850;
  if (url.includes("/ivyea-agent/console/agent") && location.search.includes("slowModel=1")) return 800;
  for (const [prefix, ms] of SLOW_PATHS) if (url.includes(prefix)) return ms;
  return 0;
};

/**
 * 页面送进来的追加指令（POST /chat/inject）。agentStream 跑到那一段时把它们回播成
 * `injected` 事件 —— 这条来回必须真的走一遍：只发事件不收请求，验的就只是渲染，
 * 而"说出去的话有没有真的送到"恰恰是这个功能的全部。
 */
const injected: { id: string; text: string }[] = [];

/**
 * 「停止」按下之后置位。假流在每一拍读它 —— 验证台里必须能复现"真的停下来"，
 * 否则验的只是按钮变没变样，而这个功能的全部意义在于**它真的不再往下跑**。
 */
const stopped = { at: 0 };

// ── Listing ?lst=full ─────────────────────────────────────────────────────
const lstFull = () => new URLSearchParams(location.search).get("lst") === "full";
const LST_ROLES: Record<string, string> = {
  primary: "主图", angle: "角度", detail: "细节", package: "包装",
  in_use: "使用中", scale: "尺寸", other: "其他",
};
const LST = { roles: { "white.png": "primary", "side.png": "angle", "zip.png": "other" } as Record<string, string> };
function LST_REFS_VIEW() {
  return {
    scraped: [], white_product_source: "/api/listing/images/p-demo/white.png", roles: LST_ROLES,
    uploaded: Object.entries(LST.roles).map(([filename, role]) => ({
      filename, url: "/art/bg.png", white_ready: role === "primary", role })),
  };
}
const LST_COPY = {
  rationale: "标题只写它是什么，防摔/扩容挪到商品亮点。",
  titles: ["Hard Shell Travel Organizer Case, Expandable 8L Packing Cube for Carry-On"],
  highlights: "Shockproof Hard Shell, Expands to 8L, Water-Resistant Zipper, Fits Carry-On, 2 Mesh Pockets",
  bullets_a: ["[DROP-PROOF SHELL]: keeps chargers safe"], compliance_notes: [],
  competitor: {
    available: true,
    competitors: [
      { asin: "B0COMP0001", title: "Travel Organizer Bag Electronics Cable Organizer Case Waterproof Double Layer Portable Storage Bag for Cords Chargers Phone USB SD Card",
        bullets: ["DOUBLE LAYER: lots of room"], image_notes: "图 1 白底；图 2 信息图标出 12 个格子；图 3 场景：背包里。",
        structure: { title_len: 131, title_over_limit: true, bullet_count: 5, bullets_with_header: 5, bullet_avg_len: 210 } },
      { asin: "B0COMP0002", title: "Hard Travel Case for Cables", bullets: ["fits all cables"],
        structure: { title_len: 27, title_over_limit: false, bullet_count: 5, bullets_with_header: 0, bullet_avg_len: 96 } },
    ],
    common_terms: [{ term: "travel", competitors: 2 }, { term: "case", competitors: 2 }, { term: "cable", competitors: 2 }],
    teardown: {
      competitors: [{ asin: "B0COMP0001", title_formula: "品类+用途+材质+结构+适配清单", angles: ["容量大"], weaknesses: ["标题 131 字符，新规下会被截"] }],
      shared_playbook: ["都在拼容量和格子数"], gaps: ["没人讲抗摔（硬壳 vs 软包）", "没人给出扩容后的尺寸"],
      title_advice: "前 60 字符放 Hard Shell + Travel Organizer，别堆适配清单",
      highlights_advice: "放 Shockproof / Expandable 8L / Water-Resistant 这些标题放不下的词",
    },
    errors: ["B0COMP0003 商品页没抓到（亚马逊反爬或页面结构变了），这一家的文案没拆"],
  },
};

/** 装上假适配器。必须在 render 之前调用。 */
export function installMockApi(): void {
  const reply = async (config: { url?: string; baseURL?: string; data?: unknown }) => {
    // 用 baseURL + url 去匹配：Listing 等板块各自 axios.create 了实例，
    // 它们的 config.url 是 "/projects" 这种**相对自己 baseURL** 的短路径，
    // 只看 url 会和别的板块撞名。
    const base = (config.baseURL || "/api").replace(/^\/api/, "");
    const full = base + (config.url || "");
    // 浏览器用例可逐请求提供合成快照。只在验证台注册，默认沿用常规样本。
    const snapshot = await (window as any).__metricSnapshot?.(full, (config as any).params || {}, config);
    if(snapshot) return {config,status:200,statusText:"OK",headers:{},data:snapshot};
    if(full.startsWith("/asin/")) {
      (window as any).__asinSource = (config as any).params?.store_source;
      (window as any).__asinMarketplace = (config as any).params?.marketplace;
    }
    if(full.startsWith("/bi/")){
      const params=(config as any).params||{};
      ((window as any).__biCalls??=[]).push({path:full,...params});
      if(params.source==="web" && full==="/bi/status"){
        // 与 /bi/overview 使用同一合成业务日。UTC 日期和浏览器本地昨天可能相差一天。
        const dates=(window as any).__biEmpty ? [] : Array.from({length:95},(_,i)=>new Date(now-i*86400000).toISOString().slice(0,10));
        // 与其他 Axios 响应一致，保留原请求供会话拦截器核对路径。
        return {config,status:200,statusText:"OK",headers:{},data:{source:"web",currency:"CNY",targets:["USD","CNY","JPY","AUD"],dates,business_end:dates[1]||"",pending_dates:dates.length?[dates[1]]:[],coverage:{rows:dates.length,stores:[]},
          stores:[{sid:-22,name:"青屿生活",country:"US",currency:"CNY"},{sid:-23,name:"白桦",country:"CA",currency:"CNY"}]}};
      }
    }
    if (full.startsWith("/lingxing/") || full.startsWith("/store/") || /^\/cockpit\/(ads|promotions|status)/.test(full)) {
      ((window as any).__storeApis ??= []).push(full);
    }
    let body: any = {};
    try { body = JSON.parse(String(config.data || "{}")); } catch { /* 非 JSON 请求 */ }
    const post = String((config as any).method).toLowerCase() === "post";
    return {
      data: full.startsWith("/digital") || full.startsWith("/bots/missions/m0123456789") ? digitalMock(full,body)
        : full.startsWith("/listing/projects/p-demo/publish") ? mockCommerce(full,body)
        : full.startsWith("/lingxing/ads/") ? mockAds(full,body,(config as any).params)
        : /^\/(data-sources\/(gateway|store-preference|health|operations|members|refresh|ad-advice|ad-tasks|lingxing-products|lingxing-reports|lingxing-boards|shop-bridge|warehouse|helium10|oauth\/start)|data\/)/.test(full) ? mockGateway(full,body,(config as any).params,String(config.method).toLowerCase())
        : full === "/automation/reminders" && post ? AUTO(body)
        : full.startsWith("/companion/") ? phoneMock(full, String(config.method).toLowerCase())
        : full.startsWith("/desk") ? deskMock(full, String((config as any).method).toLowerCase(), body)
        : full === "/insight/estimate"
        ? { estimate: (INS_DONE.find((j) => j.kind === body.kind) || INS_DONE[0]).estimate }
        : full === "/insight/jobs" && post
        // 开新报告：回同类那份已跑完的样本（页面接着去取，直接看到报告）；请求体留给 e2e 核对
        ? ((window as any).__lastInsightStart = body, insMeta(INS_DONE.find((j) => j.kind === body.kind && (body.kind !== "playbook" || j.params.mode === (body.params?.mode || "keyword"))) || INS_DONE[0]))
        : full === "/selection/jobs" && post
        ? { ...selMeta(SEL_RUNNING), id: "selnew000001", title: body.name || body.node_id, status: "queued",
            steps: SEL_RUNNING.steps.map((st: any) => ({ ...st, status: "pending", note: "" })) }
        : /^\/listing\/projects\/p-demo\/uploaded-image\/[^/]+\/role$/.test(full) && post
        ? (() => {
            const name = decodeURIComponent(full.split("/")[5]);
            const role = String(body.role || "other");
            if (role === "primary") for (const k of Object.keys(LST.roles)) if (LST.roles[k] === "primary") LST.roles[k] = "angle";
            LST.roles[name] = role;
            return LST_REFS_VIEW();
          })()
        : /^\/monitor\/accounts\/[a-z]+\/[a-z0-9]+\/switch$/.test(full) && post
        ? (() => {
            const id = full.split("/")[4];
            const from = ACCT.rows.find((r) => r.id === ACCT.active), to = ACCT.rows.find((r) => r.id === id);
            ACCT.last = { from: ACCT.active, to: id, at: Date.now() / 1000, auto: false, reason: "",
                          from_label: from?.label || "", to_label: to?.label || "", reverted: false };
            ACCT.active = id;
            return ACCT_VIEW();
          })()
        : /^\/monitor\/accounts\/[a-z]+\/terminal-hook$/.test(full) && post
        ? ((ACCT.hook = !!body.on), ACCT_VIEW())
        : /^\/monitor\/accounts\/codex\/login$/.test(full) && post
        ? (body.login_id
            ? (ACCT.real
                ? (() => { const now = Date.now() / 1000;
                           ACCT.codex = [{ id: "c0de0001", name: "", label: "cr***@example.com", email: "cr***@example.com", active: true,
                                           added_at: now, quota_at: now, usable_left: 0, limited_until: null,
                                           quota: { id: "codex", label: "Codex", status: "ok", plan: "Free", left_pct: 0, fetched_at: now,
                                                    windows: [{ key: "d30", label: "30 天窗口", used_pct: 100, left_pct: 0, resets_at: now + 86400 * 20, scope: "" }] } }];
                           return { ...ACCT_VIEW(), added: "c0de0001", same_as_live: false, activated: true }; })()
                : { ...ACCT_VIEW(), pending: true })
            : { login_id: "demo-device", kind: "device", url: "https://auth.openai.com/codex/device", user_code: "3H8O-7X9YU",
                hint: "登录页说不支持设备码登录的话，先到 ChatGPT 的「设置 → 安全」里打开 Codex 的设备码授权。" })
        : /^\/monitor\/accounts\/[a-z]+\/login$/.test(full) && post
        ? (body.code
            ? (() => { ACCT.empty = false; const id = "f3a4b5c6";
                       ACCT.rows.push({ ...ACCT.rows[1], id, name: body.name || "", label: body.name || "gh***@example.com",
                                        email: "gh***@example.com", added_at: Date.now() / 1000 });
                       return { ...ACCT_VIEW(), added: id, same_as_live: false }; })()
            : { login_id: "demo-login", url: "https://claude.ai/oauth/authorize?code=true&client_id=demo&state=demo" })
        : full === "/monitor/accounts/settings" && post
        ? ((ACCT.auto = body.auto ?? ACCT.auto), (ACCT.at = body.at_left ?? ACCT.at), (ACCT.resume = body.resume ?? ACCT.resume), ACCT_VIEW())
        : full.startsWith("/monitor/accounts")
        ? ACCT_VIEW()
        : full === "/global-agent/select" && post
        ? ((GA.current = String(body.agent || "ivyea")), (GA.shared[GA.current] = true), { selected: GA.current,
            shared_layer: GA.current === "ivyea" ? null : { connected: true }, overview: GA_VIEW() })
        : /^\/global-agent\/[a-z]+\/(connect|disconnect)$/.test(full) && post
        ? (() => { const [, , id, act] = full.split("/"); GA.shared[id] = act === "connect";
                   return { connected: GA.shared[id], builtin: false }; })()
        : /^\/global-agent\/[a-z]+\/model$/.test(full) && post
        ? (() => { const id = full.split("/")[2]; GA.models[id] = String(body.model || ""); return { agent: id, model: body.model }; })()
        : full.startsWith("/ivyea-agent/chat/inject")
        ? (() => {
            const item = { id: "inj-" + (injected.length + 1), text: String(body.text || "") };
            injected.push(item);
            return { ok: true, accepted: true, item, pending: injected.length };
          })()
        : full.startsWith("/ivyea-agent/chat/cancel")
        ? (((stopped.at = Date.now())), { ok: true, cancelled: true })
      : full.startsWith("/ivyea-agent/memory/irrelevant")
      ? (() => { (window as any).__irrelevant = [...((window as any).__irrelevant || []),
                                                 (body as any)?.key]; return { ok: true }; })()
      : full.startsWith("/ivyea-agent/chat/question")
          ? (((window as any).__lastQuestionAnswer = body), { ok: true })
          : match((full || config.url || "") + ((config as any).params
              // axios 把查询参数放在 config.params 里，不在 url 上。拼回去，按参数返回不同数据的
              // 假接口（经营分析的 dim=store 等）才验得到；前缀匹配不受影响。
              ? "?" + new URLSearchParams(Object.entries((config as any).params)
                  .filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => [k, String(v)])).toString()
              : "")),
      status: 200,
      statusText: "OK",
      headers: {},
      config,
    } as never;
  };

  // ?lxoff=1 —— 装成"领星还没配"：经营侧两块面板的接口 400，且 /cockpit/status
  // 里 lingxing_enabled=false。**必须两件事一起装**：LingXingGate 是靠回头问
  // status 来区分"没配置"和"真故障"的，只让面板报错验到的是另一条分支。
  const lxOff = new URLSearchParams(location.search).get("lxoff") === "1";
  // ?lxerr=1 —— 领星配好了，但面板接口真的挂了。验的是反面：这时候**必须**把原始
  // 错误照实显示，绝不能被 Gate 当成"没配置"藏掉。
  const lxErr = new URLSearchParams(location.search).get("lxerr") === "1";
  const anon = new URLSearchParams(location.search).get("as") === "anon";

  const slowReply = async (config: { url?: string; baseURL?: string }) => {
    const ms = delayFor((config.baseURL || "") + (config.url || ""));
    if (ms) await new Promise((r) => setTimeout(r, ms));
    const full = (config.baseURL || "/api").replace(/^\/api/, "") + (config.url || "");
    if (location.search.includes("qaUpload=1") && ["/ivyea-agent/session-files", "/terminal/upload-file"].includes(full)) {
      const w = window as any;
      const file: File = (config as any).data.get("file");
      w.__uploadRoute = full;
      w.__uploadSignature = Array.from(new Uint8Array(await file.slice(0, 4).arrayBuffer()));
      (config as any).onUploadProgress?.({ loaded: 46, total: 100 });
      while (w.__holdUpload) await new Promise(resolve => setTimeout(resolve, 40));
      const handle = "u-0123456789012345678901234567.zip";
      const data = { ok: true, name: file.name, size: file.size, original_only: true, chars: 0, text: "",
        truncated: false, path: "/home/example/.ivyea-uploads/012345678901234567890123/" + handle,
        url: "/api/assistant/session-file/" + handle };
      return { data, status: 200, statusText: "OK", headers: {}, config } as never;
    }
    // 仅在专项夹具中控制回执，其它验证台样本仍走默认适配器。
    if (location.search.includes("qaAdPreview=") && (full === "/ad-audit/runners" || full === "/ad-audit/upload")) {
      const result: any = await reply(config);
      if (full === "/ad-audit/runners") {
        result.data = location.search.includes("qaAdPreview=missing") ? {}
          : { runners: [{ name: "auto", label: "跟随全局", available: true }] };
      } else {
        const input = (config as any).data.get("file");
        const info = { file_name: input.name, file_size: input.size, ad_type: "SP", row_count: 1,
          date_range: "2026-05-02", columns: ["Date", "Clicks"] };
        result.data = { ...info, job_id: "adpreview001", status: "uploaded", marketplace: "US",
          created_at: "2026-05-02T00:00:00+00:00",
          sources: [{ ...info, file_ext: "csv", source_id: "file001", campaign_name: "input" }] };
      }
      return result;
    }
    if (location.search.includes("qaAdminFailure=1") && /^\/auth\/admin\/users\/\d+(\/status)?$/.test(full)) {
      const mock = window as any;
      const deleting = (config as any).method === "delete";
      mock.__qaAdminFailures = (mock.__qaAdminFailures || 0) + 1;
      throw Object.assign(new Error("account action failed"), {
        isAxiosError: true,
        response: { status: deleting ? 503 : 400, data: { detail: deleting ? "账户操作暂时不可用" : "用户不存在" } },
      });
    }
    if (location.search.includes("qaDetect=1") && full === "/settings/autodetect") {
      const result: any = await reply(config);
      result.data = (window as any).__qaDetect || {};
      return result;
    }
    if (location.search.includes("qaBrain=1") && full === "/brain/file") {
      const mock = window as any;
      const result: any = await reply(config);
      const method = (config as any).method;
      if (method === "put") {
        const raw = (config as any).data;
        const body = typeof raw === "string" ? JSON.parse(raw) : raw;
        (mock.__qaWrites ||= []).push(body);
        result.data = mock.__qaMissingReceipt ? {} : { ok: true, path: body.path, size: body.content.length };
      } else {
        const path = (config as any).params.path;
        if (location.search.includes("qaLate=1") && !mock.__qaRelease) {
          await new Promise<void>((resolve) => { mock.__qaRelease = resolve; });
          result.data = { path, content: "late A" };
          return result;
        }
        result.data = mock.__qaRead === "full" ? { path, content: "Initial QA" }
          : mock.__qaRead === "partial" ? { path } : {};
      }
      return result;
    }
    if (location.search.includes("qaUninstall=1") && full.startsWith("/skill-market/")) {
      const mock = window as any;
      const r: any = await reply(config);
      if (full === "/skill-market/status") {
        r.data = { ...r.data, installed: mock.__removed ? {} : { "ops/keyword-cluster": { version: "1.0.0" } } };
      } else if (full === "/skill-market/uninstall") {
        mock.__attempts = (mock.__attempts || 0) + 1;
        await new Promise(resolve => setTimeout(resolve, 350));
        if (!mock.__allowRemove) {
          throw Object.assign(new Error("503"), { response: { status: 503, data: { detail: "回收站不可用" } } });
        }
        mock.__removed = true;
        r.data = { ok: true, slug: "ops/keyword-cluster", to_trash: true };
      }
      return r;
    }
    if (location.search.includes("qaLegacy=1") && full.startsWith("/terminal/live/legacy-ttyd")) {
      const state = (window as any).__qaLegacyState || "offline";
      if (full !== "/terminal/live/legacy-ttyd") {
        (window as any).__qaLegacyWrite = full;
        throw new Error("unsupported fixture write");
      }
      if (state === "offline") throw new Error("Network Error");
      const r: any = await reply(config);
      r.data = state === "empty" ? {} : {
        service: "ttyd", active: state === "active", status: state, substate: "dead", url: "about:blank",
      };
      return r;
    }
    if (full.startsWith("/selection/config") && new URLSearchParams(location.search).has("selectionFail")) {
      throw Object.assign(new Error("500"), { isAxiosError: true,
        response: { status: 500, data: {detail: "服务器内部错误，请把 request_id 反馈给我们。", error: {request_id: "abc12def"}} } });
    }
    // ?as=anon —— 没登录：/auth/me 回 401。只用来看登录页本身长什么样。
    if (anon && full.startsWith("/auth/me")) {
      throw Object.assign(new Error("Request failed with status code 401"), {
        isAxiosError: true, response: { status: 401, data: { detail: "未登录" } },
      });
    }
    if (lxOff || lxErr) {
      if (lxOff && full.startsWith("/cockpit/status")) {
        const r: any = await reply(config);
        r.data = { ...r.data, lingxing_enabled: false };
        return r;
      }
      if (full.startsWith("/cockpit/ads") || full.startsWith("/cockpit/promotions")) {
        throw Object.assign(new Error("Request failed with status code 400"), {
          isAxiosError: true,
          response: { status: 400, data: {
            detail: lxOff ? "领星集成未启用（总开关关闭）" : "领星接口超时（504 upstream）" } },
        });
      }
    }
    if (full.startsWith("/preview/web")) {
      let body: any = {};
      try { body = JSON.parse(String((config as any).data || "{}")); } catch { /* 非 JSON */ }
      return { data: botsExtraMock(full, String((config as any).method || "get").toLowerCase(), body),
               status: 200, statusText: "OK", headers: {}, config } as never;
    }
    if (full.startsWith("/bots/missions/m0123456789")) return reply(config);
    if (full.startsWith("/bots/")) {
      // Bot 中控台：有状态的假后端（harness/mockBots.ts）
      let body: any = {};
      try { body = JSON.parse(String((config as any).data || "{}")); } catch { /* 非 JSON */ }
      const params = (config as any).params;
      const url = full + (params ? "?" + new URLSearchParams(Object.entries(params)
        .filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => [k, String(v)])).toString() : "");
      const state = window as any;
      const thread = await state.__threadSnapshot?.(full, params || {}, config);
      if (thread) return { data: thread, status: 200, statusText: "OK", headers: {}, config } as never;
      if (state.__studioEmpty && full === "/bots/missions") return { data: { items: [] }, status: 200, headers: {}, config } as never;
      if (state.__studioDelay && full === "/bots/missions/" + state.__studioDelay) await new Promise(r => setTimeout(r, 1350));
      if (state.__studioFail && full === "/bots/missions/" + state.__studioFail) throw new Error("模拟工作单读取失败");
      return { data: botsMock(url, String((config as any).method || "get").toLowerCase(), body),
               status: 200, statusText: "OK", headers: {}, config } as never;
    }
    return reply(config);
  };

  api.defaults.adapter = async (config) => slowReply(config);
  // 各板块自建的 axios 实例（listing/api.ts 就是一个）不共享上面那个 adapter，
  // 但会在发请求时回落到全局默认值——不设这个，整个 Listing 板块在验证台里
  // 是打不开的。
  axios.defaults.adapter = async (config) => slowReply(config);

  // ?agentdown=1 —— 装成 IvyeaAgent 没起来，用来验任务台的兜底通道。
  // AI 问答那一页并进任务台后，"agent 掉线还能纯聊"这条退路就只剩这一个入口了，
  // 它坏没坏在真实页面上验不到就等于没验。
  const agentDown = new URLSearchParams(location.search).get("agentdown") === "1";
  /**
   * 开关必须在**装配时**读一次记住，不能在流跑到一半时现读 `location.search`：
   * 任务台拿到 session_id 之后会 `navigate("/console?session=…", {replace:true})`
   * 把地址栏整个换掉，那一刻起 `?followups=1` 就不在地址里了 —— 现读的话这一段
   * 永远不会执行，而症状是"验证台里什么都没发生"，根本看不出是开关掉了。
   */
  const wantFollowups = new URLSearchParams(location.search).get("followups") === "1";
  /**
   * 审批与"整段重抄"两档同理，**必须在装配时读**。
   *
   * 原来的 `?approval=1` 是在流里现读 location.search 的 —— 而任务台拿到
   * session_id 之后就 `navigate("/console?session=…", {replace:true})` 把地址栏整个
   * 换掉了，等流跑到审批那一段，参数早就不在地址里。症状是"加了参数什么都没发生"，
   * 看不出是开关掉了。（这条坑上面那段注释已经写过一次，这里是第二次踩。）
   */
  const wantApprovals = Number(new URLSearchParams(location.search).get("approval") || 0);
  const wantRestate = new URLSearchParams(location.search).get("restate") === "1";

  /** 一段真的 SSE —— 兜底通道读的是流，喂 JSON 它一个字也解不出来。 */
  const sse = (chunks: string[]) => new Response(
    new ReadableStream({
      start(ctrl) {
        const enc = new TextEncoder();
        for (const t of chunks) {
          ctrl.enqueue(enc.encode(`data: ${JSON.stringify({ type: "token", text: t, provider: "deepseek" })}\n\n`));
        }
        ctrl.enqueue(enc.encode(`data: ${JSON.stringify({ type: "done", provider: "deepseek" })}\n\n`));
        ctrl.close();
      },
    }),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  );

  /**
   * 一段**会跑一阵子**的 agent 流。运行态（活动行在转、思考流一句句冒出来）此前在
   * 验证台里根本复现不出来 —— 而任务台最容易被改坏的恰恰是这一段。
   * 节奏按真实一轮铺：先思考 ~6s，再一步工具，最后才吐正文。
   */
  const agentStream = () => {
    const enc = new TextEncoder();
    stopped.at = 0;
    // 每一拍都看一眼有没有人按停止 —— 真 agent 是在模型流的每个事件和每个工具步
    // 边界读中止标志的，这里照同一个粒度模拟。
    const beat = (ms: number) => new Promise((r) => setTimeout(r, ms));
    return new Response(new ReadableStream({
      async start(ctrl) {
        const send = (event: string, data: unknown) =>
          ctrl.enqueue(enc.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
        const { session_id, message } = (window as any).__lastChatBody || {};
        const history = employeeHistory.get(session_id);
        if (history) {
          const text = "已收到你的问题。演示对话没有访问店铺或调用外部接口。";
          history.push({role:"user",content:message},{role:"assistant",content:text});
          send("start",{session_id,read_only:true});
          send("token",{text});
          send("final",{session_id});
          ctrl.close();
          return;
        }
        const halted = () => {
          if (!stopped.at) return false;
          send("cancelled", { session_id: "s-live", text: "（这一轮被你停掉了）",
                              injected_pending: [] });
          ctrl.close();
          return true;
        };
        send("start", { session_id: "s-live", turn_id: "t-live", model: (window as any).__lastChatBody?.model || "deepseek-v4-pro",
                        reasoning_effort:(window as any).__lastChatBody?.reasoning_effort,
                        approval: "none", read_only: true });
        const card=(window as any).__metricCard;
        if(card){
          send("step", {type:"step",id:"m1",seq:1,phase:"tool",name:"经营分析",tool:"bi_overview",status:"ok",ms:12});
          send("result_card",{id:"m1",card});
          send("token",{text:"样例缺少一天的数据，暂停归因。"});
          send("final",{session_id:"s-live"});
          ctrl.close();
          return;
        }
        // 目标模式：**按请求体里的开关铺**，不是无条件铺。没开的时候验证台里
        // 一张验收清单都不该出现 —— 否则"关着的时候界面是什么样"就永远验不到。
        const goalOn = Boolean((window as any).__lastChatBody?.goal_mode);
        const goalCriteria = [
          { index: 1, text: "找出花费上涨的主因并给出数字", verify: "报表里能核对到的口径与数字",
            status: "met", reason: "搜索词报表已跑通，CPC 上升 28% 有据" },
          { index: 2, text: "给出可直接执行的否词与竞价动作", verify: "每条动作指到具体的词与数字",
            status: "unmet", reason: "只给了方向，还没落到具体词" },
          { index: 3, text: "动作经过护栏校验（不误伤品牌词）", verify: "对照保护词清单逐条过一遍",
            status: "pending", reason: "" },
        ];
        const goalState = (over: Record<string, unknown> = {}) => ({
          objective: "把这周广告花费上涨的原因查清楚，并给出能直接执行的优化动作",
          status: "active", criteria: goalCriteria, met: 1, total: 3, rounds: 1, ...over,
        });
        if (goalOn) {
          send("goal", { session_id: "s-live", phase: "start", note: "目标模式已立约",
                         goal: goalState({ criteria: goalCriteria.map((c) => ({ ...c, status: "pending", reason: "" })), met: 0, rounds: 0 }) });
        }
        // 上下文用量：真 agent 在第一个 token 之前就发一份，收尾再发一份（见
        // service.chat_stream）。验证台不铺这条，上下文进度条就永远验不到。
        // 开口前的自动召回。活动行里画成一行"回忆了 N 条"，每条后面挂一个"×" ——
        // 验证台必须真发这个事件，否则"点一下说这条没关系"那条路没法在真实组件树上验。
        send("memory_recall", { session_id: "s-live", count: 2,
                                names: ["reference/DeepSeek harness 凭据配置位置",
                                        "project/ivyea-ops console 双卡合并口径"] });
        send("context", { used: 9860, window: 128000, percent: 7.7, estimated: true,
                          model: "deepseek-v4-pro",
                          breakdown: { system: 1520, tools: 6910, messages: 1430 } });
        // Agent 自己排的计划：先播一份（对应 agent 的 todo_write → todos 事件），
        // 跑到一半再播一份把第一条划掉。状态坞的"接下来要干什么"读的就是它。
        send("step", { type: "step", id: "p1", seq: 0, phase: "plan", name: "todo_write",
                       status: "ok", ms: 12 });
        send("todos", { todos: [
          { content: "确认数据源与口径", status: "in_progress" },
          { content: "拉搜索词报表，找浪费最集中的词根", status: "pending" },
          { content: "给出否词与竞价的具体动作", status: "pending" },
        ] });
        // 两批思考、两批工具 —— 叙述的形状就是"想 → 做 → 想 → 做"，
        // 验证台不铺成这样就验不到执行叙述（上一版把整轮压成一行，正是因为
        // 假流里只有一批，看不出铺开之后会长成什么样）。
        const think = [
          "用户问的是广告花费为什么涨了。",
          "先确认口径：是同比还是环比，",
          "再看是点击涨了还是单次点击成本涨了。",
          "手里没有报表，得先查数据源。",
        ];
        for (const t of think) {
          await beat(1200);
          if (halted()) return;
          send("reasoning", { text: t });
        }
        await beat(700);
        // **工具之前先说一段话** —— 真 agent 就是这么干的（模型先写"我先去查一下"，
        // 再调工具，回来接着说）。假流里此前一个字都不在工具之前，于是"分段汇报"
        // 这件事在验证台里永远看不出来，改坏了也验不到。
        for (const t of ["先确认数据源。", "我并行看一下本地有没有报表文件、",
                         "以及已配置的 MCP 数据源里有没有广告相关的工具。"]) {
          await beat(320); send("token", { text: t });
        }
        await beat(400);
        // 一批常规工具：界面上应该折成"搜索 2 次 · 读了 2 个文件 · 跑了 1 条命令"
        for (const [i, st] of [["grep", "搜索内容"], ["glob", "查找文件"],
                               ["read_file", "读取文件"], ["read_file", "读取文件"],
                               ["run_command", "执行命令"]].entries()) {
          if (halted()) return;
          send("step", { type: "step", id: "b" + i, seq: i, phase: "tool", name: st[0],
                         status: "running" });
          await beat(160);
          send("step", { type: "step", id: "b" + i, seq: i, phase: "tool", name: st[0],
                         status: "ok", ms: 160 });
        }
        // 抓两个网页：回答落定之后底下那条「本轮抓取的网页」就是从这里来的
        // （AnswerSources 只认 web_fetch 步骤上的 url，不猜、不做模糊匹配）。
        for (const [i, url] of ["https://www.fdehub.cc/report",
                                "https://ccaf101.com/fde/salary"].entries()) {
          if (halted()) return;
          send("step", { type: "step", id: "w" + i, seq: 10 + i, phase: "tool",
                         name: "web_fetch", args: { url }, status: "running" });
          await beat(140);
          send("step", { type: "step", id: "w" + i, seq: 10 + i, phase: "tool",
                         name: "web_fetch", args: { url }, status: "ok", ms: 140 });
        }
        await beat(500);
        for (const t of ["数据源确认了：只有 sorftime，没有广告报表拉取工具。",
                         "那就先用本地那份搜索词报表跑，缺的字段回头再补。"]) {
          await beat(900); send("reasoning", { text: t });
        }
        await beat(600);
        // 第二段话：上一批工具的结论，下一批工具的理由。
        for (const t of ["\n\nMCP 数据源是 sorftime，偏选品，没有广告报表拉取工具。",
                         "那就用本地这份搜索词报表跑，缺的字段回头再补。"]) {
          await beat(320); send("token", { text: t });
        }
        await beat(400);
        send("step", { type: "step", id: "s1", seq: 1, phase: "tool", name: "读取报表",
                       tool: "read_report", status: "running" });
        await beat(2200);
        send("step", { type: "step", id: "s1", seq: 1, phase: "tool", name: "读取报表",
                       tool: "read_report", status: "ok", ms: 2200 });
        send("todos", { todos: [
          { content: "确认数据源与口径", status: "completed" },
          { content: "拉搜索词报表，找浪费最集中的词根", status: "in_progress" },
          { content: "给出否词与竞价的具体动作", status: "pending" },
        ] });
        // ── 写操作审批卡 ──────────────────────────────────────────────
        // ?approval=1 时插一张确认卡。**它此前在验证台里根本渲染不出来** ——
        // 假流从不发 permission_request，于是"审批档位选了放行、卡片长什么样、
        // 点了确认之后流怎么继续"这一整条最要紧的链路，一次都没被验过。
        // ?approval=1 一张；**?approval=3 连发三张** —— 「本会话都允许」那一档下
        // 一轮里连批十几次是常态，而"十几条回执堆在一起长什么样"只有连发才验得到。
        for (let n = 1; n <= wantApprovals; n++) {
          await beat(500);
          send("permission_request", {
            request_id: `req-demo-${n}`, session_id: "s-live", op_type: "lingxing_write",
            title: `把 3 个搜索词加为否定关键词（第 ${n} 批）`, destructive: true,
            preview: "广告活动：Trail Camera - Auto\n否词：cheap camera / free camera / camera app",
            options: [{ key: "approve", label: "批准这一次" },
                      { key: "session", label: "本会话同类都批准" },
                      { key: "deny", label: "拒绝" }],
            expires_at: Math.floor(Date.now() / 1000) + 600,
          });
          await beat(2500);
        }
        // ── 模型把同一段结论整段重抄 ──────────────────────────────────
        // ?restate=1 装成 z-ai/glm-5.3-flash 那种毛病：每次工具调用之后把已经说过
        // 的那张表从头再写一遍，只在末尾添一行。**不铺这一段，"同一张表连出三遍"
        // 在验证台里根本复现不出来**，去重规则也就无从验证。
        // 三稿：4 行 → 5 行（前缀扩写）→ 5 行（一字不差的完全重复），两种都要覆盖。
        if (wantRestate) {
          const head = "\n\n| 事项 | 结论 |\n| --- | --- |\n"
            + "| AI 生图链路 | 你额度用完，暂不可用 |\n"
            + "| 程序化作图 | 可行：宿主机 Python + Pillow |\n"
            + "| matplotlib | 未安装（需要的话 `pip install matplotlib` 可解锁更快的图表绘制） |\n"
            + "| run_python | 是隔离沙箱，文件不落盘，出图不能用 |\n";
          const more = "| 图表内嵌聊天渲染 | 需要管理员在「任务台 → 工作区」绑定目录，当前未绑定 |\n";
          const drafts = [head, head + more, head + more];
          for (let n = 0; n < drafts.length; n++) {
            if (n > 0) {
              send("step", { type: "step", id: `rs${n}`, seq: 10 + n, phase: "tool",
                             name: "执行命令", tool: "run_shell", status: "running" });
              await beat(400);
              send("step", { type: "step", id: `rs${n}`, seq: 10 + n, phase: "tool",
                             name: "执行命令", tool: "run_shell", status: "ok", ms: 400 });
              send("answer_reset", { reason: "tool_call" });
            }
            await beat(300);
            send("token", { text: drafts[n] });
            await beat(500);
          }
        }
        // ── 选项卡 + 追加指令 ─────────────────────────────────────────
        // ?followups=1 时铺这一段。两件事在验证台里都必须**真的发生过**，否则
        // "跑着的时候能不能说话""拿不准时弹的那张卡长什么样"就只能靠读代码判断。
        const followups = wantFollowups;
        if (followups) {
          await beat(400);
          send("question_request", {
            request_id: "q-demo-1", session_id: "s-live",
            timeout_s: 300, expires_at: Date.now() / 1000 + 300,
            questions: [{
              question: "这三组词根按哪种力度处理？",
              header: "处理力度",
              options: [
                { label: "先否词后观察", description: "只加否定精确，7 天后再看竞价", recommended: true },
                { label: "否词 + 降竞价", description: "同时下调 15% 竞价，见效快但波动大" },
              ],
            }],
          });
          // 追加指令：等页面把它送进来（POST /chat/inject 会把文本塞进这个数组）。
          for (let i = 0; i < 40 && !injected.length; i++) await beat(150);
          for (const item of injected) {
            send("injected", { session_id: "s-live", id: item.id, text: item.text,
                               ts: Date.now() / 1000 });
            await beat(200);
            send("token", { text: `\n\n（收到追加要求：${item.text}）` });
          }
        }
        // 一次验收判定：还差两条 —— 界面上那张卡当场变，时间线上补一行。
        if (goalOn) {
          await beat(500);
          send("goal", { session_id: "s-live", phase: "judged",
                         note: "目标还差 2/3 条没达成，继续干。", goal: goalState() });
        }
        await beat(600);
        for (const t of ["\n\n## 先说结论\n\n", "这一周花费涨了 34%，", "其中 28% 来自单次点击成本上升。"]) {
          await beat(500);
          if (halted()) return;
          send("token", { text: t });
        }
        send("final", { session_id: "s-live", turn_id: "t-live",
                        ...(goalOn ? { goal: goalState() } : {}),
                        ...(followups ? {
                          started_ms: Date.now() - 42_000, ended_ms: Date.now(), ms: 42_000,
                          auto_decisions: [{ question: "报表口径按哪个来？", header: "口径",
                                             chosen: "按环比", reason: "timeout" }],
                        } : {}),
                        usage: { prompt_tokens: 9860, completion_tokens: 178,
                                 prompt_cache_hit_tokens: 0, llm_ms: 2500 },
                        context: { used: 11240, window: 128000, percent: 8.8, estimated: true,
                                   model: "deepseek-v4-pro",
                                   breakdown: { system: 1520, tools: 6910, messages: 2810 } } });
        ctrl.close();
      },
    }), { status: 200, headers: { "content-type": "text/event-stream" } });
  };

  /**
   * 活轮日志的回放流（`GET /chat/sessions/{id}/live`）。
   *
   * 形状照抄 agent 的 live_turn.follow：先 live_begin，再把已经发生过的事件按
   * 原顺序补一遍（正文和工具**交错**，这是分段汇报的凭据），最后继续实时跟随。
   */
  const liveStream = () => {
    const enc = new TextEncoder();
    const beat = (ms: number) => new Promise((r) => setTimeout(r, ms));
    return new Response(new ReadableStream({
      async start(ctrl) {
        const send = (event: string, data: unknown) =>
          ctrl.enqueue(enc.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
        send("live_begin", { running: true, seq: 6, dropped: 0,
                             started_ms: Date.now() - 42_000 });
        send("start", { session_id: "s-live", model: "deepseek-v4-pro", read_only: true });
        send("todos", { todos: [
          { content: "确认数据源与口径", status: "completed" },
          { content: "拉搜索词报表，找浪费最集中的词根", status: "in_progress" },
          { content: "给出否词与竞价的具体动作", status: "pending" },
        ] });
        // —— 回放：这一轮在别的标签页里已经跑掉的部分 ——
        send("token", { text: "先确认数据源。本地报表和 MCP 数据源我并行看了一遍。" });
        for (const [i, st] of [["grep", 40], ["read_file", 120], ["run_command", 320]].entries()) {
          send("step", { type: "step", id: "r" + i, seq: i, phase: "tool",
                         name: st[0], status: "ok", ms: st[1] });
        }
        send("token", { text: "\n\nsorftime 没有广告报表拉取工具，改用本地那份搜索词报表。" });
        send("step", { type: "step", id: "r9", seq: 3, phase: "tool", name: "read_report",
                       status: "running" });
        // —— 跟随：回放完之后继续实时往下跑 ——
        await beat(2000);
        send("step", { type: "step", id: "r9", seq: 3, phase: "tool", name: "read_report",
                       status: "ok", ms: 2000 });
        for (const t of ["\n\n## 先说结论\n\n", "这一周花费涨了 34%，", "其中 28% 来自单次点击成本上升。"]) {
          await beat(400); send("token", { text: t });
        }
        send("final", { session_id: "s-live", usage: { prompt_tokens: 9860, completion_tokens: 178 } });
        send("live_end", { ended_ms: Date.now() });
        ctrl.close();
      },
    }), { status: 200, headers: { "content-type": "text/event-stream" } });
  };

  // MainLayout 的健康检查走的是裸 fetch，不经过 axios 实例。
  const realFetch = window.fetch.bind(window);
  window.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.startsWith("/api/agents/")) {
      const reply = mockAgents(url, init);
      if (reply) return Promise.resolve(reply);
    }
    if (url.startsWith("/api/assistant/chat")) {
      return Promise.resolve(sse(["兜底通道", "答的这一段。"]));
    }
    if (/\/api\/ivyea-agent\/chat\/sessions\/[^/]+\/live/.test(url)) {
      return Promise.resolve(liveStream());
    }
    if (url.startsWith("/api/ivyea-agent/chat/stream")) {
      // 发出去的 payload 留一份：附图这类字段"前端明明处理了、agent 却没收到"的
      // 错法不会有任何报错，只能靠量最后一次请求体验到。
      try { (window as any).__lastChatBody = JSON.parse(String(init?.body || "{}")); } catch { /* ignore */ }
      if (agentDown) return Promise.resolve(new Response("agent 未就绪", { status: 503 }));
      return Promise.resolve(agentStream());
    }
    // 市场看板的「实时拉取」：按请求体里的 ASIN / 关键词给一份像样的数据，
    // 不然卡片和表格永远停在空态，验不到数据填满时的版面。
    if (url.startsWith("/api/home/pulse") || url.startsWith("/api/home/keyword-pulse")) {
      let body: any = {};
      try { body = JSON.parse(String(init?.body || "{}")); } catch { /* ignore */ }
      const seed = [...String(body.asin || body.keyword || "x")].reduce((a, c) => a + c.charCodeAt(0), 0);
      const r = (k: number) => ((seed * 9301 + k * 49297) % 233280) / 233280;
      const json = url.startsWith("/api/home/pulse")
        ? {
            current: {
              asin: body.asin, marketplace: body.marketplace || "US", error: null,
              title: body.asin === "B0CYYYY222" ? "便携折叠露营椅 带杯架 承重 150kg" : "折叠桌面台灯 三档调光 USB 充电",
              brand: body.asin === "B0CYYYY222" ? "TrailNest" : "Ivyea Home", image: null,
              price: 24.99 + Math.round(r(1) * 20), bsr: 1200 + Math.round(r(2) * 3000), bsr_category: "Home & Kitchen",
              sub_rank: 30 + Math.round(r(3) * 80), sub_category: "Desk Lamps", est_sales: 400 + Math.round(r(4) * 900),
              rating: 4 + Math.round(r(5) * 8) / 10, review_count: 800 + Math.round(r(6) * 3000), variations: 3,
              coupon: r(7) > 0.5 ? { off: "10%" } : null, deal: null, inventory: null,
            },
            delta: { price: -5, bsr: 720, est_sales: -42, review_count: 18 },
            prev_ts: Date.now() - 86400e3,
          }
        : {
            keyword: body.keyword,
            detail: { data: {
              monthly_search_volume: Math.round(3000 + r(1) * 90000),
              competitionIndex: Math.round(15 + r(2) * 80),
              recommended_cpc_bid: +(0.4 + r(3) * 1.8).toFixed(2),
              purchaseRate: +(0.02 + r(4) * 0.08).toFixed(3),
            } },
            trend: { data: { search_volume_trend: Array.from({ length: 12 }, (_, i) =>
              `2026-${String(i + 1).padStart(2, "0")} search volume ${Math.round(40000 + Math.sin(i / 2 + seed) * 12000 + i * 900)}`) } },
          };
      return Promise.resolve(new Response(JSON.stringify(json), { status: 200, headers: { "content-type": "application/json" } }));
    }
    // 市场调研 / 打法推荐：一条会跑一阵的流，带交叉验证的进度和对比表（表的格式照抄 cross_source.to_markdown）
    if (url.startsWith("/api/market/research") || url.startsWith("/api/playbook/generate")) {
      const body = JSON.parse(String(init?.body || "{}"));
      (window as any).__reportRequest = body;
      const cross: string[] = body.cross_sources || [];
      const enc = new TextEncoder();
      const beat = (ms: number) => new Promise((r) => setTimeout(r, ms));
      return Promise.resolve(new Response(new ReadableStream({
        async start(ctrl) {
          const send = (o: unknown) => ctrl.enqueue(enc.encode(`data: ${JSON.stringify(o)}\n\n`));
          const labels = ["Sorftime", ...(cross.length ? ["卖家精灵"] : [])];
          send({ type: "source", requested: body.data_source, actual: body.data_source,
                 label: cross.length ? "Sorftime · 交叉验证 卖家精灵" : "Sorftime", cross: cross.length ? ["sorftime", ...cross] : [] });
          send({ type: "phase", phase: "collecting" });
          if (cross.length) send({ type: "crosscheck", phase: "start", sources: labels });
          for (let i = 1; i <= 4; i++) {
            await beat(500);
            send({ type: "progress", step: ["keyword_detail", "keyword_trend", "keyword_extends", "category_report"][i - 1], done: i, total: 4 });
            if (cross.length && i === 2) send({ type: "crosscheck", phase: "source", source: "卖家精灵", ok: true });
            if (cross.length && i === 3) send({ type: "crosscheck", phase: "source", source: "Sorftime", ok: true });
          }
          if (cross.length) {
            send({ type: "token", provider: "ivyea-ops", text:
              "## 多源交叉验证\n\n同一组核心指标，2 家数据源各取一遍，程序直接比对（不经过 AI）。\n\n" +
              "| 指标 | Sorftime | 卖家精灵 | 一致性 |\n|---|---:|---:|---|\n" +
              "| 月搜索量 | 41,200 | 39,000 | 一致（差 6%） |\n| 类目月销量 | 120,000 | 92,000 | 有出入（差 26%） |\n" +
              "| 类目均价 | 26.40 | 39.90 | 差异大（差 41%） |\n| 建议 CPC | 1.25 | 1.10 | 有出入（差 13%） |\n| 搜索结果竞品数 | 3,500 | — | 只有一家 |\n\n" +
              "**结论**：能对上的 4 项里，1 项一致、2 项有出入、1 项差异大。差异大的指标下文会把各家的数都列出来，不只用一家。\n\n" +
              "> 各家的统计口径和更新时间不同，10% 以内的出入属正常。\n\n---\n\n" });
            send({ type: "crosscheck", phase: "done", counts: { agree: 1, differ: 2, diverge: 1 }, compared: 4 });
          }
          send({ type: "phase", phase: "synthesizing" });
          for (const t of ["## 一、市场概况\n\n", "月搜索量约 4 万，两家数据一致；", "类目均价 Sorftime 26.4 美元、卖家精灵 39.9 美元，差异大，定价结论需谨慎。\n"]) {
            await beat(400); send({ type: "token", provider: "ivyea-agent", text: t });
          }
          send({ type: "done", provider: "ivyea-agent", elapsed_s: 12.3, data_source: body.data_source,
                 data_source_label: cross.length ? "Sorftime · 交叉验证 卖家精灵" : "Sorftime", cross });
          ctrl.close();
        },
      }), { status: 200, headers: { "content-type": "text/event-stream" } }));
    }
    if (url.startsWith("/api/")) {
      return Promise.resolve(new Response(JSON.stringify(match(url.slice(4))), {
        status: 200, headers: { "content-type": "application/json" },
      }));
    }
    return realFetch(input as RequestInfo, init);
  }) as typeof window.fetch;
}
