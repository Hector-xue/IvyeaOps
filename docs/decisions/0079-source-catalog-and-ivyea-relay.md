# 0079 数据源总清单（source_builtins + source_catalog）；IvyeaAgent 经 ivyea-ops 中转用自己接的数据源；数据源工具清单两段式

日期：2026-12-16

接着 [0062](./0062-layering-and-decoupling.md)（分层）、[0064](./0064-agent-capabilities-not-identities.md)（智能体可插拔）、
[0078](./0078-source-fix-agent-review-modes-skill-scroll.md)。

## 背景
维护者 2026-12-16：「能力市场的授权页面怎么没有显示 H10 的？MCP 页面也是没有把 H10 收纳。是不是漏统计了？
而且数据源授权这个卡片的左下角为什么一个直角冒出来了？能力市场这个板块你好好的检查一下吧。」

查下来是同一个根：**「有哪些数据源」在代码里散了五份**——授权页前端写死四家；`connections._MARKET_LABEL` 三家；
`agent_mcp.MANAGED_SERVERS` 三台；`cross_source.BUILTIN`、`shared_layer.datasources._LABELS` 各两家。
Helium 10、西柚是按「自定义数据源」（`custom_data_sources`）接进来的，这几份名单都不认识它们。还连带：

- 授权页判断「已接入」用的是 `secret_keys`（这一项是不是密钥类型），没填 Key 的 SIF 也显示已接入；
- **IvyeaAgent 根本调不到自定义源**：它的共享层算「内置」（`builtin_shared`），不挂 ops 的 MCP，只有自己 `~/.ivyea/mcp.json`
  里直连的 Sorftime / 卖家精灵 / SIF / 领星；外部智能体反倒经 `ivyea_datasource_call` 用得到；
- 实调 `ivyea_datasource_tools(custom:helium10)` 回了 **1MB**（214 个工具 × 完整 inputSchema）。

## 决定

**一、名单一处、汇总一处。**
- `services/source_builtins.py`（底层，不依赖业务模块）：内置几家的 `Builtin`（名字、用途、授权方式、密钥键 / 「填没填」的判断函数
  `configured_by="模块:函数"`、在 IvyeaAgent MCP 里的服务器名、能否经中转、检查结果在哪张连接卡、自动接成的自定义源 id）。
  `connections`、`agent_mcp`、`auto_wire_sources` 从这里取。放在汇总模块里会成环（架构守卫抓到过）。
- `services/source_catalog.py`：`catalog()` = 内置 + 自定义，给出填没填、上次检查（读连接状态缓存，不出网）、智能体怎么用得到
  （IvyeaAgent：`direct:<服务器名>` / `native` / `relay` / `none`；外部：`relay` / `none`）。SIF 自动接成的 `custom:sif-mcp` 并进 SIF 那一行。
- `GET /api/connections/sources`；过期了就在后台浅查一次（和 /connections 同一机制），前端隔几秒再拉。
- 连接中心「市场数据」把启用着的自定义源也探测（只 `tools/list`，不花点；账号登录授权没登录 / 过期直接说，不去撞 401）。
- 授权页、MCP 页只读这份清单。旧的 `cross_source.BUILTIN`、`shared_layer.datasources._LABELS` 是「能当交叉验证 / 中转的内置源」，
  语义更窄，这次没动。

**二、IvyeaAgent 经中转用自定义源（`hermes_config_sync.sync_agent_relay`）。** 有启用着的自定义源时，往 `~/.ivyea/mcp.json` 写一台
`ivyea-ops`（本机回环、`managedBy: ivyea-ops`、`trusted`、`readOnly`），令牌是单独签的**只读**令牌（`endpoint.token_for(..., scopes=("read",))`，
MCP 令牌页能看到「本机 IvyeaAgent 数据源中转 · 共享层」，可吊销，吊销后下次同步自动重签）。
- 没有自定义源：不挂；我们挂过的撤掉并吊销令牌。**没接自定义源的老用户什么都不变。**
- 用户自己配了同名 `ivyea-ops`（没有我们的标记）：不碰。
- 触发：开机重放、保存设置、增删自定义源、SIF 自动接入 / 撤销。
- 否掉的做法：把自定义源的密钥直接抄进 `mcp.json`——Helium 10 是会过期续期的登录令牌，抄过去过几小时就失效；而且密钥撒到另一个文件。

**三、`ivyea_datasource_tools` 两段式。** 默认每个工具只回名字、首行说明（160 字）、参数名（必填带 `*`），可 `query` 按词筛；
`tool=a,b` 才回完整 inputSchema。Helium 10 从 1MB 降到几十 KB。

**四、能力市场顺带查出来的界面问题。**
- 卡片里末尾是没包横滑容器的表格时，首列为横滑固定带了卡片底色（直角），从卡片圆角漏出一角：末行两头格子跟卡片圆角；
  `flush` 卡身体的圆角从写死 12px 改成 `var(--x-r-card)`（朱墨是 20px）。
- 能力市场的表格卡片统一 `TableCard`：卡片外观在外壳上，宽了只在卡片里横滑（手机上 MCP 页内容 784 宽 / 屏幕 380）。
- 手机上授权页每行叠成两行；技能「创建」步骤名不再一字一行。
- 朱墨会把表头转成等宽大写：英文产品名进表头就变「IVYEAAGENT」，表头用中文（内置智能体 / 外部智能体）。

## 后果
- 加一家内置数据源：改 `source_builtins.BUILTINS` 一行（加探测的话 `connections._check_market` 的 probes 加一项）。
- 坑：`connections.py` 里已有 `from app.services.agent_backends import registry`，再写 `import custom_source_registry as registry`
  会让「模块属性存在」守卫按文件级别名误报。
- 验证台：`/connections/sources`、`/ivyea-agent/mcp/servers` 有假数据；`e2e/capabilities-sources.mjs`（验证台是内存路由，`?tab=` 要点标签切）。
