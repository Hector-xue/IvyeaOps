# 0069 审计跟随全局智能体（下线 audit_default_runner）；审计 / 选品可选数据源；工具图标、Logo 随主题、额度长条贴边

日期：2026-12-10

> 「选品只有 Sorftime 可选」「额度长条贴边横排」两条已被 [0070](./0070-selection-adapters-h10-xiyou-dashboard-preset-layering-fab-stack.md) 取代。

## 背景
维护者在生产（朱墨主题，全局智能体 = Antigravity）上截图提了一串：
1. 分析工具「交给谁跑」显示「自动（当前：IvyeaAgent）」，没跟全局走；ASIN 审计、选品分析都没有数据源选项。
2. 工具图标不搭、不好看（ASIN 审计、选品分析只是举例）。
3. 额度长条贴顶 / 贴底时应挨着边，不是竖着堆在球的上下方。
4. Logo 是绿色位图，在一些主题里不搭。
5. 朱墨下：明细表横滑时表头叠在冻结的「商品」列上；页顶选中的标签只看得到两条竖线；侧栏右上角缺一段框。
6. 手机端：治理中心、关键词策略、打法推荐历史、分析工具几处排版。

## 决定
- **审计跟随全局，`audit_default_runner` 下线**：它从来没在界面上出现过，只有一次老迁移把它写成 `ivyea-agent`；
  `agent_backends.settings.audit_default()` 直接返回全局选择，键进 `hub_settings.RETIRED`（盘上旧值保留、不再读也不能写）。
  `auto` 的显示文字由 `audit_runner._auto_label` 统一给：「跟随全局（X）」「跟随全局（Y 不可用，改用 X）」「跟随全局（无可用）」。
- **ASIN 审计的数据源是「偏好」不是「通道」**：审计由智能体自己调 MCP 取证，数据源能做的是在提示词里说明优先从哪家取、
  别家补的要标出处（`services/audit_sources.py`：`options / clean / brief`，选项来自 `keyword_sources.SOURCES` 注册表，
  不写死）。空 = 全部已接的（旧行为）。
- **选品的数据源按能力判定**：选品 SOP 必需 `discover / market / competitors` 三项，只有能全给的源可选；其余灰显并写明缺什么
  （`selection/sources.py: source_options / pick`）。不做「拿别家凑半份选品」—— 那会产出缺维度却看似完整的打分。
- **工具图标 = 自绘 24 栅格线稿注册进 `Icon`**（`components/toolGlyphs.tsx`，`an-*` 名字），底座统一 `.tlx-ic / .tlx-tool-ic`；
  强调色走 `--ic-accent`（默认 `--x-brand`），朱墨自然是墨色。去掉了各工具各自一种底色的 `tone`。
- **Logo 色调是主题的属性**：`ThemeDef.logo: brand | accent | ink` → `html[data-logo]`；非品牌色调用 CSS `mask` 把同一张位图
  染成主色 / 墨色（`BrandLogo` 组件 + `brand-logo.css`），不另出多套位图。用户可在外观里锁回品牌绿（`data-logo-lock`）。
  智能体厂商的 Logo（`agents/.../IvyeaLogo`）不在此列。
- **额度长条贴边时横排在球旁**：`fabAccessories.hostPlacement` 按球的位置算，靠顶 / 靠底且旁边放得下就和球顶 / 底边对齐横排，
  否则照旧堆在上 / 下方；没拖过时（默认位置）交给 CSS（`.is-default`），不在 JS 里重复写尺寸。

## 理由
- 一个界面上改不掉的键还在决定谁来跑，比没有这个键更糟；全局智能体本来就是唯一入口（ADR-0064）。
- 审计强行限定只用一家，会让那家没有的指标整块空掉；「优先 + 标出处」既尊重选择又不丢信息。
- Logo 用 mask 着色，一张源图覆盖所有主题，新增主题只需声明一个字段。

## 后果 / 踩到的坑
- **吸顶页头盖住侧栏外框**：页头 z-index 高且不透明，左侧负外边距延伸到侧栏下面，盖掉侧栏 1px 外圈阴影；
  解法是朱墨里页头左边留出 12px（不抬侧栏层级 —— 25/26/30 层有固定浮层）。
- **冻结列 + 透明表头 = 叠字**：任何家族给 `thead th` 设透明背景，横滑时都会透出底下滚过去的表头文字；表头必须不透明。
- **浏览器标签的 `--bt-page` 不能等于 `--bt-strip`**：一样时选中的那张看不见，只剩边线和两只「脚」。
- **网格列 `1fr` 的下限是内容最小宽度**：不换行的长标题会把卡片撑出容器，要写 `minmax(0, 1fr)` 并给子项 `min-width: 0`。
- 朱墨表格行线规则带两个 `:not(#zm)` + `!important`，手机端把表格改成卡片时要用更高权重去掉，且只抬那一项，
  不然会把同一条里的 `position: absolute !important` 等一起压掉。
