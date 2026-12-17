# 0083 Bot 调度体检修复（跨工作单排队 / 重启接着验收 / 取消算数 / 触发器核对建者）；主脑服务商可切换带标志；右侧栏报告表格按列宽档排

日期：2026-12-16

接着 [0080](./0080-bot-control-center-and-artifact-preview.md)、[0081](./0081-bot-orca-parity-and-video-understanding.md)、
[0082](./0082-bot-workbench-redesign-and-personas.md)（Bot 中控台三轮）、[0064](./0064-agent-capabilities-not-identities.md)（按能力不按身份）、
[0066](./0066-theme-family-zhumo-and-quota-monitor.md)（额度面板的各家标志）。
体检与借鉴报告：`/root/IvyeaOps-Bot借鉴Orca与Antumi及体检-2026-12-16.md`（私人方案，不进仓库）。

## 背景
维护者要求：深度研究 Orca、Antumi 两个项目看 Bot 工作台还能借鉴什么；全面检查 Bot 工作台的逻辑、与 ops 的联动、完善程度、找 bug；
问能力市场「主脑与可选 provider」那 26 家的意义（「仅仅展示吗？也没有把对应的图标改为各家的 logo」）；
任务台右侧栏展开后表格显示效果不好。

先写了 12 条复现测试（`tests/test_bots_audit_1216.py`），修之前全红。

## 决定

### 一、调度（`services/bots/scheduler.py` / `execution.py` / `service.py`）
- **跨工作单排队**：`_tick` 原来在「有 ready 卡但所有能接的引擎都被别的工作单占着」时什么也不起，`_loop` 看到「没在跑、也没起新的」
  就把工作单停成 needs_you。现在 `_tick` 返回 `(起了几张, 在排队几张)`，排队时不停；排队的卡记在 `state.queued[(mid, cid)] = 谁`，
  动态里只写一次「排队：…」，`view()` 带 `queued` 给前端，卡上显示「排队 · 等 X 做完别的工作单」。
  一张卡收尾（`execution._release`）除了 poke 自己的工作单，还 `state.poke_all()` 叫醒所有在等的。
- **重启 / 暂停不丢验收**：`recover()` 只把 running 打回 ready；review 的卡结果还在，留着，`_tick` 发现「review 但没有任务在跑」
  就起 `execution.review_card` 只做验收。CancelledError 的 `back()` 也只回退 running（重启时才连 review 一起回）。
  「在不在干活」统一用 `service._working(m, c)`（running，或这张卡有任务在跑），替换了五处只认 status 的判断。
- **取消算数**：`plan()` 拆完回写时只在工作单还是 planning 时生效，否则写一条「拆完的时候工作单已经取消了」就停。
- **多家同做只剩一家**：验收人按 `race_winner or assignee` 回避，不再可能是它自己。
- **花费**：问你那几轮（ask 停下时）、拆细、执行完成三处统一走 `_add_cost`，计入工作单预算。
- **触发器核对建者**：`triggers.current_owner(t)` 每次触发现查用户表 —— 删了 / 停用 / 不再是管理员都拒绝，原因写进 `last_error`；
  内置 `admin` 直通。Webhook（`hooks.handle`）同样走它，转成 403。原来触发器里存的是建时的身份快照。
- **飞书 #编号**：`model.find_code` 尾号撞了时按（在跑的优先, 最近更新）挑，不再取第一个。

### 二、主脑服务商（`capabilities/BrainProviders.tsx` / `lib/brainDefault.ts` / `components/quota/ProviderMark.tsx`）
- **它们是什么**：IvyeaAgent `/v1/model/providers` 的能力矩阵 —— IvyeaAgent 换「大脑」时能选的模型来源，不是一个个智能体。
  全局智能体是 IvyeaAgent 时任务台 / 报告 / 自动化 / Bot 都用它；是 Claude Code、Codex 这类命令行时不起作用。原来这一块只读展示。
- **现在**：标题行写当前主脑；展开按 agent 给的 `group` 分组、组内能用的在前；状态由 `providerKeyReady` + `capabilities.oauth/local` 推
  （正在用 / 已配好 / 已登录 / 本地免密钥 / 没配）；管理员「设为主脑」两步确认，没配的「去填密钥 / 去登录」深链系统配置的
  IvyeaAgent 设置卡（`agentPanelId("ivyea-agent")`）。
- **一份写法**：「设为默认主脑」从任务台 `useComposerState` 抽到 `lib/brainDefault.setBrainDefault`，两处共用 ——
  换服务商时必须清掉 ops 存的 key 和地址（否则后端把 A 家的 key 推成 B 家的环境变量），这条不能只有一处记得。
- **当前主脑从哪来**：agent 的服务商清单不带 active，ops 的 `ivyea_agent_service.model_providers()` 从 `/health` 的 `model` 补上；
  前端切换后 12 秒内以刚选的为准（保存设置会立刻广播「智能体变了」，agent 往往还没重读完），过了还是旧的就照实提示。
- **标志**：LobeHub Icons（MIT，`@lobehub/icons-static-svg` 1.107.0）再拷 21 家，`ProviderMark` 一张表认 CLI id 和模型服务商 id
  （含别名：`anthropic-oauth`→claude、`openai-codex`→codex、`dashscope`→百炼、`glm-*`→智谱、`azure-foundry`→azure…），
  没有标志的退回首字。同一组件也用在系统配置的服务商选择和任务台模型选择器的分组标题。

### 三、右侧栏报告表格（`lib/reportFormat.columnSizes` + `styles/console-rail-report.css`）
- 表格每列按内容标宽窄档：最长格 ≤20 个半角宽（约 10 个汉字）`md-col-s`、>28 `md-col-l`。**只有右侧栏认这两个类**，
  报告页 / 对话正文排版不变。
- 右侧栏里：短列不折行、长列最小 11em、其余 8.5em，放不下横向滚，首列 sticky，右缘 local/scroll 双背景阴影；
  主题给正文的大标题（琉璃 21px 带 !important）在栏里收到 13px；「放大看 · 下载 Excel」改成表格右上角一行小字。
- 面板「加宽」：`min(620px, 46vw)`，存 localStorage（屏幕宽窄是这台电脑的事，不进账号设置）；≤1100px 不提供。

## 没做（列进报告的借鉴清单，等维护者挑）
Bot 级长期记忆与「家」会话、巡视（只读定期建议）、任务来源（GitHub issue 等）自动接单 + 回写、群聊讨论 / @ 委派链、
Bot 定时与 ops 自动化合并成一套调度、工作单 ↔ 任务台会话互转、Bot 结果进知识库 / 报告。

## 验证
- `tests/test_bots_audit_1216.py` 12 条（修前全红）；Bot 相关 + 分层 / 架构守卫 102 passed；ruff 通过。
- `npm run typecheck`、`check-agent-neutral` 通过；验证台 e2e：`bots.mjs`（新断言：默认折叠、标题行当前主脑、≥20 家带标志、
  只有一家「正在用」、配好的可设为主脑）、`automation-and-console-rail.mjs`（新断言：窄栏四列表格每行 ≤2 行、小节标题 ≤14px、
  加宽后整表放得下并记住；去掉新样式时断言失败 `rows:[3,4,4], h:21`）、`artifact-preview`、`capabilities-sources`、`agent-settings` 全过。
