# 0067 朱墨独立成家；浏览器标签式页内标签；悬浮标挂件槽；关键词数据源多家可插拔

日期：2026-12-09

## 背景
维护者看完 ADR-0066 的朱墨后说了五件事：
1. 「你就非要用常春藤家族的吗？做一个全新的，**所有页面**都要这个风格」—— 朱墨只换了常春藤的调色板，
   形状、控件、字体全是常春藤精装层的，除了新做的 AI 额度，别的页面看不出变化。
2. 各板块顶部的页内标签居中，做成浏览器标签的样子。
3. AI 额度每次要进服务器监控才看得到，想要一个悬浮小标，点开就是额度。
4. 关键词策略的分组表太乱；数据源仍然只有 Sorftime。
5. 市场看板选 Helium 10 时，竞品卡片全是「—」。

## 决策

**一、朱墨是独立的一家（`family: "zhumo"`），不借常春藤精装层。**
- themes.ts：`ThemeFamily = "ivy" | "zhumo"`；`FAMILY_SKIN` 表声明每家站在哪个形状底座上（两家都是琉璃 `lucent`：
  圆角档、材质、高度、动效这些变量是基础设施，共用；长相各写各的）。`themeSkin()` 查表，不按 id 分叉。
- 琉璃形状底座（lucent-tokens.css、workbench.css 里那几块）改成 `:is([data-family="ivy"], [data-family="zhumo"])`；
  常春藤的调色板块仍只认 ivy。
- `zhumo-tokens.css` 自带全部令牌（琉璃通道值、设计系统 `--x-*`、圆角档、图表、/agents 中性阶），**不读任何 `--rf-*`**。
- `zhumo-skin.css` 全站外观（约 300 行，只认 `[data-family="zhumo"]`）：点阵冷灰底；桌面侧栏是浮起的白色圆角卡；
  选中导航 / 分段选中 / 主按钮 = 实心墨胶囊；所有按钮胶囊形；卡片圆角 20 无描边浅影；等宽大写的小标签
  （侧栏分组、指标标签、表头）；标题前一小块朱红记号；斜纹槽进度条；提示条左色边；任务台输入器和发送键；登录页。
- 通用数据令牌（ds-craft.css 第 1 节）：`--x-data`（数据高亮）、`--x-data-2`（同组第二条）、`--x-solid`（实心选中）、
  `--x-hatch`（斜纹槽）。通用组件（额度面板、悬浮挂件、浏览器标签）只认这几个，不读家族私有变量。
- /agents 的主按钮色：`ivyeaOpsTheme.ts` 先读主题可选声明的 `--ag-primary`，没有再用 `--acc`（朱墨：主按钮墨、`--acc` 朱红）。

**二、页内标签 = 浏览器标签（browser-tabs.css，全主题）。**

> **已改（2026-12-10，[0071](./0071-zhumo-only-browser-tabs-quota-pop-follows-fab-xiyou-insight-option.md)）**：只属于朱墨。做成全主题共用让
> 常春藤等主题的页头变成灰底条 + 居中标签，维护者没要过；其它主题已恢复原样。
- 桌面三栏网格 `minmax(0,1fr) auto minmax(0,1fr)`，左右严格等宽，标签正中；选中标签和页面同色、带底脚圆弧接到下方。
- 坑：右栏只给 `1fr` 时工具条会在栏内悄悄折成两行，而整行不溢出，`useHeaderFit` 量不出来。现在右栏不折行、溢出朝右
  （第一个子元素 `margin-left:auto` 负责放得下时靠右），`useHeaderFit` 也量 `.dsx-head-end` 的溢出，逐级收紧（去具体日期 →
  按钮收成图标）后才折行。数字字体晚到会撑宽工具条但不触发两个观察者，补了 `document.fonts` 的 `loadingdone`。
- 窄屏（≤900）标签自成一行靠左。

**三、悬浮标挂件槽（lib/fabAccessories.tsx）。**
- 三方互不认识：智能体浮标只发布自己的位置（`publishFabAnchor`）；挂件在 `widgets/index.ts` 注册（`registerFabAccessory`，
  按需加载走 `lazyRetry`）；MainLayout 渲染 `FabAccessoryHost`。第一个挂件是 AI 额度（仅管理员）：最紧那家的剩余 %，
  点开弹层逐家列窗口、重置时间，可刷新、可跳到服务器监控。额度数据走共用的 `useQuota`，面板和挂件一份逻辑。

**四、关键词数据源多家可插拔（KeywordSource 协议）。**
- 协议：`id / label / unit / host / ready() / estimate() / open()`，会话实现 product / own_terms / keyword / rival_terms / extends，
  返回统一字段。注册表 `SOURCES` 现有 Sorftime、Helium 10、西柚；MCP 类的源按端点 host 在自定义数据源里找配置。
- 决策只看「角色」不看源名：池子里的来源标签是「{源} {角色后缀}」，`role_of()` 反查角色，`OWN_ROLES` 判是不是本品词。
- 每份报告自己声明就绪条件（`jobs.Kind.ready`），路由不再一律要求配了 Sorftime。
- 真实契约（2026-12-09 实测）：Helium 10 `niche_products` 价格是美分、`get_listing_details` 是美元、建议出价只有美元
  （非美元站点宁可空着）；西柚搜索量是周量（×52/12）、`get_asin_keywords` 每 100 行 5 积分、`get_keyword_info` 每 10 词 1 积分。
- 分组表（精准核心 / 词组 / 广泛长尾）：页面只留 5 列（关键词、月搜索、相关度、竞品首页、出价），带条形长度；
  主题、来源、推荐出价、出价依据进副行或悬停提示；Markdown / Excel 仍是全列（`table.hide`）。

**五、自定义数据源自动配置择优。**
- 根因两个：Helium 10 `get_listing_details` 的入参叫 `main_asin`，认不出就当「填不上」跳过；剩下的
  `retrieve_listing_by_asin` 只有标题，但「有标题」就算够用，于是监控卡片只映射了一个字段。
- 改法（通用，不按源分叉）：参数别名加 `mainasin`；字段别名加 `salesrank`（排在 `bsr` 前，同一份返回里
  `subcategories_bsr[].bsr` 是小类排名）、`reviewsrating`、`subcategorybsr`、`childmonthlysales`（排最前：卡片看的是这一个 ASIN）等；
  前三个候选都试、留字段对上最多的，已对上六成就不再多花调用。

## 后果
- 加一个新家族 = themes.ts 一行 + `FAMILY_SKIN` 一项 + 自己的令牌和皮肤文件。守卫测试：每个家族都要有自己的 `[data-family]` 规则；
  朱墨的规则必须有作用域、不许读 `--rf-*`；额度 / 挂件 / 浏览器标签不许读 `--rf-*` / `--zm-*`。
- 其他主题不受影响：朱墨的规则全挂在 `[data-family="zhumo"]` 下；琉璃底座只是多认一个家族。
- 已配好的 Helium 10 源不会自动重配：已有配置要在「系统配置 → 数据源」重新点自动配置，或单独重推断「ASIN 监控卡片」这一项
  （维护者本机已单独更新这一项，配置改前备份在 data/backups/）。连续两次全量自动配置会撞 Helium 10 每分钟 60 次的限额。
- Helium 10 的关键词卡片仍只有搜索量：建议出价只有美元，通用映射分不出币种，宁可不映射。
