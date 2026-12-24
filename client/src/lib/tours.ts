export type TourStep = {
  /** CSS selector of the element to highlight. Omit for a centered intro step. */
  sel?: string;
  title: string;
  body: string;
  /** Extra padding around the highlight box, px. */
  pad?: number;
};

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
  { title: "我的店铺", body: "用领星本机账号看库存、销量和售价。数据仓里已查过的商品会直接显示。" },
  { sel: '[data-tour="home-ops-status"]', title: "选择数据来源", body: "选「本机账号」登录并读取商品列表。要看完整店铺、广告和利润，切换到「领星 API」。" },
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

  // ── 自动化（原定时任务）────────────────────────────────────────────────────
  "/automation": [
    { title: "自动化", body: "左边每一行直接写着那个环节这次的结论：有几件事要处理、没事、没数据，还是出错了。" },
    { sel: ".auto-detail", title: "完整报告在右边", body: "数字由程序算好，AI 只负责看出问题。每条要处理的事都带依据和能点的按钮；处理过的、这次消失的也会写明。" },
    { title: "启用、改参数、立即跑", body: "右上角三个按钮。后台运行永远只读；会改真实数据的动作一律停在「待确认」等你点。" },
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
    { title: "系统配置：先把连接连上", body: "最上面一排是连接卡：全局智能体、领星、亚马逊、市场数据、飞书。每张卡只问两三项，点「连接」会保存并真查一次，连没连上、错在哪一眼就能看到。" },
    { sel: '#connections', title: "★ 先选全局智能体", body: "全站 AI 都跟它走。本机装了 Claude Code / Codex 这些命令行就直接选；用内置的 IvyeaAgent 就在卡里选一家模型厂商（国内推荐 DeepSeek，直连、便宜）+ 填 Key。出错时卡片会写明是登录失效、余额不足还是网络不通。" },
    { sel: '#more', title: "其余设置都在这里", body: "看图模型、生图模型、通知、外观、用户管理……一行一项，点开才展开。用不到的不用管。" },
  ],

  // ── 市场调研 ───────────────────────────────────────────────────────────────
  "/market": [
    { title: "市场调研", body: "输入关键词或 ASIN，一键生成结构化的市场调研报告（市场规模、竞争格局、机会风险、SWOT、行动清单）。" },
    { sel: ".market-query-input", title: "输入调研对象", body: "选「关键词 / ASIN」模式，填入内容，并在右侧选数据源与站点。" },
    { sel: ".market-btn-submit", title: "生成报告", body: "点这里开始生成。由主脑写，过程会流式输出。" },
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
    { sel: '[data-tour="tools-asin"]', title: "ASIN 深度审计", body: "输入竞品 ASIN，由 IvyeaAgent 取数并生成 COSMO/Rufus 维度的审计报告。" },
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
    { title: "外部智能体", body: "在一个文件夹里用 Claude Code、Codex、Hermes 改文件、写代码、跑命令。查数据、做运营的事去任务台更顺手。" },
    { title: "先看能不能用", body: "首屏每张卡写着装没装、登录没有、什么版本。差什么，卡上就有对应的按钮：安装、登录或去配置。" },
    { title: "添加文件夹", body: "点左上角的 + 选一个文件夹，就能在里面开会话。这台机器上用过的会话会自动出现在左边。" },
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
