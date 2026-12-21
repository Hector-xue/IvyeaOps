# 事项 138 · IvyeaOps SKG AI Node 迁移交付报告

- **工作区**：`/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`
- **源目录**：`/Users/lijiashuo/projects/IvyeaOps`
- **源分支 / HEAD**：`main` / `dfe7db0cb946934bc67c99d6dd198d1cde3da888`
- **副本分支**：`kiki905436-gif/mullet`
- **报告日期**：2026-12-20
- **安全边界**：本次构建、测试和探针没有登录 Amazon、调用真实店铺写 API、写生产数据或调用外部模型/ERP 服务。

## 交付结论

副本现在可以按 SKG AI 的 `node-server-dockerfile-v1` 契约构建和启动。根目录 `Dockerfile` 运行 `node node/server.mjs`；服务监听 `HOST=0.0.0.0` 和平台注入的 `PORT`，`GET /api/health` 独立返回 `{ "status": "ok" }`，并托管现有 Vite SPA。

**全量 Node.js 迁移尚未完成，但阶段一、阶段二只读、第三阶段 settings 核心写入、第四阶段自定义数据源/relay、Phase 5 provider-backed runtime、Phase 6 durable runtime、Phase 7 knowledge/retrieval/memory、Phase 8 MCP registry/tool-loop、Phase 9 SellerSprite/Listing read-only compatibility slice、Phase 11 Amazon/LingXing/ERP fixture-only read-only facade、Phase 12 backup/effect facade、Phase 13 provider transport、Phase 14 native knowledge/parser/retrieval/memory slice、Phase 15 IvyeaAgent compatibility core 和 Phase 16 native MCP transport/registry/business read adapters 已经形成真实边界。** Node 现在本地处理基础认证五个入口：`POST /api/auth/login`、`POST /api/auth/register`、`POST /api/auth/logout`、`GET /api/auth/me` 和 `GET /api/auth/verify`；四个 settings/data-source 读取入口：`GET /api/settings`、`GET /api/connections/sources`、`GET /api/data-sources` 和 `GET /api/data-sources/configured`；管理员专用的 `PATCH /api/settings` 核心文件持久化；自定义数据源 `POST /api/data-sources`、`DELETE /api/data-sources/{slug}`、`POST /api/data-sources/probe`、`POST /api/data-sources/test` 和 OAuth status/start/callback/logout；以及 provider-neutral 的 `/v1/health`、`/v1/chat`、`/v1/chat/stream`、session list/read/checkpoint/task/cancel/inject/resume/rewind/branch、permission/question、durable event replay、MCP catalog/discovery/call facade 和受控 fixture tool-loop。Node 复用共享 SQLite boundary，复制 127 个 settings 默认键和 36 个环境映射，实现 Python 兼容的 `enc:v1:` AES-256-GCM、0600 主密钥、明文兼容、retired 槽保留、`models_migrated` 一次性迁移、嵌套凭据加密和临时文件原子替换；runtime 状态独立保存在 `ivyea_runtime.sqlite3`，不双写 Python `agent_sessions.sqlite3`。未迁移 API 仍由可选 `IVYEA_OPS_BACKEND_URL` sidecar 代理，缺少 provider 时 `/v1/chat*` 返回 503，缺少 sidecar 时未迁移 `/api/*` 返回带诊断信息的 503。当前 Node 单元/集成契约测试、runtime/knowledge/MCP/business child-process probes 固定这些边界，不能把阶段性 Node 入口解释为全量业务已 Node 化。

## 阶段 4b follow-up

本轮从 `8e98e85` 继续，在同一 `mullet` 工作区和 PR #187 中完成了可隔离的
relay synchronization slice，并保留无法安全等价迁移的 FastAPI boundary：

- 新增 `node/mcp-relay.mjs`，在存在 `IVYEA_OPS_SHARED_MCP_URL` 或可解析的
  `IVYEA_OPS_BACKEND_URL` 时同步 Node 自己管理的 `ivyea-ops` IvyeaAgent MCP
  `mcp.json` entry；Node 不实现 `/api/mcp` handler，不在 Node-only 部署生成死 relay。
- relay token 与 Python 兼容：`ivmcp_` 前缀、`read` scope、SQLite SHA-256 hash、
  `shared_layer_tokens.json` 的 `enc:v1:` 加密、`mcp.json` / token store / token DB /
  临时文件 0600 和原子 rename；响应与诊断均不暴露 token、Authorization、URL 或文件细节。
- **历史 Phase 4b 行为（已由 Phase 12 supersede）**：当时启用源保存/更新、删除和
  settings PATCH 会 best-effort 触发 relay sync；Phase 12 已把默认 HTTP 路径改为只记录
  `data_sources.sync_relay=sidecar_required`，不再直接写 relay config/token。没有 relay
  URL 时不创建 token/config；删除最后一个源只撤销自己的 managed entry/token；用户自有
  同名 `ivyea-ops` 不覆盖，损坏 JSON fail closed。真实 relay 仍由 FastAPI sidecar 提供。
- `POST /api/data-sources/autoconfig` 与 `/api/data-sources/remap` 继续由 FastAPI
  sidecar 提供：Node 保留请求体、Cookie、状态码和响应体兼容转发；无 sidecar 返回
  明确的 `503` / `runtime=node-edge`，不返回假自动配置结果。Hermes、IvyeaAgent
  model/builtin、SIF、Feishu 和其它 settings probes/actions 也继续由 FastAPI 提供，
  Node settings PATCH 只负责本地持久化和上述可隔离 relay 配置旁路。
- Node 测试从 33 扩展为 34 个，新增 relay URL 优先级/凭据拒绝和损坏 `mcp.json`
  fail-closed 覆盖；全部使用临时目录、本地 fixture、fake sidecar 或 mock，没有真实
  Amazon、店铺、供应商、模型、ERP 或生产 MCP command。

这项选择的详细安全和兼容理由见 [ADR-0093](../decisions/0093-node-phase-four-b-relay-and-sidecar-boundaries.md)。

## 阶段五 Node runtime 基础层

Phase 5 采用 ADR-0094 的方案一：先实现可验证的 provider-neutral 原生基础层，不声称完整 IvyeaAgent 替换。Node 新增 `node/runtime-provider.mjs`、`node/runtime-store.mjs`、`node/runtime-stream.mjs`、`node/runtime-mcp.mjs` 和 `node/runtime.mjs`，并在 `node/server.mjs` 中把 `/v1/*` 放到 `/api/*` proxy 和静态 fallback 之前；已有 `/api/ivyea-agent/*` 继续走 FastAPI sidecar。

- provider 使用 Chat Completions 兼容协议，支持 DeepSeek、OpenAI 和显式 OpenAI-compatible endpoint；URL 拒绝非 HTTP(S)、username/password、query、fragment；API key 只进入 Authorization header，health、响应、错误正文和 SSE 不回显 secret。provider 未配置、URL/model/key 无效时 health 明确 `unavailable`，chat/stream 返回 503。
- `ivyea_runtime.sqlite3` 是与 Python `agent_sessions.sqlite3` 分开的基础 contract，保存 sessions、messages、checkpoints、tasks、cancel flag 和 permission/question interrupts；不会双写 Python DB，也不会伪造完整 branch、rewind、summary 或重启恢复。
- 统一 SSE frame 带 `session_id`、`task_id`、递增 `seq`，支持同进程 replay 和 heartbeat。客户端断开只移除 subscriber，后台 task 继续；显式 `/v1/chat/cancel` 才 abort provider。Phase 5 baseline 中进程重启后的 `resume` 曾返回 `process_restart_not_recoverable`；Phase 6 已改为保留 durable task 并通过显式 recovery child resume，活动 lease、重复 resume、终态 task 和过期 checkpoint 都明确失败。
- MCP 只允许进程内显式 metadata + handler，默认不读 `mcp.json`、不启动 stdio、不执行生产 MCP/Amazon/领星/供应商/ERP 写操作。read/write scope 经过 principal gate；unknown tool=404、invalid scope/arguments=400、scope denied=403、handler failure=502。provider tool call 获批后仍返回 `tool_execution_not_migrated`。
- permission/question 以 owner、session、kind、pending/resolved/expired 和 response 持久化；unknown 为 404，过期、重复或类型冲突为 409。问题 waiter 恢复只在当前进程存在时返回 `resumed=true`，不把已持久化的 pending 状态误报成外部执行完成。

本阶段仍由 FastAPI 提供知识库、视觉 T1/T2/T3、Amazon、领星、报告、CLI/PTY、业务工具、真实生产 MCP、后台业务调度以及全部 `/api/ivyea-agent/*`；Node 的 `/v1/*` 只是可独立验证的基础 facade。

## Phase 5 provider-backed compatibility follow-up

本 follow-up 继续使用同一 `mullet` 工作区、`kiki905436-gif/mullet` 分支和 PR #187，没有创建新工作区、分支或 PR。它在 Phase 5 foundation 上补齐了可验收的 provider-backed compatibility slice：

- `node/runtime-provider.mjs` 支持 DeepSeek、OpenAI、OpenAI-compatible 和进程内 `fixture`/`mock` provider；真实外部 provider 必须显式开启 `IVYEA_AGENT_EXTERNAL_ENABLED` 或 stored setting，未开启时 health 返回 `external_disabled`、chat/stream 返回 503 且不调用 fetch。Chat Completions JSON/SSE 保持 Authorization-only secret boundary，streamed `delta.tool_calls` 按 index 聚合后交给 runtime interrupt。
- `node/runtime.mjs` 对齐 Python ChatBody 的主要字段和附件校验，支持新会话/已有会话续聊、turn 分页、session import、checkpoint、统一 `live_begin -> start -> token/interrupt -> final|error|cancelled -> live_end` 事件、真实 cancel、question/permission resume/timeout，以及 `persist=false` 的临时轮次清理。provider tool call 即使审批通过也返回 `tool_execution_not_migrated`，没有执行真实工具或伪造完成。
- `node/runtime-safety.mjs` 固定事项 140 安全边界：SellerSprite 默认关闭，显式开启只允许用户主动 visible DOM/upload，plugins/storage/Cookie/token/API proxy 永远关闭；Listing publish execution 和 ERP external writes 永远关闭，ERP 证据只能 `candidate_only_preview`；真实 Listing publish、SellerSprite API、Amazon/ERP/领星写入和复杂业务继续由 FastAPI sidecar 提供。
- 测试使用临时目录、fixture provider、mock fetch 和进程内 MCP handler，新增 external-disabled no-fetch 与 streamed tool-call delta aggregation 契约；没有调用真实模型、Amazon、领星、SellerSprite、ERP 或生产 MCP 写操作。

这仍不是完整 IvyeaAgent 替换：`/api/ivyea-agent/*`、知识库、视觉、Amazon/领星业务工具、报告、CLI/PTY、真实 MCP、后台业务调度、文件快照 rewind、完整 summary、外部 side-effect rollback 和未迁移业务能力继续保留 FastAPI sidecar boundary；Phase 6 已提供 messages-only branch 与跨进程 task recovery。

## Phase 6 durable runtime slice

Phase 6 keeps the Phase 5 provider boundary and makes the runtime state durable across Node processes. The separate `ivyea_runtime.sqlite3` uses schema version 2, WAL, `busy_timeout=10000`, `BEGIN IMMEDIATE`, and startup `PRAGMA integrity_check`; unsupported future schemas, integrity failures, and malformed JSON fail closed with a durable-store-unavailable response. Runtime events are appended before SSE publication, so session reads and cross-process live replay retain start/token/tool/interrupt/final/error/cancelled/live_end state without fabricating a final event after provider failure or process exit.

Tasks persist their request, turn, process, lease, attempt and recovery lineage. Heartbeats renew leases and observe durable cancellation; after an abnormal exit, an explicit resume creates one recovery child with `parent_task_id` after validating the checkpoint, while active leases, duplicate resumes, terminal tasks and expired checkpoints return explicit errors. The child-process fixture probe (`node/runtime-process-probe.mjs`) verifies abnormal exit, cross-process reads, duplicate resume rejection, expired checkpoint rejection and same-session recovery serialization.

`POST /v1/chat/rewind` and branch routes are messages-only and non-destructive: the original session/history remains intact, the new session records `parent_session_id` and `branch_anchor_seq`, and `restore.files=false` explicitly reports that file snapshots and Listing/ERP/Amazon/Lingxing side effects are not restored. Knowledge, vision T1/T2/T3, Amazon/Lingxing business tools, real MCP, PTY/CLI, media/exports and other `/api/ivyea-agent/*` capabilities remain FastAPI sidecar responsibilities; this durable slice is not a complete IvyeaAgent replacement.

## Phase 7 knowledge/retrieval/memory compatibility slice

本阶段沿用同一 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、
`kiki905436-gif/mullet` 和 PR #187，没有创建新工作区、分支或 PR。先复核了真实
`ivyea_agent_service.py` bridge、`ivyea_agent.py` router、Pydantic body models、
agent-neutral `ops_port` 与 `client/src/api/ivyeaKnowledge.ts` /
`ivyeaMemory.ts` 消费方，再实现最小但可验证的 Node 本地边界。

- 新增 `node/knowledge-store.mjs`，在 `IVYEA_OPS_DATA_DIR/ivyea_knowledge.sqlite3`
  保存 knowledge entries、版本、source URL/type、confidence、license、tags、
  review/published 字段、migration marker，以及 owner/session-scoped memory、
  history 和 core blocks。store 使用 schema version 1、WAL、`busy_timeout=10000`、
  `BEGIN IMMEDIATE`、`PRAGMA integrity_check`、严格 tags JSON 解析和 future schema
  guard；文件 `0600`，知识/记忆正文与数量有硬限制，知识路径防绝对路径、`.`、`..`、
  空段和 NUL。
- `LOCAL_RETRIEVAL_CAPABILITY` 明确 `node-sqlite-lexical`、
  `deterministic_lexical`、`semantic=false`、`embeddings=false`、
  `vector_index=false`、`explainable=true`。`/v1/retrieval/status`、
  `/v1/retrieval/embeddings`、`/v1/retrieval/search` 和 knowledge search 返回
  `source`、`provenance`、`score`、`capability`；不伪造 embedding/vector ranking。
- `node/runtime.mjs` 接入 knowledge files/file/cards/versions/update draft/apply，
  memory list/get/history/pending/stats/core/episodes/write/confirm/reject/irrelevant，
  并在 `/v1/chat` 仅当 `inject_retrieval=true` 时注入最多四条脱敏 lexical context。
  knowledge detail 保留原文；检索摘要和 provider context 脱敏 bearer/key/token/
  password/secret/cookie/session/JWT 等敏感值。memory 读取按 principal owner 和可选
  session 隔离；跨 owner/session 直接 403，写入与治理动作保持 admin-only。
- draft 不写库；apply 只有管理员显式 `confirm=true` 才写入并递增版本。完整文档解析、
  上传/目录导入、semantic/vector index、retrieval sync、knowledge governance/review/
  publication、memory reflection/prune/episodes 继续返回 `501 sidecar_required`，
  由 FastAPI 提供；视觉 T1/T2/T3、Amazon/领星业务工具、真实 MCP、Listing/SellerSprite/
  ERP 写操作、PTY/CLI、media/exports 和其它未迁移 API 也保持 sidecar boundary。
- `node/knowledge-process-probe.mjs` 验证两个子进程并发写入、重启读取、owner/session
  isolation、`0600` 权限、损坏 tags JSON 和未来 schema fail-closed；`server.test.mjs`
  现为 55/55，包含 route shape、脱敏、权限、版本、路径穿越、正文限制和 sidecar
  unsupported tests。fixture/mock 默认不出网，未调用真实模型、Amazon、领星、SellerSprite、
  ERP、生产 MCP 或外部知识库。

### Phase 7 变更文件

- `node/knowledge-store.mjs`：本地 SQLite store、lexical retrieval、redaction、limits、
  path/schema/integrity guard、knowledge versions、memory history/core。
- `node/runtime.mjs`：retrieval/knowledge/memory routes、owner/admin/session gates、
  sidecar responses 和 `inject_retrieval` chat context hook。
- `node/server.test.mjs`：本地 route、权限、脱敏、版本、坏数据、future schema、路径/正文
  limit 和事项 140 safety contract tests。
- `node/knowledge-process-probe.mjs`：隔离 child-process persistence/locking/isolation/
  corruption probe。
- `package.json`、`CHANGELOG.md`、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、本报告、
  `docs/decisions/0097-node-phase-seven-knowledge-retrieval-memory-boundary.md` 和
  `docs/decisions/README.md`：lint、运维契约、迁移记录、ADR index 和 sidecar boundary。

## 阶段一入口清单

### 已由 Node 替代

- `POST /api/auth/login`：管理员和 active 注册用户登录，写入兼容的 `ivyea_ops_session` Cookie。
- `POST /api/auth/register`：写入现有 `IVYEA_OPS_DATA_DIR/users.sqlite3`，新用户状态为 `pending`。
- `POST /api/auth/logout`：清理会话 Cookie。
- `GET /api/auth/me`：校验 itsdangerous 兼容签名，并重新读取 active 注册用户状态。
- `GET /api/auth/verify`：对有效会话返回 204。

### 仍由 FastAPI 提供

- `/api/auth/change-password` 和全部 `/api/auth/admin/*`（用户审批、状态、密码、删除、权限目录和权限设置）。
- `/api/setup/status`。
- `server/app/main.py` 注册的其余 REST、SSE 和 WebSocket：Amazon、广告、监控、技能、MCP、知识库、Listing、图片翻译、终端、agents、IvyeaAgent、深度分析、选品、领星、店铺、ASIN、收件箱、预览、媒体、邮件、自动化、Bot、BI、市场、打法、洞察、首页、assistant，以及裸 `/api` 下的 settings、data-sources、projects、git、connections、help 等。
- Python 启动器、迁移/备份脚本、cron 告警、systemd/nginx、桌面和 Windows ConPTY 入口。

Node 与 sidecar 并存时，五个本地认证入口、四个 settings/data-source GET 入口、管理员 settings PATCH、Phase 12 effect/backup routes 和第四阶段精确 data-source 路由优先于代理；两边必须共享稳定的 `IVYEA_OPS_SECRET`、`IVYEA_OPS_USER`、`IVYEA_OPS_PASSWORD_HASH`、`IVYEA_OPS_DATA_DIR/users.sqlite3`、`hub_settings.json`、`connections_state.json` 和 `.master.key`。Node OAuth token/client 记录独立保存在同一数据目录的 `mcp_oauth.json`，settings effect ledger 保存在 `ivyea_settings_effects.sqlite3`，备份 archive 位于 data 目录外的 sibling 或 `IVYEA_OPS_BACKUP_DIR`，都不与 `hub_settings.json` 混写。`users.sqlite3` 使用 WAL，数据目录必须是持久且支持 SQLite 锁的共享文件系统；SKG 元数据声明的 ephemeral storage 只适合 smoke deployment。

## 阶段二只读、第三阶段 settings 核心写入与第四阶段数据源切片

### 已由 Node 替代

- `GET /api/settings`：返回 `{settings, secret_keys}`，复用 Python 的 127 个 known defaults 和 36 个 env fallback；认证后的 secret 按 Python 契约解密，排除内部键，`password_hash` 永不回显，自定义数据源凭据继续脱敏。
- `GET /api/connections/sources`：从本地 settings、`connections_state.json` 和可选 `IVYEA_HOME/mcp.json` 读取五家内置源与自定义源 catalog，返回状态和 agent 路由；Node 不启动 stale refresh，因此 `checking=[]`；只要求登录。
- `GET /api/data-sources`、`GET /api/data-sources/configured`：返回脱敏 custom source、capabilities、surfaces、surface requirements 和 `custom:` 前缀；settings/data-source 管理 GET 要求 admin，非法 surface 返回 400。
- `PATCH /api/settings`：要求 admin 和允许的 Origin，验证 `{settings: object}`，过滤未知键，按 Python `enc:v1:` AES-GCM 加密 secret，保留 retired 旧槽，执行一次 `models_migrated` 迁移，并以临时文件 + 原子 rename 保存。

### 仍由 FastAPI 提供

settings 的探测/健康/Feishu/Amazon/model-catalog/self-check/action、Python patch 的真实 Hermes/IvyeAgent/SIF/Feishu 旁路副作用、relay/MCP 配置、`GET /api/connections` 本体和 source-health、数据源 `autoconfig`/`remap`、`/api/mcp` handler 以及其它未迁移 data-source 动作继续走 FastAPI；Phase 12 Node facade 只记录 sidecar delegation，默认不直接同步 relay。Node 的第四阶段 `probe`/`test` 是明确的 admin-only outbound MCP 兼容层，OAuth status/start/callback/logout 使用独立的 Node token boundary；Node 不启动 background refresh，其它 `/api/settings/*` 和非迁移请求不会被本地 handler 静默截断。

## 分阶段迁移清单

执行版本和每阶段验收标准已落在 [ADR-0089](../decisions/0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0090](../decisions/0090-node-phase-two-read-slice.md)、[ADR-0091](../decisions/0091-node-settings-core-write-and-crypto.md)、[ADR-0092](../decisions/0092-node-custom-data-source-write-probe-oauth-slice.md)、[ADR-0093](../decisions/0093-node-phase-four-b-relay-and-sidecar-boundaries.md)、[ADR-0094](../decisions/0094-node-phase-five-native-runtime-foundation.md)、[ADR-0095](../decisions/0095-node-provider-compatibility-and-safe-business-boundaries.md)、[ADR-0096](../decisions/0096-node-phase-six-durable-runtime-recovery.md)、[ADR-0099](../decisions/0099-node-phase-nine-sellersprite-listing-readonly-boundary.md)、[ADR-0100](../decisions/0100-node-phase-ten-amazon-lingxing-erp-readonly-boundary.md) 和 [ADR-0101](../decisions/0101-node-phase-twelve-settings-effects-backup-restore-boundary.md)：阶段 0 是 Node runtime/同源边界，阶段 1 是认证与 users SQLite，阶段 2 是 settings/SQLite boundary/只读数据源切片，第三阶段是 settings 核心写入与密钥兼容，第四阶段完成自定义数据源写入/删除、probe/test、OAuth 和 relay boundary，第五阶段完成 provider-neutral runtime、独立 session/checkpoint/task store、SSE、cancel、interrupt 和 in-process MCP 基础 contract，第六阶段完成 schema version 2 durable events、lease/recovery、session read/list、messages-only rewind/branch 和 cross-process live replay，第九阶段完成 SellerSprite visible DOM/upload 与 Listing read/query/evidence/preview/candidate-only 只读切片，第十一阶段完成 Amazon/LingXing/ERP fixture-only read facade，第十二阶段完成 versioned settings effect ledger 和 external backup/restore facade；真实写操作、复杂业务和其它未迁移领域仍由 FastAPI 提供。每阶段都要求 fixture 或双栈对照、消费方契约、状态/错误/权限验证和实际构建测试，未完成的入口继续保留 FastAPI。

## 全量 Node.js 复核：仍依赖 Python 的生产路径

本轮复核的结论是：阶段一认证、阶段二四个只读 GET 入口、第三阶段 settings 核心 PATCH、第四阶段自定义数据源 save/delete/probe/test/OAuth 精确入口、Phase 5-9 基础 facade、Phase 11 Amazon/LingXing/ERP read facade 和 Phase 12 settings effect/backup/restore facade 已经形成独立 Node 边界；Node 仍不提供完整 IvyeaAgent 语义或真实外部 side effects。Node-only 在没有 `IVYEA_OPS_BACKEND_URL` 且没有显式 fixture adapter 时可完成管理员登录、注册、退出、会话校验、settings 读取/保存、数据源目录读取、本地自定义源动作、明确的 sidecar effect status、外部 sibling backup/restore dry-run，以及在配置 DeepSeek/OpenAI-compatible provider 后运行独立的 `/v1` chat/session/stream 基础 contract；不会创建 relay token/config，也不执行生产 MCP。管理员用户管理、setup、真实 Hermes/IvyeaAgent/SIF/Feishu/relay 同步、settings probes/actions、`autoconfig`/`remap`、`/api/mcp` handler、connections refresh、知识库、视觉、报告、店铺、Amazon/领星、业务工具、CLI/PTY、终端和文件 API 仍依赖 Python/FastAPI。配置 sidecar 后，除本地 Node slices 和 `/v1` 基础 facade 外的请求实际进入 FastAPI。当前不能确认“业务运行路径不再依赖 Python”，全量迁移仍需按 ADR-0089/0090/0091/0092/0093/0094/0100/0101 的阶段和验收标准推进。

### 入口、启动和部署文件

| 生产路径 | 仍依赖的 Python/FastAPI 能力 | 当前状态 |
|---|---|---|
| `server/app/main.py` + `server/app/routers/**` + `server/app/agents/**` | FastAPI/Starlette 应用、生命周期初始化、认证/权限、REST、SSE、WebSocket；脚本化扫描得到 69 个生产路由文件、723 个生产路由装饰器 | 未迁移；Node 只代理 `/api/*` |
| `server/ivyeaops_server.py` | Python PyInstaller launcher、`uvicorn.run`、内置 IvyeaAgent 的 `agent-serve` / `ivyea` 分支、Windows/macOS 桌面启动逻辑 | 未迁移；桌面发行路径仍是 Python |
| `scripts/start.sh`、`scripts/dev.sh`、`scripts/start-hidden.ps1`、`启动 IvyeaOps*.bat` | `server/.venv`、`python -m app.main`、`python -m uvicorn app.main:app` | 未迁移；本地/Windows 启动仍要求 Python |
| `deploy/systemd/ivyea-ops.service.template` | `ExecStart=${PYTHON_BIN} -m uvicorn app.main:app`、`PYTHONPATH` | 未迁移；systemd 仍启动 Python |
| `Dockerfile.fastapi` + `deploy/docker/entrypoint.sh` + `docker-compose.yml` | `python:3.12`、pip、FastAPI、nginx；entrypoint 生成 bcrypt/secret 后启动 uvicorn | 保留为完整单容器部署，仍是 Python |
| `scripts/install.sh`、`scripts/install.ps1`、`scripts/install-components.ps1`、`setup.sh`、`setup.ps1` | Python 3.9+、venv、pip、IvyeaAgent 安装，以及 `server/.venv` 配置 | 未迁移；安装器仍会安装 Python 运行时 |
| `deploy/cron.d/ivyea-ops-cpu-alert.template` → `scripts/cpu_alert.py` | cron 直接执行 Python 监控脚本 | 未迁移；运维告警仍是 Python |
| `scripts/migrate.py`、`scripts/ci_migrate_export.py`、`scripts/ci_migrate_verify.py` | Python `sqlite3`、AES/主密钥、WAL 安全备份与恢复 | 未迁移；数据迁移工具仍是 Python，不能由 Node edge 替代 |
| 根 `Dockerfile` + `node/server.mjs` + `node/auth.mjs` + `node/sqlite.mjs` + `node/config.mjs` + `node/data-sources.mjs` + `node/settings.mjs` + `node/custom-source-registry.mjs` + `node/custom-source-mcp.mjs` + `node/data-source-routes.mjs` + `node/mcp-oauth.mjs` + `node/runtime*.mjs` | Node 22.5+ `node:sqlite`、HTTP/TLS/网络/文件模块、锁定的 `bcryptjs` | 已迁移为 SKG runtime，并包含阶段一五个认证入口、阶段二四个只读入口、第三阶段 settings 核心 PATCH、第四阶段 custom-source save/delete/probe/test/OAuth/relay 和 Phase 5 `/v1` provider/session/SSE/MCP/interrupt foundation；其余业务 API 仍依赖上述 FastAPI 路径 |

### 仍由 FastAPI 提供的业务路径

`server/app/main.py` 注册的业务前缀仍由 Python 提供，除了阶段一五个认证入口、阶段二四个只读 GET 入口、第三阶段精确 `PATCH /api/settings` 和第四阶段精确的 custom-source save/delete/probe/test/OAuth 入口：`/api/auth` 的 change-password/admin 路径、`/api/amazon`、`/api/ad-audit`、`/api/monitor`、`/api/skill`、`/api/skill-market`、`/api/mcp`、`/api/mcp-admin`、`/api/notify`、`/api/brain`、`/api/listing`、`/api/image-translate`、`/api/terminal`、`/api/agents`（含 `/auth`、`/user`、`/projects`、`/providers`、`/git`、`/taskmaster`、`/settings`、`/commands`、`/mcp-utils`、`/plugins` 和文件操作）、`/api/ivyea-agent`、`/api/ivyea-agent-bridge`、`/api/deep-analysis`、`/api/selection`、`/api/skill-tools`、`/api/lingxing`、`/api/cockpit`、`/api/store`、`/api/asin`、`/api/inbox`、`/api/preview`、`/api/media`、`/api/mail`、`/api/automation`、`/api/bots`、`/api/bot-hooks`、`/api/bi`、`/api/market`、`/api/playbook`、`/api/insight`、`/api/home`、`/api/assistant`，以及裸 `/api` 下的 settings 非核心动作、data-sources 的 `autoconfig`/`remap`/其它动作、projects、git、setup、autofix、connections、help 等路由。

这些路由不是空壳接口：它们分别调用 SQLite、文件/上传、后台任务、PTY、CLI agent、IvyeaAgent、Amazon/ERP/数据源/邮件/飞书/MCP 外部服务，并在报告、媒体、XLSX/PPTX/PSD/PDF、审计和备份路径中使用 Python 库。Node 阶段一迁移了认证语义，阶段二迁移了 settings 和数据源目录的本地只读语义，第三阶段迁移了 settings 核心文件写入，第四阶段迁移了自定义源的精确 save/delete/probe/test/OAuth 边界；其余请求的 HTTP/SSE/WS 转发保留浏览器契约，但没有迁移这些业务语义。

### Python、系统和非 Node 依赖清单

- `server/requirements.txt`：`fastapi`、`uvicorn[standard]`、`httpx`、`python-dotenv`、`itsdangerous`、`bcrypt`、`pydantic`、`psutil`、`feedparser`、`markdown`、`openpyxl`、`python-pptx`、`imageio-ffmpeg`、`pypdf`、`psd-tools`、`Pillow`、`python-multipart`、`pyte`、`cryptography`，以及条件依赖 `pywinpty`、`eval_type_backport`、`tomli`。
- 容器/部署：`python:3.12-slim`、pip、nginx、curl、procps、git；完整服务还需要 ffmpeg、PTY/ConPTY、本机浏览器或 CLI agent，以及 GitHub/GitLab、Feishu/Lark、邮件和各家模型/ERP 凭据。
- 生产代码扫描结果：629 个 Python 文件；76 个生产模块导入 FastAPI，32 个生产模块直接导入 `sqlite3`，31 个生产模块直接导入 `httpx`，25 个生产模块使用 `subprocess`，3 个生产模块使用 `pty`。这些计数排除了 `server/app/tests` 和 `server/app/evals`，用于判断实际运行时边界。

### 不可安全等价迁移的内容、影响和所需决策

1. **认证、权限和数据模型**：登录会话、CSRF、管理员/模块授权、SQLite schema/migrations、WAL 备份、主密钥和 bcrypt 口令共同组成现有契约。只把路由改写成 Node 会产生双写、会话不兼容或数据丢失风险；需要先批准 schema/会话兼容方案和迁移窗口。
2. **数据源和报告业务**：Amazon、领星、Sorftime、SellerSprite、Helium 10、SIF、邮件、飞书/MCP 以及报告/选品/广告/Listing 解析分布在大量 Python service 中。它们有真实返回形状、计费、限流、单位和写入副作用；需要逐服务的 Node 适配器、固定 fixture、结果对比和外部凭据测试，不能凭接口名称机械重写。
3. **智能体、PTY、流式任务和后台调度**：CLI agent 驱动、shell/ConPTY、WebSocket 会话、SSE、审批/插话、额度恢复、定时任务和重启恢复依赖 Python `asyncio`、`subprocess`、`pty` 与 IvyeaAgent。Node 的 child process/PTY/stream 实现需要独立的并发、取消、权限和会话兼容设计，不能由当前静态 edge 代替。
4. **媒体、文档和导出**：Pillow、psd-tools、imageio-ffmpeg、openpyxl、python-pptx、pypdf、multipart 上传和报告文件都需要行为等价的 Node 库或系统工具；替换会改变图片、PSD、视频、XLSX/PPTX/PDF 和中文文件的输出，必须逐格式验收。
5. **桌面/Windows 发行路径**：PyInstaller、Windows GUI/ConPTY、桌面快捷方式、内置 `ivyea` CLI 和安装器需要另定 Node 打包方案；SKG 的 Node server 契约不能自动替代这些本地产品能力。

因此本次不进行“只迁一部分路由”的伪全量改写，也不把 FastAPI 作为隐藏运行时塞回 Node 镜像。负责人已经选择坚持全量 Node.js，ADR-0089 将迁移拆成可执行阶段；混合部署只作为每阶段的兼容和回滚路径，不是最终业务方案。每个阶段都要冻结消费方契约，完成双栈 fixture 对比、SQLite/schema 迁移、权限/流式/WS 验收和完整回归；在所有阶段完成前，不能宣称 SKG 业务运行路径已经脱离 Python。

## 源项目审计证据

- 源目录是 Git 主工作树，分支 `main`，工作树状态为 `## main...origin/main`，无未提交改动。
- 副本初始 HEAD 与源相同；初始比对的 1791 个 tracked 文件 `missing=0`、`different=0`。
- 源项目的 `data/` 是 gitignored 的运行时数据目录，本次没有复制其中的数据库、密钥、缓存或上传文件；副本保持可审计的代码副本，避免把本机业务数据带入交付。
- 迁移前盘点：`server/` 有 629 个 Python 文件，`client/src/` 有 772 个文件；本轮脚本化复核排除测试/评估代码后得到 69 个生产路由文件、723 个 REST/WebSocket 路由装饰器、32 个生产 Python 文件直接引用 `sqlite3`（全 `server/` 含测试/评估为 42 个）。
- 迁移后再次核对源目录，源目录仍为干净的 `main`，HEAD 仍为 `dfe7db0cb946934bc67c99d6dd198d1cde3da888`。

## 运行时入口和边界

| 入口 | 用途 | 迁移后的处理 |
|---|---|---|
| `node/server.mjs` + `node/auth.mjs` + `node/sqlite.mjs` + `node/config.mjs` + `node/data-sources.mjs` + `node/settings.mjs` + `node/custom-source-registry.mjs` + `node/custom-source-mcp.mjs` + `node/data-source-routes.mjs` + `node/mcp-oauth.mjs` | SKG Node runtime | 新增；静态 SPA、健康探针、五个阶段一认证入口、四个 settings/data-source 读取入口、管理员 settings 核心 PATCH、自定义数据源 save/delete/probe/test/OAuth、AES-GCM/迁移、共享 SQLite boundary、REST/SSE/WS sidecar 代理 |
| `server/app/main.py` | 完整 FastAPI 应用 | 保留；注册全部 `/api/*` 路由、初始化 SQLite/后台任务并托管 `client/dist` |
| `server/ivyeaops_server.py` | PyInstaller / 桌面 launcher | 保留；支持 `agent-serve`、桌面运行和端口探测 |
| `scripts/start.sh` | Linux/macOS 完整服务 | 保留；要求 `server/.venv/bin/python` 并启动 FastAPI |
| `scripts/dev.sh` | 本地前后端开发 | 保留；FastAPI reload + Vite dev server |
| `scripts/build.sh` | 原有前端构建 | 保留；构建 `client/dist` |
| `deploy/systemd/ivyea-ops.service.template` | systemd 完整服务 | 保留；仍启动 uvicorn |
| `deploy/docker/entrypoint.sh` | 原 Docker 完整服务 | 保留；仍启动 uvicorn + nginx |
| `Dockerfile` | SKG 部署 | 改为 Node 22 runtime，构建前端并启动 `node node/server.mjs` |
| `Dockerfile.fastapi` | 原单容器完整部署 | 新增，为迁移前 `Dockerfile` 的逐字副本 |
| `docker-compose.yml` | 原 Compose 完整部署 | 显式使用 `Dockerfile.fastapi`，保留 `/app/data` volume |

前端继续只从 `client/` 的 React/Vite 工程构建，生产产物是 `client/dist`。原 FastAPI 入口按现有架构把真实文件和 SPA fallback 提供给浏览器；SKG Node 入口提供同一份产物，本地精确处理已迁移的认证/settings/data-source 路由，并把其余浏览器 `/api/*` 请求转给 sidecar。

## Python、系统和非 Node 依赖

完整业务的 `server/requirements.txt` 仍包含 FastAPI 0.128.8、uvicorn 0.39.0、httpx、python-dotenv、itsdangerous、bcrypt、pydantic、psutil、feedparser、markdown、openpyxl、python-pptx、imageio-ffmpeg、pypdf、psd-tools、Pillow、python-multipart、pyte、cryptography，以及 Windows-only 的 pywinpty；Python 3.9 兼容路径还使用 eval_type_backport 和 tomli。

完整运行还依赖 IvyeaAgent、SQLite、文件系统、PTY / shell、浏览器或 CLI agent、ffmpeg（视频处理）和传统部署中的 nginx、curl、git。Node 阶段一至第四阶段自定义数据源切片使用 Node 22.5+ 的 `node:sqlite`、原生 crypto/fetch 与锁定的 `bcryptjs`；未迁移的业务依赖仍未复制或迁移到 Node runtime。

## 数据库、文件存储和外部服务

- 默认 `IVYEA_OPS_DATA_DIR` 是仓库根目录下的 `data/`，可由环境变量覆盖。SQLite 数据包括设置、领星、知识库、报告、任务、审计、token archive、终端会话和 agent 会话等。
- 文件存储包括技能目录、知识库上传、报告和导出物、媒体/图片、视频处理产物、会话附件、日志、备份、CLI agent 会话和运行缓存。
- 完整业务会连接 Amazon Ads / Seller Central、领星 OpenAPI、Sorftime、SellerSprite、Helium 10、SIF、IvyeaAgent，以及 OpenAI、Anthropic/Claude、DeepSeek、Groq、Kimi、SiliconFlow、Together、Z.ai、DashScope、BigModel、OpenRouter 等模型或中转服务。
- 代码还包含 GitHub/GitLab、Feishu/Lark、Apify/Google、邮件服务和本机浏览器/CLI agent 的集成。
- SKG Node 的存储模式按 `skg.deploy.json` 声明为 `ephemeral`；阶段一 Node auth 会写 `IVYEA_OPS_DATA_DIR/users.sqlite3`，阶段二/三读取和写入 `hub_settings.json`、`connections_state.json` 与可选 MCP 配置，第四阶段还会写独立的 `mcp_oauth.json`，Phase 4b 低层 relay store 仍可由兼容测试覆盖但 Phase 12 默认 HTTP 路径不创建它，Phase 5/6 写入独立的 `ivyea_runtime.sqlite3`，Phase 7 写入 `ivyea_knowledge.sqlite3`，Phase 9/11 写入 `ivyea_business.sqlite3`，Phase 12 写入 `ivyea_settings_effects.sqlite3`，backup archive 放在 data 目录外 sibling 或 `IVYEA_OPS_BACKUP_DIR`，所以真实部署必须提供持久化目录和额外备份空间。runtime/knowledge/business/settings-effect DB 与 Python `agent_sessions.sqlite3` 分开，不双写、不自动迁移；异常退出后非终态 task 保留 durable 记录并清理 lease，必须通过显式 resume 创建 recovery child，不能把进程重启伪造为完成。其余完整业务仍要求 FastAPI sidecar 有同一份持久化 `IVYEA_OPS_DATA_DIR`、原 Python 依赖、IvyeaAgent、CLI 工具和凭据，并应放在私有网络中。

## 变更文件

- `package.json`：声明 Node `>=22.5.0`、根 Node 项目脚本和 `pnpm@10.12.3`，新增锁定的 `bcryptjs@3.0.3` runtime 依赖，并把 `knowledge-store` 与 knowledge process probe 纳入 lint。
- `pnpm-lock.yaml`：锁定 `bcryptjs@3.0.3`；前端继续由现有公共 registry 的 `client/package-lock.json` 锁定。
- `node/auth.mjs`：阶段一认证服务；兼容 users SQLite、bcrypt、itsdangerous 会话、CSRF、限流和注册用户状态，并复用共享 SQLite boundary。
- `node/sqlite.mjs`：集中 users schema、WAL、busy timeout、数据目录和事务边界。
- `node/config.mjs`：复制并核对 127 个默认 settings 键和 36 个环境映射，提供 AES-256-GCM、0600 主密钥、明文兼容、原子保存、retired preservation 和一次性 settings migration。
- `node/data-sources.mjs`：提供四个 settings/data-source GET 路径所需的 settings、source catalog、custom source 和 MCP 名称读取，不出网、不执行命令，并执行对应 admin/login 权限检查。
- `node/settings.mjs`：接管精确 `PATCH /api/settings` 的核心文件持久化、请求校验、Origin/admin gate、兼容响应和 Phase 12 effect plan/apply/status/rollback routes；真实外部 settings actions/probes 继续走 sidecar。
- `node/custom-source-registry.mjs`：复刻 Python custom source registry 的 slug/id 规范化、capability/surface 推导、空凭据留存、嵌套 `enc:v1:` 加密、脱敏、排序和原子保存/删除。
- `node/custom-source-mcp.mjs`：提供原生 fetch 的 MCP JSON/SSE/session/auth、`tools/list`/`tools/call`、错误识别和 provider-neutral test preview 兼容层。
- `node/mcp-oauth.mjs`：提供独立 `mcp_oauth.json` 的加密 token/client boundary、HTTPS discovery、动态注册、PKCE、pending state、status/refresh/logout。
- `node/data-source-routes.mjs`：接管第四阶段精确路由，统一 Origin/admin gate、业务错误响应和 OAuth callback HTML/postMessage 安全编码；custom-source save/delete 记录 Phase 12 relay effect，默认 sidecar_required。
- `node/server.mjs`：Node edge 在通用 sidecar proxy 前优先处理阶段一认证、四个读取入口、settings/effects routes、admin backup routes、第四阶段 data-source routes、Phase 5/6/7/8/9/11 `/v1/*` runtime、durable stores、business read-only facade 和 startup migration，保留 health、静态文件安全路径检查、SPA fallback、API 503、HTTP proxy 和 WebSocket tunnel；`node/runtime-safety.mjs` 固定事项 140 safety contract。
- `node/mcp-relay.mjs`：保留阶段 4b 低层 relay 配置同步、read token/hash/encryption/ownership/0600/fail-closed boundary 供直接兼容测试；Phase 12 默认 settings/data-source HTTP 路径不调用它，不实现本地 `/api/mcp` handler。
- `node/knowledge-store.mjs`：独立 `ivyea_knowledge.sqlite3` schema version 1、知识条目/版本/来源、memory/history/core、deterministic lexical ranking、敏感数据脱敏、limits、path/schema/integrity fail-closed boundary。
- `node/runtime-provider.mjs`：DeepSeek/OpenAI/OpenAI-compatible/fixture Chat Completions provider config、显式 external opt-in、JSON/SSE parsing、tool-call delta aggregation、URL validation、error/status mapping 和 secret boundary。
- `node/runtime-store.mjs`：独立 `ivyea_runtime.sqlite3` schema version 2、strict integrity/JSON validation、sessions/messages/checkpoints/tasks/interrupts/events、SQLite transaction/lease/recovery/branch contract，不双写 Python agent DB。
- `node/runtime-stream.mjs`：统一 SSE event/data 编码、seq、heartbeat、同进程 replay 和断开 subscriber 清理。
- `node/runtime-mcp-store.mjs`：独立 `ivyea_mcp.sqlite3` schema version 1、catalog/call/audit 持久化、幂等 replay/retry 状态、integrity/JSON/future-schema fail-closed boundary。
- `node/runtime-mcp.mjs`：显式 in-process metadata/handler registry、严格 JSON Schema 子集、read/write scope、Origin/auth、payload/result、timeout/cancel、approval、幂等和 sidecar ownership gate。
- `node/runtime.mjs`：`/v1/health`、chat/stream、session list/read/live、checkpoints、cancel/inject/resume/rewind/branch、permission/question、durable event replay、MCP routes，以及 retrieval/knowledge/memory facade、脱敏 `inject_retrieval` context hook 和最多八轮 fixture tool-loop；未迁移的 semantic/vector/parser/governance、真实 MCP 与业务能力明确失败。
- `node/runtime-process-probe.mjs`：隔离 seed/recover/parent child-process probe，验证异常退出后的跨进程 recovery、duplicate/expired/concurrent resume 和 completed lineage。
- `node/knowledge-process-probe.mjs`：隔离 knowledge/memory child-process probe，验证并发写入、跨进程读取、owner/session 隔离、0600 权限、损坏 JSON 和 future schema fail-closed。
- `node/mcp-process-probe.mjs`：隔离 MCP child-process probe，验证 persistent catalog、幂等结果回放和 future schema fail-closed。
- `node/business-store.mjs`：独立 `ivyea_business.sqlite3` 的 SellerSprite pairing/import、Listing query 和 Phase 11 domain audit 持久化、脱敏、owner/session 隔离和 fail-closed schema/integrity boundary。
- `node/business-readonly.mjs`：Phase 11 provider-neutral fixture-only LingXing/store/cockpit/ASIN/Amazon read adapter，保留源字段并附加 capability/surface/query/provenance，处理 data gaps、limits、timeouts、rate limits 和 scoped fixtures。
- `node/business-readonly-process-probe.mjs`：Phase 11 两子进程隔离 probe，验证 scoped success、query/provenance、rate limit、foreign session、missing fixture 和无外部 transport。
- `node/business-process-probe.mjs`：隔离 business child-process probe，验证跨进程持久化、重复 pair/import、owner/session 过滤、0600、token hash-only、损坏 JSON/SQLite 和 future schema fail-closed。
- `node/sellersprite-browser.mjs`：可见 DOM、CSV/JSON/XLSX 只读解析、Origin/schema/大小/行数/速率限制、一次性 pairing 和敏感字段拒绝。
- `node/listing-readonly.mjs`：fixture-only product/search、product type、ERP evidence、stores、query provenance/data-gap 和 candidate-only preview。
- `node/server.test.mjs`：既有 65 个加上 Phase 12 后由根 `pnpm test` 统一运行的 Node HTTP/unit integration suite，覆盖固定会话向量、认证闭环、SQLite schema/WAL/transaction、Python AES-GCM vector、settings/data-source redaction、relay default delegation、Phase 5-11 contracts，以及 Phase 12 settings effect/backup/restore sidecar, retry, idempotency, lock, checksum, schema, path, health and rollback boundaries；`node/phase12.test.mjs` 单独覆盖 7 个 Phase 12 focused tests。
- `Dockerfile`：SKG Node 22 multi-stage build 复制生产 `node_modules`，使用动态 `PORT` 和本地 healthcheck。
- `Dockerfile.fastapi`：保存迁移前 Python Dockerfile 的逐字副本。
- `docker-compose.yml`：原 Compose 明确指定 `Dockerfile.fastapi`。
- `skg.deploy.json`：声明 SKG profile、`0.0.0.0`、动态 `PORT`、`/api/health`、ephemeral 和单副本。
- `COOLIFY.md`、`docs/deploy/skg-ai.md`、`docs/CONFIG.md`：运行命令、Node 22.5+ / node:sqlite 前提、共享 data/secret/hash/master key、settings/data-source 读写 slice、Phase 5-12 provider/runtime/knowledge/MCP/business/settings-effect/backup 配置、schema version 2 durable runtime DB、lease/recovery/event replay/branch 语义、外部 sibling backup directory、sidecar 配置和能力边界。
- `docs/decisions/0087-skg-node-edge-and-python-sidecar.md`、`docs/decisions/0088-full-node-migration-blocker.md`、`docs/decisions/0089-node-migration-roadmap-and-auth-slice.md`、`docs/decisions/0090-node-phase-two-read-slice.md`、`docs/decisions/0091-node-settings-core-write-and-crypto.md`、`docs/decisions/0092-node-custom-data-source-write-probe-oauth-slice.md`、`docs/decisions/0093-node-phase-four-b-relay-and-sidecar-boundaries.md`、`docs/decisions/0094-node-phase-five-native-runtime-foundation.md`、`docs/decisions/0095-node-provider-compatibility-and-safe-business-boundaries.md`、`docs/decisions/0096-node-phase-six-durable-runtime-recovery.md`、`docs/decisions/0099-node-phase-nine-sellersprite-listing-readonly-boundary.md`、`docs/decisions/0100-node-phase-ten-amazon-lingxing-erp-readonly-boundary.md`、`docs/decisions/README.md`：记录迁移期间 edge/sidecar 兼容边界、进行中状态、阶段路线、阶段一认证、阶段二只读、第三阶段 settings 核心写入、第四阶段自定义数据源/OAuth、阶段 4b relay 配置同步、Phase 5 runtime foundation、provider-backed/safety compatibility、Phase 6 durable recovery/branch、Phase 9 SellerSprite/Listing read-only/candidate-only 验收和 Phase 11 Amazon/LingXing/ERP fixture-only read-only contract 验收。
- `README.md`、`CHANGELOG.md`、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、`docs/decisions/0101-node-phase-twelve-settings-effects-backup-restore-boundary.md`：补充阶段一至 Phase 12 的 Node 入口、部署前提、settings effect/backup boundary、凭据/令牌/业务库持久化和用户可见变化。

## 运行方式

### SKG Node edge

```bash
pnpm install --frozen-lockfile --ignore-workspace
pnpm build
IVYEA_OPS_SECRET=local-secret HOST=0.0.0.0 PORT=3000 pnpm start
curl -fsS http://127.0.0.1:3000/api/health
```

需要完整业务 API 时：

```bash
IVYEA_OPS_BACKEND_URL=http://ivyea-ops-api:8001 \
HOST=0.0.0.0 PORT=3000 npm start
```

### 原 FastAPI 完整服务

```bash
bash scripts/install.sh
bash scripts/build.sh
bash scripts/start.sh
```

或使用 Compose；Compose 已切换到 `Dockerfile.fastapi`，继续挂载 `ivyea-ops-data:/app/data`。

## Phase 8 MCP registry / discovery / call / tool-loop

Phase 8 继续沿用 `mullet` 工作区、`kiki905436-gif/mullet` 分支和现有 PR #187，
没有创建新工作区、分支或 PR。实现前复核了真实 FastAPI
`server/app/routers/mcp.py`、`server/app/routers/ivyea_agent.py`、
`agent_mcp.py`、`mcp_config.py`、`ivyea_ops_tools.py` 与
`agent_console.py`：`/api/mcp` 负责用户级 Claude MCP server 配置，IvyeaAgent
MCP adapter 负责 `~/.ivyea/mcp.json`/sidecar bridge/ops-tools；它们都继续由
FastAPI 提供，Node 没有把配置管理接口假称成工具执行器。并复核了
`client/src/api/ivyeaAgent.ts`、`useSessionStore.ts`、`useChatMessages.ts` 和
`useChatRealtimeHandlers.ts` 的 `tool_use`/`tool_result`、permission/question
事件消费形状。

本阶段新增 `node/runtime-mcp-store.mjs` 与 `ivyea_mcp.sqlite3`，保存版本化
catalog、principal-scoped idempotency call state 和安全 audit；修改
`runtime-mcp.mjs` 实现严格 JSON Schema 子集、schema version/expiry guard、
source/ownership/risk/capability/read-write/provenance 元数据、fixture/native
handler 与 `fastapi_sidecar` metadata-only tool。registry call facade 统一收口
scope/access/auth/Origin、payload/result size、schema、timeout、AbortSignal、
approval 和 retry gate；sidecar-owned tool 始终返回 `501 sidecar_required`，
不执行 `/api/mcp`、stdio、真实 Amazon/领星/Feishu/SIF/SellerSprite/ERP。

`runtime.mjs` 把 registry 接入 `/v1/chat` 和 `/v1/chat/stream`：tool call 先发
`permission_request`/`question_request` interrupt，再产生兼容的 `tool_use`、
`tool_result`、`error`、`audit` 事件；成功结果以脱敏 assistant tool-call 与
`role=tool` message 进入下一 provider round，最多八轮或 `max_steps`。未批准、
未注册、write/risky disabled、schema mismatch、Origin/auth 拒绝、sidecar、
超时、取消、重复 call 或 retry 不允许时只返回明确失败，不发布伪造 `final`。
已有 runtime store/SSE/task checkpoint/recovery 轨道继续复用；SSE 断开只移除
订阅者，显式取消会 abort provider 和 tool handler，工具结果和幂等状态跨进程
落盘。事件、audit 和 provider tool message 只保留安全摘要/脱敏结果，不写完整
arguments、Authorization、Bearer token、Cookie、localStorage/sessionStorage 或
secret。事项 140 的 SellerSprite、Listing publish、`product/publish` 和 ERP
`candidate_only_preview` 约束未改变。

新增 `node/mcp-process-probe.mjs`，在两个隔离 Node 子进程中验证 catalog 重启、
幂等结果回放和 future schema fail-closed；测试继续只使用 mock provider、fixture
handler、临时目录和本地隔离 transport。

## Phase 9 Listing + SellerSprite 只读切片

本阶段继续沿用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、分支
`kiki905436-gif/mullet` 和现有 PR #187。实现前只读复核了
`/Users/lijiashuo/orca/workspaces/IvyeaOps/lingcod` HEAD `210c8a8` 的 SellerSprite
router/service/tests、Listing publish service/contract、前端 API/types/consumer 和
ADR；`lingcod` 与源项目均未修改。

### SellerSprite visible DOM/upload bridge

- 新增独立 `node/business-store.mjs` 和 `ivyea_business.sqlite3`，与 runtime、knowledge、MCP
  数据库分离；WAL、`busy_timeout=10000`、`BEGIN IMMEDIATE`、0600、integrity/future-schema
  guard、脱敏 JSON、owner/session 过滤和 audit/provenance 均固定。
- 新增 `node/sellersprite-browser.mjs` 与 runtime routes：`status`、`pair`、Origin 保护的
  token-only `ingest`、内存 `upload`、`imports`/detail 和 `pair/{id}/revoke`。pairing 5 分钟
  且 token 一次性消费，只保存 token hash；默认关闭，显式开启也只允许用户主动 visible DOM
  或 CSV/JSON/XLSX 文件。
- 可见 snapshot 只接受 title/url/text/tables，URL 必须为 SellerSprite HTTPS host；CSV、JSON、
  bounded ZIP/XML XLSX 解析不落盘。限制为 2 MiB ingest body、20 MiB 文件、1000 行、200000
  字符和每用户每 60 秒 10 次；Cookie/localStorage/sessionStorage/password/secret/token/API
  字段、URL credentials/query/hash、未知字段和路径穿越明确拒绝。历史不保存原始全文。

### Listing read/query/evidence/preview

- 新增 `node/listing-readonly.mjs`：fixture-only product search、getProductType、ERP evidence、
  stores 和 preview。product search 仅在 opaque attributes 非空且 SKU/ASIN/站点/product type
  身份一致时生成 query ID；product type 只接受有效 Object `properties` schema；ERP evidence
  只投影 review-safe 字段，完整目标身份匹配才生成 query ID。
- 查询失败、缺 fixture、invalid schema、身份不匹配保留 `data_gap`、`error`、`provenance` 和
  空 query ID；不猜字段。标题、五点、描述、图片和 ERP 证据在 mapping report 中只做
  `candidate_only`/`not_mapped` 审阅，不进入 Amazon attributes 或 official request。
- capability 明确 `official_contract_verified=true` 但 `available=false`、`execution_enabled=false`；
  preview 固定 `official_request=null`、`write_gate.ready=false`、`external_writes=false`、
  `lingxing_operate_enabled=false`。真实 SellerSprite API、Amazon/领星/ERP 写入、Listing
  publish 和复杂业务继续由 FastAPI sidecar 负责，旧 `/api/*` ownership 不变。

### 新增验证

- `node/server.test.mjs` 增加默认关闭/开启状态、未登录、Origin/CORS、schema/DOM/CSV/JSON/XLSX、
  2 MiB/20 MiB/文本/行数限制、敏感字段、路径穿越、一次性 pairing、重复导入、撤销、过期、
  速率限制、owner/session 隔离、Listing query failure/data gap/query_id、invalid schema、
  identity mismatch、query ownership、candidate-only mapping 和 blocked publish 的契约测试。
- `node/business-process-probe.mjs` / `pnpm run test:phase9` 验证跨进程持久化、duplicate pair/import、
  owner/session 过滤、0600、损坏 JSON/SQLite 和 future schema fail-closed；`pnpm run test:process`
  同时执行 Phase 6/7/8 probes。所有 fixture/mock 只用于本地验证，不连接真实 SellerSprite、Amazon、
  领星、ERP、生产 MCP 或外部模型。

## Phase 11 Amazon / LingXing / ERP 只读领域切片

本阶段继续使用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、分支
`kiki905436-gif/mullet` 和现有 PR #187，没有创建新工作区、分支或重复 PR。实现前复核了
目标副本的 FastAPI `lingxing.py`、`lingxing_console.py`、`lingxing_data.py`、
`store_insights_service.py`、`promotions_service.py`、`ads_board_service.py`、ASIN/Amazon
routers，前端 `lingxing.ts`、`cockpit.ts`、`insights.ts`、`client.ts`、`AsinDetail.tsx`
以及 capability registry；源项目和 `lingcod` 均未修改。

### 实际接管路径

Node 新增 `node/business-readonly.mjs` provider-neutral adapter，并将以下已核对的
只读 contract 接到 `/v1/*`：

- `GET /v1/lingxing/status`、`/accounts`、`/datasets`、`POST /v1/lingxing/read/{dataset}`；
  dataset 只开放 sellers、fba_stock、asin_profit、product_performance、sp_campaign_report、
  sp_campaign_hour、promo_coupon、promo_seckill、promo_manage、promo_vip_discount、promo_listing。
- `GET /v1/store/inventory`、`/profit`，`GET /v1/cockpit/promotions`、`/ads`、
  `/ads/hourly`、`/status`。
- `GET /v1/asin/{asin}`、`POST /v1/amazon/asin/inspect` 和认证后的
  `GET /v1/business/capabilities`。

这些路径保留原 `/api` sidecar path、method、query/body、响应字段和权限语义；成功响应
增加 capability/surface/query_id/provenance，空结果合法，stale/errors 明确变成 data gap。
缺 fixture/foreign scope 不猜字段而返回 `503 sidecar_required`；超时、限流、上游权限、
不完整 payload 和 body/row/response 超限分别返回明确的 504/429/403/502/413。fixture
transport 必须显式 `fixture=true`，默认不出网，响应、错误和审计均复用 BusinessStore
脱敏。

### 保持的 sidecar 与安全边界

LingXing probe、账号写入、operate、optimizer、automation，广告调价/sync，Amazon audit/
listing jobs，库存/订单更新，ERP product publish，Listing publish，真实供应商/MCP transport
和其它未选 read contract 仍由 FastAPI sidecar 提供或返回明确 unsupported。Phase 9
SellerSprite 默认关闭且只允许用户主动 visible DOM/CSV/JSON/XLSX read-only import，不读
Cookie/localStorage/sessionStorage/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED`
固定关闭，ERP listing evidence 继续 candidate-only preview，不调用 `product/publish` 或
LingXing operate。

## Phase 12 settings side effects 与 backup/restore facade

本阶段继续沿用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、分支
`kiki905436-gif/mullet` 和现有 PR #187，没有创建新工作区、分支或重复 PR。实现前
复核了目标副本的 FastAPI `hub_settings.py`、`settings_center.py`、
`hermes_config_sync.py`、`ivyea_agent_service.py`、`core/backup.py`、backup admin
router，以及 `client/src/api/settings.ts` 和 Node `config.mjs`/SQLite persistence。
复核确认 FastAPI 先保存 settings，再 best-effort 调度 Hermes、IvyeaAgent、SIF、
Feishu 和 relay 旁路；Phase 12 没有复制这个会吞掉副作用失败的行为，而是把它变成
明确的 durable plan/status contract。

### 实际接管路径

- `node/settings-side-effects.mjs` 新增 `SettingsEffectService` 和独立
  `ivyea_settings_effects.sqlite3` ledger。registry 固定五个 action：
  `hermes.sync_config`、`ivyea_agent.sync_model`、`sif.schedule_sync`、
  `feishu.sync_settings`、`data_sources.sync_relay`；每项暴露 domain/dependencies、
  status、attempt、error code、boundary 和脱敏 event。未知 action 为
  `unknown_action`/422，默认无 adapter 的已知 action 为 `sidecar_required`/501。
- settings PATCH 继续返回 `settings` 和 `secret_keys`，新增 `settings_saved`、version、
  `side_effects`、`replayed`；保存失败不建 plan，副作用失败/sidecar delegation 不会
  被包装成全成功。owner + idempotency key/request hash、base/target version、O_EXCL
  lock、retry gate 和 rollback 记录在 ledger；secret-shaped values 只进内部 digest，
  不进入 response/event/audit。
- `node/settings.mjs` 新增 admin-only `/api/settings/effects/plan`、`apply`、`status`、
  `rollback`；`node/data-source-routes.mjs` 保留本地 encrypted registry save/delete，
  但默认只登记 `data_sources.sync_relay`，不写 `IVYEA_HOME/mcp.json`、shared token 或
  `mcp_tokens.sqlite3`。fixture/mock adapter 是唯一可以在 Node 内 apply/rollback 的路径；
  真实 Hermes、IvyeaAgent、SIF、Feishu、relay/MCP 和 probes/actions 仍由 FastAPI 提供。
- `node/backup.mjs` 新增 Node-native ZIP backup/restore facade，默认写
  `<data-basename>-backups` sibling 或 `IVYEA_OPS_BACKUP_DIR`，拒绝 data 内 backup
  directory。manifest format 1 记录 entries、SHA-256、bytes、mode、sensitive/kind、
  SQLite schema_version、permissions 和 omitted；collector 覆盖 users/settings/
  connections/runtime/knowledge/memory/MCP/business/settings-effect stores，跳过
  WAL/SHM、logs/tmp/backups 和 plaintext `.master.key`。settings secret 继续按
  `enc:v1:` 保护；passphrase 可选地封装 sealed master key。
- restore 先做 manifest/checksum/schema/version/path/extra/missing/target/passphrase
  检查，默认 dry-run；非 dry-run 需要 `confirm=true`，共享 0600 O_EXCL lock，在 sibling
  staging 中保留当前目录、overlay archive、创建 pre-restore snapshot、atomic swap，
  再跑 hash/JSON/SQLite integrity health check，失败时恢复旧目录。HTTP
  `node/backup-routes.mjs` 只接受 configured backup directory 内的 archive，并要求
  admin/Origin。
- `node/server.mjs` 通过注入的 `settingsEffectAdapters`/fixture-only options 接入
  effect service 和 backup routes，保持本地 settings/data-source 优先级与 sidecar proxy
  fallback；`node/phase12.test.mjs` 和 `node/phase12-process-probe.mjs` 覆盖 sidecar
  delegation、失败/retry/idempotency/concurrency/redaction、损坏/缺失/额外/未来版本/
  路径穿越 archive、WAL-safe snapshot、并发 restore、rollback 和恢复后健康检查。

默认 Phase 12 路径没有调用真实 Hermes、IvyeaAgent、SIF、Feishu、Amazon、LingXing、
SellerSprite、供应商、生产 MCP、外部网络或进程，也没有改变源项目和 `lingcod`。Phase 9
安全契约保持：SellerSprite 默认关闭，仅允许用户提交 visible DOM/CSV/JSON/XLSX 只读
import，不读取 Cookie/localStorage/sessionStorage/token，不代理 SellerSprite API；
`LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP listing evidence 仅 candidate-only preview，
不调用 LingXing `product/publish`。


| 命令 | 结果 |
|---|---|
| `pnpm install --frozen-lockfile --ignore-workspace` | 通过，pnpm 10.12.3 锁定安装完成 |
| `pnpm test` | 通过，Node 单元/集成契约测试 61/61（0 fail）；覆盖 Phase 5 provider、Phase 6 durable store/recovery/branch、Phase 7 retrieval/knowledge/memory、Phase 8 MCP catalog/schema/origin/approval/tool-loop/idempotency/timeout/redaction、Phase 9 SellerSprite/Listing read-only contracts、external-disabled no-fetch、tool-call delta aggregation、session/checkpoint/event replay、SSE、disconnect/background、cancel、interrupt resume、query/data-gap/candidate-only 和 sidecar boundary |
| `pnpm run lint` | 通过，`node --check` 覆盖既有 runtime/auth/MCP/knowledge modules，以及 `business-store.mjs`、`business-process-probe.mjs`、`sellersprite-browser.mjs`、`listing-readonly.mjs`、`runtime-safety.mjs`、`runtime.mjs`、`server.mjs` 和测试 |
| `git diff --check` | 通过，Phase 9 代码、文档和 ADR 改动无空白错误 |
| `python3` 脚本化扫描 `server/` 生产代码 | 通过：629 个 Python 文件；排除 tests/evals 后 69 个路由文件、723 个路由装饰器、76 个 FastAPI 导入模块、32 个 `sqlite3` 模块、31 个 `httpx` 模块、25 个 `subprocess` 模块、3 个 `pty` 模块 |
| `pnpm run typecheck` | 通过，实际运行 `tsc -b --noEmit`；仅有既有 npm 配置 warning |
| `pnpm build` | 通过，完成 `client` npm ci、`tsc -b`、Vite production build 和旧 asset prune；仅有既有 Browserslist、动态/静态 import、chunk size、npm 配置与 27 项 audit warnings |
| `npm --prefix client run test:stats` | 通过（此前基线） |
| `npm --prefix client run test:console-derive` | 通过（此前基线） |
| `python3 -m compileall -q server` | 通过，后端源码语法编译完成 |
| `node node/runtime-process-probe.mjs` | 通过：隔离 seed/recover child process 共享临时 SQLite，验证异常退出、跨进程读取、recovery child、原始 user message 不重复、duplicate resume、过期 checkpoint 拒绝和同 session 并发恢复序列化 |
| `node node/knowledge-process-probe.mjs` | 通过：隔离子进程并发写入本地 knowledge/memory store，验证重启读取、owner/session 隔离、数据库 0600、损坏 tags JSON 和 future schema fail-closed |
| `node node/mcp-process-probe.mjs` | 通过：两个隔离 Node 子进程共享临时 MCP SQLite，验证 fixture catalog 注册、幂等结果回放和 `PRAGMA user_version=99` future schema fail-closed；未调用真实 MCP/provider/业务写 API |
| `node node/business-process-probe.mjs` / `pnpm run test:phase9` | 通过：隔离子进程验证业务库跨进程持久化、duplicate pair/import、owner/session 过滤、0600 权限、token hash-only、损坏 JSON/SQLite integrity 和 future schema fail-closed |
| `pnpm run test:process` | 通过：runtime、knowledge、MCP 和 business 四个隔离 child-process probes 全部通过 |
| `真实隔离 Node 进程探针（Phase 5 baseline）` | 通过：临时 `IVYEA_OPS_DATA_DIR`、无 sidecar、provider key 全部为空；`/api/health` 200，`/v1/health` 200 且 `status=unavailable` 并明确 provider disabled/missing-key 原因，本地 admin login 200，`/v1/chat` 503 且不返回 text，Listing/SellerSprite/ERP safety routes 501，未迁移 `/api/ivyea-agent/chat` 503 且保留 `runtime=node-edge` 诊断；只访问 localhost，没有真实模型、业务 API 或生产 MCP 写入 |
| `阶段 4b 隔离 fixture probe（此前验证）` | 通过：临时 fixture 覆盖 custom-source health/login/save/probe/test/delete、JSON/SSE MCP、脱敏响应、`enc:v1:` 嵌套凭据、`.master.key` 0600、autoconfig 503，以及 fake sidecar managed relay entry/token/hash/0600/revoke |
| `docker build --file Dockerfile --tag ivyea-ops-skg-node:issue-138-phase9 .` | 环境阻塞：Docker CLI 可用，但 daemon `/Users/lijiashuo/.docker/run/docker.sock` 的 `/_ping` 返回 HTTP 500 Internal Server Error |
| `npm --prefix client run test:session-url` | 未完成：默认 `google-chrome` 不在 PATH；用 `/Applications/Google Chrome.app` 并设置 `HARNESS_PORT=5299` 后，测试进程遇到 `CDP socket closed`。这是本机浏览器/CDP 环境问题，未修改测试或产品代码来掩盖它 |
| `cd server && python3 -m pytest` | 阻塞：实际执行到 Python 3.14，但环境没有安装 `pytest`（`No module named pytest`）；`python3 -m compileall -q server` 已通过，未安装依赖时不伪称完整后端测试通过 |
| `git push fork HEAD:kiki905436-gif/mullet` | Git HTTPS transport 在本机连续超时（GitHub `:443`），因此未把失败伪记为通过；已用同一 fork 的 authenticated Git database API 创建并推进 Phase 9 commit `89e351d17b1683aa2f7a22343ae946c36d98e813` 到 `refs/heads/kiki905436-gif/mullet`，并以 API 读回确认 remote ref 与本地 `git rev-parse HEAD` 相同；没有创建新分支或 PR |
| `gh pr view 187` | 已复核：PR #187 仍为 OPEN，head 为 `kiki905436-gif/mullet`、base 为 `main`，URL 为 `https://github.com/Hector-xue/IvyeaOps/pull/187`；没有创建重复 PR |
| `gh pr checks 187` | 已复核：GitHub 返回 `no checks reported on the 'kiki905436-gif/mullet' branch`，这是未有 CI 证据，不记为通过 |
| `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` | 通过：源项目保持 clean on `main`，HEAD `dfe7db0cb946934bc67c99d6dd198d1cde3da888` |
| `orca linear search "138" --workspace all --limit 50 --json` | 阻塞：返回 `linear_not_connected`，本地未登录 Linear，报告已落档但无法直接回写事项 138 |

前端构建输出包含仓库原有的 Browserslist 数据过期提示、动态导入与静态导入共存提示及大 chunk 提示；构建仍成功。`npm ci` 审计显示 27 个依赖漏洞（6 low、11 moderate、9 high、1 critical），这是现有 `client/package-lock.json` 的依赖审计结果，未在本次迁移中升级以避免改变前端行为。

## Phase 13 provider transport 与 model configuration

本阶段继续使用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、分支
`kiki905436-gif/mullet` 和现有 PR #187，没有创建新工作区、分支或重复 PR。实现前复核了
FastAPI `server/app/routers/ivyea_agent.py` 的 `/model/providers`、provider models、catalog
和 probe 路由，`server/app/services/ivyea_agent_service.py` 的 IvyeaAgent bridge/configure
行为，`server/app/services/model_endpoints.py` 的 provider endpoint catalog，以及前端
`ivyeaAgentAdmin.ts`、`BrainProviders.tsx` 和 `ModelPicker.tsx` 的 response/ownership 契约。
结论是 `/api/ivyea-agent/*` 继续由 FastAPI sidecar 提供，Node Phase 13 只增加 provider-neutral
`/v1` model facade；源项目和 `lingcod` 未修改。

### 实际 Node 接管路径

- `node/runtime-provider.mjs` 保留已有 `ChatCompletionsProvider` / `FixtureProvider` 接口，
  增加 DeepSeek/OpenAI-compatible JSON/SSE transport、base URL/model/key/reference/header
  解析、可取消 timeout、bounded retry/backoff、429/5xx/network/auth/404/HTTP/protocol
  分类、fragmented SSE parser 和 indexed tool-call aggregation。HTTP error body、API key、
  Authorization 和 `ProviderError.cause` 不进入 public error、event、audit 或日志。
- `node/model-config.mjs` 登记 Node-native `fixture`、`deepseek`、`openai`、
  `openai-compatible`，把其它已知 IvyeaAgent provider 明确标成 `sidecar_required`；校验
  受控配置、`env:NAME` reference、safe headers 和 timeout/retry 范围，并只输出 public-safe
  model/health metadata。
- `node/runtime.mjs` 接入 `/v1/model/providers`、`/v1/model/providers/{provider_id}/models`、
  `/v1/model/status`、`/v1/model/health` 和 admin + Origin guarded
  `/v1/model/configure`。configure 先通过 Phase 12 `SettingsEffectService` 保存加密 settings
  并记录 `ivyea_agent.sync_model`，再重建由 runtime 自己创建的 provider，使配置切换立即影响
  health/chat；测试注入的 provider 不被悄悄替换。stream 的 text/tool/usage/finish_reason
  进入既有 live/durable `token`、`tool_call`、`meta`、`final`、`error`、`cancelled` event rail。
- `node/config.mjs`、`node/settings-side-effects.mjs` 增加
  `ivyea_agent_api_key_ref`、`ivyea_agent_headers`、`ivyea_agent_timeout_ms`、
  `ivyea_agent_retry_max`、`ivyea_agent_retry_base_ms` 的默认值、环境映射、secret/dependency
  ledger 声明；`node/server.mjs` 继续注入同一 settings effect service。

真实 provider 默认由 `IVYEA_AGENT_EXTERNAL_ENABLED` 关闭；取消会 abort 当前 attempt 且不
再 retry，stream 已经发出事件后不 retry，避免重复 token/tool-call。`malformed JSON/SSE`、
upstream SSE error 和缺少 Chat Completions `choices` 都 fail closed 为 protocol error。所有
public catalog/status/health/configure response 只包含 key status/source、header names、
capabilities、timeout/retry、delegation 和版本等安全 metadata；不会返回 raw secret 或
upstream body。配置后非 Node-native同步默认是 `sidecar_required`，不伪造 IvyeaAgent 已完成。

### Phase 13 测试与安全边界

`node/phase13.test.mjs` 共 8 项 focused contract tests，覆盖认证/管理员/Origin、catalog/status、
sidecar provider models、加密 settings effect、env key reference、safe custom headers、
external-disabled no-fetch、429/5xx bounded retry、401 no-retry、timeout、AbortSignal
cancellation、fragmented SSE、usage/finish_reason/tool-call aggregation、malformed protocol
和并发 stream isolation。`node/phase13-process-probe.mjs` 通过三个隔离 Node child processes
在临时 data directory 中 seed/inspect/transport，验证 `enc:v1:` settings、跨进程 health 和
只访问 `127.0.0.1` fixture HTTP server；raw settings、health、响应和 probe 输出均不含 key。

Phase 9/11 安全边界保持不变：`SELLERSPRITE_BROWSER_ENABLED=false` 默认关闭，仅允许用户
主动提交 visible DOM/CSV/JSON/XLSX 只读数据，不读取 Cookie/localStorage/sessionStorage/token，
不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，
ERP listing evidence 仍是 `candidate_only_preview`。本阶段没有调用真实 DeepSeek/OpenAI、
IvyeaAgent、Amazon、领星、ERP、SellerSprite、MCP、Feishu、SIF 或生产写 API，也没有删除
`Dockerfile.fastapi`、Python requirements 或 IvyeaAgent 依赖；Phase 13 仍是 compatibility
slice，不是完整 IvyeaAgent 或全量 Node 迁移。

## Phase 13 验证

| 命令 | 结果 |
|---|---|
| `pnpm test` | 通过，Node 单元/集成 suite `80/80`；包含既有 runtime/auth/settings/data-source/knowledge/MCP/business contracts、Phase 12 settings effect/backup/restore contracts，以及 8 项 Phase 13 provider/model contracts。 |
| `pnpm run lint` | 通过，`node --check` 覆盖 provider transport、model-config、runtime/server、settings effects、Phase 12/13 probes and tests 及既有 Node modules。 |
| `pnpm run test:process` | 通过，runtime、knowledge、MCP、business、business-readonly、Phase 12 和 Phase 13 七个隔离 child-process probes 全部通过；未连接真实 provider、sidecar、MCP 或业务网络。 |
| `pnpm run test:phase13` | 通过，8/8 focused tests passed，随后 `phase13-process-probe: ok`；验证 model catalog/configure、secret redaction、retry/timeout/cancel、fragmented SSE、meta durable/live events 和 concurrent stream isolation。 |
| `node node/phase13-process-probe.mjs` | 通过，三个隔离 Node 子进程完成 seed/inspect/transport，仅访问 `127.0.0.1` fixture HTTP server，输出未包含 key、Authorization 或 raw settings secret。 |
| `pnpm run test:phase12` | 通过，隔离 Phase 12 probe 输出 `phase12-process-probe: ok`，验证 fixture apply/rollback、默认 `sidecar_required`、backup inspect/restore 和 settings lock rejection。 |
| `pnpm run typecheck` | 通过，`tsc -b --noEmit`。 |
| `pnpm build` | 通过，完成 client `npm ci`、TypeScript、Vite production build 和旧 asset prune；仅有既有 Browserslist、动态/静态 import、chunk size、npm 配置与依赖审计 warnings。 |
| `python3 -m compileall -q server` | 通过，后端源码语法编译完成；完整 `pytest` 仍受本机缺少 pytest 模块限制。 |
| `git diff --check` | 通过，无空白错误。 |
| `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` | 通过：源项目保持 clean on `main`，未修改源副本。 |
| `git -C /Users/lijiashuo/orca/workspaces/IvyeaOps/lingcod status --short --branch` | 通过：`lingcod` 保持 clean，未修改只读参考副本。 |
| Docker daemon / browser E2E | 环境限制：Docker `/_ping` 返回 HTTP 500；系统 Chrome/CDP 在既有 harness 检查中不可用；未修改产品代码掩盖限制。 |

Phase 13 全部验证继续使用临时目录、fixture/mock provider、fetch mocks 或 localhost fixture server；没有调用真实 DeepSeek/OpenAI/IvyeaAgent、Amazon、LingXing、ERP、SellerSprite、MCP、Feishu、SIF、生产写 API 或外部模型网络。SellerSprite 默认关闭，Listing publish execution 继续关闭，ERP evidence 继续 candidate-only preview；本阶段没有改变 FastAPI sidecar、`Dockerfile.fastapi`、Python requirements 或 IvyeaAgent 依赖。

## Phase 13 提交与 PR 状态

- Phase 13 implementation commit 为本地 `15b1f9999432ab0c513604b2519c319d77059d66`，仍位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；未创建新工作区、分支或 PR。
- 传统 `git push` 已连接 fork，但因既有远端镜像历史与本地提交图分叉而被 non-fast-forward 拒绝；随后使用同一 fork 的 authenticated Git database API，以远端 `168be35056ac19fa7fd2e29a2c04675ed654d123` 为 parent 写入包含本地 Phase 13 完整树的远端提交 `fc454f69f630e4ba46ce02c1225921970257fea5`，并读回确认 `refs/heads/kiki905436-gif/mullet` 已更新到该 SHA。
- PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 在提交同步后仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`；`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过。源项目保持 clean on `main`，`lingcod` 保持 clean on `kiki905436-gif/lingcod`；Docker daemon、Python pytest 和 browser/CDP 限制按 Phase 13 验证表记录。

## Phase 14 native knowledge parser、hybrid retrieval 与 advanced memory

Phase 14 继续沿用本报告开头的 `mullet` 工作区、`kiki905436-gif/mullet` 分支和 PR #187，
没有创建新的工作区、分支或重复 PR。实现前复核了 FastAPI `ivyea_agent.py` router、
`agent_console.py` body models、`ivyea_agent_service.py` bridge，以及前端
`ivyeaKnowledge.ts` / `ivyeaMemory.ts`；Node 侧新增并接入了以下真实路径：

- `node/knowledge-native.mjs` 复用 `KnowledgeStore` 的 SQLite connection，增加 native documents、
  chunks、uploads、governance/audit 和 memory metadata/events 表；parser 支持 text、Markdown、
  JSON/JSONL、CSV/TSV、HTML、代码与 DOCX/XLSX/PPTX。PDF、DOC/XLS/PPT、ODF、RTF 和未知格式
  明确返回 `unsupported` + `fastapi_sidecar` delegation，损坏/超大输入显式 fail closed。
- 文档 ingest/upload/import-directory/apply、files/file/search/reindex、embeddings/status/sync、
  governance/changes/reviews/review/rollback/delete 通过 Node `/v1` facade 接入；原件保存在
  `knowledge-uploads` 且 0600，metadata、versions、约 1200 字符 chunks、review/publication、
  index state、audit 和 idempotency 持久化。snake_case body 会映射到 native contract，unsafe
  mutation 统一受认证、Origin、权限和 owner/tenant/session scope 保护。
- embedding 使用离线 `node-local-deterministic` SHA-256 token hash，32 维归一化向量写入 SQLite；
  hybrid score 是 `0.65 lexical + 0.35 cosine semantic`，结果含 filters/top-k、score、redacted
  snippet、path、capability 和 document/chunk/parser/version/review/published/ranking/provider
  provenance。旧 `node-sqlite-lexical`/`deterministic_lexical` capability 字段保留兼容性。
- advanced memory 复用旧 memory entries/versions，增加 facts/preferences/summaries kind、episodes、
  conflict/uncertain metadata、expiry、redacted audit、reflect/prune 和 tenant storage namespace；
  同一 owner/tenant/session/name/category 的冲突保留最新值但标记 uncertain/conflict，未来
  `valid_from` 和过期 `valid_until` 不进入有效检索。chat retrieval context 复用 native+legacy
  merge、foreign native shadow-card filtering 和同一套 redaction。
- 不等价迁移的 remote/full IvyeaAgent governance、watchlist/evidence、真实 embeddings、vision、
  Amazon/LingXing/ERP/MCP/Feishu/SIF、SellerSprite 和生产写操作仍由 FastAPI sidecar 提供；
  没有删除 `Dockerfile.fastapi`、Python requirements 或 IvyeaAgent 依赖。安全合同保持
  `SELLERSPRITE_BROWSER_ENABLED=false`、禁止 Cookie/localStorage/sessionStorage/token/API proxy，
  `LISTING_PUBLISH_EXECUTION_ENABLED=false`、不调用 `product/publish`，ERP evidence 仅
  `candidate_only_preview`。

### Phase 14 验证

| 命令 | 结果 |
|---|---|
| `pnpm test` | 通过，Node suite `85/85`；包含 Phase 14 parser、office fixture、governance、hybrid/reindex、memory conflict/expiry/redaction/tenant isolation、HTTP permission/isolation contracts。 |
| `pnpm run lint` | 通过，`node --check` 覆盖 `knowledge-native.mjs`、Phase 14 tests/probe、runtime/server 和既有 Node modules。 |
| `pnpm run test:process` | 通过，runtime、knowledge、MCP、business、business-readonly、Phase 12、Phase 13 和 Phase 14 child-process probes 全部通过；Phase 14 验证并发写入、重启读取、scope、0600、损坏 JSON 和 future schema fail-closed。 |
| `pnpm run typecheck` | 通过，构建完成 `client npm ci` 后重跑 `tsc -b --noEmit`；首次依赖未完整时的隐式类型包错误不代表源码错误。 |
| `pnpm build` | 通过，client `npm ci`、TypeScript、Vite production build 和旧 asset prune 完成；仅有既有 Browserslist、动态/静态 import、chunk size、npm 配置与依赖审计 warnings。 |
| `python3 -m compileall -q server` | 通过；本阶段未改动 FastAPI 代码。完整 pytest 仍受本机 Python 3.14 缺少 `pytest` 模块限制。 |
| `git diff --check` | 通过，无空白错误。 |
| Docker / browser E2E | 环境限制：Docker `/_ping` 返回 HTTP 500；`google-chrome` 不在 PATH，系统 Chrome/CDP 重试以 `CDP socket closed` 结束；没有用代码修改掩盖限制。 |

测试、probe 和构建均使用临时目录、fixture/local embedding、mock 或 localhost fixture，未调用
真实模型/provider、Amazon、领星、ERP、SellerSprite、MCP、Feishu、SIF 或生产写 API。Phase 14
是可验证的 Node 原生切片，不是完整 IvyeaAgent 或全量 Node.js 迁移。

### Phase 14 提交与 PR 状态

- 本地 Phase 14 提交为 `09f5afa3917915761a7fbad9363e2170716a86da`，位于
  `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；工作树
  已清洁。正常 `git push fork kiki905436-gif/mullet` 因远端历史分叉被 non-fast-forward 拒绝，
  没有 pull、force push 或创建新分支。
- 沿用同一 fork 的 authenticated Git Database API，以远端旧 head
  `c6ec31129e5a6a8f3a6f1e7a056fb476404b874b` 为 parent 创建并更新同一 ref；Phase 14
  implementation head 为 `a45878d25785361f6b25407cde64d892f95cd63f`，tree 为
  `8c560f28b7892d8dad6770747aec96b55665b124`，与本地 Phase 14 implementation tree 一致。
  随后把本报告的 submission status 文档提交同步到同一 ref，最终远端 PR head 为
  `530da010a575be4de1e13f7b34785115cc94c5b1`，最终 tree 与本地工作树一致。
- PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head
  `kiki905436-gif/mullet`，没有创建重复 PR；`gh pr checks 187` 返回 `no checks reported`，
  因此不记为 CI 通过。远端提交和本地验证均只覆盖 Phase 14 的 Node 原生切片，剩余 FastAPI
  sidecar 边界和环境限制如上，不把 PR head 写成完整 Node/IvyeaAgent 迁移完成。

## Phase 15 IvyeaAgent compatibility core

Phase 15 继续沿用本报告开头的 `mullet` 工作区、`kiki905436-gif/mullet` 分支和 PR #187，未创建新的工作区、分支或重复 PR。实现前复核了真实 FastAPI `ivyea_agent.py` router、`agent_console.py` body models、`ivyea_agent_service.py` bridge、`AuthService`/`config.mjs` 以及前端 `ivyeaAgentAdmin.ts`、`ivyeaKnowledge.ts`、Capabilities 和 Feishu/Amazon settings consumers；确认 `/ivyea-agent/*` 是受保护的 Ops forwarding layer，Node `/v1/*` compatibility core 必须与 Skill Center、`/api/agent-files` 和现有本地 settings flow 分区。

本阶段新增 `node/ivyea-compat.mjs`、固定 fixture `node/fixtures/ivyea-agent-skills.json`、`node/phase15.test.mjs` 和 `node/phase15-process-probe.mjs`，并接入 `node/runtime.mjs`：

- Bootstrap/manifest 返回 `api_version=v1`、`compatibility_version=15.0.0`、`schema_version=1`、supported API versions、`complete=false`/`not_complete=true`、fixture-only provider/source、Node native capabilities 和 FastAPI sidecar delegation；安全元数据继续声明 SellerSprite browser/storage/token/API proxy 关闭、Listing publish execution 关闭、ERP evidence `candidate_only_preview`。
- Skills 只从仓库内置 fixture 读取，返回 version/capabilities/source/trust/trust boundary；selection 按 owner/session 持久化，管理员才可 enable/disable，`executable=false`、`installable=false`，不执行命令、不安装远程内容、不读取任意用户 skill。
- Files 使用独立 `ivyea_compat.sqlite3`、generated UUID opaque id 和 owner hash storage，支持受控 metadata/list/read/download/status/delete/cleanup/extract。JSON/base64、multipart 和 raw upload 受 10 MiB file、16 MiB request、30 uploads/minute/owner、MIME/extension/sensitive-name/path/NUL 限制；文件原子 `0600` 落盘，目录 `0700`，每次操作检查 realpath containment 与父目录 symlink，owner/session 隔离且 idempotent replay 不消耗新上传 rate window。
- Service status/health/config/logs 只做本地 Node checks；start/stop/restart/autostart 返回 `501 sidecar_required`、`executed=false`、`plan_only=true`、`fail_closed=true`，没有 child process、systemctl、agent/Hermes 启动或网络调用。
- Auth/provider 和 Feishu/Amazon config route 复用 RuntimeService 的 principal、管理员权限、Origin/CSRF 和现有 audit callback，只返回固定 provider/delegation 或 configured/value_set 脱敏状态，不保存/回显 token、password、webhook、API key 或 raw settings secret。

### Phase 15 验证

| 命令 | 结果 |
|---|---|
| `pnpm run test:phase15` | 通过 focused HTTP suite `5/5` 和 `phase15-process-probe: ok`；覆盖 bootstrap/manifest、fixture skill trust/search/selection、权限/Origin/CSRF、文件安全/隔离/幂等/cleanup、service fail-closed、auth/config redaction、并发/重启/future-schema/symlink/traversal。 |
| `pnpm test` | 通过，Node suite `90/90`；包含既有 runtime/auth/settings/data-source/knowledge/MCP/business/Phase 12/13/14 contracts 和 Phase 15 HTTP contracts。 |
| `pnpm run lint` | 通过，`node --check` 覆盖 Phase 15 compatibility module、fixture tests/probe、runtime/server 与既有 Node modules。 |
| `pnpm run test:process` | 通过，runtime、knowledge、MCP、business、business-readonly、Phase 12、Phase 13、Phase 14 和 Phase 15 child-process probes 全部通过；验证跨进程并发、重启、隔离、0600、symlink/traversal 和 future-schema fail-closed。 |
| `pnpm run typecheck` | 通过，`tsc -b --noEmit` 完成。 |
| `pnpm build` | 通过，`npm --prefix client ci`、TypeScript、Vite production build 和旧 asset prune 完成；仅有既有 npm config、Browserslist、动态/静态 import 和 chunk size warnings。 |
| `python3 -m compileall -q server` | 通过；本阶段未改动 FastAPI 代码。`python3 -m pytest` 仍受本机 Python 3.14 缺少 `pytest` 模块限制。 |
| `git diff --check` | 通过，无空白错误。 |

所有 Phase 15 tests/probes 使用临时目录、fixture/mock 或 localhost harness，不访问外网、不启动真实 IvyeaAgent、Hermes、MCP、Feishu、Amazon、SellerSprite、ERP 或生产服务。Phase 15 是可验证的 Node compatibility slice，不是完整 IvyeaAgent 或全量 Node.js 迁移；`Dockerfile.fastapi`、Python requirements、IvyeaAgent 依赖和 FastAPI sidecar 必须保留。Docker 环境此前因本机 daemon `/_ping` 返回 HTTP 500 未完成镜像构建；browser/CDP 此前因 `google-chrome` 缺失且重试后 socket closed 未完成 E2E，均不伪造为通过。

### Phase 15 提交与 PR 状态

- Phase 15 implementation 的本地 commit 为 `70355c93eddac4cc431576b59f60e15e01e75f5c`，位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支。传统 `git push fork kiki905436-gif/mullet` 因既有远端历史分叉返回 `non-fast-forward`，没有 pull、force push 或创建新分支；随后使用同一 fork 的 authenticated Git Database API，以远端旧 head `b94afdae7c31ee8129b8b1b3569a83ad63f54212` 为 parent、`force=false` 创建远端 implementation commit `7a9c6cc3d9043c492d2cef6cb31c6b5b3497c105`，tree `9cf4457b23332cd152ee357674ba0168a74b6af8` 与本地 `HEAD^{tree}` 一致。
- API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`；implementation sync 时 head 为 `7a9c6cc3d9043c492d2cef6cb31c6b5b3497c105`，`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过。本报告的 submission status 更新会作为同一 ref 的后续 non-force commit 同步，最终 ref readback 以同步后的 head 为准；没有创建重复 PR。

## Phase 16 native MCP transport、discovery/call 与业务 tool registry

Phase 16 继续沿用同一 `mullet` 工作区、`kiki905436-gif/mullet` 分支和 PR #187，未创建新的工作区、分支或重复 PR。实现前复核了真实 FastAPI `/api/mcp` router/token contract、IvyeaAgent `mcp.json` bridge、custom-source MCP parser、Node 既有 `RuntimeMcpRegistry`/durable store、BusinessReadonly/LingXing/ASIN facade、ListingReadonly、SellerSprite visible-DOM safety facade，以及前端 MCP/IvyeaAgent capability consumers；据此保留 `/api/mcp`、IvyeaAgent ops-tools 和真实业务 transport 的 FastAPI sidecar ownership，不按工具名称猜测生产接口。

本阶段把既有 `RuntimeMcpRegistry` 扩展成可替换 transport 之下的 native registry，并新增 `node/runtime-mcp-transport.mjs`、`node/ivyea-business-tools.mjs`、`node/phase16.test.mjs` 和 `node/phase16-process-probe.mjs`，接入 `node/runtime.mjs`：

- transport boundary 导出 MCP protocol `2025-06-18`、`ivyea-ops` server info、capabilities、JSON-RPC 2.0 handler、`initialize`/`ping`/notifications/`tools/list`/`tools/call`，支持注入 streams 的 line-delimited stdio、注入 `fetchImpl` 的 Streamable HTTP、JSON response、chunked SSE 和 bounded frame parser；Node 不读取 `~/.ivyea/mcp.json`，不启动任意 command 或 child process。
- 默认严格 fixture-only。外部 transport 仅在 `IVYEA_MCP_EXTERNAL_ENABLED=1|true|yes|on` 显式开启后才允许；关闭时返回 `external_transport_disabled` 且不发出网络请求。生产 `/api/mcp` token、scope、client-IP/rate-limit 和 admin token management 仍由 FastAPI router 负责。
- registry metadata 和调用 gate 增加 `builtin_fixture`/`trusted`/`untrusted` trust、`none`/`owner`/`owner_session` isolation、schema 校验、scope/principal/origin/sidecar policy、approval interrupt/resume、timeout、AbortSignal cancellation、最多两次受控 retry、全局与 principal 并发/资源限制、owner/session-scoped idempotency，以及脱敏 durable audit/checkpoint。恶意或未授权工具不会越过 trust/scope gate，错误、参数、上游结果和日志均不回显 token/cookie/API key。
- native business registry 只登记 read tools：Amazon `asin.detail`/`amazon.asin.inspect`、LingXing status/accounts/datasets/read、inventory/profit、cockpit promotions/ads/ads_hourly/status、Listing stores/product search/product type/ERP evidence/preview/capability，以及 SellerSprite visible-DOM evidence query。adapters 复用现有 fixture facades，保留 `query_id`、`provenance`、`data_gap`、`identity_mismatches`、`sidecar_required` 和 `candidate_only_preview`，没有 fixture 时 fail closed，不把 fixture 或空响应伪装成真实业务数据。
- Listing `product/publish` 不注册且 `LISTING_PUBLISH_EXECUTION_ENABLED=false`；ERP listing evidence 仍只能 `candidate_only_preview`。SellerSprite 仍 `SELLERSPRITE_BROWSER_ENABLED=false`，不读 Cookie/localStorage/sessionStorage/token、不启用插件、不代理 SellerSprite API。未接管的 IvyeaAgent、Amazon/领星/ERP/Feishu/SIF、远程 MCP、写操作和其他 `/api/*` 路由继续明确 delegation/503 到 FastAPI sidecar。

### Phase 16 验证

| 命令 | 结果 |
|---|---|
| `pnpm run test:phase16` | 通过；`node/phase16.test.mjs` focused suite `5/5`，随后 `phase16-process-probe` 通过，覆盖 JSON-RPC initialize/list/call、stdio、HTTP fixture、chunked SSE、schema mismatch、approval、cancellation、timeout/retry、redaction、idempotency/isolation、untrusted malicious tool、resource limit、Amazon provenance/data-gap、Listing publish blocker 和 SellerSprite disabled。 |
| `pnpm test` | 通过，Node suite `95/95`，包含既有 runtime/auth/settings/data-source/knowledge/MCP/business/Phase 12/13/14/15 contracts 与 Phase 16 tests。 |
| `pnpm run lint` | 通过，`node --check` 覆盖新增 transport、business registry、focused test/probe 及既有 Node modules。 |
| `pnpm run test:process` | 通过，包含 runtime、knowledge、MCP、business、Phase 12/13/14/15/16 probes；Phase 16 child processes 验证 durable idempotency replay、audit persistence、untrusted denial、external-disabled no-network 和 registry reopen。 |
| `pnpm run typecheck` | 通过，`tsc -b --noEmit` 完成。 |
| `pnpm build` | 通过，client production build 完成；仅有既有 npm config、Browserslist、动态/静态 import、chunk size 和依赖审计 warnings。 |
| `python3 -m compileall -q server` | 通过；FastAPI 代码未改动。 |
| `git diff --check` | 通过，无空白错误。 |

所有 Phase 16 tests/probes 使用临时目录、注入的 fixture fetch/streams、mock handlers 和本地 child processes，不联网、不调用真实 MCP、Amazon、领星、ERP、Feishu、SIF、SellerSprite、provider 或生产写 API。Phase 16 是可验证的 native MCP/业务只读 compatibility slice，不是完整 IvyeaAgent 或全量 Node.js 迁移；必须继续保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 依赖和 FastAPI sidecar，且 `complete=false` 的兼容性边界不变。

### Phase 16 提交与 PR 状态

- Phase 16 implementation/docs 本地提交为 `6aff71bc09d1ce528bac93536eea2077f9312e64`，随后报告状态更新提交为 `6e1e781`，均位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；未创建新工作区、分支或 PR。
- 传统 `git push fork kiki905436-gif/mullet` 因远端历史分叉返回 `non-fast-forward`，没有 pull 或 force push。随后使用同一 fork 的 authenticated Git Database API，以远端旧 head `4459a51a1ff6884771024cd2d3d902a090b6eaec` 为 parent、`force=false` 创建 implementation head `96828f6fa1548b506c7786fdbe3e7a1364520e89`，再以该 head 和后续报告状态提交为 parent，继续以 `force=false` 更新同一 ref；最终远端 tree 与本地最终 tree 一致。
- API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`；`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过。未创建重复 PR，完整 Node/IvyeaAgent 迁移仍未完成。

## Phase 17 durable background jobs、automation triggers 与 progress streaming

Phase 17 继续沿用同一 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 工作区、`kiki905436-gif/mullet` 分支和 PR #187，未创建新的工作区、分支或重复 PR。实现前复核了真实 FastAPI `server/app/core/jobs.py`、`services/schedules.py`、`routers/automation.py`、`services/automation.py`、`routers/schedules.py`、`routers/insight.py`、`services/insight/jobs.py`、`services/automation_insight.py`、`main.py` lifespan recovery，以及前端 `client/src/api/automation.ts`、`schedules.ts`、`insight.ts` 的状态和字段消费；同时复核了 Node `RuntimeStore`/`LiveStreamRegistry` 的 lease、durable event 和 SSE contract。结论是 Python jobs、schedules、automation 和 insight 使用不同持久化边界，不能凭接口名称合并成已迁移的业务实现。

本阶段新增并接入 `node/runtime-jobs.mjs`、`node/phase17.test.mjs` 和 `node/phase17-process-probe.mjs`，并把 `/v1` route dispatch 接入 `node/runtime.mjs`；`node/server.mjs` 继续保留 FastAPI sidecar ownership，并在无 backend 时返回 `sidecar_required`/`delegation=fastapi_sidecar`/503：

- `background_jobs.sqlite3` 是独立 schema version 1 store，使用 Node 既有 SQLite WAL/事务边界和 integrity/schema guard，表为 `background_meta`、`job_definitions`、`job_runs`、`job_attempts`、`job_events`、`job_audit`。run 保存 `queued/running/succeeded/failed/cancelled/timed_out/skipped/orphaned/delegated` 状态、progress、message、result/error、owner/tenant/session、idempotency key、attempt、lease、cancel flag、retry/backoff、timeout、created/started/finished timestamps；终态可按 retention cleanup。
- `/v1/jobs` 支持创建/列出 run，`/v1/jobs/{id}` 返回 run 和 durable events，`/events` 提供兼容 runtime 的 `event/data/seq/terminal` SSE replay/live subscription，`/cancel`、`/resume` 支持显式取消和恢复。`/v1/automations` 支持 definition CRUD、`run/trigger`、`enable/disable`、`pause/resume`、runs 查询；definition 支持 manual、interval、cron/scheduled、record/event/webhook metadata、next-run、misfire、queue/skip/allow concurrency、retry/backoff、timeout、pause/resume 和幂等执行。
- `BackgroundJobService` 使用 unref worker/scheduler timer，不阻塞 HTTP server；事务内 claim/lease/heartbeat 保证并发 ownership，startup/tick 恢复 stale run，bounded retry/backoff 重新排队，无法恢复时标记 orphaned；AbortController 处理 timeout/cancel，所有状态变化先写 durable event/audit 再通知订阅者。非 admin 的 owner/tenant/session scope 不匹配返回 404，避免泄露其他任务。
- 默认只注册 `fixture.echo`、`fixture.progress`、`fixture.fail`、`fixture.sleep`、`fixture.redact` 和测试注入 fixture adapter，无任意 shell/child-process 执行路径。外部 adapter 需要 `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` opt-in、显式注册和 approval/policy；本阶段没有接入真实 Amazon、LingXing、ERP、SellerSprite、Feishu、SIF 或 MCP transport/write。对应 domain kind 以 `delegated`/`sidecar_required`/data-gap 终态处理。
- `/v1/reports` 和 `/v1/insight/jobs` 只建立明确 delegation run，不生成假报告或假数据；旧 `/api/automation`、`/api/schedules`、`/api/insight` 继续由 FastAPI sidecar 提供。`SELLERSPRITE_BROWSER_ENABLED=false`、不读取 Cookie/localStorage/sessionStorage/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 仍是 `candidate_only_preview`。

### Phase 17 验证

| 命令 | 结果 |
|---|---|
| `pnpm run test:phase17` | 通过；`node/phase17.test.mjs` focused suite `4/4`，随后 `node/phase17-process-probe.mjs` 通过，覆盖跨进程 SQLite reopen、未过期 lease 竞争、expired lease recovery、durable progress event replay、未注册 child-process kind fail-closed 和无 marker 文件。 |
| `pnpm test` | 通过，Node suite `99/99`，包含既有 runtime/auth/settings/data-source/knowledge/MCP/business/Phase 12/13/14/15/16 contracts 与 Phase 17 tests。 |
| `pnpm run lint` | 通过，`node --check` 覆盖 Phase 17 store/service、focused tests/probe 及既有 Node modules。 |
| `pnpm run test:process` | 通过，runtime、knowledge、MCP、business、business-readonly、Phase 12/13/14/15/16/17 隔离 child-process probes 全部通过。 |
| `pnpm run typecheck` | 通过，`tsc -b --noEmit` 完成。 |
| `pnpm build` | 通过，完成 client `npm ci`、TypeScript、Vite production build 和 asset prune；仅有环境/既有依赖 warnings。 |
| `python3 -m compileall -q server` | 通过；FastAPI 代码未改动。 |
| `git diff --check` | 通过，无空白错误。 |

验证均使用临时目录、deterministic fixture/mock clock/adapter 和本地 child process，不联网、不启动真实 agent/Hermes/MCP/Feishu/Amazon/领星/ERP/SellerSprite，不执行生产写操作。`pnpm build` 输出了已有的 npm unknown config (`verify-deps-before-run`、`_jsr-registry`) warning、27 项依赖审计报告（6 low、11 moderate、9 high、1 critical）、过期 Browserslist、动态/静态 import chunk warning 和多个超过 500 kB 的 chunk warning；这些没有阻断构建。以上是本地命令和 probes 的结果，不等同于 GitHub CI；最终 PR checks 以 API readback 为准。

### Phase 17 限制

本阶段是可验证的 Node durable job/automation/progress foundation，不是完整 FastAPI automation/report/insight 等价迁移，不是完整 IvyeaAgent，也不是全量 Node.js migration。Node 不读取外部凭据，不启动真实 agent/Hermes/MCP/Feishu/Amazon/领星/ERP/SellerSprite，不执行生产写操作；`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 依赖和 sidecar ownership 必须保留。默认部署只允许 fixture/mock adapter；即使设置 `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED`，没有显式 adapter、审批和 policy 仍 fail closed。`background_jobs.sqlite3` 需要持久化、支持 SQLite 文件锁的数据目录。

### Phase 17 提交与 PR 状态

- Phase 17 implementation、tests 和文档的本地提交为 `68eaad0476a6a940679863febb36e6347ce7e80c`，位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；随后仅有报告状态记录提交，工作区在最终提交后保持 clean，未创建新的工作区、分支或 PR。
- 普通 `git push fork kiki905436-gif/mullet` 因远端历史分叉返回 `non-fast-forward`；没有 pull 或 force push。沿用既有 authenticated Git Database API fallback，以远端旧 head `ff59d8b48cbf87f564ef37db19c6e6b8b83c3be4` 为 parent、`force=false` 创建了同一 Phase 17 工作树的远端 implementation commit `8ae68f0374445ec53ab383c5c1bdf8962e41422b`，并以同样的 `force=false` API parent/tree 更新继续同步后续报告状态；最终 ref 由 API 直接回读确认，始终是 `refs/heads/kiki905436-gif/mullet`，没有覆盖远端历史。
- 最终 API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`。`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过；没有创建重复 PR，完整 IvyeaAgent/全量 Node.js 迁移仍未完成。

## Phase 18 terminal/PTY/CLI、process management 与 WebSocket/SSE boundary

Phase 18 继续沿用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、`kiki905436-gif/mullet` 和现有 PR #187，未创建新工作区、分支或重复 PR。实现前复核了 FastAPI `server/app/routers/terminal.py`、`terminal_live_service.py`、`terminal_live_manager.py`、`pty_manager.py`、`server/app/routers/agent_hub.py`、`ivyea_agent.py`、`_sse.py`、`core/streaming.py`，以及前端 `terminalLive.ts`、`TerminalLivePane.tsx`、`Terminal.tsx` 和 `turnStream.ts` 的真实 session/history/WebSocket/SSE、input/resize、cookie auth、close code、permission/question、reconnect 和 event-to-state 契约；同时复核了 Node `RuntimeService`、`runtime-stream.mjs`、`runtime-jobs.mjs`、server upgrade boundary 与 Phase 15/17 route ownership。结论是 Node 只新增可验证的 `/v1` fixture/native boundary，保留 `/api/terminal/*`、`/api/agent-cli/*`、真实 PTY、IvyeaAgent/Hermes CLI 和 agent console 的 FastAPI sidecar ownership。

本阶段新增 `node/runtime-terminal.mjs`、`node/phase18.test.mjs` 和 `node/phase18-process-probe.mjs`，并接入 `node/runtime.mjs`、`node/server.mjs`、`package.json`：

- `terminal_runtime.sqlite3` 是独立 schema version 1 store，使用 WAL/事务、integrity/schema guard 和脱敏 audit；`terminal_sessions`、`terminal_processes`、`terminal_events`、`terminal_audit` durable 保存 owner/tenant/runtime session、title、fixture adapter/command、cwd、状态、退出码/信号、时间戳、approval、cols/rows、runtime/output limits、preview、result/error 和 process relation。事件先写数据库再通知 subscriber，支持 history replay、SSE resume 和 WebSocket replay；startup 把 running fixture 标成 `orphaned`/`SIGKILL` 并写 `runtime_restart` audit。
- `/v1/terminal/sessions` 及 history/events/process/audit/input/resize/approve/close routes、`/v1/processes` lifecycle routes 和 `POST /v1/cli/parse` 由 RuntimeService 统一做 principal owner/tenant scope；越权 session/process 返回 404。只允许 `fixture.echo`、`fixture.progress`、`fixture.sleep`、`fixture.fail`，cwd 只能 `fixture://workspace`，env 必须为空对象，pid 固定为 0，Node 没有任意 shell、PTY 或 `child_process` 执行路径。
- `TerminalService` 使用 AbortController 和 bounded fixture loop 实现 start/status/stop/kill/restart、approval pause/resume、timeout/cancel、output truncation、maxConcurrent/maxSessions、idle cleanup 和 signal mapping；默认是 4 个并发 process、32 个 sessions、60 秒 runtime、256 KiB output、30 分钟 idle 回收，事件每条最多 32 KiB、每 session 最多 2,000 条。SSE 提供 named event/data、`: connected`/`: heartbeat`、`from=seq` replay 和 bounded queue；WebSocket 实现 RFC6455 handshake、masked client frame parsing、output/exit/error/system/pong、ping/pong、close、backpressure 和 runtime close client cleanup。
- `/v1/cli/parse` 接受 JSONL 或 event array，归一化 text/token/delta/message、tool、permission、question、error、usage、final、cancelled、start，并对 bearer/key/token/password/secret/cookie 等值做 redaction。真实 CLI session route 明确返回 `503 sidecar_required`、`delegation=fastapi_sidecar`；没有为了让测试通过而启动 IvyeaAgent/Hermes、Docker、浏览器、MCP、Feishu、Amazon、领星、ERP、SellerSprite 或生产服务。
- SellerSprite 与 Listing 安全合同保持不变：`SELLERSPRITE_BROWSER_ENABLED=false`，不读 Cookie/localStorage/sessionStorage/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。`Dockerfile.fastapi`、`server/requirements.txt` 和 IvyeaAgent 依赖未删除，真实 `/api` sidecar boundary 未改变。

### Phase 18 验证

| 命令 | 结果 |
|---|---|
| `pnpm run test:phase18` | 已通过；`node/phase18.test.mjs` 6/6，覆盖 terminal lifecycle、owner isolation、durable audit/history、allowlist/cwd/env、approval、timeout/output/concurrency、stop/kill/restart、orphan recovery、CLI redaction、SSE heartbeat/backpressure/`from=seq` resume/idle cleanup、WebSocket handshake/ping/input/resize/close 和 sidecar delegation；随后 `node/phase18-process-probe.mjs` 通过，验证跨进程 reopen、orphan、SSE replay、owner isolation、CLI secret redaction 和 child-process denial。 |
| `pnpm test` | 通过；Node suite `105/105`，包含 server、Phase 12/13/14/15/16/17 和 Phase 18 contracts。 |
| `pnpm run lint` | 通过；`node --check` 覆盖 `runtime-terminal.mjs`、Phase 18 tests/probe、runtime/server 及既有 Node modules。 |
| `pnpm run test:process` | 通过；runtime、knowledge、MCP、business、Phase 12/13/14/15/16/17/18 隔离 child-process probes 全部通过，Phase 18 probe 验证 orphan、SSE replay、owner isolation、redaction 和 child-process denial。 |
| `pnpm run typecheck` | 通过；build 完成后单独重跑 `tsc -b --noEmit`。并行首次运行曾因 build 同时重建 `client/node_modules` 报缺失标准库文件，非代码错误。 |
| `pnpm build` | 通过；完成 client `npm ci`、TypeScript、Vite production build 和 asset prune；保留既有 npm unknown-config、Browserslist、动态/静态 import、chunk size warnings，以及 27 项依赖审计报告（6 low、11 moderate、9 high、1 critical）。 |
| `python3 -m compileall -q server` | 通过；FastAPI 代码未改动。 |
| `git diff --check` | 通过，无空白错误。 |

### Phase 18 限制

Phase 18 是可验证的 Node terminal/process/streaming foundation，不是 FastAPI terminal/PTY/agent console 的等价迁移，也不是完整 IvyeaAgent、Hermes CLI 或全量 Node.js migration。Node 默认不执行真实命令或 child process，真实 PTY/CLI、permission/question chat execution、外部业务 transport、生产写操作和 `/api` routes 仍由 FastAPI sidecar 提供；fixture process 的 pid 固定为 0，不能当作系统进程监控。默认限制是实现内默认值，不新增公开环境变量；持久化部署必须为 `terminal_runtime.sqlite3` 提供可写、支持 SQLite 锁的稳定数据卷。

### Phase 18 提交与 PR 状态

- Phase 18 implementation、tests 和文档的本地提交为 `677d3223137014c666611fdf2139404aad369153`，位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；没有创建新工作区、分支或重复 PR。当前迁移报告状态更新是后续 docs-only 记录，Phase 18 implementation SHA 保持不变。
- 普通 `git push fork kiki905436-gif/mullet` 返回精确错误 `non-fast-forward`；没有 pull 或 force push。随后使用 authenticated Git Database API，以远端旧 head `1e2eced1f6f250ed87ea4798d5047b84a5c6e6e2` 为 parent、远端 tree `2042fb39c5cf8a1c88d68e4c4a24ecc5699cf796` 为 base，创建 Phase 18 tree `b179a924e3d4396f849c07bcdc2fe5254cbb0e05` 和远端 commit `488a50f70c6a0a699b442f929194869576565291`，再以 `force=false` 更新 `refs/heads/kiki905436-gif/mullet`。
- API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`，当前 head SHA 为 `488a50f70c6a0a699b442f929194869576565291`。GitHub check-runs `total_count=0`，`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过；完整 IvyeaAgent/全量 Node.js 迁移仍未完成。

## Phase 12 提交与 PR 状态

- Phase 12 本地实现提交为 `98fd6b43ccf5101e4f01a791b3e49ff660414bf9`，仍在现有 `kiki905436-gif/mullet` 分支和 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 工作区；未创建新工作区、分支或 PR。
- 本机到 GitHub `:443` 的传统 `git push` 不可用，因此使用同一 fork 的 authenticated Git database API 创建远端 Phase 12 镜像提交 `29aa92789490cbaae81d531fc2c51cc36fbcdccc` 并更新 `refs/heads/kiki905436-gif/mullet`；API 读回的 ref 与该远端 SHA 一致，远端树包含本地 Phase 12 全部代码、测试和文档。
- PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 已复核仍为 OPEN，head `kiki905436-gif/mullet`、base `main`，没有创建重复 PR；GitHub 没有 reported checks，不把它记为 CI 通过。源项目和 `lingcod` 均保持 clean，真实 Hermes/IvyeaAgent/SIF/Feishu/relay、外部 provider、生产 MCP、settings probes/actions、autoconfig/remap、`/api/mcp` 和其它未迁移业务仍由 FastAPI sidecar 提供。

## Phase 11 验证

| 命令 | 结果 |
|---|---|
| `pnpm test` | 通过，Node HTTP/unit integration suite `65/65`；新增 capability catalog、LingXing dataset coercion/pagination、source-field preservation、empty result、data-gap、redaction、auth/admin/Origin、owner/session isolation、rate limit、timeout、payload/row/response limits 和 sidecar/write blockers。 |
| `pnpm run lint` | 通过，新增 `business-readonly.mjs` 与 `business-readonly-process-probe.mjs` 均通过 `node --check`，现有 Node modules/test 也通过。 |
| `pnpm run test:process` | 通过，runtime、knowledge、MCP、business 和 business-readonly 五个隔离 child-process probes 全部通过；新 probe 使用临时目录和 fixture-only transport。 |
| `pnpm run test:phase11` | 通过，两个独立 Node 子进程验证 scoped success、opaque query/provenance、rate-limit、foreign session denial、missing fixture fail-closed 和无外部 transport。 |
| `pnpm run typecheck` | 通过，`tsc -b --noEmit`；仅有现有 npm 配置 warning。 |
| `pnpm build` | 通过，完成 client npm ci、TypeScript、Vite production build 和旧 asset prune；仅有现有 Browserslist、动态/静态 import、chunk size、npm 配置 warning 和 27 项依赖审计报告。 |
| `python3 -m compileall -q server` | 通过。 |
| `git diff --check` | 通过。 |

## 提交与 PR 状态

- 本轮 Phase 11 Amazon/LingXing/ERP read-only follow-up 沿用 `mullet` 工作区、`kiki905436-gif/mullet` 分支和现有 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187)，不创建新工作区、分支或重复 PR；Phase 11 implementation/docs commit 为本地 `42b4c3bd052a375ef254cd70ecaf3074d8e343d6`。传统 `git push`/`git ls-remote` 因本机到 `github.com:443` 的网络超时无法完成，已通过同一 fork 的 authenticated Git database API 重建并推进 `refs/heads/kiki905436-gif/mullet`；API 读回的远端 Phase 11 HEAD 为 `194d9241a28ff7a70daa92d0f4bac7a2ea70a813`，它与本地 SHA 不同但包含同一 Phase 11 工作树。
- PR #187 已复核为 OPEN，base 为 `main`，head 为 `kiki905436-gif/mullet`，没有重复 PR；`gh pr checks 187` 返回没有 reported checks，不记为 CI 通过。源项目 `/Users/lijiashuo/projects/IvyeaOps` 仍为 clean `main` / `dfe7db0cb946934bc67c99d6dd198d1cde3da888`，只读参考 `/Users/lijiashuo/orca/workspaces/IvyeaOps/lingcod` 仍为 clean `kiki905436-gif/lingcod` / `210c8a8412fc6b183919b4c822fb3320169f1a76`；Docker daemon、Python pytest 和浏览器/CDP 的环境限制已在上方验证表记录。

## Phase 19 media/exports/file processing 与 desktop/Windows compatibility

Phase 19 继续沿用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、`kiki905436-gif/mullet` 分支和现有 PR #187，未创建新的工作区、分支或重复 PR。实现前复核了 FastAPI `server/app/routers/media.py` 的视频上传/status/frame/source、ffmpeg/300 MB/owner-admin 契约，`assistant_media.py` 的 opaque attachment handle、10 MiB 限制和强制下载，`file_preview.py` 与 `preview.py` 的 text/raw/structured/Office/XLSX/Chrome 预览边界，`listing/export.py` 的 PSD service，`ad_audit_export.py` 的 md/json/xlsx/html/deliverable/brief/pptx/pdf 格式，`insight.py` 的 durable report download，以及 `setup.py`/`setup_service.py` 的 npm/bash/curl/PowerShell/Windows updater/GitHub download 副作用；同时检查了对应的前端 media、文件上传/预览、导出、setup 消费方。结论是 Node 可以安全接管受控 opaque file store、文本/图片头 metadata、有限 native export 和 durable artifact facade，但 ffmpeg、Office/PDF/PSD/report builder、Chrome rendering、真实 setup/update 和桌面执行必须显式 delegation，不能以空文件或空结果假装等价迁移。

本阶段新增并接入：

- `node/media-exports.mjs`：独立 `media_exports.sqlite3` 和 `media-export-files/` root，UUID opaque file/artifact IDs，owner/tenant/session metadata 和管理员跨 owner list；owner hash 子目录、`realpath`/relative containment/父目录 symlink 检查、`O_EXCL` 临时文件、原子 rename、文件 `0600`、目录 `0700`、TTL、rate limit、owner/total quota、脱敏 audit 和 cleanup。上传限制为单文件 10 MiB、请求 16 MiB、每 owner 每分钟 30 次、owner 100 文件/64 MiB、全局 512 MiB；文本 512 KiB、表格 5,000 行/100 列。PNG/JPEG/GIF/WebP/BMP 只读 header metadata；JSON/CSV/TSV/Markdown/HTML 做 bounded text metadata；PDF/PSD/Office/audio/video 保存原件但标记 `sidecar_required`/`fastapi_sidecar` 或 `unsupported`。ZIP 只扫描 central directory，拒绝 unsafe entry、NUL/绝对路径/`..`、超过 1,000 entries、100 MiB uncompressed 或 1,000 倍 compression ratio，不解压。
- `node/runtime.mjs`、`node/server.mjs`、`node/ivyea-compat.mjs`：注册 `/v1/media/capabilities`、upload/list/metadata/status/read/download/delete/cleanup、视频明确 501 sidecar route；`/v1/exports/capabilities|formats`、直接 native export、`/v1/exports/jobs` 以及 job events/cancel/resume 和 opaque artifact read/download；health/manifest 明确 media/export、desktop、business inventory、native/delegated/unsupported 和 `complete=false`。直接下载设置 Range/Content-Range/Content-Length/Accept-Ranges、attachment、octet-stream、nosniff、no-store，不暴露存储路径；export.native 复用 Phase 17 durable job/progress/AbortSignal/cancel 终态。
- `node/desktop-compat.mjs`：`/v1/desktop/*` 和 `/v1/windows/*` capabilities/status/plan-only compatibility facade。所有响应固定 `complete=false`、`plan_only=true`、`executed=false`、`fail_closed=true`、`sidecar_required=true`、`platform_update_supported=false`，关闭 shell/PowerShell/browser/updater/external_network/child_process；plan 的 token/secret/password/cookie/authorization/API key/localStorage/sessionStorage/private-key details 只返回 `[redacted]`，不启动任何桌面、浏览器、Shell、PowerShell、updater、子进程或生产服务。
- `node/phase19.test.mjs`、`node/phase19-process-probe.mjs` 和 `node/fixtures/phase19-*`：文本、JSON、CSV、Markdown、HTML、无效 XLSX 和媒体 header fixtures，覆盖损坏/超大/恶意路径/ZIP bomb/symlink/MIME/权限/owner-session/导出分页列定义/BOM/脱敏/取消/超时/清理/配额/进度/desktop capability/secret redaction/child-process denial；process probe 用两个隔离 Node 子进程验证持久化、owner isolation、cleanup 和 no-marker fail-closed。
- `docs/decisions/0108-node-phase-nineteen-media-exports-desktop-boundary.md`、README、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、`CHANGELOG.md` 和本报告：记录独立存储、限制、native/delegated boundary、桌面 plan-only 和未完成迁移边界。

Node 原生导出只覆盖 `csv`、`json`、`md`/`markdown`、`html`，支持 `columns`、`page`、`page_size`、UTF-8 BOM、RFC4180 CSV escaping、Markdown pipe/newline escaping、HTML escaping、递归敏感字段脱敏、5,000 行/100 列/10 MiB 输出限制；`xlsx`、`pdf`、`pptx`、`psd`、`deliverable`、`brief`、复杂 Office/PDF/PSD parsing、ffmpeg 音视频、thumbnail 和 Chrome report rendering 明确 `503 sidecar_required`/unsupported。Amazon/LingXing/ERP 只保留 fixture-only read，真实 transport 继续 FastAPI；Feishu/SIF 为 status/delegated；SellerSprite 固定 `browser_enabled=false`、`credential_access=false`、`api_proxy=false`，不读 Cookie/localStorage/sessionStorage/token，不代理 API；Listing publish 固定 `publish_execution_enabled=false`，不调用 `product/publish`，ERP evidence 仍是 `candidate_only_preview`。本阶段不删除 `Dockerfile.fastapi`、`server/requirements.txt`、Python dependencies 或 IvyeaAgent。

### Phase 19 验证

| 命令 | 结果 |
|---|---|
| `pnpm run test:phase19` | 通过；Phase 19 focused suite `6/6`，覆盖 media lifecycle/security/delegation、native exports、durable artifact/progress/cancel、desktop/Windows plan-only；`phase19-process-probe` 输出 `persistence=true`、`owner_isolation=true`、`cleanup=true`、`desktop_fail_closed=true`、`child_process=disabled`。 |
| `pnpm test` | 通过；Node suite `111/111`，包含 server、Phase 12–19 contracts。 |
| `pnpm run lint` | 通过；`node --check` 覆盖 `media-exports.mjs`、`desktop-compat.mjs`、Phase 19 tests/probe、runtime/server 和既有 Node modules。 |
| `pnpm run test:process` | 通过；既有 runtime/knowledge/MCP/business/Phase 12–18 probes 与 Phase 19 process probe 全部通过；未启动任意真实 child-process workload。 |
| `pnpm run typecheck` | 通过；client `tsc -b --noEmit` 完成。 |
| `pnpm build` | 通过；`npm --prefix client ci`、TypeScript、Vite production build 和 asset prune 完成。仅有既有 npm unknown-config warnings、27 项依赖审计报告（6 low、11 moderate、9 high、1 critical）、旧 Browserslist、dynamic/static import 和 chunk >500 kB warnings。 |
| `python3 -m compileall -q server` | 通过；本阶段未修改 FastAPI Python 源码。 |
| `git diff --check` | 通过；无空白错误。 |

所有 Phase 19 tests/probes 和 full verification 使用临时目录、deterministic fixture/mock、localhost HTTP 与受控本地 Node child process，不联网、不启动真实 IvyeaAgent/Hermes/MCP/Feishu/Amazon/LingXing/ERP/SellerSprite/Docker/browser，不执行生产写操作。Node-only runtime 的 overall `complete=false` 保持不变；Phase 19 是 media/export/file-security/desktop compatibility slice，不是完整 IvyeaAgent 或全量 Node.js 迁移。需要真实视频/音频、Office/PDF/PSD/report/thumbnail、setup/update、Windows/macOS desktop、业务 transport 或写操作时，仍必须运行受保护的 FastAPI sidecar，并为 `media_exports.sqlite3` 与 `media-export-files/` 提供持久化卷。

### Phase 19 提交与 PR 状态

- Phase 19 implementation、tests 和文档的本地提交为 `e3b98351e1c16a5985e2d155ce2d5f30452b4688`，位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；未创建新的工作区、分支或重复 PR。
- 普通 `git push fork kiki905436-gif/mullet` 精确返回 `non-fast-forward`，没有 pull 或 force push。随后使用 authenticated Git Database API，以远端原 head `92fed24b0d5d1d821245a9d032a9a1b8e53b9254` 为 parent、远端 tree `cba40626f2a97f0a3b21ba67370583986e131a95` 为 `base_tree`，创建远端 Phase 19 implementation commit `5dd7f191700b8237371f266e32b1446b927a1d6d`，并以 `force=false` 更新同一 `refs/heads/kiki905436-gif/mullet`；ref readback 与该 SHA 一致。
- API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`，head SHA 为 `5dd7f191700b8237371f266e32b1446b927a1d6d`。GitHub check-runs `total_count=0`，`gh pr checks 187` 返回 `no checks reported`，因此不记为 CI 通过；完整 IvyeaAgent/全量 Node.js 迁移仍未完成，Phase 19 的 overall `complete=false` 保持不变。

## Phase 20 settings side effects、relay/autoconfig/remap 与 Feishu/Amazon compatibility

Phase 20 继续沿用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、`kiki905436-gif/mullet` 分支和现有 PR #187，没有创建新的工作区、分支或重复 PR。实现前复核了 FastAPI `settings_center.py`、`ivyea_agent.py`、`custom_source_autoconfig.py`、connections/source-health 路由，以及 Node Phase 4b/12/15 facade、`settings.ts`、`dataSources.ts`、`ConnectionCenter.tsx`、`CustomDataSources.tsx`、`AmazonSection.tsx` 和 `FeishuSection.tsx` 的真实契约。结论是 Node 可以提供可恢复的本地 effect ledger、状态/capability facade 和显式 fixture 适配，但 Hermes/IvyeaAgent/SIF/Feishu/Amazon/LingXing 的真实配置副作用、service control、认证/OAuth、connections deep health 和 MCP transport 仍必须由 FastAPI sidecar 执行，不能用本地响应伪造成功。

本阶段新增并接入：

- `node/settings-side-effects.mjs`：把 ledger schema 从 1 升到 2；旧数据库只增加 `settings_json` 并更新 `PRAGMA user_version`，future schema fail closed。计划持久化已脱敏 settings context，custom data-source nested auth/header 只保留 `value_set`/`headers_set` 元数据；adapter apply/rollback 只收到 redacted values、changed keys、plan/owner/source。action registry 扩展为 Hermes、IvyeaAgent model、SIF、Feishu、custom-source relay、Amazon、LingXing 七项，默认 `fastapi_sidecar`；混合结果保留 `partial`/`partial_failed`，rollback 只报告真实 fixture adapter 结果。
- `node/settings.mjs`、`node/runtime.mjs`、`node/ivyea-compat.mjs`：新增管理员 `/api/settings/effects/capabilities`，并在 health/bootstrap/manifest 报告 schema、action boundary、adapter status 和 `real_side_effects=false`。公开 manifest 隐藏 dependency 名称，保留 `compatibility_version=15.0.0` 与 `complete=false`；Feishu/Amazon service/config/auth routes 继续复用 Node auth、Origin/CSRF、admin、owner/session isolation，不重复保存或泄露 secrets。
- `node/data-source-routes.mjs`、`node/server.mjs`、`node/backup.mjs`：relay save/delete 继续写本地 AES-GCM registry 并记录 `data_sources.sync_relay`，默认 `fastapi_sidecar` 且 `writes_external_config=false`，不调用 `mcp-relay` 或写用户配置。autoconfig/remap 无 backend 时明确返回 HTTP 503 `sidecar_required`/`delegation=fastapi_sidecar`/`external_network=false`/hint；有 backend 时保留既有 proxy forwarding；只有显式 `dataSourceAdapters` fixture 才执行 bounded local adapter，并在输出前再次 validate/redact；backup registry 接受 settings ledger schema 2。
- `node/phase20.test.mjs`、`node/phase20-process-probe.mjs`：focused tests 覆盖 v1 migration、settings/custom-source redaction、partial/rollback、idempotency、owner isolation、Origin/admin、capability reporting、Amazon/LingXing delegation、relay/autoconfig/remap、backup schema 和 SellerSprite/Listing safety；跨进程 probe 覆盖 persistence、migration、relay state、idempotent replay 和 secret redaction。所有 fixture/mock 只使用临时目录和 localhost，不启动真实 agent、Hermes、MCP、Feishu、Amazon、LingXing、ERP、SellerSprite、browser、Shell、PowerShell 或生产服务。
- `docs/decisions/0109-node-phase-twenty-settings-effects-relay-autoconfig-boundary.md`、README、`CHANGELOG.md`、`docs/CONFIG.md` 和 `docs/deploy/skg-ai.md`：记录 schema 2、动作和状态语义、脱敏/锁/幂等/回滚、sidecar/fixture boundary、no-network default、部署持久化要求和未完成迁移限制。

### Phase 20 验证

本阶段验证结果如下，全部使用临时数据目录、SQLite fixture、mock adapter 和 localhost-only probe，未触发真实外部网络或生产写操作：

| 命令 | 结果 |
|---|---|
| `node --test node/server.test.mjs` | 通过，server regression `66/66`；autoconfig/remap forwarding 与无 sidecar `503` diagnostic 均通过。 |
| `pnpm run test:phase20` | 通过，focused suite `6/6`；process probe 输出 `persistence=true`、`migration=true`、`owner_isolation=true`、`idempotency=true`、`relay_state=true`、`redaction=true`、`child_process=probe_only`、`external_network=false`。 |
| `pnpm test` | 通过，Node full suite `117/117`。 |
| `pnpm run lint` | 通过，Phase 20 modules/tests/probe 与既有 Node modules 全部 `node --check`。 |
| `pnpm run test:process` | 通过，runtime/knowledge/MCP/business/Phase 12–20 process probes 全部通过；真实 child-process workload 未启动。 |
| `pnpm run typecheck` | 通过，client `tsc -b --noEmit`。 |
| `pnpm build` | 通过，client npm ci、TypeScript、Vite production build 和 asset prune 完成；保留既有 npm audit 27 项、旧 Browserslist、chunk size 和 dynamic/static import warnings。 |
| `python3 -m compileall -q server` | 通过；本阶段未修改 FastAPI Python 源码。 |
| `git diff --check` | 通过。 |

GitHub PR checks 当前没有 reported checks，因此不把它写成 CI 通过；本地验证仍保持 offline/fixture-only。

### Phase 20 提交与 PR 状态

- Phase 20 implementation、tests 和文档的本地提交为 `ad426c5`（完整 SHA 在提交历史中），位于 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` 的 `kiki905436-gif/mullet` 分支；未创建新的工作区、分支或重复 PR。
- 普通 `git push fork kiki905436-gif/mullet` 返回 `non-fast-forward`，没有 pull 或 force push。随后使用 authenticated Git Database API，以远端 parent `440c34d9100012cfb2f4312d94178cce4cb789f6`、远端 tree `ebfb9f3a3006c3cb6f7040f2fb8120582a3f0b4a` 创建 Phase 20 implementation commit `fa7c1972bee34aa5414c4c5a0a39d10caf5cc602`，并以 `force=false` 更新同一 `refs/heads/kiki905436-gif/mullet`；ref readback 与该 SHA 一致。
- implementation 之后的迁移报告本地 docs-sync 提交为 `961c86f`，并以远端 implementation `fa7c1972bee34aa5414c4c5a0a39d10caf5cc602` 为 parent 创建远端 docs-sync commit `6f43bf22c530351a8204cc7f883958e24a162402`；同样使用 `force=false` 更新并读回该 ref。
- API readback 确认 PR [#187](https://github.com/Hector-xue/IvyeaOps/pull/187) 仍为 `OPEN`，base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`，head SHA 为 `fa7c1972bee34aa5414c4c5a0a39d10caf5cc602`。GitHub check-runs `total_count=0`、`gh pr checks 187` 没有 reported checks，因此不记为 CI 通过；完整 IvyeaAgent/全量 Node.js 迁移仍未完成，Phase 20 overall `complete=false` 保持不变。

### Phase 20 限制

Node 不实现真实 Hermes reload/config write、IvyeaAgent service/auth/configure、SIF scheduling、Feishu bridge、Amazon SP-API/Ads、LingXing OpenAPI/MCP、connections deep health、external MCP 或生产 relay。Amazon/LingXing/ERP 仍是只读 fixture/provenance/query/data-gap；`SELLERSPRITE_BROWSER_ENABLED=false`，不读 Cookie/localStorage/sessionStorage/token、不启用插件、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。本阶段只增加可恢复兼容边界，overall `complete=false` 保持，不宣称完整 IvyeaAgent 或全量 Node.js migration；需要真实业务时继续保留受保护的 FastAPI sidecar、Dockerfile、Python requirements 和 IvyeaAgent dependencies。

## Phase 21 business API aliases、只读 catalog 与 IvyeaAgent compatibility boundary

Phase 21 继续复用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、`kiki905436-gif/mullet` 和现有 PR #187，没有创建新的 workspace、branch 或 PR。实现前复核了 Amazon、LingXing、cockpit、insight、market、playbook、home、ASIN、MCP 的 FastAPI routers/services 与前端 clients，确认 history/home 需要 raw array body，audit/dashboard/catalog 需要 object wrapper，research/generate/report pipeline 仍是 SSE/后台任务或外部 transport；因此本阶段只选 bounded read/catalog/status/cache slice，不模拟真实业务成功。

### Phase 21 实现

- `node/business-readonly.mjs`：扩展同一 `BusinessReadonlyAdapter` route registry，新增 `lingxing.audit`、`lingxing.dashboard`、`insight.kinds`、`insight.options`、`market.history`、`playbook.history`、`home.watch`、`home.watch_snapshots`、`home.alerts`、`amazon.audit.runners`、`amazon.audit.sources`、`amazon.listing.demo`，并支持 object/array required shape 与 item fields。数组成功 body 保持原数组，通过 `x-ivyea-query-id`、`x-ivyea-runtime=node-native`、`x-ivyea-provenance` headers 传 metadata。
- `node/runtime.mjs`、`node/server.mjs`：`/api` aliases 只有在 runtime 显式注入 `businessFixtures` 或 `businessTransport` 时才由 Node 拦截；无 fixture 时保留 FastAPI proxy 或 `503 sidecar_required`。显式 `x-ivyea-session` 优先，否则以认证 principal 的 tenant/owner 生成稳定 `api-<sha256>` session key；同一 adapter 继续执行 Origin/admin、scope、normalization、limits、redaction、audit、query/provenance 和 data-gap。
- `node/ivyea-business-tools.mjs`：MCP registry 增加同一 bounded read capabilities 与 query schemas；数组 result 不再对象展开索引，改为显式 `{items,count,response_kind,http_status,query_id?,provenance?}`，LingXing audit/dashboard 保持 admin-only。
- `node/ivyea-compat.mjs`：health/bootstrap/manifest 增加 `business_api_readonly_aliases`、`business_api_fixture_only`、fixture readonly route inventory 和 report/insight/market/playbook sidecar route groups，`business_writes=false` 与 `complete=false` 保持。
- `node/phase21.test.mjs`、`node/phase21-process-probe.mjs`、`package.json`：新增 focused HTTP/MCP/security suite 与两个隔离 child-process server probe，覆盖 array/object contract、headers、principal-derived session、owner/session/admin isolation、wrong method、shape/size failure、secret redaction、MCP wrapper 和 no-fixture sidecar fallback，并接入 `test`、`lint`、`test:process`、`test:phase21`。
- `README.md`、`CHANGELOG.md`、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、`docs/decisions/README.md`、`docs/decisions/0110-node-phase-twenty-one-business-api-aliases-and-readonly-contracts.md`：记录 fixture-only API alias、raw array/header metadata、principal-derived session、MCP read tools、部署持久化与 sidecar/write/SSE boundary。

### Phase 21 native / fixture-only / delegated inventory

| 范围 | Phase 21 状态 | 证据/限制 |
|---|---|---|
| LingXing audit/dashboard、insight kinds/options、market/playbook history、home watch/snapshots/alerts | `fixture-only` Node read aliases | 只接受显式 fixture transport；复用 `/v1` registry shape、scope、limits、redaction、query/provenance/data-gap；LingXing audit/dashboard 需要 admin。 |
| Amazon audit runners/sources、listing demo、既有 ASIN/store/cockpit readonly aliases | `fixture-only` Node read/catalog | 只读 catalog/status/demo；不启动 audit，不调用 SP-API/Ads/OpenAPI，也不执行 Listing publish。 |
| MCP business read tools | `native registry + fixture-only adapter` | 同一 schemas/approval/scope/audit；array result 用 `items/count/response_kind`，缺 fixture 仍 sidecar/data-gap。 |
| `/api` alias without explicit business fixture | `delegated` / `sidecar_required` | Node 不拦截；有 backend 走 FastAPI proxy，无 backend 返回明确 503，不能把 sidecar data 描述为 Node native。 |
| reports/insight generation/download、market research、playbook generate SSE、home pulses/backfills | `delegated` / `unsupported` | 仍由 FastAPI/后台 pipeline 负责；Phase 21 没有本地 fixture SSE 或假报告。 |
| Amazon/LingXing/ERP/Feishu/SIF real transport、probe/optimizer/automation/operate、库存/订单/调价/发布和其它 writes | `delegated` / `fail-closed` | 不启动真实外部服务，不读取 SellerSprite credentials，不调用 `product/publish`。 |
| IvyeaAgent 未等价迁移的 `/v1/*` compatibility paths | `delegated` / `unsupported` / `sidecar_required` | bootstrap/manifest 继续报告 route groups 和 `complete=false`；chat/session/stream/permission/question/cancel/rewind、skills/files、model/provider、retrieval/knowledge/memory、auth/config/service control 未被伪装为完整替换。 |

### Phase 21 验证

已完成的 focused 验证：

| 命令 | 结果 |
|---|---|
| `node --test node/phase21.test.mjs` | 通过，`6/6`；覆盖 API alias contracts、security/data-gap、health/manifest、MCP definitions/wrapping、no-fixture sidecar/write safety。 |
| `pnpm run test:phase21` | 通过；focused `6/6`，process probe 输出 `phase21-process-probe: passed; isolated children used offline fixture transport only`。 |
| `pnpm run lint` | 通过；新增 modules/tests/probe 与既有 Node modules 均 `node --check`。 |
| `git diff --check` | 通过；实现阶段无 whitespace error。 |

完整验证已完成，全部 Node/fixture 检查保持 offline、localhost-only 和临时目录：

| 命令/检查 | 结果 |
|---|---|
| `pnpm test` | 通过，Node full suite `123/123`，包含 server regression、Phase 12–20 与 Phase 21 focused tests。 |
| `pnpm run test:process` | 通过；runtime/knowledge/MCP/business/Phase 12–20/Phase 21 probes 全部通过，Phase 21 输出 `isolated children used offline fixture transport only`。 |
| `pnpm run lint` | 通过；既有 Node modules、Phase 21 tests/probe 和 runtime/server 全部 `node --check`。 |
| `pnpm run typecheck` | 通过；client `tsc -b --noEmit`。 |
| `pnpm build` | 通过；client npm ci、TypeScript、Vite production build 和 asset prune 完成。保留既有 npm unknown-config warnings、27 项依赖审计（6 low、11 moderate、9 high、1 critical）、旧 Browserslist、dynamic/static import 与 chunk >500 kB warnings。 |
| `python3 -m compileall -q server` | 通过；Phase 21 未修改 Python 源码。 |
| `git diff --check` | 通过。 |
| localhost health/bootstrap/manifest probe | 通过；临时 `AuthService` + Node server 返回 HTTP `200/200/200`，health capability `business_api_fixture_only=true`，bootstrap/manifest `complete=false`，fixture route inventory 可读。 |
| `pytest` | 未运行成功：本机 Python 3.14 环境没有安装 `pytest` 模块（`No module named pytest`），不记为通过。 |
| Docker | 未运行成功：Docker CLI 可用但 daemon `/_ping` 返回 HTTP `500`，`docker info` 同样返回 API `500`，不记为镜像验证通过。 |
| browser E2E | 未运行：PATH 中没有 `google-chrome` 或 `chromium`；本机只有 macOS Chrome.app，既有尝试以 CDP socket closed 结束，因此不伪报浏览器通过。 |
| GitHub checks | 未通过/未报告：PR #187 `gh pr checks` 返回 `no checks reported`，API `check-runs.total_count=0`。 |

源项目 `/Users/lijiashuo/projects/IvyeaOps` readback 仍为 clean `main`，HEAD `dfe7db0cb946934bc67c99d6dd198d1cde3da888`；Phase 21 本地 implementation commit 为 `fcc4711eb70a9dbf7d5caf0ce50a1b6f6ff93231`，仍在既有 `kiki905436-gif/mullet` 分支，未创建新 workspace/branch/PR。普通 push 因 non-fast-forward 被拒绝后，按既定 Git Database API fallback 以远端 parent `d22d6b9eb750774e27b53ed8aab13d233875dbf6`、远端 tree `b76564a9d67153731a6b7fcffa944ff1d461c447` 为基准创建远端 Phase 21 implementation commit `e0e4c8238b0c1c025bca687e5b241e4008b46e73`，并以 `force=false` 更新同一 ref；API readback 的 commit tree 为 `da12d7b212411d2ab45564370611096463c09c68`。PR #187 readback 仍为 `OPEN`、base `main`、head `kiki905436-gif/mullet`，checks total `0`；没有创建新 PR，也没有 pull/force push。

### Phase 21 限制

Phase 21 默认 offline/fixture/mock/no-network。不会启动真实 IvyeaAgent、Hermes、DeepSeek/OpenAI、Amazon、LingXing、ERP、Feishu、SIF、MCP、SellerSprite、浏览器、Shell、PowerShell、Docker production workload 或桌面服务；`SELLERSPRITE_BROWSER_ENABLED=false` 继续禁止 Cookie/localStorage/sessionStorage/token、插件和 SellerSprite API proxy；`LISTING_PUBLISH_EXECUTION_ENABLED=false` 继续禁止 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。本阶段不删除 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent dependencies 或 sidecar routes，overall `complete=false` 保持；真实外部 transport、SSE pipeline、报告生成/下载、业务写操作和未等价的 IvyeaAgent `/v1/*` 仍需要受保护的 FastAPI sidecar 或明确 unsupported/delegated response。

## Phase 22 Insight fixture job lifecycle 与报告边界

Phase 22 继续复用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、`kiki905436-gif/mullet` 和 PR #187，没有创建新的 workspace、branch 或 PR。实现前复核了 `server/app/routers/insight.py`、`server/app/services/insight/jobs.py`、`server/app/services/insight/doc.py` 以及 `client/src/api/insight.ts` / `JobView.tsx`，确认 consumer contract 要求裸 `InsightJobMeta` create、裸 history array、`done` 终态、cancel/delete `{ok}`、四类 download，以及可持续读取的 job progress。真实 report sources、AI synthesis、market research/playbook pipeline 和外部 provider 仍不具备离线可等价运行条件，因此本阶段选择显式 fixture-only lifecycle，而不是伪造真实报告或 research SSE。

### Phase 22 实现

- `node/insight-fixtures.mjs`：新增 catalog normalization、module access check、bounded params/doc/download validation、FastAPI-compatible meta/detail mapping、fixture result provenance/data-gap、HTML/Markdown/JSON renderer 和 explicit XLSX bytes boundary；注册内部 `fixture.insight` job adapter。
- `node/runtime-jobs.mjs`：补齐 terminal run delete policy、`run_deleted` audit 和 SSE custom headers；replay 已到终态时清理 listener，避免断线恢复泄漏。
- `node/runtime.mjs`、`node/server.mjs`、`node/ivyea-compat.mjs`：显式注入 `insightFixtures` 后接管 `/api`/`/v1` Insight lifecycle，复用 principal/Origin/CSRF/job scope，映射 `succeeded` 为 `done`，通过 headers 传 query/provenance，并在 health/bootstrap/manifest 声明 fixture-only、SSE replay 和 real transport=false；没有注入时继续既有 FastAPI proxy/503。
- `node/phase22.test.mjs`、`node/phase22-process-probe.mjs`、`package.json`：新增 focused/negative security suite 和隔离 child-process probe，覆盖 exact shapes、idempotency、redaction、progress/failure/cancel/resume、persistent replay、download MIME、XLSX absence/explicit bytes、delete、CSRF、owner isolation、bounds、wrong methods、no-fixture sidecar fallback、`complete=false` 和 external transport disabled。
- `README.md`、`CHANGELOG.md`、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、`docs/decisions/README.md`、`docs/decisions/0111-node-phase-twenty-two-insight-fixture-job-lifecycle-boundary.md`：记录构造注入边界、FastAPI consumer shapes、durable event replay、download/XLSX 限制、真实 report/research/transport delegation 和 `complete=false`。

### Phase 22 native / fixture-only / delegated inventory

| 范围 | Phase 22 状态 | 证据/限制 |
|---|---|---|
| Insight kinds/options/estimate、job create/list/detail、cancel/delete/resume、progress SSE replay | `fixture-only` Node native facade | 仅显式 `insightFixtures` 注入；复用 `fixture.insight` + `background_jobs.sqlite3`，保留 owner/tenant/session、幂等、审计、取消和终态映射。 |
| HTML/Markdown/JSON Insight downloads | `fixture-only` bounded renderer | 只从已校验、脱敏 fixture doc 渲染，带 `node-native` provenance；不代表真实 report data freshness。 |
| XLSX Insight download | `fixture-only` only with explicit bytes / `sidecar_required` | fixture 未给 bytes 时明确 503，不生成合成 Office 文件；真实 XLSX builder 仍 sidecar-owned。 |
| Real report/provider generation and Insight external transport | `delegated` / `sidecar_required` | 不调用真实 IvyeaAgent、DeepSeek/OpenAI、Amazon、LingXing、ERP 或 MCP；无 fixture 时保持 FastAPI proxy/503。 |
| Market research / playbook generate SSE and home/business pipelines | `delegated` / `unsupported` | 仍依赖 report_sources、Sorftime/MCP/provider、AI synthesis 或外部业务 transport，本阶段不伪造 SSE。 |
| Amazon/LingXing/ERP/Feishu/SIF real transport, ads/inventory/orders/profit writes, SellerSprite and Listing publish | `delegated` / `fail-closed` | 继续 fixture-only read/data-gap；`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、ERP evidence 仅 `candidate_only_preview`。 |
| IvyeaAgent compatibility gaps, CLI/PTY/media/desktop/MCP production paths | `delegated` / `unsupported` / `sidecar_required` | chat/session/stream/permission/question/cancel/rewind、skills/files、model/provider、retrieval/knowledge/memory、auth/config/service control and real process/media/desktop ownership remain explicitly bounded; bootstrap/manifest stay `complete=false`. |

### Phase 22 验证

全部验证继续使用临时目录、deterministic fixture/mock、localhost HTTP 和受控 Node child process；没有调用真实外部服务。

| 命令/检查 | 结果 |
|---|---|
| `pnpm run test:phase22` | 通过；focused `4/4`，`phase22-process-probe` 通过，覆盖 lifecycle、replay、bounds、CSRF、owner isolation、downloads、XLSX boundary 和 no-fixture fallback。 |
| `pnpm test` | 通过，最终重跑 Node full suite `127/127`；首次与其它重任务并行时既有 Phase 19 cancellation test 出现一次时序竞态（`succeeded` vs `cancelled`），单独重跑 Phase 19 为 `6/6`，随后完整命令稳定通过。 |
| `pnpm run test:process` | 通过；runtime/knowledge/MCP/business/Phase 12–22 probes 全部通过，Phase 22 输出 `isolated children used offline insight fixtures only`。 |
| `pnpm run lint` | 通过；包括 `insight-fixtures.mjs`、focused test/probe、runtime/server 和既有 Node modules 的 `node --check`。 |
| `pnpm run typecheck` | 通过；client `tsc -b --noEmit`。 |
| `pnpm build` | 通过；client npm ci、TypeScript、Vite production build 和 asset prune 完成。保留既有 npm unknown-config warnings、27 项依赖审计（6 low、11 moderate、9 high、1 critical）、旧 Browserslist、dynamic/static import 与 chunk >500 kB warnings。 |
| `python3 -m compileall -q server` | 通过；Phase 22 未修改 Python 源码。 |
| `git diff --check` | 通过。 |
| localhost health/bootstrap/manifest/process probe | 通过；临时 Node server 的 `/api/health`、`/v1/system/bootstrap`、`/v1/manifest`、`/v1/health` 均为 HTTP `200`，fixture job capability 为 true，`insight_external_transport=false`，`complete=false`；Phase 22 child-process probe 也通过。 |
| `pytest` | 未运行成功：本机 Python 3.14 环境没有安装 `pytest` 模块（`No module named pytest`），不记为通过。 |
| Docker | 未运行成功：Docker CLI 可用但 daemon 的 `/v1.54/info` 请求返回 HTTP `500`；此前 `/_ping` 也返回 HTTP `500`，不记为镜像验证通过。 |
| browser E2E | 未运行：PATH 中没有 `google-chrome` 或 `chromium`；本机 macOS Chrome 的既有尝试以 `CDP socket closed` 结束，因此不伪报浏览器通过。 |
| GitHub checks | 未通过/未报告：`gh pr checks 187` 返回 `no checks reported`，PR API `statusCheckRollup` 为空，check-runs `total_count=0`。 |

### Phase 22 限制与同步状态

Phase 22 只新增显式 fixture 注入的 Insight lifecycle，不改变真实报告、provider、研究 SSE、Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作、SellerSprite、CLI/PTY、media/desktop 或 IvyeaAgent 未迁移 `/v1/*` 的 ownership。`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、ERP listing evidence `candidate_only_preview` 和整体 `complete=false` 保持；不删除 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent dependencies 或 sidecar routes。Phase 22 本地 implementation commit 为 `948589dba031b30c36c8070e7a008fa9c191af5`；普通 push 因 non-fast-forward 被拒绝后，已以远端 parent `c79ffa2b9e5e0975faff24b026058e09f24af3b2` 和远端 tree 为基准，通过 Git Database API 创建同步 commit `45b935cc34a8e917ee6f0c1e379ebd74a79f7f7f`，并以 `force=false` 更新既有 `kiki905436-gif/mullet` ref。事项 138 仍不标记 Done。

## Phase 23 market/playbook/Home fixture lifecycle 与报告边界

Phase 23 继续复用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、现有 `kiki905436-gif/mullet` 分支和 PR #187，没有创建新的 workspace、branch 或 PR。开始前复核了 Phase 22 `InsightFixtureService`、`BackgroundJobService`/`background_jobs.sqlite3`、`server/app/routers/market.py`、`home.py`、`playbook.py` 以及 `client/src/api/market.ts`、`home.ts`、`playbook.ts`，确认 market/playbook direct POST 必须是 data-only SSE，Home pulse/category/category-result/market-series/keyword-pulse 有各自固定 structured shapes，history/home arrays 不能混入 metadata 字段。真实 report/provider/data-source transport 仍不具备离线等价条件，因此本阶段选择显式 fixture-only slices，并保留 FastAPI sidecar ownership。

### Phase 23 实现

- `node/phase23-fixtures.mjs`：新增显式 market/playbook/Home fixture facade，校验 bounded request/result/event、固定 provenance/data-gap、source/provider normalization、history raw-array/header metadata、market pulse 和 Home structured reads；fixture job 使用 `fixture.market.research`、`fixture.playbook.generate`，不冒充 Amazon/LingXing/ERP/Feishu/SIF/MCP 或真实 report source。
- `node/runtime-jobs.mjs`：`BackgroundJobService.subscribe` 增加可选 data-only SSE encoder；默认 generic named-event replay 保持不变，custom formatter 跳过内部不属于原 union 的 event 但推进 cursor，并在 terminal event 后关闭连接。
- `node/runtime.mjs`、`node/server.mjs`、`node/ivyea-compat.mjs`：显式注入 `marketFixtures`、`playbookFixtures`、`homeFixtures` 后接管对应 `/api`/`/v1` paths；无 fixture 的 direct `/v1` 返回 `503 sidecar_required`，`/api` 保持既有 proxy fallback；health/bootstrap/manifest 增加 fixture capability metadata 并继续 `external_transport=false`、`complete=false`。
- market/playbook jobs 复用 durable definitions/runs/events/audit，支持 idempotency、progress、replay/resume、cancel、timeout、failure classification、redaction、Origin/CSRF、owner/tenant/session isolation；direct stream 保持 `phase/progress/attempt/source/crosscheck/token/warn/error/done` data-only event union。
- `node/phase23.test.mjs`、`node/phase23-process-probe.mjs`、`package.json`：新增 focused/negative security tests 和隔离 child-process probe，覆盖 exact consumer shapes、fixture provenance/data gap、SSE union/no named event、durable replay、idempotency、cancel/resume、timeout/failure、audit、owner/session isolation、bounds、wrong methods、download limits、no-fixture 503 和 capability metadata。

### Phase 23 inventory / data gaps

| 范围 | Phase 23 状态 | 证据/限制 |
|---|---|---|
| Market history/research/pulse/jobs/events/cancel/resume/download | `fixture-only` Node native facade | 仅显式 `marketFixtures`；research direct stream 是 data-only SSE，job 使用 `background_jobs.sqlite3`，结果带 `source=node_phase23_fixture`、`fixture=true`、`external_transport=false`、`data_gap.code=fixture_only`。 |
| Playbook history/generate/jobs/events/cancel/resume/download | `fixture-only` Node native facade | 仅显式 `playbookFixtures`；保留 `PlaybookReq` 字段和原 data-only event union，不能代表真实 provider/source/AI recommendation。 |
| Home pulse/category/category-result/market-series/keyword-pulse | `fixture-only` bounded structured reads | 仅显式 `homeFixtures`；保留现有字段和 methods，watch mutation、backfill、keyword extends/live pulls 继续 sidecar-owned。 |
| Generic report export/download/status/result-index outside the Insight fixture | `delegated` / `unsupported` / `sidecar_required` | Phase 23 未新增通用真实 report builder；XLSX/PDF/PPTX 无显式 sidecar artifact 时返回 503，不合成伪文件。 |
| IvyeaAgent `/v1/*` compatibility | `partial native` + `delegated` | 复核 chat/stream/sessions/interrupt/cancel/rewind/branch/replay、skills/files、retrieval/knowledge/memory、model/provider、auth/config/service-control；安全等价的既有 Node slices 保持，真实 provider、service control、完整 remote governance 和未迁移路径继续 sidecar/unsupported/503，不静默删除。 |
| Feishu/SIF、Amazon/LingXing/ERP readonly/transport | `delegated` / `fixture-only read` / `fail-closed` | 既有 readonly facade 只接受显式 fixture；真实 transport、probe/operate/automation、库存/订单/广告/利润写入和 Feishu/SIF actions 继续 FastAPI sidecar。 |
| SellerSprite / Listing / CLI / PTY / media / desktop | `disabled` / `candidate_only` / `delegated` | `SELLERSPRITE_BROWSER_ENABLED=false`、不读 browser storage/Cookie/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP evidence 仍 `candidate_only_preview`；真实 CLI/PTY/media/desktop 未宣称迁移。 |

### Phase 23 验证

全部 Node 验证使用临时目录、deterministic fixtures/mock、localhost HTTP 和 isolated child process；没有调用真实 IvyeaAgent、Hermes、DeepSeek/OpenAI、Amazon、LingXing、ERP、Feishu、SIF、MCP、SellerSprite、浏览器、Shell 或生产服务。

| 命令/检查 | 结果 |
|---|---|
| `node --test node/phase23.test.mjs` | 通过，focused `3/3`；覆盖 market/playbook/Home contract、data-only SSE、durable lifecycle、安全隔离和 no-fixture boundary。 |
| `node node/phase23-process-probe.mjs` | 通过；`phase23-process-probe: passed; isolated children used offline fixtures only`，覆盖重启 detail/replay、direct stream、Home reads、capability 和 no-fixture 503。 |
| `pnpm test` | 通过，最终 Node full suite `130/130`。 |
| `pnpm run test:process` | 通过；既有 runtime/knowledge/MCP/business/Phase 12–22 probes 与 Phase 23 probe 全部通过。 |
| `pnpm run lint` | 通过；新增 fixtures/tests/probe、runtime/server 均 `node --check`。 |
| `pnpm run typecheck` | 通过；client `tsc -b --noEmit`。 |
| `pnpm build` | 通过；保留既有 npm unknown-config warnings、27 项依赖审计（6 low、11 moderate、9 high、1 critical）、旧 Browserslist、Vite dynamic/static import 与 chunk >500 kB warnings。 |
| `python3 -m compileall -q server` | 通过；Phase 23 未修改 Python 源码。 |
| `git diff --check` | 通过。 |
| localhost health/bootstrap/manifest/process probe | 通过；临时 `createServer({auth:false,dataDir})` HTTP probe 验证 `/api/health`、`/v1/system/bootstrap`、`/v1/manifest`、`/v1/health` capability、direct data-only SSE 和 no-fixture `/v1/market/research` `503 sidecar_required`；`complete=false` 保持。 |
| `pytest` | 未运行成功：本机 Python 3.14 环境没有安装 `pytest` 模块，精确错误为 `No module named pytest`，不记为通过。 |
| Docker | 未运行成功：Docker daemon/API `/_ping` 与 `/v1.54/info` 返回 HTTP `500`，不记为镜像验证通过。 |
| browser E2E | 未运行：PATH 中没有 `google-chrome` 或 `chromium`；本机 macOS Chrome 既有尝试以 `CDP socket closed` 结束，不伪报浏览器通过。 |
| GitHub checks | 未报告：PR #187 当前 `statusCheckRollup=[]`、`gh pr checks` 为 `no checks reported`，check-runs `total_count=0`。 |

### Phase 23 限制与同步状态

Phase 23 只新增显式 fixture 的 market/playbook/Home lifecycle 和 bounded structured reads，不改变真实报告、provider、数据源、Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作、SellerSprite、CLI/PTY、media/desktop 或未等价 IvyeaAgent `/v1/*` 的 ownership。默认 `sellersprite_browser_enabled=false`、`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`；ERP listing evidence 仅 `candidate_only_preview`。`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 FastAPI sidecar routes 保持，事项 138 不标记 Done，health/bootstrap/manifest 继续 `complete=false`。Phase 23 开始同步前读取 PR #187 remote head `3fce0aac58bba406d7dcf1c537c89fc26418b103`；本地提交与最终 Git Database API/PR readback 会沿用同一 branch、`force=false`、不 pull、不 force-push、不创建新 PR。

## Phase 24 result archive/index/read/native export facade

Phase 24 继续复用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、现有 `kiki905436-gif/mullet` 分支和 PR #187，没有创建新的 workspace、branch 或 PR。开始前复核了 Python `server/app/services/capabilities/results.py`、`server/app/routers/ivyea_agent.py` 的 bridge route、`OpsToolResultBody` schema、Phase 22 `InsightFixtureService`、Phase 23 fixture services、`BackgroundJobService`、`MediaExportService` 以及对应 Node/runtime/server consumer wiring。Python reference contract 确认了 24 位小写十六进制 result ID、3 天 TTL、20 MiB 上限、16,000 字符 inline/page、dotted path、list row/text character pagination、case-insensitive query、object overview 和 bridge `{ok:true,...}`/`bad_request` shapes；真实 reports/providers/transport 仍不具备默认 offline 等价条件。

### Phase 24 实现

- `node/result-archive.mjs`：新增独立 `ResultArchiveService`，使用与 background jobs 相同的 injected data directory 写入 `result_archive.sqlite3`，先递归脱敏并校验 bounded value，再创建 `fixture.result.archive` run；metadata/index/detail/status/read、列表/文本分页/query、SSE event replay、cancel/resume/delete、TTL、idempotency、audit、scope isolation、provenance/data-gap 和 controlled export 均在同一服务内收口。
- `node/runtime.mjs`、`node/server.mjs`、`node/ivyea-compat.mjs`：显式 `resultFixtures` 才接管 `/v1/results`、`/v1/result-index`、detail/status/read/events/cancel/resume/download、`/api/ivyea-agent-bridge/result` 和 capability/manifest metadata；修复 ResultArchiveService 与 BackgroundJobService 使用不同 dataDir 的 replay 404 风险。没有 fixture 的 direct `/v1` route 返回 `503 sidecar_required`，bridge 继续 FastAPI fallback/503；bootstrap/manifest 保持 `complete=false`。
- `node/phase24.test.mjs`、`node/phase24-process-probe.mjs`、`package.json`：新增 5 项 focused HTTP/security tests 和 isolated child-process probe，覆盖 durable metadata/index/idempotency、redaction、provenance/data-gap、text/list pagination/query、SSE queued/progress/final replay、native JSON export、delegated Office boundary、owner/tenant/session isolation、cancel/timeout/failure、no-fixture 503、invalid path/method/bounds、bridge success/bad_request 和 close/reopen durability。
- `CHANGELOG.md`、`README.md`、`docs/CONFIG.md`、`docs/deploy/skg-ai.md`、`docs/decisions/README.md`、`docs/decisions/0113-node-phase-twenty-four-result-archive-boundary.md`：记录 bounded result ownership、Python reference shapes、persistent store、native/delegated formats、fixture-only provenance/data gap、security boundaries 和 `complete=false`。

### Phase 24 inventory / data gaps

| 范围 | Phase 24 状态 | 证据/限制 |
|---|---|---|
| Generic result archive/index/detail/status/read/bridge | `fixture-only` Node native facade | 仅显式 `resultFixtures`；使用 `result_archive.sqlite3` + `background_jobs.sqlite3`，按 owner/tenant/session 隔离，返回 404 防止 scope existence leak。 |
| Durable status/events/replay/cancel/resume/timeout/retry/audit | `fixture-only` Node native facade | `fixture.result.archive` 仅存 opaque `result_id` payload，事件来自 durable job store；默认不联网、不启动 child process。 |
| CSV/JSON/Markdown/HTML result export | `fixture-only` bounded local artifact | 复用 MediaExportService，先脱敏并复用 artifact scope/range/audit；不代表真实 report freshness 或 provider transport。 |
| XLSX/PDF/PPTX/PSD/deliverable/brief | `delegated` / `sidecar_required` | 只有显式 FastAPI artifact 才能交付；无 artifact 返回 503，不合成 Office/PDF/PSD 文件。 |
| Real reports, Insight providers, data-source transport and external report downloads | `delegated` / `unsupported` | 不调用 IvyeaAgent、Hermes、DeepSeek/OpenAI、Amazon、LingXing、ERP、Feishu、SIF、MCP 或生产 API；无 fixture 继续 sidecar/503。 |
| IvyeaAgent `/v1/*` chat/session/interrupt/files/retrieval/memory/service control | `partial native` + `delegated` | 仅复用已有安全 Node slices；未迁移 chat stream、permission/question remote governance、rewind/branch、真实 files/retrieval/memory/service control 不被宣称替代，sidecar 必须标明 delegated。 |
| Feishu/SIF、Amazon/LingXing/ERP write/publish and SellerSprite | `delegated` / `fail-closed` / `disabled` | 真实 API、库存/订单/广告/利润修改、Listing publish、LingXing `product/publish` 保持关闭；SellerSprite browser/storage/token/API proxy 不启用；ERP listing evidence 仅 `candidate_only_preview`。 |
| CLI/PTY/media/desktop and remaining REST/SSE/WebSocket/automation boundaries | `delegated` / `unsupported` | 与 Phase 24 result lifecycle 无直接等价关系的路径留在既有 sidecar/plan-only/fail-closed 边界，未静默删除。 |

### Phase 24 验证

全部 Node focused/process/localhost probes 使用临时 data directory、deterministic fixtures、mock/local HTTP 和 isolated child processes；默认 offline/no-network，不调用真实 provider、sidecar、Amazon、LingXing、ERP、Feishu、SIF、MCP、SellerSprite、浏览器、Shell、桌面服务或生产写 API。

| 命令/检查 | 结果 |
|---|---|
| `pnpm run test:phase24` | 通过；focused `5/5`，`phase24-process-probe` 通过，覆盖 metadata/index/idempotency、分页/query、redaction、SSE replay、native/delegated export、scope、cancel/timeout/failure、no-fixture 503 和 bridge bad request。 |
| `pnpm test` | 通过；Node full suite `135/135`。 |
| `pnpm run test:process` | 通过；runtime/knowledge/MCP/business/Phase 12–24 probes 全部通过，Phase 24 输出 `phase24-process-probe: passed; isolated child used offline result fixtures only`。 |
| `pnpm run lint` | 通过；新增 archive/test/probe/runtime/server 均 `node --check`。 |
| `pnpm run typecheck` | 通过；串行重跑 `client tsc -b --noEmit`。并行首次启动时依赖尚未由 build 安装，产生缺失 TypeScript lib 的暂态错误，未作为最终结果。 |
| `pnpm build` | 通过；`npm ci`、TypeScript、Vite production build 和 asset prune 完成；保留 npm unknown-config、Browserslist、dynamic/static import、chunk >500 kB warnings 及 27 项依赖审计（6 low、11 moderate、9 high、1 critical）。 |
| `python3 -m compileall -q server` | 通过。 |
| `git diff --check` | 通过。 |
| localhost health/bootstrap/manifest/result/process probes | 通过；临时 server 的 health/bootstrap/manifest 为 HTTP `200`，bootstrap/manifest `complete=false`，结果 create/detail 达到 `succeeded`，并验证 no-fixture `/v1/results`/bridge `503 sidecar_required`、close/reopen metadata/events replay。 |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | 通过；保持 `main`，`git status --short` clean。 |
| `pytest` | 未运行成功：`/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`，不记为通过。 |
| Docker | 未运行成功：Docker CLI `29.3.1` 可用，但 daemon API `http://%2FUsers%2Flijiashuo%2F.docker%2Frun%2Fdocker.sock/v1.54/info` 返回 HTTP `500`，不记为镜像验证通过。 |
| browser E2E | 未运行：PATH 中 `google-chrome`、`chromium`、`chromium-browser` 均不存在；此前 macOS Chrome 尝试以 `CDP socket closed` 结束，不伪报浏览器通过。 |
| GitHub checks | 未报告：`gh pr checks 187` 返回 `no checks reported on the 'kiki905436-gif/mullet' branch`，PR API `statusCheckRollup=[]`、check-runs `total_count=0`。 |

### Phase 24 限制与同步状态

Phase 24 只新增显式 fixture 的 generic result lifecycle、index/read pagination/query 和受控 native exports，不改变真实报告/provider/data-source transport、Feishu/SIF、Amazon/LingXing/ERP writes、SellerSprite、Listing publish、CLI/PTY/media/desktop 或未等价 IvyeaAgent `/v1/*` 的 ownership。默认 `sellersprite_browser_enabled=false`、`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`；ERP listing evidence 仅 `candidate_only_preview`。`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 FastAPI sidecar routes 保持，bootstrap/manifest 继续 `complete=false`，事项 138 不标记 Done。Phase 24 本地实现 commit 为 `4da48e3`；普通 push 因远端 head `12984cc38b4d33a2f4bac13be8046e038dc27c18` 非 fast-forward 被拒绝，随后以该 remote parent/tree 通过 Git Database API 创建同步 commit `4288b5cfe454a7e67e5af93005b2fc06099ef0fc` 并以 `force=false` 更新既有 ref；本段文档更新会再基于当前 remote head 同步，最终 PR head 以 readback 为准。

## Phase 25 opaque-file processing、媒体边界与 durable lifecycle

Phase 25 继续复用 `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`、现有 `kiki905436-gif/mullet` 分支和 PR #187，没有创建新的 workspace、branch 或 PR。实现前复核了 Phase 24 result archive、`node/media-exports.mjs`、`node/runtime-jobs.mjs`、`node/backup.mjs`、Python `file_preview.py`、`media.py`、`ad_audit.py`/`ad_audit_export.py`、`agent_files.py`、`console_sessions.py`/`ivyea_agent.py`，以及前端 `media.ts`、`consoleSessions.ts` consumer。开始前 PR #187 readback 为 OPEN、base `main`、head `kiki905436-gif/mullet`、head repository `kiki905436-gif/IvyeaOps`，已知 remote head 为 `f529e3a6dff43f7dcc91be479e5ba019d2e3e4a7`；后续同步以最终 API readback 为准。

### Phase 25 实现

- `node/media-exports.mjs`：在既有 opaque media store 上新增 `MEDIA_PROCESS_RUN_KIND=media.file.process`、`inspect` operation、64 KiB redacted preview 和 10 秒测试 delay。文本只在既有 bounded source limit 内读取，图片使用 `node-image-header-v1` 返回 magic/尺寸 metadata；Bearer、password/passwd、token、secret、cookie、authorization、api-key、private-key 等模式在 preview 中脱敏。PDF/PSD/Office ZIP/DOCX/XLSX/PPTX/audio/video 不伪装解析，生成带 `sidecar_required`、`fastapi_sidecar`、provenance 和 data-gap 的 delegated terminal result。
- `node/runtime.mjs`：注册 media process adapter，新增 `/v1/media/files/:id/process`、`/v1/media/process/jobs`、detail、`events`、`cancel`、`resume` 路由。输入只接受已存 opaque `file_id`、`inspect`、有限 delay 和 job controls；拒绝 path/URL/command/shell/raw content/data 字段，执行 owner/tenant/exact-session scope 和 session mismatch 检查。job 复用 `BackgroundJobService` 的 durable queued/running/progress/final、SSE replay、cancel、timeout、retry、recovery、audit 和幂等。
- `node/runtime-jobs.mjs`：`BackgroundJobPolicyError` 的 `sidecar_required` 终态保留 adapter 提供的安全 delegation result，缺省时仍输出 `fastapi_sidecar`、provenance 和 data-gap。
- `node/ivyea-compat.mjs`：bootstrap/manifest/capability metadata 宣布 media processing、job lifecycle、SSE replay、opaque-file-only input 和 conditional result archive，但继续 `complete=false`、`not_complete=true`、`external_network=false`、`child_process=false`。
- `node/phase25.test.mjs`、`node/phase25-process-probe.mjs`、`package.json`：新增 5 项 focused/negative security tests 和隔离 child-process probe，覆盖 text/image native processing、redaction、result archive/read、idempotency、SSE replay、Office/PDF/PSD/audio/video delegation、sensitive filename/traversal/path-field rejection、foreign file/job isolation、cancel/timeout、no-result-fixture native processing、close/reopen persistence 和 `complete=false`；Phase 25 tests/probe 已接入 `test`、`test:process`、`lint` 与 `test:phase25`。

### Phase 25 inventory / data gaps

| 范围 | Phase 25 状态 | 证据/限制 |
|---|---|---|
| Existing media upload/storage/download | `native` bounded local facade | 继续使用 `media_exports.sqlite3`、opaque IDs、realpath/root/symlink confinement、MIME/extension checks、owner/tenant/session scope、quota/rate/TTL、0600 atomic storage、Range download 和 redacted audit；不暴露物理路径。 |
| Text `inspect` | `fixture-only` Node native | 只读取已上传 scoped file；source 最多 512 KiB，preview 最多 64 KiB，敏感模式脱敏，raw bytes 不进 job/result JSON。 |
| Image header `inspect` | `fixture-only` Node native | 返回 validated magic/header/dimensions，`raw_available=false`；不渲染、不上传、不读取任意路径。 |
| Durable media processing jobs | `fixture-only` Node native | `background_jobs.sqlite3` 提供 status/progress/events/replay/cancel/timeout/retry/recovery/audit/idempotency；payload 只带 opaque `file_id` 和 bounded controls。 |
| Result archive/index/read/export | `fixture-only` conditional | 仅显式 `resultFixtures` 时接入 Phase 24 `result_archive.sqlite3`；没有 fixture 仍可 native process 但不返回 `result_id`。CSV/JSON/MD/HTML 继续走受控 native artifact；Office/PDF/PPTX/PSD/deliverable/brief 仍须显式 FastAPI artifact。 |
| PDF/PSD/Office/legacy Office/ZIP semantic parsing | `delegated` / `sidecar_required` | Node 标准库不能等价复现 Python/Office/PDF 语义；处理 job 终态带 `error=sidecar_required`、`delegation=fastapi_sidecar`、boundary/provenance/data-gap，不生成伪文件。 |
| Audio/video ffmpeg/frame/transcript/thumbnail | `delegated` / `unsupported` | Python `/api/media/video` 继续由 ffmpeg/FastAPI 后台任务负责；Node 不启动 child process 或调用 ffmpeg。 |
| Ad-audit uploads/reports and real provider/data-source transport | `delegated` / `sidecar_required` | XLSX/CSV upload、real report runner、xlsx/html/md/json/deliverable/brief/pptx/pdf builders 继续 FastAPI；不调用 IvyeaAgent/Hermes/DeepSeek/OpenAI/Amazon/LingXing/ERP/Feishu/SIF/MCP。 |
| IvyeaAgent `/v1/files/*`, console file index/text/raw, chat/session events, service-control and MCP/tool-loop | `partial existing native` + `delegated` | Phase 25 只接管 media opaque-file processing；console files、real file semantics、未等价 chat/session/service-control/MCP paths 不被重新解释为 native，继续已有 sidecar/unsupported/503 boundary。 |
| Backup/restore | `native existing boundary` | `backup.mjs` 已收集 media file root、`media_exports.sqlite3`、`background_jobs.sqlite3` 和存在时的 `result_archive.sqlite3`；Phase 25 不建第二备份系统。 |
| SellerSprite/Listing/Amazon/LingXing/ERP/Feishu/SIF writes | `disabled` / `fail-closed` / `delegated` | `sellersprite_browser_enabled=false`、`SELLERSPRITE_BROWSER_ENABLED=false`、不读取 Cookie/localStorage/sessionStorage/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`、不调用 `product/publish`，ERP listing evidence 仅 `candidate_only_preview`，业务写操作不执行。 |

### Phase 25 验证

所有 focused/process/localhost probes 使用临时 data directory、local fixture bytes、isolated Node child process 和 localhost HTTP；默认 offline/no-network，不访问真实 provider、sidecar、云盘、Amazon、LingXing、ERP、Feishu、SIF、MCP、SellerSprite、浏览器、Shell、桌面服务或生产数据。当前已完成的 Phase 25 专项检查：

| 命令/检查 | 结果 |
|---|---|
| `node --test node/phase25.test.mjs` | 通过，focused `5/5`；覆盖 native text/image、redaction/archive、delegation、scope/path security、cancel/timeout 和 no-fixture boundary。 |
| `node node/phase25-process-probe.mjs` | 通过；输出 `phase25-process-probe: passed; isolated child used offline media fixtures only`，覆盖跨进程 file/job/result/event replay、redaction、PDF delegated 和 no-result-fixture native processing。 |
| `pnpm test` | 通过，全部 `140/140` Node tests passed。 |
| `pnpm run test:process` | 通过，package 中登记的全部 isolated process probes passed；Phase 25 probe 输出 `phase25-process-probe: passed; isolated child used offline media fixtures only`。 |
| `pnpm run lint` | 通过，全部登记的 Node `--check` 语法检查通过。 |
| `pnpm run typecheck` | 通过，client TypeScript 检查通过。 |
| `pnpm build` | 通过；保留既有 npm unknown-config warnings、依赖审计 `27 vulnerabilities`（6 low、11 moderate、9 high、1 critical）、旧 Browserslist、dynamic/static import 和多个大于 500 kB chunk warnings。 |
| `python3 -m compileall -q server` | 通过；本阶段不修改 Python 源码，compileall 仅作 sidecar source sanity check。 |
| `git diff --check` | 通过。 |
| localhost health/bootstrap/manifest/media process/result/delegation probes | 通过；isolated child probe 覆盖 health、bootstrap、manifest、upload/process/job/events/result/read/delegation，bootstrap/manifest `complete=false`，无 result fixture 仍可 native process。 |
| `pytest` | 未执行成功：本机 Python 3.14 环境缺少 `pytest` 模块，精确错误为 `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`。 |
| Docker | 未执行成功：Docker client 可见但 daemon `/_ping`/`v1.54/info` 返回 `500 Internal Server Error`，无法完成镜像验证。 |
| browser E2E | 未执行成功：PATH 没有 `google-chrome`、`chromium` 或 `chromium-browser`，macOS Chrome 尝试以 `CDP socket closed` 结束。 |
| GitHub checks | 未报告：PR API `statusCheckRollup=[]` 且 `gh pr checks 187` 返回 no checks reported。 |

### Phase 25 限制与同步状态

Phase 25 只新增 bounded opaque-file text/image inspection 和其 durable lifecycle，不改变真实报告/provider/data-source transport、Office/PDF/PSD/audio/video semantics、Feishu/SIF、Amazon/LingXing/ERP writes、SellerSprite、Listing publish、CLI/PTY、desktop 或未等价 IvyeaAgent `/v1/*` ownership。`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent compatibility dependencies、FastAPI media/report/file routes 和 sidecar proxy 保持；bootstrap/manifest 继续 `complete=false`，事项 138 不标记 Done。普通 push 若对既有 ref 发生 non-fast-forward，按既定 head repository `kiki905436-gif/IvyeaOps` Git Database API 以最新 remote head/tree 为 parent/base、`force=false` 同步，不 pull、force-push、新建 branch 或 PR；最终 PR #187 head、changed scope 和 checks 以 API readback 写回本节。


## Phase 26 console/agent opaque-file lifecycle facade

Phase 26 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch, and PR #187. No workspace, branch, or PR was created; the existing FastAPI sidecar, `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies, and sidecar routes remain in place.

### Phase 26 implementation

- `node/ivyea-compat.mjs` extends the existing `/v1/files` durable opaque-file store and `ivyea_compat.sqlite3` schema with tenant metadata, console/agent aliases, chat-session file listing, import fixtures/bounded content, metadata/text/raw/download/delete, query and pagination fields, workspace fixture labels, audit-safe source/action/change metadata, owner/session/tenant isolation, owner/count/total quotas, and root/file-root symlink rejection. Storage remains under `dataDir/ivyea-compat-files/<owner-hash>/<opaque-uuid>.bin`; no Node route exposes Python's arbitrary path-based `agent_files` API.
- Accepted writes are local bounded multipart or JSON fixture/import inputs only. Import accepts an existing scoped opaque `file_id`, the allowlisted `readme.txt`/`sample.md`/`sample.csv` fixtures, or bounded JSON content/base64; path, URL, shell, command, cwd, root, directory, and other local-file selectors are recursively rejected. Existing Origin/CSRF, MIME/extension, filename sensitivity, idempotency, rate, atomic `0600`, traversal, symlink, foreign-scope, and size/error semantics remain fail-closed.
- Console text is limited to 512 KiB and redacted for bearer/password/token/secret/cookie/authorization/API-key/private-key patterns; image text requests return metadata and `raw_available` without parsing pixels. Office, PDF, PSD, audio, video, and other binary semantic reads return `501 sidecar_required`; raw downloads use opaque storage, safe attachment defaults, range support, `nosniff`, CSP sandbox headers, and only controlled image/PDF/media inline behavior, with HTML never inline.
- `/v1/console/*`, `/v1/agent/*` opaque aliases, `/v1/chat/sessions/:session_id/files`, `/v1/files/import`, and `/v1/files/:id/metadata` are declared in compatibility metadata. Workspace routes are fixture-only labels: a physical path is `501 sidecar_required`, nested unsafe path fields are `422 opaque_file_id_required`, and no physical workspace is created or read.
- File processing continues to reuse Phase 25 `BackgroundJobService`, SSE replay/resume/cancel/timeout/recovery/audit, conditional `ResultArchiveService`, and existing backup/restore collection. No third file/job/result/backup store was introduced; no external provider, sidecar, SellerSprite, Amazon, LingXing, ERP, Feishu, SIF, MCP, shell, desktop service, or production data was called.

### Phase 26 inventory and data gaps

| Scope | Phase 26 status | Evidence/limit |
|---|---|---|
| `/v1/files/*`, console list/metadata/text/raw/download/delete, chat-session alias | `native` bounded local facade | Opaque UUIDs, local controlled root, owner/tenant/session checks, pagination/query, range downloads, redaction, quotas, audit metadata, idempotency, and 404 foreign-scope behavior are covered by focused tests and the isolated process probe. |
| Agent file compatibility aliases | `native` opaque alias only | Node accepts opaque IDs and controlled display identifiers; Python arbitrary path reads, writes, renames, and directory traversal are not exposed. |
| Fixture/local import and file lifecycle persistence | `fixture-only` native | Existing scoped clones, three allowlisted fixtures, and bounded JSON content/base64 work across restart; arbitrary local paths, URLs, shell, and command fields are rejected. |
| Console text/image reads | `native` bounded | Text is capped at 512 KiB and redacted; image responses are metadata-only. Raw bytes are bounded and range-readable from the controlled root. |
| Office/PDF/PSD/audio/video parsing | `delegated` / `sidecar_required` | Node returns explicit `501 sidecar_required` and provenance/data-gap boundaries; it does not synthesize parser output. |
| Durable jobs, SSE progress/replay/resume, cancellation, timeout, failure recovery, result archive | `native` reused existing services | Phase 25 job/result stores and replay rails are reused; native file processing without explicit result fixtures does not invent a result archive ID. |
| Backup/restore | `native` existing boundary | `ivyea_compat.sqlite3`, `ivyea-compat-files`, background jobs, and supported SQLite snapshots are collected/restored; WAL/SHM files remain omitted. |
| Real IvyeaAgent, reports/providers, external data transport, Feishu/SIF, Amazon/LingXing/ERP writes | `delegated` / `unsupported` / `503` | No real network/provider or business write is enabled; sidecar boundaries remain explicit and `complete=false`. |
| SellerSprite, Listing publish, CLI/PTY, desktop, remaining un-migrated REST/SSE/WebSocket paths | `disabled` / `fail-closed` / `delegated` | `sellersprite_browser_enabled=false`, `SELLERSPRITE_BROWSER_ENABLED=false`, and `LISTING_PUBLISH_EXECUTION_ENABLED=false` remain enforced; no SellerSprite storage/token/API proxy is used, and ERP listing evidence remains `candidate_only_preview`. |

### Phase 26 verification and limitations

All Phase 26 focused tests and process probes use temporary directories, local fixture bytes, localhost HTTP, and isolated Node child processes with external capabilities disabled. The standard full Node suite completed `146/146` on the final run; earlier intermittent `backup_in_progress` results were caused by fixed `/tmp/phase20-backups`/`/tmp/phase26-backups` test output directories being reused across interrupted or concurrent test invocations, while the final clean run passed without changing the production backup lock contract.

| Command/check | Result |
|---|---|
| `node --test node/phase15.test.mjs node/phase26.test.mjs` | Passed, `11/11` focused regression tests. |
| `node --test node/phase26.test.mjs` | Passed, `6/6`; covers lifecycle, isolation, unsafe fields, redaction, MIME/size/rate/count/bytes quotas, ranges, delegation, workspace labels, and backup/restore. |
| `node node/phase26-process-probe.mjs` / `pnpm run test:process` | Passed; isolated process probe verifies restart persistence, scope, symlink/traversal rejection, deletion, delegation, durable job/SSE replay, and result archive boundaries. |
| `pnpm test` | Passed on final clean run, `146/146`; no Phase 26 or backup lock failure remained. |
| `pnpm run lint` | Passed; Node syntax checks include Phase 26 tests/probe. |
| `pnpm run typecheck` and `pnpm build` | Passed; TypeScript project check and Vite production build completed. Existing npm config, Browserslist, dynamic/static import, chunk-size, and dependency audit warnings remain. |
| `python3 -m compileall -q server` and `git diff --check` | Passed. |
| `pytest` | Environment limitation: Python 3.14 reports `No module named pytest`; not counted as passed. |
| Docker | Environment limitation: Docker daemon `/v1.54/info` returns HTTP `500 Internal Server Error`; image verification is not claimed. |
| Browser E2E | Environment limitation: no `google-chrome`, `chromium`, or `chromium-browser` on PATH; prior macOS Chrome attempt ended with `CDP socket closed`; not claimed as passed. |
| GitHub checks | PR #187 has no reported checks (`statusCheckRollup=[]`, `gh pr checks` reports no checks); not claimed as CI success. |

The Phase 26 implementation commit `309eaff` was synchronized to the existing `kiki905436-gif/IvyeaOps` head repository through the Git Database API using remote parent `bbff011cb90e...`, remote tree `0a35b63b4fb4...`, and `force=false`; the resulting implementation sync head was `b092014b6ad68a...` with tree `bd2db2971ebe...`. PR #187 readback remains `OPEN`, base `main`, head `kiki905436-gif/mullet`, `MERGEABLE` with `UNSTABLE` merge state and no reported checks; the Phase 26 overlay scope is the 11 files listed in the local commit, while cumulative PR history also contains prior migration phases. No pull, force-push, new branch, or new PR was used. Phase 26 keeps bootstrap/manifest `complete=false` and the migration item is not Done.

1. **全量 Node.js 目标仍未完成。** 629 个 Python 文件、723 个生产 REST/WebSocket 路由装饰器、SQLite、PTY、媒体处理、IvyeaAgent、CLI agent 和外部 API 没有被假装重写。阶段一替代五个基础认证入口，阶段二替代四个本地 settings/data-source GET，第三阶段替代 settings 核心 PATCH/AES/migration/admin gate，阶段 4b 增加受 sidecar URL 门控的 relay 配置同步，Phase 5 增加 provider-neutral `/v1` runtime，Phase 6 增加 durable session/recovery/rewind/branch 基础层，Phase 7 增加本地 knowledge/retrieval/memory compatibility facade，Phase 8 增加 fixture-only MCP catalog/discovery/call 与安全 tool-loop，Phase 9 增加 SellerSprite visible DOM/upload 和 Listing read/query/evidence/preview/candidate-only facade，Phase 11 增加 Amazon/LingXing/ERP/operations fixture-only read facade，Phase 15 增加 IvyeaAgent compatibility core，Phase 16 增加 native MCP transport、policy-controlled registry 和业务只读 adapters；真实 SellerSprite API、浏览器控制、Amazon/领星/ERP 真实 transport 与写入、Listing publish、完整 `/api/mcp` handler、IvyeaAgent ops-tools、autoconfig/remap、Python settings 外部副作用、真实外部 MCP、完整 remote/full knowledge governance、watchlist/evidence、真实 embedding/provider、未支持办公格式和其余业务仍需持久化 FastAPI sidecar；Phase 14 只覆盖 allowlisted local parser、deterministic hybrid index、治理子集和 advanced memory，Phase 15/16 也只覆盖各自明确的 compatibility/fixture boundary。阶段路线和决策见 [ADR-0088](../decisions/0088-full-node-migration-blocker.md)、[ADR-0089](../decisions/0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0090](../decisions/0090-node-phase-two-read-slice.md)、[ADR-0091](../decisions/0091-node-settings-core-write-and-crypto.md)、[ADR-0093](../decisions/0093-node-phase-four-b-relay-and-sidecar-boundaries.md)、[ADR-0094](../decisions/0094-node-phase-five-native-runtime-foundation.md) 与 [ADR-0095](../decisions/0095-node-provider-compatibility-and-safe-business-boundaries.md)、[ADR-0096](../decisions/0096-node-phase-six-durable-runtime-recovery.md)、[ADR-0097](../decisions/0097-node-phase-seven-knowledge-retrieval-memory-boundary.md)、[ADR-0098](../decisions/0098-node-phase-eight-mcp-registry-tool-loop-boundary.md)、[ADR-0099](../decisions/0099-node-phase-nine-sellersprite-listing-readonly-boundary.md)、[ADR-0103](../decisions/0103-node-phase-fourteen-native-knowledge-parser-hybrid-retrieval-memory.md)。
2. **SKG ephemeral 不适合保存运营状态。** 阶段一 Node auth 会写 `users.sqlite3`，所以 Node 与 sidecar 必须共享持久卷、会话 secret、管理员 hash 和 `hub_settings.json`；后续数据库、密钥、上传和报告仍需持久化，备份和恢复继续按阶段迁移。
3. **Docker image 尚未在本机 daemon 中真正构建。** Docker daemon 返回 500；CI 或 SKG 首次部署应验证 Node 22.5+ 基础镜像、Corepack、`pnpm install`、前端 npm ci、`bcryptjs` production dependency 和 multi-stage copy。
4. **浏览器 E2E 尚未完成。** 系统 Chrome 启动后 CDP socket 关闭；需要在带稳定 Chrome/Chromium 和 harness 端口的环境重跑，不能把结果当成 Node server 失败。
5. **前端依赖审计仍有 27 项报告。** 迁移没有改变依赖版本；后续应单独安排依赖升级和完整前端回归。
6. **sidecar 网络和安全必须由部署方配置。** `IVYEA_OPS_BACKEND_URL` 不带凭据，代理会转发 Cookie/Authorization；应使用私有网络、HTTPS（如跨主机）和 FastAPI 原有 CSRF/权限配置，不能把 sidecar 直接暴露到公网。

## Phase 28 runtime lifecycle compatibility, stream normalization and durable tool-loop

Phase 28 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, the existing `kiki905436-gif/mullet` branch and PR #187. No workspace, branch or PR was created. The Phase 27 implementation, Python IvyeaAgent bridge/backend/router consumers, current runtime/store/stream/provider contracts and existing negative tests were rechecked before editing. The source checkout `/Users/lijiashuo/projects/IvyeaOps` remained clean on `main`, and Dockerfile.fastapi, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the FastAPI sidecar path were preserved.

### Phase 28 implementation

- `node/runtime.mjs` reuses `RuntimeStore`, `LiveStreamRegistry` and `RuntimeService` and adds provider chunk normalization for IvyeaAgent-compatible `token`, fixture `text`, `vision_tier`, `tool_use`, `tool_result` and classified `error` chunks. Text is appended once, vision metadata is redacted and persisted in assistant/checkpoint metadata, tool lifecycle events remain on the existing durable rail, and provider error codes/statuses are normalized without exposing upstream bodies.
- `node/ivyea-compat.mjs` adds shared `ivyeaRuntimeCompatibility` metadata. Health, bootstrap and manifest now expose API/runtime/provider boundary, event types, durable lifecycle, replay/resume, interrupt, idempotency/retry, audit/redaction, owner/session isolation, native routes, fixture-only routes and sidecar-required routes while retaining `complete=false` and `not_complete=true`.
- `node/phase28.test.mjs` adds four HTTP-focused tests for the real RuntimeService wrapper: fixture v1 surface, event normalization and vision persistence, MCP tool-loop retry/idempotency/audit/redaction, permission/question approval resume, owner isolation, rewind/branch, cancellation and provider protocol errors.
- `node/phase28-process-probe.mjs` starts three isolated child-process roles. A run process writes a fixture chat/stream to a temporary durable store, a fresh replay process reads the same session from `live?from=0`, and an isolated data directory confirms that sessions do not cross roots. External provider/MCP, SellerSprite browser and Listing publish flags are explicitly disabled.
- `package.json` registers Phase 28 in `lint`, `test`, `test:process` and `test:phase28`; no second persistence, stream, provider or business transport abstraction was introduced.

### Phase 28 compatibility matrix

| Surface | Phase 28 status | Contract and boundary |
|---|---|---|
| `/v1/health`, `/v1/system/bootstrap`, `/v1/manifest` | `native` metadata | Shared `runtime_compatibility` declares `complete=false`, fixture-only default, event types, lifecycle capabilities and native/fixture/sidecar route families. |
| `/v1/chat` and `/v1/chat/stream` with FixtureProvider | `fixture-only` native | Deterministic offline provider; token/text/vision/tool/error chunk normalization, durable messages/checkpoints/tasks and named SSE events. No real model or network. |
| Sessions, checkpoints, live replay/resume and recovery | `native` bounded | Existing RuntimeStore/LiveStreamRegistry lifecycle, cursor replay from durable events, request recovery lineage and owner/session scope are reused. |
| Permission/question interrupt and cancel | `native` bounded | Durable pending/resolved states, owner/session validation, approval resume on the same turn, AbortSignal and cancel_requested/cancelled events. |
| MCP tool-loop | `fixture-only` native | Registered fixture handlers only; bounded retry, idempotency key replay, redacted tool events, audit and checkpoint. External MCP and business writes remain disabled. |
| Rewind/branch | `native` messages-only | Existing branch lineage is preserved; files, listing, ERP and external side effects are explicitly not restored. |
| Skills, model catalog, local retrieval/knowledge/memory and opaque files | `native`/`fixture-only` existing slices | Phase 28 consumes prior bounded facades and does not claim remote IvyeaAgent parity. |
| Auth/OAuth, service control, remote knowledge, real providers/MCP, business transports/writes, CLI/PTY/media/desktop | `delegated` / `unsupported` / `fail-closed` | FastAPI sidecar or explicit error boundary remains required; no production side effect is enabled. |
| SellerSprite and Listing | `disabled` / `candidate_only_preview` | No Cookie/localStorage/sessionStorage/token/API proxy; `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`. |

### Phase 28 event and lifecycle contract

The normalized event set is `start`, `live_begin`, `token`, `text`, `meta`, `vision_tier`, `tool_call`, `tool_use`, `tool_result`, `permission_request`, `question_request`, `permission_resolved`, `question_resolved`, `audit`, `final`, `error`, `cancel_requested`, `cancelled`, `live_end`, `branch_created` and `injected`. Durable RuntimeStore events are the replay source; the in-memory live registry only accelerates connected subscribers. Tool calls and results are redacted before event/checkpoint/audit persistence, retries are bounded and idempotent, and owner/session scope is checked on every read and interrupt response. A provider error never creates a synthetic `final`; cancellation and timeout remain terminal durable states.

### Phase 28 verification

All Phase 28 focused and process checks use temporary data directories, localhost HTTP, deterministic fixture providers/handlers and isolated child processes. No real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, external MCP, SellerSprite, browser, shell, desktop service or production endpoint was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase28` | Passed; focused `4/4`, followed by `phase28-process-probe: passed; fixture lifecycle replayed across a fresh process and isolated dataDir remained empty`. |
| `pnpm test` | Passed; full Node suite `155/155`, with no failures, skips or cancellations. |
| `pnpm run test:process` | Passed; all registered runtime/knowledge/MCP/business/Phase 12-28 isolated process probes passed. |
| `pnpm run lint` | Passed; all registered Node `--check` syntax checks, including Phase 28 files, passed. |
| `pnpm run typecheck` | Passed after the build's clean `client/npm ci` restored missing local TypeScript libraries; the earlier attempt failed only because this workspace lacked `client/node_modules/typescript/lib` and two implicit type-library directories. |
| `pnpm build` | Passed; Vite production build completed. Existing npm unknown-config warnings, stale Browserslist data, dynamic/static import warnings, chunks over 500 kB and dependency audit `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed. |
| `git diff --check` | Passed before documentation edits; it will be rerun after the final report/commit. |
| `localhost health/bootstrap/manifest/process probes` | Passed through the Phase 28 focused/probe suite and three-process probe; compatibility metadata, event replay, isolation and fail-closed flags were checked. |
| `python3 -m pytest`, Docker, browser E2E and GitHub checks | Environment-limited checks remain to be rerun/read back and will be recorded with their exact errors; no success is claimed here. |

### Phase 28 limitations and safety state

The fixture provider and injected MCP handlers are verification seams, not production configuration. External provider/MCP flags stay disabled by default; the Node process does not read provider credentials for fixture success, call real IvyeaAgent/Hermes/DeepSeek/OpenAI, start shells or service processes, access SellerSprite browser storage or tokens, call Listing publish, or write Amazon/LingXing/ERP/Feishu/SIF data. Real auth/OAuth, model/provider synchronization, remote retrieval/knowledge, service control, terminal/PTY/CLI, media/video, reports and remaining REST/SSE/WebSocket paths retain explicit sidecar/delegation metadata. Issue 138 remains not Done; `complete=false` and `not_complete=true` are required until those boundaries have equivalent verified Node implementations.

Phase 28 was committed locally as `c8800026cbcc0f89e87dcbf15f0839a5125d3e0c`. The existing `kiki905436-gif/IvyeaOps:kiki905436-gif/mullet` ref was synchronized through the Git Database API using remote parent `d44a5893a5c51c2a46053d87ada6b90cf9688d9c` and base tree `be60fa3c98580cd9a8061ca22968e3a39ccd735c`; the 12 changed file blobs produced tree `1869a27c8f0236a2ec7c82147a65d07151ba2f16` and sync commit `6a2bd5948d237a08650559c827c643536f09306f`, and the existing ref was updated with `force=false`. Final readback from upstream `Hector-xue/IvyeaOps` PR #187 reports `OPEN`, base `main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head `kiki905436-gif/mullet` at `6a2bd5948d237a08650559c827c643536f09306f`, `mergeable=true` and `mergeable_state=unstable`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs, and the PR response reported `statusCheckRollup=null`. No pull, ordinary push, force-push, new branch or new PR was used.

## Phase 27 bounded business-read contracts, Feishu/SIF status and negative boundaries

Phase 27 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, the existing `kiki905436-gif/mullet` branch, and PR #187. No workspace, branch, or PR was created. Before editing, the Phase 26 source, worktree, Python route consumers, focused tests, migration report, and PR metadata were rechecked: local `HEAD` was `9296be6` (`docs: record phase 26 sync readback`), the source checkout `/Users/lijiashuo/projects/IvyeaOps` stayed clean on `main`, and PR #187 was `OPEN`, base `main`, head `kiki905436-gif/mullet`, head repository `kiki905436-gif/IvyeaOps`, remote head `f7935390ae774976b61966b398ef99e2cb338fe2`, `MERGEABLE` with `UNSTABLE` merge state and no reported checks. Existing user changes and the FastAPI sidecar path were preserved.

### Phase 27 implementation

- `node/business-readonly.mjs` reuses `BusinessReadonlyAdapter` and `FixtureReadonlyTransport` for the remaining reviewed read contracts. It adds fixture-only LingXing optimizer runs/detail/findings, automation config/runs/detail, help, review providers and operate op-types, plus Amazon audit list/detail. Dynamic IDs are decoded and bounded, reserved Amazon audit IDs (`download`, `start`, `cancel`, `clear-failed`) cannot be interpreted as detail fixtures, and no real transport is created.
- `node/ivyea-business-tools.mjs` synchronizes the new paths, schemas, admin gates and URL-encoded dynamic MCP handlers. Every new tool remains `scopes:["read"]`, `access:"read"`, `risk:"R0"`, `fixture:true`, `ownership:"node_native"`, `trust:"builtin_fixture"`, `isolation:"owner_session"`; no tool calls publish, adjust, operate, sync or an external API.
- `node/ivyea-compat.mjs` adds redacted Feishu and SIF status-only compatibility metadata. `/v1/config/feishu` and `/v1/config/sif` expose only local configured booleans and empty secret values; OAuth, probes, writes and external network are false, and POST/action remains `501 sidecar_required`. This status is not a connected-data-source claim.
- `node/runtime.mjs` preserves the existing dispatch order and exposes Phase 27 health/bootstrap/manifest boundaries: fixture-only business reads, owner/session scope, bounded dynamic IDs, sidecar-owned downloads, `business_writes:false`, Feishu/SIF status-only and ERP `candidate_only_preview`. `node/runtime-safety.mjs` broadens the inventory/order/stock mutation guard so resource-ID variants cannot evade fail-closed handling.
- `node/phase27.test.mjs` adds five focused contract and negative-security tests. `node/phase27-process-probe.mjs` starts two isolated child processes with separate temporary data roots, checks health/bootstrap/manifest, fixture reads, SIF policy, all relevant write gates and offline safety flags, and makes no external calls.
- `package.json`, `README.md`, `CHANGELOG.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, `docs/decisions/README.md`, `docs/decisions/0116-node-phase-twenty-seven-business-read-contract-boundary.md` and this report document the bounded fixture contract, deployment ownership, error semantics, retained sidecar and `complete=false` state. `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and FastAPI routes were not removed.

### Phase 27 read inventory and data gaps

| Scope | Phase 27 status | Contract and limitation |
|---|---|---|
| LingXing optimizer runs/detail/findings | `fixture-only` Node native facade | List/detail/findings preserve the Python fields (`id`, `sid`, timestamps, status/phase/progress, summary/error, parsed `result_json`, findings/data notes/unsupported); admin-only, owner/session scoped, bounded `sid`/`limit`/IDs. |
| LingXing automation config/runs/detail | `fixture-only` Node native facade | Config and list/detail preserve `scope`, `metrics`, `proposals`, trigger, summary/error and status fields; reads are admin-only and do not execute automation. |
| LingXing help/review/op-types | `fixture-only` Node native facade | Preserves markdown, provider/persona/rules and operation-type catalog shapes; descriptive reads only, with no operate/manual/batch/confirm/reject/rollback/enable/disable execution. |
| Amazon audit runners/sources/list/detail | `fixture-only` Node native facade | GET runners, sources, list and bounded detail preserve `AuditStatusResult`/overview fields. `/download` remains FastAPI sidecar-owned; POST start/clear-failed/cancel and DELETE remain blocked/delegated. |
| Existing Amazon/LingXing read rail | `fixture-only` existing facade | Insight kinds/options, market history, playbook history, Home watch/snapshots/alerts, cockpit status/promotions/ads, LingXing status/accounts/datasets/read/audit/dashboard, Amazon listing demo and ASIN detail/inspect continue through the shared adapter and are not duplicated. |
| Pagination, filters, time ranges and response boundaries | `fixture-only` bounded | Shared normalization preserves reviewed query fields, owner/session-derived scope, `query_id`, provenance, redaction, data-gap, timeout/rate/error mapping, row and byte limits, cancellation/retry rails and 404 scope isolation. Array responses expose `x-ivyea-query-id`, `x-ivyea-runtime` and `x-ivyea-provenance`. |
| ERP inventory/order/status and other unverified reads | `delegated` / `unsupported` | No independent Python contract was found that justified inventing a successful Node route. ERP and inventory/order mutation paths remain fail-closed; ERP listing evidence remains `candidate_only_preview`. |
| Feishu/SIF config, knowledge/file/report and business transports | `status-only` / `delegated` | Node reports only redacted local configured state. Real Feishu/SIF transport, credentials, OAuth, knowledge/file/report reads, writes and side effects remain disabled or sidecar-owned; no connected claim is made. |
| IvyeaAgent skills/tools/chat/SSE/retrieval/memory/files/results/auth/config/service control | `partial native` + `delegated` | Phase 27 consumes the existing fixture business facade and read-only MCP registry. Unmigrated tool-loop, provider stream, remote retrieval/memory, service control and real lifecycle paths retain explicit delegation/unsupported/503 behavior; bootstrap and manifest remain `complete=false`. |

### Phase 27 write and provider boundaries

Amazon audit start/clear-failed/cancel/delete/download, LingXing optimizer run and auto configure/run, all operate mutations, Amazon/LingXing/ERP publish or price changes, inventory/order/stock modifications, Feishu/SIF writes, Listing publish and SellerSprite API/browser/storage/token access remain `disabled`, `delegated` or `fail-closed`. `sellersprite_browser_enabled=false`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `IVYEA_AGENT_EXTERNAL_ENABLED=0` and `IVYEA_MCP_EXTERNAL_ENABLED=0` remain enforced in the probes. No SellerSprite Cookie, localStorage, sessionStorage or token is read; no LingXing `product/publish` or external MCP/provider/API call is made.

### Phase 27 verification

All Phase 27 focused/process/localhost checks used temporary data directories, deterministic fixtures or mock adapters, localhost HTTP and isolated child processes. No real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, Shell, desktop service or production endpoint was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase27` | Passed; focused `5/5`, followed by `phase27-process-probe: passed; isolated children used offline fixture transports only`. |
| `pnpm test` | Passed; Node full suite `151/151`, with `0` failures, skips or cancellations. |
| `pnpm run test:process` | Passed; every registered runtime/knowledge/MCP/business/Phase 12–27 isolated process probe passed, including the two-child Phase 27 probe. |
| `pnpm run lint` | Passed; all registered Node `--check` syntax checks passed, including Phase 27 files. |
| `pnpm run typecheck` | Passed; client `tsc -b --noEmit`. |
| `pnpm build` | Passed; `npm --prefix client ci` and Vite production build completed. Existing npm unknown-config warnings, stale Browserslist data, dynamic/static import warnings, chunks over 500 kB and dependency audit `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed; Python sidecar source compiled without errors. |
| `git diff --check` | Passed. |
| `localhost health/bootstrap/manifest/process probe` | Passed through `phase27-process-probe`; `/v1/health`, `/v1/system/bootstrap`, `/v1/manifest`, new reads, SIF status, blocked writes and safety flags were checked in two isolated localhost child servers; `complete=false` and `not_complete=true` remained. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; remains clean on `main` after validation. |
| `python3 -m pytest` | Not passed because the environment has no pytest module: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed because Docker CLI `29.3.1` could not reach the daemon: `/v1.54/info` returned HTTP `500 Internal Server Error`; no image verification is claimed. |
| Browser E2E | Not run: `google-chrome`, `chromium` and `chromium-browser` are absent from PATH; a prior macOS Chrome attempt ended with `CDP socket closed`, so browser success is not claimed. |
| GitHub checks | Not reported: `gh pr checks 187 --repo Hector-xue/IvyeaOps` returned `no checks reported on the 'kiki905436-gif/mullet' branch`; PR API `statusCheckRollup=[]`. |

Phase 27 keeps the migration intentionally incomplete. The implementation overlay was synchronized to the existing `kiki905436-gif/IvyeaOps` head repository through the Git Database API with remote parent `f7935390ae774976b61966b398ef99e2cb338fe2`, remote base tree `0abb685d2e4f27cac13bcb97b8ad4ff639ad69c1`, `force=false`, and no pull, force-push, new branch or new PR. The resulting implementation sync commit was `e227bce7639fece06c27ec6ecbd7a7ffd51b403d` with tree `94e1f73055cc8ff9774f0aa00dc9198294fea025`; immediate PR #187 readback was `OPEN`, base `main`, head `kiki905436-gif/mullet`, `MERGEABLE` with `UNSTABLE` merge state and `statusCheckRollup=[]`. The report records the implementation overlay readback; the final ref readback after carrying this report amendment is also reported in the completion handoff. Issue 138 remains not Done; `complete=false` and `not_complete=true` remain required until all real transports, writes and remaining IvyeaAgent paths have an equivalent verified Node implementation.

## Phase 29 media/export/background lifecycle and shared compatibility metadata

Phase 29 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. Before editing, the Phase 28 runtime, Python IvyeaAgent bridge/backend/router contracts, existing media/export/job/desktop services and Phase 25 process tests were rechecked. The implementation remains a bounded fixture/offline slice and preserves `complete=false`, `not_complete=true`, the FastAPI sidecar, `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies.

### Phase 29 implementation

- `node/ivyea-compat.mjs` now registers the actual health/bootstrap/manifest route families for `/v1/jobs`, `/v1/automations`, `/v1/media/*`, `/v1/media/process/jobs`, `/v1/exports*`, `/v1/desktop/*` and `/v1/windows/*`. It exposes shared capabilities for job lifecycle, SSE replay, cancellation/resume, expired-lease recovery, owner/session scope, fixture-only media inspection, native export formats/artifacts and plan-only desktop compatibility. `boundaries.background_jobs`, `boundaries.media_exports` and `boundaries.desktop` state the durable stores, opaque IDs, delegated formats, `external_transport=false`, `plan_only=true`, `executed=false`, `fail_closed=true` and `sidecar_required=true`.
- Existing `BackgroundJobService`, `MediaExportService`, `ResultArchiveService`, `RuntimeService` and `DesktopCompatibilityService` remain the only lifecycle/storage facades. No second persistence, provider, SSE registry or process-execution abstraction was added. `export.native` and `media.file.process` continue to use the existing durable job store and media artifact root.
- `node/phase29.test.mjs` adds four HTTP contract/security tests using fixture auth, `FixtureProvider`, temporary data directories and disabled external flags. They verify health/bootstrap/manifest consistency, native JSON artifact creation/download/redaction, scoped idempotency replay, queued/started/progress/final SSE replay, foreign owner/session rejection, opaque file/path rejection, expired lease recovery to orphaned then resume, media inspect/cancel/isolation, explicit PDF `503 sidecar_required`, and plan-only desktop metadata without token leakage.
- `node/phase29-process-probe.mjs` uses isolated write/replay/empty child processes. It verifies media and native export jobs/artifact metadata, generic job listing, event replay, redacted downloads and compatibility metadata survive a fresh process, while another data directory remains empty. `package.json` registers Phase 29 in `test`, `lint`, `test:process` and `test:phase29`.

### Phase 29 compatibility matrix

| Surface | Phase 29 status | Contract and boundary |
|---|---|---|
| `/v1/jobs`, `/v1/automations` | `native` / `fixture-only` | Existing `background_jobs.sqlite3` supports scoped definitions/runs/attempts/events/audit, idempotency, lease/heartbeat, stale-run recovery, progress, durable SSE replay, cancel/resume and terminal states. Only registered fixture adapters execute locally. |
| `/v1/media/files`, `/v1/media/process/jobs` | `native` / `fixture-only` | Opaque UUID `file_id`, owner/tenant/exact-session scope, `inspect` only, bounded redacted text and image-header metadata, path/URL/shell/raw-content rejection, existing quotas/TTL/root/symlink checks and durable job replay. |
| `/v1/exports/jobs`, native artifact routes | `native` / `fixture-only` | Existing media export store produces scoped redacted artifacts for `csv`, `json`, `md`, `markdown` and `html`; job progress, idempotency, cancel/resume, SSE replay and range/download metadata remain durable. |
| XLSX/PDF/PPTX/PSD/deliverable/brief and Office/media conversion | `delegated` / `sidecar_required` | Node never fabricates Office/PDF/PSD/audio/video output or parser results; unsupported native formats return explicit 503-compatible sidecar metadata. |
| `/v1/desktop/*`, `/v1/windows/*` | `native` metadata / `plan_only` | Capabilities/status/plan expose safe availability metadata only; `executed=false`, `fail_closed=true`, child process/shell/PowerShell/browser/updater/external network all false. |
| Real providers, IvyeaAgent, MCP, Feishu/SIF, Amazon/LingXing/ERP and business writes | `delegated` / `disabled` / `fail-closed` | No external transport is called. Existing sidecar routes and explicit error/data-gap metadata remain required. SellerSprite and Listing publish stay disabled; ERP evidence is `candidate_only_preview`. |

### Phase 29 verification and limitations

All Phase 29 focused and process checks use temporary directories, deterministic fixture providers/adapters, localhost HTTP and isolated Node child processes. The probes set `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and `LISTING_PUBLISH_EXECUTION_ENABLED=false`; no real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell, desktop service or production endpoint is contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase29` | Passed; focused HTTP contracts `4/4`, followed by `phase29-process-probe: passed; durable media/export jobs replayed across fresh processes and isolated dataDir remained empty`. |
| `pnpm test` | Passed; full Node suite `159/159`, with `0` failures, skips or cancellations. |
| `pnpm run test:process` | Passed; all registered runtime/knowledge/MCP/business/Phase 12-29 isolated process probes passed, including the Phase 29 three-child probe. |
| `pnpm run lint` | Passed; all registered Node `--check` syntax checks, including Phase 29 files, passed. |
| `pnpm run typecheck` | Passed; client `tsc -b --noEmit`. |
| `pnpm build` | Passed; `npm --prefix client ci --ignore-scripts` and Vite production build completed. Existing npm unknown-config warnings, stale Browserslist data, dynamic/static import warnings, chunks over 500 kB and dependency audit `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed; Python sidecar source compiled without errors. |
| `git diff --check` | Passed after implementation and documentation edits. |
| localhost health/bootstrap/manifest/process probes | Passed through Phase 29 focused/probe suite; shared metadata, route registry, native artifact lifecycle, redaction, owner/session scope, expired-lease recovery, cancel/resume, SSE replay, delegated PDF and plan-only desktop flags were checked over localhost/temp data. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; remains clean on `main`. |
| `python3 -m pytest` | Not passed: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed: Docker CLI `29.3.1` reached the client but `/v1.54/info` returned HTTP `500 Internal Server Error` from `/Users/lijiashuo/.docker/run/docker.sock`. |
| Browser E2E | Not passed: `HARNESS_PORT=5299 node e2e/capabilities-sources.mjs` failed with `Error: spawn google-chrome ENOENT`; `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` exists and reports `159.0.8154.113`, but the harness requires the unavailable `google-chrome` binary. |
| GitHub checks | Not reported: the commit status endpoint for `ce61f4fc78aa1405969bc5e579766e1dd80d71ed` returned `state=pending`, `statuses=[]`, `total_count=0`; check-runs returned `total_count=0`; `gh pr checks 187 --repo Hector-xue/IvyeaOps` returned `no checks reported on the 'kiki905436-gif/mullet' branch`. No CI success is claimed. |

Phase 29 is intentionally incomplete. It does not migrate real IvyeaAgent auth/OAuth/service control, provider/data-source transports, CLI/PTY, Office/PDF/PSD/audio/video conversion, desktop execution, Feishu/SIF, Amazon/LingXing/ERP, SellerSprite or business writes. Issue 138 remains In progress and is not Done.

### Phase 29 GitHub synchronization readback

The Phase 29 implementation was committed locally as `b204c45588e2b08135e86b64edc32fa93db72c65` in the existing workspace and branch. Before this report amendment, the existing fork ref `refs/heads/kiki905436-gif/mullet` was synchronized through the authenticated Git Database API with remote parent `8afec23bbbf3ddaa8f6b841cf61b297050fd66fe`, remote base tree `16659d2e515ba0b05a798c537bfa5a649c14d263`, new tree `838e78d71fe56a7077911a0a7fb2ea2c95045f3b`, and sync commit `ce61f4fc78aa1405969bc5e579766e1dd80d71ed`; the ref update used `force=false`.

The immediate upstream `Hector-xue/IvyeaOps` PR #187 readback was `state=open`, base `main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head `kiki905436-gif/mullet` in `kiki905436-gif/IvyeaOps` at `ce61f4fc78aa1405969bc5e579766e1dd80d71ed`, `mergeable=true`, `mergeable_state=unstable`, and `statusCheckRollup=null`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks` reported no checks. No pull, ordinary push, force-push, new branch or new PR was used. The report amendment is synchronized afterward through the same existing ref using its latest remote head/tree and `force=false`; the post-amendment ref readback is part of the completion handoff. The FastAPI sidecar, `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false` and ERP `candidate_only_preview` boundary remain unchanged.

## Phase 30 local service diagnostics and sidecar boundary

Phase 30 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, the existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. The Phase 29 Node implementation, Python `service_logs()` consumer, `ivyea_agent_service.py` urllib bridge, complete FastAPI `ivyea_agent` routes, IvyeaAgent backend adapter and existing runtime/MCP audit persistence were re-read before editing; the FastAPI sidecar path, `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies remain intact.

### Phase 30 implementation

- `node/ivyea-compat.mjs` adds the bounded local service diagnostics facade to shared health/bootstrap/manifest compatibility metadata. `GET /v1/system/service/logs` reads the existing `ivyea_mcp.sqlite3` `mcp_audit` rows through `RuntimeMcpRegistry.auditLog`; it does not tail FastAPI logs, probe a sidecar, start a process or call shell/systemd/PowerShell/network APIs.
- `node/runtime-mcp-store.mjs` reuses the existing audit table and adds a principal index plus combined principal/session filtering. `node/runtime-mcp.mjs` normalizes a principal object or string before applying that filter, so the public route cannot widen a session query outside the current principal.
- Service diagnostics apply exact current-principal scope, with an optional `session_id` filter only within that principal. `lines` defaults to `80` and accepts decimal input clamped to `1..500`; malformed values return `422 invalid_lines`, malformed sessions return `422 invalid_session_id`, public entries omit principal, `detail` is redacted and capped at `4096` bytes, and human-readable `logs.lines` values are capped at `512` characters.
- The response preserves the Python consumer's `logs.lines` and `logs.limit` shape and adds bounded structured `logs.entries`; metadata is explicit: `source=node_compat_audit`, `provenance.source=mcp_audit`, `sidecar_logs_available=false`, `sidecar_probe=false`, `plan_only=true`, `fail_closed=true` and `executed=false`. Service status reports only `health_scope=node_runtime`, `sidecar_health=not_probed` and `sidecar_probe=false`; start/stop/restart/autostart remain `501 sidecar_required` and audit their requested session without persisting sensitive values.
- `node/phase30.test.mjs` adds two focused HTTP/security contracts covering shared metadata, principal/session isolation, redaction, bounds, method guards and the no-process-control boundary. `node/phase30-process-probe.mjs` uses isolated child processes to write, replay and scope audit diagnostics across a fresh Node process and an empty data directory; `package.json` registers the test and probe in `test`, `lint`, `test:process` and `test:phase30`.
- `README.md`, `CHANGELOG.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, `docs/decisions/README.md` and ADR-0119 document the local-only source, operational shape, security bounds and retained delegation. No new diagnostics database, log tailer, worker, stream registry, process controller or shell bridge was introduced.

### Phase 30 compatibility matrix

| Surface | Phase 30 status | Contract and boundary |
|---|---|---|
| `GET /v1/system/service/logs` | `native` / `fixture-only` | Reads persisted local `mcp_audit` through the existing MCP registry; exact principal scope, same-principal session narrowing, bounded lines/entries and redaction. |
| `logs.lines`, `logs.limit`, `logs.entries` | `native` compatibility shape | `logs.lines` remains a bounded human-readable array, `logs.limit` is the clamped request limit and `logs.entries` carries safe structured rows without principal. |
| `/v1/system/service/status`, `/health` | `native` metadata only | Reports Node runtime health and `sidecar_health=not_probed`; it does not claim FastAPI/IvyeAgent health or make a probe. |
| `/v1/system/service/start|stop|restart|autostart` | `delegated` / `501 sidecar_required` | Plan-only response and redacted local audit; no child process, shell, systemd, PowerShell, browser or network execution. |
| FastAPI/IvyeAgent service logs and real process control | `delegated` / `sidecar_required` | Node diagnostics are explicitly not sidecar logs; real service lifecycle remains on the retained FastAPI sidecar. |
| Real providers, MCP, Feishu/SIF, Amazon/LingXing/ERP, SellerSprite and business writes | `disabled` / `delegated` / `fail-closed` | Phase 30 makes no external transport or business write. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false` and ERP `candidate_only_preview` remain enforced. |

### Phase 30 verification and limitations

All Phase 30 focused and process checks used temporary data directories, deterministic fixture auth/provider wiring, localhost HTTP and isolated child processes. The runtime environment set `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and `LISTING_PUBLISH_EXECUTION_ENABLED=false`; no real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell, desktop service or production endpoint was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase30` | Passed; focused HTTP/security contracts `2/2`, followed by `phase30-process-probe: passed`; a fresh process replayed principal-scoped local diagnostics and an isolated data directory stayed empty. |
| `pnpm test` | Passed on the final rerun; full Node suite `161/161`, with `0` failures, skips or cancellations. The earlier Phase 19 short-export cancellation race did not reproduce on rerun; no Phase 19 code was changed. |
| `pnpm run test:process` | Passed; all registered runtime, knowledge, MCP, business and Phase 12-30 isolated process probes passed, including the Phase 30 fresh-process replay probe. |
| `pnpm run lint` | Passed; all registered Node `--check` syntax checks, including Phase 30 files, passed. |
| `pnpm run typecheck` | Passed after the production build restored `client/node_modules`; the first attempt accurately failed because this workspace lacked TypeScript standard libraries and the implicit `katex`/`trusted-types` type directories. |
| `pnpm build` | Passed; `npm --prefix client ci --ignore-scripts` and the Vite production build completed. Existing npm unknown-config warnings, stale Browserslist data, dynamic/static import warnings, chunks over 500 kB and dependency audit `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed; the retained Python/FastAPI sidecar source compiled without errors. |
| `git diff --check` | Passed before the final report amendment; it is rerun after this report edit and before commit. |
| Explicit localhost health/bootstrap/manifest/process probe | Passed through `pnpm run test:phase30` and `pnpm run test:process`; `/v1/health`, `/v1/system/bootstrap`, `/v1/manifest`, service status/logs, process-control 501, metadata, replay and isolated data-root behavior were checked over ephemeral localhost servers. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; the source checkout remains clean on `main`. |
| Python tests, Docker and browser E2E | Environment limitations remain: Python 3.14 has no `pytest` module; the Docker daemon `/v1.54/info` returns HTTP `500`; the browser harness cannot spawn `google-chrome` (`ENOENT`) despite the macOS app being installed. These checks are not claimed as passed. |
| GitHub checks | Read back after the final Git Database synchronization below; no missing or pending check is presented as CI success. |

Phase 30 is intentionally bounded and does not migrate real IvyeAgent auth/OAuth/service control, FastAPI log streams, provider/data-source transports, CLI/PTY, Office/PDF/PSD/audio/video conversion, desktop execution, Feishu/SIF, Amazon/LingXing/ERP, SellerSprite or business writes. Issue 138 remains In progress with `complete=false` and `not_complete=true`; this phase does not mark it Done.

### Phase 30 GitHub synchronization readback

The Phase 30 implementation was committed locally as `313f4f23f4fd306c5dccc930ebe92023dc842e27` with tree `cbbec62e11074f4c2ec8f7989bbd39871cc9bdad`. The existing fork ref `refs/heads/kiki905436-gif/mullet` was synchronized through the authenticated Git Database API using the latest Phase 29 remote parent `a66d935e5f2a54ef219e2920f6e594e16935cbfc`, remote base tree `925b0206660d33969e658bdf7fa9951ab2749ebd`, the 14 changed Phase 30 paths, and `force=false`; the resulting implementation sync commit was `6203e972cf5d99074c40ad129296037c78fe0a6d` with tree `cbbec62e11074f4c2ec8f7989bbd39871cc9bdad`.

The immediate upstream `Hector-xue/IvyeaOps` PR #187 readback after that synchronization was `state=open`, base `main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head `kiki905436-gif/mullet` in `kiki905436-gif/IvyeaOps` at `6203e972cf5d99074c40ad129296037c78fe0a6d`, `mergeable=true`, `mergeable_state=unstable`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr view` also returned an empty `statusCheckRollup`. No CI success is claimed. The final report amendment is committed and synchronized afterward through the same existing ref using its latest remote parent/tree and `force=false`; its final ref/tree and PR readback are included in the completion handoff. No pull, ordinary push, force-push, new branch or new PR was used. PR #187 remains the only PR for this work; the FastAPI sidecar, `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false` and ERP `candidate_only_preview` boundary remain unchanged.

## Phase 31 Node-local console compatibility and RuntimeStore approval boundary

Phase 31 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. Before implementation, the current Node runtime, Phase 30 diagnostics facade, complete FastAPI `/console/*` route definitions, `server/app/services/ivyea_agent_service.py`, `agent_console.py`, `console_sessions.py`, and the frontend `consoleSessions.ts`/`globalAgent.ts` consumers were rechecked. The phase was deliberately limited to a Node-local RuntimeStore compatibility slice; it does not read or copy Python `console_sessions.sqlite3`, claim a real IvyeaAgent console index, or alter the retained FastAPI sidecar path.

### Phase 31 implementation

- `node/runtime-store.mjs` advances the existing `ivyea_runtime.sqlite3` schema from version 2 to version 3 and adds the owner-scoped `runtime_console_presets` table with `(name, owner)` primary key and owner/update index. `runtime_sessions.meta_json`, `runtime_messages`, `runtime_interrupts` and `runtime_events` remain the only durable sources for session metadata, imported messages, permission approvals and event replay; `updateSessionMeta`, transactional `replaceMessages`, preset CRUD and the existing interrupt status filtering reuse the same store and SQLite transaction boundary.
- `node/runtime.mjs` adds the console agent brief, session list/create/import/patch/delete, approval pending/history and preset operations. Session list returns Python-compatible `sessions`, `agent_available`, `total`, `offset`, `has_more` and `workspaces`, with bounded owner/workspace/source/search filters and pagination. Import validates `assistant|brain`, opaque IDs, message roles/content and count limits, uses deterministic `imp-${source}-${id}` IDs and transactionally replaces messages so replay is idempotent. Workspace values are display labels only and never bind filesystem paths.
- Approval rows map existing `permission` interrupts: title/op type come from the interrupt payload, decisions come from response choice/reason, and internal millisecond timestamps are converted to Python/frontend-compatible seconds. `/v1/console/approvals/pending` uses strict unresolved `status=pending` filtering for the current principal; session approval history uses the empty status filter and retains resolved, expired and timeout rows. Deleting an active session aborts local work before removing durable rows, and `_publish` now treats a late cancellation continuation after deletion as a safe no-op rather than turning the successful delete/cancel request into HTTP 500.
- Presets use the same RuntimeStore with strict principal ownership: same-owner names upsert, list/delete are principal-only, and admin does not gain cross-owner preset visibility. The agent brief derives `ready` from local `FixtureProvider` health and explicitly reports that this is fixture availability rather than real IvyeAgent reachability.
- `node/ivyea-compat.mjs` registers native/fixture route and method metadata, exposes the existing compatibility workspace accessor through `consoleWorkspaces`, adds console capabilities and boundaries, and keeps `runtime=node-native`, `source=node_fixture`, `provenance=runtime_store`, `fixture_only=true`, `external_transport=false`, redaction, `console_external_index=false`, `console_sidecar_index=false` and `fastapi_index=sidecar_required_data_gap` explicit. `consoleRedactText` and the existing RuntimeMcp/knowledge redaction helpers bound and scrub metadata, previews, approval fields and preset text.
- `node/phase31.test.mjs` adds four focused HTTP contract/security tests. `node/phase31-process-probe.mjs` uses isolated child processes and shared write/replay/empty data directories to verify fresh-process persistence, owner/session isolation, import replay, preset scope, pending/history mapping, redaction, safety flags and empty isolated state. `package.json` registers the test/probe in `test`, `lint`, `test:process` and `test:phase31`.

### Phase 31 compatibility matrix

| Surface | Phase 31 status | Contract and boundary |
|---|---|---|
| `GET /v1/console/agent` | `native` / `fixture-only` | Returns the frontend-compatible brief from local FixtureProvider health. `ready` is not real IvyeAgent reachability; `real_ivyea_agent=false`, `external_transport=false` and `sidecar_required=true` remain explicit. |
| `GET/POST /v1/console/sessions` | `native` / `fixture-only` | RuntimeStore metadata list/create with bounded owner/workspace/source/search/pagination, exact principal scope for regular users, existing runtime-session visibility for admin, safe previews and workspace display labels. |
| `POST /v1/console/sessions/import` | `native` / `fixture-only` | Validates Python-compatible source, IDs, roles, content and counts; deterministic import IDs and transactional message replacement make repeated import idempotent. |
| `PATCH/DELETE /v1/console/sessions/{id}` | `native` / `fixture-only` | Only title/workspace metadata is mutable; filesystem path binding is rejected/disabled. Delete aborts local work, removes durable rows and tolerates late cancellation continuations. |
| `GET /v1/console/approvals/pending` | `native` / `fixture-only` | Returns only unresolved current-principal permission interrupts with `status=pending`; no resolved or expired history is exposed as pending. |
| `GET /v1/console/sessions/{id}/approvals` | `native` / `fixture-only` | Returns the full visible session approval history, including approved/denied and expired/timeout decisions, with bounded redacted fields and second timestamps. |
| `GET/POST/DELETE /v1/console/presets*` | `native` / `fixture-only` | Owner-scoped RuntimeStore schema 3 persistence, same-owner upsert and principal-only list/delete; no cross-owner admin preset view. |
| Python `console_sessions.sqlite3`, real agent registry/auth/index and external transport | `delegated` / `sidecar_required` / `data_gap` | Node never reads or copies the sidecar console index, never claims real IvyeAgent session discovery, and does not proxy agent auth or external approval transport. |
| Feishu/SIF, Amazon/LingXing/ERP, SellerSprite, Listing publish, shell/desktop and other business writes | `disabled` / `delegated` / `fail-closed` | No Phase 31 path enables external transport or production writes. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain unchanged. |

### Phase 31 security and verification

All focused tests and process probes used temporary data directories, fixture auth/provider wiring, localhost HTTP and isolated Node child processes. The runtime remained fixture/mock/offline/no-network with `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and `LISTING_PUBLISH_EXECUTION_ENABLED=false`; no real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell, desktop service or production endpoint was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase31` | Passed; focused HTTP/security contracts `4/4`, followed by `phase31-process-probe: passed; Node-local console metadata, owner scope and approval history replayed across fresh processes while isolated dataDir remained empty`. |
| `pnpm test` | Passed; full Node suite `165/165`, with `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed; all registered runtime, knowledge, MCP, business and Phase 12-31 isolated process probes passed, including the Phase 31 fresh-process replay/empty-data-root probe. |
| `pnpm run lint` | Passed; all registered Node `--check` syntax checks, including Phase 31 files, passed. |
| `pnpm run typecheck` | Passed; client `tsc -b --noEmit` completed, with npm warnings about unknown `verify-deps-before-run` and `_jsr-registry` config only. |
| `pnpm build` | Passed; production Vite build completed. Existing npm unknown-config warnings, stale Browserslist data, Vite dynamic/static import warnings, chunks over 500 kB and audit output `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed; retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed after the Phase 31 implementation/documentation changes and rerun before synchronization. |
| Explicit localhost health/bootstrap/manifest/process probes | Passed through the Phase 31 focused/process suites and full registered process run; health, bootstrap, manifest, console metadata, redaction, owner scope, approval pending/history, external safety flags and isolated data-root behavior were checked over ephemeral localhost servers. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; source checkout remains clean on `main` (`## main...origin/main`). |
| Python tests | Not passed because the environment has no pytest module: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed because Docker CLI `29.3.1` could not reach the daemon; `/v1.54/info` returned HTTP `500 Internal Server Error` from `/Users/lijiashuo/.docker/run/docker.sock`. No image verification is claimed. |
| Browser E2E | Not passed because the harness cannot spawn `google-chrome` (`ENOENT`); no browser success is claimed. |
| GitHub checks | Recorded in the final Git Database synchronization readback below; an empty or pending check set is not presented as CI success. |

Phase 31 is intentionally bounded. Node now provides local console metadata, controlled imports, owner-scoped presets and runtime-interrupt approval lifecycle, but it does not migrate the Python console index, real IvyeAgent registry/auth/transport, filesystem workspace binding, external approvals, sidecar logs/service control, provider/data-source transports, CLI/PTY, Office/PDF/PSD/audio/video conversion, desktop execution, Feishu/SIF, Amazon/LingXing/ERP, SellerSprite or business writes. The FastAPI sidecar path, `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeAgent compatibility dependencies remain required. Issue 138 remains In progress with `complete=false` and `not_complete=true`; this phase does not mark it Done.

### Phase 31 GitHub synchronization readback

The Phase 31 implementation was committed locally as `198b3f5` (`feat: add phase 31 node-local console compatibility`). The existing fork ref `refs/heads/kiki905436-gif/mullet` was then synchronized through the authenticated Git Database API from remote parent `e765431bedeaa182311cb9e9ce107b9bd6427012` and remote base tree `020f0b6f20ec87f98ae29f846f3a09c876760261`; 13 changed paths were uploaded as blobs, the new tree is `3675a855b630938ce3b5b350a5be63d6b77ce612`, and the new remote commit is `410dcdc136d9828f141bc1fd7047f675f8a127be`. The ref update returned HTTP 200 with `force=false`, points to `410dcdc136d9828f141bc1fd7047f675f8a127be`, and the tree readback returned `truncated=false` with 2,158 entries and the expected Phase 31 blobs.

The immediate upstream `Hector-xue/IvyeaOps` PR #187 readback after that synchronization is `state=OPEN`, base `main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head `kiki905436-gif/mullet` in `kiki905436-gif/IvyeaOps` at `410dcdc136d9828f141bc1fd7047f675f8a127be`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and the GraphQL-backed `gh pr view` readback returned an empty `statusCheckRollup`. No CI success is claimed. This report amendment is synchronized afterward through the same existing ref using its latest remote parent/tree and `force=false`; the resulting final amendment ref/head is reported in the completion handoff because the report cannot contain the hash of a commit that contains its own final readback. No pull, ordinary push, force-push, new branch or new PR was used. PR #187 remains the only PR for this work; the FastAPI sidecar, `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false` and ERP `candidate_only_preview` boundary remain unchanged.

## Phase 32 IvyeaAgent search configuration compatibility

Phase 32 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. Before implementation, the real Python `hub_settings` routes, `settings_center`, `ivyea_agent_service.py` search bridge, agent-neutral adapters and `SearchSection` frontend consumer were checked; the selected bounded gap was search provider configuration because Python calls `GET/POST /v1/config/search` while Node had no matching route. `server/app/agents/search.py` was deliberately not reused because it is Claude transcript/SSE conversation search, not provider configuration.

### Phase 32 implementation

- Added `node/search-config.mjs` as the shared contract for `/api/settings/search` and `/v1/config/search`. It exposes the real provider choices (`bocha`/博查, `tavily`, `brave`, `serper`, `searxng`/SearXNG), bounded input validation, HTTP(S) base URL validation without credentials/query/fragment, offline `builtin` status and local-only clear semantics.
- `node/settings.mjs` now serves `/api/settings/search` for ordinary authenticated users. GET returns the offline status; POST checks Origin/CSRF and returns local reset for `clear=true`. External configure returns HTTP 200 with Python/frontend-compatible `ok=false`, `error=sidecar_required`; with `IVYEA_OPS_BACKEND_URL`, the route falls through to the existing authenticated FastAPI proxy.
- `node/ivyea-compat.mjs` registers `/v1/config/search` as native status/local reset and sidecar-required external configure, adds capability and `search_configuration` boundary metadata, and keeps method/auth/Origin guards. `node/runtime.mjs` classifies `SearchConfigError` as a client `422` rather than an internal 500.
- `package.json` registers `node/phase32.test.mjs`, `node/phase32-process-probe.mjs`, syntax checks and `test:phase32`. The focused tests cover unauthenticated access, Origin/CSRF, status/reset/delegation, validation, redaction, capability metadata, global status semantics, principal/data-root isolation and no settings/log persistence. The fresh-process probe verifies external secrets never persist or replay and an isolated data root stays empty.

### Phase 32 compatibility matrix

| Surface | Phase 32 status | Contract and boundary |
|---|---|---|
| `GET /api/settings/search` | `native` / `fixture-only` | Ordinary authenticated status read; returns offline builtin status, no provider probe or external transport. |
| `POST /api/settings/search` with `clear=true` | `native` / `fixture-only` | Local-only reset; `local_reset=true`, `sidecar_reset=false`, no sidecar mutation claim. |
| `POST /api/settings/search` with provider/api key/base URL | `delegated` / compatibility response | HTTP 200 with `ok=false`, `error=sidecar_required`, `delegation=fastapi_sidecar`; no echo/persistence/probe. Configured backend falls through to FastAPI. |
| `GET /v1/config/search` | `native` / `fixture-only` | Same offline status shape and capability metadata under RuntimeService auth. |
| `POST /v1/config/search` with `clear=true` | `native` / `fixture-only` | Local-only reset; no real IvyeaAgent state is changed. |
| `POST /v1/config/search` with provider/api key/base URL | `delegated` / `501 sidecar_required` | Explicit 501/delegation; no network, provider probe, credential persistence or secret echo. |
| Real IvyeaAgent search provider config/probe/transport | `delegated` / `sidecar_required` | Retained FastAPI sidecar contract; Node does not become a search client. |
| SellerSprite, Listing publish, LingXing operate and ERP writes | `disabled` / `fail-closed` | Safety flags remain false and ERP evidence remains `candidate_only_preview`. |

### Phase 32 security and verification baseline

All Phase 32 focused tests and process probes use temporary data roots, fixture auth/provider wiring, localhost HTTP and isolated Node child processes. Defaults remain `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false` and `lingxing_operate_enabled=false`; no real IvyeAgent, Hermes, DeepSeek/OpenAI, search provider, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell, desktop service or production endpoint is contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase32` | Passed; focused HTTP/security contracts `2/2`, followed by `phase32-process-probe: passed`; status/reset/delegation, auth/Origin, validation, redaction, no-persistence and isolated data-root behavior all held. |
| `pnpm test` | Passed; full Node suite `167/167`, with `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed; all registered runtime, knowledge, MCP, business and Phase 12-32 isolated process probes passed, including health/bootstrap/manifest checks and Phase 32 fresh-process replay/empty-data-root checks. |
| `pnpm run lint` | Passed; all registered Node syntax checks, including `search-config.mjs`, Phase 32 tests/probe and touched runtime modules, passed. |
| `pnpm run typecheck` | Passed on the final run after the production build restored `client/node_modules`; the initial run was environment-blocked with missing global TypeScript libs and type definition directories (`Array`, `lib.es2022.d.ts`, `babel__core`, `katex`, `trusted-types`, and related files absent). |
| `pnpm build` | Passed; `npm --prefix client ci --ignore-scripts`, `tsc -b`, Vite production build and asset pruning completed. Existing unknown npm config warnings, stale Browserslist data, dynamic/static import warnings, chunks over 500 kB and audit output `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`) remain. |
| `python3 -m compileall -q server` | Passed; retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed after code and documentation edits. |
| Explicit health/bootstrap/manifest/process probes | Passed through `pnpm run test:phase32` and `pnpm run test:process`; requests used authenticated fixture principals for protected `/v1` routes and verified `complete=false`/`not_complete=true`, search capability metadata, route registration, safety flags, replay and empty isolated data roots. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` reported `## main...origin/main` with no changes. |
| Python tests | Not passed because the environment has no pytest module: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed because Docker CLI `29.3.1` could not reach the daemon: `request returned 500 Internal Server Error for API route and version http://%2FUsers%2Flijiashuo%2F.docker%2Frun%2Fdocker.sock/v1.54/version`. No image verification is claimed. |
| Browser E2E | Not passed because the existing browser harness cannot spawn `google-chrome` (`Error: spawn google-chrome ENOENT`); no browser success is claimed. |
| GitHub checks | Recorded in the Phase 32 Git Database synchronization readback below: commit status is pending with no statuses, check-runs total is `0`, and `gh pr checks` reports no checks; no CI success is claimed. |

Phase 32 remains bounded and does not migrate real IvyeAgent search configuration/probe/transport, provider requests, sidecar reset, console index/auth, business transports or production writes. Issue 138 remains In Progress with `complete=false` and `not_complete=true`; this phase does not mark it Done.

### Phase 32 GitHub synchronization readback

The Phase 32 implementation was committed locally as `24c3eab4cce1187d0a12b2cf998efd0f1983174f`. The existing fork ref `refs/heads/kiki905436-gif/mullet` was synchronized through the authenticated Git Database API from the latest remote parent `4702efc90ee917e0440e2d0e3eabff2556bcf82f` and remote base tree `4e2f80fe238861d53b0a1448ff0579b9d430a7b9`; 15 changed paths were uploaded as blobs, the new tree is `43e454c027744ec7ab30dfe47fa4d8334952f357`, and the implementation sync commit is `3728cd05cc8d28d8da2f75a7745a5ebfe65193b3`. The ref update returned HTTP 200 with `force=false`, and the ref readback points to that commit. The recursive tree readback returned `truncated=false` with 2,162 entries and the expected Phase 32 blobs, including `node/search-config.mjs`, `node/phase32.test.mjs`, `node/phase32-process-probe.mjs` and ADR-0121.

The immediate upstream `Hector-xue/IvyeaOps` PR #187 readback is `state=OPEN`, base `main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head `kiki905436-gif/mullet` in `kiki905436-gif/IvyeaOps` at `3728cd05cc8d28d8da2f75a7745a5ebfe65193b3`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE` / REST `mergeable_state=unstable`, and REST `statusCheckRollup=null`; the GraphQL-backed `gh pr view` readback returned an empty `statusCheckRollup`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks 187 --repo Hector-xue/IvyeaOps` reported `no checks reported on the 'kiki905436-gif/mullet' branch`. No CI success is claimed. This report amendment is synchronized afterward through the same existing ref using its latest remote parent/tree and `force=false`; its own final commit hash cannot be embedded self-referentially, so the final report-only amendment SHA is included in the worker completion handoff. No pull, ordinary push, force-push, new branch or new PR was used. PR #187 remains the only PR for this work; the FastAPI sidecar, `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` boundary remain unchanged.

## Phase 33 settings diagnostics compatibility

Phase 33 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. Before implementation, the real Python `hub_settings` routes, `settings_center.py`, `ivyea_agent_service.py`, agent-neutral backend adapters, and the `client/src/api/settings.ts`, `HubSettings.tsx` and `ServerMonitor.tsx` consumers were checked. The selected bounded gap was `GET /api/settings/health` plus `GET /api/settings/ai-log`; existing `/v1` compatibility paths were not duplicated.

### Phase 33 implementation

- Added `node/settings-diagnostics.mjs` as the shared local facade. `settingsHealth()` reads only `loadSettings({ dataDir })`, explicit local path metadata and injected provider metadata; it performs no HTTP, PATH lookup, CLI execution, IvyeaAgent/vision probe, child process or external transport. Only an explicitly injected `FixtureProvider` can report text readiness, and external provider metadata remains `ok=false`, `probe=false`, `external_transport=false`, `sidecar_required=true`.
- Added authenticated GET-only `/api/settings/health` and `/api/settings/ai-log` handling in `node/settings.mjs`, passing the existing runtime provider environment from `node/server.mjs`. Unauthenticated requests return 401, unsafe methods return 405, and a configured `IVYEA_OPS_BACKEND_URL` falls through to the existing FastAPI proxy so the sidecar remains authoritative when configured.
- The health response preserves the frontend contract (`version`, `ai_chain`, `ivyea_agent`, `image`, `sorftime`, `sellersprite`, `brain_root`, `runners`, `integrations`) while making the boundary explicit with `runtime=node-native`, `source=node_settings_diagnostics`, `fixture_only=true`, `external_transport=false`, `sidecar_probe=false`, `child_process=false` and provenance. Secrets are represented only as configured booleans/details; SellerSprite browser, cookie, localStorage, sessionStorage and token access are all false.
- The AI log returns `calls=[]` with `source=node_empty_compatibility_log`, `redacted=true`, `sidecar_required=true` and an explicit Python in-memory `data_gap`; Node does not fabricate or read the Python deque.
- Extended `ivyeaRuntimeCompatibility()` with local health/empty-log capabilities and a `settings_diagnostics` boundary. `complete=false` and `not_complete=true` remain unchanged. FastAPI, `Dockerfile.fastapi`, `docker-compose.yml` and `server/requirements.txt` remain retained; SellerSprite browser, listing publish execution and LingXing operation writes remain disabled, and ERP evidence remains `candidate_only_preview`.
- Added `node/phase33.test.mjs` and `node/phase33-process-probe.mjs`, registered them in `package.json`, and documented the contract in `README.md`, `CHANGELOG.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, ADR-0122 and `docs/decisions/README.md`.

### Phase 33 compatibility matrix

| Surface | Phase 33 status | Contract and boundary |
|---|---|---|
| `GET /api/settings/health` without `IVYEA_OPS_BACKEND_URL` | `native` / `fixture-only` | Authenticated local metadata facade; no network, PATH, CLI, process, IvyeaAgent or vision probe. |
| `GET /api/settings/ai-log` without `IVYEA_OPS_BACKEND_URL` | `native` / compatibility result | Explicit empty `calls` with `node_empty_compatibility_log`; Python in-memory history is a documented data gap. |
| External provider readiness in Node health | `unsupported` / `sidecar_required` | Provider self-reported availability cannot become Node readiness; no transport or probe is performed. |
| Configured `IVYEA_OPS_BACKEND_URL` for either diagnostics route | `delegated` | Existing FastAPI proxy remains authoritative; Node handler falls through without making a second request. |
| `POST`, `PATCH` or other unsafe diagnostics methods | `disabled` / `405` | GET-only contract with `Allow: GET`. |
| SellerSprite browser/storage/token access, Listing publish execution, LingXing operate and ERP writes | `disabled` / `fail-closed` | All required safety flags remain false; ERP listing evidence is `candidate_only_preview`. |
| FastAPI/IvyeaAgent live health, Python AI log, external integrations and production transports | `delegated` / `sidecar_required` | Node does not claim equivalent live state or full migration. |

### Phase 33 security and verification

All Phase 33 tests use temporary data roots, fixture auth/provider wiring, localhost-only HTTP and isolated child processes. No real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, desktop shell, production service or external provider was contacted. The diagnostics endpoints are read-only, so approval, cancel, timeout and recovery are not new Phase 33 transitions; the existing full Node and process suites continue to cover those applicable runtime lifecycle and audit boundaries.

| Command/check | Result |
|---|---|
| `pnpm run test:phase33` | Passed; focused HTTP/security contracts `4/4`, including unauthenticated 401, GET-only 405, Alice/Bob global status consistency, fixture readiness, external-provider negative readiness, secret redaction, no-network behavior, sidecar fallthrough and incomplete/disabled metadata; fresh-process probe passed. |
| `pnpm test` | Passed; full Node suite `171/171`, with `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed; all registered isolated probes passed, including owner/session scope, approval/replay, cancellation/timeout/recovery/audit lifecycle checks from prior phases and the Phase 33 deterministic shared/isolated settings probe. |
| `pnpm run lint` | Passed; all registered Node syntax checks, including Phase 33 modules and touched runtime modules, passed. |
| `pnpm run typecheck` | Passed; `tsc -b --noEmit` completed. npm emitted the existing unknown config warnings for `verify-deps-before-run` and `_jsr-registry`. |
| `pnpm build` | Passed; `npm --prefix client ci --ignore-scripts`, TypeScript build, Vite production build and asset pruning completed. Existing warnings remain: unknown npm configs, Browserslist data 7 months old, dynamic/static import notices, chunks over 500 kB, and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed; retained FastAPI/IvyeaAgent sidecar source compiled without errors. |
| Explicit health/bootstrap/manifest/process probe | Passed after correcting the probe assertion to the real `health.boundaries.business_integrations` shape; verified 200 responses, `complete=false`, `not_complete=true`, SellerSprite browser/cookie/token false, listing publish false, `lingxing_operate_enabled=false`, ERP `candidate_only_preview`, no external network and no child process. |
| `git diff --check` | Passed. |
| `/Users/lijiashuo/projects/IvyeaOps` source tree | Passed; `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` reported `## main...origin/main` with no changes. |
| Python tests | Not passed because the environment has no pytest module: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed because Docker CLI `29.3.1` could not connect to the daemon: `Cannot connect to the Docker daemon at unix:///Users/lijiashuo/.docker/run/docker.sock. Is the docker daemon running?` No image verification is claimed. |
| Browser E2E | Not passed; the existing harness requires `google-chrome`, which is unavailable and previously failed with `Error: spawn google-chrome ENOENT`; no browser success is claimed and no desktop/browser session was started for this phase. |
| GitHub checks | Pending remote synchronization and final readback; no CI success is claimed in this local verification section. |

Phase 33 remains a bounded settings diagnostics compatibility slice. Issue 138 remains In Progress with `complete=false` and `not_complete=true`; this phase does not mark it Done and does not claim the full Node migration is complete.

### Phase 33 GitHub synchronization readback

The Phase 33 implementation was committed locally as `1abf800ed184c9a2a8d7efdbc8511c2aab47848f` (`feat: add phase 33 settings diagnostics compatibility`). Before synchronization, the existing fork ref `refs/heads/kiki905436-gif/mullet` was re-read at remote head `f62cfa158751677d4d9c8134fd4d177fb8159c02` with remote base tree `67fe79408692c7ee63658db65004e8bf9dc5a1a5`. Fourteen changed paths were uploaded as changed blobs only; the Git Database tree API created tree `a9b3dd18d5ed38b0a34022469f1dce1a8406fe23`, the commit API created `1660b9a571aa2c1b6e6fa0daf34c6d4c22dcde6a` with the required remote parent, and the ref update succeeded with `force=false`. Ref readback points to `1660b9a571aa2c1b6e6fa0daf34c6d4c22dcde6a`; recursive tree readback is `truncated=false` with `2166` entries and includes the Phase 33 test/probe, diagnostics facade and ADR-0122 blobs.

The immediate upstream `Hector-xue/IvyeaOps` PR #187 readback after the implementation synchronization is `state=OPEN`, base `main`, head `kiki905436-gif/mullet` at `1660b9a571aa2c1b6e6fa0daf34c6d4c22dcde6a`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks 187 --repo Hector-xue/IvyeaOps` reported `no checks reported on the 'kiki905436-gif/mullet' branch` (exit code 1). No CI success is claimed. This report-only amendment is now being synchronized as a separate commit against the newly read remote parent/tree with `force=false`; its final ref/tree/PR readback is reported in the worker completion handoff because the report cannot embed the hash of the commit that contains its own final readback. No pull, ordinary push, force-push, new branch or new PR was used.

## Phase 34 IvyeaAgent status/version compatibility

Phase 34 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187. No worker, workspace, branch or PR was created. Before implementation, the real frontend consumers in `client/src/api/settings.ts`, `client/src/api/ivyeaAgentAdmin.ts`, `AgentUpdateRow.tsx`, `IvyeaAgentDock.tsx` and `useConsoleModel.ts` were checked against `server/app/routers/ivyea_agent.py`, `server/app/services/ivyea_agent_service.py`, `agent_console.py` and the existing agent-neutral adapter boundaries. The selected slice was the smallest complete contract gap: local metadata-only status/version aliases plus explicit upgrade delegation; existing `/v1` runtime/search/diagnostics and existing business/media paths were not duplicated.

### Phase 34 implementation

- Added `node/ivyea-agent-compat.mjs` and connected it in `node/server.mjs` after auth handling and before the existing settings/data-source/read routes. The handler is authenticated, GET-only for status/version, and returns `false` when `IVYEA_OPS_BACKEND_URL` is configured so the existing FastAPI proxy remains authoritative.
- `GET /api/ivyea-agent/status` returns `ok=false`, `available=false`, `health=null`, a sanitized `base_url`, Boolean `token_configured` and `error=sidecar_required`; it reads only local settings/env metadata and never probes IvyeaAgent. `GET /api/ivyea-agent/version` returns blank `version`/`installed`/`latest`, `available=false`, `latest_known=false`, `update_available=false`, `frozen=false` and `error=sidecar_required`; Node never treats its own package version as the agent version.
- URL metadata accepts only HTTP(S), strips userinfo/query/fragment, and removes trailing slash. Tokens, SellerSprite credentials and other secret values are never returned; only the configured Boolean is exposed. Responses include `runtime=node-native`, `source=node_ivyea_agent_compat`, `fixture_only=true`, `external_transport=false`, `sidecar_probe=false`, `child_process=false`, redacted provenance and `sidecar_required/delegation=fastapi_sidecar` metadata.
- `POST /api/ivyea-agent/upgrade` and `GET /api/ivyea-agent/upgrade/progress` return explicit HTTP 501 delegated boundaries (`started=false`, `phase=idle`) without CLI, pip, GitHub, service restart, process control or network execution. Auth, service-control and all other `/api/ivyea-agent/*` paths remain delegated/unsupported/sidecar-required.
- Extended `node/ivyea-compat.mjs` health/bootstrap/manifest registration with `/api/ivyea-agent/status|version`, `ivyea_agent_status_local`, `ivyea_agent_version_local`, `ivyea_agent_upgrade=false`, `ivyea_agent_sidecar_fallthrough=true` and `boundaries.ivyea_agent_aliases`; `complete=false` and `not_complete=true` remain unchanged.
- Added `node/phase34.test.mjs` and `node/phase34-process-probe.mjs`, registered focused test/lint/process commands in `package.json`, and documented the boundary in README, CHANGELOG, CONFIG, deployment docs, ADR-0123 and this report.

### Phase 34 compatibility matrix

| Surface | Phase 34 status | Contract and boundary |
|---|---|---|
| `GET /api/ivyea-agent/status` without backend | `native` / `fixture-only` | Authenticated local metadata only; unavailable, `health=null`, URL redacted, token Boolean only, no probe or transport. |
| `GET /api/ivyea-agent/version` without backend | `native` / compatibility result | Authenticated blank version fields; no Node-package inference, CLI probe, release lookup or network. |
| `POST /api/ivyea-agent/upgrade` and `GET /upgrade/progress` without backend | `delegated` / `501 sidecar_required` | Explicit fail-closed idle response; no upgrade, pip, restart, process, or network side effect. |
| Configured `IVYEA_OPS_BACKEND_URL` for all four aliases | `delegated` | Existing FastAPI proxy receives the request unchanged and remains authoritative. |
| Auth, service-control, OAuth and other `/api/ivyea-agent/*` paths | `delegated` / `unsupported` | Not migrated in Phase 34; no silent removal or fake success. |
| URL userinfo/query/fragment, agent token, SellerSprite credentials | `disabled` / redacted | Only sanitized URL and `token_configured` Boolean can reach the response. |
| SellerSprite browser/storage/token access, Listing publish execution, LingXing operate and ERP writes | `disabled` / fail-closed | Required safety flags remain false; ERP listing evidence is `candidate_only_preview`. |

### Phase 34 security and verification

All Phase 34 focused tests and probes use temporary data roots, fixture auth/provider wiring, localhost HTTP and fresh isolated Node child processes. The injected `fetchImpl` throws if called; no real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, desktop shell, production service or external provider was contacted. Alice/Bob responses are compared to ensure this global configuration metadata does not become a user/session information channel; shared and isolated data directories are replayed independently, and encrypted tokens are checked for non-disclosure.

| Command/check | Result |
|---|---|
| `pnpm run test:phase34` | Passed on the focused run: 4/4 HTTP/security contract tests plus the fresh-process probe; verified 401, 405, URL/token redaction, no-network, global owner consistency, 501 upgrade boundary, incomplete metadata and FastAPI fixture fallthrough. |
| `pnpm test` | Passed; full Node suite `175/175`, with `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed; all registered isolated runtime, knowledge, MCP, business, lifecycle, settings and Phase 34 probes passed. |
| `pnpm run lint` | Passed; all registered Node syntax checks, including Phase 34 modules and touched runtime modules, passed. |
| `pnpm run typecheck` | Passed; `tsc -b --noEmit` completed. npm emitted the existing unknown config warnings for `verify-deps-before-run` and `_jsr-registry`. |
| `pnpm build` | Passed; client install, TypeScript build, Vite production build and asset pruning completed. Existing warnings remain: unknown npm configs, Browserslist data 7 months old, dynamic/static import notices, chunks over 500 kB, and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed; retained FastAPI/IvyeaAgent sidecar source compiled without errors. |
| `git diff --check` | Passed after all Phase 34 code and documentation edits. |
| Health/bootstrap/manifest/process probes | Passed; focused and explicit fresh-server probes returned 200, retained `complete=false`/`not_complete=true`, advertised status/version capabilities, kept SellerSprite browser/LingXing operation/Listing publish/ERP boundaries disabled or candidate-only, and made no network or child-process call. |
| Source project clean check | Passed; `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` returned `## main...origin/main` with no changes. |
| Python tests | Not passed because the environment has no pytest module: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`. |
| Docker | Not passed because Docker CLI `29.3.1` could not connect to the daemon: `Cannot connect to the Docker daemon at unix:///Users/lijiashuo/.docker/run/docker.sock. Is the docker daemon running?` No image verification is claimed. |
| Browser E2E | Not run because `google-chrome` is unavailable (`google-chrome: not found`); no browser success is claimed. |

Phase 34 remains a bounded status/version metadata slice. Issue 138 remains In Progress with `complete=false` and `not_complete=true`; this phase does not mark it Done and does not claim the full Node migration is complete.

### Phase 34 local synchronization readback

The local Phase 34 implementation commit is `33d58bf56f966cd6101928c1936026d42264a6cb` (`feat: add phase 34 ivyea agent status compatibility`). The existing fork ref `refs/heads/kiki905436-gif/mullet` was re-read immediately before synchronization at remote parent `092c69f4e09e383e46f1810589134357472672c6`, with remote base tree `fb4345b009a6bd69a21d956aebe50ef36a00e06d`; the Git Database API uploaded exactly 13 changed blobs, created tree `df26725ca3e5d9aec6b2228c6f9a5e12ed7de53f`, created commit `8ac1c6911d9fda4353cb6811448086b6ec323293` with that parent, and updated the existing ref with `force=false`. Ref readback points to `8ac1c6911d9fda4353cb6811448086b6ec323293`; recursive tree readback is `truncated=false` with `2170` entries and all 13 Phase 34 paths resolve to the local commit blob IDs.

PR #187 readback after the Phase 34 implementation synchronization is `state=OPEN`, base `main`, head `kiki905436-gif/mullet` at `8ac1c6911d9fda4353cb6811448086b6ec323293`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks 187 --repo Hector-xue/IvyeaOps` reported `no checks reported on the 'kiki905436-gif/mullet' branch` with exit code `1`. No CI success is claimed. This report-only amendment is being synchronized as a separate Git Database commit against the newly read remote parent/tree; its final ref/tree/PR readback is reported in the worker completion handoff because the report cannot embed the hash of the commit that contains its own final readback. No pull, ordinary push, force-push, new branch or new PR was used.

## Node Phase 35 IvyeaAgent skills aliases

Phase 35 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187 after the transient upstream `upstream_http2_stream_error`; no worker, workspace, branch or PR was created. Before implementation, the real frontend consumers in `client/src/api/ivyeaAgentAdmin.ts`, `Capabilities.tsx`, `Schedules.tsx` and `useConsoleCatalog.ts` were checked against `server/app/routers/ivyea_agent.py`, `server/app/services/ivyea_agent_service.py`, the existing `RuntimeService.compat` and the Phase 34 boundary. The selected bounded slice was the missing API alias contract for `GET /api/ivyea-agent/skills` and `GET /api/ivyea-agent/skills/search?q=...&limit=...`; live IvyeaAgent catalog, remote installation, untrusted skill execution and skill mutations were deliberately not duplicated.

### Phase 35 implementation

- Extended `node/ivyea-agent-compat.mjs` with authenticated GET-only skills list/search aliases. With no `IVYEA_OPS_BACKEND_URL`, the handler remaps only the compatibility request to `/v1/skills` or `/v1/skills/search`, preserves query parameters through an `Object.create(request)` wrapper, and passes the authenticated principal into the existing `RuntimeService.compat` instance. A configured backend returns `false` before local handling so the original path/query falls through once to FastAPI; a missing local runtime returns explicit HTTP `503 sidecar_required`.
- Extended `node/server.mjs` to pass the already-created runtime into the alias handler, and extended `node/ivyea-compat.mjs` route/capability/boundary metadata with `ivyea_agent_skills_list_local=true`, `ivyea_agent_skills_search_local=true`, `ivyea_agent_skill_mutations=false`, `ivyea_agent_skill_installation=false`, builtin-fixture list/search ownership and sidecar-required mutation/installation/data-gap text.
- Reused the existing `node/fixtures/ivyea-agent-skills.json`, `ivyea_compat.sqlite3`, `/v1/skills` handler and selection mutation. Node responses expose `source=node_fixture`, `trust_boundary=builtin_fixture_only`, `trust=builtin_fixture`, `executable=false`, `installable=false`, `external_transport=false` and `sidecar_required=false`; selection remains principal owner + exact `x-ivyea-session` scoped and persists across a fresh process.
- Added `node/phase35.test.mjs` with five HTTP/security contract tests and `node/phase35-process-probe.mjs` for shared/isolated fresh-process replay; registered both in `package.json` lint, full test, process and `test:phase35` commands. The tests use temporary data roots, fixture auth/provider wiring, localhost and a `fetchImpl` that throws on network use; no real IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, desktop shell or production service was contacted.
- Updated README, CHANGELOG, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, ADR index and added [ADR-0124](../decisions/0124-node-phase-thirty-five-ivyea-agent-skills-alias-boundary.md). `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the FastAPI sidecar path remain retained.

### Phase 35 compatibility matrix

| Surface | Phase 35 status | Contract and boundary |
|---|---|---|
| `GET /api/ivyea-agent/skills` | `node_native` / `builtin_fixture_only` | Authenticated list backed by the existing local fixture/store; no live agent probe or external transport. |
| `GET /api/ivyea-agent/skills/search` | `node_native` / `builtin_fixture_only` | Authenticated bounded `q`/`limit` search reusing the same `/v1` handler and store. |
| `/v1/skills/:id/select` | Existing local fixture mutation | Selection persists by principal owner and exact session; no new mutation alias was added. |
| Skill mutation, remote installation and untrusted `SKILL.md` execution | `sidecar_required` / `disabled` | Node never reads `~/.ivyea/skills`, installs remote content, executes skills or starts external commands. |
| Live IvyeaAgent catalog and agent skill store | `delegated` / `sidecar_required` | FastAPI remains authoritative when `IVYEA_OPS_BACKEND_URL` is configured. |
| Configured backend aliases | `delegated` | Original path/query is proxied once by the existing FastAPI route; Node does not issue a second request. |
| Missing local compatibility runtime | `sidecar_required` | HTTP 503 with `skills=[]`, `external_transport=false` and `child_process=false`; no fake success. |

### Phase 35 security and verification

The focused tests cover authenticated list/search response shape, Alice/Bob global fixture equality, URL/token/SellerSprite secret redaction, GET-only 405 with `Allow: GET`, unknown install path 503, backend fallthrough, incomplete metadata, runtime-unavailable 503 and owner/session selection isolation. The fresh-process probe writes a selection in one child, replays it in another child for the same owner/session, rejects the same session for Bob and another session for Alice, and confirms a separate data directory remains unselected. All local calls use fixture/mock/offline/no-network wiring; the injected fetch implementation would throw if called, and the Phase 35 responses and metadata contain no child-process or external transport capability.

| Command/check | Result |
|---|---|
| `pnpm run test:phase35` | Passed: 5/5 Phase 35 HTTP/security tests plus `phase35-process-probe`; probe reported builtin skills and owner/session selection replayed across a fresh process, isolated dataDir stayed unselected, and no network was used. |
| `pnpm test` | Passed: `180/180` Node tests, `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed: all registered runtime, knowledge, MCP, business, lifecycle, settings, Phase 32-34 and Phase 35 fresh-process probes. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including Phase 35 modules. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; npm emitted existing unknown config warnings for `verify-deps-before-run` and `_jsr-registry`. |
| `pnpm build` | Passed: client install, TypeScript build, Vite production build and asset pruning completed. Existing warnings remain for npm config, Browserslist data 7 months old, dynamic/static imports, chunks over 500 kB and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed. |
| Explicit fresh-server health/bootstrap/manifest/safety probe | Passed: `/v1/health`, `/v1/system/bootstrap`, `/v1/manifest` and skills alias returned 200; `complete=false`, `not_complete=true`, `no_external_network=true`, skills count `3`, SellerSprite browser `false`, Listing publish `false`, ERP evidence `candidate_only_preview`, injected network calls `0`. |
| Source project clean check | Passed: `git -C /Users/lijiashuo/projects/IvyeaOps status --short --branch` returned `## main...origin/main` with no changes. |
| Python tests | Not passed: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest` (exit code `1`). No Python test success is claimed. |
| Docker | Not passed: Docker CLI `29.3.1` is installed, but `docker info` returned `Cannot connect to the Docker daemon at unix:///Users/lijiashuo/.docker/run/docker.sock. Is the docker daemon running?` (exit code `1`). No image verification is claimed. |
| Browser E2E | Not run: `google-chrome --version` returned `bash: line 1: google-chrome: command not found` (exit code `127`). No browser success is claimed. |

### Phase 35 local and remote synchronization readback

The local Phase 35 implementation commit is `e90daf4269aa0a84530baa53846d5919abcc4812` (`feat: add phase 35 ivyea agent skill aliases`). Immediately before synchronization, the existing fork ref `refs/heads/kiki905436-gif/mullet` in `kiki905436-gif/IvyeaOps` was re-read at remote parent `f882967a51446413b08fad61a920b887e75970c7` with remote base tree `aa7fc2e3f917a2b61d3fcafed04f580f073bb493`. Git Database API uploaded exactly 12 changed blobs, created tree `69c21e8f6c7217b8c2ff600b7b9091a47d276d53`, created commit `fc94852c590f35454374fcbffd325f1d014ce86c` with that parent, and updated the existing ref with `force=false` (no ordinary push, pull or force-push). Ref readback points to `fc94852c590f35454374fcbffd325f1d014ce86c`; recursive tree readback is `truncated=false` with `2173` entries, and all 12 Phase 35 paths resolve to blob IDs matching the local files.

PR #187 readback after the Phase 35 implementation synchronization is `state=OPEN`, base `main`, head `kiki905436-gif/mullet` at `fc94852c590f35454374fcbffd325f1d014ce86c`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks 187 --repo Hector-xue/IvyeaOps` reported `no checks reported on the 'kiki905436-gif/mullet' branch` with exit code `1`. No CI success is claimed.

This Phase 35 section is bounded: issue 138 remains In Progress with `complete=false` and `not_complete=true`; this phase does not mark it Done and does not claim full Node.js migration or IvyeaAgent parity. The existing safety boundaries remain `sellersprite_browser_enabled=false`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence `candidate_only_preview`, and retained FastAPI sidecar compatibility. A report-only amendment is being synchronized against the newly read remote parent/tree; its final ref/tree/PR readback is reported in the worker completion handoff because this report cannot embed the hash of the commit that contains its own final readback.

## Node Phase 36 IvyeaAgent model-provider aliases

Phase 36 resumed in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and PR #187 after the transient upstream `upstream_http2_stream_error` and quota-blocked retries. No worker, workspace, branch or PR was created. Before implementation, the current remote PR ref/tree and local worktree were compared: the remote fork ref was `e6f1ebc0a15ee337475351be3fb81e8665194db1` with tree `2ab3adbcb1d308c06d8e96e5ec896126e31b0405`; local `HEAD=77df8b2d54ca83d3a4f5dcdc6cb0ad04e113cbeb` had the same tree, so a read-only `git fetch --no-tags fork refs/heads/kiki905436-gif/mullet` was used for confirmation and no reset, checkout, pull, merge, ordinary push or overwrite occurred. The workspace had the existing 13 Phase 36 modified/untracked paths; all were retained and understood. Issue 138 remains In Progress in the migration state, with `complete=false` and `not_complete=true`.

### Phase 36 route and consumer inventory

- The real Python contract in `server/app/routers/ivyea_agent.py` is `GET /model/providers`, `GET /model/providers/{provider_id}/models` with the `refresh` query parameter, and the separate `POST /model/providers/{provider_id}/probe`. `server/app/services/ivyea_agent_service.py` confirms that the live service calls `/v1/model/providers`, URL-encodes `provider_id`, and adds `refresh=1` for refresh requests.
- The real frontend consumers are `client/src/api/ivyeaAgentAdmin.ts::ivyeaModelProviders()` and `ivyeaProviderModels(providerId, refresh)`, `client/src/pages/workbench/capabilities/BrainProviders.tsx`, and `client/src/components/console/ModelPicker.tsx`. The picker reads `d.catalog.models`, so the compatibility alias preserves the frontend envelope `{ok: true, catalog: {...}}` instead of returning only the direct Node model object.
- Phase 35 skills list/search/selection were not duplicated. Live catalog discovery, provider probe, OAuth/subscription authentication, installation, untrusted skill execution, external providers and external MCP remain delegated or sidecar-owned.

### Phase 36 implementation

- Added authenticated GET-only handling for `/api/ivyea-agent/model/providers` and `/api/ivyea-agent/model/providers/{provider_id}/models` in `node/ivyea-agent-compat.mjs`. The aliases reuse `modelProviderCatalog()` and `modelProviderModels()` from the existing `node/model-config.mjs` catalog; no second provider store, cache, transport or network client was introduced.
- The provider list returns redacted static metadata for the Node catalog providers `fixture`, `deepseek`, `openai` and `openai-compatible`, with `source=node_model_catalog`, `fixture_only=true`, `external_transport=false`, sanitized active health and no API key/header values. Known sidecar-only providers return `501 sidecar_required`; unknown providers return `404 model_provider_not_found`.
- Provider detail returns `{ok: true, catalog: {...}}` with `catalog.provider_id` and `catalog.models` for the actual `ModelPicker` contract. `refresh=1` for the fixture provider is a static replay with `refresh_requested=true` and `refresh_executed=false`; refresh for non-fixture providers returns `501 sidecar_required` rather than pretending discovery occurred. Malformed encoded IDs return `400 invalid_provider_id`.
- The aliases require authentication, accept GET only with `Allow: GET`, return `503 sidecar_required` with `providers=[]` or `catalog=null` when the local runtime is absent, preserve the exact original path/query for FastAPI fallthrough when `IVYEA_OPS_BACKEND_URL` is configured, and never issue network requests or child processes. `node/ivyea-compat.mjs` registers the routes and capability/boundary metadata while retaining `complete=false` and `not_complete=true`.
- Added `node/phase36.test.mjs` with five focused HTTP/security tests and `node/phase36-process-probe.mjs` with isolated fresh-process/shared-data-root checks. Updated `package.json` to register syntax, full test, process and `test:phase36` commands.
- Updated `README.md`, `CHANGELOG.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, `docs/decisions/README.md`, amended ADR-0124 with verified desktop architecture facts, and added ADR-0125. `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies remain retained.

### Phase 36 compatibility matrix

| Surface | Phase 36 status | Contract and boundary |
|---|---|---|
| `GET /api/ivyea-agent/model/providers` | `node_native` / `node_local_sanitized_metadata` | Authenticated static catalog from the existing Node model catalog; active health is redacted and no external transport occurs. |
| `GET /api/ivyea-agent/model/providers/{provider_id}/models` | `node_native` / `node_local_sanitized_metadata` | Authenticated provider detail with the frontend `{ok,catalog}` envelope and string `catalog.models`. |
| Fixture `refresh=1` | `node_native` / static replay | Returns the fixture catalog with `refresh_executed=false`; it does not claim a live refresh. |
| Non-fixture refresh and `POST .../probe` | `sidecar_required` / `501` | Live catalog refresh, provider probing and provider auth remain FastAPI-owned. |
| Known sidecar-only provider model detail | `sidecar_required` / `501` | Providers such as `openrouter`, `siliconflow`, `dashscope`, `zhipu`, `groq` and `together` are not fabricated locally. |
| Unknown or malformed provider ID | `404` or `400` | Unknown IDs return `model_provider_not_found`; malformed URL encoding returns `invalid_provider_id`. |
| Configured `IVYEA_OPS_BACKEND_URL` | `delegated` | Node falls through without local handling; FastAPI receives the original path and query once. |
| Missing local runtime | `sidecar_required` / `503` | Node returns an explicit unavailable response with no fake catalog or transport. |
| SellerSprite, Listing publish, LingXing and ERP writes | `disabled` / `candidate_only_preview` | `SELLERSPRITE_BROWSER_ENABLED=false`, browser/storage/token/API proxy access false, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, LingXing operation writes disabled, ERP evidence remains candidate-only preview. |
| FastAPI sidecar and desktop runtime | `retained` / `delegated` | Dockerfile/Compose/Python/IvyeaAgent compatibility remains; IvyeOps shares only versioned protocol/schema with the private Electron desktop runtime and does not import `@sunward/*`. |

### Phase 36 security and verification

The focused tests cover authentication, GET-only method enforcement, `Allow: GET`, sanitized API-key/header metadata, fixture and non-fixture refresh semantics, sidecar-only and unknown providers, malformed IDs, missing-runtime 503, exact FastAPI path/query fallthrough and incomplete compatibility metadata. The fresh-process probe used separate child processes and shared/isolated data roots, an injected fetch implementation that throws on any network use, and confirmed deterministic sanitized metadata, fixture models, zero network calls and sidecar-required refresh. No real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, desktop Shell or production service was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase36` | Passed: 5/5 focused Phase 36 HTTP/security tests plus the fresh-process probe; probe reported sanitized provider metadata and fixture models identical across fresh processes/data roots, refresh stayed sidecar-required, and no network was used. |
| `pnpm test` | Passed: `185/185` Node tests, `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed after the final Phase 35 compatibility-text correction: every registered process probe through Phase 36 passed, including `phase36-process-probe`. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including Phase 36 modules. |
| `pnpm run typecheck` | Passed after the build's `npm ci` restored the client dependency tree: `tsc -b --noEmit`; npm emitted existing unknown-config warnings for `verify-deps-before-run` and `_jsr-registry`. An earlier pre-install invocation failed only because the local client dependency tree lacked TypeScript lib/katex/trusted-types definitions. |
| `pnpm build` | Passed: client `npm ci`, TypeScript build, Vite production build and asset pruning completed. Existing warnings remain for npm config, Browserslist data 7 months old, dynamic/static imports, chunks over 500 kB and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed before commit and after synchronization. |
| Explicit fresh-server health/bootstrap/manifest/safety probe | Passed: `/v1/health`, `/v1/system/bootstrap` and `/v1/manifest` returned 200; `complete=false`, `not_complete=true`; provider alias capabilities were advertised; SellerSprite browser and listing publish remained false, LingXing operation writes were disabled, ERP evidence was `candidate_only_preview`, and injected network calls were `0`. |
| Source project clean check | Passed: `/Users/lijiashuo/projects/IvyeaOps` remained `## main...origin/main` with no changes. |
| Python tests | Not passed: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest` (exit code `1`). No Python test success is claimed. |
| Docker | Not passed: Docker CLI `29.3.1` is installed, but `docker info` returned `Cannot connect to the Docker daemon at unix:///Users/lijiashuo/.docker/run/docker.sock. Is the docker daemon running?` (exit code `1`). No image verification is claimed. |
| Browser E2E | Not run: no `google-chrome`, `chromium` or `chromium-browser` binary was available (exit code `127`). No browser success is claimed. |

### Phase 36 architecture evidence and remaining boundaries

Verified `sunward-desktop` evidence remains bounded: `apps/runtime-daemon/src/index.ts` is launched by Electron Main through `apps/desktop/src/main/runtime/runtime-daemon-connection.ts` with `ELECTRON_RUN_AS_NODE=1` and stdio/NDJSON transport; Creative Space uses `packages/creative-space/runtime/embedded-runtime-entry.ts` and Electron `ipcMain`, `webContents`, preload channels and renderer lifecycle. `@sunward/chat-core`, `@sunward/claude-provider`, `@sunward/local-storage` and `@sunward/runtime-contracts` are private/internal client assembly packages, not a confirmed independently deployable server harness. IvyeOps therefore remains an independent server-side Node runtime, shares only versioned protocol/schema with desktop clients, and keeps server sessions, approvals, policy, audit and recovery authoritative. A future desktop integration must be a narrow allowlisted Desktop Adapter over HTTPS/SSE/WebSocket; Electron Main, renderer, preload, desktop Shell, local credentials and browser automation remain outside this server.

This phase does not migrate live IvyeAgent provider discovery, provider probing, OAuth/subscription auth, model catalog transport, skills installation/execution, external MCP, real Amazon/LingXing/ERP/Feishu/SIF transports, SellerSprite browser/storage/API access, Listing publish execution, ffmpeg/media sidecar processing, desktop execution or service control. `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and compatibility dependencies remain in the repository. No Node-only success is treated as full IvyeAgent parity; Issue 138 remains In Progress with `complete=false` and `not_complete=true`.

### Phase 36 local and remote synchronization readback

After the pre-implementation comparison, the local implementation commit was `3e303a0978e079011cc35e104acd5f665563a90e` with tree `e6635be9e6f45ee777b73ceb2819f2141d8145a4`. Immediately before Git Database synchronization, the fork ref was re-read at remote parent `e6f1ebc0a15ee337475351be3fb81e8665194db1` with base tree `2ab3adbcb1d308c06d8e96e5ec896126e31b0405`. Git Database API uploaded exactly 13 changed blobs, created tree `e6635be9e6f45ee777b73ceb2819f2141d8145a4`, created remote commit `422ee60b388ce8b60cc21388514bdd1ea055be52` with parent `e6f1ebc0a15ee337475351be3fb81e8665194db1`, and updated `refs/heads/kiki905436-gif/mullet` with `force=false`. No ordinary push, pull, force-push, new branch or new PR was used. Recursive tree readback is `truncated=false` with `2176` entries; all 13 Phase 36 paths have local blob IDs matching the remote tree. The local worktree is clean at the implementation commit.

PR #187 final implementation readback is `state=OPEN`, base `main`, head `kiki905436-gif/mullet` at `422ee60b388ce8b60cc21388514bdd1ea055be52`, `mergeable=MERGEABLE`, `mergeStateStatus=UNSTABLE`, and `statusCheckRollup=[]`. The commit status API returned `state=pending`, `statuses=[]`, `total_count=0`; the check-runs API returned `total_count=0` with no runs; and `gh pr checks 187 --repo Hector-xue/IvyeaOps` reported `no checks reported on the 'kiki905436-gif/mullet' branch` with exit code `1`. No CI success is claimed. The migration report itself is now being synchronized as a separate report-only amendment against this implementation commit; its final ref/tree/PR readback is recorded in the worker completion handoff because the report cannot embed the hash of the commit that contains its own final readback.

## Node Phase 37 IvyeaAgent ops-tools metadata alias

Phase 37 resumed in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and existing PR #187. No workspace, branch, worker or PR was created. The route was selected after the Phase 35 skills aliases and Phase 36 model-provider aliases by inventorying the real FastAPI route and frontend consumer: `server/app/routers/ivyea_agent.py` defines authenticated `GET /api/ivyea-agent/ops-tools` with `module` and `query`, `agent_console.py` delegates to the dynamic `ivyea_ops_tools.list_tools()` catalog and strips `parameters`, while `client/src/api/ivyeaAgentAdmin.ts::ivyeaOpsTools()`, `useConsoleCatalog.ts` and `stepLabels.ts::primeOpsToolLabels()` consume the metadata for human-readable console labels. The separate `POST /api/ivyea-agent/ops-tools/call` execution route was intentionally excluded.

### Phase 37 implementation

- Added `node/fixtures/ivyea-agent-ops-tools.json` with 25 curated safe read-only or candidate-preview label rows covering the frontend-relevant modules. No destructive, publish, SellerSprite browser/API, LingXing operate, ERP write or other external execution rows are advertised.
- Added `node/ivyea-ops-tools.mjs` to load and validate the fixture, reject malformed/secret-bearing/destructive/parameterized rows, deduplicate names, bound text/counts, apply exact module/board and case-insensitive query filtering, and build deterministic metadata-only responses. Rows carry `source=node_fixture`, `fixture_only=true`, `metadata_only=true`, `executable=false`, `sidecar_required=true` and `execution=fastapi_sidecar`; the route-level metadata says `source=node_ivyea_ops_tools_fixture`, `execution_available=false`, `execution_delegation=fastapi_sidecar`, `permission_filtering=fastapi_sidecar`, `dynamic_catalog=fastapi_sidecar`, `external_transport=false` and fixed redacted `metadata_only` principal.
- Extended `node/ivyea-agent-compat.mjs` with exact authenticated GET-only `/api/ivyea-agent/ops-tools` handling. Configured `IVYEA_OPS_BACKEND_URL` falls through before local authentication/response and preserves the original path/query; non-GET returns `405 Allow: GET`; missing local runtime returns `503 sidecar_required` with an explicit unavailable catalog.
- Extended `node/ivyea-compat.mjs` compatibility route/capability/boundary metadata and registered `node/phase37.test.mjs` plus `node/phase37-process-probe.mjs` in `package.json`. Existing `node/server.mjs`, `node/runtime.mjs` and `node/runtime-safety.mjs` remain the dispatch, compatibility and fail-closed safety authorities; no frontend source, provider client, child process, transport, desktop integration or production business integration was added.
- Added `README.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, `CHANGELOG.md`, ADR-0126 and this report section. `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies remain retained.

### Phase 37 compatibility matrix

| Surface | Phase 37 status | Contract and boundary |
|---|---|---|
| `GET /api/ivyea-agent/ops-tools` | `node_native` / `static_metadata_only` | Authenticated GET with the real `module` and `query` parameters; deterministic sanitized fixture labels for console rendering. |
| `module` / `query` filtering | `node_native` / bounded | Exact module or board match and case-insensitive query match over name/module/board/title/description; no dynamic principal lookup. |
| Returned rows | `metadata_only` / `sidecar_required` | Every row is non-executable and delegates execution to FastAPI; no parameters or secrets are exposed. |
| `POST /api/ivyea-agent/ops-tools/call` | `sidecar_required` / not implemented | Node does not execute tools, start processes or contact any transport. |
| Dynamic catalog and permission filtering | `sidecar_required` | Python registry remains authoritative for live inventory, principal-aware visibility, parameters and risk policy. |
| Configured `IVYEA_OPS_BACKEND_URL` | `delegated` | Node returns false before local auth/response; FastAPI receives the original path/query once. |
| Missing local runtime or unsafe method | `503` / `405` | Explicit `sidecar_required` unavailable response or `Allow: GET`; no fake success. |
| SellerSprite, Listing publish, LingXing and ERP writes | `disabled` / `candidate_only_preview` | Browser/storage/cookie/localStorage/sessionStorage/token/API proxy false; publish and LingXing writes disabled; ERP evidence candidate-only. |
| FastAPI sidecar and desktop runtime | `retained` / `delegated` | Dockerfile/Compose/Python/IvyeaAgent compatibility remains; IvyeOps shares only versioned protocol/schema with private Electron desktop assembly. |

### Phase 37 security and verification

The focused suite covers authentication, deterministic 25-row response shape, module/query filtering, cross-user and cross-data-root equality, secret redaction, no execution/network behavior, GET-only `405` with `Allow: GET`, missing-runtime `503`, exact FastAPI path/query fallthrough, and incomplete health/manifest/safety metadata. The fresh-process probe spawns independent Node children against shared and isolated temporary data roots with injected fetch implementations that throw on use; it compares complete and filtered catalogs, checks metadata boundaries and secret absence, and reports `network_calls=0`. No real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser automation, desktop Shell or production service was contacted.

| Command/check | Result |
|---|---|
| `pnpm run test:phase37` | Passed after documentation edits: 6/6 focused Phase 37 HTTP/security tests plus the fresh-process probe; deterministic catalog/filtering, execution sidecar boundary and zero network were reported. |
| `pnpm test` | Passed: `191/191` Node tests, `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed: all registered runtime, knowledge, MCP, business, lifecycle, settings, Phase 32-37 fresh-process probes, including `phase37-process-probe`. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including Phase 37 modules. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; npm emitted existing unknown-config warnings for `verify-deps-before-run` and `_jsr-registry`. |
| `pnpm build` | Passed: `npm ci`, TypeScript build, Vite production build and asset pruning completed. Existing warnings remain for npm config, stale Browserslist data, dynamic/static imports, chunks over 500 kB and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed after removing one report EOF blank line. |
| Explicit health/bootstrap/manifest/safety/no-network probe | Passed: all four endpoints returned `200`; `complete=false`, `not_complete=true`; manifest included the ops-tools route; SellerSprite browser and Listing publish remained false, LingXing operation writes were disabled, ERP evidence was `candidate_only_preview`, filtered catalog returned 2 rows, and injected network calls were `0`. |
| Source-project clean check | Passed: `/Users/lijiashuo/projects/IvyeaOps` remained `## main...origin/main` with no changes. |
| Python tests | Previously unavailable: `python3 -m pytest --version` reports `No module named pytest`; no Python pytest success is claimed. |
| Docker | Previously unavailable: Docker CLI exists but `docker info` cannot connect to the local Docker daemon; no image verification is claimed. |
| Browser E2E | Previously unavailable: no `google-chrome`, `chromium` or `chromium-browser` binary; no browser success is claimed. |

### Phase 37 architecture, issue state and remaining boundaries

The GitHub REST read immediately before this report section returned Issue `#138` titled `记忆管理页：知识库工作台多一个「记忆」标签` with latest `updated_at=2026-08-27T14:46:06Z`, `state=closed`, no labels and no linked project item/Version field. That historical GitHub issue state is distinct from the Issue 138 migration state tracked by this repository report: the migration remains **In Progress**, with `complete=false` and `not_complete=true`; this phase does not mark the migration Done and does not claim full Node.js migration or full IvyeAgent parity.

The independent-server boundary remains unchanged. Verified sunward-desktop evidence is limited to an Electron Main-launched runtime-daemon using `ELECTRON_RUN_AS_NODE=1` and stdio/NDJSON, plus an Electron Main embedded Creative Space runtime using ipcMain/webContents/preload/renderer lifecycle. Private `@sunward/chat-core`, `@sunward/claude-provider`, `@sunward/local-storage` and `@sunward/runtime-contracts` packages are client assembly, not a confirmed independently deployable server harness; IvyeOps shares only versioned protocol/schema and does not import them or use Electron Main/renderer/preload, desktop Shell, local credentials or browser automation.

This phase does not migrate live permission-aware IvyeAgent ops-tools discovery, tool parameters, `POST /ops-tools/call`, real tool execution, external MCP, Amazon/LingXing/ERP/Feishu/SIF transports, SellerSprite browser/storage/API access, Listing publish, ffmpeg/media sidecar processing, desktop execution or service control. Runtime safety remains `sellersprite_browser_enabled=false`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence `candidate_only_preview`, and `external_writes=false`. The FastAPI authenticated sidecar and its Docker/Python/IvyeaAgent compatibility path remain required for the omitted semantics.

### Phase 37 local and remote synchronization readback

The exact local Phase 37 implementation commit is `1bb44f078d00377b3a2b446e27ba4abd4eb64e7d` with tree `36a395433f266ff0ae84027080e5d33f7de340cb`; its pre-documentation implementation baseline was `841a9d47b6089be78dfc2b92125f600f8090a835` with tree `5e5386fb127a5669473c969563d8a38d6f6596eb`. Immediately before final Git Database synchronization, the existing fork ref and PR head will be re-read; synchronization must upload changed blobs, create a tree and commit against the current remote parent, and update `refs/heads/kiki905436-gif/mullet` only with `force=false`. No ordinary push/pull, force-push, reset, checkout, new branch, new worker or new PR is permitted. The final ref/tree/PR/status/check-run readback is recorded in the worker completion handoff because a commit cannot embed its own final commit hash; no CI success is claimed without an actual status/check-run.

## Node Phase 38 IvyeAgent console workspaces alias

Phase 38 continued in the existing `/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet` workspace, existing `kiki905436-gif/mullet` branch and existing PR #187. No workspace, branch, worker or PR was created. The route was selected from the authoritative FastAPI inventory and a real frontend consumer: `server/app/routers/ivyea_agent.py` defines authenticated `GET /api/ivyea-agent/console/workspaces`, `server/app/services/agent_console.py::console_workspace_list()` delegates to `console_sessions.list_workspaces(principal, is_admin)`, and `client/src/api/consoleSessions.ts::consoleWorkspaces()` consumes the `{ok, workspaces}` response. The actual UI consumer is `client/src/pages/workbench/Capabilities.tsx`, where the presets editor loads the workspace names as selectable options. Related `/console/sessions` and workspace write flows remain outside this alias so Phase 38 does not duplicate a different contract.

### Phase 38 implementation

- Extended `node/ivyea-agent-compat.mjs` with exact authenticated `/api/ivyea-agent/console/workspaces` routing. The collection `GET` reuses `runtime.compat.consoleWorkspaces(principal)`, returns `{ok: true, workspaces}` and maps every row to bounded `name`, empty `path` and boolean `builtin`; it never exposes a host filesystem path. Node-only collection `POST` returns HTTP `501` with `sidecar_required` and `executed:false`. Named `DELETE /console/workspaces/{name}` returns the same explicit sidecar boundary. Unsupported methods return `405` with `Allow: GET, POST` for the collection or `Allow: DELETE` for a named route. Missing local runtime returns `503 sidecar_required` with an empty workspace list. A configured `IVYEA_OPS_BACKEND_URL` falls through before local authentication so the original method, path, query and body are proxied to FastAPI exactly once.
- Reused the existing `compat_workspaces` SQLite fixture store through `IvyeaCompatibilityService.consoleWorkspaces(principal)`. The local read always includes the built-in default workspace and only includes fixture rows matching both owner and tenant. `x-ivyea-session` is deliberately non-scoping for this route (`session_scoped=false`); it cannot widen owner or tenant visibility. Even a legacy path-bound fixture row is returned as `path:""`.
- Extended `node/ivyea-compat.mjs` route inventory, capability flags and boundary metadata with `ivyea_agent_console_workspaces_local=true`, owner/tenant scope, non-session scope, redacted paths, disabled writes, `node_fixture_owner_tenant_scoped_redacted`, `console_workspaces_writes=sidecar_required`, `console_workspaces_paths=sidecar_required` and `console_workspaces_session_scope=not_applicable`. Runtime safety remains fail-closed: SellerSprite browser/storage/cookie/localStorage/sessionStorage/token/API proxy false, listing publish false, LingXing operation writes disabled, ERP listing evidence `candidate_only_preview` and external writes false.
- Added `node/phase38.test.mjs` and `node/phase38-process-probe.mjs`, registered them in `package.json`, and updated `README.md`, `docs/CONFIG.md`, `docs/deploy/skg-ai.md`, `CHANGELOG.md`, ADR-0127 and this migration report. `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies remain retained.

### Phase 38 compatibility matrix

| Surface | Phase 38 status | Contract and boundary |
|---|---|---|
| `GET /api/ivyea-agent/console/workspaces` | `node_native` / fixture read | Authenticated collection read with the real route and `{ok, workspaces}` response shape; default plus owner/tenant-scoped fixture names. |
| Workspace rows | `node_native` / redacted | `name` is bounded, `builtin` is boolean and `path` is always empty; no host path, secret, token or session data crosses the Node boundary. |
| Owner and tenant filtering | `node_native` / enforced | Ordinary principals see the built-in default plus rows matching their owner and tenant; another owner or tenant is not visible. |
| `x-ivyea-session` | `not_applicable` | The route has no `session_id` contract; changing the header does not alter the same principal's result or grant access. |
| `POST /api/ivyea-agent/console/workspaces` | `501 sidecar_required` | FastAPI remains authoritative for administrator checks, absolute existing path validation and physical binding; Node never writes. |
| `DELETE /api/ivyea-agent/console/workspaces/{name}` | `501 sidecar_required` | Delete semantics remain FastAPI-owned; Node reports explicit delegation instead of fake success. |
| Unsupported methods | `405` | Collection and named routes expose precise `Allow` headers; no method is silently accepted. |
| Configured `IVYEA_OPS_BACKEND_URL` | `delegated` | Local alias returns `false` before local auth/response and preserves method/path/query/body for one FastAPI sidecar request. |
| Missing local runtime | `503 sidecar_required` | Empty list with explicit unavailable metadata; no fabricated workspace data. |
| SellerSprite, Listing publish, LingXing, ERP | `disabled` / `candidate_only_preview` | No browser storage, cookies, tokens, API proxy, product/publish execution or production writes are enabled. |

### Phase 38 security, process and no-network verification

The focused suite covers unauthenticated rejection, exact response shape, default workspace behavior, owner/tenant isolation, different `x-ivyea-session` headers not escalating scope, redaction of a path-bound fixture and sensitive path text, explicit `501 sidecar_required` write responses with `executed:false`, negative `405` method boundaries and `Allow` headers, missing-runtime `503`, exact FastAPI fallthrough for method/path/query/body, and preservation of the previous model-provider route boundary. The fresh-process probe starts independent Node children in `seed`, `replay` and `isolated` modes with temporary data roots. It proves fixture persistence across fresh processes, owner/tenant filtering and path redaction after replay, no cross-root leakage, session-header non-escalation and sidecar-required writes. Each child receives an injected fetch implementation that throws if called; the final probe reported `network_calls=0`.

| Command/check | Result |
|---|---|
| `pnpm run test:phase38` | Passed: 4/4 focused Phase 38 HTTP/contract/security tests plus the fresh-process probe. |
| `pnpm test` | Passed: `195/195` Node tests, `0` failures, cancellations or skips. |
| `pnpm run test:process` | Passed: all registered fresh-process probes, including `phase38-process-probe`; shared replay and isolated-root checks reported zero injected network calls. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including the Phase 38 modules. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; existing npm unknown-config warnings were emitted but did not fail the check. |
| `pnpm build` | Passed: production client build completed. Existing warnings remain for npm config, stale Browserslist data, dynamic/static imports, large chunks and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed for the Phase 38 changes. |
| Explicit health/bootstrap/manifest/safety/no-network probe | Passed: health, bootstrap, manifest and workspace responses returned HTTP 200; `complete=false`, `not_complete=true`; workspace count was 1; SellerSprite browser and listing publish were false, LingXing operation writes were disabled, ERP evidence was `candidate_only_preview` and injected `network_calls=0`. |
| Source-project clean check | Passed: `/Users/lijiashuo/projects/IvyeaOps` remained `## main...origin/main` with no changes. |
| Python tests | Unavailable: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`; no pytest success is claimed. |
| Docker | Unavailable: Docker CLI `29.3.1` is installed, but `docker info` cannot connect to `unix:///Users/lijiashuo/.docker/run/docker.sock`; no image verification is claimed. |
| Browser E2E | Unavailable: `google-chrome`, `chromium` and `chromium-browser` were not found; no browser success is claimed. |
| GitHub checks | No checks were reported by the PR status/check-runs APIs at the time of the Phase 38 validation; no CI success is claimed. |

### Phase 38 issue state, architecture and remaining boundaries

The latest REST read of Issue `#138` immediately before this Phase 38 report work returned title `记忆管理页：知识库工作台多一个「记忆」标签`, `state=closed`, `updated_at=2026-08-27T14:46:06Z`, `closed_at=2026-08-27T14:46:03Z`, no labels and no project URL. A separate GitHub GraphQL Version read was attempted and failed because the available token lacks the required `read:project` scope; errors included `The 'title' field requires ... read:project`, so the current Project Version cannot be truthfully reported or inferred. That GitHub issue state remains distinct from the repository migration state: this migration remains **In Progress**, with `complete=false` and `not_complete=true`.

The Node alias does not read the live Python workspace index, call IvyeAgent, access physical directories or execute workspace tools. FastAPI remains required for live workspace discovery, administrator-wide visibility, path validation, filesystem binding, creation, deletion, live session/index semantics and all omitted provider/tool transports. No real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, MCP, desktop Shell, browser automation or production service was contacted. This phase does not claim full Node.js migration or full IvyeAgent parity.

### Phase 38 synchronization record

Before Phase 38 implementation work, the existing workspace was checked at `HEAD=6b02546337c7107576ca5cede5faf39c7f10485c` with local tree `fcded6ff78a575485fe41c089bfe47b6446ea307`; the worktree was clean. PR #187 was read at head repository `kiki905436-gif/IvyeaOps`, head ref `kiki905436-gif/mullet`, head `c9fc5d31f7b51e55a0287199f5aa7f176e3a2d61`, and the remote commit tree was `fcded6ff78a575485fe41c089bfe47b6446ea307`. A non-destructive `git fetch --no-prune fork 'refs/heads/kiki905436-gif/mullet:refs/remotes/fork/kiki905436-gif/mullet'` refreshed tracking; no reset, checkout, pull, rebase, force-push, overwrite, new branch or new PR was used. After that synchronization, local HEAD/tree remained the same and the only worktree changes were the pre-existing Phase 38 implementation draft and its documentation/tests.

The exact local Phase 38 implementation commit is `3bdd91b65698f49e0ca233eb26ec0587e940339b` with local tree `64330254ddcfd897d5f0bc665401c4eaca1d334e`. Immediately before Git Database synchronization, PR #187 and `refs/heads/kiki905436-gif/mullet` were both at remote parent `c9fc5d31f7b51e55a0287199f5aa7f176e3a2d61` with tree `fcded6ff78a575485fe41c089bfe47b6446ea307`. Using the existing fork and `force=false`, Git Database created remote commit `e6da768532f9b1c3a7e6174ef2c300518d91e62f` with parent `c9fc5d31f7b51e55a0287199f5aa7f176e3a2d61`, tree `64330254ddcfd897d5f0bc665401c4eaca1d334e`, and updated `refs/heads/kiki905436-gif/mullet` to that SHA. Recursive tree readback returned `2184` entries with `truncated=false`; all 12 Phase 38 paths had matching local and remote blob IDs. Post-synchronization PR #187 readback was `state=OPEN`, base `Hector-xue/IvyeaOps:main`, head `kiki905436-gif/IvyeaOps:kiki905436-gif/mullet` at `e6da768532f9b1c3a7e6174ef2c300518d91e62f`, `mergeable=true`, `mergeable_state=unstable`, `statusCheckRollup=null`; commit status was `pending` with `total_count=0` and no statuses, check-runs had `total_count=0` and no runs, and `gh pr checks` reported no checks on the branch. The local worktree remained clean at `3bdd91b65698f49e0ca233eb26ec0587e940339b` with tree `64330254ddcfd897d5f0bc665401c4eaca1d334e`; its tracking display remains ahead/behind because the Git Database ref was updated without rewriting local history. A separate report-only commit records this synchronization evidence; its final commit/ref/PR readback is included in the worker completion handoff because a commit cannot embed its own final hash. No ordinary push/pull, force-push, reset, checkout, new branch, new worker or new PR was used.

## Node Phase 39 IvyeAgent console session file aliases

### Scope and verified contract

Phase 39 selected a real, previously uncovered authenticated read contract from the FastAPI route inventory and real frontend consumers. `server/app/routers/ivyea_agent.py` defines `GET /console/sessions/{session_id}/files`, `GET /console/files/{file_id}/text` and `GET /console/files/{file_id}/raw` under the `/api/ivyea-agent` router. `client/src/api/consoleSessions.ts` consumes the same paths through `consoleSessionFiles()`, `consoleFileText()` and `consoleFileRawUrl()`; `FilePreview.tsx`, `AnswerFiles.tsx` and `ArtifactRail.tsx` consume the text and raw artifact responses. Phase 39 therefore does not repeat the already-covered console workspaces, ops-tools, skills, selection or model-provider contracts, and it does not add unverified upload/delete aliases.

The Python semantics were checked in `server/app/services/agent_console.py`: session listing is authorized with `can_access(session_id, principal, is_admin)`, file text/raw access uses the owned-file owner/session check and returns 404 for foreign scope, text uses the bounded `file_preview` payload, and raw defaults to an attachment. `download=0` is inline only for controlled image/PDF types and uses the existing safe headers. These facts define the compatibility boundary; the Node implementation does not claim live FastAPI indexing, physical filesystem binding or parser parity.

### Synchronization before and after implementation

Before Phase 39 edits, the existing workspace was checked non-destructively at `HEAD=df3d43265fd8bbd4048b275b210e238fe7033e83` with local tree `8c3aefd984486d4defb7b77d093025cfb9bd51d9` and a clean worktree. PR #187 was read from `Hector-xue/IvyeaOps` at head repository `kiki905436-gif/IvyeaOps`, head ref `kiki905436-gif/mullet`, head SHA `1cf9e8a4a6918444ac431e150cc3117e1bfcc3f0`; the authoritative head commit endpoint returned tree `8c3aefd984486d4defb7b77d093025cfb9bd51d9` and parent `e6da768532f9b1c3a7e6174ef2c300518d91e62f`. A non-destructive fetch refreshed only the existing remote-tracking ref; local files were not reset, checked out, overwritten or rebased. After that synchronization, local HEAD/tree and the PR head/tree remained unchanged, and the only subsequent worktree changes were the Phase 39 implementation draft, tests and documentation.

The exact local implementation commit is `95be0ebf2839470e3a0b9efda28b8f6969048fbb` with tree `691165d0e4444417f696ecce947e0191d26cc01d`. It was synchronized through Git Database against remote parent `1cf9e8a4a6918444ac431e150cc3117e1bfcc3f0`, whose tree was `8c3aefd984486d4defb7b77d093025cfb9bd51d9`. The existing fork ref `refs/heads/kiki905436-gif/mullet` was updated with `force=false` to remote implementation commit `8d82fbfd34ba6c1cbeb4ec60302080c1f7f01f36`, whose tree readback is the same `691165d0e4444417f696ecce947e0191d26cc01d`. No ordinary push, pull, force-push, reset, checkout, new branch, new worker or new PR was used.

### Implementation and security matrix

| Surface | Phase 39 result | Boundary |
|---|---|---|
| Session files list | `node_native` / fixture read | Exact authenticated `GET /api/ivyea-agent/console/sessions/{session_id}/files`; query string is retained while dispatch maps into the existing `/v1/console` lifecycle. |
| File text | `node_native` / bounded redacted preview | Exact authenticated `GET /api/ivyea-agent/console/files/{file_id}/text`; opaque IDs, `session://` display paths and existing Bearer/password/token/secret/cookie/authorization/api-key/private-key redaction are preserved. |
| File raw | `node_native` / safe download | Exact authenticated `GET /api/ivyea-agent/console/files/{file_id}/raw`; Range, `206`/`416`, `Accept-Ranges`, attachment defaults, controlled image/PDF `download=0` inline behavior, `nosniff` and CSP `sandbox` remain in the single lifecycle implementation. |
| Authentication and ownership | `enforced` | Unauthenticated requests return 401; owner, tenant and requested session scope are checked by the opaque store; foreign file IDs return 404. `x-ivyea-session` cannot widen collection scope. |
| Physical path handling | `redacted` | Responses expose only `session://...` paths; physical storage roots, symlink targets and host paths are not returned. |
| Unsupported text parsers | `501 sidecar_required` | PDF/Office/audio/video text parsing is not faked; the response identifies `fastapi_sidecar` delegation. |
| Uploads and live console index | `sidecar_required` | No `/api` upload/write alias was added; live agent files, filesystem binding and parser behavior remain FastAPI-owned. |
| Wrong methods | `405` | All three aliases are GET-only and return `Allow: GET` for POST/PUT/DELETE. |
| Missing runtime | `503 sidecar_required` | Session list returns an empty `files` array and explicit `physical_paths=false`; text/raw return structured unavailable metadata. |
| Configured FastAPI backend | `delegated` | Alias recognition falls through before local authentication, preserving the original method, path, query and body for exactly one sidecar request. |
| Runtime safety | `fail_closed` | `complete=false`, `not_complete=true`, no external network/child process, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP `candidate_only_preview`; no real provider, business API, browser storage, desktop Shell or production write was contacted. |

The implementation adds `node/phase39.test.mjs` for focused HTTP/security contracts and `node/phase39-process-probe.mjs` for independent seed/replay/isolated processes. The probe uses temporary shared and isolated data roots, verifies persistence only across the shared root, owner/tenant/session isolation, session-header non-escalation, redacted content and paths, parser delegation, raw Range/inline behavior and `network_calls=0`. `package.json` registers the focused suite, process probe and syntax checks; the duplicate `runtime-safety.mjs` lint entry was removed during finalization.

### Phase 39 validation

| Command/check | Result |
|---|---|
| `pnpm run test:phase39` | Passed: 4/4 focused HTTP/contract/security tests plus the fresh-process probe. |
| `pnpm test` | The default concurrent invocation was run twice and both runs had the same pre-existing `node/phase19.test.mjs:366` cancellation-timing failure (`succeeded` vs `cancelled`), with `198/199` passing; the isolated `node --test node/phase19.test.mjs` passed `6/6`, and `pnpm test -- --test-concurrency=1` passed the full suite `199/199`. |
| `pnpm run test:process` | Passed: every registered fresh-process probe, including Phase 39; shared replay and isolated-root checks reported zero injected network calls. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including the Phase 39 modules, after removing the duplicate runtime-safety check. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; existing npm unknown-config warnings did not fail the check. |
| `pnpm build` | Passed: production client build completed. Existing warnings remain for npm unknown config (`verify-deps-before-run`, `_jsr-registry`), stale Browserslist data, Vite dynamic/static import notices, large chunks and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed on the Phase 39 working tree before the report-only amendment; the clean committed tree is rechecked after final synchronization. |
| Source-project clean check | Passed: `/Users/lijiashuo/projects/IvyeaOps` returned no changes (`## main...origin/main`). |
| Python pytest | Unavailable: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`; no pytest success is claimed. |
| Docker | Unavailable: Docker CLI `29.3.1` exists, but `docker info` cannot connect to `unix:///Users/lijiashuo/.docker/run/docker.sock`; no image verification is claimed. |
| Browser E2E | Unavailable: `google-chrome`, `chromium` and `chromium-browser` are not installed; no browser success is claimed. |
| GitHub checks | Final readback before this report amendment: commit status `pending` with `total_count=0` and no statuses; check-runs `total_count=0`; `gh pr checks` reported no checks on `kiki905436-gif/mullet`. No CI success is claimed. |

### Issue #138, Version and remaining boundaries

The latest authoritative REST read of `Hector-xue/IvyeaOps` Issue/PR `#138` returned title `记忆管理页：知识库工作台多一个「记忆」标签`, `state=closed`, `updated_at=2026-08-27T14:46:06Z`, `closed_at=2026-08-27T14:46:03Z`, `html_url=https://github.com/Hector-xue/IvyeaOps/pull/138`, no labels and no project field values. The fork endpoint `repos/kiki905436-gif/IvyeaOps/issues/138` returned HTTP 404. A fresh Project Version/field read was attempted through GraphQL and was rejected because the token has only `gist`, `read:org`, `repo` and `workflow` scopes; GitHub explicitly required `read:project` for project item `id`, `number`, `title`, `name` and field values. Therefore the latest Project Version cannot be truthfully read or inferred in this environment.

This phase remains a bounded compatibility slice, not full migration or IvyeAgent parity: `complete=false` and `not_complete=true` are intentional. FastAPI remains required for the live console index, physical paths, uploads, Office/PDF/audio/video parsing, workspace binding, external provider/tool transports and production operations. No real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, MCP, desktop Shell, browser automation or production write was used.

## Node Phase 40 IvyeAgent console session list alias

### Scope and route/consumer evidence

Phase 40 selected an uncovered route from the real FastAPI inventory and a real frontend consumer. `server/app/routers/ivyea_agent.py` defines authenticated `GET /console/sessions`, mounted as `GET /api/ivyea-agent/console/sessions`; its query contract is `workspace` max 120 characters, `source` max 20, `q` max 120, `offset` `0..5000` and `limit` `1..200`. `server/app/services/agent_console.py::console_session_list()` scans native IvyeaAgent `chat_sessions` and external console bridge rows through the Python `console_sessions.sqlite3` index, filters ordinary principals by email/ID and allows administrators to see all rows, then applies workspace/source/search, updated-descending pagination and workspace counts.

The frontend evidence is `client/src/api/consoleSessions.ts::consoleSessions(workspace, limit, source, q, offset)`, which calls `/ivyea-agent/console/sessions` with those exact parameters. `client/src/components/console/SessionRail.tsx` consumes sessions, `agent_available`, `total`, `has_more`, source filters, search and workspace counts; `client/src/pages/workbench/console/useConsoleCatalog.ts` derives workspace catalog entries from the same response. Phase 40 therefore adds only this session-list contract and does not repeat console files/text/raw, console workspaces, ops-tools, skills, selection or model-provider surfaces.

### Synchronization before and after implementation

Before Phase 40 edits, the existing workspace was checked non-destructively at local `HEAD=5e266fce6a8c24858f05c653cd72ec5e8df787ff` with local tree `390312526ccee93a829fa11c0efc0809ada518bc`; the worktree was clean. PR #187 was read from `Hector-xue/IvyeaOps` with head repository `kiki905436-gif/IvyeaOps`, head ref `kiki905436-gif/mullet`, head SHA `cf68ca4e311521d1da53b025e2424a5a63bef958`, base `main`, `mergeable=true`, `mergeable_state=unstable`, and authoritative head commit tree `390312526ccee93a829fa11c0efc0809ada518bc`. A non-destructive `git fetch --no-tags fork refs/heads/kiki905436-gif/mullet` refreshed the existing remote data; no reset, checkout, pull, rebase, force-push, overwrite, new branch, new workspace, new worker or new PR was used. Post-fetch local HEAD/tree and the PR/fork head/tree were unchanged before implementation.

The implementation commit is `0a4648e06e411e3f1fc773adcd22093557aa4230` with local tree `e657fb3cb2b0420d13fc80889ff4afe540f98f33`; the worktree is clean after the implementation commit. At this report stage the existing PR ref still points to remote parent `cf68ca4e311521d1da53b025e2424a5a63bef958` / tree `390312526ccee93a829fa11c0efc0809ada518bc`; the implementation and report will be synchronized later through Git Database only, against the current remote parent, with `force=false`. The exact report commit and final Git Database ref/tree/PR readback are recorded in the worker completion handoff because a commit cannot embed its own final hash.

### Implementation and boundary

- `node/runtime.mjs` extends the existing `_consoleSessionList` with alias-only `fastapiCompatible` validation and exposes a public `consoleSessionList()` adapter. Existing `/v1/console/sessions` bounds remain unchanged; the `/api` alias enforces the FastAPI bounds and returns the existing console envelope plus `owner_scoped=true`, `tenant_scoped=false`, `session_scoped=false`, RuntimeStore provenance and the live-index data gap.
- `node/ivyea-agent-compat.mjs` recognizes the exact authenticated GET alias, maps it to `/v1/console/sessions` while preserving the request headers and query, returns structured `422` errors, `405 Allow: GET`, and a `503 sidecar_required` empty envelope when the local runtime is absent. With `IVYEA_OPS_BACKEND_URL`, the handler falls through before local authentication so the original method/path/query/body is proxied exactly once by the existing server path.
- `node/ivyea-compat.mjs` advertises the route, owner/redaction/pagination capabilities and explicit live-index sidecar boundary. `package.json` registers `node/phase40.test.mjs` and `node/phase40-process-probe.mjs` in lint, default tests, process probes and `test:phase40`.
- Node uses only `ivyea_runtime.sqlite3` / RuntimeStore for this local fixture slice. It does not read or copy Python `console_sessions.sqlite3`, native `chat_sessions`, external bridge rows, physical workspace paths or real IvyeaAgent state. Because Python console ownership has principal email/ID but no tenant storage column, tenant scope is explicitly `false` / `not_applicable`, not an invented tenant-isolation claim.
- Responses remain owner/admin scoped, workspace/source/search/pagination aware and redacted. A foreign `x-ivyea-session` header cannot widen collection scope. Live indexing, native scan, external bridge merge and other omitted semantics remain `delegated` / `sidecar_required`, never silently dropped or fabricated.

### Compatibility and security matrix

| Surface | Phase 40 result | Boundary |
|---|---|---|
| `GET /api/ivyea-agent/console/sessions` | `node_native` / RuntimeStore fixture | Authenticated GET with the real frontend envelope and workspace counts. |
| Query contract | `node_native` / FastAPI-compatible | `workspace<=120`, `source<=20`, `q<=120`, `offset=0..5000`, `limit=1..200`; invalid values return structured `422`. |
| Owner/admin visibility | `enforced` | Ordinary principals see only their owner rows; administrators can see the local RuntimeStore rows. |
| Tenant/session scope | `tenant_scoped=false` / `not_applicable`; `session_scoped=false` | Python ownership has no tenant column and this collection route has no session selector; headers do not escalate access. |
| Search/filter/pagination | `node_native` | Workspace, source, title/preview query, updated-descending page and workspace counts are preserved. |
| Redaction | `enforced` | Title/preview and provenance remain bounded/sanitized; no physical path or secret crosses the response. |
| Python live index | `sidecar_required` | Node does not read `console_sessions.sqlite3`, native chat sessions or external bridge rows. |
| Wrong method | `405` | `Allow: GET`; no write or mutation is accepted. |
| Missing local runtime | `503 sidecar_required` | Empty sessions/workspaces envelope with explicit delegation metadata. |
| Configured FastAPI backend | `delegated` | Original request falls through once before local auth; Node does not issue a second request. |
| Runtime safety | `fail_closed` | `complete=false`, `not_complete=true`, no external network/child process, SellerSprite browser false, Listing publish false, LingXing operation writes false and ERP `candidate_only_preview`. |

### Focused, process and no-network verification

`node --test node/phase40.test.mjs` passed 3/3 focused HTTP/security tests. The suite covers authentication, owner/admin isolation, tenant-not-applicable behavior, search/source/workspace filtering, pagination, redaction, foreign session-header non-escalation, strict `422` bounds, GET-only `405`, missing-runtime `503`, bootstrap/manifest/safety metadata, exact FastAPI fallthrough and a throwing no-network fetch implementation. `node node/phase40-process-probe.mjs` passed in fresh seed/replay/isolated child processes, proving shared persistence, owner filtering, filters/pagination, redaction, session-header non-escalation, isolated roots, tenant scope not applicable and `network_calls=0`.

The first complete `pnpm run test:process` attempt exposed a package-script typo at the Phase 40 tail (`node/phase40-process-probe.mjs` lacked the space after the `node` executable) and exited 126 with `sh: node/phase40-process-probe.mjs: Permission denied`. `package.json` was corrected before the final run; the final full process suite passed every registered probe through Phase 40, including the Phase 40 fresh-process probe. This is a script-registration correction, not a Phase 40 assertion or runtime failure.

### Phase 40 validation

| Command/check | Result |
|---|---|
| `pnpm run test:phase40` | Passed: 3/3 focused tests plus the Phase 40 fresh-process probe; `network_calls=0`. |
| `pnpm test` | Passed: default concurrent Node suite `202/202`, 0 failures/cancellations/skips/todos; Phase 19 cancellation timing failure did not reproduce in this run. |
| `pnpm test -- --test-concurrency=1` | Passed: serial Node suite `202/202`, 0 failures/cancellations/skips/todos. |
| `pnpm run test:process` | Passed after the package-script correction: all registered probes through Phase 40, including shared/isolated no-network checks. |
| `pnpm run lint` | Passed: all registered `node --check` syntax checks, including Phase 40 modules. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; npm emitted existing unknown-config warnings for `verify-deps-before-run` and `_jsr-registry`. |
| `pnpm build` | Passed: `npm ci`, TypeScript build, Vite production build and asset pruning. Existing warnings remain for npm config, stale Browserslist data, dynamic/static imports, large chunks and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed; implementation worktree is clean. |
| Source-project clean check | Passed: `/Users/lijiashuo/projects/IvyeaOps` remains `## main...origin/main` with no changes. |
| Python pytest | Unavailable: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`; no pytest success is claimed. |
| Docker | Unavailable: Docker CLI `29.3.1` exists, but `docker info` cannot connect to `unix:///Users/lijiashuo/.docker/run/docker.sock`; no image verification is claimed. |
| Browser E2E | Unavailable: no `google-chrome`, `chromium` or `chromium-browser` binary was found; no browser success is claimed. |
| GitHub checks | Final checks are read after Git Database synchronization; no CI success is claimed without actual status/check-run data. |

### Issue #138 Version readback and remaining boundaries

The latest authoritative REST read of `Hector-xue/IvyeaOps` Issue/PR `#138` returned title `记忆管理页：知识库工作台多一个「记忆」标签`, `state=closed`, `updated_at=2026-08-27T14:46:06Z`, `closed_at=2026-08-27T14:46:03Z`, `html_url=https://github.com/Hector-xue/IvyeaOps/pull/138`, no labels and no project field values. The fork endpoint `repos/kiki905436-gif/IvyeaOps/issues/138` returned HTTP 404. A fresh GraphQL Project Version/field read was rejected with the exact scope limitation: the token has only `gist`, `read:org`, `repo` and `workflow`; fields `id`, `number`, `title`, `name`, `text` and `date` require `read:project`. Therefore the latest Project Version cannot be truthfully read or inferred here.

This phase remains bounded: `complete=false` and `not_complete=true` are explicit and unchanged. It does not claim full Node.js migration or IvyeAgent parity. FastAPI remains required for the live console index, native/external session scans, physical workspace binding, uploads, Office/PDF/audio/video parsing, external provider/tool transports and production operations. Offline safety remains strict: no real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, MCP, desktop Shell, browser storage or production write was contacted; `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP evidence `candidate_only_preview` remain required.

## Node Phase 41 IvyeAgent console agent brief alias

### Scope and route/consumer evidence

Phase 41 selected a real authenticated route that was not covered by Phases 40 and earlier. `server/app/routers/ivyea_agent.py` defines `GET /console/agent` with the FastAPI `session_id: Query(max_length=200)` contract, mounted as `GET /api/ivyea-agent/console/agent`. The route delegates to `global_agent.console_brief(session_id)`, whose live semantics resolve the external console bridge, native-console capability and agent registry. The verified frontend consumers are `client/src/api/globalAgent.ts::getConsoleAgent(sessionId)`, `client/src/pages/workbench/console/useConsoleModel.ts` and `client/src/layouts/IvyeaAgentDock.tsx`; they consume the brief fields `agent`, `label`, `chip`, `display`, `per_turn_model` and `ready`. This phase therefore adds only the console-agent brief alias and does not repeat console session list, file aliases, workspaces, ops-tools, skills, selection or model-provider contracts.

### Synchronization before and after implementation

Before Phase 41 implementation, the existing workspace was checked at local `HEAD=58205cb57c17ef754631a2eb2a1ce1f3050ed6a1` with tree `9fa4103d44d7b8c5aa883e2532d16a08b2d7446f`; it was clean. PR #187 was read from `Hector-xue/IvyeOps` as `OPEN`, base `Hector-xue/IvyeOps:main` at `dfe7db0cb946934bc67c99d6dd198d1cde3da888`, head repository `kiki905436-gif/IvyeOps`, head ref `kiki905436-gif/mullet`, head `69106d714bae93b2130d1c7cedcda287f19ab4f8`, and head tree `9fa4103d44d7b8c5aa883e2532d16a08b2d7446f`. The existing fork ref was refreshed with a non-destructive fetch; local files and the existing branch were not reset, checked out, rebased, overwritten or force-pushed. After synchronization, local HEAD/tree and the PR head/tree were unchanged before Phase 41 edits. The pre-existing implementation draft was then preserved and completed in place.

The local implementation commit is `3c0998031bf0ae0f47ec7409079928f402a433e3` with tree `2b494d2ecb31773a31933c05e145af16019f5cca`. Against the remote parent `69106d714bae93b2130d1c7cedcda287f19ab4f8`, Git Database created remote commit `1001b95937b2664a893c0f202981ea6a5e8657ac` with parent `69106d714bae93b2130d1c7cedcda287f19ab4f8` and the same tree `2b494d2ecb31773a31933c05e145af16019f5cca`; the existing `refs/heads/kiki905436-gif/mullet` was updated with `force=false`. The implementation commit contains the runtime alias, compatibility metadata, focused test, fresh-process probe and package registrations. The documentation/ADR/report commit is created after this section; its exact SHA/tree is included in the final worker handoff and Issue #138 comment because a commit cannot contain its own final hash. No ordinary push, force-push, reset, checkout, rebase, new branch, new workspace, new worker or new PR was used.

### Implementation and boundary matrix

| Surface | Phase 41 result | Boundary |
|---|---|---|
| `GET /api/ivyea-agent/console/agent` | `node_native` / fixture brief | Authenticated GET-only alias maps to the existing RuntimeService `/v1/console/agent` brief and preserves the FastAPI response fields. |
| `session_id` | `node_native` / FastAPI-compatible | Optional query parameter is bounded to 200 Unicode code points; overlong input returns structured `422 invalid_session_id`. Empty input returns the current fixture brief. |
| Owner/session access | `enforced` | Requested local sessions use RuntimeStore owner checks; foreign sessions return `403 session_forbidden`, unknown sessions return `404 session_not_found`. `x-ivyea-session` cannot widen access. |
| Redaction/provenance | `enforced` | Brief responses contain no session title, message, physical path or secret; fixture provenance is explicit and `external_network=false`. |
| Tenant scope | `tenant_scoped=false` / `not_applicable` | RuntimeStore sessions have no tenant column for this route; Node does not invent tenant isolation. |
| Live agent registry and bridge | `sidecar_required` | Node does not read Python `global_agent`, the external console bridge, native capabilities or real provider state; session-to-agent resolution remains FastAPI-owned. |
| Wrong methods | `405` | POST/PUT/PATCH/DELETE return `Allow: GET`; no mutation is accepted. |
| Missing local runtime | `503 sidecar_required` | Returns an explicit unavailable brief with `ready=false`; no fabricated live-agent success is emitted. |
| Configured FastAPI backend | `delegated` | Alias recognition falls through before local authentication and preserves the original method/path/query/body for exactly one proxy request. |
| Runtime safety | `fail_closed` | `complete=false`, `not_complete=true`, no external network/child process, SellerSprite browser false, listing publish false, LingXing operation writes false and ERP `candidate_only_preview`. |

### Focused, process and no-network verification

`pnpm run test:phase41` passed 3/3 focused HTTP/security tests and the fresh-process probe. The focused suite covers authentication, brief envelope fields, owner/session isolation, foreign-header non-escalation, redaction, Unicode bounds, GET-only `405`, missing-runtime `503`, exact configured-backend fallthrough, bootstrap/manifest safety metadata and a throwing fetch implementation. `node node/phase41-process-probe.mjs` passed in fresh `seed`, `replay` and `isolated` children, proving durable owner/session behavior across processes, same-ID rejection in an isolated data root, redaction, header non-escalation, unauthenticated rejection and `network_calls=0`.

| Command/check | Result |
|---|---|
| `pnpm run test:phase41` | Passed: 3/3 focused tests plus the Phase 41 fresh-process probe; injected `network_calls=0`. |
| `pnpm test` | Passed: concurrent Node suite `205/205`, 0 failures/cancellations/skips/todos. |
| `pnpm test -- --test-concurrency=1` | Passed: serial Node suite `205/205`, 0 failures/cancellations/skips/todos. |
| `pnpm run test:process` | Passed: all registered fresh-process probes through Phase 41, including shared/replay/isolated no-network checks. |
| `pnpm run lint` | Passed: all registered Node syntax checks, including Phase 41 modules. |
| `pnpm run typecheck` | Passed: `tsc -b --noEmit`; existing npm unknown-config warnings did not fail the check. |
| `pnpm build` | Passed: production client build. Existing warnings remain for npm config, stale Browserslist data, Vite dynamic/static imports, large chunks and `27 vulnerabilities` (`6 low`, `11 moderate`, `9 high`, `1 critical`). |
| `python3 -m compileall -q server` | Passed: retained FastAPI/IvyeAgent sidecar source compiled without errors. |
| `git diff --check` | Passed for the implementation/documentation worktree. |
| Source-project clean check | Passed: `/Users/lijiashuo/projects/IvyeOps` remained `## main...origin/main` with no changes. |
| Python pytest | Unavailable: `/opt/homebrew/opt/python@3.14/bin/python3.14: No module named pytest`; no pytest success is claimed. |
| Docker | Unavailable: Docker CLI `29.3.1` cannot connect to `unix:///Users/lijiashuo/.docker/run/docker.sock`; no image verification is claimed. |
| Browser E2E | Unavailable: `google-chrome`, `chromium` and `chromium-browser` were not found; no browser success is claimed. |
| GitHub checks | At final readback, status was `pending` with `total_count=0`, check-runs were empty and `gh pr checks` reported no checks on `kiki905436-gif/mullet`; no CI success is claimed. |

### Issue #138 Version readback, PR state and remaining boundaries

Immediately before this report update, the authoritative REST read of `Hector-xue/IvyeOps` Issue/PR `#138` returned title `记忆管理页：知识库工作台多一个「记忆」标签`, `state=closed`, `updated_at=2026-08-27T14:46:06Z`, `closed_at=2026-08-27T14:46:03Z`, `html_url=https://github.com/Hector-xue/IvyeOps/pull/138`, no labels and `projects_url=null`. The fork issue endpoint returned HTTP 404. A fresh GraphQL Project Version/field read was rejected because the token has only `gist`, `read:org`, `repo` and `workflow`; GitHub explicitly requires `read:project` for project item `id`, `number`, `title`, `name` and field values. Therefore the latest Project Version is unavailable and is not inferred or claimed.

After implementation synchronization, PR #187 readback is `OPEN`, base `Hector-xue/IvyeOps:main`, head repository `kiki905436-gif/IvyeOps`, head ref `kiki905436-gif/mullet`, head `1001b95937b2664a893c0f202981ea6a5e8657ac`, head tree `2b494d2ecb31773a31933c05e145af16019f5cca`, `mergeable=true`, `mergeable_state=unstable`. The head commit has parent `69106d714bae93b2130d1c7cedcda287f19ab4f8` and the same tree as the local implementation commit. The local workspace remains on `3c0998031bf0ae0f47ec7409079928f402a433e3` with the implementation tree plus the pending documentation/report changes; the branch display is ahead/behind because Git Database updated the remote ref without rewriting local history. This phase remains a bounded compatibility slice, not full migration: `complete=false` and `not_complete=true` are intentional. FastAPI remains required for the live registry, bridge/index, provider transports and production operations. No real IvyeAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, MCP, desktop Shell, browser storage/token or production write was contacted.
