# 配置项参考

> **不必逐项手动配。** 一键安装（`install.sh` / 双击「安装 IvyeaOps.bat」）会自动
> 生成必需的 `server/.env`；登录后的「首启向导」再引导你连上主脑（AI 模型）
> 就能用全部 AI 功能。**本文是参考手册**——下面大多数项要么可选、要么有合理默认值，
> 只在你要深度定制时才需要看。

IvyeaOps 有两层配置。本文未列出的都是代码常量——没有其他配置文件。

## 第 1 层 · 启动环境变量（`server/.env`）

服务启动时读取一次，是 IvyeaOps 能跑起来的前提。改完文件后需重启服务才生效。

| 键 | 用途 | 说明 |
|---|---|---|
| `IVYEA_OPS_HOST` | 监听地址（默认 `127.0.0.1`） | 不要直接对外暴露，由 nginx 反代。 |
| `IVYEA_OPS_PORT` | 监听端口（默认 `8001`） | 必须与 nginx + systemd 模板一致。 |
| `IVYEA_OPS_DEV` | `1` 时允许 Vite 开发服务器跨域并去掉 `Secure` cookie | 生产环境填 `0`。 |
| `IVYEA_OPS_SECRET` | 会话 cookie 的 itsdangerous 签名密钥 | 必须稳定；重新生成会让所有人退出登录。 |
| `IVYEA_OPS_USER` | 管理员用户名 | 单管理员，通常 `admin`。 |
| `IVYEA_OPS_PASSWORD_HASH` | 管理员密码的 bcrypt 哈希 | 用 `python -m app.core.hashpw` 生成。 |
| `IVYEA_OPS_ALLOWED_ORIGINS` | 允许发起 POST 的来源（逗号分隔） | 必填；CSRF 防护会拒绝其他来源。 |
| `IVYEA_OPS_COOKIE_DOMAIN` | 会话 cookie 的域 | 留空 = 仅当前主机（最安全）；填 `.example.com` 可子域共享。 |
| `IVYEA_OPS_DATA_DIR` | SQLite、上传、hub_settings.json 的存放目录 | 默认 `<repo>/data/`。 |
| `IVYEA_OPS_BACKUP_DIR` | Node backup/restore archive 的存放目录 | 可选；默认是 data 目录的 sibling `<data-basename>-backups`，必须在 data 目录外。 |
| `IVYEA_OPS_TERMINAL_AUTOCAPTURE` | `1` 时持续快照活动 tmux 面板 | 默认开。 |
| `IVYEA_OPS_TERMINAL_AUTOCAPTURE_INTERVAL` | 两次快照间隔秒数 | 默认 `300`。 |
| `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` | 受控 background job 外部 adapter opt-in | 默认关闭；只接受 `1`、`true`、`yes`、`on`。它不会注册 transport 或绕过审批，未注册/未迁移外部动作仍 fail-closed/delegated。 |

`.env.example` 里列出的其他项（`IVYEA_OPS_HERMES_BIN`、`APIMART_KEY`…）都是
**可选**的，仅当对应的 hub_settings.json 条目为空时作为兜底使用。

SKG AI 的 Node 运行时从 Node 22.5+ 开始使用 `node:sqlite` 提供阶段一认证、阶段二只读业务切片和本轮 settings 核心写入切片。
Node 与并行运行的 FastAPI sidecar 必须共享稳定的 `IVYEA_OPS_SECRET`、
`IVYEA_OPS_USER`、`IVYEA_OPS_PASSWORD_HASH` 和持久化 `IVYEA_OPS_DATA_DIR`，
尤其是其中的 `users.sqlite3`、`hub_settings.json`、`connections_state.json` 与 `data/.master.key`；否则 Node 登录态、管理员密码、
settings 解密和 Python 管理员审批会各自落在不同状态上。

Node 本地处理 `GET /api/settings`、`GET /api/connections/sources`、`GET /api/data-sources`、`GET /api/data-sources/configured` 和精确的 `PATCH /api/settings`。settings 与 data-source 目录 GET、以及 PATCH 写入都要求管理员会话（未登录为 401，普通 active 用户为 403）；`GET /api/connections/sources` 只要求登录。Node 复用共享 SQLite 的 WAL / 10 秒 busy timeout 边界，读取本地 settings、连接缓存和可选 `IVYEA_HOME/mcp.json` 的服务器名称，不出网、不执行 MCP command、不启动主动探测，`connections/sources` 的 `checking` 固定为空。

Node 已按 Python `server/app/core/secrets.py` 实现 `enc:v1:` AES-256-GCM：32 字节 URL-safe base64 主密钥保存在 `data/.master.key`，首次创建权限为 `0600`；密文使用 12 字节随机 nonce、ciphertext 和 16 字节 GCM tag。空字符串和旧明文保持兼容，解密失败 fail closed 为空串；旧明文在下一次保存时自动升级为密文。settings 通过 `hub_settings.json.tmp` 写入后原子 rename，保留 retired 旧槽并执行一次 `models_migrated` 配置迁移。备份或迁移数据目录必须同时带上 `.master.key`，否则凭据无法解密。

本地 PATCH 保存核心 settings 后，会按变更键生成 side-effect plan，并保持 `{settings, secret_keys}` 兼容字段；响应新增 `settings_saved`、settings `version`、脱敏 `side_effects` 和幂等 `replayed` 元数据。已知 action 为 `hermes.sync_config`、`ivyea_agent.sync_model`、`sif.schedule_sync`、`feishu.sync_settings` 和 `data_sources.sync_relay`，每项都列出 domain、dependencies、status、attempt、error code 和 `fastapi_sidecar` boundary。默认 Node 不启动进程、不出网、不写 Hermes/IvyeaAgent/SIF/Feishu/relay 配置，也不读取凭据执行副作用；没有显式注入的 fixture adapter 时，action 会落盘为 `sidecar_required`/501。只有测试或受控本地调用显式注入 fixture/mock adapter，才允许 apply/rollback；未知 action 返回 `unknown_action`/422。

side-effect ledger 独立保存在 `ivyea_settings_effects.sqlite3`，使用请求 hash、owner + idempotency key、base/target version、O_EXCL mutation lock 和脱敏 plan/event JSON。保存失败不会建立或执行 plan，effect 失败或 sidecar delegation 会在 HTTP 200 兼容响应中明确标出而不宣称全部成功；重复 key 只回放相同请求，设置值变化返回 `idempotency_conflict`，版本或并发冲突 fail closed。受保护的 `/api/settings/effects/plan`、`apply`、`status`、`rollback` routes 仅允许管理员且 unsafe methods 检查 Origin。真实 Hermes、IvyeaAgent model/vision/Feishu config、SIF scheduling、relay/MCP config、settings probes/actions、数据源 autoconfig/remap 和其它业务仍由 FastAPI sidecar 提供，见 ADR-0090、ADR-0091、ADR-0093 和 ADR-0101。

Node 也提供 admin-only `/api/admin/backup`、`/api/admin/backups`、`/api/admin/restore` facade。备份输出默认位于 `IVYEA_OPS_DATA_DIR` 的外部 sibling 目录，或由 `IVYEA_OPS_BACKUP_DIR` 指定；backup directory 在 data 目录内会 fail closed。archive 使用内置 ZIP writer、`manifest.json` format 1、SHA-256、mode、sensitive/kind/schema_version 清单，覆盖 users/runtime/knowledge/MCP/business/settings/connection 与其它 Node data files，跳过 SQLite WAL/SHM、logs/tmp/backups 和 plaintext `.master.key`。`hub_settings.json` 的 secret-shaped fields 按现有 `enc:v1:` 策略保护；只有提供 passphrase 才把 `.master.key` 作为 PBKDF2 + AES-GCM sealed entry 加入包，响应和日志不输出 secret。

restore 默认 dry-run，非 dry-run 同时要求 `confirm=true`；先检查 archive、manifest、checksum、路径穿越、format/schema、缺失/额外文件、sealed key/passphrase 和目标目录，失败时不覆盖。真实 restore 在 sibling staging 目录中复制当前 data、overlay archive、创建恢复前快照、atomic swap，再执行 SQLite integrity/JSON/hash health check；失败会尝试回滚旧目录。backup 与 restore 共享 0600 O_EXCL lock，并限制 HTTP restore archive 只能来自配置的 backup directory。详见 ADR-0101。

### Node 阶段五 runtime 配置

Node 的原生 runtime 基础层只处理 `/v1/*`，不替代现有 `/api/ivyea-agent/*`。
provider 取值优先级仍是 `hub_settings.json` 非空值、环境变量、内置默认值：

| 键 | 用途 | 默认/限制 |
|---|---|---|
| `IVYEA_AGENT_PROVIDER` | `deepseek`、`openai`、`openai-compatible` 或测试用 `fixture`/`mock` | 如果只设置 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`，可自动选择对应 provider；fixture 不出网、不需要 key |
| `IVYEA_AGENT_MODEL` | Chat Completions 模型名 | DeepSeek 默认 `deepseek-chat`；OpenAI 默认 `gpt-4o-mini`；compatible 必须显式设置；fixture 默认 `fixture-chat` |
| `IVYEA_AGENT_API_KEY` | provider API key | 只放进服务端 Authorization header；不写入 health/响应/错误正文 |
| `IVYEA_AGENT_BASE_URL` | Chat Completions endpoint 根地址 | DeepSeek 默认 `https://api.deepseek.com/v1`；OpenAI 默认 `https://api.openai.com/v1`；compatible 必须提供绝对 HTTP(S) 地址 |
| `DEEPSEEK_API_KEY` | DeepSeek key 兜底 | 仅在 `IVYEA_AGENT_API_KEY` 和存储设置为空时读取 |
| `OPENAI_API_KEY` | OpenAI/compatible key 兜底 | 仅在 `IVYEA_AGENT_API_KEY` 和存储设置为空时读取 |
| `IVYEA_AGENT_EXTERNAL_ENABLED` | 真实外部 provider 出网开关 | 默认关闭；只接受 `1`、`true`、`yes`、`on`，fixture/mock 不需要此开关 |
| `SELLERSPRITE_BROWSER_ENABLED` | SellerSprite 可见 DOM/上传桥请求标记 | 默认关闭；显式开启只允许用户主动 visible DOM/CSV/JSON/XLSX 导入，仍不读取浏览器 storage/Cookie/token，不代理 SellerSprite API |
| `LISTING_PUBLISH_EXECUTION_ENABLED` | Listing publish 执行请求标记 | Node 始终 fail-closed；`product/publish`、Amazon/ERP/领星写操作和复杂 Listing 流程不迁移 |

provider URL 拒绝用户名、密码、query 和 fragment；真实 provider 未显式开启时，
`GET /v1/health` 返回 `status=unavailable`、`reason=external_disabled`，`POST /v1/chat` 和 `/v1/chat/stream` 返回 503，
不会调用外部 fetch、伪造文本或外部能力成功。fixture/mock provider 只在进程内生成固定响应，默认测试不出网。
未配置 provider、model、base URL 或 key 时，
`GET /v1/health` 返回 `status=unavailable`，`POST /v1/chat` 和 `/v1/chat/stream` 返回 503，
不会伪造文本或外部能力成功。API key 不出现在日志、错误 body、SSE event 或 checkpoint response。

runtime session/message/checkpoint/task/interrupt 使用独立的 `IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3`，
与 Python 的 `agent_sessions.sqlite3` 分开，不双写也不自动迁移。runtime 提供 `GET /v1/health`、
`POST /v1/chat`、`POST /v1/chat/stream`、`GET/POST /v1/chat/sessions`、session detail/delete、
checkpoint、cancel、inject、pending permission/question、permission/question resolve、MCP tools list/call
和 resume 基础 contract。SSE 事件至少包含 `start`、`token`、`final`、`error`、`cancelled`；断开连接只
移除订阅者，显式 cancel 才中止后台 task。进程重启保留未终态 task 的 durable record，resume 会根据 lease、checkpoint 和 lineage 返回
活动 lease、重复 resume、过期 checkpoint 或终态 task 都返回明确错误；恢复只创建带 `parent_task_id` 的 child task，不伪造 final。

### Phase 6 durable runtime 运维契约

`ivyea_runtime.sqlite3` schema version 3 是独立于 Python session DB 的持久化边界。Phase 31 在同一 SQLite 中增加 owner-scoped `runtime_console_presets`，并复用 `runtime_sessions.meta_json` 保存 console metadata；部署必须把 `IVYEA_OPS_DATA_DIR` 放在支持 SQLite WAL/文件锁的持久卷，备份和迁移要保留 runtime DB，不能只复制 `users.sqlite3` 或 `hub_settings.json`。打开数据库会执行 integrity check，schema 超前、SQLite integrity 失败或 JSON 损坏都会 fail closed 并返回 503，不会清空或猜测 session。

跨进程 task 依赖 lease/heartbeat 和原子 claim；服务异常退出后要通过显式 `/v1/chat/resume` 恢复，不能把进程重启当作已完成。`runtime_events` 是 live replay 的 durable source，SSE 断开只清理订阅者；rewind/branch 只复制消息锚点前的历史，明确 `restore.files=false`，不回滚文件或外部业务写入。

Node runtime MCP 的 Phase 5/6 基线只允许进程内显式注册的 metadata + handler，默认不读取 `mcp.json`、不启动 stdio、
不调用生产 Amazon/领星/供应商/ERP/MCP 工具。Phase 8 在此基础上增加严格 catalog、fixture/native tool-loop、
permission/question gate 和 durable call/audit；只有 catalog 中显式注册的 Node fixture/native tool 才会执行，未注册、
sidecar-owned 或真实业务工具仍 fail closed，不把批准误报成外部写操作已完成。工具按 `read`/`write` scope 过滤，
write 需要管理员或 `mcp:write`/`runtime:write`/`tools:write` 权限；未注册工具是 404，scope/参数错误是 400，
越权是 403，handler 失败是 502。permission/question 的 pending、resolved、expired、owner 和 session 归属都会落盘；
unknown 是 404，过期、重复或类型冲突是 409。

这套 `/v1/*` 是 Phase 5-9 compatibility slice，不代表完整 IvyeaAgent 替换。知识库治理、视觉 T1/T2/T3、真实 Amazon、领星、
SellerSprite、ERP 业务工具、报告、CLI/PTY、真实生产 MCP 和 `/api/ivyea-agent/*` 继续由 FastAPI sidecar 提供；Phase 9
只在 Node 提供 visible DOM/upload 和 fixture-backed Listing read/preview。详见
[ADR-0094](./decisions/0094-node-phase-five-native-runtime-foundation.md)、
[ADR-0095](./decisions/0095-node-provider-compatibility-and-safe-business-boundaries.md)、
[ADR-0096](./decisions/0096-node-phase-six-durable-runtime-recovery.md)、
[ADR-0098](./decisions/0098-node-phase-eight-mcp-registry-tool-loop-boundary.md) 与 [ADR-0099](./decisions/0099-node-phase-nine-sellersprite-listing-readonly-boundary.md)。

### Phase 26 console/agent opaque-file lifecycle

Phase 26 复用 `IVYEA_OPS_DATA_DIR/ivyea_compat.sqlite3` 与
`IVYEA_OPS_DATA_DIR/ivyea-compat-files/`，不创建第二套 console/agent 文件根。
Node 只接受 UUID opaque `file_id`，列表返回 `session://...` display path，不把
Python `agent_files` 的任意本地 path API 暴露给 Node。`/v1/files/*`、
`/v1/files/import`、`/v1/console/*`、`/v1/agent/*` 和
`/v1/chat/sessions/:session_id/files` 的 native slice 经过 owner/tenant/session
scope、Origin/CSRF、MIME/extension、atomic `0600`、realpath/root/symlink、
幂等、审计和 TTL 检查；foreign scope 统一返回 404，符号链接返回 409。

默认限制如下：

| 限制 | 默认值 |
|---|---:|
| 单文件 | 10 MiB |
| JSON/multipart 请求 | 16 MiB |
| 每 owner 每分钟上传 | 30 |
| 每 owner 文件数 | 100 |
| 每 owner 字节数 | 64 MiB |
| compat 文件总字节数 | 512 MiB |
| console text preview | 512 KiB |
| retention | 7 days |

Import 仅接受同一 scope 的 opaque file clone、仓库内置 `readme.txt`、`sample.md`、
`sample.csv`，或 bounded JSON `content`/`content_base64`/`data`。递归出现
`path`、`file_path`、`local_path`、`source_path`、`storage_path`、`source_url`、
`url`、`command`、`shell`、`cwd`、`root`、`directory` 或 `absolute_path` 会返回
`422 opaque_file_id_required`；不读取任意本地路径、不下载 URL、不启动 shell/child
process。敏感文件名、MIME mismatch、未知 fixture、非法 base64、超限、幂等冲突和
速率/配额错误保留明确错误 code。

Console text 原生只读取受控 text/image，文本最多 512 KiB 并遮蔽 Bearer、
password/passwd、token、secret、cookie、authorization、api-key/private-key；
图片只返回 metadata/raw availability。raw/download 默认 attachment；图片、PDF、
音频和视频在 `download=0` 时才允许 inline，并设置 CSP `sandbox`、
`X-Content-Type-Options: nosniff`、`Accept-Ranges` 和 bounded Range；HTML 永不
inline。Office/PDF/PSD/audio/video 内容解析、physical workspace path、真实
IvyeaAgent/provider/report transport 继续 `501 sidecar_required` 或 FastAPI
sidecar，不能返回伪造内容。workspace native slice 只保存 fixture-only label，
不能写入或读取用户提供的物理目录。

现有 `backup.mjs` 递归收集 `ivyea_compat.sqlite3`、
`ivyea-compat-files/`、`background_jobs.sqlite3` 和存在时的
`result_archive.sqlite3`；restore 继续使用外部 sibling backup directory、dry-run/
confirm 和完整性检查。部署必须保留 `Dockerfile.fastapi`、`server/requirements.txt`、
IvyeaAgent dependencies 与 authenticated sidecar path；bootstrap/manifest 仍报告
`complete=false`。

### Phase 7 knowledge/retrieval/memory 本地兼容层

Phase 7 新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_knowledge.sqlite3`，不双写 Python 的
`agent_sessions.sqlite3`。数据库 schema version 为 1，使用共享 Node SQLite helper 的
WAL、`busy_timeout=10000` 和 `BEGIN IMMEDIATE`；打开时执行 `PRAGMA integrity_check`
和 schema guard。数据库文件、临时数据和后续备份必须保留在持久化数据目录，文件权限为
`0600`。损坏的 SQLite/JSON、未来 schema、非法路径和越界正文不会被猜测修复，接口返回
明确的 503/422 fail-closed 错误。

本地限制为知识条目最多 10,000 条、单条正文最多 50,000 字符；memory 最多 5,000 条、
单条正文最多 20,000 字符。知识文件 path 只能是非空相对路径，不允许绝对路径、`.`、`..`、
空路径段或 NUL。知识版本会保留来源 URL/type、license、confidence、审核状态、published
字段和 `node-local-knowledge-v1` migration marker；detail 读取保留原文，检索摘要和 chat
context 会脱敏 bearer/key/token/password/secret/cookie/session/JWT 等敏感值。

Node 提供 `GET /v1/retrieval/status`、`GET /v1/retrieval/embeddings`、
`GET /v1/retrieval/search`，以及最小 knowledge files/file/cards/search/versions/update
和 memory list/get/history/pending/stats/core/episodes/write/confirm/reject/irrelevant
入口。检索能力固定报告 `backend=node-sqlite-lexical`、`ranking=deterministic_lexical`、
`semantic=false`、`vector_index=false`；结果带 `source`、`provenance`、`score`、
`capability`。memory 读取按登录 principal owner 隔离，可额外限制到同一 owner 的 session；
跨用户或跨 session 直接拒绝，memory 写入/确认/拒绝/core 更新保持 admin-only。`/v1/chat`
只有在 `inject_retrieval=true` 时查询当前消息并最多注入 4 条脱敏结果，默认 fixture/mock
仍然不出网。

Phase 7 的 sidecar-only 结论已由 Phase 14 对一个明确的本地子集 supersede：Node 现在可以
解析 allowlisted text/Markdown/JSON/JSONL/CSV/TSV/HTML/code/DOCX/XLSX/PPTX，执行本地 upload、
目录导入、确定性 hybrid/vector index、reindex、review/rollback/delete、reflection/prune/episodes
和 advanced memory。PDF、DOC/XLS/PPT、ODF、RTF、未知格式、完整 remote/full IvyeaAgent
治理、watchlist/evidence、真实 embedding/provider 和其它未迁移 knowledge/memory API 仍由
FastAPI sidecar 提供，Node 对不支持格式或未迁移 route 返回明确的 `unsupported`/
`501 sidecar_required`，不能把空索引或本地 approved 状态解释成 sidecar 的治理完成。此边界也不
迁移视觉 T1/T2/T3、Amazon/领星业务工具、真实生产 MCP、Listing/SellerSprite/ERP 写操作、
PTY/CLI、media/exports；事项 140 安全 contract 仍强制关闭 SellerSprite browser/storage/token/
API proxy、Listing publish 和 ERP 外部写入，ERP evidence 只能 `candidate_only_preview`。独立
跨进程验证使用 `node node/knowledge-process-probe.mjs` 与
`node node/phase14-process-probe.mjs`，不调用真实模型、Amazon、领星、SellerSprite、ERP 或
生产 MCP。

### Phase 8 MCP registry / tool-loop 运行契约

Phase 8 新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3`，不复用 Python
`agent_sessions.sqlite3`，也不把真实 MCP 配置复制到 Node。数据库 schema version
为 1，使用 Node SQLite helper 的 WAL、`busy_timeout=10000`、`BEGIN IMMEDIATE`、
`0600` 权限和启动 `PRAGMA integrity_check`；未来 schema、损坏数据库或损坏 JSON
fail closed。`mcp_tools` 保存 tool name、schema version/status、input schema、
source、ownership、scope、risk/capability、read/write、fixture、provenance 和
sidecar route；`mcp_calls` 保存 principal-scoped idempotency key、参数 hash、
`running/completed/failed`、attempt 和安全结果/错误；`mcp_audit` 只保存安全摘要。

Node 只执行显式注册的 fixture/native handler。`GET /v1/mcp/tools`（以及兼容的
`GET /v1/tools`）是 discovery/list facade，`POST /v1/mcp/tools/call`（以及
`POST /v1/tools/call`）是受控 call facade。catalog 工具必须使用 schema version 1
和当前支持的 JSON Schema 子集（`type`、`properties`、`required`、
`additionalProperties`、`items`、`enum`、`const`、长度/数量/数值限制和
`pattern`）；未知 keyword/type、非法 schema、过期 schema、非法 scope/access/risk
都明确拒绝。fixture 缺 schema 只为既有兼容 fixture 使用空 object schema；非 fixture
缺 schema 仍拒绝。

call 前统一检查 read/write scope、authenticated principal、管理员或
`mcp:write`/`runtime:write`/`tools:write` 权限、HTTP Origin、schema、参数最多
64 KiB、单次 timeout 最多 120 秒和 AbortSignal；结果最多 128 KiB，并执行
幂等和 retry gate。没有 Origin 或与当前 Host 相同的 Origin 视为 same-origin；
跨 Origin 只有工具 `allowedOrigins` 明确包含时才允许。重复的
`idempotency_key + principal` 回放已完成的安全结果；running 返回
`duplicate_call`；failed 只有 `retry=true` 且 attempt 小于 2 时允许一次重试，
否则返回 `retry_not_allowed`。请求和结果不会把 Authorization、Bearer、token、
Cookie、localStorage/sessionStorage、secret 或完整敏感 payload 写入 event/audit。

`/v1/chat` 和 `/v1/chat/stream` 只有在 `use_tools=true` 时向 provider 发送
registered tool definitions。provider tool call 先走 approval：`remote` 对所有
调用询问 permission，`auto` 只自动执行 R0 read tool，write/R1+ 仍询问，`none`
拒绝 write/risky tool；工具 metadata 还可以触发 question interrupt。每轮成功
执行后把 assistant tool call 和脱敏 `role=tool` 结果送回 provider，最多八轮或
`max_steps`；只有正常 completion 才发布 `final`。拒绝、未注册、sidecar、schema
不匹配、Origin/auth 越权、超时、取消和 retry 冲突会发布兼容的
`tool_use`/`tool_result`/`error`/`audit` 事件并结束为失败，不生成假答案。SSE
断开只移除订阅者；显式 cancel 会 abort provider 和 tool handler，工具成功后
checkpoint 写入 tool state，durable task resume 继续使用同一 runtime store 边界。

FastAPI ownership 不变：Node 不读 `~/.claude.json`、`~/.ivyea/mcp.json` 来执行
server，不调用 `stdio`，不连接真实外部 MCP，也不执行 Amazon、领星、Feishu、SIF、
SellerSprite 或 ERP 业务写操作。真实 `/api/mcp` server catalog/config、
`/ivyea-agent/mcp/servers`、`/ivyea-agent/ops-tools` 和 bridge 仍由 FastAPI
sidecar 提供；Node discovery 只用 `ownership=fastapi_sidecar`、
`status=sidecar_required`、`sidecar_route` 展示这些能力，调用返回明确的
`501 sidecar_required`。事项 140 的 SellerSprite browser/storage/Cookie/token/API
proxy 关闭、Listing publish 关闭、`product/publish` 不调用和 ERP
`candidate_only_preview` 不因 Phase 8 改变。详见 [ADR-0098](./decisions/0098-node-phase-eight-mcp-registry-tool-loop-boundary.md)。

### Phase 9 SellerSprite visible bridge 与 Listing read-only 运行契约

Phase 9 新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_business.sqlite3`，不复用
`ivyea_runtime.sqlite3`、`ivyea_knowledge.sqlite3` 或 `ivyea_mcp.sqlite3`。
数据库 schema version 为 1，使用 WAL、`busy_timeout=10000`、`BEGIN IMMEDIATE`、
`0600`、integrity check 和 future-schema guard；pairing/import/listing query 都按
owner 和可选 `x-ivyea-session` 过滤，token 只保存 SHA-256 hash。

启用 `SELLERSPRITE_BROWSER_ENABLED` 只打开用户主动触发的 visible DOM/upload bridge，
不是浏览器自动化。`POST /v1/sellersprite-browser/pair` 创建 5 分钟一次性 pairing；
来自 HTTPS `sellersprite.com` 子域的 `POST /ingest` 只接受 `pairing_token` 和
`title`/`url`/`text`/`tables`，`POST /upload` 只接受内存中的 CSV、JSON、XLSX。限制为
2 MiB ingest body、20 MiB 文件、1000 行、200000 字符、每用户每 60 秒 10 次；Origin、
schema、模式提示、敏感字段、URL 认证/query/hash 和文件路径都会 fail closed。历史
只保存规范化 rows、page title/url 和脱敏 audit/provenance，不保存原始全文，也不读取
远程电脑 Downloads。状态固定报告 `manual_trigger_only=true`、`read_only=true`、
`credential_access=false`、`network_api=false`；Cookie、localStorage、sessionStorage、
token、插件和后台浏览器控制永远不可用。开关关闭时 pair/upload/ingest 明确返回
`BRIDGE_DISABLED`/403。

Listing `/v1/listing/publish/capability`、`products/search`、`product-type`、
`erp-evidence`、`stores` 和 `preview` 只提供 fixture-backed read/query/evidence/preview。
product search 只有 opaque attributes 非空且请求身份匹配才生成 query ID；getProductType
只接受包含 Object `properties` 的有效 schema；ERP evidence 只投影 review-safe 字段，
完整 SKU/ASIN/store/marketplace/product type 匹配才生成 query ID。失败、缺 fixture、
身份不匹配和 invalid schema 保留 `data_gap`、`error`、`provenance` 和空 `query_id`，
不猜字段。标题/五点/描述/ERP 字段只能在 preview 中标成 `candidate_only`；`official_request`
保持 `null`，`write_gate.ready=false`、`external_writes=false`、
`lingxing_operate_enabled=false` 固定不变。真实 SellerSprite API、Amazon/ERP/领星写入、
`product/publish` 和复杂 Listing 业务继续由 FastAPI sidecar 提供，`/api/*` ownership
不变。隔离验证命令是 `pnpm run test:phase9`，完整进程验证是 `pnpm run test:process`，
详见 [ADR-0099](./decisions/0099-node-phase-nine-sellersprite-listing-readonly-boundary.md)。

### Phase 11 Amazon / LingXing / ERP 只读 facade

Phase 11 的 Node 领域入口只处理已复核的只读 contract，默认使用内存
`FixtureReadonlyTransport`，不读取供应商凭据、不启动真实 provider、不调用 Amazon、领星、
ERP、供应商或生产 MCP。运行时可通过 `createServer({businessFixtures, businessTransport,
businessReadonlyOptions})` 注入测试 fixture；transport 必须显式声明 `fixture=true`，
否则构造器直接拒绝。没有匹配 fixture 时返回 `503 sidecar_required`，不会猜字段或伪造
成功；生产部署应把这些 `/v1` 路径视为可观测的只读兼容 surface，并继续配置可选的
`IVYEA_OPS_BACKEND_URL` 以提供原 `/api` 业务。

选定路径为：

- `GET /v1/lingxing/status`、`/accounts`、`/datasets` 和 `POST /v1/lingxing/read/{dataset}`；
  后三者/前者均保留 `/api/lingxing/*` 的 sidecar path，read 只允许已复核的 sellers、
  fba_stock、asin_profit、product_performance、sp_campaign_report、sp_campaign_hour、
  promo_coupon、promo_seckill、promo_manage、promo_vip_discount、promo_listing 数据集。
- `GET /v1/store/inventory`、`/profit` 与 `GET /v1/cockpit/promotions`、`/ads`、
  `/ads/hourly`、`/status`；保持真实 query 名称、days/窗口约束、分页和 stale/errors
  shape，库存/利润不跨币种聚合。
- `GET /v1/asin/{asin}` 与 `POST /v1/amazon/asin/inspect`；ASIN detail 仅读取已有
  storage，inspect 只做严格 10 位格式校验，不是 Amazon page transport。
- `GET /v1/business/capabilities` 与 `/v1/health` 的 capability metadata；明确
  `surface=read`、`fixture_only=true`、`node_fixture_only` ownership 和
  `fastapi_sidecar_when_fixture_missing` boundary。

成功 response 保留上游字段，并增加 deterministic SHA-256 `query_id`、capability、
`surface=read` 和含 runtime/source/fixture/sidecar path/query/scope 的 provenance；失败
response 的 query ID 为空。空数组是合法结果，stale 或 errors 会保留 HTTP 200 并增加
`data_gap`。默认响应最多 5000 个递归数组项、512 KiB 序列化 payload；请求体最多 256 KiB，
默认超时 30 秒，按 owner/session/capability 默认每 60 秒 60 次。测试可以注入这些限制。
所有 domain response、failure reason 和 business audit detail 复用 `BusinessStore`
脱敏规则，Bearer/cookie/token/password/secret/api_key 不进入响应或日志。

Phase 11 routes 复用 session、admin 和 Origin allowlist。LingXing/store/cockpit 路由
要求管理员；ASIN detail/inspect 要求登录。fixture 必须声明 owner，可选 session_id，
foreign owner/session 直接表现为 `sidecar_required`。超时、限流、上游权限、不完整 payload
和大小超限分别映射为 `504 upstream_timeout`、`429 upstream_rate_limited`、
`403 upstream_forbidden`、`502 incomplete_payload/upstream_failed` 和 `413`。

LingXing probe/accounts mutation/operate/optimizer/automation、广告调价/sync、Amazon
审计或 listing jobs、ERP product publish、库存/订单更新、自动化、真实 MCP、真实供应商
transport 和所有 Listing publish 仍是 FastAPI sidecar-owned/unsupported。SellerSprite
仍默认关闭且只允许用户主动 visible DOM/CSV/JSON/XLSX read-only ingest；
`LISTING_PUBLISH_EXECUTION_ENABLED` 仍固定关闭，ERP evidence 仍为 candidate-only preview。
详见 [ADR-0100](./decisions/0100-node-phase-ten-amazon-lingxing-erp-readonly-boundary.md)。

### Phase 13 provider transport 与 model configuration

Phase 13 在 Phase 5/6 的 provider-neutral runtime 之上增加 Node-native Chat Completions
transport 和模型配置 facade。Node 只登记 `fixture`、`deepseek`、`openai` 和
`openai-compatible`；`openrouter`、`siliconflow`、`dashscope`、`zhipu`、coding provider、
`groq`、`together`、`xiaomi`、`kimi` 等 provider 的完整 IvyeaAgent catalog/auth 仍返回
`501 sidecar_required`，继续由 FastAPI 提供。新增环境变量如下，非空的
`hub_settings.json` 值仍优先于环境变量：

| 键 | 用途 | 默认/限制 |
|---|---|---|
| `IVYEA_AGENT_API_KEY_REF` | API key 的服务端引用 | 只允许 `env:NAME`；Node 只在请求时从进程环境读取，不把引用值或解析后的 key 返回给客户端 |
| `IVYEA_AGENT_HEADERS_JSON` | Chat Completions 的额外 HTTP headers | JSON object；拒绝 `Authorization`、`Cookie`、`Host`、`Content-Length`、CR/LF 和控制字符；health 只列 header names |
| `IVYEA_AGENT_TIMEOUT_MS` | 单次 provider attempt timeout | 默认 `60000`，范围 `1000..120000` ms |
| `IVYEA_AGENT_RETRY_MAX` | provider retry 次数 | 默认 `2`，范围 `0..3`；不允许取消、认证、404、其它 4xx 或协议错误触发 retry |
| `IVYEA_AGENT_RETRY_BASE_MS` | retry/backoff 基准等待 | 默认 `250`，范围 `0..10000` ms；429 的 `Retry-After` 受上限约束 |

对应的 settings 槽位是 `ivyea_agent_api_key_ref`、`ivyea_agent_headers`、
`ivyea_agent_timeout_ms`、`ivyea_agent_retry_max` 和 `ivyea_agent_retry_base_ms`。
`api_key` 与 `api_key_ref` 互斥，切换时会清空另一槽位；headers 只允许安全的自定义
名称和值。配置写入先保存加密 settings，再登记 `ivyea_agent.sync_model` effect；默认
结果是 `sidecar_required`，不会启动 IvyeaAgent、写外部配置或伪造同步成功。

Node 提供：

- `GET /v1/model/providers`：登录后返回 Node catalog、active safe health metadata 和 FastAPI sidecar provider 列表；不返回 key/header values。
- `GET /v1/model/providers/{provider_id}/models`：登录后返回 Node-native model list；sidecar-owned provider 返回 `501 sidecar_required`。
- `GET /v1/model/status`、`GET /v1/model/health`：登录后返回 configured/available/model/reason/key status/source/header names/timeout/retry/capabilities。
- `POST /v1/model/configure`：仅管理员并通过 Origin guard；只接受受控 provider/model/base URL/key/reference/headers/外部开关和 retry 字段，响应只包含脱敏 metadata、版本和 side-effect delegation。

非流式响应使用 Chat Completions JSON；stream 使用分块 SSE，`text` token、tool-call
按 index 聚合，`usage`、`finish_reason` 和协议错误进入 provider/runtime 的 meta 或 error
事件，并落入现有 durable/live event rail。HTTP 401/403、404、其它 4xx、429、5xx、网络、
timeout、取消和 malformed JSON/SSE 分别保持可区分的安全错误分类；上游 error body 永不
复制到日志、响应、事件或 audit。真实 DeepSeek/OpenAI 请求只有在
`IVYEA_AGENT_EXTERNAL_ENABLED=1|true|yes|on` 或存储设置显式开启后才允许；fixture/mock
永远不出网。测试和 child-process probe 只能使用 in-process mock 或 `127.0.0.1` fixture
server，禁止真实模型、Amazon、领星、ERP、SellerSprite、MCP、Feishu 或 SIF 调用。

### Phase 14 native knowledge parser、hybrid retrieval 与 advanced memory

Phase 14 在 Phase 7 的 `IVYEA_OPS_DATA_DIR/ivyea_knowledge.sqlite3` 上增加 Node 原生表和
`node/knowledge-native.mjs` boundary，不改变旧 schema version 1、WAL、`busy_timeout=10000`、
`BEGIN IMMEDIATE`、integrity/future-schema fail-closed 或 0600 文件权限。Node 默认使用
`node-native-parser-v1`，原生解析 plain text、Markdown、JSON、JSONL、CSV、TSV、HTML 和常见
代码扩展；DOCX、XLSX、PPTX 使用受限的内置 ZIP/zlib reader。PDF、DOC、XLS、PPT、ODT、ODS、
ODP、RTF 与未知格式返回 `status=unsupported`、`delegation=fastapi_sidecar` 和 warning，不能
把空文本当作成功解析。

上传支持前端 multipart 的 `file/title/id/source_url/source_type/license/tags/confirm/rebuild`
字段，也支持本地 JSON/base64 body；原件写入 `IVYEA_OPS_DATA_DIR/knowledge-uploads` 并保持
0600。文档 metadata、版本、约 1200 字符 chunks、index state、review/publication、rollback、
delete、audit/governance events 和 idempotency key 都持久化在同一 SQLite boundary。Node 提供
本地 knowledge upload/uploads/apply/import-directory/files/file/search/reindex/governance/changes/
reviews/review/rollback/delete 以及 retrieval status/embeddings/search/sync；未迁移的 remote/full
IvyeaAgent governance、watchlist/evidence 和其它 `/api/ivyea-agent/*` 仍返回明确的
`501 sidecar_required`。

默认 embedding backend 是离线的 `node-local-deterministic`：token 经 SHA-256 映射到 32 维
归一化向量并持久化，检索用 `0.65 * lexical + 0.35 * cosine semantic` hybrid score。旧
`node-sqlite-lexical`/`deterministic_lexical` capability 字段继续兼容，新增 native index、
`ranking_mode=hybrid_lexical_semantic`、embedding backend、document/chunk/version/review/published
provenance。真实 embedding/model/provider 必须显式开启；测试、lint 和 process probes 不访问
外部网络或真实模型。

advanced memory 通过现有 memory entries/versions 兼容 facts、preferences、summaries、写入、
更新、删除、搜索和 chat 注入，并增加 episodes、conflict metadata、redacted audit、future
`valid_from`、expired `valid_until` 与 dry-run prune。相同 owner/tenant/session/name/category
的矛盾更新保留最新内容但标记 uncertain/conflict；tenant 非空时使用稳定 storage-owner
namespace，避免不同租户复用旧唯一键。所有 native document、legacy shadow card、upload 和
memory 结果在 merge/注入前做 owner/tenant/session scope filtering；snippet、episode、audit
和 chat context 脱敏 bearer/key/token/password/secret/cookie/session/JWT 等敏感值。unsafe
`/v1` mutation 统一检查 Origin，非管理员治理/写入保持拒绝。

Phase 14 不宣称完整 IvyeaAgent 或全量 Node 迁移：真实 provider、完整知识治理/审核流、vision、
Amazon、领星、ERP、MCP、Feishu、SIF、SellerSprite 和生产写操作继续由 FastAPI sidecar 提供；
`Dockerfile.fastapi`、Python requirements 与 IvyeaAgent 依赖必须保留。事项 140 安全合同不变：
`SELLERSPRITE_BROWSER_ENABLED=false` 默认关闭且不可读取 Cookie/localStorage/sessionStorage/token
或代理 SellerSprite API，`LISTING_PUBLISH_EXECUTION_ENABLED=false` 不调用 `product/publish`，
ERP listing evidence 仅 `candidate_only_preview`。验证使用 `node/phase14.test.mjs`、
`node/phase14-process-probe.mjs` 和完整 `pnpm test`/lint；本机 Python pytest、Docker daemon 或
浏览器/CDP 不可用时，部署文档必须按环境限制如实记录。

### Phase 15 IvyeaAgent compatibility core

Phase 15 的 Node compatibility core 使用独立的 `IVYEA_OPS_DATA_DIR/ivyea_compat.sqlite3`，schema version 为 `1`，与 knowledge、runtime、MCP 和 Skill Center 数据分开。`GET /v1/system/bootstrap` 与 `GET /v1/manifest` 返回 `api_version=v1`、`compatibility_version=15.0.0`、`complete=false`/`not_complete=true`、`provider=fixture-only`、`source=node_fixture` 和 FastAPI sidecar delegation；这组响应是能力边界声明，不代表完整 IvyeaAgent 已由 Node 替换。

`/v1/skills` 与 `/v1/skills/search` 只读取仓库内 `node/fixtures/ivyea-agent-skills.json` 的固定安全记录，并返回 id/title/domain/version/description/triggers/capabilities/source/trust。记录声明 `executable=false`、`installable=false`、`trust_boundary=builtin_fixture_only`；选择按 owner/session 持久化，enable/disable 需要管理员权限，Node 不执行 SKILL.md、外部命令或远程安装。

`/v1/files` 使用 generated UUID opaque id，不接受本地路径。文件按 owner hash 子目录和 session 元数据隔离；单文件上限 10 MiB、请求上限 16 MiB、每 owner 每分钟最多 30 次新上传，扩展名/MIME、敏感文件名、NUL、路径穿越和符号链接均拒绝。文件使用临时文件 + rename 原子落盘并保持文件 `0600`、目录 `0700`；列表、metadata、受控 read/download、status、delete、cleanup 和 idempotency replay 都不暴露物理路径。文本扩展由 Node 解析，PDF、旧 Office、ODF、RTF、图片和二进制只返回 `sidecar_required` 解析状态，但允许受控 download。

`/v1/system/service/status|health|config|logs` 只检查 Node runtime、compat store 和 sidecar 配置，不启动 agent、Hermes、子进程、systemctl 或生产服务。start/stop/restart/autostart 返回 `501`、`error=sidecar_required`、`executed=false`、`plan_only=true`、`fail_closed=true`。`/v1/auth/*` 只报告固定 provider allowlist 的脱敏状态和 delegation，不保存或回显 OAuth token；`/v1/config/feishu*` 与 `/v1/config/amazon*` 只返回 configured/value_set 或 `sidecar_required`，复用 RuntimeService 的 session、管理员权限、Origin/CSRF、现有加密设置和审计回调，绝不返回 raw secret。

SellerSprite/Listing/ERP 安全合同不变：`SELLERSPRITE_BROWSER_ENABLED=false`，Node 不读取 Cookie/localStorage/sessionStorage/token、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能是 `candidate_only_preview`。真实 OAuth、远程 skills、非文本解析、真实 service control、Feishu/Amazon actions 和完整 IvyeaAgent governance 继续由 FastAPI sidecar 提供，必须保留 `Dockerfile.fastapi`、Python requirements 和 IvyeaAgent 依赖。验证使用 `pnpm run test:phase15`、`pnpm test`、`pnpm run test:process`、`pnpm run lint`；所有 Phase 15 fixture/probe 默认不联网。

### Node Phase 16 native MCP transport 与业务 tool registry

Phase 16 在既有 `ivyea_mcp.sqlite3` registry 上增加 native MCP transport boundary，但不复制 FastAPI `/api/mcp` 的生产 catalog。`POST /v1/mcp/rpc` 支持 MCP `2025-06-18` JSON-RPC 的 `initialize`、`ping`、notifications、`tools/list` 和 `tools/call`；stdio 只消费调用方注入的 streams，Streamable HTTP 只消费注入的 fixture `fetchImpl`，并支持分块 SSE 与 line-delimited JSON。Node 不读取 `mcp.json`、不启动任意 command、不访问浏览器凭据，也不隐式连接真实 Amazon、领星、ERP、Feishu、SIF 或 SellerSprite。

| 键 | 用途 | 默认/限制 |
|---|---|---|
| `IVYEA_MCP_EXTERNAL_ENABLED` | 外部 MCP transport 显式 opt-in | 默认关闭；只接受 `1`、`true`、`yes`、`on`。关闭时 transport 返回 `external_transport_disabled`，fixture transport 不受影响。 |

transport frame 默认上限为 256 KiB、每次解析最多 256 frames、请求默认超时 10 秒；registry 工具参数/结果仍受既有 64 KiB/128 KiB 限制，并执行最多 2 次受控 retry、全局/每 principal 并发限制和 AbortSignal cancellation。tool metadata 记录 `builtin_fixture`/`trusted`/`untrusted` trust、`none`/`owner`/`owner_session` isolation、approval requirement 和 provenance；调用统一经过 scope、principal、trust、owner/session、schema、approval、timeout 和资源 policy gate。幂等键按 owner/session 隔离，审计只写脱敏摘要，持久化在 `IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3`。

内置业务 registry 只注册 read tools：Amazon ASIN inspect/detail、LingXing status/accounts/datasets/read、inventory/profit、cockpit、Listing stores/product/type/ERP evidence/preview/capability 与 SellerSprite visible-DOM evidence query。业务 adapters 复用既有 fixture facade，保留 `query_id`、`provenance`、`data_gap`、`identity_mismatches`、`sidecar_required` 和 `candidate_only_preview`；没有 fixture 时明确 delegation，不把空或 fixture response 说成真实业务数据。`LISTING_PUBLISH_EXECUTION_ENABLED=false`、不注册 `product/publish`；`SELLERSPRITE_BROWSER_ENABLED=false` 时返回 `browser_bridge_disabled`，无 Cookie/localStorage/sessionStorage/token/API proxy。真实 `/api/mcp`、IvyeaAgent MCP server admin、ops-tools、真实业务 transport 和写操作继续由 FastAPI sidecar 提供。

### Node Phase 17 durable background jobs 与 automation

Phase 17 在 `IVYEA_OPS_DATA_DIR/background_jobs.sqlite3` 使用独立 schema version 1，不修改既有 `ivyea_runtime.sqlite3` schema 2，也不双写 FastAPI 的 `jobs.sqlite3`、`schedules.sqlite3` 或 insight job 目录。数据库启用 WAL、事务、启动 integrity/schema guard，并保存 `background_meta`、`job_definitions`、`job_runs`、`job_attempts`、`job_events` 和 `job_audit`；终态 run 按 definition retention 清理，且不会把 cleanup 当成业务成功。

Node 原生 routes 为：

- `GET/POST /v1/jobs`：按 owner/tenant/session 列出或创建 run；`POST /v1/jobs/{id}` 不是通用写入口，详情使用 `GET /v1/jobs/{id}`。
- `GET /v1/jobs/{id}/events`：durable SSE replay/live stream，事件保持 `event/data/seq/terminal` envelope；`POST /v1/jobs/{id}/cancel`、`POST /v1/jobs/{id}/resume`：取消/恢复。
- `GET/POST /v1/automations`、`GET/PATCH/DELETE /v1/automations/{id}`：definition CRUD；`/runs` 查询运行，`/run`/`/trigger` 手动触发，`/enable`、`/disable`、`/pause`、`/resume` 管理生命周期。
- `POST /v1/reports`、`POST /v1/insight/jobs`：只创建明确标为 `sidecar_required` 的 delegation run，不生成假报告、假结果或外部导出。

definition/run 支持 `manual`、`interval`、五段本地时区 `cron`/`scheduled`、`record`、`event` 和 `webhook` trigger metadata；字段包含 next-run、misfire (`fire_once`、`skip`、`catch_up`)、`queue`/`skip`/`allow` concurrency policy、maxConcurrent、retry/backoff、timeout、pause/resume、幂等键、lease/heartbeat、progress、result/error、created/started/finished timestamps 和 owner/tenant/session。Node worker 使用 unref timer，HTTP server 不等待 job handler；startup/tick 会恢复过期 lease，重试次数、退避、超时和取消均有 durable audit/event。非 admin 请求的 job/automation scope 不匹配统一返回 404，避免泄露其他 owner/tenant 的任务。

默认 adapter 只有本地 `fixture.echo`、`fixture.progress`、`fixture.fail`、`fixture.sleep`、`fixture.redact` 和测试显式注入的 fixture handler；没有任意 shell/child-process 执行路径。`IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` 只是外部 adapter 的必要 opt-in，真实 transport/write 还必须由受控部署显式注入 adapter、满足 approval/policy，并且本阶段未迁移的 Amazon、LingXing、ERP、SellerSprite、Feishu、SIF、MCP、report、insight kind 会以 `delegated`/`sidecar_required`/data-gap 终态结束。旧 `/api/automation`、`/api/schedules`、`/api/insight` 仍由 FastAPI sidecar 负责；没有 `IVYEA_OPS_BACKEND_URL` 时由 Node 返回明确 `sidecar_required`/503。

安全约束不变：`SELLERSPRITE_BROWSER_ENABLED=false`，Node 不读取 Cookie、localStorage、sessionStorage 或 token，不启用插件、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。Phase 17 的 fixture/probe 默认不联网、不启动真实 agent/Hermes/MCP/Feishu/Amazon/领星/ERP/SellerSprite，不代表完整 IvyeaAgent 或全量 Node migration 已完成。

### Node Phase 18 terminal/process/streaming 与 CLI fixture boundary

Phase 18 使用独立的 `IVYEA_OPS_DATA_DIR/terminal_runtime.sqlite3`（schema version 1、WAL、事务和启动完整性检查），不修改或双写 `ivyea_runtime.sqlite3`、FastAPI terminal store 或 jobs 数据库。数据库保存 `terminal_meta`、`terminal_sessions`、`terminal_processes`、`terminal_events`、`terminal_audit`，包括 owner/tenant/session、状态、退出码/信号、时间戳、approval、尺寸、输出摘要、资源限制和脱敏审计。

Node 原生入口为 `GET/POST /v1/terminal/sessions`、session 的 history/events/process/audit/input/resize/approve/close routes，`GET/POST /v1/processes` 生命周期 routes，`POST /v1/cli/parse` fixture CLI event parser，以及 `/v1/terminal/sessions/:id/events` SSE 和 `/v1/terminal/sessions/:id/ws` WebSocket upgrade。SSE 提供 named event/data、`: connected`/`: heartbeat`、`from=seq` replay 和 bounded queue；WebSocket 要求 masked client frames，支持 output/exit/error/system/pong、ping、close 和 runtime close cleanup。

默认 adapter 只允许 `fixture.echo`、`fixture.progress`、`fixture.sleep`、`fixture.fail`。Node 不执行任意 shell、PTY 或 `child_process`；cwd 只能是 `fixture://workspace`，env 必须为空对象，CLI parser 只归一化受控输入并对 secret 做 redaction。默认服务限制为最多 4 个并发 process、每个 owner/tenant 最多 32 个 sessions、单 process 60 秒运行时和 256 KiB 输出，事件单条最多 32 KiB、每 session 保留最多 2,000 条，idle 默认 30 分钟回收；请求可在实现范围内收紧 runtime/output/queue 限制，但没有新增可公开配置的环境变量。

审批未通过的 process 保持 `waiting_approval`，取消/stop/kill/timeout 映射为明确的终态和 signal；startup 会把未完成的 running fixture process 标为 `orphaned` 并写审计，owner/tenant 不匹配统一返回 404。真实 `/api/terminal/*`、`/api/agent-cli/*`、FastAPI PTY、IvyeaAgent/Hermes CLI 和 agent console 仍由 sidecar 提供；未等价迁移的真实 CLI 返回 `503 sidecar_required` 与 `delegation=fastapi_sidecar`。Phase 18 默认离线，不启动真实 agent、Docker、浏览器或生产服务，不代表完整 IvyeaAgent 或全量 Node migration 已完成。

### Node Phase 19 media/exports/file processing 与 desktop compatibility

Phase 19 使用独立的 `IVYEA_OPS_DATA_DIR/media_exports.sqlite3` 和 `IVYEA_OPS_DATA_DIR/media-export-files/`，不修改或复用 `ivyea_compat.sqlite3`、`background_jobs.sqlite3`、`terminal_runtime.sqlite3` 或 FastAPI media stores。数据库保存 opaque UUID file/artifact metadata、owner/tenant/session、解析状态、TTL 和脱敏审计；文件按 owner hash 子目录存放，目录 `0700`、文件 `0600`，临时文件以 `O_EXCL` 创建后原子 rename。对外只返回 id、安全文件名和 `/v1` URL，绝不接受或返回任意本地路径。

Node media 原生限制和默认值如下：

| 限制 | 默认值 |
|---|---:|
| 单文件 | 10 MiB |
| 上传请求体 | 16 MiB |
| 文本预览 | 512 KiB |
| 单文件 CSV/TSV 行数 / 列数 | 5,000 / 100 |
| 导出行数 / 列数 / 输出 | 5,000 / 100 / 10 MiB |
| 每 owner 文件数 / 占用 | 100 / 64 MiB |
| 全局占用 | 512 MiB |
| 每 owner 上传速率 | 30 次 / 分钟 |
| 文件 TTL | 7 天 |

`POST /v1/media/upload` 和 `/v1/media/files` 接受受控 JSON/base64 或 multipart 上传；文件名只允许安全 basename，敏感文件名、NUL、路径穿越、扩展名/MIME 不匹配和符号链接 escape 拒绝。文本/JSON/CSV/Markdown/HTML 使用 Node parser 做 bounded metadata；PNG/JPEG/GIF/WebP/BMP 只读取 header metadata；ZIP 只扫描 central directory，拒绝 unsafe entry、超过 1,000 entries、解压总量超过 100 MiB 或压缩比超过 1,000，不解压 Office 原件。PDF、PSD、Office、音频和视频可以保存原件，但状态为 `sidecar_required`/`fastapi_sidecar` 或 `unsupported`；Node 不运行 ffmpeg、不解析复杂 Office、不生成 thumbnail。

`GET /v1/media/files`、metadata/status/read、`download`、DELETE 和 cleanup 都经过 owner/tenant/session scope；管理员列表才可跨 owner，非管理员越权统一返回 404。download 使用 `Range`、`Content-Range`、`Content-Length`、`Accept-Ranges`、`application/octet-stream`、`nosniff`、`no-store` 和安全 `Content-Disposition`，不允许浏览器把 HTML/SVG 原件当同源页面执行。cleanup 只删除已过 TTL 或显式 before 的受控记录和文件，不能把删除报告成业务成功。

Node 原生导出格式为 `csv`、`json`、`md`/`markdown`、`html`；请求可指定 `columns`、`page`、`page_size`、文件名和 UTF-8 BOM。CSV 使用 RFC4180 escaping，Markdown 转义 pipe/newline，HTML 严格 escape；递归字段键名匹配 token/secret/password/cookie/authorization/API key/localStorage/sessionStorage/private-key 时输出 `[redacted]`。`xlsx`、`pdf`、`pptx`、`psd`、`deliverable` 和 `brief` 明确返回 `503 sidecar_required`，不返回伪造文件。直接导出走 `/v1/exports`；长导出走 `/v1/exports/jobs` 的 Phase 17 durable job/progress/cancel/resume 轨道，成功 artifact 写回同一 media store 并通过 opaque id Range 下载，取消/超时不会变成 `succeeded`。

`/v1/desktop/capabilities|status|plan` 与 `/v1/windows/capabilities|status|plan` 只是 compatibility facade。响应固定 `complete=false`、`platform_update_supported=false`、`plan_only=true`、`executed=false`、`fail_closed=true`、`sidecar_required=true`、`child_process=false`、`shell=false`、`powershell=false`、`browser=false`、`updater=false`、`external_network=false`；plan 的 token/secret/password/cookie/API key/localStorage/sessionStorage/private-key 字段只返回 `[redacted]`。Node 不启动桌面、Windows service、PowerShell、Shell、浏览器、updater、生产服务或任意 child process，也不新增 desktop 环境变量。真实 setup/update、Windows installer/updater、桌面控制、ffmpeg、Chrome、Python Office/PSD/report builder 仍由 FastAPI sidecar 提供。

manifest/health 的 business inventory 会列出 Amazon、LingXing、ERP 的 fixture-only read 与真实 transport sidecar；Feishu/SIF 是 status/delegated；SellerSprite 固定 `browser_enabled=false`、`credential_access=false`、`api_proxy=false`；Listing 固定 `publish_execution_enabled=false`、`candidate_only_preview=true`。Phase 19 默认离线，验证命令为 `pnpm run test:phase19`、`pnpm test`、`pnpm run lint`、`pnpm run test:process`、`pnpm run typecheck`、`pnpm build`、`python3 -m compileall -q server` 和 `git diff --check`；这些测试使用临时目录、fixture/mock 和 localhost，不代表完整 IvyeaAgent 或全量 Node migration 已完成。

### Node Phase 20 settings side effects、relay 与 autoconfig/remap

Phase 20 将 settings side effects 收口到独立的 `IVYEA_OPS_DATA_DIR/ivyea_settings_effects.sqlite3`，ledger schema 为 `2`。启动时会执行 SQLite integrity check；已存在的 schema 1 只增加 `settings_json` 列并升级 `PRAGMA user_version`，高于当前版本的数据库直接 fail closed。计划、事件、owner、base/target version、idempotency key 和更新锁仍在同一 ledger 中，锁文件为 `.ivyea-settings-effects.lock`，因此 settings、relay 和回滚共享一致的版本、幂等、并发、审计和恢复边界。

注册的七个 action 是 `hermes.sync_config`、`ivyea_agent.sync_model`、`sif.schedule_sync`、`feishu.sync_settings`、`data_sources.sync_relay`、`amazon.sync_config` 和 `lingxing.sync_config`。每个 action 默认 `status=sidecar_required`、`boundary=fastapi_sidecar`；Node 不写 `~/.hermes/config.yaml`、`~/.hermes/.env`、`~/.ivyea/mcp.json`、Feishu/Amazon/LingXing 外部状态，不启动 agent、MCP、Shell 或 child process。显式注入的 `settingsEffectAdapters` 仅用于测试或受控本地 fixture，adapter 只能收到已经脱敏的 settings context、changed keys、plan id、owner 和 source；不能拿到 API key、token、webhook、OAuth value 或 custom-source nested header 原文。

`GET /api/settings/effects/capabilities` 是管理员 endpoint，返回 schema、七个 action、默认 boundary、可用 status 和 `real_side_effects=false`。安全公开的 bootstrap/manifest capability 会隐藏 dependency 名称。计划/执行/查询/回滚仍为管理员接口，unsafe methods 要求允许的 `Origin`；同一 owner 复用相同 idempotency key 会 replay 原计划，换请求内容返回 `idempotency_conflict`，`expected_version` 不匹配或锁繁忙会拒绝。结果状态含 `planned`、`completed`、`noop`、`sidecar_required`、`failed`、`partial`、`partial_failed`、`rolled_back` 和 `rollback_failed`：fixture 与 sidecar 混合时保留 `partial`，fixture 失败时保留 `partial_failed`，不能压成 generic success/failure。

自定义数据源 save/delete 继续先更新本地 AES-GCM registry，再通过 `data_sources.sync_relay` 记录同步结果。默认 relay 只记录 `fastapi_sidecar` delegation，`writes_external_config=false`，不调用 `mcp-relay`、不生成 relay token、不覆盖用户自有 server；只有显式 fixture adapter 才能标记 `node_fixture` 完成。`POST /api/data-sources/autoconfig` 和 `/api/data-sources/remap` 在没有 `IVYEA_OPS_BACKEND_URL` 且没有 `dataSourceAdapters` fixture 时返回 `503`，payload 保留 `error=sidecar_required`、`delegation=fastapi_sidecar`、`external_network=false` 和配置提示；配置 backend 时由现有 FastAPI proxy 接管。fixture adapter 只接收校验后的 redacted source 和 bounded sample fields，返回值会再次 validate/redact，保持前端需要的 `source/report` 与 `ok/spec/matched/missing/error` shape。

IvyeaAgent `/v1/system/service/*`、`/v1/auth/*`、`/v1/config/feishu*` 和 `/v1/config/amazon*` 继续复用 Node 的 session、admin、Origin/CSRF 和 redaction contract，但 service control、OAuth、真实 configure/action 和 external transport 仍是 `delegated`/`sidecar_required`，不把 sidecar 能力标成 Node native。Amazon、LingXing、ERP 仍只允许 fixture-backed read、provenance、opaque `query_id` 或 `data_gap`；SellerSprite 始终 `browser_enabled=false`、`credential_access=false`、`api_proxy=false`，不读 Cookie/localStorage/sessionStorage/token；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。备份 schema registry 已同步接受 `ivyea_settings_effects.sqlite3` version 2。

Phase 20 默认 no-network/no-write。除显式 `settingsEffectAdapters`、`dataSourceAdapters` fixture 外，不执行 Hermes、IvyeaAgent、SIF、Feishu、Amazon、LingXing、ERP、MCP、SellerSprite、浏览器、Shell、PowerShell 或生产服务。需要真实副作用、connections deep health、autoconfig/remap 或 Feishu/Amazon actions 时，必须保留受保护的 FastAPI sidecar；本阶段只增加可恢复兼容 facade，不代表完整 IvyeaAgent 或全量 Node 迁移，`complete=false` 保持不变。

## Node Phase 21 business readonly aliases 与 fixture transport

Phase 21 的 `/api` aliases 只在 server/runtime 构造时明确提供 `businessFixtures` 或 `businessTransport` 才由 Node 拦截；这是离线测试和受控 fixture 的注入点，不是公开生产 transport 配置，也不新增环境变量。开启后，Node 复用同一份 `/v1` business readonly route registry 与 `BusinessReadonlyAdapter`，覆盖：

- LingXing `audit`、`dashboard`，以及已有 `status/accounts/datasets/read`；
- insight `kinds`、`options`；
- market/playbook `history`；
- home `watch`、`watch-snapshots`、`alerts`；
- Amazon audit `runners`、`sources` 和 listing `demo`，以及已有 ASIN/store/cockpit read aliases。

这些 routes 仍执行 request normalization、required response shape、owner/tenant/session-scoped fixture lookup、admin gate、Origin/CSRF、rate limit、timeout/AbortSignal、row/response byte bounds、redaction、query ID、provenance、audit 和 partial `data_gap`。前端依赖的 history/home array response 保持原始数组，不把 metadata 作为 enumerable array fields 写入；Node 通过 `x-ivyea-query-id`、`x-ivyea-runtime=node-native` 和 JSON `x-ivyea-provenance` response headers 传递 metadata。没有显式 fixture 时，Node 不拦截这些 `/api` aliases，现有 FastAPI proxy 继续接管；没有 backend 时返回 `503`、`error=sidecar_required` 和 `delegation=fastapi_sidecar`，不能把空数据或 sidecar 数据描述成 Node native。

Axios 没有默认发送 `x-ivyea-session` 时，API alias 使用经过认证 principal 的 `tenant` 与 `owner` 生成稳定的 `api-<sha256>` session key；显式 `x-ivyea-session` 优先。这个 fallback 只用于 API alias scope/rate key，不改变 `/v1` strict route 的原有 session semantics。MCP registry 注册相同 bounded read capabilities；HTTP array 结果在 MCP 层包装为 `{items,count,response_kind,http_status,query_id?,provenance?}`，不使用对象 spread 破坏数组索引。

Phase 21 不在 Node 生成 report/insight、执行 market research/playbook generate SSE、执行 home pulse/backfill/keyword collection、启动 Amazon audit、调用 LingXing probe/optimizer/automation/operate、访问真实 Amazon/LingXing/ERP/Feishu/SIF/SellerSprite transport 或执行任何业务写入。Listing publish 仍固定 `LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP listing evidence 仍是 `candidate_only_preview`；SellerSprite browser/storage/cookie/token/API proxy 仍关闭。保持 `complete=false`，真实 transport、SSE pipeline、report/download、writes 和未迁移 `/v1/*` 继续需要受保护的 FastAPI sidecar 或明确 unsupported/delegated response；不要删除 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent dependencies 或 sidecar 路径。

## Node Phase 22 Insight fixture jobs 与报告边界

Phase 22 的 `insightFixtures` 是 `createServer`/`RuntimeService` 的显式构造注入，仅供离线测试、隔离 child-process probe 和受控本地 fixture deployment 使用；它不是公开配置项，也没有对应的环境变量。未注入时 Node 不拦截 `/api/insight/*` 或 `/v1/insight/*`，有 `IVYEA_OPS_BACKEND_URL` 时继续代理 FastAPI，没有 sidecar 时返回 `503 sidecar_required`。

注入后可用的 bounded routes 对齐 FastAPI consumer contract：`kinds`、`options`、`estimate`、job create/list/detail、cancel、delete、resume、`jobs/:id/events?from=N` 和 `download?fmt=html|md|xlsx|json`。POST create 返回裸 `InsightJobMeta`，history 返回裸数组，内部 `succeeded` 映射为 `done`；事件落盘在 `background_jobs.sqlite3`，重启后可读取 detail 并从持久化 seq replay。请求 JSON、结果和下载均有硬大小限制，参数/结果/事件先脱敏；job 仍按 owner/tenant/session 隔离，使用 Origin/CSRF、幂等、审计、取消和终态删除策略。

fixture 结果通过 `provenance.fixture=true`、`provenance.external_transport=false`、`source=node_insight_fixture` 和 `data_gap.code=fixture_only` 明确来源。HTML/Markdown/JSON 只从已校验的 fixture doc 渲染；XLSX 只有 fixture 明确提供 bytes 才可下载，否则返回 `503 sidecar_required`，Node 不合成 Office 文件。真实报告/provider generation、market research/playbook generate SSE、Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作和未迁移 IvyeaAgent paths 仍需 FastAPI sidecar 或明确 unsupported/delegated response，`complete=false` 不变。

## Node Phase 23 market/playbook/Home fixture facade 与 sidecar boundary

Phase 23 的 `marketFixtures`、`playbookFixtures`、`homeFixtures` 也是 `createServer`/`RuntimeService` 的显式构造注入，不是环境变量或生产 transport 开关。注入 market/playbook fixture 后，Node 对齐 `GET /api|/v1/market/history`、`POST /market/research`、`POST /market/pulse`、`GET/POST /market/jobs`、`GET /market/jobs/:id`、`GET /market/jobs/:id/events?from=N`、cancel/resume/download，以及 playbook 对应的 history/generate/jobs/events/cancel/resume/download；direct research/generate 的 response 是 Python 兼容的 data-only SSE，每帧只有 `data: JSON`，事件类型限定为 `phase`、`progress`、`attempt`、`source`、`crosscheck`、`token`、`warn`、`error`、`done`。Home 只接管 bounded structured `pulse`、`category`、`category-result`、`market-series`、`keyword-pulse`，保留现有 consumer 的 raw arrays、字段名和 POST/GET 方法。

job 复用 `background_jobs.sqlite3` 的 durable definitions/runs/events/audit，支持 progress、terminal status、`from=seq` replay、resume、cancel、timeout、分类错误、幂等和 owner/tenant/session isolation。fixture response/event/header 统一带 `provenance.fixture=true`、`external_transport=false`、`source=node_phase23_fixture` 和 `data_gap.code=fixture_only`；history/home metadata 继续通过 `x-ivyea-query-id`、`x-ivyea-runtime`、`x-ivyea-provenance` headers 传递，不污染 raw array body。所有请求、结果和事件仍受 Origin/CSRF、schema/size/rate、redaction 和审计约束。

未注入或不匹配 fixture 时，`/api` 路由继续让现有 FastAPI proxy 接管，direct `/v1` route 返回明确 `503 sidecar_required` 和 data gap。Home watchlist/market-watch CRUD、record/backfill、keyword extends/live provider pulls、真实 Sorftime/MCP/provider、报告生成和通用 report export/status/result-index 没有在本阶段取得 Node ownership；XLSX/PDF/PPTX 只有显式 sidecar artifact 才能下载，否则 `503 sidecar_required`，不合成伪 Office 文件。Amazon/LingXing/ERP/Feishu/SIF transport、所有业务写操作、SellerSprite browser/storage/API proxy、Listing publish、CLI/PTY/media/desktop 和未等价 IvyeaAgent `/v1/*` 继续 delegated/unsupported/fail-closed，`complete=false` 保持。

## Node Phase 24 result archive/index/read/export facade 与 sidecar boundary

Phase 24 的 `resultFixtures` 是 `createServer`/`RuntimeService` 的显式构造注入，只用于离线测试、隔离进程探针和受控 local fixture deployment，不是环境变量，也不代表真实报告 transport 已切换到 Node。注入后，Node 使用与 runtime 相同的 `IVYEA_OPS_DATA_DIR` 持久化 `result_archive.sqlite3`，把脱敏 value 与 metadata 存档；`fixture.result.archive` job 只携带 `result_id` 和 execution metadata，生命周期事件、progress、error、final、replay、cancel、resume、timeout、retry 和 audit 继续使用 `background_jobs.sqlite3`。

结果 API 是 `/v1/results`（GET/POST）、`/v1/result-index`（GET）、`/v1/results/:id`（detail/status/delete）、`/read`、`/events?from=N`、`/cancel`、`/resume`、`/download`，以及 `/api/ivyea-agent-bridge/result`。result ID 固定为 24 位小写十六进制；owner、tenant 和 exact session scope 不匹配统一返回 404，admin 只按既有权限规则跨 scope 查看。结果值最大 20 MiB、TTL 3 天；metadata、错误、事件和 artifact 会递归脱敏。读取保留 Python `server/app/services/capabilities/results.py` 的 16K inline/page、dotted path、列表行分页、长文本字符分页、大小写不敏感 query 和 object keys/type/size overview 契约；bridge 继续返回 `{ok:true,...}`，校验失败返回 `ok=false,error=bad_request` 等明确错误。

本地 fixture 结果响应和下载明确带 `provenance.fixture=true`、`provenance.external_transport=false`、`source=node_phase24_fixture` 与 `data_gap.code=fixture_only`。CSV、JSON、Markdown/MD、HTML 只从已脱敏的本地结果复用 media artifact；XLSX、PDF、PPTX、PSD、deliverable、brief 不能由 Node 合成，只有显式 FastAPI artifact 才能 delegated，否则 `503 sidecar_required`。没有显式 `resultFixtures` 时 direct `/v1` route 返回 `503 sidecar_required`，bridge 留给现有 FastAPI proxy/503；真实报告生成、provider/data-source transport、Feishu/SIF、Amazon/LingXing/ERP 写操作、SellerSprite、Listing publish、CLI/PTY/media/desktop 和未迁移 IvyeaAgent `/v1/*` 保持 delegated/unsupported/fail-closed，bootstrap/manifest 仍 `complete=false`。

## Node Phase 25 opaque-file processing 与持久化边界

Phase 25 的文件处理是显式 fixture/local slice，不新增环境变量，也不会因为配置了 `IVYEA_OPS_BACKEND_URL` 就把真实 provider 变成 Node native。处理入口只接受先由既有 `MediaExportService` 保存的 opaque `file_id`：`POST /v1/media/files/:id/process`、`POST /v1/media/process/jobs`，以及 `GET/POST /v1/media/process/jobs/:id`、`events?from=N`、`cancel`、`resume`。请求只允许 `file_id`、`operation=inspect`、可选 `session_id`、幂等键和有限 job controls；`path`、`file_path`、`local_path`、URL、command、shell、raw content/base64、任意 data/source 字段都会返回 `opaque_file_id_required`。非管理员读取和控制 job 必须匹配 owner、tenant 和 exact session；文件不存在或跨 scope 按 404 处理，header/body session mismatch 按 403 处理。

资源边界如下：既有上传仍使用 `MAX_MEDIA_FILE_BYTES=10 MiB`、`MAX_MEDIA_REQUEST_BYTES=16 MiB`、owner 总量/文件数/速率/TTL 限制；处理 payload 只携带 opaque ID，最多 10,000 ms fixture delay；文本源读取沿用 512 KiB，上行处理 preview 最多 `MAX_MEDIA_PROCESS_PREVIEW_BYTES=64 KiB`；图片只返回 magic/header metadata，不返回 raw bytes，`raw_available=false`。敏感文本 preview 遮蔽 Bearer token 以及 password/passwd/token/secret/cookie/authorization/api-key/private-key 模式；原始二进制不进入 job/result JSON。所有 job 复用 `background_jobs.sqlite3` 的 queued/running/succeeded/failed/cancelled/timed_out/delegated lifecycle、progress、SSE replay、cancel/resume、timeout、retry、audit、redaction 和 restart recovery。

原生能力仅为 bounded text inspection 和 image header inspection。DOCX/XLSX/PPTX/Office ZIP、PDF、PSD、audio/video 不由 Node 标准库解析，统一为 durable `delegated` 终态，包含 `error=sidecar_required`、`delegation=fastapi_sidecar`、boundary、provenance 和 `data_gap.code=sidecar_required`；不会合成 Office/PDF/PSD 文件，也不会启动 ffmpeg、Chrome、Shell 或 child process。显式传入 `resultFixtures` 时 native result 会通过现有 `ResultArchiveService` 写入 `result_archive.sqlite3`，结果仍遵守 Phase 24 的 24 位 ID、20 MiB、3 天 TTL、scope 和脱敏约束；没有 result fixture 时 processing 成功但不返回 `result_id`。现有 `backup.mjs` 会把 `media_exports.sqlite3`、`media-export-files/`、`background_jobs.sqlite3` 和 `result_archive.sqlite3`（存在时）纳入 data directory backup/restore，Phase 25 不创建第二套备份系统。

Phase 25 不接管 IvyeaAgent console files、真实 `/v1/files/*` 语义、广告审计 upload/start/download、视频 ffmpeg/frame/transcript、真实 report/provider/export、Feishu/SIF、Amazon/LingXing/ERP、SellerSprite、Listing publish、CLI/PTY、desktop 或其它外部 transport；这些继续由 FastAPI sidecar 或明确 `unsupported`/`503 sidecar_required` 负责。默认 `SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP listing evidence 仍只允许 `candidate_only_preview`；Bootstrap/manifest 的 `complete=false` 不变。

## Node Phase 28 runtime lifecycle compatibility 与 fixture 边界

Phase 28 不新增第二套 runtime/store/stream abstraction。Node 继续复用 `RuntimeStore` 的 `IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3`、`LiveStreamRegistry` 的内存 live stream 和 `RuntimeService` 的 durable event polling。`/v1/health`、`/v1/system/bootstrap`、`/v1/manifest` 都返回共享 `runtime_compatibility` metadata，其中 `complete=false`、`not_complete=true`、`provider_boundary.default=fixture-only`、`default_external_enabled=false` 和 `real_ivyea_agent=false` 是固定安全状态；manifest 同时列出 runtime-native、fixture-only 和 sidecar-required route families。

fixture provider 只生成确定性本地响应，不读模型 key、不访问网络。`IVYEA_AGENT_EXTERNAL_ENABLED` 仍默认关闭，`IVYEA_MCP_EXTERNAL_ENABLED` 仍默认关闭；没有显式可用 provider 时 `/v1/chat` 和 `/v1/chat/stream` 返回 503，而不是伪造答案。Phase 28 的 fixture success tests 注入内存 `FixtureProvider` 或 deterministic available provider，不能把该注入误当成生产 provider 配置。MCP tool-loop 只允许注册的 fixture/read-safe handlers，保留 owner/session isolation、approval、bounded retry、idempotency、timeout/cancel、redacted `tool_use`/`tool_result`/audit 和 checkpoint。

Runtime SSE 事件至少覆盖 `start`、`live_begin`、`token`、`text`、`meta`、`vision_tier`、`tool_call`、`tool_use`、`tool_result`、`permission_request`、`question_request`、resolved、`audit`、`final`、`error`、`cancel_requested`、`cancelled` 和 `live_end`。事件先写入 durable store，再由 live registry 通知订阅者；断线可按 session/task sequence cursor replay，进程重启从 durable events 恢复。`permission`/`question` response 必须匹配 owner/session 和 pending interrupt；rewind/branch 只复制 messages，明确不恢复文件或外部 side effects。

Phase 28 仍不接管真实 IvyeaAgent bridge、OAuth/subscription auth、model synchronization、remote knowledge/retrieval、service process control、PTY/CLI/media/desktop、Feishu/SIF/Amazon/LingXing/ERP real transports、SellerSprite API/browser/storage/token 或 Listing publish。部署仍须保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 兼容依赖和 authenticated `IVYEA_OPS_BACKEND_URL` sidecar；`SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false` 和 ERP `candidate_only_preview` 不变。

## Node Phase 29 媒体、导出、后台恢复与 desktop compatibility

Phase 29 不创建第二套生命周期或持久化抽象。`/v1/jobs` 继续复用 `background_jobs.sqlite3` 和 `BackgroundJobService`；`/v1/media/*`、`/v1/exports*` 继续复用 `MediaExportService`、`ResultArchiveService` 和现有 media export root；`/v1/desktop/*` 与 `/v1/windows/*` 继续复用 `DesktopCompatibilityService`。health、bootstrap 和 manifest 现在从同一份 compatibility registry 登记这些 route families、fixture-only 路径、sidecar-required 路径和 capabilities，固定 `complete=false`、`not_complete=true`、`background_job_external_transport=false`、`desktop_plan_only=true` 和 `desktop_execution=false`。

后台 job 的 durable store 记录 definition/run/attempt/event/audit，支持 owner/tenant/session scope、scoped idempotency、lease claim/heartbeat、过期 lease recovery、progress、SSE `events?from=N` replay、cancel、resume、timeout、retry 和 terminal state。Phase 29 测试通过模拟过期 worker lease 验证 `orphaned` recovery 后的 resume；外部 adapter 默认关闭，即使设置 `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` 也不会注册未迁移的业务 transport 或绕过审批。

## Node Phase 30 本地 service diagnostics

Phase 30 不新增配置项。`GET /v1/system/service/logs` 复用
`IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3` 中既有的 `mcp_audit`，通过
`RuntimeMcpRegistry.auditLog` 读取当前登录 principal 的本地兼容审计；它不是
FastAPI/IvyeaAgent 的日志读取器，也不会探测 sidecar 的端口、读取其文件或报告其
进程状态。服务状态里的 `health_scope` 是 `node_runtime`，`sidecar_health` 固定为
`not_probed`，`sidecar_probe=false`。

`lines` 缺省为 `80`，只接受十进制数字并限制在 `1..500`；`session_id` 可以来自
查询参数或 `x-ivyea-session`，且只能过滤当前 principal 自己的 session。返回同时保留
Python consumer 需要的 `logs.lines` 与 `logs.limit`，并提供 `logs.entries`；条目只含
受限的 ID、时间、session、task、tool、action、status 和二次脱敏后的 detail，detail
最多 4096 字节，响应不返回 principal。响应标记
`source=node_compat_audit`、`provenance.source=mcp_audit`、
`sidecar_logs_available=false`、`sidecar_probe=false`、`plan_only=true` 和
`fail_closed=true`，因此运维界面不能把这组数据显示成真实 sidecar 日志。

`POST /v1/system/service/start|stop|restart|autostart` 仍返回 `501`、
`error=sidecar_required`、`executed=false`，不会调用 shell、systemd、PowerShell、
child process 或网络。日志审计按 principal/session 做服务端过滤，不能通过猜测
session ID 读取其他用户；secret/password/token/api key 等字段在持久化和响应前都
继续经过 redaction。真实 IvyeaAgent service control、日志、auth/OAuth、provider/data
transport、Feishu/SIF、Amazon/LingXing/ERP 和业务写入仍需保留 FastAPI sidecar，
`complete=false`、SellerSprite disabled、Listing publish disabled 和 ERP
`candidate_only_preview` 不变。

媒体 process API 只接受已经上传且与当前 owner/tenant/exact session 匹配的 UUID opaque `file_id`，操作固定为 `inspect`；path、URL、command、shell、raw content/base64 和本地文件选择器继续拒绝。native inspect 仍受既有 MIME/扩展名、realpath/root/symlink、0600、配额、速率、TTL、redaction 和 Range 约束，文本 preview 有界，图片只返回 header metadata。原生 export 只允许 `csv`、`json`、`md`、`markdown`、`html`，产物 metadata 与下载继续走 `media_exports.sqlite3` 和 owner/tenant/session scope，敏感字段不进入 artifact；重复 scoped idempotency key 只 replay 同一 job/artifact。

`xlsx`、`pdf`、`pptx`、`psd`、`deliverable`、`brief`、Office/PDF/PSD parsing、ffmpeg audio/video、thumbnail/Chrome rendering 不由 Node 标准库伪造，统一是 `delegated` + `error=sidecar_required` + `delegation=fastapi_sidecar` 或明确 503。desktop/Windows 只返回 capabilities/status/plan，固定 `plan_only=true`、`executed=false`、`fail_closed=true`、`child_process=false`、`shell=false`、`powershell=false`、`browser=false`、`external_network=false`；不会启动本地命令、桌面应用、updater 或浏览器。部署仍须保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 authenticated sidecar；SellerSprite、Listing publish、LingXing/Amazon/ERP/Feishu/SIF real transport 与写入安全边界保持关闭或 candidate-only。

## Node Phase 31 console metadata and approval compatibility

Phase 31 does not add an environment variable. It reuses `IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3` schema version 3 rather than reading or copying Python `console_sessions.sqlite3`. `runtime_sessions.meta_json` holds bounded console title/preview/workspace/source metadata, `runtime_messages` holds imported messages, `runtime_interrupts` maps permission approval requests, and `runtime_console_presets` stores `(name, owner)` presets with same-owner upsert and principal-scoped list/delete. Fresh-process replay is expected when the data directory is persistent; a new isolated data directory must remain empty.

The native routes are `GET /v1/console/agent`, `GET/POST /v1/console/sessions`, `POST /v1/console/sessions/import`, `PATCH/DELETE /v1/console/sessions/{id}`, `GET /v1/console/sessions/{id}/approvals`, `GET /v1/console/approvals/pending`, and `GET/POST/DELETE /v1/console/presets*`. Session list supports bounded owner/workspace/source/search/pagination filters. Import validates `assistant|brain`, opaque IDs, message roles/content and count limits, then replaces the same deterministic RuntimeStore session on replay. Workspace values are display labels only; path binding is disabled.

`/v1/console/approvals/pending` only returns current-principal unresolved permission interrupts (`status=pending`); session approval history includes resolved and expired rows. RuntimeStore timestamps are milliseconds internally and are converted to Python/frontend-compatible seconds in responses. All console responses identify `runtime=node-native`, `source=node_fixture`, `provenance.source=runtime_store`, `fixture_only=true` and `external_transport=false`; metadata, previews, approval fields and preset text are redacted and bounded. The fixture agent brief's `ready` flag describes local FixtureProvider health, not real IvyeaAgent availability.

The real IvyeaAgent registry, Python console index, agent auth/transport, filesystem workspace binding, external approvals and other unconverted paths remain `sidecar_required`/delegated. No second console store, worker, stream registry, process controller, shell bridge or sidecar probe is introduced. Deleting an active session aborts local work before durable deletion; a late cancellation publish is an idempotent no-op. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and authenticated sidecar; `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP `candidate_only_preview`, `complete=false` and `not_complete=true` remain required.

## Node Phase 32 IvyeaAgent search configuration compatibility

Phase 32 对齐了真实 Python `settings_center`、`hub_settings` route、`ivyea_agent_service.py` bridge 和前端 `SearchSection` 的搜索配置 contract，但只接管可在 Node-only 离线部署中安全实现的部分。Node 不把 provider configuration 复制进 `DEFAULT_SETTINGS`、`hub_settings.json`、RuntimeStore 或日志，也不读取、代理或探测任何搜索 provider；`searchStatus()` 固定返回 `provider=builtin`、`label=内置（离线）`、`configured=false`、`fixture_only=true`、`external_transport=false`、`credentials_persisted=false` 和 `sidecar_required_for_external=true`。choices 是 `bocha`（博查）、`tavily`、`brave`、`serper` 和 `searxng`（SearXNG）。

Node-only routes are `GET/POST /api/settings/search` and `GET/POST /v1/config/search`. Both require a logged-in principal; POST also requires the existing Origin guard. `api_key`、`base_url`、`provider` 的类型、长度、allowlist 和无凭据/查询参数的 HTTP(S) URL 会先校验，错误返回 `422` 且不回显输入。`POST {"clear":true}` 只清除/重置 Node compatibility status，返回 `local_reset=true`、`sidecar_reset=false` 和 `configured=false`，不声称修改真实 IvyeaAgent。

真实外部 provider 配置、provider probe、外部 transport 和 sidecar reset 均是 `sidecar_required`：`/v1/config/search` 返回 `501`、`error=sidecar_required`、`delegation=fastapi_sidecar`；为兼容 Python `settings_center` 和前端 `data.ok` 分支，Node-only `/api/settings/search` 返回 HTTP 200 但 body 为 `ok=false`、`error=sidecar_required`，不会把失败伪装成成功。配置 `IVYEA_OPS_BACKEND_URL` 时 `/api/settings/search` 不由 Node facade 拦截，继续由 FastAPI sidecar authoritative proxy 处理。

health、bootstrap 和 manifest 的 capability/boundary metadata 标记 `search_config_status=true`、`search_config_clear=true`、`search_external_configure=false`、`search_provider_probe=false`、`search_external_transport=false`，并声明 `search_configuration.external_configuration=sidecar_required`、`credentials_persisted=false`。Focused HTTP/security tests 和 fresh-process probe 覆盖未认证/Origin、provider/base URL/body 校验、秘密 redaction、principal/data-root isolation、clear semantics、settings 不落盘、service-log 不泄露以及 replay 后仍为 builtin 空状态。默认 `IVYEA_AGENT_EXTERNAL_ENABLED=0`、`IVYEA_MCP_EXTERNAL_ENABLED=0`、`IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`、`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、`lingxing_operate_enabled=false`，`complete=false`、`not_complete=true`、ERP `candidate_only_preview` 和 FastAPI sidecar 保留不变。

## Node Phase 33 settings diagnostics compatibility

Phase 33 新增两个真实前端 consumer 使用的 settings 只读入口：`GET /api/settings/health` 和 `GET /api/settings/ai-log`。两者都要求普通登录用户，不要求管理员；只接受 GET，其他方法返回 `405 method_not_allowed`。配置 `IVYEA_OPS_BACKEND_URL` 时 Node 不拦截，继续把请求交给 FastAPI sidecar，以保留 Python 的 live integrations health 和进程内 AI call log 权威性。

无 sidecar 时，health 由 `node/settings-diagnostics.mjs` 读取 `loadSettings({dataDir})` 的配置存在性、显式本地 path 状态和注入 FixtureProvider 的 `health()` metadata。它不发 HTTP、不解析 PATH、不启动 CLI/child process、不探测 IvyeaAgent、视觉、Sorftime、SellerSprite 或其它外部服务；外部 provider 即使配置也不会被标成已探测或可用。响应固定带 `runtime=node-native`、`source=node_settings_diagnostics`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false`、`child_process=false` 和 provenance。密钥、token、Cookie、localStorage、sessionStorage 和 API key 只影响 configured boolean，不进入响应；SellerSprite 额外固定 `browser_enabled=false`、`browser_storage_access=false`、`cookie_access=false`、`token_access=false`。

`/api/settings/ai-log` 返回 `calls=[]`、`source=node_empty_compatibility_log`、`redacted=true`、`sidecar_required=true` 和 `data_gap`，不读取或伪造 Python `ai_synthesis_service` 的 in-memory deque。Node-only 这两条路径是 local metadata/compatibility facade，不代表真实 integrations health、IvyeaAgent availability 或 AI history；需要这些能力的部署必须保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 authenticated sidecar。Phase 33 的 focused contract/security tests、fresh-process probe、health/bootstrap/manifest probes 默认使用 temporary data、fixture/mock、localhost 和 no-network safety flags。

## Node Phase 34 IvyeaAgent status/version compatibility

Phase 34 新增真实前端已消费的 `GET /api/ivyea-agent/status` 和 `GET /api/ivyea-agent/version` bounded aliases。两条路径要求登录、只接受 GET，Node-only 且未配置 `IVYEA_OPS_BACKEND_URL` 时只读 `IVYEA_OPS_DATA_DIR` 中的配置元数据：status 返回 `ok=false`、`available=false`、`health=null`、脱敏 `base_url`、布尔 `token_configured` 和 `error=sidecar_required`；version 返回空 `version`/`installed`/`latest`，`available=false`、`latest_known=false`、`update_available=false`、`frozen=false` 和 `error=sidecar_required`。Node 不把 IvyeaOps 的 Node 版本当成 IvyeaAgent 版本，也不执行网络、CLI、child process 或真实 agent `/health` probe。

`base_url` 只保留合法 `http:`/`https:` URL 的 scheme/host/port/path，并去掉 userinfo、query 和 fragment；配置、环境变量或加密 settings 中的 agent token 只影响 `token_configured` 布尔值，绝不进入响应。响应带 `runtime=node-native`、`source=node_ivyea_agent_compat`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false`、`child_process=false`、`sidecar_required=true`、`delegation=fastapi_sidecar` 和 `provenance.redacted=true`。status/version 是全局本地配置元数据，不能按普通用户伪造不同结果；认证失败仍为 `401`，unsafe method 为 `405`。

Node-only 的 `POST /api/ivyea-agent/upgrade` 与 `GET /api/ivyea-agent/upgrade/progress` 只返回 `501`、`error=sidecar_required`、`started=false`/`phase=idle`，不运行 pip、GitHub release 查询、CLI、service restart 或其它副作用；auth、service-control 和其它 `/api/ivyea-agent/*` aliases 继续 `delegated`/`unsupported`/`sidecar_required`。配置 `IVYEA_OPS_BACKEND_URL` 时 status/version/upgrade/progress 全部由现有 FastAPI proxy 接管，Node handler 不做第二次请求。health/bootstrap/manifest 增加 `ivyea_agent_status_local`、`ivyea_agent_version_local`、`ivyea_agent_upgrade=false`、`ivyea_agent_sidecar_fallthrough=true` 和 `boundaries.ivyea_agent_aliases`，但 `complete=false` / `not_complete=true` 不变。

Phase 34 的 focused contract/security tests 覆盖未认证 401、GET-only 405、Alice/Bob 全局一致性、URL/token redaction、no-network、升级 fail-closed 501、capability metadata 和 FastAPI fixture fallthrough；fresh-process probe 覆盖共享/隔离 data directory、加密 token 不回显和升级无副作用。默认仍使用 fixture/mock/offline/no-network，`SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、`lingxing_operate_enabled=false`，ERP listing evidence 只能为 `candidate_only_preview`。

## Node Phase 35 IvyeaAgent skills aliases

Phase 35 新增真实前端技能目录 consumer 使用的两个登录保护只读 aliases：`GET /api/ivyea-agent/skills` 返回技能列表，`GET /api/ivyea-agent/skills/search?q=...&limit=...` 返回 bounded 搜索结果。未配置 `IVYEA_OPS_BACKEND_URL` 时，API facade 将请求映射到同一 `IvyeaCompatibilityService` 的 `/v1/skills` 或 `/v1/skills/search`，因此不会创建第二个 skill store；默认只加载 `node/fixtures/ivyea-agent-skills.json`，响应 `source=node_fixture`、`trust_boundary=builtin_fixture_only`、`trust=builtin_fixture`、`executable=false`、`installable=false`、`sidecar_required=false`。`q` 与 `limit` 仍由已有 `/v1` handler bounded normalization 处理。

列表和搜索只接受 GET；selection 仍走既有 `/v1/skills/:id/select` mutation，并按 principal owner + exact `x-ivyea-session` 持久化和回放。Node 不读取 `~/.ivyea/skills`，不安装远程技能，不执行 `SKILL.md`、外部命令或不受信任技能；技能 mutation、安装、live IvyeaAgent catalog 和 execution 都是 `sidecar_required`，不是 Node-native 能力。`IVYEA_OPS_BACKEND_URL` 存在时 aliases 原样 fall through 到 FastAPI，Node 不做第二次请求；local runtime 缺失时返回 503 `sidecar_required`，而不是伪造空成功。

health/bootstrap/manifest 增加 `ivyea_agent_skills_list_local=true`、`ivyea_agent_skills_search_local=true`、`ivyea_agent_skill_mutations=false`、`ivyea_agent_skill_installation=false` 以及 `boundaries.ivyea_agent_aliases.skills_list|skills_search=builtin_fixture_only`、`skill_mutations|skill_installation=sidecar_required`。本阶段默认 fixture/mock/offline/no-network，focused contract/security tests 和 fresh-process probe 使用临时 data root、禁止网络的 injected `fetchImpl`，并检查秘密 redaction、未认证/错误 method、backend fallthrough、跨进程 selection replay 和隔离目录；`complete=false`、`not_complete=true`、`SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、`lingxing_operate_enabled=false` 与 ERP `candidate_only_preview` 保持不变。详见 [`ADR-0124`](decisions/0124-node-phase-thirty-five-ivyea-agent-skills-alias-boundary.md)。

### Phase 39 IvyeaAgent console file aliases

Phase 39 exposes the authenticated, GET-only console artifact reads consumed by the real frontend: `GET /api/ivyea-agent/console/sessions/{session_id}/files`, `GET /api/ivyea-agent/console/files/{file_id}/text` and `GET /api/ivyea-agent/console/files/{file_id}/raw`. In Node-only mode these aliases map to the existing `ivyea_compat.sqlite3` opaque file lifecycle rather than copying the FastAPI console index. File IDs are opaque UUIDs; ordinary principals are filtered by owner and tenant, session listings filter by the requested session, and the `x-ivyea-session` header is not an authorization shortcut.

List and text responses use redacted `session://...` display paths only. Text previews are bounded and redact Bearer/password/token/secret/cookie/authorization/api-key/private-key values. Raw downloads preserve the existing `download=0` inline policy (controlled images and PDF only), attachment disposition for text/HTML, `nosniff`, CSP `sandbox` for inline media, `Accept-Ranges` and `206`/`416` behavior. HTML is never inline. Office/PDF/audio/video text parsing is explicit `501 sidecar_required`; Node does not expose physical paths, live index rows or upload/write operations through these aliases.

With `IVYEA_OPS_BACKEND_URL`, the alias handler returns before local authentication and the original method, path, query and body fall through once to the authenticated FastAPI sidecar. Without a local compatibility runtime, Node returns `503 sidecar_required`; `POST`, `PUT` and `DELETE` return `405` with `Allow: GET`. The local slice remains fixture/mock/offline/no-network and does not call IvyeaAgent, external providers, MCP, desktop Shell, browser automation or production writes. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies for the live console index, physical binding and parser paths. Health/bootstrap/manifest remain `complete=false` and `not_complete=true`; `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain required. See [`ADR-0128`](decisions/0128-node-phase-thirty-nine-console-file-alias-boundary.md).

### Phase 40 IvyeaAgent console session list alias

Phase 40 exposes the authenticated, GET-only `GET /api/ivyea-agent/console/sessions` alias consumed by `consoleSessions()`, `SessionRail.tsx` and `useConsoleCatalog.ts`. Query parameters retain the FastAPI contract: `workspace` is at most 120 characters, `source` at most 20, `q` at most 120, `offset` is `0..5000`, and `limit` is `1..200`; invalid values return structured `422` errors. Responses retain `{ok, sessions, workspaces, agent_available, total, offset, has_more}` and add redacted Node provenance.

The Node-only response is backed by `ivyea_runtime.sqlite3` / `RuntimeStore`, filters by authenticated principal owner and supports workspace, source, search and pagination. It is `owner_scoped=true`, `tenant_scoped=false` / `not_applicable`, and `session_scoped=false`: the Python `console_sessions.sqlite3` ownership model has no tenant column, and `x-ivyea-session` cannot widen the principal's result. Titles and previews are redacted; the Node runtime does not read or copy the Python live index, native IvyeaAgent `chat_sessions`, external console bridge rows or physical workspace paths.

With `IVYEA_OPS_BACKEND_URL`, the original method, path, query and body fall through once before local authentication. Without a local runtime the alias returns `503 sidecar_required`; non-GET methods return `405` with `Allow: GET`. The FastAPI sidecar remains required for the live index and its email/ID ownership semantics, while Node tests and process probes remain fixture/mock/offline/no-network. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, `SELLERSPRITE_BROWSER_ENABLED=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP `candidate_only_preview`, and `complete=false` / `not_complete=true`.

### Phase 41 IvyeaAgent console agent brief alias

Phase 41 exposes the authenticated, GET-only `GET /api/ivyea-agent/console/agent` alias consumed by `getConsoleAgent(sessionId)`, `useConsoleModel.ts` and `IvyeaAgentDock.tsx`. The optional `session_id` query parameter retains FastAPI's maximum of 200 Unicode code points; invalid values return structured `422`, wrong methods return `405 Allow: GET`, and a missing local RuntimeStore returns `503 sidecar_required` with an unavailable brief instead of a fabricated live-agent success.

The Node-only success response reuses `/v1/console/agent` and FixtureProvider health, preserving `agent`, `label`, `chip`, `display`, `per_turn_model` and `ready`, with `fixture_only=true`, `external_transport=false`, redacted provenance and `owner_scoped=true`, `tenant_scoped=false` / `not_applicable`, `session_scoped=true`. A specified session is checked against the authenticated RuntimeStore owner; a foreign `x-ivyea-session` header cannot widen access. Node does not read the FastAPI global-agent registry, external console bridge or real IvyeaAgent state, so live agent selection and registry semantics remain `fastapi_sidecar`.

With `IVYEA_OPS_BACKEND_URL`, the original method, path, query and body fall through once before local authentication. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeAgent compatibility dependencies for live registry, bridge and external transport behavior. Phase 41 tests and fresh-process/isolated probes use temporary roots, FixtureProvider and a throwing fetch implementation; `network_calls=0`, `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain required. See [ADR-0130](decisions/0130-node-phase-forty-one-console-agent-brief-alias-boundary.md).

### Phase 36 IvyeAgent model provider aliases

Phase 36 adds the real frontend model-provider reads as authenticated, GET-only Node aliases: `GET /api/ivyea-agent/model/providers` and `GET /api/ivyea-agent/model/providers/{provider_id}/models`. With no `IVYEA_OPS_BACKEND_URL`, both reuse the existing Node model catalog and return sanitized provider/model metadata only; the list includes local active metadata, and detail keeps the frontend `{ok, catalog}` shape with `catalog.models`, `provider_id` and `default_model`. API keys, authorization headers and custom provider secrets never appear in these responses.

The local catalog is static and fixture/offline metadata (`source=node_model_catalog`, `fixture_only=true`, `external_transport=false`). `refresh=1` on the local `fixture` provider replays that catalog and explicitly reports `refresh_executed=false`; refresh for a non-fixture/live provider, provider probe, live catalog discovery, OAuth/subscription auth and external model transport remain `501 sidecar_required` or delegated. Unknown providers return a bounded `404`, malformed encoded IDs return a bounded client error, and a missing local runtime returns `503 sidecar_required` rather than an empty success. With `IVYEA_OPS_BACKEND_URL`, the original path and query fall through once to the authenticated FastAPI proxy.

This phase does not import or depend on sunward-desktop private `@sunward/*` packages. The Electron Main stdio/NDJSON runtime and Creative Space embedded runtime are desktop client assembly, not a deployable server harness; IvyeOps remains an independent Node server runtime sharing only versioned protocol/schema. Desktop-only capabilities require a future narrow allowlisted Desktop Adapter, while server sessions, approvals, policy, audit and recovery remain IvyeOps-owned. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated sidecar. `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain mandatory. See [`ADR-0125`](decisions/0125-node-phase-thirty-six-ivyea-agent-model-provider-alias-boundary.md).

## Node Phase 37 IvyeAgent ops-tools metadata alias

Phase 37 adds the real console catalog read as an authenticated, GET-only Node alias: `GET /api/ivyea-agent/ops-tools`, with the Python-compatible `module` and `query` query parameters. In Node-only mode, the response is a deterministic static catalog from `node/fixtures/ivyea-agent-ops-tools.json`; exact `module`/`board` filtering and case-insensitive `query` filtering are applied locally. Each row is explicitly `source=node_fixture`, `fixture_only=true`, `metadata_only=true`, `executable=false`, `sidecar_required=true` and `execution=fastapi_sidecar`; the response also reports `execution_available=false`, `execution_delegation=fastapi_sidecar`, `permission_filtering=fastapi_sidecar`, `dynamic_catalog=fastapi_sidecar` and a fixed redacted metadata-only principal.

The fixture contains only safe read/candidate-preview labels for frontend step rendering. It does not import the dynamic Python `ivyea_ops_tools` registry, expose tool parameters or secrets, implement `POST /api/ivyea-agent/ops-tools/call`, execute a tool, start a process, or contact IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, MCP, desktop Shell or production services. SellerSprite browser/storage/cookie/localStorage/sessionStorage/token/API proxy access remains false; `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, and ERP listing evidence remains `candidate_only_preview`.

When `IVYEA_OPS_BACKEND_URL` is configured, the alias handler returns before local authentication/response so the original path and query fall through once to the authenticated FastAPI sidecar. Without a usable local runtime, Node returns `503 sidecar_required` with an empty, explicitly unavailable catalog; non-GET methods return `405` with `Allow: GET`. The metadata GET itself is Node-native (`sidecar_required=false` at the route level), but dynamic catalog discovery, permission-aware filtering and all execution are sidecar-owned; health/bootstrap/manifest retain `complete=false` and `not_complete=true`. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies for the live catalog and execution path. See [`ADR-0126`](decisions/0126-node-phase-thirty-seven-ivyea-agent-ops-tools-alias-boundary.md).

## Node Phase 38 IvyeaAgent console workspaces alias

Phase 38 adds the real frontend preset-editor read as an authenticated Node alias: `GET /api/ivyea-agent/console/workspaces`, consumed by `client/src/api/consoleSessions.ts::consoleWorkspaces()` and `Capabilities.tsx`. In Node-only mode it reuses the existing `ivyea_compat.sqlite3` compatibility workspace fixture store, prepends the built-in `默认工作区`, and filters rows by the authenticated principal and tenant. The response keeps the frontend `{ok, workspaces}` envelope and marks `runtime=node-native`, `source=node_ivyea_console_workspaces_fixture`, `fixture_only=true`, `external_transport=false`, `owner_scoped=true`, `tenant_scoped=true`, `session_scoped=false` and `redacted=true`.

Every local row returns `path=""`, even if a legacy fixture row contains a path. Node does not read or expose filesystem paths, live FastAPI workspace indexing or cross-owner administration; `POST /api/ivyea-agent/console/workspaces` and `DELETE /api/ivyea-agent/console/workspaces/{name}` return explicit `501 sidecar_required` in Node-only mode with `executed=false` and `filesystem_binding=fastapi_sidecar`. Unsupported methods return `405` with `Allow: GET, POST` for the collection or `Allow: DELETE` for a named route. The `x-ivyea-session` header is intentionally not a scope key for this contract.

When `IVYEA_OPS_BACKEND_URL` is configured, the handler returns before local authentication and the original method, path, query and body fall through once to FastAPI. A missing local compatibility runtime returns `503 sidecar_required` with an empty workspace list. This slice is fixture/mock/offline/no-network only; it does not invoke IvyeaAgent, external providers, MCP, desktop Shell, browser automation or production writes. Retain `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies for live indexing, path binding and writes. Health/bootstrap/manifest remain `complete=false` and `not_complete=true`; the required safety flags and ERP `candidate_only_preview` boundary are unchanged. See [`ADR-0127`](decisions/0127-node-phase-thirty-eight-console-workspaces-alias-boundary.md).

## Node Phase 27 业务只读、Feishu/SIF 状态与写入边界

Phase 27 沿用既有 `BusinessReadonlyAdapter`、`FixtureReadonlyTransport` 和 `/v1` route registry，不创建第二套 transport、job/result/store 或生产 API client。只有 `createServer` / `RuntimeService` 显式注入 `businessFixtures`，或注入 `fixture=true` 且实现 `read()` 的 mock transport，Node 才会在本地处理新增业务只读契约；环境变量不会把真实 Amazon、领星、ERP、IvyeaAgent、Feishu、SIF、MCP 或 provider transport 打开。

新增的只读能力包括：

- 领星：`GET /v1/lingxing/optimizer/runs`、`/optimizer/runs/{run_id}`、`/optimizer/runs/{run_id}/findings`、`/auto/config`、`/auto/runs`、`/auto/runs/{run_id}`、`/help`、`/review/providers`、`/operate/op-types`；其中 runs 列表的 `sid`/`limit` 和 auto/audit `limit` 做 bounded normalization，run ID 只接受不含 slash、反斜杠或控制字符的有限路径组件，全部沿用领星管理员门禁。
- Amazon：`GET /v1/amazon/audit/list?limit` 和 `GET /v1/amazon/audit/{job_id}`；detail 保留 `job_id`、ASIN、站点、mode、status、created_at 等审计状态字段，`download`、`start`、`cancel`、`clear-failed` 保留 sidecar/write boundary，不会被动态 detail matcher 误接管。
- 既有领域：LingXing status/accounts/datasets/read、store inventory/profit、cockpit promotions/ads/hourly/status、insight kinds/options、market/playbook history、Home watch/snapshots/alerts、Amazon audit runners/sources/listing demo 和 ASIN detail/inspect 继续复用同一 registry；历史/Home 数组 HTTP body 仍是数组，metadata 通过 `x-ivyea-query-id`、`x-ivyea-runtime`、`x-ivyea-provenance` headers 传递。

成功 response 保留消费方字段，并增加 `surface=read`、deterministic `query_id` 和 `provenance`（runtime/source/fixture/sidecar path/owner/session scope）；`redactValue` 会过滤 bearer、authorization、cookie、localStorage、sessionStorage、password、secret、token 和 API key。fixture lookup 失败返回 `503 sidecar_required`/`data_gap`；timeout、rate limit、forbidden、incomplete payload、row limit 和 response byte limit 分别返回 `504`、`429`、`403`、`502` 和 `413`。请求和响应仍受 256 KiB body、5000 rows、512 KiB response、默认 30 秒 timeout、owner/session/capability 每分钟 60 次等限制，审计只记录脱敏摘要。

MCP business catalog 同步登记这些业务能力，但统一 `scopes=["read"]`、`access="read"`、`risk="R0"`、`source=node-fixture`、`trust=builtin_fixture` 和 `owner_session` isolation；动态 ID 通过 URL encoding 后再走相同 normalization。真实 reports/Insight generation/download、market/playbook research SSE、Amazon audit execution/download、LingXing probe/optimizer/automation/operate、ERP/库存/订单修改、Listing publish 和 SellerSprite API 均不执行。

`GET /v1/config/feishu` 与 `GET /v1/config/sif` 只读取本地 configured boolean，返回空 secret values 以及 `status_only=true`、`redacted=true`、`external_network=false`、`oauth=false`、`writes=false`、`probe=false`、`sidecar_required=true`；POST/action 永远 `501 sidecar_required`，不保存凭据、不 OAuth、不探测、不宣称已连接。默认 `IVYEA_AGENT_EXTERNAL_ENABLED=0`、`IVYEA_MCP_EXTERNAL_ENABLED=0`、`SELLERSPRITE_BROWSER_ENABLED=false` 和 `LISTING_PUBLISH_EXECUTION_ENABLED=false`；ERP listing evidence 只能是 `candidate_only_preview`。bootstrap/manifest 继续 `complete=false`，部署必须保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 兼容依赖和受保护的 `IVYEA_OPS_BACKEND_URL` sidecar 路径。

## 第 2 层 · 运行时设置（`data/hub_settings.json`）

在网页「系统配置」里修改，以 JSON 持久化。读取时若某个键为空，进程内的辅助逻辑
会回退到环境变量（再不行用内置默认值）。

UI 的结构（ADR-0043）：

- **连接卡**（首屏）：
  - **AI 模型** —— 主脑：厂商 + Key + 模型；卡内「IvyeaAgent 服务」「订阅登录」
  - **领星** —— AppID + AppSecret；卡内「高级设置」是数据开关、执行档位、预热、优化参数、复核模型、规则文档；
    「更多领星账号」是另外的领星账号（`lingxing_accounts`，JSON 数组，AppSecret 加密落盘；删掉的编号记在
    `lingxing_accounts_retired`，不复用；主账号显示名 `lingxing_primary_name`），见 ADR-0057
  - **亚马逊官方 API** —— 三样 LWA 凭据 + 站点；卡内「高级」是 Seller ID、SID 对应、广告档案
  - **市场数据** —— Sorftime / SIF / 卖家精灵的 Key（任填一家）；卡内「其他数据源」是
    **自定义数据源**：任意 MCP 数据源，端点 + 鉴权 + 工具名 + 字段映射，配好后与内置三家一样
    出现在各板块的数据源下拉里。配置存 `hub_settings.json` 的 `custom_data_sources`
    （JSON 数组，其中的凭据加密落盘），设计取舍见 ADR-0034。认证方式选「账号登录授权（OAuth）」的
    （Helium 10 预选项就是），令牌不在这里：存 `data/mcp_oauth.json`（权限 600，令牌加密，自动续期），见 ADR-0058。
  - **邮箱** —— 邮箱地址 + 授权码（`mail_address` / `mail_password`），收发服务器自动识别；
    卡内「高级」可手填 IMAP / SMTP 服务器和端口（`mail_imap_*` / `mail_smtp_*`，端口 0 = 自动）、
    收信间隔（`mail_poll_minutes`，默认 5 分钟）、新邮件自动起草（`mail_auto_draft`，默认关）。
    `mail_enabled` 默认关，点「连接」成功后才打开。只处理亚马逊发来的邮件，见 ADR-0044。
  - **飞书 / Lark** —— 自建应用（app_id + app_secret + chat_id）或群机器人 webhook
- **更多设置**：看图模型、生图模型、通知与 AI 预算、功能开关（能力市场 / 自动修复）、对外 MCP、外观、用户与权限、账号安全
- **运维**：系统状态（含外部 CLI 安装修复）、路径（外部 CLI、用量监控读的数据库、外部终端地址），全部可留空自动查找

连接卡的状态来自 `GET /api/connections`，存储键与以前完全相同，只是界面重排。
- **账号安全** —— 修改密码（把新哈希写入 hub_settings.json 的 `password_hash`，
  优先级高于 `IVYEA_OPS_PASSWORD_HASH` 环境变量）

### 推荐 AI 配置阶梯（开源用户从这里开始）

不需要 Claude / Codex 账号。按预算三档，全部在「系统配置」里填（AI 模型卡 + 更多设置 → 看图模型）：

| 档位 | 配置 | 能力 |
|---|---|---|
| 零 Key | 什么都不填 | 各板块用内置规则兜底；Listing 套图走内置精品叙事库策划 + 人工复核，流程完整可跑 |
| **最低配（推荐）** | 一个 [DeepSeek](https://platform.deepseek.com) key，填在 AI 模型卡 | AI 分析 / 文案 / 套图策划 / 各板块报告全部满血 |
| 视觉增强 | 再加一个[硅基流动](https://siliconflow.cn) key：在「**看图模型**」里选「硅基流动」，模型填 `Qwen/Qwen3-VL-30B-A3B-Instruct`（免费档即可用，无需充值） | Listing 成图质检 + 按质检意见自动重画闭环、图片视觉分析全部启用 |

说明：
- 所有文字类 AI 只走主脑，没有兜底和降级顺序（ADR-0050）。以前配过的兜底 / Apimart / OpenAI 视觉 Key
  升级时会自动搬到对应的槽，老值仍留在 `hub_settings.json` 里（回退版本还读得到），但不再生效；
- 硅基流动 / 阿里云百炼 / 智谱在 Provider 下拉里有预设，任何 OpenAI 兼容端点也可用「自定义」接入。

#### 视觉能力的三档降级

视觉不是"配了才有、没配就没有"。IvyeaAgent 内部按三档自动降级，
「系统配置 → 运维 → 系统状态 → 看图」会直接显示当前在哪一档：

| 档 | 触发条件 | Listing 能做什么 |
|---|---|---|
| **T1 主脑直读** | IvyeaAgent 主脑自带视觉（`gpt-4o` / `claude` / `gemini` / `*-VL` 等） | 全部 |
| **T2 视觉旁路** | 主脑不支持图片，但配了「看图模型」 | 全部 |
| **T3 本地量化** | 两者都没配 | 合规/比例/主体占比/配色/图上文字**照常分析**；版式逆向与审美判断跳过并明确告知 |

- **T3 不是"坏了"**：图片在本机被 CV + OCR 量化成读数（尺寸、白底合规、主体占比与
  偏移、主色板、OCR 文字及其版面分布、套图查重），再交给文本模型判断。图片不出网。
  主图促销文字、白底不合规、主体过小这类最常见的问题，T3 都能查出来。
- **T3 查不了的**：这是什么产品、竞品套图版式逆向、审美好坏。这些会在方案里
  标注「本项已跳过」并说明原因，不会给你一个编出来的假结果。
- 想从 T3 升到 T2：在「**看图模型**」区块配一个视觉模型即可（硅基流动免费档
  的 `Qwen/Qwen3-VL-30B-A3B-Instruct` 就够）。**这个配置会自动下推给 IvyeaAgent**，
  网页和命令行共用同一个视觉模型，不用配两遍。
- 若 IvyeaAgent 服务未连接，视觉链退到 **OpenAI → 看图模型** 两档直连；
  都没有时成图质检降级为人工复核（勾选「已核对」即可交付），不会卡死流程。
- 文本和视觉可以用不同平台，互不影响。

### IvyeaAgent 知识库

新知识库由 IvyeaAgent 管理，默认文件夹是 `~/.ivyea/knowledge`。右下角 IvyeaAgent 面板支持上传文档、预览导入草稿、确认入库、搜索知识卡和查看最近上传。安装脚本会创建目录并启动本地服务；如果服务暂时没起来，IvyeaOps 的状态检查会自动重试拉起。

### 语义检索（embedding）

知识库的语义检索归 IvyeaAgent 自己管，IvyeaOps 这边**不需要配置任何 embedding**。
以前这里有一组「知识库语义检索」的服务商/模型/Key 设置，它写的是 GBrain 的
`~/.gbrain/config.json`，对 IvyeaAgent 毫无作用——配了也不生效，纯误导，已移除。

要查看或调整 agent 的检索后端，用它自己的命令：

```bash
ivyea retrieval embeddings          # 看当前后端与是否真的生效
ivyea retrieval embeddings --probe  # 实际编码一次做验证
```

### 取值优先级

对任意运行时取值 `X`：

1. `hub_settings.json["X"]` 非空 → 用它
2. 否则用 `_ENV_MAP` 里列出的环境变量（`IVYEA_OPS_X` 或其别名）
3. 再否则用 `_DEFAULTS` 里的内置默认值

也就是说：在 `.env` 里设好合理默认值让全新安装就能跑，再到 UI 里细调。

## 跨进程：cpu_alert cron

`scripts/cpu_alert.py` 通过 `/etc/cron.d/` 在进程外运行。它 import
`app.core.hub_settings` 读取与在线服务相同的值，所以在 UI 里改阈值/通道后，
下一分钟即生效，无需重启任何东西。

`cpu_alert.py` 的兜底链：

1. hub_settings.json
2. `IVYEA_OPS_ALERT_*` 环境变量
3. `/root/.hermes/.env`（Hermes 同机安装时的便利——`FEISHU_APP_ID` 等）。
   若 Hermes 装在别处或想完全禁用此兜底，用 `HERMES_ENV=` 环境变量覆盖。

## 部署期模板

`deploy/install.conf`（已 gitignore）喂给 `scripts/render-deploy.sh`，后者把
`${VAR}` 占位替换进：

- `deploy/nginx/ivyea-ops.conf.template`
- `deploy/systemd/ivyea-ops.service.template`
- `deploy/cron.d/ivyea-ops-cpu-alert.template`

渲染产物落在 `deploy/dist/`。脚本会打印把它们安装到 `/etc/` 的 sudo 命令。

部署配置这一层刻意与 `.env`、hub_settings 分开——后两者由**应用**读取，
而 `install.conf` 由**安装器**读取。

## 速查：改 X 去哪改？

| 想改… | 在哪改 | 要重启吗？ |
|---|---|---|
| 管理员密码 | UI → 账号安全（或重新哈希 + `.env`） | 否 |
| 主脑 / 看图 / 生图 / Sorftime 等 key | UI → 连接卡 / 更多设置 | 否 |
| CPU 报警阈值 | UI → 高级/运维 | 否（下一次 cron） |
| 飞书报警通道 | UI → 飞书 / Lark 通知 | 否（下一次 cron） |
| 内嵌 iframe 地址 | UI → 高级/运维 | 仅刷新页面 |
| 外部工具路径 | UI → 智能体（外部集成路径） | 否 |
| 监听端口 | `server/.env` `IVYEA_OPS_PORT` + render-deploy.sh | 是（systemd + nginx reload） |
| 公网域名 | `deploy/install.conf` SERVER_NAME + render-deploy.sh | nginx reload |
| 会话密钥 | `server/.env` `IVYEA_OPS_SECRET` | 是（强制重新登录） |
