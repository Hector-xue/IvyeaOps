# ADR-0101 · Node Phase 12 settings side effects 与 backup/restore 兼容边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 Phase 12，现有 PR #187 / `mullet`

## 背景

FastAPI 的 `PATCH /api/settings` 先保存 `hub_settings.json`，再 best-effort
调度 Hermes、IvyeaAgent、SIF 和 Feishu 的同步；异常被记录后仍可能返回一个看起来
成功的 settings response。受管 IvyeaAgent relay 也会写 MCP 配置和 token store。
这些副作用不能在 Node edge 中凭路由名称推测或直接重放，否则保存结果、外部状态和
审计结果会分裂，且会在没有生产凭据/网络的 Node 部署中产生不可逆写入。

FastAPI 另有 admin backup/restore contract：备份以 manifest 和 SHA-256 记录文件，
用 SQLite online snapshot 避免直接复制 WAL/SHM，并对 settings/master key 做安全处理。
restore 需要 dry-run/confirm 语义、校验、并发保护和失败回滚。Node 必须复用
`IVYEA_OPS_DATA_DIR`，但不能把 archive 放回源目录，也不能破坏现有前端期待的
`{settings, secret_keys}` response 或把 secret 放进事件、日志和 HTTP body。

## 决策

### Settings side effects

Node 接管**可验证的计划和状态兼容层**，不接管这些真实外部效果。所有变化集中在
`SettingsEffectService` 的 registry，精确 action 为：

- `hermes.sync_config`，依赖 `sorftime_key`、`sif_key`、`sellersprite_key`；
- `ivyea_agent.sync_model`，依赖 IvyeaAgent provider/model/key/base URL；
- `sif.schedule_sync`，依赖 `sif_key`；
- `feishu.sync_settings`，依赖 Feishu app/chat/domain/webhook keys；
- `data_sources.sync_relay`，依赖 custom source 配置及其 source keys。

每项包含 domain、dependencies、status、attempt、error code、boundary 和脱敏事件。
未知 action 在 plan 前以 `unknown_action`/422 fail closed。默认 `fixtureOnly=true` 且
没有 adapter 时，已知 action 仍落盘为 `sidecar_required`/501、boundary 为
`fastapi_sidecar`；Node 不启动 Hermes/IvyeAgent/SIF/Feishu、访问生产 MCP、发送网络
请求、写 relay/MCP 配置或读取凭据执行副作用。只有显式注入的 fixture/mock adapter
可以 apply，且只有提供 rollback handler 时才允许 rollback。

`PATCH /api/settings` 保留现有 settings/secret response shape，先保存 settings，再
建立并 apply effect plan；返回 `settings_saved`、version、side_effects 和 replayed。
保存失败时不得建立或执行副作用；effect failed 或 sidecar delegation 必须在兼容
HTTP 200 response 中明确标出，不能报告全链路成功。独立
`ivyea_settings_effects.sqlite3` ledger 保存 request hash、owner/idempotency key、
base/target version、action/event JSON 和 timestamps。secret-shaped settings 只参与
内部 digest，不进入 public view。O_EXCL lock 拒绝并发 mutation；相同 owner/key 只能
回放相同 request，不同 settings values 返回 `idempotency_conflict`；expected version
冲突返回明确的 conflict。protected plan/apply/status/rollback routes 要求管理员，
unsafe methods 通过 Origin guard。

Node data-source registry 仍可保存本地加密的 custom source，但其 managed relay
同步只记录 `data_sources.sync_relay`，默认返回 `sidecar_required`，不调用低层
`syncRelay()`。真实 Hermes、IvyeaAgent model/vision/Feishu config、SIF scheduling、
relay/MCP config、settings probes/actions、autoconfig/remap 和其它业务继续由
FastAPI sidecar 提供。

### Backup/restore

Node 提供 admin-only `/api/admin/backup`、`/api/admin/backups` 和
`/api/admin/restore` facade，并复用 `IVYEA_OPS_DATA_DIR`。默认 archive directory
是 data directory 的 sibling `<data-basename>-backups`，也可以由
`IVYEA_OPS_BACKUP_DIR` 指定；任何位于 source data directory 内的 backup directory
都 fail closed。create 先写 `.tmp` archive，再 atomic rename；backup/restore 共享
0600 O_EXCL lock。

archive 使用内置 ZIP reader/writer，不增加外部依赖。`manifest.json` format 1 记录
source、created_at、include_media、master_key_included、data/master-key permissions、
每个 entry 的 archive path、bytes、SHA-256、mode、sensitive、kind 和 SQLite
schema_version，以及 omitted/total_bytes。collector 覆盖 users、settings、connections、
runtime、knowledge、memory、MCP、business、settings-effect store 和其它受支持的
Node data files；跳过 SQLite `-wal`/`-shm`、logs、tmp、backups 与默认可再生 media。
SQLite 使用 `busy_timeout`、passive checkpoint 和 `VACUUM INTO` 生成一致的 main
snapshot，永不把 WAL/SHM 作为 restore entry。

`.master.key` 永远不以 plaintext entry 出现。`hub_settings.json` 通过现有
`encryptMapping` 保护 secret-shaped values；提供 passphrase 时，master key 才能以
PBKDF2-HMAC-SHA256 + AES-256-GCM sealed `secrets/master.key.enc` 入包。没有 passphrase
时 manifest 仅给出 non-secret warning；响应、日志和审计不得返回 key、passphrase、
Authorization 或 raw credentials。

restore 默认 dry-run。非 dry-run 必须同时 `dry_run=false` 和 `confirm=true`，并先
inspect ZIP/manifest、format/version、checksum、schema、path traversal、missing/extra
entries、sealed key/passphrase 和 target directory；失败不得覆盖 target。真实 restore
在 sibling staging 目录复制当前 target，再 overlay archive entries，先生成恢复前
snapshot，rename 当前 target 到旧目录、rename staging 为 target，最后执行 hash、JSON
和 SQLite integrity health checks。health check 失败时尽力删除新 target、恢复旧目录，
并保留恢复前 snapshot 记录。HTTP route 只接受 configured backup directory 内的 archive。

## 理由

- registry + explicit adapters 让 settings side-effect contract 可测试、可重试、可回滚，
  但不会把 provider identity、命令行进程或网络调用偷偷引入 Node。
- 独立 durable ledger 而不是把计划塞进 `hub_settings.json`，可以保存版本、幂等和审计
  状态，并让 generic backup 自动覆盖 effect history。
- `sidecar_required` 是真实能力边界，不把 FastAPI 的 best-effort 外部状态误报成 Node
  已成功；保留 FastAPI path 也避免破坏未迁移服务控制。
- external sibling backup directory、防路径穿越、WAL-safe snapshot 和 staging swap
  共同避免递归备份、半包覆盖、SQLite 热复制损坏和失败 restore 留下半套数据。
- 使用现有 `enc:v1:`/`.master.key` 策略而不是新建密钥格式，保持 Node、FastAPI 和现有
  settings persistence 的兼容性。

否决了在 Node 默认路径中直接调用 Hermes、IvyeaAgent、SIF、Feishu、`syncRelay()`、
Amazon/LingXing/SellerSprite 或生产 MCP；也否决了把 backup 放进 data 目录、直接复制
WAL/SHM、无 confirm 的覆盖式 restore，以及在响应中回传 secret。

## 后果

Node 现在可以在没有 sidecar、网络、生产凭据或进程启动的情况下，提供可审计的 settings
保存 + effect plan/apply/status/rollback metadata 和可恢复的 backup/restore facade。
前端继续消费原 settings/secret_keys 字段，管理员能看到 effect 是否 completed、failed
或 sidecar_required，而不是收到模糊的 best-effort 成功。

代价是实际 Hermes/IvyeAgent/SIF/Feishu/relay 同步仍必须由 FastAPI sidecar 执行，
fixture adapter 只用于受控测试，Node 不能宣称完整 settings 外部效果迁移。restore
会消耗临时 staging、pre-restore archive 和 sibling backup 磁盘空间；部署必须持久化
`IVYEA_OPS_DATA_DIR`、backup directory、`.master.key` 和 SQLite 文件，并在真实环境
单独验证磁盘权限、容量和 sidecar 健康。SellerSprite/Listing 安全边界不变：
SellerSprite 默认关闭且只读 visible DOM/CSV/JSON/XLSX import，不读取浏览器凭据或代理
API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP evidence 仍是 candidate-only preview，
不调用 LingXing `product/publish`。
