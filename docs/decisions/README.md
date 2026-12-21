# 架构决策记录（ADR）

每份文件记一个决策：当时的背景、决定了什么、为什么这么选、后来付出了什么代价。

git log 记得住「改了什么」，记不住「为什么不选另一条路」。这个目录补的就是后者。

## 什么时候写一份新的

- 选了 A 方案而否掉了 B 方案，且这个选择会长期影响后面的代码
- 引入或移除一个重量级依赖
- 改变了某个东西的边界（谁负责什么、数据从哪来）
- 踩了一个坑，而这个坑的根因值得让未来的自己记住

日常改 bug、加功能不用写 —— 那些看 [CHANGELOG](../../CHANGELOG.md) 和
维护者本机私有的开发时间线。

## 索引

| 编号 | 决策 | 日期 |
|---|---|---|
| [0001](./0001-self-hosted-web-workbench.md) | 做成自托管 Web 工作台，而不是桌面软件 | 2026-04-19 |
| [0002](./0002-own-the-frontend.md) | 放弃反向代理别人的 Dashboard，自己拥有整个前端 | 2026-05-03 |
| [0003](./0003-unify-under-one-workbench.md) | 所有 Web 能力收编到一个工作台 | 2026-05-09 |
| [0004](./0004-five-step-dev-flow.md) | 五步开发流：未经确认不得跳步写代码 | 2026-05-12 |
| [0005](./0005-agpl-license.md) | 许可证选 AGPL-3.0 | 2026-06-07 |
| [0006](./0006-rename-to-ivyeaops.md) | 更名 ops-hub → IvyeaOps | 2026-06-03 |
| [0007](./0007-lingxing-gateway.md) | 领星 ERP 走自建网关，写操作一律人工确认 | 2026-06-04 |
| [0008](./0008-lockfile-public-registry.md) | package-lock 必须指向公共 registry | 2026-06-08 |
| [0009](./0009-build-own-agent.md) | 自己做 agent，而不是一直依赖外部 CLI | 2026-06-16 |
| [0010](./0010-knowledge-base-front-door.md) | 知识库前门从 GBrain 切到 IvyeaAgent | 2026-07-10 |
| [0011](./0011-agent-chat-reliability.md) | 会话可靠性：断链不重发，改轮询落盘结果 | 2026-07-16 |
| [0012](./0012-sorftime-contract.md) | 外部数据源的真实契约要用测试钉住 | 2026-07-29 |
| [0013](./0013-drop-hermes-from-auto-paths.md) | 自动链路全面去 Hermes，统一走 IvyeaAgent | 2026-08-06 |
| [0014](./0014-drop-gbrain.md) | 彻底摘掉 GBrain | 2026-08-16 |
| [0015](./0015-fold-assistant-and-imagegen-into-console.md) | AI 问答与 AI 生图并入任务台 | 2026-08-17 |
| [0016](./0016-sync-hub-skills-into-agent.md) | Skill 中心的 amazon 技能注册进 IvyeaAgent 技能库 | 2026-08-17 |
| [0017](./0017-lucent-theme-shares-quiet-shape-layer.md) | 琉璃主题复用静谧的形状层，只加材质/高度/动效/排版 | 2026-08-21 |
| [0018](./0018-token-stats-count-cache-tokens.md) | Token 统计把缓存计入总量，并接入 IvyeaAgent / DeepSeek Harness | 2026-08-21 |
| [0019](./0019-bundle-webfonts.md) | 界面字体自带字库，直接放 public/fonts | 2026-08-21 |
| [0020](./0020-attached-image-readout-belongs-to-the-user-message.md) | 附图的文字版归属于 user 消息，不再塞进 system | 2026-08-21 |
| [0021](./0021-model-switch-is-per-session-not-global.md) | 任务台切模型只影响当前会话，改全局是另一条明路 | 2026-08-21 |
| [0022](./0022-subscription-login-in-the-web-ui.md) | 订阅制模型的登录搬进网页，且只给管理员 | 2026-08-21 |
| [0023](./0023-dock-renders-the-console-itself.md) | 悬浮球不再自己实现对话，直接渲染任务台 | 2026-08-21 |
| [0024](./0024-one-feishu-config-two-places-to-land.md) | 飞书只填一次；凭据落两处，看门狗那份不许依赖 agent | 2026-08-23 |
| [0025](./0025-scrape-without-docker.md) | Listing 采集去掉 Docker，兜底改用本机浏览器 | 2026-08-23 |
| [0026](./0026-cockpit-daily-ops-panels.md) | 驾驶舱接日常运营数据：促销倒计时、广告看板、小幅止血直调走快车道 | 2026-08-23 |
| [0027](./0027-a-turn-reads-as-it-happened.md) | 一轮任务按发生顺序读（正文与工具交错），直播和刷新后是同一个东西 | 2026-08-27 |
| [0028](./0028-you-can-talk-to-a-running-turn.md) | 任务跑着的时候不该闭麦：追加指令、真停止、选项卡、正在跑的标记、时刻 | 2026-08-28 |
| [0029](./0029-merge-lingxing-into-cockpit.md) | 领星 ERP 并入运营驾驶舱：同一个工单系统不该跨两个板块 | 2026-08-29 |
| [0030](./0030-show-image-reuses-workspace-binding.md) | Agent 给用户看图，权限复用「工作区绑目录」 | 2026-08-30 |
| [0031](./0031-uploads-default-to-this-conversation.md) | 上传的文件默认只属于这次对话 | 2026-08-30 |
| [0032](./0032-drop-restated-drafts.md) | 模型把同一段整段重抄时，只留最后一份（逐字前缀判据） | 2026-09-02 |
| [0033](./0033-console-artifacts-are-addressed-by-id.md) | 任务台产物按 id 寻址，路径永不来自前端；html 永不 inline | 2026-09-10 |
| [0034](./0034-custom-mcp-data-sources.md) | 自定义 MCP 数据源做成注册表+映射配置，内置三家保持写死 | 2026-09-10 |
| [0035](./0035-artifacts-live-under-the-answer.md) | 产物卡片挂在回答下面；命令写出来的文件也要记 | 2026-09-10 |
| [0036](./0036-board-consolidation.md) | 板块收缩：一件事只留一个入口 | 2026-11-29 |
| [0037](./0037-ivy-default-theme.md) | 默认主题换成「常春藤」，与 Ivyea 全系列站点同色 | 2026-11-29 |
| [0038](./0038-inbox-and-store-insights.md) | 收件箱只聚合不复制；店铺数据连不上时退回旧缓存并照实说 | 2026-11-29 |
| [0039](./0039-bi-warehouse.md) | 经营分析：领星「产品表现」按天入本地数据仓 | 2026-11-29 |
| [0040](./0040-design-system-v2.md) | 界面规范 v2：一层设计系统样式收敛全部板块 | 2026-11-29 |
| [0041](./0041-design-system-v3-craft.md) | 界面规范 v3：精装组件与逐页重排 | 2026-11-29 |
| [0042](./0042-ivy-palette-contrast.md) | 常春藤 v3.1 配色：拉开底 / 卡 / 字的层次 | 2026-11-29 |
| [0043](./0043-connection-center.md) | 系统配置改成连接中心：首屏连接卡 + 折叠项 | 2026-11-29 |
| [0044](./0044-buyer-mail.md) | 买家来信：IMAP 只读收亚马逊邮件，回复只能人点发送 | 2026-11-29 |
| [0045](./0045-automation-steps.md) | 「定时任务」升级为「自动化」：环节、五态、试运行只给会写的环节 | 2026-11-29 |
| [0046](./0046-console-capabilities-from-routes.md) | 任务台能力从业务接口自动生成 | 2026-11-30 |
| [0047](./0047-console-evals-on-fixed-data.md) | 任务台评测：真模型 + 隔离环境 + 固定假数据 | 2026-11-30 |
| [0048](./0048-result-cards-known-fields-only.md) | 结果卡片只画认识的字段 | 2026-11-30 |
| [0049](./0049-automation-reports-engine.md) | 自动化：程序取数和判断，AI 只看算好的数 | 2026-12-01 |
| [0050](./0050-three-model-slots.md) | 模型只有三槽：主脑、看图、生图 | 2026-12-01 |
| [0051](./0051-external-agents-only-driven.md) | 外部智能体只列有驱动的 | 2026-12-01 |
| [0052](./0052-product-selection-sop.md) | 选品分析：SOP 每一步由程序取数打分，AI 只写解读 | 2026-12-02 |
| [0053](./0053-visual-refine-layer.md) | v4 精装层：refine.css 收口字重、字体、圆角、按钮和图标 | 2026-12-02 |
| [0054](./0054-color-and-dataviz.md) | v4.1 配色与图表：中性色收回纯灰，颜色交给品牌和数据（家族色、柱图、占比条） | 2026-12-02 |
| [0055](./0055-source-health.md) | 数据源健康：接口契约每天比、金丝雀每周跑、解析为空即上报；修 Sorftime 2026 年 6 处静默失效 | 2026-12-02 |
| [0056](./0056-insight-report-engine.md) | 统一报告引擎：市场调研 / 打法推荐 / 深度分析改为程序算数、AI 只解读的后台任务；查实 Sorftime 金额为站点本币等口径 | 2026-12-02 |
| [0057](./0057-multi-erp-accounts.md) | 真·多店铺：一个实例接多个领星账号（全局 SID 偏移、网关分发、跨账号写拒绝）；其它 ERP 复用业务层只换适配器 | 2026-12-03 |
| [0058](./0058-mcp-oauth-helium10.md) | MCP 数据源支持 OAuth 登录（发现 / 动态注册 / PKCE / 自动续期）；预置 Helium 10 | 2026-12-03 |
| [0059](./0059-keyword-strategy-and-agent-tools.md) | 关键词策略（程序分组、否定词、出价压线、批量表）；Agent 毛利拆解 / 关键词策略 / 上架可行性三件工具 | 2026-12-03 |
| [0060](./0060-one-row-header-and-white-theme.md) | 页头全站一行吸顶、放不下逐级收紧不折行；默认主题改为常春藤·白；经营分析表格压缩 | 2026-12-03 |
| [0061](./0061-chunk-load-resilience-and-delivery.md) | 分块加载失败自愈（lazyRetry + 自动刷新一次）；构建不清空 dist；/assets 强缓存 + nginx gzip；背景画只给 classic 皮肤 | 2026-12-08 |
| [0062](./0062-layering-and-decoupling.md) | 分层解耦：路由只做传输层、业务层不认识 HTTP（ServiceError / ContractError）、前端只走 api 层、不留兼容转发；后端与前端分层守卫测试 | 2026-12-08 |
| [0063](./0063-pluggable-global-agent.md) | 全局智能体可插拔：AgentBackend 协议 + 注册表；ops MCP 当共享层（知识库/记忆/技能对所有智能体通用）；能看图就由全局智能体看；任务台外部智能体桥（ops 自存 ext- 会话、流式 + 原生续聊、断开不打断；Claude 经 stdin 控制协议真审批 / 提问卡 / 插话，接不上的按只读并说明） | 2026-12-09 |
| [0064](./0064-agent-capabilities-not-identities.md) | 调用方只认能力不认是哪一家：Capabilities 加 builtin_shared / model_override / native_console / native_knowledge / vision_chain；审计统一执行器 audit_runner（只调 run_task，停止 = 取消协程由适配器真停）；适配器只经 ops_port 要 ops 的东西；前后端守卫（禁按 id 分叉、适配器不往上依赖、Console.tsx ≤400 行） | 2026-12-09 |
| [0065](./0065-keyword-strategy-reads-the-product.md) | 关键词策略先读懂产品（画像：AI 抽取 + 程序核实出处）再逐词核对（程序挡属性冲突 + AI 判其余），冲突词进否定（词组 / 精准按是否误伤自动选）；数据源走 KeywordSource 协议、分析智能体可选；Listing 采集 Sorftime 兜底读 product_content、全空就失败并写明原因 | 2026-12-09 |
| [0066](./0066-theme-family-zhumo-and-quota-monitor.md) | 主题家族（`family` + `[data-family]`，守卫测试防手抄成员 id 和透色）+ 朱墨主题（一屏只亮一处朱红）；AI 命令行额度监控只走各家官方命令行的本地接口（零 OAuth），后台随机 20–40 分钟、阈值进收件箱、通知默认不开 | 2026-12-09 |
| [0067](./0067-zhumo-own-family-browser-tabs-fab-accessories-keyword-sources.md) | 朱墨独立成家（`family: zhumo` + 自己的令牌和全站皮肤，不读 `--rf-*`，通用组件只认 `--x-data/--x-hatch` 等通用令牌）；页内标签做成居中的浏览器标签（右栏溢出要让 useHeaderFit 量得到）；悬浮标挂件槽（浮标发布位置、挂件注册、外壳渲染，三方互不认识）；关键词数据源 Sorftime / Helium 10 / 西柚可插拔；自动配置三个候选择优 | 2026-12-09 |
| [0068](./0068-report-agent-and-source-pickers-dashboard-presets-quota-used.md) | 报告的「谁来写」「从哪取数」由引擎统一收（`jobs.clean_params`，智能体经 ContextVar 下发，`Kind.sources/source_note` 声明可用源）；竞品反查 / Listing 改写取数挪到 `deep_inputs`；看板认得的数据源 = 按域名的提示表 `custom_source_presets`（真调验证，不是写死）；自定义源限流自学；额度一律显示已用 + 各家标志注册表 | 2026-12-10 |
| [0069](./0069-audit-follows-global-sources-tool-glyphs-logo-tone.md) | 审计「跟随全局」就是全局智能体（`audit_default_runner` 进 RETIRED）；ASIN 审计数据源 = 提示词里的偏好 + 标出处，选品数据源按 SOP 必需能力判定、缺的灰显；分析工具图标自绘注册进 Icon；Logo 色调是主题属性（mask 着色、可锁回品牌绿）；额度长条贴边横排 | 2026-12-10 |
| [0070](./0070-selection-adapters-h10-xiyou-dashboard-preset-layering-fab-stack.md) | 选品数据源改注册表 + 每家一个适配器（Helium 10 / 西柚接上，类目报告由 Top100 现算 `selection/topn`，机会池口径照实标、只有销量不打分）；看板补数随提示表即时生效（`runtime_spec` 只加不改：`totals` / `also` / `per`、新能力 `home_market_sales_series`、导入历史按列 UPSERT）；额度长条贴边仍上下叠（球让出预留高度）；部分取代 0069 | 2026-12-10 |
| [0071](./0071-zhumo-only-browser-tabs-quota-pop-follows-fab-xiyou-insight-option.md) | 浏览器式页头标签只属于朱墨（其它主题恢复原样、守卫测试）；额度弹窗订阅 `useFabPos` 跟着浮标、按半屏左右对齐；选品数据源可登记「附加项」`sources.Option`（勾上才解锁能力、计入估算、出现对应步骤），西柚「类目洞察」约 550 积分、整个类目口径单独成卡不进打分；更正 0070：西柚没有买家声音 | 2026-12-10 |
| [0072](./0072-source-all-option-zhumo-default-tab-strip-color-only.md) | 数据源下拉第一项「全部已接的」统一选品 / 市场调研 / 打法推荐 / 关键词策略（默认那家出报告 + 其余已接的交叉验证；选一家只用一家；定义只在 `cross_source.ALL` + `lib/sourceScope`），删掉问询小窗，打法新流程补交叉验证；灰底标签条只给朱墨、标签样式全主题保留（部分取代 0071）；朱墨设为默认（迁移 v6 白名单）、Logo 枯叶深棕（`logo: theme`）；朱墨胶囊选择器字对齐 SheetSelect；系统配置智能体成卡；验证台迁移版本号不再写死 | 2026-12-10 |
| [0073](./0073-cli-subscription-accounts-switch.md) | AI 命令行多账号：存几个订阅账号、额度用完一键切换（只换当前生效的登录，对话 / 记忆 / 正在跑的任务不动）；新账号在临时目录里网页登录（不先退出当前号）；切换先存回续期后的登录、核对不上就回滚；当前账号只认生效登录里的账号 UUID；默认什么都不做、自动切换默认关；细化 0066 的凭据边界（整份原子搬运、只读标识字段） | 2026-12-13 |
| [0074](./0074-resume-after-usage-limit.md) | 撞到额度上限后自动接着做：适配器只认出来（kind=limit），换号 / 等重置由账号库登记进智能体层；任务台同一轮换号续跑、没号就排到重置后自动续一轮；后台报告换号重跑；终端会话靠 Claude Code 的 StopFailure 异步唤醒钩子（默认不装，走文件不走 HTTP）；Codex 进多账号（只换 auth.json、设备码登录、codex login 会删现有登录） | 2026-12-15 |
| [0075](./0075-global-agent-card-own-settings-quota-ranking.md) | 全局智能体卡只管选谁，各家自己的设置（IvyeaAgent 的模型 / 服务 / 订阅登录）放自己的卡（探测结果给 settings_panel，界面按注册表取）；连接卡缓存按「查的是哪一家」作废；额度浮标优先显示在用且有额度的那家、列表能用的在前没登录的沉底；DeepSeek 余额 + 峰谷（唯一不走命令行的，只调官方余额接口）；Grok 进全局智能体；Antigravity 多账号（HOME 指到副本、DBUS 置空只走文件） | 2026-12-15 |
| [0076](./0076-deep-analysis-sources-by-capability-header-card.md) | 深度分析按能力（CAPS：keyword_trend / asin_daily）接数据源：关键词竞争接上 Helium 10 / 西柚、流量异动接上西柚（主序列可以是日流量，多自然 / 广告两条原因），评论聚类仍只 Sorftime；专项分析内嵌两列、打开报告撑满整行；朱墨页头整行一张白卡、标签透明朱砂短线；圆角 bug = 悬停规则没排除选中标签的左脚；AI 分析空白 = .lxa 类名撞名（加守卫） | 2026-12-15 |
| [0077](./0077-automation-depth-console-progress-stream-rail.md) | 自动化往深做：总览（要处理 / 接下来一周 / 稳不稳 / 没开的）+ 环节四页（结论 / 走势 / 问题追踪 / 运行记录），全从已有运行报告算（automation_insight 纯函数），旧结论标日期；外部智能体 run_task 的进度回调当流（Grok 整条回声要吞）；任务台右侧栏按「问」重做；页头 fit-1 状态小字被截、排行名字压条 | 2026-12-15 |
| [0078](./0078-source-fix-agent-review-modes-skill-scroll.md) | 数据源接口变了 → 「让智能体修」（source_fix 备齐真实返回 + 调用点交 autofix，不受报错自动修复开关管）+ 单条重新检查；「金丝雀」改名「每周实测」；评论聚类单个 / 多个 ASIN / 类目三模式（同一套主题、分批标、程序数波及）；技能管理两栏各自滚（滚动锚定坑） | 2026-12-16 |
| [0079](./0079-source-catalog-and-ivyea-relay.md) | 数据源名单一处（source_builtins 底层）+ 总清单（source_catalog：填没填 / 上次检查 / 智能体怎么用得到）；授权页、MCP 页、连接中心都认自己接的源；IvyeaAgent 经 ivyea-ops 只读中转用自定义源（没自定义源不挂）；数据源工具清单两段式（H10 1MB）；能力市场表格卡片横滑 / 圆角 / 手机叠行 | 2026-12-16 |
| [0080](./0080-bot-control-center-and-artifact-preview.md) | Bot 中控台：一句目标拆成任务白板，按能力派给本机各家智能体 + 只读的 ops 程序 Bot，另一家逐条验收、返工、卡住进收件箱 / 飞书、做完汇报，可追加；进 /bots 侧栏整条换（侧栏插槽）；能力市场智能体页改 Bot 名册、模型服务商折叠；产物预览一个预览器三处用（Excel / PPT / Word / 网页两档沙箱 / mermaid / 音视频） | 2026-12-16 |
| [0081](./0081-bot-orca-parity-and-video-understanding.md) | Bot 补齐 Orca 差距：跑着时插话（能接话的当场送、不能的带着话重来）/ 它反问你 / 逐步审批（按能力）/ 拆细成子卡 / 2～3 家同做评委挑 / 定时·Webhook·飞书自动开单 / 通用命令行智能体适配器 + 预设 / 代码任务 git worktree + diff 逐行意见 + 合并 + PR / 网页快照（防重绑定）/ PWA；视频抽帧 + 看画面 + 转写成「视频档案」给任何一家 | 2026-12-16 |
| [0082](./0082-bot-workbench-redesign-and-personas.md) | Bot 工作台重设计：适配器发结构化步骤（`"tool"` 进度，`steps.relay` 一处翻译）存成卡片 trace；工作单默认「流程」（委派图 / 卡片段落带步骤清单和换号卡 / 两张以上在跑可并排 / 右栏改动·产出·等你），总览卡片网格 + 此刻名册 + 底部额度条，侧栏分组，@ 点名与插话转派；只剩一家能用时建分身分工，占位按引擎算，验收换引擎→同引擎换角色（照实标注）→自动建审查员 | 2026-12-16 |
| [0083](./0083-bot-scheduler-fixes-brain-providers-rail-tables.md) | Bot 调度体检修复：跨工作单排队不再停成「需要你」（`state.queued`，收尾 `poke_all`）、重启 / 暂停只接着验收不重做、拆完时已取消就不放卡、同做只剩一家时验收回避真正做成的那家、问你 / 拆细计费、触发器每次现查建者（停用 / 降级 / 删除即拒）、#编号撞尾号挑在跑的；主脑服务商（IvyeaAgent 能力矩阵）带各家标志、分组、状态，可「设为主脑」（`lib/brainDefault` 一份写法，换家清 key），当前主脑由 ops 从 `/health` 补；右侧栏报告表格按列宽档（`md-col-s/l`，只右侧栏认）不折碎、首列钉住、可加宽 | 2026-12-16 |
| [0084](./0084-bot-borrow-list-memory-patrol-sources-discuss.md) | Bot 借鉴清单全做：定时触发器 / 巡视 / 任务来源轮询并进统一调度（`schedules.register_target`，自动化页看得到）；每人 × 每个 Bot 的记忆（执行和「对话」都带，回答末尾记忆块入库）；外来内容一律 `external.wrap` 当信息不当指令 + 工作单记谁要的；派活前先给你看（改了再发）；额度用尽预估 + 撞上限知道重置时刻就到点自动接着做；巡视（只读取数→建议进收件箱→一键工作单）；任务来源（GitHub issue / 飞书多维表格，做完写回）；群聊讨论→工作单；盯 PR 检查与评审意见、带日志 / 意见返工再推；结果存知识库、任务台对话↔工作单 / 存成 Bot | 2026-12-16 |
| [0085](./0085-grok-free-burst-limit-planner-fallback-bot-page-polish.md) | Grok 免费档短时限流（计费接口读不到）：适配器认出来带 2 分钟重置、写字看图等一次重跑；「刚撞过上限」记给额度面板照实标出；拆任务撞上限换下一家写；Bot 页删掉与浮标重复的额度列表和与「此刻」重复的侧栏名册，右栏钉住自己滚，举例弱化，拆任务画面，白板 / 汇报 / 动态上卡片 | 2026-12-17 |
| [0086](./0086-bot-page-color-icons-hub-orb-followup-bar-centered-content.md) | Bot 页第二轮：右栏 `overscroll-behavior:contain` 没东西可滚时吞滚轮→删；图标色位令牌 `--x-hue-*`（不表示好坏）+ 程序卡按功能着色 / 步骤按动作着色 / 节点状态色条；中控彩色外圈会转；接着做改成钉底的矮输入条；`.content` 子元素宽屏居中（全站） | 2026-12-17 |
| [0087](./0087-skg-node-edge-and-python-sidecar.md) | SKG AI 使用 Node 边缘服务满足部署契约，完整 FastAPI 业务通过可选 sidecar 复用；传统 Python Docker 运行方式保留 | 2026-12-19 |
| [0088](./0088-full-node-migration-blocker.md) | 全量 Node.js 迁移不能在 edge 阶段宣称完成：记录生产路径、兼容风险，状态转为进行中并转入阶段路线 | 2026-12-19 |
| [0089](./0089-node-migration-roadmap-and-auth-slice.md) | 全量 Node.js 分阶段迁移路线与第一、二阶段认证 / 只读业务切片，包含验收标准和兼容边界 | 2026-12-19 |
| [0090](./0090-node-phase-two-read-slice.md) | 第二阶段 settings/config、SQLite 边界与只读数据源切片，明确密文、sidecar 和探测边界 | 2026-12-19 |
| [0091](./0091-node-settings-core-write-and-crypto.md) | 第三阶段 settings 核心写入、AES-GCM、管理员权限与 Python 副作用边界 | 2026-12-19 |
| [0092](./0092-node-custom-data-source-write-probe-oauth-slice.md) | 第四阶段自定义数据源写入/删除、MCP probe/test、OAuth 状态边界与 relay 遗留边界 | 2026-12-19 |
| [0093](./0093-node-phase-four-b-relay-and-sidecar-boundaries.md) | 阶段 4b 受 sidecar 门控的 relay 配置同步、autoconfig/remap 兼容契约与 settings 副作用边界 | 2026-12-19 |
| [0094](./0094-node-phase-five-native-runtime-foundation.md) | 阶段五 provider-neutral Node runtime 基础层、独立 session store、SSE、中断和 in-process MCP 边界 | 2026-12-19 |
| [0095](./0095-node-provider-compatibility-and-safe-business-boundaries.md) | provider-backed IvyeaAgent compatibility slice、显式 external opt-in 与 Listing/SellerSprite/ERP fail-closed 安全边界 | 2026-12-19 |
| [0096](./0096-node-phase-six-durable-runtime-recovery.md) | Node Phase 6 durable session/checkpoint、跨进程 recovery、事件日志与 messages-only rewind/branch 边界 | 2026-12-19 |
| [0097](./0097-node-phase-seven-knowledge-retrieval-memory-boundary.md) | Node Phase 7 knowledge/retrieval/memory 本地持久化、lexical baseline 与 FastAPI sidecar boundary | 2026-12-19 |
| [0098](./0098-node-phase-eight-mcp-registry-tool-loop-boundary.md) | Node Phase 8 MCP catalog/registry、fixture-only tool-loop、durable call/audit、权限/取消/幂等边界与 FastAPI sidecar ownership | 2026-12-19 |
| [0099](./0099-node-phase-nine-sellersprite-listing-readonly-boundary.md) | Node Phase 9 SellerSprite visible DOM/upload bridge、Listing read/query/evidence/preview、candidate-only mapping 与业务库 fail-closed 边界 | 2026-12-19 |
| [0100](./0100-node-phase-ten-amazon-lingxing-erp-readonly-boundary.md) | Node Phase 11 Amazon / LingXing / ERP 只读领域 facade、fixture-only transport、数据缺口与 sidecar/write 边界 | 2026-12-19 |
| [0101](./0101-node-phase-twelve-settings-effects-backup-restore-boundary.md) | Node Phase 12 settings side effects 与 backup/restore 兼容 facade、fixture-only 执行和 FastAPI sidecar 边界 | 2026-12-19 |
| [0102](./0102-node-phase-thirteen-provider-transport-model-configuration.md) | Node Phase 13 DeepSeek/OpenAI-compatible transport、model configuration、secret/retry/cancel 边界和 FastAPI sidecar ownership | 2026-12-19 |
| [0103](./0103-node-phase-fourteen-native-knowledge-parser-hybrid-retrieval-memory.md) | Node Phase 14 原生知识解析、办公文档 allowlist、deterministic hybrid retrieval、高级 memory 与 FastAPI delegation 边界 | 2026-12-19 |
| [0104](./0104-node-phase-fifteen-ivyea-agent-compatibility-core.md) | Node Phase 15 IvyeaAgent compatibility core：fixture skills、opaque files、service plan facade 与 auth/config delegation | 2026-12-19 |
| [0105](./0105-node-phase-sixteen-native-mcp-transport-and-business-tool-registry.md) | Node Phase 16 native MCP transport、discovery/call、可替换 registry 与只读业务 tool adapters | 2026-12-19 |
| [0106](./0106-node-phase-seventeen-durable-background-jobs-automation-progress.md) | Node Phase 17 durable background jobs、automation triggers、worker recovery 与 progress streaming 边界 | 2026-12-19 |
| [0107](./0107-node-phase-eighteen-terminal-process-streaming-boundary.md) | Node Phase 18 terminal/process lifecycle、fixture-only process management、SSE/WebSocket streaming 与 CLI delegation 边界 | 2026-12-19 |
| [0108](./0108-node-phase-nineteen-media-exports-desktop-boundary.md) | Node Phase 19 media/file security、native exports、durable artifacts 与 desktop/Windows plan-only 边界 | 2026-12-20 |
| [0109](./0109-node-phase-twenty-settings-effects-relay-autoconfig-boundary.md) | Node Phase 20 settings effects ledger v2、relay synchronization、fixture-only autoconfig/remap 与 Feishu/Amazon delegation 边界 | 2026-12-20 |
| [0110](./0110-node-phase-twenty-one-business-api-aliases-and-readonly-contracts.md) | Node Phase 21 business `/api` aliases、raw array/header metadata、MCP read tools 与 sidecar/write/SSE delegation 边界 | 2026-12-20 |
| [0111](./0111-node-phase-twenty-two-insight-fixture-job-lifecycle-boundary.md) | Node Phase 22 Insight fixture job lifecycle、durable SSE replay、bounded downloads 与真实报告 sidecar 边界 | 2026-12-20 |
| [0112](./0112-node-phase-twenty-three-market-playbook-home-fixture-boundary.md) | Node Phase 23 market/playbook/Home fixture lifecycle、data-only SSE、scope isolation 与真实 transport sidecar 边界 | 2026-12-20 |

| [0113](./0113-node-phase-twenty-four-result-archive-boundary.md) | Node Phase 24 bounded result archive/index/read/native export 与 sidecar boundary | 2026-12-20 |
| [0114](./0114-node-phase-twenty-five-file-processing-boundary.md) | Node Phase 25 bounded opaque-file processing、durable lifecycle 与 Office/PDF/media sidecar boundary | 2026-12-20 |
| [0115](./0115-node-phase-twenty-six-console-agent-file-lifecycle-boundary.md) | Node Phase 26 console/agent opaque-file lifecycle、scope/security/backup 与 parser sidecar boundary | 2026-12-20 |
| [0116](./0116-node-phase-twenty-seven-business-read-contract-boundary.md) | Node Phase 27 LingXing/Amazon fixture-only business reads、Feishu/SIF status-only 与业务写入 fail-closed 边界 | 2026-12-20 |
| [0117](./0117-node-phase-twenty-eight-runtime-lifecycle-compatibility.md) | Node Phase 28 IvyeaAgent v1 runtime lifecycle、durable SSE/tool-loop 与 fixture-only sidecar boundary | 2026-12-20 |
| [0118](./0118-node-phase-twenty-nine-media-export-background-metadata.md) | Node Phase 29 媒体、导出、后台生命周期共享兼容元数据与 desktop plan-only 边界 | 2026-12-20 |
| [0119](./0119-node-phase-thirty-local-service-diagnostics-boundary.md) | Node Phase 30 复用 mcp_audit 的 principal/session-scoped 本地 service diagnostics，sidecar 日志与进程控制继续 delegated | 2026-12-20 |
| [0120](./0120-node-phase-thirty-one-console-compatibility-boundary.md) | Node Phase 31 RuntimeStore console metadata、approval history、owner-scoped presets 与 Python console index sidecar boundary | 2026-12-20 |
| [0121](./0121-node-phase-thirty-two-search-config-boundary.md) | Node Phase 32 IvyeaAgent search configuration status/reset、sidecar delegation、redaction 与 no-persistence boundary | 2026-12-20 |
| [0122](./0122-node-phase-thirty-three-settings-diagnostics-boundary.md) | Node Phase 33 settings health/AI log 本地元数据、fixture-only、redaction 与 sidecar probe boundary | 2026-12-20 |
| [0123](./0123-node-phase-thirty-four-ivyea-agent-status-version-boundary.md) | Node Phase 34 IvyeaAgent status/version 本地元数据、URL/token redaction、升级 fail-closed 与 FastAPI fallthrough boundary | 2026-12-20 |
| [0124](./0124-node-phase-thirty-five-ivyea-agent-skills-alias-boundary.md) | Node Phase 35 IvyeaAgent skills list/search aliases 复用 builtin fixture 与现有 owner/session selection，live catalog/installation/execution 保留 FastAPI sidecar | 2026-12-20 |
| [0125](./0125-node-phase-thirty-six-ivyea-agent-model-provider-alias-boundary.md) | Node Phase 36 IvyeaAgent model provider list/detail aliases 只返回脱敏静态 metadata，refresh/probe/live provider 与独立桌面 runtime 保留 sidecar/adapter 边界 | 2026-12-20 |

| [0126](./0126-node-phase-thirty-seven-ivyea-agent-ops-tools-alias-boundary.md) | Node Phase 37 IvyeaAgent ops-tools authenticated metadata-only alias、module/query filtering、dynamic permission/execution FastAPI sidecar boundary | 2026-12-20 |
| [0127](./0127-node-phase-thirty-eight-console-workspaces-alias-boundary.md) | Node Phase 38 authenticated console workspaces alias、owner/tenant fixture scope、path redaction、writes/filesystem binding FastAPI sidecar boundary | 2026-12-20 |
| [0128](./0128-node-phase-thirty-nine-console-file-alias-boundary.md) | Node Phase 39 authenticated console session files/text/raw aliases、opaque owner/tenant/session scope、redaction/Range safety 与 parser/live-index FastAPI sidecar boundary | 2026-12-20 |
| [0129](./0129-node-phase-forty-console-session-list-alias-boundary.md) | Node Phase 40 authenticated console session list alias、owner/admin scope、FastAPI-compatible bounds、redaction 与 live-index sidecar boundary | 2026-12-20 |
| [0130](./0130-node-phase-forty-one-console-agent-brief-alias-boundary.md) | Node Phase 41 authenticated console agent brief alias、owner/session scope、Unicode session bound、redaction 与 live registry sidecar boundary | 2026-12-21 |

## 模板

```markdown
# ADR-00XX · 一句话说清决定了什么

- **日期**：
- **状态**：已采纳 / 已废弃 / 被 ADR-00YY 取代
- **依据**：提交、PR 或会话日期

## 背景
当时遇到了什么问题。写清楚约束，不写方案。

## 决策
决定做什么。一两句话。

## 理由
为什么是这个而不是别的。把否掉的选项也写出来。

## 后果
这个决定带来了什么，包括代价和后来踩的坑。
```
