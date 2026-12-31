import {
  Menu,
  Activity, ArrowUpCircle, BarChart3, Blocks, BookOpen, Bot, CirclePlus, ClipboardCheck,
  Database, FileDiff, FileText, FolderOpen, Globe, HelpCircle, Image as ImageIcon,
  Languages, LayoutGrid, LayoutPanelLeft, LayoutTemplate, ListChecks, LogOut,
  MessageCircleQuestion, Palette, PanelLeftClose, PanelLeftOpen, Plus,
  Settings, Sparkles, Target, Terminal, TrendingDown, Type, Users,
  Timer, History, Flag, Search, X, Pin,
  ArrowUp, Cpu, Download, Eye, Paperclip, Square, ShieldCheck, Zap,
  Ban, Brain, Check, ChevronDown, ChevronUp, FilePen, GitBranch, Link2, Plug,
  RefreshCw, Copy, Wrench, ExternalLink, Undo2, Store, Bell, LineChart, Package, Wallet, PieChart, Mail,
  ChevronRight, ChevronLeft, ArrowRight, ArrowUpRight, TrendingUp, Star, AlertTriangle, Info, Maximize2, Minimize2, SquareKanban, ArrowLeft, Play, Pause, Video, MessageSquare, Webhook,
  ArrowLeftRight, Leaf, Trash2, Pencil, ArrowDown, CircleCheck, CircleDot, Circle,
  MousePointerClick, Coins, Percent, Gauge, ShoppingBag, Hash,
  type LucideIcon,
} from "lucide-react";
import type { ComponentType } from "react";
import {
  AdTermsGlyph, AuditGlyph, CompetitorGlyph, HistoryGlyph, KeywordGlyph, ReviewsGlyph, RewriteGlyph,
  SelectionGlyph, SpecGlyph, TrafficGlyph, type GlyphProps,
} from "./toolGlyphs";

/** lucide 的图标和自己画的（components/toolGlyphs）都满足这个形状。 */
type IconComponent = LucideIcon | ComponentType<GlyphProps>;

/**
 * 全站图标表。
 *
 * ── 为什么从字符字形换成 SVG ──────────────────────────────────────────────
 * 改造前所有图标都是**字符字形**（◆ ◈ ✓ ⏱ ⊞ ⊕），它们有三个躲不掉的问题：
 *   ① 粗细跟着正文字体走 —— 换个字体，一半图标变细一半变粗；
 *   ② 基线是文字基线，和旁边的中文标签对不齐，永远差那么一两个像素；
 *   ③ 它们是**字体里的字**，字体里没有就是豆腐块。⏱ ☑ ⚑ 这几个在 Windows
 *      的默认中文字体里就是空心方框 —— 用户截图里那几个 □ 就是这么来的。
 * lucide 是 24×24 网格上统一 2px 描边的 SVG，三个问题一次全没了。
 * 它本来就在依赖里（agents 子树在用），换过来不新增任何包。
 *
 * ── 为什么是"名字 → 组件"的一张表，而不是各处直接 import ─────────────────
 * 板块注册表（lib/navRegistry）是纯数据，不该 import React 组件；而且图标名要能
 * 存进配置、传过 props、出现在 JSON 里。所以注册表里存**名字**，这里做唯一的
 * 名字→组件映射。认不出的名字回落到一个中性图标，绝不崩、也绝不留空白。
 */
const ICONS: Record<string, IconComponent> = {
  // ── 一级项 ──
  // 「新建任务」是侧栏唯一的主动作，用⊕（"加一个新的"）比✎（"编辑"）更直白 ——
  // 和参考实现（DeepSeek Harness 的「新会话」）一致。
  "new-task": CirclePlus,
  console: MessageCircleQuestion,
  menu: Menu,
  capability: Blocks,
  approval: ClipboardCheck,
  schedule: Timer,
  // ── 工具板块 ──
  home: LineChart,
  store: Store,
  bi: PieChart,
  bell: Bell,
  mail: Mail,
  package: Package,
  wallet: Wallet,
  market: Globe,
  shopping: ShoppingBag,
  playbook: Target,
  listing: LayoutTemplate,
  translate: Languages,
  analysis: BarChart3,
  lingxing: Database,
  warehouse: Database,
  skill: Sparkles,
  assistant: MessageCircleQuestion,
  imagegen: ImageIcon,
  brain: BookOpen,
  agents: Bot,
  terminal: Terminal,
  monitor: Activity,
  users: Users,
  settings: Settings,
  // ── 外壳控件 ──
  "all-tools": LayoutGrid,
  "panel-close": PanelLeftClose,
  "panel-open": PanelLeftOpen,
  plus: Plus,
  search: Search,
  close: X,
  pin: Pin,
  // ── 账户菜单 ──
  theme: Palette,
  font: Type,
  layout: LayoutPanelLeft,
  manual: BookOpen,
  help: HelpCircle,
  version: ArrowUpCircle,
  logout: LogOut,
  // ── 右侧产物栏 ──
  report: FileText,
  file: FolderOpen,
  diff: FileDiff,
  todo: ListChecks,
  flag: Flag,
  history: History,
  // ── 任务台输入器 ──
  attach: Paperclip,
  send: ArrowUp,
  stop: Square,
  model: Cpu,
  // 审批三档，一档一个形状：看 / 盾 / 闪电。颜色会被主题改，形状不会。
  "mode-readonly": Eye,
  "mode-ask": ShieldCheck,
  "mode-full": Zap,
  // 目标模式：靶心。和审批三档并排放，形状上一眼分得开（看/盾/闪电 vs 靶）。
  goal: Target,
  // ── 场景 ──
  "ad-waste": TrendingDown,
  // ── 执行叙述（console/ActivityFeed）──
  // 这一块原来整片都是**字符字形**（✓ ⊙ ✻ ☰ ▤ ⚑ ⑂ ⌁ ⌃），也就是本文件头
  // 那三条毛病的重灾区：粗细跟着正文字体走、基线和中文标签差一两像素、
  // Windows 的默认中文字体里 ⑂ ⌁ 干脆没有（用户截图里那个像 └ 的东西就是它）。
  // 全部换成同一套 lucide，一行里的图标才会是**一列**而不是七种字体的拼盘。
  "step-ok": Check,
  "step-err": X,
  "step-blocked": Ban,
  "step-think": Sparkles,
  "step-skill": Blocks,
  "step-board": LayoutGrid,
  "step-mcp": Plug,
  "step-tool": Wrench,
  "step-subagent": GitBranch,
  "step-knowledge": BookOpen,
  "step-plan": ListChecks,
  "step-note": FileText,
  // 常用工具单独给形状 —— 一屏几十行的时候，"这一步在联网还是在读文件"
  // 靠形状扫一眼就知道，比读四个中文字快得多。
  "tool-search": Globe,
  "tool-fetch": Link2,
  "tool-read": FileText,
  "tool-write": FilePen,
  "tool-shell": Terminal,
  "tool-grep": Search,
  "tool-files": FolderOpen,
  "tool-memory": Brain,
  "chev-up": ChevronUp,
  "chev-down": ChevronDown,
  // ── 回答末尾的动作行 ──
  copy: Copy,
  // 任务台产物栏：把跑出来的文件下走 / 先看一眼
  download: Download,
  preview: Eye,
  regenerate: RefreshCw,
  external: ExternalLink,
  rewind: Undo2,
  // ── v4 精装：替掉界面里残留的字符图标（▸ ▾ → ✕ ▲ ▼ ★ ⤢ ✓ ❦ ⇄ ‹）──
  "chev-right": ChevronRight,
  "chev-left": ChevronLeft,
  "arrow-right": ArrowRight,
  "arrow-up-right": ArrowUpRight,
  "trend-up": TrendingUp,
  "trend-down": TrendingDown,
  star: Star,
  check: Check,
  alert: AlertTriangle,
  info: Info,
  maximize: Maximize2,
  minimize: Minimize2,
  bots: SquareKanban,
  "arrow-left": ArrowLeft,
  play: Play,
  video: Video,
  branch: GitBranch,
  comment: MessageSquare,
  image: ImageIcon,
  webhook: Webhook,
  timer: Timer,
  pause: Pause,
  x: X,
  swap: ArrowLeftRight,
  trash: Trash2,
  edit: Pencil,
  "arrow-up": ArrowUp,
  "arrow-down": ArrowDown,
  leaf: Leaf,
  "circle-check": CircleCheck,
  "circle-dot": CircleDot,
  circle: Circle,
  // ── v4.1 KPI 卡右上角的图标块（数据语义）──
  click: MousePointerClick,
  coins: Coins,
  percent: Percent,
  gauge: Gauge,
  orders: ShoppingBag,
  hash: Hash,
  // ── 分析工具（自己画的一套，见 components/toolGlyphs：同一笔触、每个只有一处强调色）──
  "an-audit": AuditGlyph,
  "an-selection": SelectionGlyph,
  "an-adterms": AdTermsGlyph,
  "an-keyword": KeywordGlyph,
  "an-competitor": CompetitorGlyph,
  "an-traffic": TrafficGlyph,
  "an-reviews": ReviewsGlyph,
  "an-rewrite": RewriteGlyph,
  "an-history": HistoryGlyph,
  "an-spec": SpecGlyph,
};

/** 认不出的名字用它。留空白比画错更难排查。 */
const FALLBACK = Sparkles;

export type IconProps = {
  name: string;
  size?: number;
  /** 描边粗细。默认 1.75 —— lucide 默认 2 在 14~16px 尺寸下偏重，压不住中文标签。 */
  strokeWidth?: number;
  className?: string;
};

export default function Icon({ name, size = 16, strokeWidth = 1.75, className }: IconProps) {
  const Cmp = ICONS[name] || FALLBACK;
  return <Cmp size={size} strokeWidth={strokeWidth} className={className} aria-hidden />;
}

/** 名字是否登记过 —— 迁移期用来找漏网的字符字形。 */
export function hasIcon(name: string): boolean {
  return name in ICONS;
}
