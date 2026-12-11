/** 主题注册表 —— 全站唯一一处。
 *
 *  在这个文件出现之前，同一份主题清单**手抄了三份**：
 *    · `styles/workbench.css`      16 个 `[data-theme=x]` 变量块（真正生效的那份）
 *    · `layouts/MainLayout.tsx`    THEMES + LABELS + ICONS + NAMES + ACCENTS 五张表
 *    · `agents/utils/ivyeaOpsTheme.ts`  RAW：16 套调色板的 hex 副本，给 agents 子树用
 *
 *  三份必然漂，而且已经漂了：deep-space / smoke-gold / catppuccin / hermes
 *  这四套的强调色，CSS 里和 TS 里是两个值（hermes 甚至一个是橙 #e8a84a、
 *  一个是绿 #34d399）——主题选择器上的小圆点和点进去之后的界面对不上。
 *  另外 `main.tsx` 里还有第四份：一个只列了 6 项的 VALID_THEMES，导致后 10 套
 *  主题每次刷新都会先闪一下暗夜绿再被 useEffect 纠正。
 *
 *  现在：**CSS 里的变量块是视觉真相，这个文件是元数据真相**（名字、图标、
 *  明暗、选择器上的圆点色）。两者靠 `server/tests/test_theme_registry.py`
 *  钉死——加主题只改这两处，对不上就红。
 */

export type ThemeMode = "light" | "dark";

export type ThemeDef = {
  /** `<html data-theme>` 的值，也是 localStorage 里存的值 */
  id: string;
  /** 中文名，用在选择器和设置页 */
  name: string;
  /** 字符图标。用字符不用 SVG——整套界面的语汇就是等宽字符与线条 */
  icon: string;
  /** 选择器上那颗圆点的颜色。**必须等于 CSS 里该主题的 `--acc`** */
  accent: string;
  /**
   * 明暗。agents 子树靠它决定加不加 `.dark`、代码高亮选哪套。
   *
   * 以前是 `theme !== 'light'` 猜的——只要再加一套浅色主题就会被误判成深色，
   * 表现为「HSL 变量已经是浅色、`.dark` 还挂着」的撕裂。
   */
  mode: ThemeMode;
  /**
   * 主题家族：同一家族共用一整层精装规则（选择器写 `[data-family="x"]`），各自只换调色板。
   * 常春藤的精装层（refine.css，近 300 条规则）以前把两个主题 id 写死在每条选择器里，
   * 加一套同家族主题就得逐条加 id —— 现在加主题只要在这里标 family，再给自己一份调色板。
   */
  family?: ThemeFamily;
  /**
   * Logo 怎么配色（2026-12-10）。Logo 是一张绿色渐变的图（public/ivyea-logo.png），放在蓝 / 紫 / 橙 / 红 / 金
   * 这些主题和朱墨里很跳。不给 = brand（原图）。
   *   · brand  原图，品牌绿 —— 本身就是绿色系的主题
   *   · accent 按 Logo 的形状用这套主题的强调色（--acc）重新上色
   *   · ink    单色墨
   *   · theme  这套主题自己给的 Logo 色（令牌 --x-logo-tint，写在主题的令牌文件里）。
   *            朱墨用枯叶深棕（2026-12-10 维护者觉得墨色的 Logo 怪；朱只给数据和小记号，Logo 不再添一块红）
   * 用户在「外观」里可以锁定成原图（lib/appearance 的 logo 偏好），样式见 styles/brand-logo.css。
   */
  logo?: LogoTone;
};

export type LogoTone = "brand" | "accent" | "ink" | "theme";

/**
 * 主题家族。每个家族有自己的一整层外观规则（`[data-family="x"]`），互不借用：
 *   · ivy   常春藤：refine.css（精装层）+ 各成员调色板
 *   · zhumo 朱墨：zhumo-skin.css（2026-12-09 起独立成家，不再借常春藤的精装层）+ zhumo-tokens.css
 * 两家都站在琉璃那层通用的「形状底座」上（圆角档、材质、高度、动效变量，lucent-tokens.css），
 * 所以 data-skin 都是 lucent —— 底座是共用的基础设施，长相各写各的。
 */
export type ThemeFamily = "ivy" | "zhumo";
const FAMILY_SKIN: Record<ThemeFamily, "lucent"> = { ivy: "lucent", zhumo: "lucent" };

export const THEMES: readonly ThemeDef[] = [
  // 静谧两套排在最前 —— 它们是默认，选择器里第一眼要看到的就是它们。
  // 调色板继承门道（同一份 --md-c-*，只偏移了表面与线的几档），所以 accent
  // 和门道是同一个值：浅色 #4078f2、深色 #61afef。静谧与门道的区别不在颜色，
  // 在形状 —— 见 styles/quiet-skin.css。
  // 常春藤两套：形状层与琉璃共用（见 lucent-tokens.css 末尾），精装规则（refine.css）两套共用。
  // 「白」2026-12-03 起是默认：内容区和侧栏都是纯白，层次只靠发丝线和选中态的浅绿；
  // 「绿」是之前的默认：浅薄荷侧栏 + 近白冷灰底 + 板块顶部色调。两套只差底色令牌。
  { id: "ivy-white",     name: "常春藤·白", icon: "❧", accent: "#3d5a2a", mode: "light", family: "ivy" },
  { id: "ivy-light",     name: "常春藤·绿", icon: "❦", accent: "#3d5a2a", mode: "light", family: "ivy" },
  // 朱墨：独立的一家（参照 VibeBar：浮起的白卡侧栏、墨色胶囊选中、朱红只给数据、等宽小标签、斜纹槽）。
  // 浅色。调色板 zhumo-tokens.css，全站外观 zhumo-skin.css。
  { id: "zhumo-light",   name: "朱墨",     icon: "◓", accent: "#ff4522", mode: "light", family: "zhumo", logo: "theme" },
  { id: "quiet-light",   name: "静谧·浅", icon: "○", accent: "#16a34a", mode: "light" },
  { id: "quiet-dark",    name: "静谧·深", icon: "●", accent: "#4ade80", mode: "dark"  },
  // 门道两套：同一套调色板 + 线条直角风。
  // accent 必须等于 CSS 里 --acc 解析后的值，也就是 --md-info（见 workbench.css
  // 的接线块）：浅色 #4078f2、深色 #61afef。
  { id: "mendao-light",  name: "门道·浅", icon: "▤", accent: "#16a34a", mode: "light" },
  { id: "mendao-dark",   name: "门道·深", icon: "▥", accent: "#4ade80", mode: "dark"  },
  // 琉璃两套：静谧的形状 + 冷中性调色板 + 材质/高度/动效三层。
  // accent 和静谧、门道同为品牌绿 —— **这是故意的**：logo 不该被主题改色，
  // --acc 也不该。三者在选择器里靠图标区分（◌ 透光 / ◍ 半实）。
  { id: "lucent-light",  name: "琉璃·浅", icon: "◌", accent: "#16a34a", mode: "light" },
  { id: "lucent-dark",   name: "琉璃·深", icon: "◍", accent: "#4ade80", mode: "dark"  },
  { id: "dark",          name: "暗夜",   icon: "🌲", accent: "#4ade80", mode: "dark"  },
  { id: "deep-space",    name: "星渊",   icon: "🌌", accent: "#4d8fff", mode: "dark", logo: "accent" },
  { id: "smoke-gold",    name: "烟金",   icon: "✦",  accent: "#f0a030", mode: "dark", logo: "accent" },
  { id: "catppuccin",    name: "紫幕",   icon: "🔮", accent: "#cba6f7", mode: "dark", logo: "accent" },
  { id: "hermes",        name: "幽林",   icon: "◆",  accent: "#e8a84a", mode: "dark", logo: "accent" },
  { id: "light",         name: "月岩",   icon: "☀",  accent: "#16a34a", mode: "light" },
  { id: "klein",         name: "克莱蓝", icon: "◈",  accent: "#4d7fff", mode: "dark", logo: "accent" },
  { id: "mars",          name: "马尔绿", icon: "⬡",  accent: "#8aad3c", mode: "dark"  },
  { id: "hermes-orange", name: "爱马橙", icon: "◉",  accent: "#f46020", mode: "dark", logo: "accent" },
  { id: "burgundy",      name: "勃艮红", icon: "⊕",  accent: "#c03060", mode: "dark", logo: "accent" },
  { id: "mummy",         name: "木乃棕", icon: "△",  accent: "#c87838", mode: "dark", logo: "accent" },
  { id: "prussian",      name: "普鲁蓝", icon: "▣",  accent: "#2d8ab5", mode: "dark", logo: "accent" },
  { id: "tiffany",       name: "蒂芙蓝", icon: "◇",  accent: "#50c0b8", mode: "dark", logo: "accent" },
  { id: "titian",        name: "提香红", icon: "✦",  accent: "#c86030", mode: "dark", logo: "accent" },
  { id: "schonbrunn",    name: "申布黄", icon: "⊙",  accent: "#e8b01a", mode: "dark", logo: "accent" },
  { id: "bordeaux",      name: "波尔红", icon: "⊗",  accent: "#b03280", mode: "dark", logo: "accent" },
];

/**
 * 新用户（这台浏览器没存过主题）看到的第一套皮肤。
 *
 * **只影响没存过主题的浏览器。** 已经存过的人不受影响 —— 换默认值不会去改
 * 别人已经选好的东西，那是下面 migrateTheme 的职责。2026-12-03 换成常春藤·白时推了
 * 迁移版本（v5）：只把停在上一个默认（常春藤·绿）上的浏览器换过来，并提示可以换回去。
 * 2026-12-10 换成朱墨（维护者要求），迁移 v6：只换走停在常春藤·白（v5 之后的默认）上的浏览器。
 */
export const DEFAULT_THEME = "zhumo-light";

/** localStorage 键。写在这里，免得四个启动路径各拼一遍字符串。 */
export const THEME_KEY = "ivyea-ops.theme";
/**
 * 迁移版本号。**只有它缺席时才动用户已存的主题**，所以这次迁移一辈子只跑一次；
 * 用户之后手动选的任何主题都不会再被覆盖。
 */
export const MIGRATION_KEY = "ivyea-ops.theme.v";
export const MIGRATION = "6";
/**
 * 每一版迁移要换走的「上一个默认」。手动挑过别的主题的一律不动。
 *   v4（常春藤·绿）换走琉璃·浅；v5（常春藤·白）换走常春藤·绿；v6（朱墨）换走常春藤·白。
 * 一台跳过了几版的浏览器（存着更早的默认、没跑过中间的迁移）也一并换到新默认。
 */
const PREVIOUS_DEFAULTS = ["ivy-white", "ivy-light", "lucent-light"];

/**
 * 历次换默认主题时，不粗暴对待存量用户。
 * （v2 换成门道，v3 换成静谧，同一套机制，只是把版本号往上推。）
 *
 * **v4 没有做。** 后来默认值改成了琉璃·浅，但只改 DEFAULT_THEME、没推版本号 ——
 * 也就是只有新用户吃到，已经在用的人手上是什么还是什么。这是刻意的：静谧和琉璃
 * 形状层本来就是同一套（见 ADR-0017），把人从静谧硬换到琉璃换不来多少东西，
 * 却要动他已经习惯的界面。
 *
 * 直接改 DEFAULT_THEME 是不够的：老用户的 localStorage 里已经存着 `dark`，
 * 他们永远不会知道有新主题。而无条件改写又太横 —— 那等于把手动选过主题的人
 * 也一起改了。
 *
 * 折中：只在**这台浏览器从没跑过这次迁移**时切一次，并返回 true 让调用方
 * 提示一句"可以换回去"。
 *
 * @returns 换走的那套主题 id（调用方据此提示「可以换回某某」）；没迁移返回 null
 */
export function migrateTheme(): string | null {
  try {
    if (localStorage.getItem(MIGRATION_KEY) === MIGRATION) return null;
    localStorage.setItem(MIGRATION_KEY, MIGRATION);
    const current = localStorage.getItem(THEME_KEY);
    // 没存过 = 新用户，直接吃默认值，不必提示
    if (!isThemeId(current)) return null;
    if (!PREVIOUS_DEFAULTS.includes(current)) return null;
    localStorage.setItem(THEME_KEY, DEFAULT_THEME);
    return current;
  } catch {
    return null;   // 隐私模式下 localStorage 会抛，静默放弃即可
  }
}

const BY_ID = new Map(THEMES.map((t) => [t.id, t]));

export function isThemeId(value: unknown): value is string {
  return typeof value === "string" && BY_ID.has(value);
}

/** 认不出的 id 一律回落默认主题，绝不返回 undefined —— 调用方遍布启动路径。 */
export function getTheme(id: string | null | undefined): ThemeDef {
  return (id && BY_ID.get(id)) || BY_ID.get(DEFAULT_THEME)!;
}

export function themeMode(id: string | null | undefined): ThemeMode {
  return getTheme(id).mode;
}

/** 选择器上那一行：图标 + 中文名。 */
export function themeLabel(id: string): string {
  const t = getTheme(id);
  return `${t.icon} ${t.name}`;
}

/**
 * 形状皮肤。`data-theme` 管配色，`data-skin` 管形状（圆角/阴影/边框/背景画）。
 *
 * 四种皮肤，各自绑死在自己的主题上，**都不是可以自由组合的开关**：
 *
 * · `flat`    门道两套。直角 + 归零阴影，线条是它的骨架。styles/mendao-skin.css
 * · `quiet`   静谧两套。保留圆角，**删掉绝大多数边框**，靠留白和表面色差分层。
 *             styles/quiet-skin.css
 * · `lucent`  琉璃两套。形状**共用 quiet-skin.css 那一层**（选择器写成
 *             `html:is([data-skin=quiet],[data-skin=lucent])`），在它之上加
 *             材质 / 高度 / 动效三层：styles/lucent-skin.css。
 *             分成两个 skin 值而不是复用 "quiet"，是因为 quiet 里有一条
 *             `* { backdrop-filter: none !important }` —— 琉璃的材质正是靠
 *             backdrop-filter 活的，同名就会被那条通配符静默扫死。
 * · `classic` 其余 16 套。原样。
 *
 * 为什么不能自由组合：旧 16 套的四级表面是半透明的、层次靠底下那张背景画叠
 * 出来，四级之间颜色差极小。flat 关掉背景画会让它们塌成同色；quiet 删掉边框
 * 同理 —— 边框正是那 16 套唯一还在分隔容器的东西。要真支持得为 16 套各补
 * 四个不透明表面值再逐套调，那是另一件事。
 */
export function themeSkin(id: string | null | undefined): "flat" | "quiet" | "lucent" | "classic" {
  const themeId = getTheme(id).id;
  if (themeId.startsWith("mendao-")) return "flat";
  if (themeId.startsWith("quiet-")) return "quiet";
  const family = getTheme(themeId).family;
  if (family) return FAMILY_SKIN[family];
  if (themeId.startsWith("lucent-")) return "lucent";
  return "classic";
}

/** 这套主题的 Logo 配色（见 ThemeDef.logo）。 */
export function themeLogo(id: string | null | undefined): LogoTone {
  return getTheme(id).logo || "brand";
}

/** 把主题的两个维度一次打到 <html> 上。启动路径和切换路径共用，避免只改一半。 */
export function applyThemeAttrs(id: string): void {
  const root = document.documentElement;
  root.setAttribute("data-theme", id);
  root.setAttribute("data-skin", themeSkin(id));
  // 家族：精装层按它挂规则（见 ThemeDef.family）。不属于任何家族的主题要摘掉，否则换主题后旧家族的规则还挂着
  const family = getTheme(id).family;
  if (family) root.setAttribute("data-family", family);
  else root.removeAttribute("data-family");
  // Logo 配色（styles/brand-logo.css 按它给 Logo 重新上色；用户锁定原图另有 data-logo-lock，见 lib/appearance）
  root.setAttribute("data-logo", themeLogo(id));
  // 让浏览器自带控件（滚动条、表单、日期选择器）也跟着走。少了它，
  // 浅色主题上会冒出一条深色滚动条。
  root.style.colorScheme = themeMode(id);
  // 界面规范 v2（styles/ds.css）按明暗取「纸底 / 白卡」：浅色是纸底白卡，深色反过来。
  root.setAttribute("data-mode", themeMode(id));
}
