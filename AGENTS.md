# IvyeaOps 协作规约

面向在这个仓库里干活的**任何** AI 编码助手（Claude Code / Codex / Hermes / Cursor / Kiro …），
以及未来的自己。

> 各家工具读的文件名不同，这份是唯一的正本。`CLAUDE.md` 只是指向这里的入口。
> 改规约改这份，不要改入口文件。

## 这是什么

自托管的 Amazon 运营工作台。用户在自己的服务器 / Windows / macOS 上部署，浏览器访问。
AGPL-3.0。前端 React + Vite + Tailwind（`client/`），后端 FastAPI（`server/`）。

AI 能力统一由 [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) 提供，它随本项目一起
打包分发。

## 常用命令

```bash
cd client && npm run build      # 前端构建（改前端后必须跑，生产直接吃 dist）
cd client && npm run typecheck  # 类型检查
cd server && python3 -m pytest  # 后端测试
systemctl restart ivyea-ops     # 改后端后重启生效
```

改前端**只需要 build**，改后端**必须重启服务**。

## 工作方式：五步开发流

收到开发任务后按顺序执行，回复里显式标出步骤：

1. **理解需求边界** —— 确认要做什么、不做什么
2. **制定技术方案**
3. **复核方案并优化**
4. **执行**（零省略）
5. **校验**

**未经确认不得跳步直接写代码。** 这条规矩定于 2026-05-12，理由见
[ADR-0004](./docs/decisions/0004-five-step-dev-flow.md)。

配套要求：

- **动手前必须核实**消费方契约、真实数据来源、运行环境（库版本 / CLI 行为）。第一步如果建立
  在猜测上，后面四步全是错的。
- **声明完成前必须自检消费方** —— 改了接口/契约就要检查所有调用它的地方。
- **验收看真实运行**。改 UI 要在真实组件树里验证（`client/harness`），不要手写一个 demo 页面
  自欺欺人；跑 headless 浏览器读 computed 值，不要靠截图猜。
- 局部改动也给完整代码。

## 落档纪律（重要，每次会话都要做）

**做完事必须把结果写进文档。对话会消失，文档不会。** 不管你是哪个工具，这条都适用。

### 一、进仓库（会随开源发布出去，面向使用者和贡献者）

| 做了什么 | 落到哪 |
|---|---|
| 对使用者有影响的改动 | [CHANGELOG.md](./CHANGELOG.md) 的 Unreleased 段，写人话，讲清对用户的影响 |
| 方向性取舍、引入/移除依赖、踩到值得记住的坑 | 新建 [docs/decisions/](./docs/decisions/) 下的 ADR，编号顺延，并更新该目录 README 的索引表 |

纯重构、内部整理不进 CHANGELOG —— 那些看 git log 就够了。

### 二、维护者的私人记录（不在本仓库）

项目维护者另有一套本机私有的开发历史归档 —— 逐日时间线、里程碑、需求池，以及由 git 钩子
自动追加的提交流水。它由本机多个 AI CLI 的会话存档还原而来，**不进这个公开仓库**：里面含
密钥、业务数据和个人记录。

如果你在给维护者本人干活，那套归档的落档要求写在它自己的 README 里，按那份做。
如果你是外部贡献者，这一节与你无关 —— 按上面第一节做就够了。

## 发布纪律

- **未经明确批准不要 push / 开 PR / 合并 / 打 tag 发版。** 改完本地 commit 后停下汇报，
  问「要推 / 发版吗」。
- 本机改 + 构建 + 重启自测 + 本地 commit 可以不问。
- `main` 受 ruleset 保护：禁删、禁 force push、须走 PR（审批数 0，可自合）。自动化一律
  建分支 + PR，不要直推。
- 发版要带上 IvyeaAgent 的 release tag，解析不到就让构建失败，不能悄悄回退 main。

## 几条容易再犯的坑

- **改代码里的默认值不等于改了行为** —— 很多链路的实际选择存在数据库配置里。
- **同一个参数不要在前后端各写一份默认值**，实际生效的是小的那个。
- `package-lock.json` 的 `resolved` 必须指向公共 registry，不能是内网镜像
  （[ADR-0008](./docs/decisions/0008-lockfile-public-registry.md)）。
- 环境变量前缀是 `IVYEA_OPS_*`，迁移老部署时 `SECRET` 和 `PASSWORD_HASH` 的值要原样保留。
- 生产机上**严禁宽泛的 `pkill -f`**，只杀精确 PID。
- 新加的服务绑 `127.0.0.1`，通过主入口鉴权后代理。
- **不按「是哪一家智能体」分叉**：全局智能体可插拔，调用方只问 `capabilities()` 上的旗子或可选协议
  （`SharedConfigurable` / `KnowledgeHome` / `VisionChain`），每家的差异写进 `services/agent_backends/` 的适配器；
  适配器要 ops 的东西走 `ops_port`，不 import 业务层。前后端都有守卫（`tests/test_architecture.py`、
  `client/scripts/check-agent-neutral.mjs`），见 [ADR-0064](./docs/decisions/0064-agent-capabilities-not-identities.md)。
- **Sorftime 的商品详情分两个接口**：`product_detail` 只有标题 / 品牌 / 价格 / 评分，**没有主图组和五点**；
  主图组（`main_image`）、五点（`description`，`<br>` 分隔）、参数表在 `product_content`。`product_customers_say` 的站点参数叫
  `site`（别的接口多是 `amz_site`）。返回体都包在 `{doc, data}` 里，测试桩也要照这个形状写（`sorftime_service.unwrap` 只认带 `doc` 的）。
- **广告词要对着产品核**：关键词类功能不能只看字面相关度，先建产品画像（`insight/product_profile.py`）再逐词核对
  （`insight/keyword_fit.py`），见 [ADR-0065](./docs/decisions/0065-keyword-strategy-reads-the-product.md)。
- **同一套视觉层给几套主题共用，选择器写 `[data-family=…]`，不要逐个列主题 id**；家族里换了主色的成员
  要把家族令牌块里所有带色相的变量重新定义一遍，CSS 里不许再写死颜色字面量（写成令牌）。两条都有守卫测试
  （`test_theme_registry.py`），见 [ADR-0066](./docs/decisions/0066-theme-family-zhumo-and-quota-monitor.md)。
- **一个主题家族的长相只写在自己的文件里**：朱墨（`[data-family="zhumo"]`）不读常春藤的 `--rf-*`；通用组件只认通用令牌
  （`--x-data` / `--x-data-2` / `--x-solid` / `--x-hatch`），不读任何家族的私有变量。有守卫测试，见
  [ADR-0067](./docs/decisions/0067-zhumo-own-family-browser-tabs-fab-accessories-keyword-sources.md)。
- **表头 / 浏览器标签要不透明**：冻结列横滑时透明的 `thead th` 会透出底下的表头字；`--bt-page` 等于 `--bt-strip`
  时选中的标签看不见。网格卡片列写 `minmax(0, 1fr)`，否则不换行的长标题会撑出容器。见
  [ADR-0069](./docs/decisions/0069-audit-follows-global-sources-tool-glyphs-logo-tone.md)。
- **页头三栏等宽时，右栏装不下不会撑宽整行**：`useHeaderFit` 要量 `.dsx-head-end` 自己的溢出，右栏不许在栏内折行，
  否则会悄悄变成两行而不触发逐级收紧。
- **Helium 10 的单位**：`niche_products` 价格是美分、`get_listing_details` 是美元；建议出价只有美元（非美元站点留空）；
  每分钟最多 60 次调用。**西柚**：搜索量是周量（×52/12），费用看返回里的 `cost_credits`。
- **报告的 `agent` / `source` 别在各报告的 `validate` 里收**：引擎 `jobs.clean_params` 统一收、统一校验，各报告的
  `validate` 会丢掉不认识的键。AI 调用不用逐个传 `agent`（`ai.job_agent` 已下发）；新报告想换源就声明 `Kind.sources`，
  只能 Sorftime 的写 `source_note` 说为什么。
- **自定义源的看板能力对不上时先补提示表**（`custom_source_presets.py`，按端点域名），别在自动配置代码里按名字分叉；
  路径从返回最外层写起，单位差异用 `scale`。行字段路径里带 `[0]` = 整包被当成一行，只会取到一个点。
- **页面外框别用 `overflow-x: hidden`，用 `clip`**：hidden 会让外框变成滚动容器，吸顶页头（负外边距贴顶）的上沿被裁掉。
  吸顶改成 `position: relative` 时要把负 `top` 一起清掉，不然整块再往上挪。
- **悬浮球的位置只有 `lib/fabPosition` 一份**：新挂件不要自己存位置；页面底部有工具条就标 `data-fab-avoid`，别去改球的样式。
- **SVG 的 `fill` / `stroke` 属性不认 `var()`**，主题色一律写进 `style` 或 CSS 类。
- **AI 额度只走各家命令行自己的本地接口**（`services/quota/`），不读各家的登录凭据、不直接调它们的后端；
  起子进程要用 `quota/proc.py`（沙箱 cwd、摘凭据、超时整组杀）。账号邮箱进页面和日志前要打码。
  例外只有按量计费、没有命令行的（DeepSeek）：只调厂商**公开**的余额接口，Key 从 `quota/keys.py` 按「哪个槽选了这家」取，
  不落盘不进日志；没配 Key 就 `status: off`（界面不显示）。浮标显示谁、列表怎么排只在 `components/quota/format.ts`
  的 `pickChip / rankProviders` 里定（ADR-0075）。
- **解析命令行输出前先去掉颜色控制符**（`cli_accounts/login.plain`）：Codex 0.177 不认 `NO_COLOR`，链接和一次性码两边都粘着
  `\x1b[94m…\x1b[0m`，不去掉就认不出来。测试里的假输出要照真实的带上颜色码，干净的假输出会让测试一直绿。
- **组件的根类名别撞名**：两个组件都写 `.lxa`，后写的 `display:flex` 压掉了前一个的两栏网格，清死声明时又把对的那条删了
  （AI 分析右边空白）。新组件起类名先 grep；守卫 `tests/test_css_root_collisions.py`：同一个根类名在两处定义不同的
  `display` 会挂（ADR-0076）。
- **深度分析换数据源按能力登记**：适配器会话加方法、`CAPS` 声明（`keyword_trend` / `asin_daily`），`deep_inputs` 自动收进
  能跑的数据源；某家不能跑写 `Kind.source_notes`，别在报告里按数据源 id 分叉。Helium 10 Cerebro 反查不按搜索量排，
  要取多了自己排（ADR-0076）。
- **只属于某一家智能体的设置不放进「全局智能体」卡**：适配器在探测结果里给 `settings_panel`，界面从
  `pages/workbench/settings/agents/registry.ts` 按名字取面板（放设置页目录：`lib/` 不许引用页面）。连接卡缓存记着查的是哪一家，
  对不上现在的全局智能体就作废（ADR-0075）。
- **多账号切换（`services/cli_accounts/`）是唯一碰登录文件的地方**：只整份原子搬运、搬前校验是完整 JSON，认账号只读
  标识字段（账号 UUID），不取令牌。切号只换「当前生效的登录」，不要改成每号一个 `CLAUDE_CONFIG_DIR`（对话历史会分家）；
  **绝不拿当前账号的副本跑命令行**（续期会顶掉正在用的登录）；新账号在临时目录里登录，别先退出当前号（新版会作废它）。
  测试必须用临时 HOME，见 [ADR-0073](./docs/decisions/0073-cli-subscription-accounts-switch.md)。
  **`codex login` 一启动就删掉所在 CODEX_HOME 的现有登录**：想看它输出什么也只能在隔离的 CODEX_HOME 里跑（开发时踩过，把维护者登出了）。
- **撞上限（`kind="limit"`）只在适配器里认、在 `agent_backends/limits.py` 里处理**：新调用方用 `limits.run_task`，
  别在调用方自己 catch 后按「是哪一家」重试；ops 起的 Claude 带 `IVYEA_OPS_TASK=1`，用户装的终端钩子据此不重复处理（ADR-0074）。
  抛撞上限一律走 `limits.limit_error`（顺手记「刚撞过」，额度面板靠它照实标出）。**额度面板显示有余量不代表真能跑**：
  Grok 免费档的短时限流计费接口读不到（撞上后照样报 3%），只能在真撞上时知道（ADR-0085）。
- **说某家「没有某项数据」之前先实调**：选品曾把 Helium 10 / 西柚灰掉写「没有这几项」，其实缺的是适配器（ADR-0070）。
  选品新增数据源 = `selection/source_<id>.py` + `sources.REGISTRY` 一行；类目报告从 Top100 用 `selection/topn` 算，别另写一份。
  Helium 10 销量取 `child_monthly_sales`（父体 `monthly_sales` 会重复计）、价格是美分；西柚一次评估约 150 积分，
  生成类目洞察资源一次 500，只走「附加项」（`sources.Option`，勾上才花）。**西柚没有买家声音**（评价分析只有分布），
  别再写成「花 500 就有」（ADR-0071）。要额外花钱的数据一律登记成附加项，别在引擎 / 界面里按数据源分叉。
- **给某个主题做的样式只挂在那个家族下，撤的时候只撤维护者点名的那一项**：朱墨的灰底标签条曾漏到全主题（ADR-0071），
  回收时又把全主题都要的标签居中 / 浏览器式样式一起撤了（ADR-0072：维护者只要颜色恢复）。`browser-tabs.css` 有守卫
  （给页头上底色的规则必须挂朱墨）；新加「给 X 主题」的规则挂 `html[data-family="x"]`。
  验收「其它主题没变」：拿改动前的提交起一个验证台，逐主题截同一块比像素 —— **先确认截到的真是那套主题**
  （读 `data-theme`）：验证台曾把迁移版本号写死，被迁移名单覆盖的主题都被换成了新默认。
- **「全部已接的」只定义一处**：后端 `cross_source.ALL / is_all / all_ids`，前端 `lib/sourceScope`。新报告页要支持就复用，
  别各写一份文案或判定；选某一家 = 只用那一家，不许悄悄扣别家额度（ADR-0072）。
- **Sorftime 返回里的 `doc` 说明会过期，以 `data` 的实际形状为准**：`category_trend` 换成扁平数组后 doc 还写「yyyyMM=N」
  （ADR-0078）。接口变了先在连接中心点「让智能体修」，它会带上真实返回；修完点「重新检查」只查那一条。
- **「有哪些数据源」只认 `source_builtins`（名单）+ `source_catalog`（汇总）**：别在页面或服务里再写一份数据源名单
  （授权页写死四家，后来接的 Helium 10、西柚哪儿都不出现，ADR-0079）。自己接的数据源 IvyeaAgent 经 `ivyea-ops` 只读中转用，
  密钥不抄进 `mcp.json`。朱墨把表头转等宽大写：表头别放英文产品名。
- **懒加载的大块内容 + 改滚动位置 = 小心浏览器滚动锚定**：技能编辑器长高时页面被原生锚定推走 1777 像素，脚本里一次滚动都没有
  （ADR-0078）。排查时给 scrollTop / scrollBy / scrollIntoView / focus 打桩，全无调用就是锚定；用 `overflow-anchor: none` 收口。
- **改 `custom_source_presets` 的提示即对已接入的源生效**（`runtime_spec` 只加不改）；要修已存映射里错的那项得重新自动配置。
- **Bot 中控台的程序 Bot 只读**：`bots/runner.run_program` 以 `mode="none"` 调 `call_tool`，只放 R0/R1；别为了「让它能做完」放宽档位，
  会改东西的步骤就该停下叫人（ADR-0080）。`routers/bots.py` 里通配的 `/{action}` 路由必须最后注册。智能体执行 `write=False`
  时读不了文件，上游结果要内联进提示词。
- **同一父元素下的兄弟组件别用同一个 key**：Bot 卡片抽屉里四个面板都写了 `key={card.id}`，React 把「此刻」复制成两三份，
  点批准 / 输入插话都落在看不见的那份上（ADR-0081）。要「换卡就重置状态」就给 key 加前缀：`"live-" + card.id`。
- **Bot 的跑着时能力按 `Capabilities.inject / permissions / questions` 判**，别按智能体名字分叉；新接一家支持了就在它的
  `capabilities()` 里打开、实现 `chat()`（ADR-0081）。`/api/bot-hooks/` 是唯一免登录 + CSRF 豁免的前缀，令牌只存哈希。
- **Bot 代码卡的自动提交只收真改动**（`gitwork.JUNK_PATHSPECS`）：生产真跑时 `__pycache__/*.pyc` 被 `git add -A` 提交过。
  要多排除什么加在那一处，别在调用方再过滤一遍；「有没有要提交的」按暂存区判，不按 `status`（ADR-0081）。
- **名册 `caps` 是声明，`live_caps` 才是跑着时真能做的**（要有 `chat()`）：界面上说「支持插话 / 逐步审批」只认后者。
- **视频走「档案文字」不走「直接给模型看」**（`services/video_digest.py`）：换了全局智能体也不失明；生产要有 ffmpeg
  （`imageio-ffmpeg` / `IVYEA_FFMPEG`），没有时接口回 501 说清楚，别改成假装成功。
- **Bot 分身只在 `bots/runner._engine` 解析成「引擎 + 身份提示词」**（ADR-0082）：别处别自己 `registry.get(分身 id)`；
  要知道落在哪家用 `roster.engine_of`。分身和引擎共用登录，**busy / 并发上限按引擎算**（`state.busy`、`card_bots` 存的是引擎）；
  同引擎的分身不许互相赛跑。有守卫测试钉住「只有 runner 调 `registry.get(`」。
- **适配器的工具事件一律交给 `agent_backends/steps.relay`**：它同时发老的 `"step"` 一行字和新的 `"tool"` JSON（步骤清单）。
  动词 / 目标 / 行数只在 `steps.describe` 按工具名推，别在适配器里各写一份；结果只认「N passed / failed」，别的不编。
- **页面里别再做贴底 sticky 的条（`data-fab-avoid`）**：全站右下角有额度悬浮球 + 智能体球，贴底条会和它重复、正文从条下透出，
  且 `body:has([data-fab-avoid])` 会把球整体抬高（被拖过的球还会跑到页头上）。要常驻的信息放进页面内容流；页面底部留够悬浮球的高度。
  `data-fab-avoid` 只给手机终端那种真正贴屏幕底的工具条用。（2026-12-16 Bot 页额度条返工）
- **Bot 页的新样式在 `styles/bots-flow.css`（前缀 `bw-`）**；侧栏 `.ni` 的内边距被主题皮肤 `html[data-skin] .ni` 压着，
  要缩进写成 `.bxs .ni.bxs-bot.sub` 这种更具体的选择器。`AppDialog` 不给内容区留白，内容自己给 padding。
- **验证台路由带查询串时以 `&` 结尾**：验证台会在后面拼 `?t=主题`，`/console?session=s3` 会被读成 `s3?t=…`（ADR-0080）。
- **新板块要「进去换侧栏」走 `layouts/sidebarSlots.tsx` 登记**，别在 MainLayout 里按路径写分支；预览文件走 `components/preview`
  一个预览器（`openArtifact`），HTML 永远不 inline、两档 sandbox 不能同时给。

## 想了解这个项目怎么走到今天

- [docs/decisions/](./docs/decisions/) —— 14 份 ADR，为什么这么选
- **任务台桥调 `run_task` 必须传 `on_progress`**：只有它让走「一次性任务」的外部智能体在任务台逐字出（`console_bridge/turns._ProgressPump`）。
  新适配器要流式就在 `run_task` 里调 `on_progress("text", 增量)`，别在桥里按智能体分叉。**Grok 的 `--include-partial-messages`
  给完增量会把整条消息用同一形状再发一遍**，不吞掉就重复（`grok._Events(partial=True)`），见 [ADR-0077](./docs/decisions/0077-automation-depth-console-progress-stream-rail.md)。
- **自动化的走势 / 台账 / 总览只从 `scheduled_runs.report` 算**（`services/automation_insight.py` 纯函数），别另建历史表；
  台账只用跑完且有结论的运行，没跑成 / 没数据的那几次不能算问题「没了」；旧结论要带日期，别当成「现在」（ADR-0077）。
- **报告页的历史记录只交数据**：三页把记录整理成 `HistoryRow`（`lib/reportHistory.ts`）交给 `components/ReportHistory`，
  别在页面里再写条目 JSX。「报告完成就存一份」的副作用要排除从历史打开的那份（`loadedId`），不然每点开一次多一条重复记录。
- **框里再放输入框用设计系统的 `.dsx-search` + `.dsx-input`**：各主题对 `input` 有 `!important` 的边框 / 圆角规则，
  自己画外框再放个裸 `input` 必然框里套框；`.dsx-search` 里的 input 各主题都已归零。

## 持续质量门禁

- 改动前核实架构、业务口径、数据来源、上下游、版本和未提交工作。最小修改，保留已有能力、配置、兼容入口和使用习惯。未获授权不动生产数据。
- 新功能同步加自动化用例。修复先保留能稳定失败的回归用例，改后实跑原场景、依赖模块和异常路径。公共组件、数据模型、接口、工具协议和基础设施变化要复核全局影响，跑完整相关套件。
- 在 [质量台账](docs/qa-audit/COVERAGE.md) 记录功能、测试编号、证据和未验条件。路由、API、工具、MCP、Skills、后台任务、工作流有变时，同时更新对应清单和回归断言。核对原始值、计算、展示、导出、模型引用和业务最终状态。
- UI 使用真实组件验证桌面和手机，保留截图与尺寸。Agent 必须验证工具执行、结果回灌、审批与最终产物。模拟服务和脚本模型只证明相应测试边界。真实外部集成需要单独授权与证据，禁止测试引发扣费、外发、真实投放或订单操作。
- [命令和验收门槛](docs/qa-audit/README.md) 适用于所有开发者和 AI 工具。必须逐项报告失败、未测、阻塞、部分覆盖和不稳定项。禁止削弱断言、删用例、藏异常、伪造成功或绕过门禁。必需检查缺失、跳过或未通过，禁止合并或发布。未实际验收不得宣称完成。
