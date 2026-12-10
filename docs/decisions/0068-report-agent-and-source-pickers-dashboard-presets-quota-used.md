# 0068 报告统一可选智能体 / 数据源；看板认得 Helium 10、西柚；额度一律显示已用

日期：2026-12-10

## 背景
维护者看完 0067 后提了几条（截图是 Windows 125% 缩放、经营分析零数据的真实页面）：
1. 分析工具里的那些、市场调研、打法推荐是不是默认用全局智能体？智能体没有可选按钮，数据源也不可选。
2. 市场看板只有 Sorftime 时数据齐全，换 Helium 10 或别的源，有些卡片就是「—」。
3. AI 额度的进度条显示剩余不习惯 —— 各家官方都显示已用；浮标里要有 5 小时额度；把各家的标志做上去。
4. 关键词策略旧报告「来源」一字一行；BI 页「全部店铺」压住「同步」、图表一屏装不下；朱墨的页头缝、标签没接上、
   Windows 滚动条箭头；浮标和任务台输入框里的黑色直角框。

核实下来：市场调研 / 打法推荐 / 深度分析 / 选品都走 `run_text_chain`，确实默认是全局智能体，但只有关键词策略自己收了
`agent` 参数 —— 其它报告的 `validate` 会丢掉不认识的键，想传也传不进去。看板换源后空白的根因是两家在生产里只配上了
8 项看板能力中的 2 项：通用打分在 Helium 10 一百三十多个工具里挑出了「评论历史」「Walmart 关键词」，西柚的拓展词工具
不传 `cycleFilter` 直接报错，ASIN 月订单把整包当成一行、只取到 `trends[0]` 一个点。

## 决策

**一、「谁来写」「从哪取数」由报告引擎统一收，不是每个报告各收各的。**
- `jobs.clean_params(kind, raw)`：先取出 `agent`、`source`，校验（`clean_agent` 不认识就拒；`source_of` 必须在
  `Kind.sources` 里），再交给报告自己的 `validate`，最后放回。估算、建任务、引擎内部三处都用它。
- 智能体经 `ai.job_agent`（ContextVar）下发：`jobs._run` 在任务协程里设一次，报告里每次 `ai.interpret / structured`
  都跟着它走，显式传了 `agent=` 的以显式为准。并发任务各自的上下文互不串（测试钉住）。
- 不走报告引擎的两条也接上：市场调研 / 打法推荐的流式路径用 `ai_synthesis_service.preferred_agent`（请求级 ContextVar，
  `_backend()` 统一取用）；选品直接把 `agent` 存进任务输入，用 `insight.ai.generate`（同一个入口）。
- `Kind.sources`：这份报告能用的数据源（`keyword_sources` 的 id，第一个是默认）；`Kind.source_note`：只能用 Sorftime 时
  为什么。`/insight/kinds` 给出每种报告的数据源选项 —— 不能用的照样列出来、灰掉、写明原因。
- 竞品反查、Listing 改写的取数挪到 `deep_inputs.py`：Sorftime 有自己更全的取法（月销、上架天数、核心词自然排名），
  登记在 `_COMPETITOR / _LISTING`；其余源一律走关键词数据源协议（`product / own_terms / rival_terms`）。报告只认统一字段。
  各源补了 `estimate_asin(products, terms)` 用于预估。

**二、看板认得的数据源 = 一张提示表（`custom_source_presets.py`），按 MCP 端点域名认。**
- 每项能力：先试哪个工具、怎么填参、数据在返回哪一层（`rows` / `record`，从最外层写起 —— 两家的 `{data, error}` /
  `{cost_credits, data}` 外壳通用拆信封认不出）、哪几个字段通用别名对不上（Helium 10 价格是美分 `scale: 0.01`；
  西柚 ABA 是周搜索量 `scale: 52/12`；`reportToDate`、`amazon_standard_identification_number`）。
- 只是提示：照样真调一次、按别名对字段、必需字段对不上就不收，再回到通用挑选。加一家 = 加一段数据。
- 通用规则同时补强：入参认 `phrase / seed_keyword / start_month / end_month / start_week / end_week`；趋势类能力取一年
  （`{days_ago_365}`、`{month_ago_12}`）；行内字段路径带下标（`trends[0].orders`）= 把整包当成了一行，判为没对上。
- 缺能力的提示说人话（「没有接上『类目大盘』这一项」+ 下一步），不露 `home_category`。

**三、自定义源限流自己学，不让用户填。** 撞了 HTTP 429 或限流文案：按 Retry-After 等（最多 60 秒）重试一次，同时把
这个端点每分钟的上限记成「这一分钟已发的次数 − 2」，之后先排队。只记在进程内存里（重启重学，代价是撞一次）。

**四、额度一律显示已用。** 条宽、大数字、仪表点亮的刻度都 = 已用；剩余写在小字里；提醒阈值仍按剩余判（「剩 10% 时提醒」
更直观）。浮标小标显示最紧那家的 `5h 已用 | 周 已用`，弹层逐家列出每个窗口。会话窗口按后端稳定键 `session` / `session:*`
认，本周按 `weekly` / `weekly:*`。标志走注册表 `ProviderMark`（provider id → svg，来源 LobeHub Icons，MIT，见
`components/quota/logos/NOTICE.md`），查不到退回首字母；用 `<img>` 不内联（几家的 svg 带 mask id，内联多份会互相串）。
挂件宿主不再居中：球在屏幕右半边时右缘对齐、往左长。

## 不做的
- 关键词竞争、流量异动、评论聚类不换源：分别要 Sorftime 的关键词趋势 + 首页前 20、按天销量 / 价格 / 排名、评论原文，
  Helium 10 / 西柚没有一一对应的数据（Helium 10 只有评价主题汇总，数不出差评主题占比）。选项里灰掉并写明。
- Helium 10 没有别人家 ASIN 的销量走势（`get_sales_velocity` 只给自己店铺的），看板的「ASIN 销量趋势」在它下面就是没有。

## 补充（同日第二轮）

维护者又提了：三个报告页下半屏空白、把历史从右侧抽屉挪到这里；图片翻译标题被遮；带标签的页头横线顶到侧栏；
手机终端页「没有对话标且拖不动」。

- **历史记录一份外框两种摆法**（`components/ReportHistory`）：页面空闲（没打开报告、没在生成）内嵌在表单下面，
  否则是右侧抽屉。条目还是各页自己写（children），外框不认识报告种类。
- **悬浮球位置抽成公共的一份**（`lib/fabPosition`）：球和额度小标都读它、都能拖。拖动在按下时挂 window 级
  move / up 监听，不用 `setPointerCapture`（阈值后才捕获 → 第一下就离开球、事件丢；一按就捕获 → click 落到捕获的外框上，
  里面的按钮点不到）。拖完紧跟的 click 吞掉，下一轮清标记（松在外面就没有 click）。球用 ref 把自己登记进来，
  位置模块不认它的类名。
- **终端页挂球**；页面底部有自己的工具条时在工具条上标 `data-fab-avoid`，没拖过的球和小标默认整体上让
  （`body:has([data-fab-avoid])` 设 `--fab-lift`）。任务台、外部智能体本身是对话页，仍不挂球，小标站到球的位置上。
- 页头两处：`overflow-x: hidden` 会把外框变成滚动容器（另一轴变 auto），吸顶页头的负外边距上沿被裁 → 改 `clip`；
  带标签页头的底线从整个页头的 `::after` 挪到 `.dsx-head-row::after`，收在内边距以内。手机上带标签页头改 `relative`
  时要清掉吸顶用的负 `top`。
