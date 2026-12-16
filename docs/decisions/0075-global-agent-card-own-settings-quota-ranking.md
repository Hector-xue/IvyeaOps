# 0075 全局智能体卡和各家自己的设置分开；额度浮标选谁、怎么排；Grok 进全局智能体；Antigravity 多账号；DeepSeek 余额和峰谷

日期：2026-12-15

接着 [0064](./0064-agent-capabilities-not-identities.md)、[0066](./0066-theme-family-zhumo-and-quota-monitor.md)、
[0073](./0073-cli-subscription-accounts-switch.md)、[0074](./0074-resume-after-usage-limit.md)。

## 背景
维护者 2026-12-15 点名的几件事：

1. 系统配置的「AI 模型」连接卡，卡头写的是**全局智能体**的状态（「已连接 Antigravity · Gemini 3.8 Flash (High)」），
   下面却是 **IvyeaAgent** 的厂商 / Key 表单、服务、订阅登录。任务台早就能直接用各家命令行，这一块只对 IvyeaAgent 有意义，
   新用户分不清哪句说的是谁。而且全局智能体换成 Claude 之后，卡头还挂着之前查到的 Antigravity（缓存没作废）。
2. 额度浮标显示的是**周额度已经用完**的 Antigravity，而有额度的 Claude 看不到；没登录、登录失效的混在能用的中间。
3. 想在额度里看 DeepSeek 的剩余金额和峰谷时段。
4. 额度监控里有 Grok，全局智能体里却选不了 Grok。
5. Antigravity 也要能存多个账号、一键切换。

## 决定

**一、全局智能体卡只管「选谁」，各家只属于自己的设置放在自己的卡里。**
- 连接卡改名「全局智能体」（id 还是 `ai`，深链不变）；展开是原来的智能体列表（选谁、实测、共享层、各家用哪个模型）。
- 探测结果多一个 `settings_panel`（适配器给，IvyeaAgent 是 `ivyea-agent`）；界面从 `settings/agents/registry` 按名字取面板，
  「智能体」一组里每家一张「xx 设置」卡，卡头写**在用 / 没在用**。不按「是哪一家」分叉。
- 全局选的那家还没配好（首启向导、新用户默认 IvyeaAgent 还没填模型）时，在全局智能体卡里就地展开它的设置；配好了只留一个入口。
- 连接卡的缓存记着「查的是哪一家」（`extra.agent`），和现在的全局智能体对不上就当没查过、后台重查（`connections._cache_current`）。
- 存储键一个没改（`ivyea_agent_*`），老配置原样显示在新位置；老深链 `agents` 落到全局智能体卡。

**二、浮标显示谁、列表怎么排（`format.pickChip / rankProviders`，纯函数）。**
- 浮标：全局智能体在用、而且还有额度的那家优先；否则是还有额度的几家里最紧的那家；都没额度了才显示用完的。
  额度接口给每家标 `in_use`（`quota.agent == 全局智能体`）。
- 列表：能用的在前（在用的打头）→ 读到了但用完的 → 没有订阅窗口 / 还没读 → 没登录、登录失效、读不到的收成一行一家沉底；
  没装的、没配的不列。组内保持后端顺序，刷新时不跳。

**三、按量计费的放进同一个额度面板：DeepSeek 余额 + 峰谷。**
- 这是唯一一家**不走本机命令行**的：它没有命令行，余额只能问官方公开接口 `GET /user/balance`，用的是用户在系统配置里给这家填的
  API Key（`quota/keys.py`：哪个模型槽选了 DeepSeek 就用哪个槽的 Key，失效的跳过）。细化 0066「额度只走各家命令行本地接口」：
  订阅类仍然只走命令行、不碰登录凭据；按量计费类只调厂商公开的余额接口，Key 是用户交给 ops 的、不落盘不进日志。
- 没人填过 DeepSeek 的 Key = `status: off`，界面不显示。
- 峰谷按官方定价页原文写成一张表（`tariff`：时区、工作日、高峰分钟区间），界面按表实时算「现在是高峰还是空闲、几点切换」，
  后端 `quota/tariff.period_at` 是同一算法（给测试和以后按时段调度用）。法定节假日全天也是空闲价，表里不排节假日，界面写明。

**四、Grok 进全局智能体。** `agent_backends/grok.py`：`grok --prompt-file … --output-format stream-json --no-memory`，
系统要求用 `--rules` 追加；看图让它用读文件工具读落地的图片；共享层 `grok mcp add --transport http … --header`；
无人值守 `--always-approve`，只读另加 `--sandbox enabled`。一轮里有好几条 assistant 文字（先说「我先读一下」），纯生成取最后一条。

**五、Antigravity 多账号（`cli_accounts/adapters/antigravity.py`）。**
- 登录文件 `$HOME/.gemini/antigravity-cli/antigravity-oauth-token`，认账号只看 `id_token_email`。
- 副本按 HOME 的样子放，命令行设 `HOME=<副本>` 就能登录（`agy login --no-browser`，贴回授权码）、读额度；同时把
  `DBUS_SESSION_BUS_ADDRESS` 置空，保证只走文件、不把新号写进系统钥匙串顶掉当前号。
- macOS / Windows（钥匙串 / 凭据管理器）、Linux 桌面上没有登录文件时：说做不了，不碰钥匙串。
- 额度用完的原文（「Individual quota reached … Resets in 9h28m3s」）认成 `kind=limit` 并解析出重置时间，撞上限自动换号续跑对它也生效。

## 理由
- 卡片说谁就只放谁的东西：卡头和下面的表单说的必须是同一个对象。否决了「把 AI 模型卡改个名、表单照旧」——问题不在名字。
- 浮标的用途是「我现在用的这家还能撑多久」，不是「所有号里最惨的那个」；用完的号在列表里照样标红。
- 设置面板注册表放在设置页目录下而不是 `lib/`：面板是页面组件，通用层不许引用页面（`test_frontend_layers`）。

## 后果
- 首启向导的「连接」一步第一张卡变成「全局智能体」；默认 IvyeaAgent 没配时，表单就在卡里，流程和以前一样短。
- 额度面板多一家 DeepSeek（只在填过 Key 时）；以后加别的按量计费厂商 = 一个适配器 + 余额接口，界面不用改。
- 实测（2026-12-15 本机）：Grok 1.0.112 纯文本、读图通过；DeepSeek 余额接口返回人民币余额；在临时 HOME 里拿到 Antigravity
  登录链接、用副本 HOME 读到额度，真实登录文件校验和前后一致。**Antigravity 真切换待加第二个号实测。**
