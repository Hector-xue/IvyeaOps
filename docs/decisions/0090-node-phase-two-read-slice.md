# ADR-0090 · 第二阶段 settings/config、SQLite 边界与只读数据源切片

- **状态**：进行中
- **日期**：2026-12-19
- **依据**：阶段二基线提交 `10c3532`、PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187)、[事项 138](../reports/issue-138-skg-node-migration.md)
- **关联**：[ADR-0089](./0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0088](./0088-full-node-migration-blocker.md)

## 背景

阶段一已经把基础认证接到 Node，但 `hub_settings.py`、数据源目录和认证使用的
SQLite 连接仍各自依赖 Python 边界。阶段二需要形成一个可运行的业务切片，同时
避免启动真实供应商探测、调用 Amazon/ERP/模型、写入生产配置或把尚未实现的
AES-GCM 解密伪装成成功。

本阶段核对的 Python 契约是：`hub_settings._DEFAULTS` 的 127 个已知键和
`_ENV_MAP` 的 36 个回退映射；`users` 表的九列、WAL 和 10 秒 busy timeout；
`source_builtins.BUILTINS` 的五家内置源；`source_catalog` 的状态和 agent 路由
形状；`custom_source_registry` 的自定义源脱敏规则；`cross_source.configured`
的 surface/capability 过滤；以及 `agent_mcp` 只根据 `mcpServers` 名称识别
直连/中转/原生能力的规则。

## 决策

### 1. 先建立共享 SQLite 边界

新增 `node/sqlite.mjs`，集中提供 `resolveDataDir`、`openDatabase`、users schema、
`PRAGMA journal_mode=WAL`、`PRAGMA busy_timeout=10000` 和 `BEGIN IMMEDIATE` 事务。
阶段一 `AuthService` 改为复用 `openUsersDatabase`，后续 settings migration、备份和
权限迁移必须继续复用这一边界，不能在各模块中重新创建连接配置。

### 2. 在同源 Node 入口接管四个只读 GET 路径

`node/server.mjs` 的处理顺序为 health、阶段一认证、阶段二只读路径、通用
FastAPI proxy。当前由 Node 本地处理并要求登录的入口是：

- `GET /api/settings`
- `GET /api/connections/sources`
- `GET /api/data-sources`
- `GET /api/data-sources/configured`

`node/config.mjs` 复制并核对了 Python 的 127 个默认键和 36 个环境映射。settings
读取只合并已知键，并遵循 stored 非空值 → 环境变量 → 默认值的回退顺序；响应保持
`{settings, secret_keys}` 形状，排除 `models_migrated` 和 `lingxing_accounts`。

本轮增量已替代上述只读密文边界：Node 实现 `data/.master.key` 的 AES-256-GCM
解密与加密，保持 Python 的 `enc:v1:` 前缀、12 字节 nonce、16 字节 GCM tag、空串
和旧明文兼容语义。主密钥以 URL-safe base64 保存在数据目录，创建权限为 `0600`；
认证后的 settings 返回解密后的 secret（`password_hash` 仍永不回显），自定义源凭据
继续脱敏。密钥缺失、损坏或 GCM 校验失败时返回空串并只记录错误类型，不把凭据写入
日志。

`node/data-sources.mjs` 只读取 `hub_settings.json`、`connections_state.json` 和
可选 `IVYEA_HOME/mcp.json` 的 `mcpServers` 名称。它复制五家内置数据源、custom
source 脱敏、catalog 状态、agent 路由和 `market/playbook/home` surface 过滤；
`/api/connections/sources` 的 `checking` 固定为空数组，因为 Node 只读缓存，不
启动 Python 的 stale background refresh。它不读取或返回 MCP URL、Authorization、
env、command 或任何密钥，也不执行 MCP command、外部 HTTP 请求或供应商探测。

### 3. 保留明确的 FastAPI 兼容边界

只读切片之外的路径继续沿用现有 sidecar 或无 sidecar 503：

- `/api/settings/*` 的探测、写入动作、Feishu/Amazon/model catalog、self-check
  和 health；精确的 `PATCH /api/settings` 已由 Node 接管核心文件持久化，但 Python
  patch 的 Hermes/IvyeaAgent/SIF/Feishu 旁路副作用仍走 FastAPI；
- `GET /api/connections`、source-health 和连接检查；
- `POST /api/data-sources`、`DELETE /api/data-sources/{slug}`、`POST /api/data-sources/probe`、
  `POST /api/data-sources/test` 和 OAuth status/start/callback/logout 已在第四阶段由
  Node 接管；`autoconfig`、`remap` 和其它 data-source 动作仍走 FastAPI；
- 阶段一至阶段七其余所有业务、SSE、WebSocket、agent、媒体和桌面入口。

非 GET 请求不会被本地 read handler 变成 405，而是继续进入 FastAPI proxy；这样
sidecar 的写路径没有被静默删除，也不会在 Node 中产生半套配置写入。

## 验收与兼容边界

- 使用临时 data directory、临时 users SQLite、bcrypt fixture、脱敏 JSON、临时
  MCP 文件和本地 HTTP sidecar 验证；不访问真实 Amazon、ERP、模型、邮件、飞书或
  供应商。
- Node 测试验证 WAL/busy timeout/schema/transaction、settings response shape 和
  redaction、catalog cache/status/agent route、custom source headers/value_set、
  configured surface、未登录 401、非法 surface 400，以及 write/probe 继续转发
  sidecar。
- Node 与 FastAPI 并行运行时仍必须共享 `IVYEA_OPS_DATA_DIR`、session secret、
  admin hash、`users.sqlite3`、`hub_settings.json` 和 `.master.key`。Node 的核心
  PATCH 使用临时文件 + 原子 rename，不写入 users SQLite transaction；两个进程仍不
  能无协调地写不同数据目录或同时执行 settings side effects。
- OAuth token 现在由第四阶段 Node `mcp_oauth.json` 边界管理，status/start/callback/logout
  已本地处理；token/client secret 独立加密且 status 不回传凭据。metadata discovery
  只接受 HTTPS，pending state 只在进程内保存并单次消费。
- 这一 ADR 标记阶段二只读切片和第三阶段 settings 核心写入的历史边界；第四阶段的
  精确 data-source save/delete/probe/test/OAuth 动作见 [ADR-0092](./0092-node-custom-data-source-write-probe-oauth-slice.md)。
  `autoconfig`、`remap`、其它 data-source 动作和 Python settings side effects 仍未迁移；
  阶段 4b 由 [ADR-0093](./0093-node-phase-four-b-relay-and-sidecar-boundaries.md) 补充了
  受 sidecar/relay URL 门控的 IvyeaAgent relay 配置同步，但没有迁移完整 `/api/mcp`
  handler 或其它 Python 副作用，阶段整体仍在进行中。
