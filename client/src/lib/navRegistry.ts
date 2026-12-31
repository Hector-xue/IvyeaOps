/**
 * 板块注册表 —— 全站唯一的板块真相源。
 *
 * 改造前这些信息散在四张互相平行、必须手工保持同步的表里：
 *   - MainLayout 的 `NAV`              侧边栏分组与 RBAC
 *   - MainLayout 的 `PATH_LABEL`       顶栏面包屑
 *   - MainLayout 的 `KEEP_ALIVE_BOARDS` 常驻挂载的长任务板块
 *   - lib/tours 的 `TOURS`             各板块引导（仍留在原处，这里只判断有无）
 *
 * 现在一个板块 = 一条 `BoardEntry`。两套外壳（新的 Agent 优先三栏 / 旧的分组
 * 侧边栏）都从这张表派生，所以「回退到旧壳」永远和新壳看到同一批板块、同一套
 * 权限语义 —— 不会出现一边能进、另一边进不去的偏差。
 */

/** 侧边栏分区。console/capability/automation 是新壳的一级项；tools/admin 收进「更多工具」。 */
export type NavGroup = "console" | "capability" | "automation" | "tools" | "admin";

/** 旧壳的分组标题 —— 回退时按它还原成改造前那四段。 */
/**
 * 「全部工具」与旧壳侧栏的分段。2026-11 整改后收成三段：运营 / 知识 / 系统
 * （原「工具 / AI & 系统 / 小工具 / 管理」四段里，小工具只剩头程比价、管理里混着
 * 资讯，两者都已下线）。
 */
export type LegacySection = "运营" | "知识" | "系统";

/** 任务台首页的场景芯片：点一下把 prompt 填进输入框。 */
export type SceneChip = {
  icon: string;
  label: string;
  prompt: string;
};

export type BoardEntry = {
  /** 链接目标，可带 query（如 /brain?tab=governance）。 */
  to: string;
  /** 用于路由匹配和面包屑的纯 pathname；省略时取 `to` 的 ? 之前部分。 */
  path?: string;
  /**
   * 图标名，对应 components/Icon.tsx 里那张表（不是字符字形）。
   * 这里存名字而不是组件：注册表是纯数据，不该 import React。
   */
  icon: string;
  label: string;
  /** 一句话说它是干什么的，板块目录里显示。 */
  desc?: string;
  group: NavGroup;
  /** 顶栏面包屑文案（如 "~/首页"）；省略则显示 "~/"。 */
  pathLabel?: string;
  /** true = 仅管理员可见（非管理员需在 permissions 里拿到 `key`）。语义与改造前的 canSee 完全一致。 */
  admin?: boolean;
  /** 可授权的模块 key，对应后端 MODULE_CATALOG。 */
  key?: string;
  /** 长任务板块：首次访问后常驻挂载、切走仅隐藏，保住进行中的轮询/流式任务。 */
  keepAlive?: boolean;
  /** 终端 / 外部智能体：常驻挂载以保住 WebSocket 与会话状态。 */
  persistent?: boolean;
  /** 需要整页布局（.content-fullpage）。 */
  fullPage?: boolean;
  /** false = 该板块属于后续阶段，尚未建成，两套外壳都不渲染。 */
  ready?: boolean;
  /** 旧壳分组；缺省表示旧壳里本来就没有这一项（新增的一级项）。 */
  legacySection?: LegacySection;
  /** 出现在任务台 hero 的场景芯片。 */
  scene?: SceneChip;
};

/**
 * 全部板块。**tools/admin 两组的相对顺序与改造前的 NAV 逐条一致** —— 回退旧壳时
 * 侧边栏必须和改造前长得一模一样。
 */
export const BOARDS: BoardEntry[] = [
  // ── 新壳一级项 ────────────────────────────────────────────────────────────
  {
    to: "/console", icon: "console", label: "任务台", group: "console",
    pathLabel: "~/任务台", admin: true, key:"agents", fullPage: true, ready: true,
  },
  {
    // Bot 中控台：一句目标拆成任务白板，自动派给本机各家智能体 / ops 程序，验收、找人、汇报。
    // 进去之后侧栏整条换成它自己的（layouts/sidebarSlots）。旧壳不加 —— 旧壳要和改造前一模一样。
    to: "/bots", icon: "bots", label: "Bot 中控台", desc: "一句目标拆成任务白板，自动派给各家智能体干完再汇报",
    group: "console", pathLabel: "~/Bot 中控台", admin: true, key: "agents", ready: true,
  },
  {
    to: "/capabilities", icon: "capability", label: "能力市场", group: "capability",
    pathLabel: "~/能力市场", ready: true,
  },
  {
    // 收件箱：审批 / 工单 / 连接失败 / 异动 / 定时任务结果收到一处，侧栏带未读数。
    to: "/inbox", icon: "bell", label: "收件箱", group: "automation",
    pathLabel: "~/收件箱", ready: true,
  },
  {
    to: "/approvals", icon: "approval", label: "待审批", group: "automation",
    pathLabel: "~/待审批", admin: true, key: "agents", ready: true,
  },
  {
    // 原「定时任务」：按业务线看各个自动化环节（定时任务模板、后台同步、买家来信……）。
    // 旧路由 /schedules 跳到这里。
    to: "/automation", icon: "schedule", label: "自动化", group: "automation",
    pathLabel: "~/自动化", admin: true, key: "agents", ready: true,
  },

  // ── 工具（旧壳「工具」段，顺序不变）───────────────────────────────────────
  // 运营驾驶舱。改造前它挂在 "/"；现在 "/" 变成按外壳模式分流的落地跳转，
  // 驾驶舱有了自己的固定地址，两套外壳都能稳定链到它。
  {
    // 经营分析：生意整体怎么样、为什么（领星产品表现按天入本地仓）。只有管理员 ——
    // 和我的店铺一样是自家经营数据，后端 /api/bi 挂着 require_admin。
    to: "/bi", icon: "bi", label: "经营分析", desc: "销售、广告、利润看板", group: "tools", legacySection: "运营",
    pathLabel: "~/经营分析", admin: true, ready: true,
  },
  {
    to: "/dashboard", icon: "home", label: "市场看板", desc: "大盘、关键词、竞品", group: "tools", legacySection: "运营",
    pathLabel: "~/市场看板", ready: true,
    // 原「领星 ERP」板块的场景芯片。板块并进来了，芯片就得跟过来 ——
    // sceneChips() 是从这张表派生的，跟着板块一起删掉的话，任务台首页会
    // 静默少一个入口，而且没有任何地方会报错。
    scene: {
      icon: "ad-waste", label: "广告浪费诊断",
      prompt: "拉一下最近 7 天的领星广告大盘，找出高花费零转化的低效项并给出可执行的调整方案。",
    },
  },
  {
    to: "/warehouse", icon: "warehouse", label: "本机数据仓", desc: "查 ASIN、关键词和领星店铺商品", group: "tools", legacySection: "运营",
    pathLabel: "~/本机数据仓", ready: true,
  },
  {
    // 我的店铺：原驾驶舱的经营侧（领星）。只有管理员 —— 广告看板能发起会改线上
    // 投放的调整，后端 /api/cockpit 与 /api/lingxing 也有真闸。
    to: "/store", icon: "store", label: "我的店铺", desc: "领星账号查库存与销量，API 看广告、利润和工单", group: "tools", legacySection: "运营",
    pathLabel: "~/我的店铺", admin: true, ready: true,
  },
  {
    to: "/market", icon: "market", label: "市场调研", desc: "词和 ASIN 的调研", group: "tools", legacySection: "运营",
    pathLabel: "~/市场调研", keepAlive: true, ready: true,
    scene: {
      icon: "market", label: "市场调研",
      prompt: "帮我对「」这个关键词做一份美国站市场调研报告，用市场调研板块的真实数据。",
    },
  },
  {
    to: "/shopping", icon: "shopping", label: "AI 购物推荐监测", desc: "购物场景、推荐竞品和 Listing 验证",
    group: "tools", legacySection: "运营", pathLabel: "~/AI 购物推荐监测", admin: true, ready: true,
  },
  {
    to: "/playbook", icon: "playbook", label: "打法推荐", desc: "打法和投放节奏", group: "tools", legacySection: "运营",
    pathLabel: "~/打法推荐", keepAlive: true, ready: true,
    scene: {
      icon: "playbook", label: "打法推荐",
      prompt: "帮我给「」这个产品出一份美国站的站内打法方案，售价按 USD 计。",
    },
  },
  {
    to: "/keywords", icon: "hash", label: "关键词策略", desc: "广告分组、出价和否定词", group: "tools", legacySection: "运营",
    pathLabel: "~/关键词策略", keepAlive: true, ready: true,
    scene: {
      icon: "hash", label: "关键词策略",
      prompt: "帮我给 ASIN  出一套美国站的广告关键词策略：分组、出价和否定词。",
    },
  },
  {
    to: "/listing", icon: "listing", label: "Listing 工作台", desc: "采集、文案、整套主图", group: "tools", legacySection: "运营",
    pathLabel: "~/Listing 工作台", admin: true, key: "listing", ready: true,
    scene: {
      icon: "listing", label: "Listing 诊断",
      prompt: "ASIN  这条 Listing 为什么不转化？帮我拉真实数据做质量诊断。",
    },
  },
  {
    to: "/image-translate", icon: "translate", label: "图片翻译", desc: "图里的字换成别的语言", group: "tools", legacySection: "运营",
    pathLabel: "~/图片翻译", admin: true, key: "image-translate", ready: true,
  },
  {
    to: "/tools", icon: "analysis", label: "分析工具", desc: "审计、流量、评论分析", group: "tools", legacySection: "运营",
    pathLabel: "~/分析工具", admin: true, key: "tools", keepAlive: true, ready: true,
    scene: {
      icon: "analysis", label: "关键词竞争",
      prompt: "帮我分析「」这个关键词在美国站的竞争格局，并给出切入建议。",
    },
  },
  // 「领星 ERP」板块已并入运营驾驶舱（2026-08-29）—— 它和驾驶舱本来就是同一件事的
  // 两半：驾驶舱负责"看"，领星负责"数据从哪来 + 怎么落地"。最刺眼的是工单：在广告
  // 看板点「调预算」生成的工单，此前得切到另一个板块才能确认，两边连跳转都没有。
  // /lingxing 保留为重定向（见 App.tsx），带 ?tab= 的老书签会落到对应位置。
  // Skill 中心并入能力市场的「技能」标签（2026-08-17）—— 同一批技能此前被列了三遍，
  // 还分在两个板块里。/skill-hub 重定向过去，老书签不会 404。

  // ── AI & 系统（旧壳第二段）────────────────────────────────────────────────
  // AI 问答 / AI 生图不再是独立板块 —— 问答就是任务台不带工具的那一档，作图由
  // 任务台的 image_generate 工具调同一条链路（两条路由重定向到 /console）。
  {
    to: "/brain?tab=governance", path: "/brain", icon: "brain", label: "知识库", desc: "资料、问答、记忆",
    group: "tools", legacySection: "知识",
    pathLabel: "~/知识库", admin: true, key: "brain", ready: true,
  },
  {
    to: "/terminal", icon: "terminal", label: "服务器终端", desc: "在网页里用命令行", group: "tools", legacySection: "系统",
    pathLabel: "~/服务器终端", admin: true, key: "terminal", persistent: true, ready: true,
  },
  {
    to: "/servmon", icon: "monitor", label: "服务器监控", desc: "进程、内存、用量", group: "tools", legacySection: "系统",
    pathLabel: "~/服务器监控", admin: true, key: "servmon", ready: true,
  },
  {
    to: "/agents", icon: "agents", label: "外部智能体", desc: "Claude Code、Codex 等", group: "tools", legacySection: "系统",
    pathLabel: "~/外部智能体", admin: true, key: "agents",
    persistent: true, fullPage: true, ready: true,
  },


  // ── 管理（旧壳第四段）─────────────────────────────────────────────────────
  // 「用户管理」收进了系统配置（左下角账户 → 系统配置 → 用户与权限）。
  // /users 路由保留给老链接，只是不再占侧栏一格。
  /*
   * 「系统配置」曾经在这里，**已撤掉**。
   *
   * 左下角账户菜单里本来就有一个入口，而且那个入口开的是对话框 ——
   * SettingsDialog 懒加载的就是 pages/workbench/HubSettings 本身，同一个组件、
   * 同一套内容，改个配置不必把人从当前工作里赶出去。侧栏再放一个，就是同一件事
   * 两个入口，而两个入口迟早各自演化。
   *
   * 路由 /hub-settings 保留着（深链、引导、别处的「前往系统配置」都还指着它），
   * 只是不再出现在导航里。
   */
];

/** `to` 去掉 query 后的 pathname。 */
export function boardPath(b: BoardEntry): string {
  return b.path ?? b.to.split("?")[0];
}

/**
 * 有路由但不在侧边栏里的板块（从别处跳进去）。只为面包屑存在。
 * 改造前这些也只在 PATH_LABEL 里出现，行为一致。
 */
const EXTRA_PATH_LABELS: Record<string, string> = {
  // 重定向那一瞬间也别显示成 "~/"（看着像走丢了）。
  "/lingxing": "~/我的店铺",
  "/asin": "~/ASIN",
};

const PATH_LABELS: Record<string, string> = (() => {
  const map: Record<string, string> = { ...EXTRA_PATH_LABELS };
  for (const b of BOARDS) {
    if (b.pathLabel) map[boardPath(b)] = b.pathLabel;
  }
  return map;
})();

/**
 * 顶栏面包屑。精确匹配优先；没登记过就按最长前缀回退到父板块 ——
 * 之前 /skill/browse 这类子路由一律显示成 "~/"，看着像走丢了。
 */
export function pathLabel(pathname: string): string {
  const exact = PATH_LABELS[pathname];
  if (exact) return exact;
  let best = "";
  for (const key of Object.keys(PATH_LABELS)) {
    if (key !== "/" && pathname.startsWith(key + "/") && key.length > best.length) best = key;
  }
  return best ? PATH_LABELS[best] : "~/";
}

const READY = BOARDS.filter((b) => b.ready !== false);

/** 长任务板块：首次访问后常驻挂载、切走仅隐藏。 */
export const KEEP_ALIVE_PATHS: string[] = READY.filter((b) => b.keepAlive).map(boardPath);

/** 常驻挂载以保住 WebSocket / 会话状态的板块（终端、外部智能体）。 */
export const PERSISTENT_PATHS: string[] = READY.filter((b) => b.persistent).map(boardPath);

const FULL_PAGE = new Set(READY.filter((b) => b.fullPage).map(boardPath));

/** 该路径是否需要整页布局（.content-fullpage）。 */
export function isFullPage(pathname: string): boolean {
  return FULL_PAGE.has(pathname);
}

/** 可见性判定 —— 语义与改造前 MainLayout 的 canSee 逐字一致。 */
export type Visibility = { isAdmin: boolean; permissions: string[] };

export function canSee(b: BoardEntry, v: Visibility): boolean {
  if(b.to==="/capabilities") return v.isAdmin || v.permissions.some(k=>k==="agents" || k==="skill-hub");
  return v.isAdmin || !b.admin || (!!b.key && v.permissions.includes(b.key));
}

export type NavSection = { title: string; items: BoardEntry[] };

/** 旧壳侧边栏：改造前那四段，顺序与内容不变。 */
export function classicSections(v: Visibility): NavSection[] {
  const order: LegacySection[] = ["运营", "知识", "系统"];
  return order
    .map((title) => ({
      title,
      items: READY.filter((b) => b.legacySection === title && canSee(b, v)),
    }))
    .filter((s) => s.items.length > 0);
}

/** 新壳侧边栏的一级项（任务台 / 能力市场 / 收件箱 / 待审批 / 自动化）。 */
export function primaryItems(v: Visibility): BoardEntry[] {
  const groups: NavGroup[] = ["console", "capability", "automation"];
  return READY.filter((b) => groups.includes(b.group) && canSee(b, v));
}

/**
 * 新壳「更多工具」折叠组 —— 收纳全部现有板块。内部仍按旧壳的四段分小节，
 * 老用户按原来的记忆就能找到东西。
 */
export function toolSections(v: Visibility): NavSection[] {
  const order: LegacySection[] = ["运营", "知识", "系统"];
  return order
    .map((title) => ({
      title,
      items: READY.filter(
        (b) => (b.group === "tools" || b.group === "admin") && b.legacySection === title && canSee(b, v),
      ),
    }))
    .filter((s) => s.items.length > 0);
}

/** 任务台 hero 的场景芯片。 */
export function sceneChips(v: Visibility): (SceneChip & { to: string })[] {
  return READY.filter((b) => b.scene && canSee(b, v)).map((b) => ({ ...b.scene!, to: b.to }));
}

/** 「新建任务」按钮广播的事件名 —— 任务台监听它来开一轮新会话。 */
export const CONSOLE_NEW_EVENT = "ivyea-ops:console-new";

// ---------------------------------------------------------------------------
// 外壳模式
//
// "console" = Agent 优先的新外壳；"classic" = 改造前的分组侧边栏。两者渲染的板块
// 完全一致（都从上面这张表派生），只是组织方式不同 —— 所以回退永远不会让某个
// 板块消失，也不会改变谁能看见它。存在本地，出问题一个开关就能退回去，不用发版。
// ---------------------------------------------------------------------------
export type ShellMode = "console" | "classic";
export const SHELL_KEY = "ivyea-ops.shell";

export function readShellMode(): ShellMode {
  try {
    return localStorage.getItem(SHELL_KEY) === "classic" ? "classic" : "console";
  } catch {
    return "console";
  }
}

export function writeShellMode(mode: ShellMode): void {
  try { localStorage.setItem(SHELL_KEY, mode); } catch { /* ignore */ }
}

/**
 * 登录后的落地页。新外壳落到任务台；退回经典外壳的人还是落到运营驾驶舱 ——
 * 和改造前看到的第一屏一模一样。
 */
export function landingPath(): string {
  return readShellMode() === "classic" ? "/dashboard" : "/console";
}
