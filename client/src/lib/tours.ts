import type { TourStep } from "../components/Tour";

/**
 * Interactive tours, keyed by route pathname. Each board's tour auto-runs on the
 * user's first visit (once, remembered in localStorage) and can be replayed via
 * the "?" button in the top bar.
 *
 * Steps target elements by a stable CSS selector (existing class or a
 * `[data-tour="…"]` attribute added on the element); a step without `sel` shows
 * a centered intro card. A selector that matches nothing also renders centered,
 * so steps degrade gracefully.
 *
 * To add a board: add an entry here (+ tag its key element with `data-tour="…"`
 * if it has no stable class).
 */
// 市场看板的引导。"/" 也指向它（"/" 只做落地分流，键留着让老的已看过记录继续有效）。
const DASHBOARD_TOUR: TourStep[] = [
  { title: "市场看板", body: "看别人：大盘趋势、关键词、竞品、自有 ASIN。数据来自 Sorftime，按站点取数。" },
  { sel: '[data-tour="home-source"]', title: "数据源与站点", body: "右上角切换。换了之后整页重新取数。" },
  { sel: ".home-tabs", title: "四个标签", body: "大盘（趋势 + 类目快照）、关键词、竞品、自有 ASIN。点 ASIN 能进它的详情页。" },
];

const STORE_TOUR: TourStep[] = [
  { title: "我的店铺", body: "看自己：促销日历、广告看板、优化建议、工单。数据来自领星，按店铺取数。" },
  { sel: '[data-tour="home-ops-status"]', title: "连接状态", body: "红色表示领星连不上，点「怎么修」看原因。凭证和开关在「领星工具 → 配置」。" },
  { title: "改投放走工单", body: "广告看板里的调整会生成工单：护栏 → 复核 → 你确认 → 留回滚快照。待确认的张数挂在「工单」上。" },
];

export const TOURS: Record<string, TourStep[]> = {
  // ── 任务台 ────────────────────────────────────────────────────────────────
  "/console": [
    {
      title: "任务台 · 一个入口把活派出去",
      body: "不用再想「这件事该去哪个板块」。直接说需求，Ivyea 会自己挑技能、调板块能力去拿真实数据，再把结论给你。",
    },
    { sel: ".cc-scenes", title: "不知道说什么？点场景", body: "这些是常见的开场，点一下就把提示词填进输入框，改改就能发。" },
    { sel: ".cc-bar", title: "输入框下面这一行是真开关", body: "工作区 / 审批档位 / 模型，选了就真的按那个跑。审批分三档：默认「只读」只分析绝不动数据；「审批放行」每次写入弹确认卡；「完全放行」这一轮直接执行。技能按对话自动匹配，不用挑。" },
    { sel: '[data-tour="console-new"]', title: "开新任务", body: "换个话题就点「新建任务」，上一轮的上下文不会串进来。" },
    { title: "问答和作图也在这里", body: "不需要工具的纯写作/问答直接问就行。说「画一张主图」会自动调生图链路，出的图就显示在回答里；贴一张图再说怎么改，就是在你这张图上改图。点回答里的图可以拿它接着改。" },
  ],

  // ── 能力市场 ──────────────────────────────────────────────────────────────
  "/capabilities": [
    { title: "能力市场", body: "Agent 能用什么，都摊在这一页：技能、社区市场、MCP、智能体、授权。看得见才谈得上组合。" },
    { sel: ".home-tabs", title: "五类能力", body: "技能=可复用的做法（原「Skill 中心」已并进来）；社区市场=别人做好的方法装过来；MCP=连数据和工具的通道；智能体=主脑模型；授权=数据源密钥状态。" },
    { sel: ".cap-seg", title: "技能的三个动作", body: "同一批技能，三件事：「运行」填参数就跑、「创建」一句话生成、「管理」编辑文件和快照。以前这三块在单独的 Skill 中心里，同一批技能被列了三遍。" },
    { title: "用起来", body: "Agent 内置技能点「在任务台用」会带着它跳回任务台并预选好；自己的技能在「运行」里直接填参数执行。" },
  ],

  // ── 定时任务 ──────────────────────────────────────────────────────────────
  "/schedules": [
    { title: "定时任务", body: "到点让 Agent 自己跑一轮，结果留在运行历史里等你看。比如每天早上跑一遍广告巡检。" },
    { sel: ".sch-notice", title: "始终只读（重要）", body: "没人在屏幕前的时候，Agent 只会巡检、分析、把要改的列清楚，绝不会真的动线上数据。要落地就看完结果再去对应板块执行。" },
    { sel: ".sch-presets", title: "不用手写 cron", body: "常用节奏点一下就好；也可以自己写 cron，下面会实时告诉你接下来几次什么时候跑。" },
    { title: "先试一次", body: "建好后点「立即运行」，不用等到点也能验证它写得对不对。" },
  ],

  // ── 控制台总览（运营驾驶舱）───────────────────────────────────────────────
  "/dashboard": DASHBOARD_TOUR,
  "/store": STORE_TOUR,
  // "/" 现在只是按外壳模式分流的落地跳转，几乎停不住；键留着是为了老的
  // "已看过" 记录（ivyea-tour:/）仍然有效。**必须和 /dashboard 共用同一份步骤** ——
  // 这里以前是手抄的第二份，于是驾驶舱改版之后它还在讲"五个标签页"。
  "/": DASHBOARD_TOUR,

  // ── 系统配置 ───────────────────────────────────────────────────────────────
  "/hub-settings": [
    { title: "系统配置：全站的总开关", body: "这里集中配置模型、数据源、集成路径等。每个区块独立保存，点该区块的「保存」即时生效。新用户重点看下面两处。" },
    { sel: '[data-tour="settings-fallback"]', title: "★ 全局兜底大模型（最重要）", body: "所有板块文本 AI 的统一出口。选一个 provider（推荐 DeepSeek：快、便宜、国内直连）+ 填 Key，全站 AI 立即可用。数据源 Key（Sorftime）也在附近的「数据源」区配。" },
    { sel: '[data-tour="settings-health"]', title: "健康检查", body: "一眼看清各服务与 AI 链的就绪状态（文本链 / 全局兜底 / 视觉）。配完回这里确认对应项变绿即可。" },
  ],

  // ── 市场调研 ───────────────────────────────────────────────────────────────
  "/market": [
    { title: "市场调研", body: "输入关键词或 ASIN，一键生成结构化的市场调研报告（市场规模、竞争格局、机会风险、SWOT、行动清单）。" },
    { sel: ".market-query-input", title: "输入调研对象", body: "选「关键词 / ASIN」模式，填入内容，并在右侧选数据源与站点。" },
    { sel: ".market-btn-submit", title: "生成报告", body: "点这里开始生成。AI 优先走「全局兜底大模型」，再按配置回退到可选外部 Agent，过程会流式输出。" },
    { title: "深入分析 & 历史", body: "出报告后，报告下方会出现「深入分析」：选一个角度 + 智能体，把整份报告带进「智能体会话」继续追问。历史记录自动保存，可随时载入 / 导出。" },
  ],

  // ── Listing 工作台 ───────────────────────────────────────────────────────────
  "/listing": [
    { title: "Listing 工作台", body: "从产品采集到 Listing 文案、图文整套直出和交付的生产流水线，按 ① 素材与洞察 → ② Listing 文案 → ③ 视觉套图 → ④ 交付推进。" },
    { sel: '[data-tour="listing-tabs"]', title: "四步流程", body: "视觉套图会自动使用前两步内容和白底产品图，并把手动创意需求编译成整套统一的最终生图提示词。" },
    { title: "开始：新建 / 选 ASIN", body: "左侧填 ASIN 新建项目，点「采集 ASIN 数据」开始。采集、分析、文案、生图全部在服务端后台运行——可以随时刷新或离开页面，回来自动恢复进度；产品信息修改后自动保存。" },
  ],

  // ── 打法推荐 ───────────────────────────────────────────────────────────────
  "/playbook": [
    { title: "打法推荐", body: "输入产品词或竞品 ASIN + 目标售价，生成一份纯白帽站内打法手册：选品定价、关键词布局、广告结构、节奏排期、广告批量表。" },
    { sel: ".market-query-input", title: "输入产品词 / 竞品 ASIN", body: "选「关键词 / ASIN」模式填入；右侧的「目标售价」必填（USD），成本选填。" },
    { sel: ".market-btn-submit", title: "生成手册", body: "点这里生成。出报告后有「深入分析」（落地执行 / 广告细化 / 风险推演）、历史记录、以及 .csv 广告批量表导出。" },
  ],

  // ── 分析工具 ───────────────────────────────────────────────────────────────
  "/tools": [
    { title: "分析工具", body: "三组工具：① ASIN 深度审计  ② 广告 search-term 审计  ③ 深入分析小工具（关键词竞争 / 竞品流量 / 流量诊断 / 评论聚类 / Listing 改写）。" },
    { sel: '[data-tour="tools-asin"]', title: "ASIN 深度审计", body: "输入竞品 ASIN，由 Agent（hermes + MCP 抓数据）生成 COSMO/Rufus 维度审计报告。需要能调工具的本地 hermes，纯文本模型替代不了抓数据。" },
    { title: "广告审计 & 深入分析", body: "往下还有「广告 search-term 审计」（上传 SP/SB/SD 搜索词 xlsx 做根因分析）和「深入分析小工具」。多数出报告后可一键带入「智能体会话」深挖。" },
  ],

  // ── 领星 ERP ─────────────────────────────────────────────────────────────────
  // 板块已并入运营驾驶舱，这三步的内容并进了 DASHBOARD_TOUR。这里不能留一个
  // "/lingxing" 键：MainLayout 用的是 TOURS[location.pathname] 精确匹配，而
  // /lingxing 现在只是个重定向，那个键永远取不到 —— 留着就是纯死代码。

  // ── Skill 中心 ───────────────────────────────────────────────────────────────
  // Skill 中心的引导并进了能力市场（见 "/capabilities"）。

  // AI 问答 / AI 生图的引导跟着板块一起并进了任务台（见 "/console"）。

  // ── 智能体会话 ───────────────────────────────────────────────────────────────
  "/agents": [
    { title: "外部智能体", body: "这里保留 Claude Code / Hermes / Codex 等外部 CLI 的完整会话界面：多会话、流式输出、工具可视化、文件上传（≤300MB）、resume。" },
    { title: "怎么用", body: "左侧新建 / 切换会话，顶部选 provider（claude / hermes / codex），底部输入框发消息。默认 IvyeaAgent 会话和知识库在右下角常驻图标里。" },
    { title: "前提", body: "外部 CLI 是可选增强项；新部署不再要求安装 Hermes/GBrain/Ollama。" },
  ],

  // ── 知识库工作台 ─────────────────────────────────────────────────────────────
  "/brain": [
    { title: "知识库工作台", body: "上传、粘贴、URL 入库、编辑、搜索，以及基于知识库的对话。" },
    { sel: ".tabs", title: "功能标签", body: "对话 / 上传 / 搜索 / 页面 / 模板 / 概览 / 设置。右下角 IvyeaAgent 知识库页可把 ~/brain 迁移到 ~/.ivyea/knowledge。" },
    { title: "配置", body: "不需要任何配置——知识库由内置的 IvyeaAgent 提供，装完即用，语义检索也是自带的。" },
  ],

  // ── 服务器终端 ───────────────────────────────────────────────────────────────
  "/terminal": [
    { title: "服务器终端", body: "浏览器内的真实 PTY 终端，直接在服务器上敲命令。仅管理员、谨慎授权。（仅 Linux；Windows 不支持 PTY。）" },
    { sel: ".terminal-session-list", title: "终端列表", body: "左侧是终端会话列表，可新建 / 切换多终端。" },
    { sel: ".terminal-main", title: "主终端", body: "中间是主终端画面；右侧支持会话快照（定时抓取 tmux 画面，断线也能回看）。" },
  ],

  // ── 服务器监控 ───────────────────────────────────────────────────────────────
  "/servmon": [
    { title: "服务器监控", body: "查看服务器 CPU / 内存 / 磁盘 / 流量 / 进程占用，可对高占用进程执行停止。" },
    { sel: ".proc-table-wrap", title: "进程列表", body: "按占用排序的进程表。对高占用进程可停止——会先提示影响并二次确认，避免误杀。" },
  ],


  // ── 用户管理 ───────────────────────────────────────────────────────────────────
  "/users": [
    { title: "用户管理", body: "多用户与 RBAC：新增 / 禁用用户、重置密码、按板块授权（带 🔒 的板块默认仅管理员，可在此逐项开放给指定用户）。" },
    { sel: ".cat-table-wrap", title: "用户列表 & 授权", body: "这里列出所有用户。新增用户后，可逐板块勾选授予其访问权限。" },
  ],

};

/** Whether a board at `pathname` has a tour. */
export function hasTour(pathname: string): boolean {
  return Array.isArray(TOURS[pathname]) && TOURS[pathname].length > 0;
}
