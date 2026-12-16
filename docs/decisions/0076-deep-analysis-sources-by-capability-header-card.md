# 0076 专项分析按能力接数据源、内嵌两列；朱墨页头整行一张白卡；类名撞名守卫

日期：2026-12-15

接着 [0067](./0067-zhumo-own-family-browser-tabs-fab-accessories-keyword-sources.md)、
[0071](./0071-zhumo-only-browser-tabs-quota-pop-follows-fab-xiyou-insight-option.md)、[0072](./0072-source-all-option-zhumo-default-tab-strip-color-only.md)。

## 背景
维护者 2026-12-15：

1. 「分析工具 → 专项分析这些功能基本都是只能用 Sorftime」。实际是：竞品反查、Listing 改写早能换源，关键词竞争、
   流量异动、评论聚类三项写死了 Sorftime（`source_note`）。
2. 专项分析的 6 张小卡片「每次用还得点开，返回还得再点一次，没有上面的三个用着方便」，要两列。
3. 顶部栏「也做成卡片样式，和其余卡片一样，标签全透明或半透明」。
4. 标签圆角 bug：手机上切换标签后选中那张左下角变直角（开关一次侧栏又好了），桌面鼠标放到标签上左下角变直线。
5. 我的店铺 → 广告 → 优化建议 → AI 分析右边一大片空白。

## 决定

**一、深度分析的取数按「能力」登记，不按数据源 id 分叉。**
- 关键词数据源适配器声明 `CAPS`：`keyword_trend`（词的月搜索量走势）、`asin_daily`（ASIN 按天的主序列）。
  `deep_inputs.KEYWORD_SOURCES / DAILY_SOURCES` = Sorftime 自己的取法 + 声明了能力的那几家；报告 `Kind.sources` 直接用它。
- 关键词竞争：Helium 10（`get_keywords_search_volume_history`，近 30 天搜索量的周点）、西柚（`get_keyword_aba_trends`，
  周量 ×52/12，一次最多 52 周）都能出月度走势，近 3 个月同比照算；首页统计由自然位前 20 个商品算（`metrics.serp_stats`），
  算不出来的（亚马逊自营、FBM、新品占比）留空并在报告里写明。`market._build_keyword` 多一个 `norm` 参数收统一字段。
- 流量异动的主序列不再写死「日销量」：Sorftime 是日销量，西柚是每天的自然 + 广告流量（`get_asin_traffic_trends`）。
  能拆自然 / 广告的多两条原因（自然流量在掉 ≤−15%、广告流量减少 ≤−30% 且原来占 ≥10%）。
  Helium 10 只有 BSR 和价格历史，没有竞品按天的销量 / 流量，灰掉，原因写在 `Kind.source_notes`（新字段：按数据源写原因）。
- 评论聚类仍只能 Sorftime：要评论原文。卖家精灵的 `review` 能给，但账户「剩余额度不足」，字段核对不了，不接。
- 任务元数据多 `unit`（点 / 次额度 / 积分），列表和报告头照它写，不再一律写「点」。
- 顺手修：Helium 10 Cerebro 反查**不按搜索量排**，limit 150 时主词经常不在里面。改成一次取 1000 行（仍 1 次额度）、
  按搜索量留前 150（关键词策略、竞品反查一起受益）。

**二、专项分析内嵌两列。** 五个工具 + 分析历史两列三行，每张卡片里直接是表单和最近 3 份报告（「全部 N 份」展开）；
打开一份报告时那张卡片撑满整行（`is-wide`），返回回到半宽。DeepTool / DeepHistory 不再套自己的卡片。

**三、朱墨页头整行一张白卡（`styles/zhumo-head.css`）。** 圆角、描边、影子和内容卡片同一套；标签透明，悬停一层淡墨，
选中的字变墨色加粗、底下一笔 18px 朱砂短线（切换时从中间展开）。浏览器式标签的标签条、底线、两只「脚」在朱墨里都不画。
其它主题仍是浏览器式标签。
同日追加（维护者：「这个地方做成透明的或者半透明的」）：吸顶条只有卡片上方 10px 是不透明点阵灰（屏幕最顶上干净），
两侧和下沿透明；卡片 72% 白 + `backdrop-filter: saturate(1.6) blur(18px)`。全透明试过：滚上去的内容从上沿缝里和圆角外露出来，更乱。
`backdrop-filter` 会让卡片成为 fixed 子元素的定位参照，已核对页头里的日期 / 店铺下拉在桌面和手机上位置和改前逐像素一致。

**四、圆角 bug 的根因**是 `browser-tabs.css` 里「悬停时藏分隔竖线」那条规则没排除选中的标签：选中那张的 `::before`
就是它的左脚，悬停它（手机上点过之后悬停状态一直留着，开关侧栏才清掉）或悬停它左边那张时左脚被藏。加 `:not(.on)`。

**五、AI 分析右边空白的根因是类名撞名**：`LingXingAutomation` 和「多个领星账号」（`LingxingAccounts`）都用了 `.lxa` / `.lxa-form`，
后者写在文件后面的 `display:flex` 压掉了前者的两栏网格；2026-12-08 清死声明时又把前者那条当成「必然被覆盖」删了。
账号那边改名 `lxacc*`，加守卫 `tests/test_css_root_collisions.py`：同一个根类名不许在两处定义不同的 `display`。

## 后果
- 新数据源想跑关键词竞争 / 流量异动：适配器会话加对应方法、`CAPS` 声明一下，深度分析那边不用改。
- 西柚跑一份流量异动约 35 积分（日流量 120 天 12、价格 60 天 6、反查 + 补词指标 15、详情 2），关键词竞争约 6 + 8 积分。
- 守卫：`test_insight_deep_sources.py`（能力决定谁能跑、灰掉要写原因、假 Helium 10 / 西柚跑完整报告）、
  `test_theme_registry.py`（朱墨作用域查所有 `zhumo-*.css`）、`e2e/deep-tools-and-head.mjs`（两列 / 撑满整行 / 页头白卡 /
  其它主题悬停选中标签左脚还在，改回旧规则会挂）。
