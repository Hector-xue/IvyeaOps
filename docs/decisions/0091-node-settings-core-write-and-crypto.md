# ADR-0091 · Node settings 核心写入、AES-GCM 与 FastAPI 副作用边界

- **状态**：进行中
- **日期**：2026-12-19
- **关联**：[事项 138](../reports/issue-138-skg-node-migration.md)、[PR #187](https://github.com/Hector-xue/IvyeaOps/pull/187)、[ADR-0089](./0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0090](./0090-node-phase-two-read-slice.md)

## 背景

阶段二的 Node 只读 settings 路径已经固定了默认键、环境回退、脱敏和数据源目录
契约，但仍把 `enc:v1:` 值当作不可读密文，且 `PATCH /api/settings` 完全依赖
FastAPI。前端的 `SecretInput` 和配置状态判断需要认证后的 settings 明文；同时，
Python `patch_settings()` 在保存文件后还会同步 Hermes、IvyeaAgent、SIF 和飞书，
不能因为迁移一个 HTTP 入口就把这些副作用伪装成已迁移。

本轮需要交付一个可独立验收的 settings/config 写入切片：核对 Python 的 AES-GCM
格式、主密钥权限、旧明文兼容、retired 槽和 `models_migrated` 迁移；复刻管理员
权限、Origin 防护、请求形状和原子文件写入；并保留所有未迁移的探针、OAuth、外部
同步和业务入口的明确 FastAPI boundary。

## 决策

### 1. 使用 Node 原生实现 Python 兼容的 AES-256-GCM

`node/config.mjs` 使用 Node `crypto` 的 `aes-256-gcm`，主密钥保存在数据目录的
`.master.key`，以 32 字节 URL-safe base64 表示，首次创建使用 `0600` 权限和独占
创建。每条密文使用 12 字节随机 nonce，落盘内容为 `nonce + ciphertext + 16-byte
GCM tag` 的 padded URL-safe base64，并带 `enc:v1:` 前缀。空字符串保持为空，已加密
值不重复加密，无前缀值按旧安装的明文原样读取。

缺失、损坏或不匹配的主密钥以及 GCM 校验失败均 fail closed 返回空字符串，只记录
错误类型，不记录设置名或凭据。这样旧数据不会被错误回显，恢复时也不会把新的密钥
悄悄生成后当成旧密文仍然可解。写入路径可以在密钥缺失时创建新密钥，但旧密文必须
通过备份恢复原来的 `.master.key` 才能解密。

### 2. 只接管 settings 文件核心持久化

精确的 `PATCH /api/settings` 在 Node 本地处理。请求必须是 `{settings: object}`，
未知键被忽略，已知 secret 字段写成 `enc:v1:`，retired 字段从原始文件保留但不
进入可编辑 defaults，文件先写到 `hub_settings.json.tmp` 再原子 rename。写入不放
进 users SQLite transaction；保存失败时目标文件保持原内容。返回继续使用
`{settings, secret_keys}`，认证后的 secret 可用于前端回显，`password_hash` 和
custom source credentials 仍按 Python contract 脱敏。

Node 启动时执行一次 `models_migrated` 迁移：把旧 `apimart` 槽迁移到 image，把
assistant/openai 旧配置迁移到 vision，必要时从旧 assistant/deepseek 配置补主脑；
迁移失败只 warning，不阻塞 HTTP server，下一次启动继续重试。设置里的
`models_migrated` 和 `lingxing_accounts` 仍不在 visible response 中。

### 3. 保持权限与 FastAPI 兼容边界

settings GET/PATCH、data-source GET/configured 均要求 admin：无会话返回 401，
active 普通用户返回 403 `需要管理员权限`；`GET /api/connections/sources` 只要求
登录。PATCH 复用全局 unsafe API 的 Origin/Referer 规则，未允许来源返回 403
`origin not allowed`。只有精确的 `PATCH /api/settings` 被本地 handler 捕获，
`/api/settings/*` 探针和动作不会被截断。

本轮不迁移 Python `patch_settings()` 的 Hermes、IvyeaAgent、SIF、飞书同步副作用，
也不迁移 settings probes/actions、管理员改密/审批、setup、备份恢复或其它业务 API。
第四阶段已由 Node 接管精确的 data-source save/delete/probe/test 与 OAuth
status/start/callback/logout；`autoconfig`、`remap` 和其它 data-source 动作仍是
FastAPI/后续阶段边界。阶段 4b 由 [ADR-0093](./0093-node-phase-four-b-relay-and-sidecar-boundaries.md)
补充了受 sidecar/relay URL 门控的 IvyeaAgent relay 配置同步，但完整 `/api/mcp`
handler 仍由 FastAPI 提供。配置了 `IVYEA_OPS_BACKEND_URL` 时未迁移请求继续代理
FastAPI；没有 sidecar 时返回明确的 503。Node 与 sidecar
必须共享持久化 `IVYEA_OPS_DATA_DIR`、`hub_settings.json`、`users.sqlite3`、会话输入
和 `.master.key`，备份不能漏掉主密钥。

## 代价与后续

Node PATCH 以及第四阶段 data-source save/delete 返回的文件状态可能已经改变，而
Python 的 Hermes/IvyeAgent model、SIF、飞书和其它 settings side effects 仍未执行；
阶段 4b 的 relay 配置同步只是受门控的本地 best-effort 文件/token side effect，完整
`/api/mcp` handler 及外部配置联动仍要求 FastAPI sidecar。部署必须继续让需要完整
配置联动的环境连接 FastAPI sidecar，不能把本地 200 解释为所有设置、relay handler
或数据源业务已经下推。后续迁移需要为每个副作用建立独立的能力契约、审计和重试
语义，再决定是否把它们接到 Node write path。备份/恢复、主动健康检查和其它供应商
适配器也保持各自阶段验收；OAuth token 的独立加密和状态边界已在 [ADR-0092](./0092-node-custom-data-source-write-probe-oauth-slice.md)
落档。

## 验收

- Python 生成的已知 AES-GCM vector 可由 Node 解密；随机 nonce、空串、旧明文、篡改
  和缺失 key 行为有 fixture 测试，主密钥权限为 `0600`。
- settings 保存过滤未知键、保留 retired 键、升级旧明文、原子替换；序列化或临时
  写入失败时旧文件不变。
- admin-only 路由保持 401/403 区别，connections catalog 保持 login-only，Origin
  防护和 invalid body 返回 422；未迁移 probe 继续到本地 sidecar fixture。
- `pnpm test`、lint、typecheck、前端 build、Python `compileall` 和可运行的隔离进程
  health/read/write/probe 检查完成；不调用真实 Amazon、店铺写 API、外部模型或 ERP。
