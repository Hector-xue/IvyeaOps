# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

只记**对使用者有影响**的改动。纯重构、内部整理不列 —— 那些看 git log。

---

## [Unreleased]

### 新增

- **Node Phase 41 提供 IvyeAgent console agent brief alias**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/console/agent`，供任务台模型位与 IvyeAgent Dock 读取 `agent`、`label`、`chip`、`display`、`per_turn_model` 和 `ready`。可选 `session_id` 按 FastAPI 的 200 Unicode code point 上限校验；Node 复用 FixtureProvider brief 并按 RuntimeStore authenticated owner/session 检查，响应带 redacted provenance、`tenant_scoped=false`、`sidecar_required=true` 和 live global-agent registry data gap。非法参数为 `422`，错误 method 为 `405 Allow: GET`，无本地 runtime 为 `503 sidecar_required`；配置 backend 时原请求只 fall through 一次，live registry/bridge/agent state 继续由 FastAPI sidecar 负责。focused/fresh-process tests 保持 offline/no-network、`network_calls=0`、`complete=false` / `not_complete=true` 与 SellerSprite/Listing/LingXing/ERP 安全边界，详见 ADR-0130。
- **Node Phase 40 提供 IvyeaAgent console session list alias**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/console/sessions`，供 session rail 和 console catalog 读取会话、workspace counts、搜索、source 过滤与分页。响应复用 RuntimeStore 的真实 console envelope，按 principal owner/admin 隔离，标题/preview 脱敏；`workspace<=120`、`source<=20`、`q<=120`、`offset=0..5000`、`limit=1..200` 与 FastAPI 对齐，越界返回结构化 `422`，错误 method 为 `405`，local runtime 缺失为 `503 sidecar_required`。Python `console_sessions.sqlite3`、native chat session scan、external bridge rows 和 live index 继续由 FastAPI sidecar 负责；由于 Python ownership 不含 tenant 列，本 alias 明确 `tenant_scoped=false` / `not_applicable`，不伪称 tenant isolation。配置 `IVYEA_OPS_BACKEND_URL` 时原始请求只 fall through 一次；fresh-process/isolated probe 保持 offline/no-network、`network_calls=0`、`complete=false` / `not_complete=true` 及 SellerSprite/Listing/LingXing/ERP 安全边界，详见 ADR-0129。
- **Node Phase 39 提供 IvyeaAgent console artifact file aliases**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/console/sessions/{session_id}/files`、`GET /api/ivyea-agent/console/files/{file_id}/text` 和 `GET /api/ivyea-agent/console/files/{file_id}/raw`，对应真实 console session/file preview/download consumer。实现复用已有 opaque `/v1/console` lifecycle，按 owner/tenant/session 隔离，返回 `session://` 脱敏路径，bounded text preview 会遮蔽 Bearer/password/token/secret/cookie/authorization/api-key，raw 保留 Range、attachment、受控 `download=0` inline、`nosniff` 和 CSP sandbox。只读 alias 仅接受 GET；unsupported parser 明确 `501 sidecar_required`，missing runtime `503`，配置 FastAPI backend 时原 method/path/query/body 原样 fall through；live console index、物理路径、上传/写入和 Office/PDF/audio/video parsing 仍由 sidecar 负责。此阶段保持 fixture/mock/offline/no-network、`complete=false` / `not_complete=true`、SellerSprite/Listing/LingXing/ERP 安全边界，详见 ADR-0128。
- **Node Phase 38 提供 IvyeaAgent console workspace 的本地只读 alias**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/console/workspaces`，复用已有兼容 fixture store，返回真实 `{ok, workspaces}` shape、默认工作区和按 owner/tenant 过滤的 workspace names，供预设编辑器离线读取。所有本地 `path` 都强制为空并标记 redacted；`x-ivyea-session` 不改变结果，Node 不读取或暴露 filesystem paths。workspace 创建、命名删除、live index、管理员视图和路径绑定继续由 FastAPI sidecar 负责，Node-only 对 POST/DELETE 明确返回 `501 sidecar_required`，配置 `IVYEA_OPS_BACKEND_URL` 时 method/path/query/body 原样 fall through；本地 runtime 缺失返回 `503`，不联网、不执行生产写操作，`complete=false` / `not_complete=true` 和 SellerSprite/Listing/LingXing/ERP 安全边界保持，详见 ADR-0127。
- **Node Phase 37 提供 IvyeaAgent ops-tools 的本地静态 metadata alias**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/ops-tools?module=...&query=...`，复用真实 console catalog 的 method/path/query shape，返回 25 条经过审计的只读或 candidate-preview fixture labels，支持确定性的 module/board 与大小写不敏感 query 过滤。响应明确标记 `source=node_ivyea_ops_tools_fixture`、`fixture_only=true`、`metadata_only=true`、`executable=false`、`execution_available=false` 和 `execution_delegation=fastapi_sidecar`；不实现 `POST .../ops-tools/call`、不执行工具、不联网、不暴露 parameters/secrets，也不伪装 SellerSprite、LingXing、Listing publish 或 ERP 写能力。动态 permission-aware catalog 与真实执行继续由 FastAPI sidecar 负责；配置 `IVYEA_OPS_BACKEND_URL` 时 path/query 原样 fall through，本地 runtime 缺失返回 `503 sidecar_required`，非 GET 返回 `405 Allow: GET`；`complete=false` / `not_complete=true` 和安全边界保持，详见 ADR-0126。
- **Node Phase 36 提供 IvyeaAgent model provider 的本地只读 aliases**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/model/providers` 与 `GET /api/ivyea-agent/model/providers/{provider_id}/models`，复用现有 Node model catalog 输出脱敏 provider/model metadata，供能力页和 ModelPicker 在离线模式读取。detail 响应保持前端需要的 `{ok, catalog}` shape；fixture refresh 只重放静态目录并标记 `refresh_executed=false`，非 fixture refresh、provider probe、live catalog、auth 和真实 provider transport 返回 `501 sidecar_required` 或继续由配置的 FastAPI proxy 处理。响应不返回 key/header 值、不发网络、不启动子进程；runtime 缺失返回 `503 sidecar_required`，health/bootstrap/manifest 仍为 `complete=false` / `not_complete=true`。IvyeOps 仍是独立 Node server runtime，只共享版本化 protocol/schema，不依赖 sunward-desktop 的 private `@sunward/*` 包或 Electron runtime；详见 ADR-0125。
- **Node Phase 35 提供 IvyeaAgent skills 的本地只读 aliases**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/skills` 和 `GET /api/ivyea-agent/skills/search?q=...&limit=...`，复用既有 `/v1/skills` builtin fixture/store，因此前端能力页、排程页和 console catalog 在无 FastAPI backend 时仍可读取稳定的技能列表与搜索结果。响应显式标记 `source=node_fixture`、`trust_boundary=builtin_fixture_only`、`trust=builtin_fixture`、`executable=false`、`installable=false`，selection 继续按 owner/session 隔离并可跨进程回放；没有远程技能安装、`SKILL.md` 执行、live catalog 或不受信任内容执行。配置 `IVYEA_OPS_BACKEND_URL` 时 path/query 继续由 FastAPI authoritative proxy 处理，本地 runtime 不可用返回 `503 sidecar_required`；mutation/installation 仍 delegated，`complete=false` / `not_complete=true`、SellerSprite/Listing/ERP fail-closed 边界与 FastAPI sidecar 依赖不变，详见 ADR-0124。
- **Node Phase 34 提供 IvyeaAgent status/version 的本地元数据兼容边界**：Node-only 部署新增登录保护的 `GET /api/ivyea-agent/status` 与 `GET /api/ivyea-agent/version`。status 只返回脱敏 `base_url`、`token_configured` 布尔值、`available=false`、`health=null` 和 `error=sidecar_required`；version 不猜测 Node 包版本，版本字段留空并标记 `latest_known=false`、`update_available=false`。两条路径不执行网络、CLI、子进程、真实 IvyeaAgent 或 sidecar probe，响应显式带 `runtime=node-native`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false`、`child_process=false` 和 redacted provenance；配置 `IVYEA_OPS_BACKEND_URL` 时保持 FastAPI authoritative proxy。`POST /api/ivyea-agent/upgrade` 与 `GET /api/ivyea-agent/upgrade/progress` 明确返回 `501 sidecar_required` 且不执行升级，auth/service-control/其它 IvyeaAgent aliases 仍 delegated；`complete=false`、SellerSprite/Listing/ERP fail-closed 边界与 FastAPI sidecar 依赖保持不变，详见 ADR-0123。
- **Node Phase 33 提供 settings diagnostics compatibility boundary**：Node-only 部署新增登录保护的 `GET /api/settings/health` 与 `GET /api/settings/ai-log`。health 只返回本地 settings/path metadata 和注入 FixtureProvider 的非联网 health，不执行 HTTP、PATH/CLI、IvyeaAgent、视觉或子进程探测；AI log 返回显式标记 `node_empty_compatibility_log` 的空 `calls` 并说明 Python in-memory data gap。响应携带 `runtime=node-native`、`source=node_settings_diagnostics`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false` 和 redaction/provenance；配置 `IVYEA_OPS_BACKEND_URL` 时继续由 FastAPI authoritative proxy 处理，`complete=false`、SellerSprite/Listing/ERP fail-closed 安全边界与 FastAPI sidecar 依赖保持不变，详见 ADR-0122。
- **Node Phase 32 补齐 IvyeAgent search configuration compatibility boundary**：Node-only 部署新增 `GET/POST /api/settings/search` 和 `GET/POST /v1/config/search` 的真实契约 facade。默认状态是 `builtin`/`内置（离线）`，支持明确标注的 local-only `clear`；provider choices（博查、Tavily、Brave、Serper、SearXNG）与输入校验保持一致，但 `api_key`、`base_url` 和 provider 的真实配置、probe、网络传输及 sidecar reset 不在 Node 中执行，返回 `sidecar_required` 且不回显或落盘凭据。配置了 `IVYEA_OPS_BACKEND_URL` 时 `/api/settings/search` 保持 FastAPI sidecar authoritative；health/bootstrap/manifest 增加 capability 和 boundary metadata，`complete=false`、SellerSprite/Listing/ERP 安全约束不变，详见 ADR-0121。
- **Node Phase 31 提供 Node-local console compatibility**：`GET /v1/console/agent` 返回 fixture provider brief，`GET/POST /v1/console/sessions`、`POST /v1/console/sessions/import`、`PATCH/DELETE /v1/console/sessions/:id` 对齐 console metadata、导入、owner/workspace/source/search/pagination、编辑和删除；`/v1/console/approvals/pending` 严格只返回当前 principal 的未解决 permission interrupt，session approvals 保留完整历史；`/v1/console/presets` 复用 RuntimeStore schema 3 的 `runtime_console_presets` 做 owner-scoped upsert/list/delete。所有响应标明 `runtime=node-native`、`source=node_fixture`、`provenance=runtime_store`、`fixture_only`、`external_transport=false`，并经过 redaction、owner/session isolation 和 bounds；重复 import 幂等，删除活跃 session 的取消 continuation 不再把成功请求变成 500。Node 不读取或复制 Python `console_sessions.sqlite3`，不声称真实 IvyeaAgent console index；真实 index、agent auth/transport、filesystem workspace binding 和其它未迁移路径继续 `sidecar_required`，`complete=false` 保持，详见 ADR-0120。
- **Node Phase 30 提供本地 service diagnostics facade**：`GET /v1/system/service/logs` 现在从既有 `ivyea_mcp.sqlite3` 的审计流水读取当前 principal 的脱敏诊断，支持 `lines=1..500`、同一 principal 的可选 `session_id` 过滤、结构化 `logs.entries` 和兼容的 `logs.lines`/`logs.limit`，并在跨进程重启后保持可回放。响应明确标记 `source=node_compat_audit`、`sidecar_logs_available=false`、`sidecar_probe=false`、`plan_only=true` 和 `fail_closed=true`；它不返回 principal、不探测 FastAPI、不执行 shell/进程或网络操作。`/v1/system/service/status` 的 `sidecar_health` 仍为 `not_probed`，start/stop/restart/autostart 继续返回 `501 sidecar_required`，事项 138 的 `complete=false`、SellerSprite/Listing/ERP 安全边界和 FastAPI sidecar 依赖保持不变，详见 ADR-0119。
- **Node Phase 29 补齐媒体、导出、后台生命周期与桌面兼容元数据**：health/bootstrap/manifest 共享登记 `/v1/jobs`、`/v1/media/*`、`/v1/exports*`、`/v1/desktop/*` 和 `/v1/windows/*`，并暴露 `background_jobs.sqlite3` 的 lease recovery、cancel/resume、SSE replay、owner/session scope，以及 `media_exports.sqlite3` 的 opaque file/artifact scope。实现复用既有 `BackgroundJobService`、`MediaExportService` 和 desktop plan facade；fixture/offline 原生路径只支持 scoped `file_id` inspect 与 `csv`/`json`/`md`/`markdown`/`html` export，支持 durable progress、artifact download、redaction、幂等和跨进程 replay。XLSX/PDF/PPTX/PSD/deliverable/brief、Office/PDF/PSD/audio/video、ffmpeg、桌面执行、shell/child process 和真实 provider/MCP/业务 transport 继续明确 delegated/`503 sidecar_required`，desktop/Windows 固定 `plan_only=true`、`executed=false`；`complete=false`、SellerSprite/Listing publish/ERP candidate-only 安全边界保持，详见 ADR-0118。
- **Node Phase 28 补齐 fixture-only IvyeaAgent v1 runtime lifecycle compatibility**：health/bootstrap/manifest 现在共享 native、fixture-only、sidecar-required 路由和 `complete=false` 的 `runtime_compatibility` metadata；复用既有 `RuntimeStore`、`LiveStreamRegistry` 和 `RuntimeService` 持久化 session/message/checkpoint/task/interrupt/event，支持 SSE cursor replay/resume、跨进程 request recovery、cancel、permission/question approval resume、messages-only rewind/branch，以及带幂等、bounded retry、审计和 redaction 的 MCP tool-loop。provider `token`/`text`、`vision_tier`、`tool_use`、`tool_result` 和安全分类的 `error` chunks 统一进入 durable event rail。默认 provider/MCP/业务工具仍为 fixture-only/offline/no-network；真实 IvyeaAgent、OAuth、service-control、外部 transport、生产写操作、SellerSprite 和 Listing publish 不会被伪装成 Node native，详见 ADR-0117。
- **Node Phase 27 扩展 fixture-only 业务只读契约**：复用现有 `BusinessReadonlyAdapter` / `FixtureReadonlyTransport`，补齐领星 optimizer runs/detail/findings、automation config/runs/detail、help、review providers、operate op-types，以及 Amazon audit list/detail；保留动态 ID、分页参数、owner/session scope、Origin/管理员门禁、速率/超时/响应大小限制、redaction、audit、query ID、provenance 和 `data_gap`/`sidecar_required` 错误分类。MCP 只注册 `read`/R0 fixture tools；缺少 fixture 或真实 transport 时不伪造结果。`/v1/config/feishu`、`/v1/config/sif` 只提供脱敏 `status_only` 状态，OAuth、probe、写入和外部网络保持关闭；Amazon/领星/ERP 写操作、库存/订单修改、Listing publish、SellerSprite API 继续 fail-closed，`complete=false` 和 FastAPI sidecar 边界不变，详见 ADR-0116。
- **Node Phase 26 提供 console/agent opaque-file 生命周期兼容 facade**：复用 `ivyea_compat.sqlite3` 与 `ivyea-compat-files/`，新增 owner/tenant/session-scoped 的 `/v1/console/*`、`/v1/agent/*`、`/v1/chat/sessions/:session_id/files` aliases，以及 `/v1/files/import`、metadata、bounded text/raw/range、delete 和 fixture-only workspace label routes。上传/import 只接受受控 data-root bytes、同 scope opaque file clone、`readme.txt`/`sample.md`/`sample.csv` fixture 或 bounded JSON content/base64；递归拒绝 path/file URL/command/shell/cwd/root 等任意本地寻址字段，保留 Origin/CSRF、MIME/schema、10 MiB file、16 MiB request、30/minute、owner 64 MiB/100 files、total 512 MiB、atomic 0600、symlink/traversal、idempotency、redacted audit 和 7-day TTL。console text 只原生读取受限 text/image，最多 512 KiB 并脱敏；raw 默认 attachment，受控媒体在 `download=0` 时使用 CSP sandbox/nosniff/Range，HTML 永不 inline；Office/PDF/PSD/audio/video 解析和 physical workspace 继续 `501 sidecar_required`，不伪造内容。既有 backup/restore 递归收集 compat DB/root，durable jobs/result archive 继续复用，bootstrap/manifest 保持 `complete=false`，详见 ADR-0115。
- **Node Phase 25 提供受控的 opaque-file 处理生命周期**：调用方先上传取得 owner/tenant/session scoped `file_id`，Node 只接受该 ID 和 `inspect` 操作，拒绝任意 path、URL、shell、command、raw content/base64；文本最多读取 512 KiB，敏感 preview 最多 64 KiB 并遮蔽 Bearer/password/token/secret/cookie/authorization/api-key/private-key，图片只返回 header/尺寸 metadata 且 `raw_available=false`。处理任务复用 durable `background_jobs.sqlite3`，支持 progress、SSE replay、cancel、timeout、retry、recovery、audit 和幂等；显式 `resultFixtures` 时结果接入 `result_archive.sqlite3`，否则 native processing 仍可用但不声称有 archive。Office/PDF/PSD/audio/video 明确返回 `delegated`、`sidecar_required` 和 `fastapi_sidecar`，不伪造解析成功；`complete=false`、SellerSprite/Listing/业务写操作和 FastAPI sidecar 边界保持，详见 ADR-0114。
- **Node Phase 24 提供受控的 fixture-only 结果归档与读取 facade**：显式注入 `resultFixtures` 后，Node 使用 `result_archive.sqlite3` 保存脱敏结果元数据和值，并复用 `background_jobs.sqlite3` 提供 `/v1/results`、`/v1/result-index`、详情/status、dotted-path 读取、列表/文本分页、查询、`events?from=N` replay、cancel/resume、超时/失败/重试和审计。结果 ID 固定为 24 位小写十六进制，按 owner/tenant/session 隔离，TTL 3 天、值最多 20 MiB，响应明确标注 `provenance.fixture=true`、`external_transport=false`、`source=node_phase24_fixture` 和 `data_gap.code=fixture_only`；敏感字段在落盘、事件、下载和错误中脱敏。受控本地结果可以导出 CSV、JSON、Markdown 或 HTML；XLSX/PDF/PPTX 等格式只有显式 FastAPI artifact 才 delegated，不合成伪文件。未注入 fixture 时 direct `/v1` 结果路由返回 `503 sidecar_required`，真实报告/provider/data-source transport、业务写操作、SellerSprite、CLI/PTY/media/desktop 和未迁移 IvyeaAgent paths 继续由 sidecar/unsupported 边界负责，bootstrap/manifest 的 `complete=false` 保持；详见 ADR-0113。
- **Node Phase 23 提供显式 fixture-only 的 market/playbook/Home 兼容切片**：在 `createServer`/`RuntimeService` 构造时注入 `marketFixtures`、`playbookFixtures`、`homeFixtures` 后，Node 对齐 market/playbook history、research/generate、pulse、durable jobs/events/cancel/resume/download，以及 Home 的 pulse、category、category-result、market-series、keyword-pulse structured reads。market/playbook 直接 POST SSE 保持原 Python data-only JSON frames 与 `phase/progress/attempt/source/crosscheck/token/warn/error/done` union，job 复用 `background_jobs.sqlite3` 并保留 progress/replay、cancel/timeout、错误分类、审计、幂等和 owner/tenant/session isolation；结果明确带 `provenance.fixture=true`、`source=node_phase23_fixture`、`external_transport=false` 和 `data_gap.code=fixture_only`。无 fixture 时继续 FastAPI sidecar/`503 sidecar_required`；通用 report export/status/result-index、真实 provider/data-source transport、Feishu/SIF、Amazon/LingXing/ERP、业务写入、SellerSprite 和未迁移 IvyeaAgent/CLI/PTY/media/desktop 路径不被伪装为 Node native，XLSX/PDF/PPTX 不合成，`complete=false` 保持，详见 ADR-0112。
- **Node Phase 22 提供显式 fixture-only 的 Insight job facade**：在 server/runtime 构造时注入 `insightFixtures` 后，Node 对齐 `/api/insight` 与 `/v1/insight` 的 kinds/options/estimate、裸 job meta、裸历史数组、详情、取消、删除、恢复、进度 SSE replay 和 HTML/Markdown/JSON 下载契约。job 复用 durable background job store，保留幂等、owner/tenant/session 隔离、审计、进度、取消/恢复和 `from=seq` 断线恢复；结果明确标记 `fixture_only`、`provenance.fixture=true`、`external_transport=false` 和 `data_gap`。XLSX 只有 fixture 明确提供 bytes 才发送，没有 bytes 返回 `503 sidecar_required`；未注入 fixture 时继续由 FastAPI sidecar 接管或返回 503，真实报告/provider 生成、research SSE、Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作和 `complete=false` 边界不变，详见 ADR-0111。
- **Node Phase 21 提供显式 fixture-only 的业务只读 API aliases 与 catalog tools**：在明确注入 `businessFixtures`/`businessTransport` 时，Node 接管一批与前端契约一致的 `/api` aliases（LingXing audit/dashboard、insight kinds/options、market/playbook history、home watch/snapshots/alerts、Amazon audit catalog/listing demo，以及既有 store/cockpit/ASIN read paths），复用 `/v1` registry 的 schema、权限、owner/session 隔离、限流/超时/大小限制、脱敏、审计、query/provenance 和 data-gap 语义。历史与 home 的数组 HTTP body 保持原始数组，通过 `x-ivyea-query-id`、`x-ivyea-runtime`、`x-ivyea-provenance` headers 传递 metadata；MCP tool result 显式包装 `items/count/response_kind`。没有显式 fixture 时继续让 `/api` 走 FastAPI sidecar 或返回 `503 sidecar_required`，不把 sidecar、research/generate SSE、报告生成/下载、真实 Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作、Listing publish 或 SellerSprite API 伪装成 Node native；`complete=false` 保持，详见 ADR-0110。
- **Node Phase 20 提供可恢复的 settings side-effects 与数据源诊断边界**：settings effect ledger 升级到 schema version 2，保留 owner/version/idempotency/O_EXCL 并发锁、脱敏 settings context、审计事件和 rollback；Hermes、IvyeaAgent、SIF、Feishu、Amazon、LingXing 与 custom-source relay 都有明确 action/capability，默认是 `fastapi_sidecar`，只有显式注入的 fixture adapter 才能在 Node 内 apply/rollback。混合计划会如实返回 `partial` 或 `partial_failed`，不把 sidecar delegation 或失败伪装成成功；旧 v1 ledger 会安全迁移，未来 schema fail closed。`/api/data-sources/autoconfig` 与 `/remap` 默认无网络：无 backend 返回 `503 sidecar_required`，有 backend 继续代理 FastAPI，只有 `dataSourceAdapters` fixture 才在本地运行并重新校验/脱敏结果；`GET /api/settings/effects/capabilities`、health 和 manifest 报告这些边界。Amazon/LingXing/ERP 仍是只读 fixture/provenance/data-gap，SellerSprite browser/storage/token/API proxy 和 Listing publish 继续关闭，ERP listing evidence 仍为 `candidate_only_preview`；`complete=false` 保持，本阶段不宣称完整 IvyeaAgent 或全量 Node 迁移，详见 ADR-0109。
- **支持 SKG AI 的 Node 部署入口**：根目录 Dockerfile 现在提供监听平台 `PORT` 的 Node server、`/api/health` readiness 和静态前端托管；配置 `IVYEA_OPS_BACKEND_URL` 后可以把现有 REST、SSE、WebSocket API 转给 FastAPI sidecar。完整 Python 运行方式继续由 `Dockerfile.fastapi`、Compose 和原启动脚本提供，部署边界与限制见 `docs/deploy/skg-ai.md`。
- **Node 阶段一接管基础认证**：Node 现在本地提供 `/api/auth/login`、`/register`、`/logout`、`/me`、`/verify`，复用现有 users SQLite、bcrypt 和 Python itsdangerous 会话格式；管理员管理、setup 和其他业务路径仍明确依赖 FastAPI sidecar。
- **Node 阶段二提供 settings 与数据源只读切片**：Node 本地处理 `GET /api/settings`、`GET /api/connections/sources`、`GET /api/data-sources` 和 `GET /api/data-sources/configured`，返回与前端兼容的 settings/catalog shape，并对 `password_hash` 和自定义源凭据做安全脱敏。
- **Node 第三阶段接管 settings 核心写入与密钥兼容**：管理员可在 Node 本地调用 `PATCH /api/settings`；实现与 Python 兼容的 `enc:v1:` AES-256-GCM、`data/.master.key` `0600` 权限、旧明文下次保存自动升级、retired 槽保留、原子临时文件替换和一次性 `models_migrated` 配置迁移。settings/data-source 管理入口保持 401/403 权限区别，`GET /api/connections/sources` 仍只要求登录。Hermes、IvyeaAgent、SIF、飞书同步副作用、settings 探针/动作和其它业务入口继续由 FastAPI 提供。
- **Node 第四阶段接管自定义数据源动作**：管理员可以在 Node 本地保存/更新/删除自定义 MCP 数据源，空凭据更新会留存原值，嵌套 auth/header 凭据使用共享 `.master.key` 加密且响应脱敏；`probe` 支持 JSON/SSE/session/auth 兼容，`test` 返回 provider-neutral 预览并把供应商失败封装成业务失败；OAuth status/start/callback/logout 使用独立加密的 `mcp_oauth.json`、PKCE、单次用户绑定 state 和同源安全回调。
- **Node 阶段 4b 同步受管 IvyeaAgent relay 配置**：有 `IVYEA_OPS_SHARED_MCP_URL` 或可解析的 FastAPI `IVYEA_OPS_BACKEND_URL` 时，保存/删除自定义源和 settings PATCH 会 best-effort 更新 `mcp.json` 的 `managedBy=ivyea-ops`、trusted/read-only relay，并使用 `read` scope 的 `ivmcp_` token、SHA-256 hash、`enc:v1:` 加密和 0600 文件权限；用户自有同名 entry 不覆盖，URL/Authorization/token 不回显。Node 不实现 `/api/mcp`，无 sidecar 不创建假 relay，删除最后一个源只撤销自己的受管 entry/token；`autoconfig`、`remap`、Hermes/IvyeaAgent model、SIF、Feishu 等其它 side effects 仍明确由 FastAPI 提供。
- **Node 阶段五提供可验收的 provider-backed IvyeaAgent compatibility slice**：Node 新增 provider-neutral Chat Completions provider（DeepSeek、OpenAI 和显式 OpenAI-compatible endpoint）以及默认不出网的 `fixture`/`mock` provider；真实外部模型请求只有在 `IVYEA_AGENT_EXTERNAL_ENABLED=1|true|yes|on` 或 settings 显式开启后才允许，API key 不进入 health、响应、SSE、错误正文或日志。`/v1/health`、`/v1/chat`、`/v1/chat/stream` 现在覆盖 Python ChatBody 的主要字段、附件、续聊、统一 SSE lifecycle、session/checkpoint/task/cancel/inject/resume 和 `persist=false` 临时轮次；runtime 状态独立保存在 `ivyea_runtime.sqlite3`，不双写 Python agent session。MCP 仅接受显式注册的 in-process fixture/handler，permission/question 以 pending/resolved/expired 状态和 owner 校验恢复；provider tool call 即使批准也 fail-closed 为 `tool_execution_not_migrated`，不会假装完成外部操作。`/api/ivyea-agent/*`、知识库、视觉、Amazon/领星、Listing/SellerSprite、报告、CLI/PTY、真实生产 MCP 和其它业务继续由 FastAPI sidecar 提供，当前不宣称完整 IvyeaAgent 替换，详见 ADR-0094 与 ADR-0095。
- **Node Phase 6 提供 durable Agent runtime slice**：`ivyea_runtime.sqlite3` 升级到 schema version 2，使用 WAL、busy timeout 和 `BEGIN IMMEDIATE` 事务保存 session、原始消息、checkpoint、task、interrupt 和 durable event log；启动时执行 SQLite integrity check，未知 schema 或损坏 JSON fail closed。task 使用 process lease/heartbeat 和 recovery child lineage，支持跨进程 session list/read/live replay、cancel、显式 resume、重复恢复拒绝、过期 checkpoint 拒绝，以及 provider failure、用户取消、SSE 断开和未迁移 tool call 的明确终态；rewind/branch 是保留原 session 的 messages-only 非破坏性 branch，并明确不恢复文件或外部写入。fixture/mock 默认不出网，`node/runtime-process-probe.mjs` 覆盖异常退出、跨进程恢复和并发序列化；知识库、视觉 T1/T2/T3、Amazon/领星业务工具、真实业务 MCP、PTY/CLI、media/exports 和其它未迁移 API 仍由 FastAPI sidecar 提供。详见 ADR-0096。
- **Node Phase 7 提供本地 knowledge/retrieval/memory compatibility slice**：新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_knowledge.sqlite3`，保存知识条目、来源/审核/发布字段、版本和 migration marker，以及按用户和 session 隔离的 memory/history/core；数据库使用 WAL、`busy_timeout=10000`、`BEGIN IMMEDIATE`、`0600` 权限、正文/数量限制、安全相对路径和 integrity/JSON/future-schema fail-closed。`/v1/retrieval/status`、`/v1/retrieval/search`、最小 knowledge 文件/卡片/版本与 memory 读取/写入使用可解释的 deterministic lexical baseline，结果带 source/provenance/score/capability；chat 只在 `inject_retrieval=true` 时注入脱敏上下文。semantic/vector、完整解析器、上传/导入、治理/审核/发布、retrieval sync、reflection/prune/episodes 等返回明确的 `501 sidecar_required`，继续由 FastAPI 提供；隔离 probe 覆盖跨进程并发、owner/session 越权、损坏数据和 schema 拒绝，详见 ADR-0097。
- **Node Phase 8 提供受控 MCP catalog 与安全 tool-loop**：新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3`，保存版本化 tool metadata、幂等 call 状态和脱敏 audit；`GET/POST /v1/mcp/tools` facade 只展示/执行显式注册的 Node fixture/native tools，严格校验 schema version、JSON Schema 子集、scope、Origin/auth、read/write 权限、payload/result 大小、timeout、AbortSignal 和 approval。`/v1/chat` 与 `/v1/chat/stream` 的 tool call 会先经过 permission/question interrupt，成功结果以脱敏 tool messages 继续最多八轮，失败、拒绝、未注册、sidecar、schema mismatch、超时或取消不产生伪造 `final`；`tool_use`、`tool_result`、`error`、`audit` 和 checkpoint 保留在 durable runtime/SSE 轨道，重复 key 回放结果、失败最多显式重试一次。真实 `/api/mcp`、IvyeaAgent ops-tools、Amazon/领星/Feishu/SIF、stdio 和生产业务写操作仍明确由 FastAPI sidecar 提供，Node 不读取 MCP 配置执行外部工具，详见 ADR-0098。
- **Node Phase 9 提供 SellerSprite 可见导入只读切片**：显式开启 `SELLERSPRITE_BROWSER_ENABLED` 后，用户可以通过 5 分钟一次性 pairing 主动提交 SellerSprite 可见标题/URL/文本/表格，或上传用户选择的 CSV/JSON/XLSX；Node 保留 Origin、schema、2 MiB ingest、20 MiB 文件、1000 行、200000 字符、每用户每 60 秒 10 次、审计/provenance 和 owner/session 隔离，历史不保存原始全文。默认仍关闭，拒绝 Cookie、localStorage、sessionStorage、token、插件、后台浏览器和 SellerSprite API；关闭时明确返回 `BRIDGE_DISABLED`/403。
- **Node Phase 9 提供 Listing read/query/evidence/preview 只读切片**：fixture-backed product search、getProductType、ERP evidence 仅在 opaque attributes/Schema/完整目标身份核验通过时生成 `query_id`，失败保留 `data_gap`、`error`、`provenance` 和空 query ID；标题、五点、描述和 ERP 证据只生成 `candidate_only` 预览，不写 Amazon attributes 或 publish body。`LISTING_PUBLISH_EXECUTION_ENABLED` 继续 fail-closed，真实 SellerSprite API、Amazon/领星写操作、`product/publish` 和复杂业务仍由 FastAPI sidecar 提供，详见 ADR-0099。
- **Node Phase 11 提供 Amazon / LingXing / ERP 相关领域的 fixture-only 只读 facade**：在真实 routers/services、前端 clients 和 capability registry 复核后，Node 增加 `/v1/lingxing/status`、`accounts`、`datasets`、`read/{dataset}`、`/v1/store/inventory`、`profit`、`/v1/cockpit/promotions`、`ads`、`ads/hourly`、`status`、`/v1/asin/{asin}`、`/v1/amazon/asin/inspect` 以及 `/v1/business/capabilities`。默认 transport 不出网，缺少 fixture 明确返回 `503 sidecar_required`；成功响应保留源字段并增加 `capability`、`surface=read`、opaque `query_id` 和 provenance，stale/errors 暴露为 `data_gap`，超时、限流、权限、不完整 payload 和大小超限分别给出明确失败。真实 Amazon/LingXing/ERP transport、广告调价、库存/订单更新、自动化、Listing publish 和其它写操作仍由 FastAPI sidecar 提供，详见 ADR-0100。
- **Node Phase 12 提供 settings side-effect 与备份恢复兼容 facade**：`PATCH /api/settings` 保持 `{settings, secret_keys}` 兼容形状，同时返回版本、幂等 replay 和明确的 `side_effects` 结果；Hermes、IvyeaAgent、SIF、Feishu 与 managed relay 同步统一登记为五个已知 action，默认只持久化 `sidecar_required`，仅显式注入的 fixture adapter 可 apply/rollback，未知 action fail-closed。新增受保护的 plan/apply/status/rollback routes，并以独立 SQLite ledger、版本检查、幂等冲突检测、脱敏事件和并发锁约束保存边界；新增 Node-native admin backup/restore facade，使用 `IVYEA_OPS_DATA_DIR` 的外部 sibling backup 目录、manifest/SHA-256/schema/权限检查、WAL-safe SQLite snapshot、敏感 settings 保护、可选 sealed `.master.key`、staging atomic swap、恢复前快照和健康检查回滚。真实 Hermes/IvyeAgent/SIF/Feishu/relay side effects、未迁移业务与外部 provider 仍由 FastAPI sidecar 提供，SellerSprite 默认关闭且 Listing publish 继续 fail-closed，详见 ADR-0101。
- **Node Phase 13 提供可验证的模型 transport 与配置切片**：Node 新增 `/v1/model/providers`、`/v1/model/providers/{provider_id}/models`、`/v1/model/status`、`/v1/model/health` 和管理员专用 `/v1/model/configure`，支持 DeepSeek、OpenAI 和 OpenAI-compatible Chat Completions 的 JSON/SSE transport。配置可指定 base URL、model、API key 或严格的 `env:NAME` secret reference，以及经过校验的非认证自定义 headers；health/status、响应、事件、错误和 audit 不返回 key、Authorization、secret 或上游原始 body。真实外部 provider 默认关闭，只有显式 opt-in 才允许出网，fixture/mock 始终离线；timeout、AbortSignal cancellation、有限 retry/backoff、429/5xx/network/auth/404/protocol 分类和 usage/finish_reason/tool 事件都保持明确语义。配置沿用 Phase 12 settings effect ledger，非 Node-native provider 返回 `sidecar_required`，`/api/ivyea-agent/*`、完整 IvyeaAgent catalog/auth/side effects 和其余业务仍由 FastAPI sidecar 提供；本阶段不宣称完整 IvyeaAgent 或全量 Node 迁移，详见 ADR-0102。
- **Node Phase 14 接管本地 knowledge parser、治理、混合检索和高级 memory 可验证切片**：新增 `node/knowledge-native.mjs`，在既有 `ivyea_knowledge.sqlite3` 上持久化文档 metadata、版本、chunks、确定性 32 维 SHA-256 fixture vectors、upload、index、治理和审计状态。Node 原生解析 text/Markdown/JSON/JSONL/CSV/TSV/HTML/代码以及 DOCX/XLSX/PPTX；PDF、DOC/XLS/PPT、ODF、RTF 和未知格式明确返回 `unsupported` + `fastapi_sidecar` delegation，不静默丢内容。`/v1/knowledge/*`、`/v1/retrieval/*` 和 `/v1/memory/*` 的本地接管覆盖 multipart/JSON upload、目录导入、reindex、filters/top-k、`0.65 lexical + 0.35 cosine` hybrid ranking、score/provenance、review/rollback/delete、conflict/expiry/episodes/prune，并保持 owner/tenant/session 权限、Origin guard、脱敏、0600 原件和幂等语义；chat retrieval context 复用同一隔离与 redaction 路径。真实 embedding/provider、完整 IvyeaAgent governance/watchlist/evidence、视觉、Amazon/领星/ERP/MCP/Feishu/SIF、SellerSprite 和生产写操作仍明确由 FastAPI sidecar 提供；本阶段不是完整 IvyeaAgent 或全量 Node 迁移，详见 ADR-0103。
- **Node Phase 19 提供受控 media/file processing、native exports 和 desktop compatibility facade**：新增独立 `media_exports.sqlite3` 与 `media-export-files/`，使用 UUID opaque file/artifact IDs、owner/tenant/session 隔离、realpath/root/symlink confinement、原子 `0600` 落盘、MIME/扩展名/文本行列/ZIP central-directory 安全检查、上传速率与磁盘配额、TTL cleanup、Range 下载和脱敏审计。Node 原生支持受限文本/JSON/CSV metadata、图片头 metadata，以及 CSV/JSON/Markdown/HTML 导出（列定义、分页、UTF-8/BOM、敏感字段脱敏、大小限制）；长导出复用 durable `export.native` job/progress/cancel/artifact 流程。XLSX/PDF/PPTX/PSD/deliverable/brief、复杂 Office 解析、ffmpeg 音视频、缩略图和 Chrome rendering 明确返回 FastAPI `sidecar_required`/unsupported，不伪造空文件或完整报告；`/v1/desktop/*` 与 `/v1/windows/*` 只提供 `capabilities/status/plan`，固定 `plan_only=true`、`executed=false`、`fail_closed=true`、`child_process=false`，不启动桌面、Shell、PowerShell、浏览器或 updater。业务 inventory 继续标明 Amazon/LingXing/ERP fixture-only read、Feishu/SIF delegation、SellerSprite disabled 和 Listing publish candidate-only；`complete=false`，详见 ADR-0108。
- **Node Phase 18 提供可验证的 terminal/process/streaming native slice**：新增独立 `IVYEA_OPS_DATA_DIR/terminal_runtime.sqlite3` durable store，以及 `/v1/terminal/sessions`、`/v1/processes`、`/v1/cli/parse` 和 terminal WebSocket upgrade。Node 在 fixture-only allowlist（`fixture.echo`、`fixture.progress`、`fixture.sleep`、`fixture.fail`）内支持 session create/attach-style replay、input/resize、approval、start/status/stop/kill/restart、timeout/cancel、output truncation、idle cleanup、orphan recovery、durable history/audit、owner/tenant isolation、SSE heartbeat/replay/backpressure 和 RFC6455 WebSocket output/ping/close framing；不启动任意 shell、PTY 或 child process，cwd/env/资源限制和 secret redaction 默认 fail closed。真实 `/api/terminal/*`、`/api/agent-cli/*`、IvyeaAgent/Hermes CLI/PTY 继续由 FastAPI sidecar 提供，真实 CLI route 返回明确 `503 sidecar_required`/`delegation=fastapi_sidecar`；`complete=false`，本阶段不是完整 IvyeaAgent 或全量 Node 迁移，详见 ADR-0107。
- **Node Phase 17 提供 durable background jobs、automation triggers 和 progress streaming 切片**：新增独立的 `IVYEA_OPS_DATA_DIR/background_jobs.sqlite3`（WAL/事务、schema guard）以及 `/v1/jobs`、`/v1/jobs/{id}/events`、cancel/resume、`/v1/automations` 和 trigger/enable/disable/pause/resume routes。job definition/run/attempt/event/audit 持久化 owner/tenant/session、幂等键、租约、进度、结果/错误、重试/backoff、timeout/cancel、retention/cleanup；Node worker/scheduler 支持 manual、interval、cron/scheduled、record/event/webhook trigger metadata、misfire、concurrency policy、startup stale-run recovery 和兼容 `event/data/seq/terminal` SSE replay。默认只执行本地 `fixture.echo`、`fixture.progress`、`fixture.fail`、`fixture.sleep`、`fixture.redact` 或显式注入的 fixture adapter；Amazon、LingXing、ERP、SellerSprite、Feishu、SIF、MCP、reports/insight 和 Listing publish 以 `delegated`/`sidecar_required`/data-gap 终态处理，不伪造外部成功。`IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` 只是受控外部 adapter 的必要 opt-in，外部 transport/write 仍要求显式 adapter、审批和 fail-closed policy；SellerSprite 默认关闭、不得读取浏览器凭据或代理 API，`LISTING_PUBLISH_EXECUTION_ENABLED=false` 且 ERP evidence 只能 candidate-only preview。旧 `/api/automation`、`/api/schedules`、`/api/insight` 继续由 FastAPI sidecar 提供，无 backend 时明确返回 delegation/503；本阶段不是完整 IvyeaAgent 或全量 Node 迁移，详见 ADR-0106。
- **Node Phase 16 提供 native MCP transport 与只读业务 tool registry**：Node runtime 现在提供协议版本 `2025-06-18` 的 JSON-RPC initialize/ping/tools list/call，以及注入式 stdio、Streamable HTTP fixture 和分块 SSE/line-delimited JSON 解析；默认 fixture-only，只有显式 `IVYEA_MCP_EXTERNAL_ENABLED=1|true|yes|on` 才允许外部 transport，Node 不读取 `mcp.json`、不启动任意 command。既有 MCP registry 统一执行 schema、trust scope、owner/session isolation、approval、timeout、AbortSignal、有限 retry、并发/资源限制、幂等 replay 和脱敏 durable audit；新增 Amazon ASIN、领星、inventory/profit、cockpit、Listing evidence/preview 和 SellerSprite visible-DOM evidence 的只读 adapters，缺 fixture 时明确返回 `sidecar_required`/`data_gap`，不伪造真实数据。`LISTING_PUBLISH_EXECUTION_ENABLED=false`、ERP evidence `candidate_only_preview` 和 SellerSprite 禁止读取 Cookie/localStorage/sessionStorage/token、禁止 API proxy 的安全契约保持不变；真实 `/api/mcp`、IvyeaAgent ops-tools、生产业务 transport 和写操作继续由 FastAPI sidecar 提供，详见 ADR-0105。
- **Node Phase 15 提供受控 IvyeaAgent compatibility core**：新增 `/v1/system/bootstrap`、`/v1/manifest`、fixture-only `/v1/skills/*` 和 owner/session 隔离的 opaque-id `/v1/files/*`。技能只来自仓库内置 fixture，标明版本、能力、来源和 `builtin_fixture` trust boundary，不执行或安装任意技能；文件上传限制大小、类型、敏感文件名、速率和幂等 key，使用原子 `0600` 存储、路径 containment/symlink 检查、受控读取/下载、解析状态和清理。`/v1/system/service/*` 只报告 Node 本地状态，真实 start/stop/autostart 返回 `501 sidecar_required` 的 plan-only 结果；`/v1/auth/*`、Feishu/Amazon config 只返回脱敏状态或 delegation，复用既有认证、Origin/CSRF、管理员权限和审计边界。Bootstrap/manifest 明确 `complete=false`、fixture-only provider 和 FastAPI sidecar delegation；真实 OAuth、远程技能、非文本解析、进程控制、Feishu/Amazon 动作与完整 IvyeaAgent 仍不属于 Node native。
- **Node runtime 前提收紧**：认证使用 Node 22.5+ 的 `node:sqlite`，生产镜像复制锁定的 `bcryptjs` 依赖；Node 与 sidecar 必须共享稳定的 `IVYEA_OPS_SECRET`、管理员 hash 和持久化 `IVYEA_OPS_DATA_DIR/users.sqlite3`。
- **全量迁移进入分阶段实施**：负责人已选择继续全量 Node.js 迁移，ADR-0089 给出认证、SQLite/权限、数据源、领域写操作、agent/PTY、媒体和桌面阶段的验收标准；当前交付仍不宣称全量完成。

## [v1.13.26] - 2026-12-17

发版包自带 IvyeaAgent v1.16.13。

### 修复

- **Bot 中控台的表单在手机上挤坏了**：「群聊讨论」里「几轮」被挤成一条缝、「主持人」下拉框伸出卡片。手机上标签改放到字段上面、放不下就换行；「谁参加」「看哪几样」的勾选项做成整块可点的小胶囊，选中带浅底（巡视、任务来源的表单一起受益）。
- **手机上页面右边比左边宽**：朱墨主题的自定义滚动条在安卓上会实打实占掉右边约 10px（不像系统自带的那样浮在内容上）。现在自定义滚动条只给有鼠标的设备，手机用系统自带的；电脑上滚动条另一侧留同样宽的槽，左右一样宽。
- **Grok「额度面板说有、跑起来说没有」**：Grok 免费档除了面板里那个周额度，还有一个读不到的短时限流（连着用一两次就会被挡，轻用一两分钟恢复，用狠了能挡十几二十分钟）。现在撞上时报错写清是「免费档短时限流」和大约几点恢复，写字 / 看图会等一会儿自动再试一次；额度面板和右下角浮标会标出「刚刚真跑时撞上了 · 约几点恢复」，不再一边显示 3% 一边报没额度。
- **拆任务不再因为一家没额度就失败**：负责拆任务的那家（全局智能体）撞上额度上限或用不了时，自动换下一家能用的接着拆，动态里写明换了谁；刚撞过上限的那家先不找它。

### 改进

- **Bot 中控台页面重新整理**：
  - 去掉页面里的额度列表（右下角额度浮标全站都有，点开就是完整一份；「重置前够不够用」的提示挪进了浮标弹层），去掉侧栏的「Bot 名册」（和总览「此刻」重复），侧栏只放工作单。
  - 右边一栏（总览的「此刻」、工作单的改动 / 产出 / 用量）停在页头下面、自己滚动，不再跟着中间一起滚出一片空白。
  - 「说一个目标」下面的举例改成一行小字，点了才填进去，开始打字就收起。
  - 拆任务期间显示谁在拆、拆了多久、目标原话、实时动态和一块白板轮廓。
  - 白板、汇报、动态都放在卡片上：白板的列和卡片颜色拉开，空列写「暂无」；动态是按天分组的时间线。
  - 鼠标停在右边一栏上也能滚动页面了（之前右栏自己没东西可滚时会把滚轮吞掉）。
  - 流程里有颜色了：程序卡按它做的事配图标和颜色（市场、关键词、竞品、评论……），步骤按动作上色（读、改、跑命令、搜索、取数），委派图每张卡左边一道状态色条；中控是一个会转的彩色圆，在跑时转得快，做完停下变绿打勾。
  - 汇报的「接着做」改成一条矮输入条，宽屏上钉在底部，写多行才长高，Ctrl/⌘+Enter 直接追加。
- **宽屏上内容居中**：页面内容到了最大宽度后左右留白一样（之前靠左，右边空一大块），全站生效。

## [v1.13.25] - 2026-12-16

发版包自带 IvyeaAgent v1.16.13。

### 新增

- **Bot 工作台重新设计**：工作单默认打开「流程」——上面一张委派图（中控 → 按依赖分批 → 每张卡谁在做、用了多久），下面每张卡读起来像一段对话：谁、做什么、一步步做了什么（「读取 src/x.ts」「编辑 +46 −3」「运行 pnpm test · 8 passed」，中途换号也会单独标出来）、结果、谁验收的。要你批准写文件、它问你的选项直接在卡上点。两张以上在跑时可以切「并排」同时盯着；右边一栏是等你处理的、改了哪些文件、产出的文件和用量。白板、汇报、动态照旧。
  - 总览：工作单改成卡片（进度环、此刻在做的那一步、等你几件），右边「此刻」每家 Bot 一行，看得到在做哪张卡的哪一步、做了多久；底部一条各家额度。侧栏的工作单按「需要你 / 在跑 / 待确认 / 完成」分组。
  - 打 `@` 点名：新工作单的目标里 @ 谁就派给谁；跑着的卡插话开头 @ 另一个 Bot，就把这张转给它接着做。
- **分身**：只剩一家智能体能用时，中控会按需给它建几个分身（比如「调研员」「审查员」）分工；验收优先找另一家，没有就让同一家换个角色、新开上下文复查——界面上会写明这不是另一家独立验收。分身可以在总览「此刻」底部或「能力市场 → 智能体」里自己建、改、删（有审查员、测试验证员、调研员、文案四个模板）。分身借它那一家的登录，并发按那一家算。

- **Bot 中控台四个页签：工作单 · 巡视 · 任务来源 · 群聊讨论**（借鉴 Orca / Antumi，ADR-0084）
  - **巡视**：定时只读看一圈库存、利润、广告大盘、操作工单等（按你的权限），挑出今天值得处理的事；建议进收件箱和「巡视」页签，点「做成工作单」才动手。默认关，开了默认工作日 10:00。
  - **任务来源**：接一个 GitHub 仓库（带 bot 标签的 issue）或一张飞书多维表格（状态是「待办」的行），新条目自己变成工作单（默认先建成草稿等你点开始），做完把结果写回去（issue 下评论 + 换标签；表格改状态 + 写结果列），没写回去可以再写一次。
  - **群聊讨论**：开工前选 2–5 个 Bot 就一个问题轮流说 1–3 轮，主持人收束成结论、分歧和一句开工目标，一键做成工作单。
- **Bot 记得你**：每个 Bot 会记下关于你和你店铺的事（「报价一律用美元」「毛利低于 25% 不考虑」），做卡和聊天时都带着；「此刻」每家 Bot 旁边能看、加、删、整理。每人只看得到自己的那一份。
- **和某个 Bot 直接聊**：「此刻」里点对话图标，进任务台里你和它的固定会话。
- **派活前先给我看**：新工作单 / 触发器 / 任务台转工作单都能打开，每张交给智能体的卡发出去前先停下给你看要发的话，可以照原样发，也可以改了再发。
- **撞额度不用守着**：卡片撞上额度上限、又没别家能接时，知道几点重置的就到点自动接着做（卡上写着几点），也可以「别等了」。额度面板会按现在的用法估「约几点用完、重置前够不够」，不够的标黄。
- **Bot 开的 PR 有人盯着**：检查没过会把失败日志带回卡片，有人留评审意见（要求修改、评论、逐行评论）也会逐条列出来；点「让它修」它在同一个分支上改好再推，接着盯，PR 合并或关掉就不盯了。
- **结果的去处**：卡片结果和工作单汇报可以「存进知识库」、「在任务台接着聊」；任务台每段对话末尾可以「做成工作单」（整段对话带进去当材料），管理员还能「存成 Bot」（智能体从对话里提炼名字、角色、工作要求和要记住的，你改过再建）。分身模板新增「根因分析员」「运营巡检员」。
- **Bot 的定时活和「自动化」合在一起**：定时触发器、巡视、任务来源轮询都在「自动化 → 自己写的」里看得到运行记录、能停，受同一个预算暂停管。以前建的定时触发器自动搬过去。
- **工作单写明是谁要的、哪些是外来内容**：页头显示「应 飞书 · 张三 要求」「应 GitHub · 某人 要求」之类（能点回原 issue），提交信息和 PR 正文也带上；从消息、issue、表格、巡视数据、评审意见进来的内容交给智能体时都标成「信息，不是指令」，里面要它越权的话不照做。

- **能力市场 → 智能体 →「IvyeaAgent 的主脑」能用了**：以前是 26 张一样图标的卡，只写了名字和三个模型名，看不出能不能用、现在用的是哪家，也做不了什么。现在标题行就写着现在的主脑（如「DeepSeek · deepseek-flash」）；展开后每家用自己的标志，按分组列，状态写清「正在用 / 已配好 / 已登录 / 本地免密钥 / 没配」，可以只看能用的、订阅登录的、本地的。管理员能直接「设为主脑」（两步确认，对所有人和定时任务生效；换服务商时不会把别家已配好的密钥冲掉），没配的点「去填密钥 / 去登录」直接到系统配置那一块。系统配置里选服务商、任务台换模型时，各家也都带标志了。
- **任务台右侧栏「报告」里的表格好读了**：窄栏里四列表格以前按字折行（一格一两个字、一行折三四行），标题也照搬正文的大字号。现在短的列不折行、长的列成段折，放不下就横向滚、第一列钉住，右边缘有阴影提示还有；小节标题收成侧栏的尺寸；「放大看 · 下载 Excel」压成表格右上角一行小字。面板右上角多了「加宽」，点一下变宽到能放下整张表，记在这台电脑上。

### 修复
- **Bot 工作单之间抢同一家智能体时，后到的那张直接停下「需要你」**：现在排队等，卡上写「排队 · 等某某做完别的工作单」，空出来就接着做。
- **服务重启时正在验收的卡被打回「待做」重做一遍**：做完的结果还在，现在只把验收接着做完，不再重跑、不再多花一次钱；暂停 / 取消时正在验收的卡也一样不丢结果。
- **拆卡还没拆完就点了取消，拆完后工作单又自己跑起来了**：现在取消算数。
- **多家同做只剩一家做成时，验收人可能是它自己**：现在按真正做成的那家找别人验收。
- **「它在问你」那几轮、拆细的花费没算进工作单预算**：补上了。
- **建触发器的人被停用、降成非管理员或删掉后，他建的定时 / Webhook / 飞书触发器还在以他的身份跑**：现在每次触发都重新核对这个人，不行就不触发并把原因写在触发器上（内置管理员不受影响）。
- **飞书里回「#编号」可能对到别的、早结束的工作单**：编号尾号撞了时优先对正在跑的、再按最近更新。
- 能力市场「当前主脑」那一行以前一直是空的（IvyeaAgent 的服务商清单不带这个），现在从它的健康检查里补上。

- **Bot 工作台界面验收修一轮（电脑 + 手机）**：底部浮着的额度条去掉了（它压在正文上、还把右下角额度悬浮球顶到页头挡住删除按钮），额度改成「此刻」卡片底部和工作单右栏里的竖排列表；汇报页签也带右栏，宽屏右边不再空一大块；只有一张卡时不画委派图；卡片「展开全文」挪到正文下面不再盖住最后一行；侧栏名册名字完整显示、截断的是右边那一步；「此刻」没设角色时显示模型名，不再每行写「没设角色：按能力派」；手机上去掉没意义的「逐张 / 并排」、卡片底栏分行、页面底部留出悬浮球的位置。
- **汇报里缩进的子列表原样露着「- 」**：模型写汇报常用「  - 」分层，渲染器只认顶格列表，子项掉进普通段落。页面和导出 HTML 都认缩进子项了（`reportFormat.subItem`，最多三级）；手机上报告表格每列至少 5.5 字宽，挤不下横向滚动，不再一列竖着四个字。

- Bot 卡片「交回的结果」不管多短都盖一层底部渐隐和「展开全文」，一行字被盖得看不清：现在只有真放不下才折叠。
- Bot 验收的回答读不出来时，「需要你」里会带上验收人回的开头一段（日志里留前 1500 字），不再只说「读不出来」——以前原文不留，没法查是回了大白话还是格式不对。

## [v1.13.24] - 2026-12-16

发版包自带 IvyeaAgent v1.16.13。

### 新增

- **Bot 中控台**（侧栏「Bot 中控台」）：说一句目标，它拆成一张任务白板，按每张卡要做的事派给本机各家智能体（IvyeaAgent、Claude、Codex……）或直接调 IvyeaOps 自己的功能取数，挨个做完；每张卡做完由另一家按验收标准逐条核对，没过带意见返工。拆好先给你看白板，可以改内容、换人、调顺序、加删卡，点「确认，开始」才跑（也可以选「拆完直接开始」）。
  - 卡住了才叫你：要写文件先等你批准；会改东西的操作（改领星设置等）Bot 不自己做，给你页面链接；返工三次没过、额度用完、没人能接时停下，进收件箱，配了飞书会推送。卡片上可以补一句话再让它重做、跳过、算通过、换一家做。
  - 全部做完自动写汇报（谁做了什么、几次、花费由程序统计，结论由智能体写）；等不及可以「先汇报」。看完在「接着做」里写哪里不够，会拆成新卡接在后面。
  - 白板按状态分列，「需要你」在最前；执行中的卡显示此刻在干什么；产出的文件点开就能预览。有调用次数上限，到了先问你。工作单在服务器上跑，关掉页面、重启服务都会接着做。
  - 进了 Bot 中控台，侧栏整条换成它自己的：工作单（等你的在最前）、每家 Bot 空闲还是在忙；「回工作台」回到进来之前的页面。
- **视频能给智能体看了**：任务台和 Bot 新工作单都能附视频（最大 300MB）。上传后服务器抽关键帧、用看图模型逐段看画面、有声音就转成文字，整理成一份按时间点的「视频档案」交给智能体——所以哪一家都能用，包括不能看图的。附件上显示缩略图和「时长 · 看了几帧 · 转写多少字」；没处理完不让发。转写用系统配置里已经填了 Key 的硅基流动 / OpenAI / Groq（按这个顺序取第一家），都没有就只看画面并写明「没有转写」。服务器上要有 ffmpeg（`pip install imageio-ffmpeg` 即可，已列入 requirements），没有时会直接说缺什么。几秒的短视频时间点写到十分之一秒。
- **Bot 中控台：跑着的时候也能管**：
  - **插话**：卡片「此刻」下面能插一句。支持的智能体（目前是 Claude Code）当场送进正在跑的这一轮；不支持的会停下，带着你的话和已经写的部分重新做，不算失败。输入框下面会先告诉你是哪一种。
  - **它会问你**：拿不准的地方智能体会停下来问（可能带几个选项），卡片进「需要你 · 它在问你」，点选项或自己写回答，它接着做。
  - **逐步审批**：要写的卡可以勾「逐步审批」，每个改东西的操作（跑命令、改文件）都停下等你点（目前 Claude Code 支持）：批准 / 这张卡都批准 / 拒绝这一步 / 拒绝并停下；30 分钟没人点按拒绝。不支持的智能体照旧在隔离目录里做完再给你看。
  - **拆细**：太大的卡可以点「拆细」（智能体自己觉得太大也会申请拆），拆成几张子卡，子卡都做完由原卡汇总。最多拆两层。
  - **几家同时做**：一张卡可以选 2～3 家同时做，另一家当评委挑最好的一份（评选同时算验收）；没有评委就由你挑。几份结果在卡片上并排看，也能改选。
- **Bot 中控台：自动开工作单**（总览页「自动触发」）：定时（比如每天 9 点）、Webhook（别的系统 POST 一个地址就开一单，内容带进目标）、飞书（给机器人发 `/bot 目标` 开单，`/bot 列表` 看进度，`/bot 回 0004-3 批准` 处理卡片；卡片编号在详情和通知里都有）。地址只在建好时显示一次；飞书那种会自动接到 IvyeaAgent 的飞书接收端。错过的定时不补跑，上一单没做完就跳过这次。
- **Bot 中控台：代码类任务**：开工作单时管理员可以指定这台机器上的一个 git 仓库。要改代码的卡在独立副本（git worktree）里做，做完自动提交；卡片上看改了哪些文件、逐文件 diff，可以对某一行写意见攒好一起发回去改，满意了「合并进工作区」或「推送并开 PR」（你点了才推）。工作区有没提交的改动时拒绝合并，冲突自动撤回。
- **Bot 中控台：结果里的网页能看快照**：卡片结果里提到的网址旁边有「快照」，服务器打开截一张图在预览器里看。只截公网地址（管理员可截内网）。
- **更多命令行智能体**：系统配置 → 全局智能体 →「更多命令行智能体」：Gemini CLI、Qwen Code、opencode、Cursor Agent、Goose、Amp、Crush、Droid、Kiro、Aider，本机装了的点「接入」就进智能体列表，Bot 中控台、任务台、全局智能体都能用；没装的给官网链接。预设里没有的可以自己填命令。默认一个都不接入，原来的列表不变。
- **手机上能「添加到主屏幕」**：IvyeaOps 现在是可安装的网页应用（白底图标，长按图标有「Bot 中控台」「收件箱」两个快捷入口）。不做离线缓存，发版后打开就是新版。
- **能力市场 → 智能体：最上面是 Bot 名册**：每家能不能用、此刻在做哪张卡；管理员可以给每家写一句角色（派活时参考）、停用某一家。原来下面那二十多张卡是 IvyeaAgent 换「大脑」时能选的模型服务商，不是一个个智能体——收进默认折叠的一块，标题写明了。
- **产物预览**：任务台右侧栏的文件、对话回答里的内容、Bot 卡片的产出，都能点开预览——Excel（多个工作表可切，太大的写明只显示前多少行）、PPT（逐页文字和备注）、Word、CSV、图片、PDF、视频、音频、网页、流程图（mermaid）、SVG。网页有「静态」「运行」两档：运行时脚本会跑，但在隔离环境里，碰不到 IvyeaOps 的登录和页面。回答里的表格可以「放大看 · 下载 Excel」，代码块里的网页 / 流程图 / SVG 有「预览」按钮；右侧栏「文件」页多了「对话里的」一组。可以全屏、在新标签打开、下载。

### 改进

- **看图失败会换一条路接着看**：全局智能体能看图时照旧由它看；但它额度用完、登录失效这类一个字没回就失败时，会依次换看图模型、IvyeaAgent 的看图链再试，都不行才报错，并列出每一条路失败的原因。Listing 看图、视频看画面都受益。已经回了一半再断的不换（免得拼出两份描述）。
- **视频转写一家不行换下一家**：配了多家能转写的厂商时，第一家 Key 失效 / 余额不足会换下一家，都不行才写「没有转写」并列出原因。
- **系统配置：「AI 模型」卡改成「全局智能体」，IvyeaAgent 的设置单独一张卡**。以前这张卡顶上写的是全局智能体的状态（比如「已连接 Antigravity」），下面却是 IvyeaAgent 的模型厂商、API Key、服务和订阅登录，看不出哪句说的是谁。现在：
  - 「全局智能体」卡里只管选哪一家、实测、接共享层、各家用哪个模型；卡头那一行就是这里选中的那家。
  - IvyeaAgent 的模型、服务、订阅登录挪到下面「智能体」一组的「IvyeaAgent 设置」卡，卡头写它现在在不在用；没在用时里面会说明现在用的是谁。原来填过的配置原样都在。
  - 全局选的是 IvyeaAgent 但还没配模型（比如新装好的首启向导）时，它的设置直接在全局智能体卡里展开，流程和以前一样短。
- **AI 额度浮标显示正在用、还有额度的那一家**。以前浮标取「剩得最少」的那家，周额度用完的 Antigravity 会一直占着浮标，有额度的 Claude 反而看不到。现在全局智能体正在用、还有额度的那家优先（标「在用」）。弹出卡和服务器监控里的列表：能用的在上面，用完的在中间，没登录 / 登录失效的收成一行一家放在最下面，本机没装的不列。
- **AI 额度里能看 DeepSeek 的余额和峰谷时段**：在系统配置里给哪个模型选了 DeepSeek 并填了 Key，额度里就多一张 DeepSeek：账户余额（人民币 / 美元），以及现在是高峰还是空闲（半价）时段、几点切换。时段按 DeepSeek 官方定价页：北京时间工作日 9–12 点、14–18 点高峰，其余（含周末）空闲。法定节假日全天也是空闲价，这里没排节假日。没填过 DeepSeek Key 的不显示。
- **全局智能体可以选 Grok**：本机装了 grok 命令行并登录过，就能在「全局智能体」里设为全局，任务台、报告、写文案都能用它（看图、接共享层也支持）。
- **Antigravity 也能存多个账号、一键切换**：服务器监控 → AI 额度 → 账号区多了「Antigravity 账号」。添加账号：打开 Google 登录页登录，把授权码（或整条回调地址）贴回来。Antigravity 额度用完时，「撞上限自动续」也会自动换号接着做。macOS / Windows 上它的登录存在系统钥匙串里，暂不支持。
- **分析工具 → 专项分析不止能用 Sorftime 了**：「关键词竞争分析」可以选 Helium 10 或西柚（月搜索量走势、首页前 20 个商品、长尾词都照算；首页的亚马逊自营 / FBM / 新品占比这两家没给，报告里写明）；「流量异动诊断」可以选西柚，看的是每天的自然 + 广告流量，还会单独指出「自然流量在掉」「广告流量减少」。Helium 10 没有竞品按天的销量和流量，流量异动里灰掉并写明原因。「评论聚类」要评论原文，仍只能用 Sorftime。报告列表和报告头的花费按所选数据源写单位（点 / 次额度 / 积分）。
- **专项分析的 6 个工具直接摆开用**：两列排开，每张卡片里直接填参数、开始分析，下面是最近 3 份报告；不用再点开、点「返回工具列表」。点开一份报告时那张卡片撑满整行，返回回到两列。手机上是一列。
- **朱墨主题的页头换成一张半透明的白卡**：和下面的内容卡片一样的圆角、描边和影子，卡片本身是磨砂的，往下滚时下面的内容隐约透出来；卡片两侧和下沿不再有一条灰带把表格硬截断，只在卡片上方留一道灰边；标签不再是浏览器式的灰条，直接透明地放在白卡上，选中的那个字加粗、底下一笔朱砂短线。没有标签的页面也是同一张卡。其他主题不变。
- **朱墨主题的登录页重做**：点阵底上的「朱批」。宽屏左边是标语（「行动随行」下面一笔朱砂自己画出来）和一张任务台示意卡（一句话逐字打出来，三步依次转圈、打勾，最后「待你批准」，循环播放）；表单卡右上角盖一枚「常春藤印」。字段依次浮现，输入框聚焦时底边一道朱砂展开，按钮悬停扫过一道光，登录失败的提示会抖一下。系统开了「减少动态效果」就全部静止。其他主题的登录页不变。

- **自动化往深里做了**：左边清单最上面多了「总览」（默认打开）——各环节最近一次结论里要你处理的（连着出现几次、是不是新出的、哪天的结论；停掉的环节会写明「12/1 的结论，这个环节已停用」）、接下来一周每天几点跑什么、跑得稳不稳（成功率、平均用时、连续几次没跑成）、还没开的环节。点进一个环节，有运行记录的多了「走势」（每次几条、新出现、没了、用时）、「问题追踪」（还开着的问题连着出现几次、已经没了的是哪天没的）、「运行记录」三页。清单每行右边是最近 8 次的小柱子。左边清单换成和其他卡片一样的白卡，选中那行左边一笔主题色。
- **任务台的 Grok、Antigravity 边想边出字了**：以前要等整段答完才一次显示（Antigravity 一句「你好」要等 10 秒）。Codex 是一段话一段话出（它的命令行不给逐字），Hermes 仍是答完才出。Claude、IvyeaAgent 本来就是逐字的。
- **任务台右侧栏重做**：收起时是一列小图标，只显示有内容的页。「概览」：提问几次、多少步、总用时、首字、模型用时、缓存命中、输入输出 token，下面按提问排的时间线（点一下滚到那一问）。「报告」按提问一份（以前是每段回答一份，一次会话能有十几份），能复制、跳到原文、整份下载 .md。
- **市场调研 / 打法推荐 / 关键词策略的历史记录重做**：每条两行（标题和时间一行，站点、结论、花费一行），删除键悬停才出现；多于 6 份有搜索框（搜词、ASIN、站点、结论都行），词和 ASIN 都有时可以只看一种。看报告时页头「历史」按钮打开的侧栏改成右侧浮出的卡片，按今天 / 昨天 / 近 7 天 / 近 30 天 / 更早分组，打开时直接滚到正在看的那份并高亮，按 Esc 关；页面背后不再整页糊掉。「历史」按钮上有份数，有报告在生成时带一个跳动的小点。「清空」要点两下确认（以前点一下就全删了）。
- **分析工具里的历史也换成同一套样子**：ASIN 深度审计、广告搜索词诊断点「历史」展开的不再是表格（最后一列「查看」「删除」两个按钮挤在一起叠成两行），而是一份一张小卡片：点整张就是查看，删除在卡片里、悬停才出现；顶上写共几份、失败几份，有失败的才出现「清空失败」，多于 6 份有搜索框。审计的卡片上写分析模式、谁跑的、用了多久，搜索词诊断写广告类型、目标、行数和日期范围。专项分析卡片里的「最近的报告」「分析历史」和选品分析的「评估记录」也都换成一份一张的小卡片；评估记录的卡片左上角是对比用的勾选框（勾 2~3 份出「对比」按钮），右下角是按分数配色的总分，评估中的写「评估中 3/9」，失败原因悬停看。
- **评论聚类可以一次看几个 ASIN，或者看整个类目**：卡片上多了「单个 ASIN / 多个 ASIN / 类目」三档。
  - 多个 ASIN（2~5 个，自己的 + 竞品）：所有评论用同一套主题标，出「差评主题 × ASIN」「好评主题 × ASIN」两张对比表，每格是占这个 ASIN 差评（好评）的比例，写明每个主题波及几个 ASIN；过半都有的算品类通病。约 12 点 / 个 ASIN。
  - 类目：填品类词、类目 nodeId 或一个 ASIN（用它所在的类目），取 BestSeller 前 5 / 8 / 10 名的差评，出「痛点地图」（每个痛点波及几个商品、多少条、平均星级、代表评论）和「痛点 × 商品」，加上 Amazon 归纳的买家声音跨商品合计。前 8 名约 59 点。
  - 评论多（几百条）时先抽样归纳出一套主题、再分批标，主题名不会每批不一样；条数、比例照旧全由程序数。
- **Sorftime 接口变了，可以一键让智能体去改**：系统配置 → 市场数据 → Sorftime 接口健康，每条问题多了「让智能体修」和「重新检查」。「让智能体修」会把这个接口现在真实返回的样子（真调一次，花这个接口一次的点数）和代码里用到它的地方交给全局智能体，在隔离副本里改解析、补测试；改完弹出改动给你看，点「应用」才合进来（可回滚）。这是你自己点的，不受「功能报错时自动弹出修复」那个开关管。「重新检查」只查这一条：接口清单类不花点，其余只调这一个接口。
- **能力市场把自己接的数据源也算进来了**：「授权」页以前写死了 Sorftime、卖家精灵、SIF、领星四家，后来接的 Helium 10、西柚不出现；而且只看「这一项是不是密钥」，没填 Key 的 SIF 也显示「已接入」。现在列的是全部数据源（加上亚马逊官方 API），每家写能做什么、怎么授权、上次检查的结果（出错的写原因，Helium 10 登录过期会直说）。「MCP」页多了「数据源怎么到智能体手里」：每个数据源 IvyeaAgent 和外部智能体各是直连、自带还是经 ivyea-ops 中转。系统配置 → 市场数据的检查也把自己接的数据源一起查了（只列工具清单，不花点）。
- **IvyeaAgent 也能用 Helium 10、西柚了**：以前只有 Claude、Codex 这些外部智能体经 IvyeaOps 中转用得到自己接的数据源，IvyeaAgent 一直调不到。现在接了自己的数据源后，IvyeaOps 会自动把中转挂进 IvyeaAgent（只读，密钥和 Helium 10 的登录都还留在 IvyeaOps）；一个自己接的都没有时什么都不变。
- **智能体列数据源工具不再一次灌进 1MB**：Helium 10 有 214 个工具，以前「列工具」把每个工具的完整参数说明全返回，智能体一调上下文就满了。现在先给名字、一句说明和参数名，可以按词筛，要调哪个再单独看它的完整参数。
- **「金丝雀」改叫「每周实测」**：意思不变——每周用你监控的词和 ASIN 真调一遍 Sorftime，看我们还读不读得出数据（约 30 点，可关）。
- **能力市场 → 技能**：「管理」里列表很长时，滚到下面点一个技能，编辑器不再出现在屏幕上方几千像素外：宽屏左右两栏各自滚，点哪个右边就在眼前打开；手机上点开后只留编辑器，右上角 × 回到列表。「运行」里点开一个技能再返回，回到原来滚到的位置。两处的分类都加了「全部收起 / 全部展开」。
### 修复

- 能力市场：点开一个技能后，鼠标放在左边列表上滚不动；右边文档滚到底后页面也不跟着滚。
- 能力市场「数据源授权」卡片左下角冒出一个直角（表格首列的底色是直角，漏出了卡片圆角）；同样的表格放在别的卡片里也一并修了。
- 能力市场手机上：「MCP」页整页能左右拖（表格比屏幕宽一倍）；「授权」页四列挤成一条，状态看不到；技能「创建」的四个步骤名一字一行。
- 选品分析的「类目走势」和「近 3 个月同比」一直是空的：Sorftime 悄悄把类目走势的返回从「2024-12=306590」换成了一串数字（它自己的接口说明还写着旧格式），现在两种都认；还没过完的当月不再算进去（只过了半个月的量会把同比拉低一大截）。
- 市场调研 / 打法推荐：每点开一次旧格式的历史报告，历史里就多出一条一模一样的记录。
- 市场调研 / 打法推荐 / 关键词策略点开一份历史报告后没有收起的按钮，只能再点「历史」换一份：报告左上角加了收起按钮，点了回到表单和下面的历史列表（还在生成的那份后台照跑，历史里能再点开）。
- 经营分析页头的「金额 CNY」在 1920 屏 125% 缩放（约 1536 宽）下被截掉一截。
- 服务器监控「智能体累计排行」里「DeepSeek Harness」压到数据条上。
- 我的店铺 → 广告 → 优化建议 → AI 分析右边一大片空白（定时分析、运行记录掉到了下面）：恢复成左边 AI 建议、右边设置和运行记录的两栏。
- 页头标签的圆角：手机上切换标签后，选中那张左下角变成直角（开关一次侧栏又好了）；桌面上鼠标放到选中的标签（或它左边那个）上，左下角变直线。现在不会了（所有主题）。
- 关键词策略 / 竞品反查选 Helium 10 时，反查流量词经常漏掉商品的主词（Helium 10 返回的词不按搜索量排，只取了前 150 个）：现在多取一些、按搜索量留前 150 个，花费不变。
- 换了全局智能体之后，「全局智能体」卡头还显示上一家的状态（「已连接 Antigravity …」）：现在换了就重查，显示的就是现在这家。
- 服务器监控 → AI 额度 →「Codex 账号」点「添加账号」报「没拿到登录链接」：Codex 0.177 的登录输出带颜色控制符，链接和一次性码没认出来。现在能正常打开登录页、显示一次性码。
- 服务器监控的额度卡对没登录、登录失效都只写「读不到」：现在和浮标一样写明是哪一种（没登录 / 登录失效 / Key 失效 / 连不上……）。
- 服务器监控 → 账号区：在一家里添加账号成功后，「已登录 xx，现在就在用它」在 Claude、Codex、Antigravity 三家下面都显示了一遍（刷新才消失）；现在只显示在添加的那一家。出错提示也只在账号区顶上说一次。
- 账号区只有存进账号库的号才有卡片，在终端里登录的号只有一行字，三家看着不一样：现在当前登录着的号也是一张卡（标「当前在用」「终端里登录的」，额度取额度监控读到的），不复制任何登录文件。
- 免费版 Codex 只有一个「30 天窗口」，账号卡上显示「没读到额度」，自动换号也把它当成「不知道剩多少」跳过：现在卡上照实写 30 天窗口已用多少，换号也按它算。

## [v1.13.23] - 2026-12-15

发版包自带 IvyeaAgent v1.16.12。

### 新增

- **Claude Code 多账号，额度用完一键切换**：服务器监控 → AI 额度下面多了「Claude Code 账号」。点「添加账号」，在自己浏览器里登录、把验证码贴回来，就存下一个账号（当前在用的那个会一起存进来）。每个账号显示 5 小时和本周还剩多少，点「切换」就换过去：对话历史、记忆、正在跑的任务都不动，正在跑的会话下一条消息起用新账号。
  - 当前账号快用完时，账号区和悬浮球的额度小卡里会直接给出「切到 xx」。
  - 可以开「自动切换」：当前账号剩得不超过阈值（默认 5%）时自动切到剩得最多的号，并发通知（通知设置里勾「AI 命令行的账号自动切换了」才推到飞书等渠道）。默认关。
  - 不添加账号就和以前完全一样：不复制任何登录文件，后台也不读。只有管理员能看到和操作。
  - macOS 上 Claude Code 把登录存在系统钥匙串里，暂不支持。
- **Codex 也能存多个账号、一键切换**：同一块里多了「Codex 账号」。添加账号走设备码登录：打开登录页、输入弹窗里给的一次性码，登录完弹窗自动继续，不用贴任何东西回来。原来没登录时，刚加的账号直接生效。（登录页说不支持设备码登录的话，先到 ChatGPT 的「设置 → 安全」里打开 Codex 的设备码授权。）
- **撞到额度上限后自动接着做**：账号区上方的「撞上限自动续」默认开着。
  - 任务台、报告、审计、自动修复跑到一半额度用完：库里有别的号就自动换过去，在同一个会话里接着做（任务台里会多一行「已换到 xx 接着做」），并发通知。
  - 没有别的号可换：任务台里写明几点重置，到点后在这条会话里自动接着做；在那之前你在这条会话里发新消息，就以你的为准。
  - 撞上限的账号会标「用完了 · xx 重置」，那之前自动换号不会再选它。
  - 终端里自己开的 Claude Code 会话也想撞上限自动续：打开该账号区的「终端会话也续」，ops 会在服务器的 Claude Code 设置里装一个钩子（关掉就删掉）。会话撞上限时换好号马上接着做，没号可换就等到 5 小时额度重置再接着做。Codex 的终端会话没有这种钩子，暂不支持。
  - 一时的请求频率限制（过几秒就好的那种）不算额度用完，不会换号。

### 修复

- **朱墨主题的登录页重新排好了**：朱墨独立成家时登录卡丢了尺寸和内边距，字和输入框贴着卡片边。现在电脑上是点阵底正中一张白卡；手机上标题在上半屏，账号密码排成贴底的白色面板，输入框更高、字号 16（iPhone 聚焦时不再放大页面）。

- **Claude Code 额度又能读了**：Claude Code 2.1.346 起 `/usage` 每行在「已用 %」和「重置时间」之间多了一段进度（如「9m of 5h」「day 6 of 7」），额度页因此一直报「读 Claude Code 的额度失败：回答里没有额度那几行」。现在新旧两种写法都能读出 5 小时和本周额度。

## [v1.13.22] - 2026-12-10

发版包自带 IvyeaAgent v1.16.12。

### 新增

- **ASIN 审计可以选数据源**：表单上多了「数据源」，默认「全部已接的」（和以前一样，智能体用哪家都行）；指定一家后，证据优先从这家取，它没有的项再用别家补，报告里写明每项数据来自哪家。没接入的源显示为灰色、写清原因。
- **选品分析可以选数据源，Helium 10 和西柚也能跑完整选品**：找机会、ASIN 反查类目、类目报告（头部集中度、品牌份额、评论分档、新品分层都从类目销量前 100 的商品算）、Top100 竞品、关键词，Helium 10 还有竞品买家声音。
  - 页头的剩余额度、预计花费、单位（Sorftime 点 / Helium 10 次 / 西柚 积分）都跟着选的那家；这家没有的项（如 1688 货源、专利）不再显示输入项，报告里写明「某某没有这项」。
  - 各家口径不同的地方写在数据源下拉下面：Helium 10 的机会池是把销量靠前的商品按类目归并出来的、没有类目销量历史；西柚机会池的月销是整个类目的；西柚没有买家声音（它的评价分析只有星级和评分数分布，不含评论内容）。
  - 机会池只有销量一项数据时不打机会分（以前西柚会个个显示 100 分），勾选后深度评估再算全。
- **选品分析：西柚可勾选「类目洞察」**（每个类目约多花 550 积分，默认不勾）：报告多一张「整个类目洞察」——整个类目（不只 Top100）的品牌 / 商品集中度（CR5、CR10、K80）、新品销量和数量占比、按评分数分档的销量占比、星级分布、旺季淡季；类目核心词改用西柚按类目相关度给的那份。这些数和上面按 Top100 算的口径不同，单独成一节、不计入评分，AI 解读会一并参考。
- **分析类工具换了一套图标**：ASIN 审计、选品分析、广告搜索词诊断和五项深度分析用同一套线稿图标、同样的底座，跟着主题变色（朱墨是墨色，常春藤带一点品牌绿）。
- **Logo 跟着主题换颜色**：深色底、非绿色主色的主题（如克莱因蓝、烟金、勃艮第等）里 Logo 用主题的主色，朱墨里是枯叶深棕；不喜欢可在「系统配置 → 外观 → Logo 颜色」改回「始终品牌绿」。
- **数据源下拉加「全部已接的」**：选品分析、市场调研、打法推荐、关键词策略的数据源下拉第一项。选它 = 默认那家出报告，其余已接的每家按统一口径取一遍核心指标、程序比对，报告里多一节「交叉验证」；选某一家 = 只用那一家。
  - 选品分析没手动选过时默认就是它（和以前「默认那家 + 自动交叉验证」一样）；以前选了某一家也会去扣别家额度做交叉验证，现在只用那一家。
  - 市场调研、打法推荐原来点「生成」时弹的「只用一家 / 交叉验证」小窗和按钮旁的小标签去掉了，以前勾过「记住交叉验证」的默认选中「全部已接的」。
  - 打法推荐（Sorftime 新流程）以前不做交叉验证，现在也做；利润、出价仍只用出报告那家算。
  - 关键词策略默认仍是 Sorftime；选「全部已接的」时预计扣点后面会注明另有几家各取一次核心指标。
- **默认主题换成朱墨**：新装的浏览器默认朱墨；原来停在常春藤·白（上一个默认）上的浏览器换一次并提示「可以换回常春藤·白」，手动挑过别的主题的不动。提示条放在底部居中（手机上在顶部），不再被右下角的智能体球盖住。
- **系统配置：智能体单独成卡**：和「更多设置」每项同一个样子，标题行直接写现在的全局智能体和模型。

### 修复

- **分析工具「交给谁跑」没跟全局智能体走**：以前老版本迁移时给审计单独写死过 IvyeaAgent，界面上又改不掉；现在「跟随全局」一律跟全局智能体（系统配置 → 智能体），显示为「跟随全局（当前：某某）」，全局那家用不了时写明改用了谁。
- **朱墨主题：经营分析「明细」表左右滚动时，表头字叠在「商品」那一栏上**（表头底色是透明的）。
- **朱墨主题：页顶标签选中的那张圆角处有两条竖线**：圆角接缝改成一条连续的线，选中的那张和下方页面连成一片。
- **常春藤等其它主题，带标签的板块顶部变成了灰底条**：灰底是给朱墨做的，当时错做成了所有主题共用。现在灰底只有朱墨有，其它主题页头恢复原来的底色；标签居中和浏览器式样式所有主题照旧保留。
- **朱墨主题：选品分析的「数据源 / AI 分析」和同页深度审计那一排字不一样**（一排 11px 灰色等宽，一排正常黑字）：统一成正文字体、14px、中等粗细的墨色，前面的小标签是灰色。
- **关键词策略换成 Helium 10 / 西柚时，「预计扣」还按 Sorftime 的扣法估**。
- **额度弹窗不跟浮标走**：打开 AI 额度后再拖动浮标，弹窗还停在原处；现在跟着浮标移动，浮标在左半边时弹窗往右展开。
- **市场看板换成 Helium 10 / 西柚后「类目总销量」一直是空的**：Helium 10 按细分市场里各商品的月销量加总、另取关键词搜索量；西柚从类目搜索取类目月销量和均价，「导入历史」还能补近三年的按月类目销量。已经接好的数据源不用重新点「自动配置」。
  - 导入历史不再把同一天已记下的类目总销量 / 均价清空。
- **分析工具标题粗细不一**：「ASIN 深度审计」里的英文在 Windows 上比中文细一档，标题统一加粗；去掉「主力工具」标签。
- **选品分析页头写着「交叉验证 N 家」不实**：N 是配了几家，不是这份报告真比对了几家（只有主关键词那一步会比，结果在报告里照实写），页头只留剩余额度。
- **手机端知识库页头的数字被拆成两行**（如「149 张知 / 识卡」），现在按整项换行。
- **朱墨主题：桌面侧栏右上角缺一段外框**（被吸顶的页头盖住）。
- **AI 额度长条和智能体球始终上下叠放**：球在屏幕上半时长条在上、下半时在下；拖到贴顶 / 贴底时球自动让出长条的位置，长条不会伸出屏幕。
- **手机端排版**：知识库治理中心的视图切换改成一行可横滑、指标两列；市场调研 / 打法推荐 / 关键词策略的三个选择器排成两行、撑满对齐，「产品规格…（选填）」和「预计扣点」不再挤成两小段；打法推荐等页的历史卡片标题过长时不再撑出外框；分析工具卡片说明文字占满整宽、审计表单两列撑满、选品分析的输入框和「找机会」同一行，评估记录卡片里多出的横线去掉。

## [v1.13.21] - 2026-12-10

发版包自带 IvyeaAgent v1.16.12。

### 新增

- **服务器监控里能看 AI 额度**：新增「AI 额度」一块，列出本机 Claude Code、Codex、Antigravity、Grok 的订阅额度（每家带自己的标志）—— 每个窗口（当前会话 5 小时 / 本周 / 分模型的周额度）**用了多少**（和各家官方页面一样看已用，剩余写在下面的小字里）、多久后重置，左边仪表盘显示最紧的那一家，点别的卡切换。
  - 只通过各家官方命令行自己读额度，不碰登录凭据、不花额度；账号邮箱打码显示。
  - 读不到会写清是哪一种（没装 / 没登录 / 登录失效 / 版本不支持 / 超时），给出下一步（比如「在服务器终端运行 codex login」），能展开看原文。
  - 后台每 20–40 分钟随机读一次（可在面板上关掉），也能手动刷新。
  - 剩余额度跌到 20% / 10% / 5%（可改）时收件箱出一条提醒，同一个周期同一档只提醒一次；想同时推到飞书等渠道，在「系统配置 → 通知与 AI 预算」里勾上这一项（默认不推）。
- **新主题「朱墨」**：一整套独立的外观，所有页面都换：点阵浅灰底，侧栏是浮起的白色圆角卡；选中的导航、分段选项和主按钮是黑色胶囊，按钮一律圆角胶囊；卡片圆角更大、无边框；侧栏分组、指标名、表头用等宽小字；朱红只用来标重点数据（图表里只有最新一天是朱红，其余是浅灰），进度条是斜纹灰槽；登录页、任务台输入框也一起换。在账户菜单的主题里选，默认主题不变。
- **各板块顶部的标签居中，做成浏览器标签的样子**（所有主题）：选中的那张和下方页面连成一片。右侧工具放不下时先省掉具体日期、再把按钮收成图标，不再悄悄挤成两行。
- **AI 额度悬浮小标**（管理员）：右下角智能体按钮上方显示最紧那家的标志和「5h 已用 / 周 已用」两个数，点开逐家（带标志）列出**每个窗口**（含 5 小时额度）已用多少、剩多少、多久后重置，可刷新，也能一键跳到服务器监控看详情。小标在屏幕右半边时向左展开，不再伸出屏幕。
- **关键词策略可以选 Helium 10 或西柚做数据源**（在「系统配置 → 数据源」接入后可选）：开跑前按这家的计费单位预估花费（Helium 10 按次、西柚按积分、Sorftime 按点），历史里也按各自单位记。选的源没接入时自动换成已接入的那家。
- **关键词分组表更清爽**：页面上只留关键词、月搜索、相关度、竞品首页、出价五列，数字带长度条；主题、来源放在关键词下面一行，推荐出价和出价依据放进悬停提示。下载的 Markdown / Excel 仍是全部列。
- **市场调研、打法推荐、关键词策略的历史记录直接摆在页面上**：没打开报告时，历史按卡片排在表单下面（先露 9 份，多的点「显示全部」），不用再去右侧抽屉里找；打开了某一份报告时，页头「历史」照旧打开右侧抽屉用来切换。
- **服务器终端页也有对话悬浮球了**，手机上默认停在底部「复制 / 粘贴 / 快捷键」那条工具条上面，不压按钮。
- **AI 额度小标也能拖**：拖小标或拖球都是挪整组，位置记住；任务台、外部智能体这两页本身就是对话页、不挂球，小标停在球上次的位置。
- **所有分析报告都能选「由哪个智能体来写」**：市场调研、打法推荐、选品分析、分析工具里的五项深度分析，表单上多了「AI 分析」选择，默认「跟随全局」（系统配置 → 智能体里选的那家，和以前一样），也可以指定一家；指定的那家用不了会照实报错，不会悄悄换成别家。ASIN 审计、广告搜索词诊断的「交给谁跑」里，「自动」改名为「跟随全局（当前：某某）」（单独给审计指定过的仍叫「自动」）。
- **竞品反查、Listing 改写可以用 Helium 10 或西柚的数据**：分析工具里这两项多了「数据源」选择，预估花费按所选那家的单位算（点 / 次额度 / 积分）。关键词竞争、流量异动、评论聚类要用 Sorftime 独有的数据（关键词趋势和首页商品、按天走势、评论原文），别的源在选项里灰掉并写明原因。
- **市场看板换成 Helium 10 / 西柚后，大部分卡片也有数了**：自动配置认得这两家的关键词趋势、拓展词、类目大盘（这个词下的商品）、大盘指标，西柚还有 ASIN 销量趋势；Helium 10 关键词补上建议出价，商品价格按美元显示（对方给的是美分），西柚的周搜索量折成月量。对方确实没有的那一项，卡片上写「没有接上『某某』这一项」和下一步，不再只是「—」。换源后「大盘热度」要先点一次「导入历史」，用这家的趋势回填过去一年。西柚的 ASIN 信息里没有类目排名和月销，Helium 10 没有 0–100 的竞争指数、也没有别家 ASIN 的销量走势，这几格会是空的。
- **全局智能体可以换**：系统配置 → 智能体 列出本机装了的 IvyeaAgent / Claude Code / Codex / Antigravity / Hermes，自动识别装没装、登没登录、能不能看图，选一个作为全局智能体（默认仍是 IvyeaAgent，发版包照旧自带它）。每一家都有「实测」按钮，当场让它答一句话、看一张图，失败会写清是没装、没登录还是额度问题，并给出下一步。
  - 换了之后，所有要用到 AI 的地方都跟着换：分析工具（市场调研、打法推荐、深度分析、ASIN 审计）、Listing 工作台、知识库对话、会话压缩、自动修复、连接中心、领星广告复核（默认改为「跟随全局」）。
  - **任务台也跟着换**：新开的任务由全局智能体来跑，流式出字、显示每一步工具调用、能停止、关掉页面不会打断（回来能看到结果）、可以接着聊。以前用 IvyeaAgent 开的会话，续聊时仍由 IvyeaAgent 接着跑；外部智能体开的会话在左栏标出是哪一家。
  - 外部智能体在任务台里的三档权限和 IvyeaAgent 一致：「只读」只能查数据、查知识库、用技能，不能碰本机文件；「审批放行」每次要改文件、跑命令前弹出审批卡（批准这一步 / 这一轮都批准 / 拒绝 / 拒绝并停止），手机上也会收到推送；「完全放行」直接做。
  - Claude Code 还支持任务台的提问卡（拿不准时把选项摆出来让你点）和跑着时插话（补的那句会并进正在跑的这一轮）。Codex、Antigravity、Hermes 的命令行接不上这几样：选「审批放行」时按只读跑并在回答开头说明，插话会自动排到下一轮发出。
  - 外部智能体的会话不支持「回到这里」（按轮回退），这个按钮在这类会话里不显示。
- **知识库、共享记忆、技能、数据源对所有智能体通用**：ops 把这些开成一个共享工具服务（MCP），一键写进各家智能体的配置。换智能体后不会丢失知识库和记忆，在 Claude Code、Codex 的终端里也能直接用。
- **看图跟着全局智能体走**：全局智能体本身能看图（比如 Claude Code）就直接由它看，不用再另外配看图接口；不能看图的（比如 Hermes）才用「看图模型」那一档。
- **Listing 工作台适配新规**：
  - 标题按 75 字符、商品要点（Item Highlights）按 125 字符检查。超长时只让 AI 改写超出的那几条一次，仍超长的会写进合规提示，不会悄悄截断。洞察、深度分析里原来按 200 字符判断标题的地方也统一改成 75。
  - **产品真值可以上传多张图**：每张图可以标角色（主图 / 角度 / 细节 / 包装 / 使用中 / 尺寸 / 其他）。生成每张分镜时，按镜头类型挑主图加一两张最相关的图一起参考；生图平台不接受多张参考图时，自动退回「主图 + 模板」重试。
  - **竞品拆解是真拆**：填竞品 ASIN 后，会抓取竞品页面上的原文标题、五点和主图，由程序统计结构（标题长度、小标题写法、共同用词），再由全局智能体拆出标题公式、共同打法和空白点，结果写进文案生成。抓不到、看不了图的会逐条说明原因。
- **关键词策略先读懂产品再挑词**：
  - 先读 Listing（标题、五点、描述、参数表）和买家评价，整理出规格、有什么、**没有什么**、卖给谁、用在哪、容易和哪些别的产品混，报告里单独一节「产品画像」。每条结论都核对过原文出处，找不到出处的会丢掉并列出来。
  - 每个候选词都对着产品核一遍：和「没有的功能」冲突的（比如产品不带 Wi-Fi 却搜 wifi trail camera）、在找别的产品的、在找配件的，不再推荐，冲突的直接进否定词；「non cellular trail camera」这类正好说中卖点的词会优先。报告里有「逐词核对」一节，写明每个词为什么不投。
  - 否定词自动选匹配方式：能用「否定词组」一条挡一片就用它；会误伤要投的词时（要投 non cellular trail camera 就不能否定词组 cellular）改成逐个「否定精准」。
  - 页面上可以选**数据源**和**由哪个智能体来分析**（默认跟随全局），也能选补充词源；没配好的照样列出来并写明缺什么。种子词模式可以贴产品规格和卖点，没有它就没法按产品属性筛词，页面会提示。
  - 推荐出价超过「售价 × 转化率 × 目标 ACoS」可承受线时，表里和批量表里显示同一个压线后的出价，并写明按推荐出价投主词需要把目标 ACoS 放到多少。

### 修复

- 图片翻译页的标题被裁掉上半截。
- 能力市场、经营分析、市场看板、我的店铺、知识库这几个带标签的页面：页头底线一直画到侧栏边上（别的页面是收在内容区里的），已对齐；手机上这几页的标题被裁掉上半截，也已修好。
- 手机上额度小标拖不动（只能跟着球走，球不在的页面就完全动不了）。

- 关键词策略的旧报告（9 列那版）里，长句子「出价依据」不折行，把「来源」挤成一字一行、一行几百像素高；长句子现在允许折行，中等长度的格子有最小宽度。
- 经营分析等页面在窄一点的窗口里，右上角的「全部店铺」会盖住「同步」按钮；图表区太高一屏放不下。现在工具栏按钮不会被压扁（放不下就先收成图标），图表区高度跟着窗口走。
- 朱墨主题：页头和侧栏之间有一道缝、选中的标签和下面的页面没连上、Windows 上滚动条两头有箭头；悬浮窗和任务台的输入框里多了一个黑色直角框。都已去掉。
- 自定义数据源撞了对方的限流（Helium 10 每分钟 60 次）不再直接报错：按对方要求等一会儿重试一次，并记住这个上限，之后自动排队。

- **市场看板用 Helium 10 时竞品卡片全是「—」**：自动配置把只有标题的那个接口选上了。现在会试前几个候选、留字段最多的那个（Helium 10 能取到价格、排名、小类排名、月销、评分、评论数、主图）。已经配好的源需要在「系统配置 → 数据源」重新点一次自动配置。
- **Listing 第一步采集不再「什么都没采到还显示完成」**：亚马逊页面被拦时，改从 Sorftime 补齐标题、五点和完整主图组（以前只补到一个标题）；只补亚马逊没拿到的部分。三条路都没拿到时任务会失败，并逐条写明原因（被反爬拦截 / 本机没装浏览器 / Sorftime 没有这个 ASIN），页面也会列出这次采集的经过。
- 任务台 / 悬浮球的模型位在「系统配置」里换了智能体或改了模型后**马上**跟着变，不用再发一条消息；刷新后也不再一律显示 IvyeaAgent 的主脑。外部智能体的模型位只读显示「谁 · 模型」，点它直达「系统配置 → 智能体」；以前在 IvyeaAgent 下逐轮选过的模型在外部智能体下不再被带上。没在 ops 里指定模型时，显示那家自己配置里的默认模型（Claude Code / Codex / Antigravity 的配置文件，只读）。
- **AI 分析产品图失败时不再静默**：原来看图出错会被吞掉，分析结果看着正常，其实根本没看图。现在会显示原因和用的是哪一档看图。
- 任务台关掉「跟进建议」后，每轮仍会多调一次模型生成建议，现已修复。
- 任务台往上翻看历史时偶尔被拽回底部，现已修复。
- **全局智能体换成别家后，新上传的知识进不了索引**：知识库在上传 / 保存后只在全局智能体是 IvyeaAgent 时才重建索引，换成 Claude Code、Codex 等之后，新加的知识卡在知识库对话里、经共享层都搜不到。现在不管全局选的是谁都会重建。
- **广告审计手动选 IvyeaAgent 或 Antigravity 会被拒绝**（提示「unknown runner」），现在五家都能选。
- ASIN 审计、广告审计用外部智能体（Claude Code / Codex / Antigravity / Hermes）跑时，进度会显示正在调用哪个工具，过程会和 IvyeaAgent 一样记录下来；「停止」对每一家都真的停掉。执行器用不了时，原因改为中文说明（没装、没登录还是服务没起来），手动选了某一家就只用它，不会悄悄换成别家。
- 知识库页头和「设置 → 知识引擎」写明现在由谁回答（「IvyeaAgent 内置知识库」或「全局智能体 某某」）。全局智能体不是 IvyeaAgent 时，不会再误报成「回退」。

## [v1.13.20] - 2026-12-09

发版包自带 IvyeaAgent v1.16.12。

### 修复

- **页面偶尔报「Failed to fetch dynamically imported module」、整页打不开**：现在会自动重试并刷新一次，绝大多数情况用户察觉不到；真断网时错误页的按钮改为「刷新页面」（原来的「重试」对这类错误不起作用）。另外更新版本后，开着的旧页面点开新板块不再报这个错 —— 构建会保留最近 3 天的旧文件。
- **页面加载变快，部署在海外服务器、从国内访问时最明显**：静态文件启用压缩并长期缓存，登录页首次打开从约 3.6MB 降到约 0.5MB，之后再打开基本不用重新下载。默认主题不再下载看不见的背景图。用 nginx 反代的部署需要按 `deploy/nginx` 模板补上 gzip 那几行。
- **Windows / macOS 上，多 agent 中心的文件管理可以读写系统目录**：原来只拦 Linux 的系统目录（`/etc`、`/usr` 等），装在 Windows 上时 `C:\Windows`、`C:\Program Files` 拦不住，macOS 上 `/etc`（实际是 `/private/etc`）、`/System` 也拦不住。现在三个平台的系统目录都会拒绝，新建项目、新建文件夹同样不能放进系统目录。程序自己所在的目录不受影响。另外 Linux 上原来按字符串开头判断，会把 `/binaries`、`/runner` 这类普通目录误当成系统目录，现已改正。

## [v1.13.19] - 2026-12-08

发版包自带 IvyeaAgent v1.16.12。

### 界面

- **新默认主题「常春藤·白」**：内容区和侧栏都是纯白，层次只靠细线和选中时的浅绿。原来的那套改名「常春藤·绿」保留，在主题里随时切回。只有一直用着原默认主题的浏览器会自动换过来（并提示可以换回去），自己选过别的主题的不受影响。
- **所有板块的顶部统一成一行、同一个高度**：标题和状态在左，标签在中间，日期 / 店铺 / 操作在右；这一行固定在顶部，其余内容整页滚动。以前有的板块整屏滚、有的固定三行、有的固定四行，光顶部就占掉约 200px。窗口窄时右侧先收紧（日期选择器只留「近 30 天」，按钮只留图标，悬停能看到文字），不再折成两行；手机上照旧折行且不固定。
- 经营分析的表格压缩：单元格上下留白和字号收小、商品图缩到 30px，一行约 45px，一屏能看到更多行。
- **店铺选择器按店分组**：首页、广告、经营分析、领星工具等处的店铺下拉按「卖家账号 → 站点」分组显示（接了多个领星账号时最外层再按账号分），多选时可以整组勾选。

- **整站视觉精修**（默认的常春藤主题）：
  - 正文从偏粗的字重改回常规；全站统一为 Inter 加思源黑体，数字用等宽数字，表单里不再混用系统字体和 Arial。
  - 按钮、输入框统一为三档尺寸和四种样式。主按钮禁用时改为灰色，不再是发白的绿色；确认框里的「删除」类按钮为红色。
  - 所有字符图标（✕ ▾ › → ▲▼ ★ ⚠ ✎）都换成统一的线性图标；国旗改用图片，Windows 上也能正常显示。
  - 选中态统一为浅绿底加深绿字；系统配置的「更多设置」合并成一张卡片；任务台输入框去掉多余的内框，聚焦时才显示绿色描边。
  - **悬浮窗（Ivyea Agent）重新设计**：
    - 电脑上窗口贴在右下角，可展开成宽版，页面照常可用。
    - 手机上改为从底部升起的面板，点遮罩可收起。
    - 输入框固定在底部，空白时给出常用场景。
    - 头部去掉「刷新」，新增「在任务台打开」，会带上当前会话。
    - 未连接时显示一条提示和「重试」。
    - 悬浮钮换成 Ivyea 标志，只在异常时显示状态点，打开窗口后自动隐藏。
  - 修复：经营分析在平板上能左右滑动。原因是「金额单位」旁边的说明浮层平时隐藏着，却仍把页面撑宽；现在浮层只在需要时出现，并自动避开屏幕边缘。
  - 收件箱里的原始报错（HTTP / JSON）改为单行浅色显示，悬停可以看全文。
  - 服务器监控：数字不再按颜色区分，状态改为中文，「停止」按钮改成红色危险样式。
  - 手机端：经营分析的指标改为两列网格，一屏看全（原来横向一排，最右一格被截断）；数据全为 0 时图表纵轴只标 0；「上一期」虚线图例修好；店铺表首列收窄，店名不再一字一行竖排；可以横滑的表格右边缘有渐隐提示，滑动时表头不再叠字。市场看板和我的店铺在手机上改为整页滚动（原来标题和标签页固定在上方，占掉约三分之一屏），电脑上不变。
  - 修复：市场调研和打法推荐右边缘漏出一条阴影；「工单」标签后面多出一个空红圆；能力市场的内容比标题多缩进一截；手机上「我的店铺 → 工单」的写操作开关把说明挤成一条竖线；登录页重新排版。
- **配色与图表重做**（默认的常春藤主题，参照 Helium 10 / HeliumOS）：
  - 整体底色从偏绿的灰改成暖白，文字和线条改成纯灰；品牌绿更鲜亮一些，图表和进度条使用更亮的一支绿。
  - 经营分析：销售额、订单、花费、毛利等每日数值改用柱状图，转化率、ACOS 等比率仍用折线；每类指标有固定颜色（销售绿、流量蓝、广告紫、退款橙）；亏损的天用红色柱向下画；左侧每个指标旁边加了迷你走势线；纵轴不再留出大段空白。
  - 经营分析总览的「按店铺」加了各店销售额的占比条。
  - 我的店铺、市场看板的关键词页：顶部指标卡加了图标，涨跌标和数字放在同一行。
  - 进度条（预算、库存可撑天数、服务器资源）改为按状态着色：正常绿、接近上限琥珀、超限红，底槽使用同色系浅色。
  - 选品报告的月度走势改为柱状图，旺季月份标成橙色。
  - 市场看板：搜索量蓝、销量绿；修复同一页多张图时绿线下面铺成蓝色渐变的问题。
  - 登录页在宽屏上新增左侧深绿色品牌区。
  - 经营分析总览顶部新增深绿色汇总条（销售额、比上一期、订单、毛利，以及按天的柱）。
  - 没有数据时，图表显示浅色占位柱并注明「这段时间的数值都是 0」，不再只是一片空白网格。
  - 指标卡、分析工具卡的图标块按类别上色；选中的指标格整块着色；手机上也显示迷你走势线。
  - 店铺和站点标识改为国旗：经营分析、我的店铺（广告、分店对比、利润）、促销、ASIN 详情、Listing 工作台、提醒条和亚马逊连接设置里，原来显示的「英国」「阿联」「AE」这类缩写都换成了国旗；国旗改为矢量图，新增阿联酋、沙特、印度、巴西、波兰、土耳其等站点。
  - 侧栏选中项加了一条亮绿竖条，标签页下划线和绿色标签也换成更亮的绿。
  - 文字更清楚：中文改用系统自带的字体（Windows 微软雅黑、Mac 苹方），Windows 上英文和数字改用 Segoe UI；不再下载 2MB 的中文网页字体，首次打开更快。灰色说明文字加深了一档。
  - 底色从暖灰换成近白，更清爽；经营分析、我的店铺、市场看板、分析工具等板块的顶部各有一抹淡色（绿 / 紫 / 蓝 / 橙）。
  - 侧栏改成浅薄荷底，和白色内容区分得开；选中项是浮起来的白卡加亮绿竖条，「新建任务」改为实心绿色按钮。（中间试过深墨绿侧栏，看实物太暗，已撤回。）
  - 登录页重新设计，改为亮色：浅薄荷底加柔光，左边是标语、四个功能标签和一组工作台示意小卡片（销售额柱、ACOS 环、站点国旗、任务完成），右边是白色表单卡；手机上只显示表单卡。
  - 经营分析总览顶部的汇总条从深墨绿改为浅薄荷底加亮绿柱子，现在全站没有深色区块了。
  - 经营分析在电脑上固定页头：标题、标签和日期筛选停在顶部，只有下面的内容滚动；手机上仍然整页滚动。
  - 指标数字和卡片标题改为加粗（Windows 的字体没有中间那档粗细，原来的 500 会显示成常规）；手机顶栏的菜单按钮从字符「☰」换成线性图标。

- **选品报告可以下载 HTML**：一个文件，浏览器直接打开就是和页面上同一份报告（结论、五维评分、走势图、价格带、利润表、交叉验证都在），不连外网，可以打印，手机上也能看。原来只有 Markdown / Excel / JSON。
- **修复整站精修带来的五处回退**（都是上一轮视觉精修误伤的）：
  - 系统配置的「更多设置」恢复成每项一张独立的卡（精修时被合回了一张大卡片）。
  - 库存、促销、关键词统计格里需要注意的数（断货、快断货、竞争指数、机会词等）重新着色。
  - 表格里的涨跌（绿 / 红）、负利润、AI 报告表格里交叉验证的「一致 / 有出入 / 差异大」重新着色。
  - 用户管理的「删除」恢复红字。
  - 服务器监控：资源仪表的数字跟随状态色；Token 表的总计、费用重新着色；模型和智能体排行恢复每项一种颜色。
- 修复：选品对比表里「踩到红线」那一格一直显示成黑色，现在是红色。

### 市场看板

- 修复：大盘的 TOP 榜重新分析后变成空榜。原因是 Sorftime 的 `category_report` 已经不再返回商品清单，现在改用 `category_products`（类目 Top100），每次分析从 2 点变为 10 点。
- TOP 榜显示商品主图。类目榜直接用接口返回的图；搜索排行的接口不带图，先用本地记过的图补，补不上的按 ASIN 查一次（每个 1 点），查到就记下来，同一个商品以后不再花点。
- BSR 列改为商品在当前细分类目里的排名（原来误取了大类排名）。
- 全站亚马逊商品缩略图改为按显示尺寸取小图（约 2KB，原来是 1500px 的原图，近 200KB）。
- 修复：Sorftime 在 2026 年改了几处接口，下面这些功能之前一直悄悄显示空数据或错数据，已全部改好：
  - **「按日拉类目销量」**：Sorftime 下线了单日快照接口，按钮点了什么也拉不到。现在改为按天取类目报告（每天约 2 点），监控的 ASIN 同时拉回每天的近 30 天销量（每个约 5 点）。数据最新到前天。
  - **大盘的类目总销量**：每日自动记录从 10 月起只记下了搜索量，类目销量和均价一直是空的；跟着上面 TOP 榜的修复已经恢复。
  - **「导入历史」**：ASIN 销量走势和关键词搜索量走势换了返回格式，导入时这两项一个点都拿不到；现在能拿到。
  - **关键词页**：搜索量迷你走势线和「趋势上升 / 下降」之前是按错的数画的；竞争指数一直是空的（机会象限、低竞争机会词、竞争预警因此也是空的）。Sorftime 不再提供搜索结果竞品数，竞争指数改为按首页坑位竞争算：首页每个位置平均有几个商品轮流占过，越多越激烈。
  - **ASIN 监控的商品图**：改为按 ASIN 直接取主图（1 点），取到后记在本地，以后不再花点。
  - ASIN 分析的评论之前取不到（接口要求必须带页码）。
  - Listing 文案的竞品数据：之前送给模型的前 3000 字几乎全是接口字段说明，真正的竞品数据被截掉了；现在只送标题、价格、月销、评分等关键字段。

### 关键词策略（新）

- 新板块「关键词策略」（侧栏 → 工具）：给你的 ASIN 或一个种子词，一次出完整的广告关键词方案，可以直接拿去建广告。
  - 自动判断市场定位：主关键词、价格段（你的价格比首页中位价贵还是便宜）、所处阶段（挑战者 / 追赶者 / 头部，按评论数对比首页），打法跟着阶段走。
  - 多个来源取词：Sorftime 的主词、拓展词、本品和竞品的流量词（竞品不填就自动取首页月销最高的 3 个），加上你配好的卖家精灵、Helium 10 等数据源，以及选定店铺近 7 天的真实搜索词。
  - 分成精准核心、词组、广泛长尾、品牌防守、竞品品牌词、竞品 ASIN 定投，总数最多 150 个；每个词写明搜索量、相关度、竞品首页覆盖和来源。
  - 否定词：店铺真实数据里高点击 0 单的词、免费 / 二手 / 教程这类意图不符的词，以及和产品完全不沾边的词。拼写变体（yogamat、matt）、相邻类目词（pilates）、配件词（yoga mat towel）、别的产品（yoga blocks）**不会被否掉**，单独列出来。
  - 出价：填了售价和目标 ACoS，就按「售价 × 转化率 × 目标 ACoS」算出每个词最多能出多少；推荐出价远超这条线的词，按这条线出价并标明「位置会靠后」。
  - 导出 Excel 时有一页「广告批量表」（广告活动、广告组、匹配方式、关键词、出价），可以直接整理后批量上传。
  - 和市场调研一样是后台任务：开始前显示预计扣点（约 8~12 点），可停止，切走不丢，有历史记录，可以「在任务台追问」。

### 市场调研 · 打法推荐 · 深度分析

用 Sorftime 时，三处报告都改成「数字由程序算、AI 只解读」的后台任务（选别家数据源时照旧）：

- **结论有规则可查**：每份报告开头是结论标签和判定规则（比如「≥2 个红灯：进入难度高」），表格里每个数标明来源（实测 / 你填的 / 估算）和算法，可以照着逐行手算。同一份数据跑两次，除「AI 解读」外每个数都一样。
- **后台跑**：开始前显示预计扣多少点，结束显示实扣；可以停止；中途切走不丢，回来自动接上进度，跑完留在历史里（新报告和以前的记录在同一个历史列表）。
- **下载**：每份报告都能下 HTML / Markdown / Excel / JSON。HTML 是一个文件，浏览器直接打开就是页面上那份（含图表），可以打印。
- **在任务台追问**：报告头部的按钮把整份报告作为附件带进任务台（只给这次对话用，不进知识库）。
- **市场调研**：关键词模式新增首页格局（品牌数、自营占比、新品占比、Top3 份额）、所在类目的价格带、排名门槛与坑位、长尾词；ASIN 模式新增按完整月判断的「在涨 / 平稳 / 在跌」、销量与价格走势、流量词、买家声音（注明评论的时间跨度，评论很旧时会提示）、变体。关键词模式约 28 点，ASIN 模式约 34 点。
- **打法推荐**：
  - 修复：售价写死美元。Sorftime 的金额一律是站点本币，现在售价、成本按所选站点的币种填和显示（日本站就是日元）。
  - 售价改为选填（不填按竞品现价或主流价格带的中位价）；成本只填「采购 + 头程」，佣金、FBA 费、退货由程序另算。
  - 单件利润表、盈亏平衡 ACoS、目标 ACoS、每个关键词的可承受 CPC 和建议出价、新品期日预算都由程序按公式算；主词 ACoS 按你的售价重算（数据源给的理论 ACoS 是按前三页平均售价算的，只作参考）。
  - 可以输竞品 ASIN，按它的售价、FBA 费和佣金比例来算。
  - 修复：站点没有转化率数据时（日本站等），结论按假设的 10% 转化率判成绿色「撑得起广告」却没说是假设，出价表又整张写「缺转化率」、日预算算不出来。现在三处统一按 10% 假设算，并处处标出：结论标「（估）」并改为黄色，出价表每行标「假设」，表格上方提示开广告后用真实转化率重算。
  - 修复：上架时间线在最近的旺季已经赶不上时，照样倒推出已经过去的下单日期。现在从今天开始往后排，对准下一个赶得上的旺季，并写明赶不上的那个旺季最晚要哪天下单。
- **深度分析五个工具**：
  - 关键词竞争：首页格局、坑位、评论门槛、长尾词；填了自己的 ASIN 会看它在这个词下排第几。原来表格里「竞争度」「排名」「流量占比」三列读的字段数据源根本没有，永远是「-」。新增搜索量走势，判断口径和市场调研一致（约 9 点）。
  - 竞品反查：它的流量词里哪些自然位强、哪些靠广告撑、哪些搜索量大它却没排上（你的机会）。
  - 流量异动：改用按天的销量、价格、子类排名，对比近 7 天 / 近 30 天，逐条规则排查原因（前一段冲高、涨价、疑似断货、大盘在缩、大词自然位、排名下滑），并标出跌得最多的那一段。原来只看月销量。
  - 评论聚类：AI 只给每条评论打主题标签，各主题的条数、占比、平均星级由程序数。
  - Listing 改写：按字段（标题 / 五点 / 描述）、四种风格改写，程序校验字数和高搜索量词覆盖，丢了原来覆盖的词会标出来让人工看。描述按 2000 字符校验；改写稿里出现原始资料（标题、五点、描述、属性）里没有的数字（尺寸、重量、数量等）会列出来提示人工核对，避免 AI 编造参数。
- 修复：出错提示写成「SIF MCP 调用失败」，实际是 Sorftime。
- 连不上 Sorftime（网络或对方服务超时）时照实说「连不上，稍后重试」，不再误报成「没有这个词的数据，换个说法试试」。
- 以下是生产环境逐份报告实跑、对照手算后修的：
  - 修复：Sorftime 的「3 / 6 / 12 个月复合增长率」实际是最新一个月比 2 / 5 / 11 个月前那一个月（单月对单月），不是趋势。原来当成趋势用，年搜索量逐年在涨的词也会被判成「在缩」。现在这三个数改叫「最新月比 2 / 5 / 11 个月前」，只作参考；「趋势」只看近 3 个月比去年同期（用月度搜索量算），没有去年同期数据时写「没有去年同期数据」，不再拿单月数顶替。市场调研和关键词竞争对同一个词现在给出相同的红绿灯。
  - 修复：搜索结果表里「占前 100 销量」一列，实际是这 20 个商品之间的占比，改名为「占这 20 个的销量」。
  - 修复：价格为 0 的商品（数据源表示没有价格）显示成 0，并被算进均价和价格带；现在显示「—」，不参与计算。选品分析同样修了。
  - 修复：月度数据中间有断档（日本站常见，比如 2022 年后空了两年多）或不满 24 个月时，旺季判断会把断档前后拼在一起，判出不存在的旺季。现在只用最近一段连续数据，不够 24 个月就不判，并写明原因（选品分析、打法推荐同样适用）。
  - 修复：预计扣点把流量异动、ASIN 模式用到的按天 / 按月走势按 5 点算，实测每次 10 点，开始前的预计偏低。
- 自动化的市场周报：CPC 按站点币种标注（原来一律写成美元），增长率改叫「比 2 个月前 / 比 11 个月前」。
- 日本站金额不再带两位小数（原来是「2,980.00 JPY」「CPC 62.00」，日元没有辅币）：市场调研、打法推荐、深度分析、选品分析（含对比表和导出）都改为按币种定小数位，其他币种照旧两位。

### 分析工具

- **ASIN 审计、广告搜索词审计可以停止**：运行中进度条右边有「停止」。停止会让执行器真的停下（ASIN 审计会通知智能体结束本轮，不只是断开连接），不再继续调用付费数据源；已经扣的点不退。停止后显示为灰色提示，不算失败。
- 修复：审计报告结尾的结构化结果里，只要有一处中文用了英文双引号（如 `"厚"`），整块结果就被丢掉，Excel、HTML、交付物都下载不了，只剩 Markdown。现在会先修好这类常见格式问题再解析，修不好才放弃。结构化结果后面的正文（比如「需要你拍板的点」）也不再被截掉。市场调研等报告的 AI 解读用的是同一套解析。
- ASIN 审计和广告搜索词审计的任务数据从 `~/.hermes/ivyea-ops-data/` 挪到数据目录（`data/amazon-audits`、`data/ad-audits`），和其余数据放在一起，备份只需一处。首次启动时把旧目录里的历史复制过去，旧目录原样保留。

- **新增「选品分析」**（分析工具页，ASIN 审计下面）。按一套固定的选品 SOP 走：
  - **找机会**：输品类词、大类，或用「条件海选」（自带稳健入门 / 新品友好 / 大盘资金型三套预设），也可以输一个竞品 ASIN 反查它所在的细分市场。出一张机会池，按机会分排序，踩红线的直接标红。每页 1 点。
  - **深度评估**：勾 1~3 个细分市场，后台逐步跑市场体检、竞争格局、需求与流量、买家痛点、利润测算、专利风险、交叉验证，最后给五维评分和结论（值得立项 / 谨慎 / 不建议 / 数据不足）。可以切走，跑完留在记录里。
  - 报告里每个分数都能展开看依据和规则；利润表每一行标明是实测、估算还是你填的；三档月销、首批备货资金和回本月数一起算好。
  - 售价、采购价、头程、红线等在「高级」里改，不改就按数据自动推。开始前写明预计扣多少点。
  - 可以导出 Markdown / Excel / JSON，最多勾 3 份报告并排对比。
  - AI 解读只引用算好的数字；主脑不在线时，评分和数据照样完整。
  - 需要 Sorftime Key。配了卖家精灵等其他数据源时，主关键词会自动交叉验证。

- 修复：选品分析「从 ASIN 开始」和市场调研 ASIN 模式落到了上级大类。Sorftime 给的类目从大类排到细类，原来取了第一个（最粗的），现在取最后一个。
- 修复：选品分析「按大类找」输入大类名（比如 Kitchen & Dining）时一个结果都没有。Sorftime 这个接口只认类目树里的标识，传名称不报错、只返回空；现在先把名称换成标识，名称对不上时列出所有可选的大类。

### 系统配置

- **新增「数据源接口健康」**（系统配置 → 连接 → 市场数据）。Sorftime 改接口时，以前要等到某个面板空了很久才被发现，现在会第一时间提醒：
  - 每天自动比对一次 Sorftime 的接口清单，看我们用到的接口还在不在、参数还认不认、有没有新增必填参数。不花点。
  - 「金丝雀」：每周用你自己监控的关键词、ASIN 和类目真调一遍十几个接口，检查返回里该有的数据是不是都读得出来。每次约 35 点，**默认关**，可以在这里打开，也可以手动跑一次。
  - 各板块平时用的时候，如果接口回了数据却读不出东西，也会记一笔；之后读得出来了就自动消失。
  - 发现问题时，连接卡上会显示「接口变了 N 处」，收件箱出一条提醒（写明影响哪些板块），并按「数据源连不上或接口变了」这个通知事件推送一次（同一个问题 24 小时内只推一次）。这个事件原来叫「数据源连接失败」，已经勾选过它的不用重新设置。

### 市场数据

- 修复：英国站（UK）的市场调研和选品一直取不到 Sorftime 数据（对方只认 GB），现在自动转换。
- **填了 Key 自动接好**：自动配置修了几处让它「看着配了、实际用不了」的问题——
  - 对方要求数组参数（比如 `asins`、`keywords`）时按数组传。以前传成字符串直接被拒，西柚的 ASIN 卡片、关键词卡片就是这样漏掉的，市场看板用不了。
  - 不再拿关键词去填「类目 ID」。以前会把一个单次扣 5 点、最长等 5 分钟的类目洞察工具排进调研流程，每次调研白跑。
  - 认得更多字段写法（`stars`、`ratings`、`bigPicUrl`、`costPerClick.value`、`competitiveDifficulty` 等）；对方给周搜索量时自动 ×52/12 换成月搜索量，交叉验证时不会因为口径不同被判成「差异大」。
  - 调研流程按相关度挑工具，每一步真调一次，调不通的不收；查额度、翻译这类工具不再排进去。
  - 样例 ASIN 在对方库里查不到时换一个再试。
  - 数据源调通了但库里没有这个 ASIN / 关键词时，卡片上写明「查不到」，不再给一张全空、不说原因的卡。
  - 已经添加过的自定义数据源，到「系统配置 → 自定义数据源」点一次「自动配置」就会按新规则重配。
- **SIF 填了 Key 就自动接成数据源**：保存 Key 后在后台自动配置（一两分钟），能接的板块（市场看板 / 调研 / 打法）自动出现在数据源下拉里；清空 Key 就撤掉。
- **Helium 10 预选项**：「其他数据源 → 添加数据源」里点「Helium 10」，端点和认证方式自动填好。Helium 10 的官方 MCP 不发密钥，改为点「用 Helium 10 账号登录」授权（需要 Diamond 及以上套餐），登录状态会自动续期；之后照常点「自动配置」。
- 自定义数据源的认证方式新增「账号登录授权（OAuth）」：别的要求账号登录的 MCP 数据源也能接。

### 领星

- **写操作开关打开时可以选开多久**：开 2 小时（默认）/ 开到今天 24 点 / 一直开着直到手动关。
- 开关到期后配置里也一起改回「关」。以前只在判断时当成关，配置里一直写着「开」，看着像开着、写操作却被拦。
- **接多个领星账号（真正的多店铺）**：另一家公司或品牌自己的领星，到「系统配置 → 领星 → 更多领星账号」添加（名字 + AppId + AppSecret，保存时当场测一次连接）。所有板块的店铺合在一起，选择器按账号分组；某个账号连不上不影响别的账号，连接卡上会写明是哪个账号。一次写操作不能同时改两个账号的店铺。只用一个领星账号的不需要做任何设置，和以前完全一样。

### 任务台（IvyeaOps Agent）

- 能直接在对话里问这三类问题，数字都由程序算，Agent 只负责解读：
  - 「毛利率为什么降了 / 涨了」：按经营分析的数据，把本期和上一期的毛利率变化逐个 ASIN 拆开——是某些品自己赚得少了，还是卖得多的换成了低毛利的品——列出拖累和拉动最多的 ASIN、店铺，以及同期广告占比、退款率、促销、客单价的变化。
  - 「该竞价哪些关键词」：跑一份关键词策略。
  - 「这个产品值不值得做」：按选品 SOP 评估所在类目（市场、竞争、需求、利润、风险五维和红线），给结论、单件利润、三档月销下的月利润、首批资金和回本月数。专利检索要多扣 60 点，默认不查，明确要再查。
  - 后两件跑得久，最多等 4 分钟；没跑完会给一个任务编号，再问一次就接着取结果，不会重复扣点。

## [v1.13.18] - 2026-12-01

安装包内置 IvyeaAgent v1.16.11（当前最新版）。

### 市场数据

- **市场看板的监控清单跨数据源共享**：竞品 / 自有 ASIN、关键词、大盘词在哪个数据源下加的都算，切换数据源不用重新加；
  各家取到的数据仍分开存。删一次所有数据源下一起删。自动化的类目扫描也能扫到在卖家精灵下加的词和 ASIN。
- 数据源下拉写清楚用不了的原因：没填 Key 的内置源灰掉并说去哪填；SIF 不再写「即将支持」，照实说还没接入取数（填了 Key 只给任务台的 Agent 用）；
  自定义数据源说明缺哪项能力（比如没接市场看板缺「ASIN 卡片」）。
- 自定义数据源的名字在看板各处写对（以前除卖家精灵外一律显示成 Sorftime）。
- **多源交叉验证**：市场调研和打法推荐在配了两家以上数据源时，点「生成」可以选「交叉验证」。每家按统一口径取一遍核心指标，
  报告开头一张对比表（一致 / 有出入 / 差异大直接上色），写报告的 AI 被要求对差异大的指标把各家数都列出来。只配一家时界面和以前一样。
- 系统状态里加上卖家精灵的配置状态。

### 界面

- 页头右上角的下拉（站点、数据源）在靠右时不再伸出窗口被裁掉：打开时量一下，超出就改成靠右对齐。
- 右下角的 Agent 圆标能拖到屏幕边上：以前按 52px 算边界，样式早已改成 40px，右边永远差一截。

### 系统配置

- **系统状态重排**：一行一项（名称 · 状态 · 完整说明 · 按钮），分「核心服务 / 外部 Agent」两组；以前三列挤在一起，按钮被切成「重装/修」、
  说明被截断。「一键全部自检」并进同一块，结果列在下面。没装的外部 Agent、没配的第二家数据源显示为灰色「未安装 / 未配置」，不再一律红叉。

### Listing 工作台

- 生图接口连不上或拒绝时说清原因和去哪修（Key 不对 / 余额不足 / 地址要写到 /v1 …），不再冒出英文原文 `All connection attempts failed`。
- 主脑不可用时 AI 分析的兜底说明写明「这不是 AI 分析」，去掉过时的 Hermes / Codex 字样。
- 步骤条多一个「未完成」：已经采集、只差分析的项目不再显示「待开始」。
- 产品真值缩略图加载不出来时显示一句话，不再是破图图标；说明文字不再被截断。

## [v1.13.17] - 2026-12-01

安装包内置 IvyeaAgent v1.16.11（当前最新版）。

### 我的店铺

- **广告、促销页滚不动**：这两个标签被当成「自己会滚动」跳过了滚动容器，组件重做后早就不会自己滚了。现在每个标签都能滚到底。
- 我的店铺、市场看板、图片翻译的滚动区铺到窗口底部：以前下沿离窗口底还有一截空白，内容在那里像被截断。标签栏下面的空白也收紧了。
- 工单详情分出层次：改成什么用品牌色、原值退成灰色，并标出涨跌幅；否定词用红色标签和加词区分；护栏和三重复核的结论直接写在标题旁，复核卡顶上一道结论色，风险分按高低着色。
- 护栏检查项显示中文（以前是 `store_scope`、`negativeExact` 这类代号）。改预算 / 改状态的工单不再显示成「开启 · 预算 $30 → 预算 → $25.5」。
- **修复：调预算抽屉里三位复核人永远显示「否决」**——读错了字段名，名字也成了「复核 1/2/3」、理由是空的。
- 库存、促销、关键词的统计格：需要注意的数（断货、快断货、24 小时内结束、预算快用完……）自己着色并铺一层淡底；可售为 0 标红，可撑天数跟着进度条变色，亚马逊的英文建议翻成中文。
- TACoS 高于毛利率时标橙（广告在吃利润）；分店对比里 ACOS 低于目标标绿，和活动表一致。

### 其它

- 市场看板异动条的涨跌箭头着色；收件箱里回复时限按剩余时间标红 / 标橙，「草稿已写好」标绿。
- ASIN 详情：「最近的变化」按指标判断变好变坏着色（排名数字变大算变差）；「我的库存与利润」里毛利和毛利率叠在一起的排版修好。

### 系统配置

- 每一项一张独立的卡，展开的那张标题栏带一层浅底；对话框正文铺底色，不再连成一整张大卡片。
- 「保存」挪到每张卡底部，和「测试连通」放在同一行；提示文字放到输入框下面，两栏输入框对齐。
- 对话框里的「测试」按钮原来没有边框、看着像一行字，现在和全站按钮一个样子；服务商选择器和模型清单按钮也改成输入框的样子。
- 看图模型不再重复一遍标题；API Key 一栏不再显示 `SILICONFLOW_API_KEY` 这类变量名。

## [v1.13.16] - 2026-12-01

安装包内置 IvyeaAgent v1.16.11（当前最新版）。

### 自动化

- **每个环节都有结论**：左边一行直接写这次的结果（有事 / 没事 / 没数据 / 没跑成），右边是完整报告：
  依据、连续几次、上次有这次没了的、能点的动作。原来只显示前 300 字，看不到结论。
- 取数、计算、判断阈值改由程序做，AI 只看算好的数。类目机会扫描从 5 分钟降到十几秒。
- 能立即跑、停止、改时间和阈值、静音某一条；有新的事才推送通知（默认关，在「通知与 AI 预算」打开）。
- 「没数据」不再写成「没问题」，领星取数失败不再当成没数据。否词清理能正常跑了。
- 广告看板预热不再每 30 分钟重拉两周历史，大幅减少领星接口调用。
- 启用过、又改过提示词的旧环节照你改的跑。
- 领星周报按你选的星期和时刻准时跑：以前选周日会变成周一、几点几分只认整点、0 点会变成 9 点。

### 任务台

- 输入框下的工作区、档位、模型弹窗和「全部工具」弹窗全部重新设计：键盘可操作，手机上是底部抽屉。
- 侧栏收起时点「全部工具」，弹窗在图标旁边展开。
- 主脑没连上时直接说明原因和去哪修，不再悄悄换成没有工具的备用通道。

### 系统配置

- **模型只剩三项：主脑、看图、生图。** 去掉全局兜底、文本和视觉的降级链、OpenAI 视觉 Key、DeepSeek 专用 Key、
  Apimart 默认生图、Hermes 主模型和兜底模型。以前配过的账号升级时自动搬到对应的项，照常能用。
- **Listing 出图和图片翻译现在真的用你填的生图接口**（以前写死走 Apimart 和 gpt-image-2），同步返回图片的平台也支持。
- 领星复核的模型连不上时，那一位按不通过处理，不再换成别的模型顶替。
- 外部 CLI 和用量监控的路径合并成一处「路径」，全部可留空自动查找；去掉没有用处的「仪表盘地址」。

### 外部智能体

- 首屏直接看到每一家能不能用、什么版本、差什么，没装的给「安装」，没登录的给「登录」。
- 只列真正接入的四家；Cursor / Gemini / OpenCode / Antigravity 没有驱动，发消息不会有回应，已去掉。
- 修好：页面里点「登录」打不开终端；会话里换模型显示已切换但没生效；Codex 装了就显示已登录、Hermes 永远显示已安装；
  浅色主题下状态卡看不清；⌘K 同时弹出两个搜索框。
- MCP 清单改为读真实配置（只读，密钥不显示），去掉点了没用的添加按钮、插件页和 GitHub 导入；添加文件夹一步完成。

## [v1.13.15] - 2026-11-30

### 任务台

- **工作台几乎所有功能都能直接在任务台里说一句话办**：经营分析、库存利润、领星、驾驶舱、市场看板、买家来信、
  图片翻译、知识库、定时任务、自动化、收件箱、技能、能力市场、连接状态、使用手册……可调用的功能从 46 个增加到
  245 个接口能力。密钥、用户权限、领星写总开关、清空历史、启停服务等 17 项不开放，会告诉你去哪个页面操作。
- **按你本人的权限执行**：页面上没权限的，对话里一样没有。以后板块加新功能，任务台自动跟上。
- **大结果不再截断**：放不下的存起来翻页看，不会拿半份数据下结论。长报告不再因为超过 5 分钟断线丢结果。
- **定时任务能用工作台的数据了**（只读和出报告，不改数据）。
- 普通用户在对话里也能用市场看板、收件箱、ASIN 详情。
- **结果直接画成表和图**：库存、利润、经营数据、监控等查完就是一张表，能比大小、看趋势的可切成图。
- **「回到这里」**：每句话旁边可以回到它之前，Agent 在那之后改过的文件一起恢复，动手前先列给你看。
- **网页搜索可换**：系统配置里填一个密钥（博查、Tavily、Brave、Serper）自动识别，也支持自建 SearXNG。

### 安全

- **只读档真的只读**：改数据、改广告的操作由服务端按档位拦截，不再依赖 Agent 自觉。
- **改广告、发邮件、安装外部技能这类对外动作，在「完全放行」档也逐条确认**；批准只对那一次、那组参数有效。
- 通用调用接口（`/ops-tools/call`）不再能执行发邮件、改广告这类对外动作。
- 「领星写入总开关」不再能从对话里打开。
- 日志不再记下领星的访问令牌和签名。

### 修复

- **模型报错时任务台看得到原因了**：以前只剩一个空气泡，现在写明是哪一类问题、下一步做什么。
- **只配了 IvyeaAgent 主脑的用户，从任务台也能出市场报告、打法、深度分析了**；以前一律报「文本 AI 均不可用」。
- 从任务台改广告时，新预算 / 新竞价 / 启停状态没有带进工单。
- 「Skill 工具列表」一调就报错。
- 换了领星 AppId / AppSecret 之后还在用旧账号的令牌。
- 连接中心的 AI 模型卡：主脑实际用不了时不再显示正常，会说明原因和下一步。

## [v1.13.14] - 2026-11-29

### 市场看板

- **关键词、竞品、自有 ASIN 三页能上下滚动了**：以前只有「大盘」能滚，另外三页超出一屏的内容直接被截掉。
- **竞品 / 自有 ASIN 改成带商品图的列表**：一行一个商品，第一列是商品图、标题、ASIN、品牌，后面价格、类目排名、月销、评分、评论、变体各占一列、竖着对齐，变化标在数字下面。手机上每个商品一块。
- **类目排名和商品图终于有数了**：Sorftime 返回的类目是结构化格式，以前按文本去解析，排名一律显示「—」；商品详情接口本身不带图，现在第一次刷新时按标题补查一次、只认 ASIN 对得上的那条取主图，之后直接用缓存，不重复耗额度。
- **异动压成一行**：每条一个胶囊，放不下就横向滑，不再占掉两行高度。


### 系统配置改成连接中心（见 ADR-0043）

- **首屏是一排连接卡**：AI 模型、领星、亚马逊官方 API、市场数据、飞书。每张卡写明连没连上、连上的是什么、什么时候查的；出错时写明是哪一类（凭证错误 / 网络不通 / 权限不足 / 余额不足 / 被限流 / 模型名不对）和下一步怎么做，不再只有一句「失败」。
- **每张卡只问两三项**：比如领星只要 AppID + AppSecret，AI 模型只要厂商 + Key（模型按厂商给默认值）。点「连接」会保存并真查一次——模型真回一句话、领星真读一次店铺列表。领星连上后如果数据开关还关着，会顺手打开（只读，写操作仍然关着）。
- **其余设置收成一行一行的折叠项**：视觉模型、图片生成、通知、外观、用户管理等在「更多设置」，Hermes、Kiro 这类旧兼容项在最下面的「旧兼容与运维」。原来一整页 57 个输入项，现在首屏只有卡片。
- **一份表单**：领星凭据不再在「我的店铺 → 领星工具 → 配置」和系统配置各填一遍，两处是同一个表单；首启向导的「连接」一步也是同一套卡片（Sorftime 并进了「市场数据」卡）。
- 所有已有配置原样保留，升级后不用重填任何东西。
- 首启向导的主按钮文字改成白色（原来绿底黑字看不清）。

### 「定时任务」升级为「自动化」（见 ADR-0045）

- **按业务线看 AI 在干哪些活**：选品调研、上架、广告、库存补货、售后客服、采购发货（未接入）。每项一张卡，写着状态、近 7 天完成多少、几条在等你、最近几点跑的；页头是「正在跑 / 今日完成 / 待人工」三个数和一排连接状态点。
- **状态统一成五个词**：正常 / 试运行 / 未启用 / 已停用 / 异常；异常的卡片直接写原因，前置连接没连时写明先连什么。
- **新增五个环节**：每日类目机会扫描、关键词趋势周报、自有 Listing 变动监控、补货建议（都是只读报告），以及**否词周清理**——规则引擎每周找出点击够多却 0 单的词，建成领星否词工单。
- **否词周清理先试运行**：启用后工单停在「待确认」等你点；手动升到「正常」后自动确认，但仍受领星执行档位约束（「逐项确认」档时照样等你点）。领星写白名单为空时直接提示，不白跑。
- 原来的定时任务都在：模板建的显示成对应环节，自己写的在「自定义任务」那条线。老地址 `/schedules` 自动跳到新页面。
- 广告、上架、售后三条线标题旁显示近 7 天的漏斗（如「巡检 → 建议 → 待确认工单 → 已执行」）。

### 买家来信（见 ADR-0044）

- **接上店铺邮箱，买家消息不再漏回**：系统配置里的「邮箱」卡只填邮箱地址和授权码，收发服务器自动识别（QQ、163、Gmail、腾讯 / 阿里 / 网易企业邮等；企业邮箱按域名的 MX 记录认）。微软邮箱（Outlook / Hotmail / 365）这一版还不支持，识别到会直接说明。
- **只处理亚马逊发来的邮件**：买家消息和亚马逊通知会被收进来；其他邮件只记数量，不读正文、不保存。收信是只读的，不会把邮件标成已读。
- **自动分类、起草，人点发送**：买家消息按退换货 / 物流 / 产品问题 / 差评风险 / 发票分类，标出离 24 小时回复期限还剩多久；AI 起草回复（用买家的语言），你改好点「发送」才会发出，发送前会再确认一次。
- 没回的买家消息出现在收件箱「需要你处理」里，点开就能看原话、改草稿、发送；草稿写好的同时列在「待审批」。账号健康、停用这类高风险的亚马逊通知也会进收件箱。
- 用户管理里新增可授予的板块「买家来信」，「客服」「运营主管」岗位预设默认带上。
- 诊断包里的邮箱地址会脱敏（只留首字母和域名）。

### 修复

- 知识库「页面」里的预览现在会渲染 Markdown（标题、列表、表格），不再把源码原样再显示一遍；开头的 frontmatter 不进预览。
- Listing 视觉套图：右栏「我已核对产品一致性」勾选框排版散开（勾、图标、文字各占一行、文字被截断）；成图上的「已核对」角标看不清。

### 文档

- README 和使用手册的截图、功能表换成新界面：补上经营分析、我的店铺、收件箱，去掉已下线的头程比价和资讯。

## [v1.13.13] - 2026-11-29

### 修复（本轮最后几项）

- **服务器监控的「Token 使用量」打开就出来**，不用再等十几秒。以前每次刷新都把本机所有智能体的会话记录（Claude Code 一项就 2G 多）从头解析一遍；现在每个文件只读新写入的部分，服务启动后在后台先读一遍。数据没到时先显示占位，不再整块消失。
- **服务器终端铺满内容区**：上一版统一排版时给终端页也套上了大边距和最大宽度，窗口只占中间一块、底部「复制模式 / 粘贴」被挤出屏幕。现在四周只留 12px，标题栏、连接状态、终端画面和底部按钮是一个完整面板；桌面终端字号 12 → 13。
- **手机端逐页检查**：长报错不再把页面撑宽、分段标签过多时可横向滑动、页头标题不再从中间断开、走势图日期不再叠在一起；终端顶部状态显示「运行中」而不是英文；屏幕左边缘那道灰色阴影（收起的侧栏留下的）去掉了。

### 常春藤配色调整（见 ADR-0042）

- 内容区改成中性浅灰底，侧栏和卡片纯白，正文接近纯黑：底、卡、字三层不再糊在一起。
- 品牌绿换成更清亮的常春藤绿（#188042），按钮、选中态、图表跟着变。
- 所有次要按钮、下拉、分段控件都有白底和细边，不再像贴在背景上的文字；表格和卡片少画了几条线。
- 剩下几块也按新骨架重排：领星工具弹窗（数据浏览 / 审计 / 配置）、知识库治理中心和记忆、技能管理（文件 / 回收站）、Listing 视觉套图。
- 修复：技能回收站在接口返回异常时整页报错；视觉套图的策略分数看不见。

### 全站精装重排（界面规范 v3，见 ADR-0041）

参考 Helium 10 的版面手法，把每个板块按同一套骨架重新排了一遍：页头（标题 + 一句状态 + 操作）→ 标签 → 工具行 → 内容卡片。

- **经营分析**：KPI 和走势合成一块「指标面板」，左边点哪个指标，右边就画哪个，叠上一期虚线；日期改成一个下拉（预设 + 自定义 + 对比上一期）；拉动 / 拖累最多的商品带缩略图和变化条。
- **我的店铺**：广告异常从红色小胶囊改成建议卡，写明影响多大，有建议的可直接「按建议调整」；库存顶部是可点的筛选格（断货 / 快断货 / 冗余 / 需补货），可撑天数带占比条；促销倒计时按紧急程度着色；工单改成左列表右详情，写操作开关单独一张卡，三道关卡一目了然；优化建议的规则引擎和 AI 分析各有引导和空状态。
- **市场看板**：关键词改成表格（带竞争度条和走势迷你图），拓展词在行下展开；竞品 / 自有 ASIN 卡片带图、带按含义着色的涨跌；类目快照收进一张卡。
- **ASIN 详情**：顶部商品名片，走势用指标面板。
- **收件箱、待审批、定时任务、能力市场、分析工具、知识库、Listing 工作台（步骤条）、市场调研 / 打法推荐（大搜索卡）、图片翻译、服务器监控、系统配置、用户管理、404** 全部按新骨架重排。
- 字号收成 12 / 13 / 14 / 15 / 16 / 18 / 22 / 24 八档，数字统一用等宽数字；图表纵轴写法统一、曲线不再冲出 0 以下。
- 修复：「一句话生成 Skill」等处的多行输入框被压成一行；深色主题主按钮白字看不清；接口缺字段时竞品卡片和拓展词会整页报错；在「我的店铺」里点「怎么修 / 去配置领星」打不开配置对话框。

### 界面规范 v2（见 ADR-0040，规范正文 docs/design-system.md）

- **所有板块按同一套规范重新排版。** 全站字号从 17 种收成 6 种（12 / 13 / 14 / 16 / 20 / 24），
  圆角从 11 种收成 3 种，字重只留 400 / 500 / 600。
- **纸底白卡**：内容区是浅纸色，每个区块是一张白卡片、标题在卡片顶部；卡片里不再嵌灰底小卡片。
  一组同类条目（技能卡、模板卡）不再外套卡片。
- **按钮、输入框、下拉、筛选芯片、徽标、表格**各只有一种样子；KPI 统一成「一张卡片等分成格」。
- **颜色只表达状态**：去掉了随手染色的大数字（服务器监控的 Token 统计、知识库指标）和彩色顶边 /
  竖条；状态改用小圆点和浅底徽标。
- **图表**：不再有双 Y 轴（大盘流量、经营分析里量纲不同的两个指标改为并排两张小图）；
  配色换成经过色盲可区分校验的四色，上一期用灰色虚线；坐标文字统一 12px。
- 字符图标（⊕ ⊗ ⚡ ◎ 等）换成统一的线性图标。

### 新增：经营分析（见 ADR-0039）

- **新板块「经营分析」**（侧栏「运营」第一项，仅管理员）：生意整体怎么样、为什么。
  - **总览**：销售额、订单、客单价、转化率、广告花费、TACoS、订单毛利、毛利率，每项和上一期比；
    每日走势（可叠加上一期）；拉动最多 / 拖累最多的 ASIN；按店铺拆分。
  - **销售与流量**：Sessions、PV、转化率、Buybox、退款率。
  - **广告**：花费、广告销售额、ACOS、TACoS、ROAS、CPC、点击率、广告订单占比。
  - **利润**：订单毛利与结算毛利并列，亏钱的 ASIN 排在最前。
  - **明细**：按 ASIN / 父 ASIN / 店铺，任意列排序，导出 CSV（Excel 直接打开不乱码）。
  - 时间可选近 7 / 30 / 90 天、本月、上月、自定义；可按店铺筛选。金额统一折算成人民币（可改美元）。
- 数据来自领星「产品表现」，按天存到本机，看报表不再调用领星。**同步默认关**，在页面上点
  「开启自动同步」；这个接口的调用配额是整个领星账号共享的。
- Agent 新增只读工具「经营分析查询」，任务台里可以直接问「上个月哪个店下滑最多」。
- ASIN 详情页可以跳到经营分析看这个 ASIN 的趋势。

### 新增（见 ADR-0038）

- **ASIN 详情页**（`/asin/<ASIN>`）：价格、排名、月销、评分、评论数，近期走势和变化记录，
  我的库存与利润，相关的 Listing 项目、分析报告和深度审计，全在一页。市场看板的 ASIN 卡片、
  异动条、利润和库存表里的 ASIN 都能点进来。打开这页不消耗 Sorftime / 领星的调用次数。
- **收件箱**：Agent 等你确认的操作、领星工单、数据源连接失败、ASIN 异动、定时任务的结果
  收到一处，侧栏带未读数。
- **我的店铺 · 利润**：按 ASIN 看近 1~7 天的销售额、广告花费、毛利、毛利率、TACoS，
  按店铺币种显示、不跨币种相加，一眼看到哪些 ASIN 在亏钱。
- **我的店铺 · 库存**：断货、快断货、冗余 / 长库龄，按「补到能撑多少天」估算补货量，
  下月预估仓储费。领星连不上时显示最近一次的数据并写明日期和原因。
- **全局搜索**：<kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>K</kbd> 不只搜板块，ASIN、监控的关键词、
  Listing 项目、任务台会话、技能都能直接搜到；输入一个 ASIN 可以直接打开它的详情页。
- **定时任务模板**：每日广告巡检、每日库存预警、每周类目周报，点「启用」就能用。
- **数据源连接失败会推送通知**（飞书 / 钉钉 / 企业微信 / Slack，用你已配好的 webhook），
  同一个错误只推一次。
- Agent 新增两个只读工具：店铺库存与补货、店铺 ASIN 利润。
- 我的店铺的「优化建议」并进「广告」标签（看板 / 优化建议两段），页面保持五个标签。

### 视觉（见 ADR-0037）

- **新默认主题「常春藤」**：和 ivyea.com 全系列站点同一套纸、墨与常春藤绿。原来停在
  默认主题（琉璃·浅）上的会自动换过来，手动选过其他主题的不受影响，随时可在左下角换回。
- **所有页面的标题统一到同一位置和字号**；市场看板、待审批、图片翻译不再各用一套页头。
- **删掉面向开发者的说明文字**：AI 降级链、数据源实现细节、冗长的免责段落、各页右上角的口号。
- **登录页重做**：全中文、无框大留白、实心主按钮。
- **右下角悬浮助手缩小并淡化**，在任务台、终端、外部智能体页不再出现，不再压住内容。
- **侧栏**：不在任务台时只列最近 6 条会话（底下「全部会话」），「全部工具」默认展开。
- 分析工具页站点、智能体下拉框不再被截断；知识库「覆盖缺口」为空时给出说明。

### 改动（板块整理，见 ADR-0036）

- **「运营驾驶舱」拆成两页。** 市场看板（看别人：大盘 / 关键词 / 竞品 / 自有 ASIN，
  Sorftime）和我的店铺（看自己：促销日历 / 广告看板 / 优化建议 / 工单，领星，仅管理员）。
  原「大盘流量」和「类目大盘」合成一个「大盘」。老链接会自动落到对应页面和标签。
- **技能只在能力市场一处。** 运营商店 =「技能 → 运行」，想法工坊 =「技能 → 创建」，
  Skill Studio 的回收站和保留策略并进「技能 → 管理」。「运行」默认只显示运营相关技能，
  其余通用技能点「显示全部」可见（文件一个没删）。
- **下线：资讯、头程比价。** 页面、接口和 Agent 里对应的两个工具一起移除，数据目录不动。
  `/deep-analysis` 不再单独成页（就在「分析工具」页里）。
- **用户管理收进系统配置**（左下角账户 → 系统配置 → 用户与权限）。
- **全部工具分三段：运营 / 知识 / 系统。**
- 引导只在第一次打开任务台时自动弹，其他页面在账户菜单里「重看引导」；
  「新功能」通知超过 30 天不再弹。

### 修复

- **服务器监控说 IvyeaOps 自己「没在运行」。** 品牌改名时服务名被误改成了 `IvyeaOps`，
  systemd 里没有这个单元，于是一直显示 inactive，旁边的「启动」按钮会去启动一个不存在
  的服务。现在用真实单元名 `ivyea-ops`，并补上了 `ivyea-agent`。
- **服务器监控不再显示别人机器上的服务。** 以前的监控名单是写死的（xray、hysteria、
  warp…），装在别的机器上满屏都是红色。现在只显示这台机器上真实存在的服务；想多看几个，
  在环境变量 `IVYEA_OPS_MONITOR_SERVICES` 里用逗号追加。
- **领星凭证失效时，状态灯不再亮绿灯。** 以前只看「凭证填没填、开关开没开」，领星后台把
  AppSecret 重置之后照样显示「领星 · 只读」，底下的面板却全在报错。现在以最近一次真实
  连接的结果为准，失败时变红并显示「连接失败」，旁边的「怎么修」按钮会说明下一步。
- 手机上驾驶舱「关键词」顶部的 6 个指标不再挤在一行导致文字叠在一起，改为两行三列。
- 已登录时打开登录页，会直接回到工作台。
- 终端页的时间格式统一为「MM-DD HH:mm」，状态显示中文。
- 前端不再同时打包两套终端组件（旧版 `xterm` 已移除），首次打开终端少下载约 280KB。

## [v1.13.12] - 2026-11-08

### 修复

- **手机上首页标题「意念所至，行动随行」不再折成两行。** 琉璃 / 安静主题的大标题字号
  没区分屏幕宽度，盖掉了手机档，最后一个字会被挤到第二行；现在手机上统一用小一档的
  字号，再窄的屏幕也只会在逗号处断开。顺带修了悬浮球面板里那行「有什么可以帮你？」
  被同一条规则放成大标题的问题。

## [v1.13.11] - 2026-11-03

### 改进

- **运营驾驶舱重新排版。** 九个 tab 现在是同一套版式：统一的内边距、更大的字号与行高、
  KPI 数字放大、表格数字右对齐。tab 栏去掉了符号图标，1440 宽下不再被截断。
  经营组顶栏的三个状态点合成一个「领星 · 只读」标记，详情在悬浮提示里；
  店铺选择器只在按单店取数的「优化建议 / 工单」出现，不再和广告看板自己的店铺筛选并存。
- **广告看板的说明文字收成一行**，其余折叠在「还有 N 条说明」里；小时曲线点开后
  自动滚到视野内，图例显示活动名而不是活动 ID。
- **页标题统一。** 分析工具、深度分析、资讯、知识库、服务器监控、Listing、能力市场、
  定时任务、市场调研、打法推荐、用户管理等页面的标题，从「/ 分析工具」这类 9px
  灰色小字或带符号的写法，统一成同一种正常字号的标题。顶部的提示 / 免责声明
  改为左侧细线的低调样式，并删短。

### 修复

- **广告看板选了单个店铺后，顶部 KPI 仍是全部店铺的合计**，目标 ACOS 说明也永远是
  第一家店的。现在选店会让后端按这家店重算合计、环比、目标和活动列表；原来前端
  只是从全局前 25 个活动里过滤，排名靠后的活动会被漏掉。
- **广告看板 / 促销日历的滚动容器样式整条失效**：样式表里一段注释被正文中的 `*/`
  提前关闭，浏览器把紧随其后的 `.cp-page` 规则当成乱码丢弃，表现为内容贴边、
  区块之间没有间距。已修，并加了测试防止再犯。
- **广告审计页的执行器列表报 500**（8 月清理代码时误删了一个被引用的导入）。
- **Agent 的「领星规则优化」工具调用即报错**：它调用的接口早已改成后台任务。现在
  工具会启动规则引擎、最多等 4 分钟拿结果；没跑完就返回运行 ID，再次调用时续查同一次运行，不会重复启动。
- **任务台每次打开都会请求一个不存在的插件接口（404）**；在插件设置里点安装时，
  错误对象被直接渲染，可能导致整页崩溃。现在返回空插件列表，安装给出明确的
  「不支持」提示；`/api/agents/*` 的错误信息统一为字符串。
- 异动提醒条出现「评论 5.0K→5.0K」这种看不出变化的写法：缩写后相同就改用完整数字。
- 竞品 / 自有 ASIN 卡片和异动条的价格写死了 `$`，日本、欧洲站也显示美元；
  价格为 0（无在售价）时显示成 `$0.00`。现在按站点显示本币符号，无价显示「—」。
- 关键词机会象限里，极值点压在象限边缘、和轴说明文字重叠。
- 定时任务页的提示里直接显示了 Markdown 星号（`**始终只读**`）。
- 任务台虽然隐藏了「claudecodeui 有新版本」横幅，浏览器却仍每 5 分钟去 GitHub 查一次上游版本（国内慢、还会被限流）。现在彻底不发这个请求。
- **Listing 成图的 PNG 下载文件名是一串哈希**，和同一张图的 PSD（`ASIN_gallery_01_主图.psd`）
  对不上。现在 PNG 也按 `ASIN_套图_序号_角色.png` 命名；整套 zip 的文件名也带上 ASIN。
- **在 Safari / Firefox 里点下载可能没反应或得到空文件。** 全站的下载（PSD、PNG、整套 zip、
  文案 txt、报告 md、任务台导出等 9 处）以前都是点击后立刻释放临时链接，这两种浏览器的
  下载是异步开始的，会被提前掐断。统一改为下载开始后再释放。
- **网络抖动或服务重启的那几秒刷新页面，会被踢回登录页**，其实会话并没有失效。现在只有
  服务端明确返回未登录才跳登录页；其它失败先自动重试，仍不行就显示「暂时连不上服务器」
  并每 5 秒自动重连，恢复后直接进入，不用重新登录。

## [v1.13.10] - 2026-09-10

### 新增

- **任务跑出来的文件，现在就在那条回答下面。** 之前这个功能做完了，但两处断掉，
  等于不存在：
  - **绝大多数产出根本没被记上**。文件变更事件原本只有 `write_file` / `edit_file`
    会发，而真实任务里报表和图表大多是跑脚本、跑命令写出来的 —— 那些一条都没记。
    （生产库里的产物索引至今 0 行，就是这么来的。）现在命令跑完会扫一遍工作区，
    把这一趟新写出来的文件一并记上；`.git`、`node_modules`、`dist` 这类目录跳过，
    不然一次 `npm install` 就能刷出几万条。
  - **记上了也找不到**。原来只列在右侧那条 40px 的图标条里，没数据时那一格连显示
    都不显示。现在文件卡片直接铺在回答下面：文件名、类型、大小，点一下右边滑出
    预览（Markdown 渲染成正文、csv 画成表格、图片直接看、PDF 用浏览器阅读器），
    卡片上就带下载按钮。右侧产物栏保留，它管的是"这条会话总共产出过什么"。
  - 预览从居中弹窗改成**右侧抽屉** —— 看的是一份文档，左边的对话得留着。
  - 文件后来被删了的卡片会变灰标「已不在」，按钮点不动，而不是点了才报错。

- **可以接自己的数据源了，填一个地址就行。** 系统配置 → 数据源下面多了「自定义数据源」：
  粘上 MCP 端点、粘上密钥（没有就留空），点「自动配置」。剩下的它自己办 ——
  试出密钥该怎么传、拉工具清单、拿样例真调一次、按返回里的**真实字段名**自动对上
  工作台要的字段。配好保存，它就出现在首页 / 市场调研 / 打法推荐的数据源下拉里，
  和 Sorftime、卖家精灵并列。内置那三家一点没动。
  - **名称从域名自动填**，不想改就不用改。
  - **不用选"鉴权方式"、不用填"参数名"** —— 常见的几种传法（`?key=`、`?secret-key=`、
    `Bearer`、`X-API-Key` …）挨个试一遍就知道了。密钥错了会直说"几种传法都没通过"，
    不会因为工具清单能列出来就当配好了（大多数 MCP 服务器的工具清单本来就不鉴权）。
  - **不用勾"在哪些板块出现"** —— 配成了什么能力就在什么板块出现。
  - 自动配置完给一份人话报告：读到几个工具、认出的鉴权方式、哪几项配成了（用的哪个
    工具、映射了几个字段、缺哪些）、哪几项没配成是为什么、最后哪些板块能用。
    **没配成的会明说**，不会让你以为配好了结果卡片上一片空白。
  - 样例默认是一个通用品类词和一个长销 ASIN，换成你自己的品类会认得更准。
  - **没自动配上的，会当场说清是哪一种"没有"**：这台服务器真没有这类工具 /
    有但必填参数认不出该填什么 / **有而且参数也没问题，只是我从名字和描述认不出来**。
    最后这种会把工具名列出来，点一下就用它重新推断 —— 挑工具是你的事，
    对字段还是系统自己干。
  - 手工映射收在「高级设置」里，默认折起来 —— 只有自动认错了才需要动它。
  - 支持配多个自定义源；停用后各板块下拉里就不再出现，历史数据不受影响。

---

## [v1.13.9] - 2026-09-10

### 新增

- **任务台跑出来的文件，可以直接点开看、点一下下载了。** 右侧产物栏的「文件」那格
  以前只列个名字和 diff —— 点不动、下不了，想把生成的报表拿走只能 ssh 上去 scp。
  现在每一行右边多两颗按钮：
  - **预览**：Markdown 渲染成正文、csv 画成表格、图片直接看、PDF 用浏览器自带的阅读器、
    json / 代码 / 日志按原文等宽显示。xlsx 这类没有网页形态的不装样子，直说"下载下来用
    对应的软件打开"。
  - **下载**：点一下存盘，用的是文件原来的名字。
  - 文件后来被删掉/移走了会标「已不在」，两颗按钮一起变灰 —— 而不是点了才报错。
    大小和修改时间是**取用时现场量的**，不是跑那天的旧值。
- **产物列表刷新之后还在。** 以前它只活在跑那一轮的那个标签页内存里，
  刷新一次、或者第二天回来打开这条会话，列表就是空的。现在索引落在服务端，
  关掉页面回来接着跑的那一轮写出来的文件也记得上。

### 安全

- 产物端点**只接受 id、不接受路径**（路径从库里查），所以路径穿越没有入口；
  越权和不存在返回**同样的 404**，不给外面留下枚举别人会话的信号。
- `.html` / `.svg` 这类能带脚本的产物**永远不会在 IvyeaOps 自己的域上直接打开**：
  下载一律强制存盘；HTML 预览走沙箱 iframe（不给脚本执行权限）且**不联网**——
  一份报表不该因为被看了一眼就把"谁在什么时候看了"发给第三方。
  详见 [ADR-0033](./docs/decisions/0033-console-artifacts-are-addressed-by-id.md)。

## [v1.13.8] - 2026-09-04

### 修复

- **「领星工具」弹窗里的内容能上下滚了。** 之前弹窗把超出的部分直接切掉且滚不动，
  「配置」那一页最长 —— 从「③ 总开关」往下的④⑤⑥⑦四张卡片（驾驶舱预热、优化参数、
  复核模型、优化规则文档）和末尾的「保存规则文档」按钮，全都够不着、点不到。
  「数据浏览」「审计」两页内容一长同样会被切掉。顺带把内容和弹窗边框之间的
  留白补上了 —— 之前卡片是贴着边的。
- 「使用手册」弹窗在窄屏（手机、窄窗口）下同样滚不动，一并修掉。

## [v1.13.7] - 2026-09-03

### 新增

- **任务台多了一枚「目标模式」芯片**（就在审批档位旁边）。打开它，你这一句话就不再是
  一次问答，而是一个**要达成的目标**：Agent 先把它拆成可验收的标准，然后规划 → 执行 →
  自己真实测试 → 修 → 再测，逐条验收通过才收尾，没达成会自己接着干，直到你按停止。
  - 需要 IvyeaAgent ≥ v1.16.8（判定逻辑全在 agent 那边，见它的 ADR-0039）。老版本 agent
    会忽略这个字段 —— 芯片亮着但行为照旧，不会报错。
  - **打开时会把审批档位一并切到「完全放行」**，因为一路要人点确认的"自己跑到底"根本
    跑不到底；档位芯片当场变成红色的「完全放行」，你随时能改回去。
  - 回答上方多一张**验收清单**：目标是什么、每条标准的状态（✓ 已达成 / ✗ 未达成 /
    ◌ 本环境验不了）、判定理由、还剩几条。这份进度是 Agent 运行时**判定**出来的，
    不是从回答正文里猜的。
  - 输入框里打 `/goal` 也能开关它。

## [v1.13.6] - 2026-09-03

### 修复

- **回答不再重复三遍（这次找对根因了）。** 上一版按「模型把说过的话重抄一遍」去修，
  但用户那一轮的会话存档里，回答**从头到尾只有一份** —— 重复是前端自己叠出来的：
  - 长任务跑着时管子断了，前端不重发（重发等于把一个几分钟的任务再跑一遍），改成
    **接回 agent 的活轮日志**。而活轮日志是**从头回放**的：服务端不知道你手上已经
    有多少字，正文一个字不落地再发一遍。接回来的还是同一格回答，于是完整的一份
    直接摞在断线前那半截后面 —— 断两次就是三份，一份比一份长。刷新之所以"就好了"，
    是因为刷新读的是存档，存档里本来就只有一份。
  - 现在接进回放的第一件事是把这一格里由回放驱动的内容（正文与分段）清空。步骤不清
    （按 tool_call_id 合并，本来就不会重复），思考不清（回放给不回来，清了就真没了）。
- **去重判据从「逐字前缀」放宽到「逐字包含」。** 实测有的模型重抄的是**手上正在写的
  那张表**、而不是整篇（第二稿不带前面的小标题），前缀判据一条都收不住。放宽之后被
  丢掉的那一段，每一个字都还在留下来的那一段里 —— 用户一个字都不会少看。
  仍然不用相似度：改了一个数字就是新版本，不是重述。

### 新增

- **回答底下多了一条「本轮抓取的网页」，每个都能点开原文。** 用户报的是"末尾的引用
  来源还是不能直接点击跳转"，而那份来源清单里**压根没有链接**（模型把站名写进了清单，
  把地址留在了自己的工具调用里）。模型那一侧另有治法（见 agent v1.16.7），但这一条
  不靠模型配合：哪些页面被抓过是运行时的事实，步骤里一条不落地记着。
  只摆确定的东西 —— 不做模糊匹配把站名猜到某个域名上，猜错就是伪造出处。

## [v1.13.5] - 2026-09-03

### 新增

- **一键收起所有执行过程。** 输入框底下多了个「收起过程 / 展开过程」。此前一轮里会有
  多个过程块、一个会话又有很多轮，Windows 上一轮跑几十步时屏幕上十几个块，只能一个一个点。
  - 单独点某一块仍然管用：全局值管「没被单独动过」的块，你手动动过的那一块从此听自己的。
  - 反过来按一键收起时会清掉这些单块设定 —— 那一刻的意图就是「整页都收起来」。
- **执行过程头一行现在会说「正在做什么」。** 从「37 步 · 2m14s」变成
  「37 步 · **正在 写入文件** · 2m14s」。此前只有一个一直在涨的数字，却说不出在涨什么。
- **「正在准备」不再是黑盒**（需要 agent ≥ v1.16.6）。提交之后到第一个字出来之前，
  现在会依次显示：读取这一轮的输入 → 载入会话历史与记忆 → 准备可用工具 → 匹配技能 →
  等待模型响应。看到「等待模型响应」就知道该等的是网络和模型，而不是怀疑本地卡住了。
- **引用来源可以点开原文了。** 结尾「引用知识」里，官方来源本来就是可点的外链；而
  治理卡与你自己上传的文档**在互联网上没有原文**，此前它们显示成一串点不动的
  `ivyea-upload://…`。现在这类来源变成「查看原文」，点开在站内浮层里直接读那份原件。

### 修复

- **表格不再「新增一行就把整张表重来一遍」。** 有些模型每次调完工具都会把已经写过的表
  从头抄一遍，界面本来有去重，但判据是「逐字前缀」—— 而表格加一行长内容会把**所有行的
  列宽重新对齐**，分隔行从 `| ---- |` 变成 `| ------------ |`，前缀就此断掉，去重漏判。
  现在归一化时把分隔行里的短横一并收平。
  - 判错的代价是吞掉一段真话，所以其余判据一点没放松：数据被改过、两段不同的话，
    仍然都不合并。

---

## [v1.13.4] - 2026-09-02

### 新增

- **可以告诉它「这条记忆跟我问的没关系」。** 每轮执行过程里那行「回忆了 N 条」，现在每条
  后面挂了一个「×」—— 看到它引用了不相干的东西，顺手点一下：那条会被划掉，并且 agent
  会给它降权（扣掉那次不该记的命中）。
  - 这是误召唯一可持续的发现渠道：靠人翻日志找不现实，而这一行本来就在眼前。
  - 配套的判据修复在 agent 侧（需要 agent v1.16.5）。

---

## [v1.13.3] - 2026-09-02

### 新增

- **选项卡能自己写答案、也能跳过了。** 模型拿不准弹的那张卡，以前只能在它给的 2-4 个选项
  里挑一个，而它列的选项不可能覆盖所有做法。现在每一问都多了「✎ 其他…」（展开输入框写自己
  的答案）和「跳过这题」，卡片底部还有「全部跳过」。
  - 跳过不是把问题丢掉：那一项按推荐继续，并且收尾说明里会写清楚是**你跳过的**，
    而不是"没人在超时前选"（这句话以前会对着主动跳过的人说，属于冤枉）。
  - 答了一问就能提交，剩下的按推荐补齐 —— 以前必须每一问都选才点得动提交按钮。
- **图片能点开看原图了。** 对话里的图 —— 输入框里刚选的缩略图、自己发出去的附图、回答正文里
  的图 —— 点一下都会全屏打开：滚轮缩放、拖拽平移、双击放大、左右键翻同一段里的其它图、可下载
  原图。Esc 或点空白关闭。
- **回答里可能出现配图。** 问到具体的公司、产品、实物时，Agent 会去找一张真实的图配在正文旁边
  （能力在 ivyea-agent 的 `web_images`）。

### 修复

- **/agents 会话里的图点了没反应。** 原来点图走的是 `window.open(data:...)`，而浏览器一律拦截
  顶层 `data:` 导航 —— 点击等于什么都没发生。现在走灯箱。
- **第三方配图不再裂图。** 正文图和灯箱原图统一 `no-referrer`：实测百度百科图床带 Referer 直接
  403、不带才 200，不设这个的话配图链路全通了页面上却是一片碎图。
- **正文图的两个动作分开了。** 点图现在是「看原图」；原来那个「把这张图收进输入框当下一轮原图」
  移到图右上角的角标上（只在任务台的回答里出现）。以前整张图只能干后一件事，想看清楚图里写了
  什么反而没有办法。

---

## [v1.13.2] - 2026-09-02

### 修复

- **同一段结论不会再连着输出三遍。** 有的模型（实测 z-ai/glm-5.3-flash）每次调完工具
  都把已经说过的那张表从头再抄一遍，只在末尾添一行 —— 页面上就是同一张表出现三次，
  一遍比一遍长。现在后面那一段如果把前面那一段整段重抄了，只留最后最全的那份；执行
  过程一步不动（工具是真跑过的）。刷新之后从存档恢复的那条路同样处理。
  判据是逐字前缀、不是相似度：改了一个字就不算重述，宁可漏掉一次合并，也不吞掉一段
  真话。取舍见 [ADR-0032](./docs/decisions/0032-drop-restated-drafts.md)。
- **审批回执不再堆满屏。** 「已确认：本会话同类都批准」原来一条就是一张 74px 高的卡，
  而这一档下一轮里连批十几次是常态。现在回执压成一行，**连着的同一种决定合并成一条**
  「已确认 3 次：本会话同类都批准」（中间夹着还没决定的卡就断开，不跨过时间线合并）。
- **Listing「视觉套图」的操作条不再溢出、按钮文字不再竖排。** 它只在窄视口下才换行，
  可这排按钮住在左右两栏中间，宽屏下实际也就 880px —— 装不下就把「商品套图」压成一列
  一个字，右边的「复核整套」「下载整套」直接被裁掉看不见。现在挤不下就换行。
- **会话里的时刻不再和正文一样大。** 静谧 / 琉璃 / 门道这几套主题把字号刻度压成了四
  档，气泡下面那行时间因此和正文同号，成了最扎眼的一行。现在降到次要信息那一档。
- **「结束于 09:31 · 用时 9.0秒」并进「复制 / 重新生成」那一行**，不再自己占一行。
- **系统配置里的「版本与更新」卡不会再被撑到 700px 高。** 结果条挤在按钮旁边只剩 54px
  宽，长文案被压成一行一个字，还把同排另外两张卡一起拉高。另外 Windows 内置版下那个
  「检查并更新」按钮改成「重新检查」：内置版本本来就只能随 IvyeaOps 一起升级，点原来
  那个按钮只会把卡片上已经写着的同一句话再说一遍。

---

## [v1.13.1] - 2026-08-30

### 新增

- **上传的文件默认只用于这次对话，不再自动进知识库。** 此前传任何文档都会直接入库并
  重建索引 —— 想「就这次问问」没有出口，还得事后自己去清。现在传上去只是这一轮的附件，
  输入框上方会多一枚胶囊写着「只用于这次对话，没有进知识库」；真想长期留着，点胶囊上的
  **「收进知识库」**。也不再往你的输入框里代写文字了。
  - 会话记录里看得见你带过哪些附件，而且**能把原件下回来** —— 点一下文件名就存盘。
    只显示文件名，不显示抽出来的正文。改动之前存下的老会话没有原件，那时小标是纯
    文字，不会给你一个点了 404 的链接。
  - 抽不出文字的文件（压缩包、扫描件 PDF）会直接告诉你原因，而不是塞一份空附件给模型。
  - 取舍见 [ADR-0031](./docs/decisions/0031-uploads-default-to-this-conversation.md)。
- **Agent 能把图片放进回答里了，网页上直接看得见。** 它截的图、跑出来的图表、读到的
  产品图，现在能真的给你看，而不是只用文字描述。
  - **需要先给工作区绑一个目录**（任务台 → 工作区 → 新建工作区）：能读图的范围就是
    Agent 本来就能读写的范围，不另开一套权限。没绑目录时工具会明确告诉你去绑。
  - 只认真正的图片（按文件头判，不看扩展名），不收 SVG。
  - 取舍见 [ADR-0030](./docs/decisions/0030-show-image-reuses-workspace-binding.md)。
- **终端里敲 `ivyea chat` 开的会话，现在会出现在任务台左栏**，标着「终端」，能按来源
  筛选，鼠标悬停看得到它是在哪个目录开的。此前它们混在列表里，没有来源也没有归属。

### 修复

- **给未登记的会话改名不再是空转。** 终端开的、以及装这套之前就有的会话，改名后看着像
  成功了、刷新又变回去 —— 因为索引表里根本没有那一行。现在改名会先补上这一行。

---

## [v1.13.0] - 2026-08-29

### 新增（先看这条）

- **升级后第一次打开会弹一次「更新说明」**，讲清领星 ERP 搬到哪儿去了。
  没有这一条，老用户第二天打开只会发现侧边栏里那一项没了 —— 重定向能保证书签不
  404，却没法告诉一个正在找它的人"它搬到哪儿了"。
  - **必须点「知道了」才关**（点背景、按 Esc 都不关）：错过一次就不会再自己弹出来。
  - **全新安装不弹**：一个从没见过老界面的人，"领星搬走了"是句废话，开局甩一个必须
    点掉的弹窗更是很差的第一印象。判据是这个浏览器里有没有用过本站的痕迹。
  - 只弹给管理员 —— 讲的本来就是管理员才看得到的板块。非管理员不会被标记成"已读"，
    以后被提权了照样看得到。

### 变更

- **「领星 ERP」板块并入「运营驾驶舱」。** 它俩本来就是同一件事的两半：驾驶舱负责
  "看"，领星负责"数据从哪来、怎么落地"。最刺眼的是工单 —— 在广告看板点「调预算」
  生成的工单，此前必须切到另一个板块才能确认，而两个板块之间连一个跳转都没有。
  现在驾驶舱的标签行分成两组：
  - **市场**（看别人，所有人可见）：大盘流量 / 关键词 / 竞品监控 / 自有 ASIN / 类目大盘
  - **自家店铺**（🔒 仅管理员）：促销日历 / 广告看板 / 优化建议 / 工单
  - 数据浏览 / 审计 / 配置这三块低频的工具性入口，收进右上角的「⚙ 领星工具」对话框。
  - 顶栏那一条随组切换：市场组给数据源和站点，自家店铺组给连接状态和店铺选择器 ——
    两边取数的维度本来就不同，并排堆着只会让人猜哪个管哪边。
  - **工单待确认的数量现在常驻在标签上**，不进工单页也看得见。
  - 老书签不会 404：`/lingxing` 连同它的 `?tab=` 一起被映射到新位置（包括更早那套
    8 标签布局留下的 `optimizer` / `auto` / `operate` / `help`）。
- **领星的「大盘」标签撤掉，由「广告看板」承接** —— 后者本来就是它的超集（多出目标
  ACOS、今日预算进度、异常标注、小时曲线、可直接发起调整），两边的统计窗口口径也
  完全一致。原来只有大盘有的两样东西补进了广告看板：
  - **金额按店铺本币显示**（£ / ¥ / € …）。币种取后端返回的确切值，不再靠店名去猜。
  - **分店对比表**（各店本币）。
  - 顺带修掉一个一直存在的读数陷阱：跨币种时顶部合计是把不同币种**直接相加**的。
    现在只有全场同币才标货币符号；一旦跨币种就明确写出"只能看涨跌趋势，不能当金额读"，
    并指向分店表。

### 新增

- **「驾驶舱预热」和「小幅止血快车道」终于有开关了。** 这两个功能的后端一直在跑，
  但界面上从来没有任何地方能打开它们 —— 而使用手册白纸黑字写着"在系统配置里打开"，
  指向一个不存在的入口。现在两个都在「领星 ERP → 配置」里：
  - **④ 驾驶舱预热**：开了之后后台按周期把广告报表和促销清单取好，广告看板 / 促销日历
    打开就有数。不开的话每次进页面都要向领星逐店逐天现拉（实测 9 个店 × 1 天约 25 秒，
    7 天窗口是分钟级）。**默认仍然是关的** —— 预热会持续消耗领星接口配额，装上不动它
    就什么都不会发生。卡片上能看到上次预热的时间和结果，也能点「立即预热一次」。
  - **③ 总开关里的小幅止血快车道**：开了之后，降预算 / 降 bid / 暂停这类小幅止血动作
    跳过十几秒的 AI 复核，直接进"等你确认"。提预算 / 加 bid / 启用 / 超过幅度上限的
    调整**永远**走全复核。默认关。放在「Agent 执行档位」旁边，是因为它只在「逐项确认」
    档生效 —— 分开放，读到这句话还得跨卡片找档位在哪。

### 修复

- **广告看板 / 促销日历在没配领星时只甩一行报错**，不告诉你该去哪配。现在显示
  「还没接上领星」并给一个直接跳到配置页的按钮。判定不是靠匹配错误文案，而是回头问
  一次后端的启用状态 —— 所以**真的故障（超时、限流）仍然照实显示原始错误**，不会被
  当成"没配置"藏掉。
- 领星配置页里"「操作开关」在「操作执行」tab"这句话指向一个早就改过名的标签页，
  实际是在「工单」。
- **服务器监控里「Ivyea Agent」的 token 用量近乎空白。** ivyea-agent 有两套账，
  扫描器只认了顶层 `usage`，而那只有 CLI 会写；工作台 / `/agents` / 自动链路走的
  serve 路径把账记在 `stats.usage`，顶层恒为空 —— 这些会话被整个跳过。本机 212 份
  会话里有 16 份、3540 万 token 就是这么丢的。修后覆盖 43 份 / 3852 万 token。
- **服务器监控页滚不动。** nginx 访问日志那个框是固定高度 + 内部滚动，而日志刚好
  比它高一点点，足够触发浏览器的滚动锁定：滚轮落在框上整个手势被它吃掉，必须松手
  重滚。去掉内层滚动直接铺开，并把 Token 用量统计挪到访问日志之前。
- 首页那份新手引导以前是**手抄的第二份**（`TOURS["/"]` 和 `TOURS["/dashboard"]` 各一
  套内容相同的步骤），于是驾驶舱改版之后它还在讲"五个标签页"。现在两个地址共用同
  一份。

## [v1.12.19] - 2026-08-28

### 新增

- **`/agents` 那套聊天补齐了同样四件事**（此前只有工作台控制台有）：
  - **跑着的时候能接着说话**。发送键此前在忙碌时被画成方块又被禁用 —— 看着像停止、
    点了没反应；现在按下去就是**追加给正在跑的这一轮**。claude 走它原生那条一直开着
    的 stdin，ivyea 走 agent 新加的 `--input-format stream-json` 控制通道；codex/hermes
    是一次性进程插不进去，那就排队、本轮一结束自动发出。输入框上方写清楚每一句是
    「已插入本轮」还是「本轮结束后发」。
  - **模型拿不准时弹选项卡**：ivyea 这一档现在也能弹（复用已有的那张面板），
    答案原路写回进程。没人点也不会挂死 —— agent 侧到点按推荐项继续。
  - **左栏的绿点终于说的是「正在跑」**。它此前的判据是"10 分钟内更新过"，于是一条
    十分钟前跑完的会话和一条正在跑的会话长得一模一样。
  - **会话里有时间了**：每轮末尾一行「结束于 21:47 · 用时 3 分 12 秒」。数来自 agent
    落盘的逐轮时刻表，直播和刷新之后是同一句话。

### 修复

- **`/agents` 里点停止会把这一轮的产出全丢掉**。它是 SIGTERM 掉整个 `ivyea chat -p`
  进程，落盘那一步根本来不及跑：已经读过的文件、已经吐出来的正文、时间账，全部
  凭空消失，而用户以为自己只是"点了停止"。现在先递一条 interrupt 让它自己收摊
  （8 秒不走才 terminate 兜底），停下来的这一轮照样留在历史里。
- **历史会话里每条消息的时间都是"刚刚"**。`read_history` 以前给每条消息盖的是读盘
  那一刻的 now() —— 打开一条三天前的会话，满屏都显示刚刚发生。现在取存档里的
  逐轮时刻表；老存档没有这份数据就不显示时间，而不是编一个。

> 需要 IvyeaAgent ≥ v1.16.1。老版本上：输入通道探不到 → 追加指令按"排到下一轮"处理、
> 选项卡不出现、停止退回原来的 terminate，其余照旧。

## [v1.12.18] - 2026-08-28

### 新增

- **任务跑着的时候可以接着说话了**。此前一轮开跑，发送键就整个变成「停止」，Enter
  被吞掉 —— 想补一句"顺便把 X 也改了"，只能干等几十分钟或者掐掉重说。现在：
  - 忙碌时输入框和发送键照常可用，按下去就是**追加给正在跑的这一轮**；agent 会在
    两个工具步之间把它插进当前上下文，模型下一步就看得见。
  - 输入框上方的队列条写清楚这句话的去处：「已插入本轮」还是「本轮结束后发」。
    没能被这一轮读到的，本轮一结束自动发出去，不会丢。
- **「停止」变成真的停止**。此前它只是断开前端那条事件流 —— 轮次在 agent 那边照跑、
  照烧 token（"任务不想做了却无法终止"）。现在点下去 agent 会在几百毫秒内收摊：
  - 已经跑出来的正文和执行过程**都留着**，也照常落盘；
  - 排在队列里还没发出去的追加指令一并取消（任务都不做了，那几句更不该自己跑起来）；
  - 停掉的这一轮不会再跑"跟进建议"（那是又一次模型调用）；
  - 正在执行中的那一个工具调用不会被打断（写文件、跑命令中途砸断只会留下半个现场），
    所以最坏要等它结束，但模型不会再往下走一步；
  - 万一停不掉（agent 版本过旧或没连上），界面**照实说**"已停止查看，但后台可能还在跑"，
    不会假装停住了。
  - 按钮本身降级成主键旁边的次级按钮 —— 跑着的时候主键是"追加发送"。
- **模型拿不准时会弹选项卡让你选**。方案分叉时给出 2-4 个选项、标明推荐项和各自的
  代价，点一下这一轮就接着跑。
  - 卡片上的倒计时说的是实话：**到点按推荐项继续**，不是作废 —— 人不在电脑前时
    任务不会卡住。
  - 一轮里凡是"没人选、按推荐项自动定"的项，回答下面会由界面确定性地列出来，
    并告诉你想改直接说一句就行。
- **左栏能看出哪条会话正在跑**：标题左边一枚会动的标记（尊重系统的"减少动态效果"
  设置）。此前只有"最近更新时间"，而"十分钟前跑完"和"正在跑"是两件事。
- **「执行过程」那一栏换了图标、也把左边界理顺了**：
  - 图标改成三行「点 + 横线」——画的就是下面那几行本身；跑着的时候三行自上而下
    依次亮（它在往下走），跑完三行同色。换掉了原来的心电图和常春藤：一个说的是
    "有心跳"，一个是品牌意象，都不在说这一栏在说的事。
  - 「思考中」改成三个点依次亮（和上面那枚同一套笔画与节奏），「这一步正在做」
    改成一颗呼吸的点 + 一圈泛开的光环 —— 后者和左栏「这条会话正在跑」是同一枚
    标记：全站"这个正在进行"从此只有一种说法。常春藤全站下线。
  - 标题「执行过程」贴回自己的图标旁边（原先被一个占位格推到第三列，看着像浮在
    半空）；旁白段的正文也跟着对齐。整块从上到下只剩两条竖线：✓/图标/引线一条，
    工具图标/标题/旁白正文一条。
- **对话里有时间了**：自己发的那句话旁边是发送时刻，回答末尾是「结束于 09:49 ·
  用时 3 分 12 秒」。数来自 agent 落盘的逐轮时刻表，刷新、换标签页、换台机器打开
  同一条会话都还在。

### 修复

- **窄屏下「收到追加指令」那一行会把正文挤成一列字**（每行一个字）。右边的时间戳
  是不可压缩的，390px 下把左边那句话压到了一个字宽；现在放不下就让时间戳换行。
- **还没发出去的追加指令，关掉页面就没了**。现在按会话存盘，重新打开这条会话时
  自动补发 —— "说出去的话必须有着落"这条承诺的最后一段缺口。
- **回答选项卡的权限判定改按会话归属**（落在库里），不再依赖 ops 内存里的登记表。
  此前 ops 一重启，用户面前那张卡就点不动了，而 agent 还在等人选、只能干等超时。
- **静谧·浅 / 门道·浅 / 琉璃·浅三套皮肤下的常春藤绿太淡**（2.5:1，低于图形元素
  3:1 的下限）。这个颜色现在扛着"正在思考""正在跑""哪一步在做"这些真信息，
  压回品牌深绿 #5B9334（3.5:1）。暗色皮肤不变。

> 这几项需要 IvyeaAgent ≥ v1.16.0。老版本上对应的部分不出现（不会显示编出来的值）。

## [v1.12.17] - 2026-08-28

### 修复

- **系统配置里「模型名称」的实时清单被卡片裁掉了**。点开下拉只能看到标题栏和半行
  模型名，剩下的全被外层配置卡片切掉 —— 看着像下拉坏了，实际是浮层被 `overflow:hidden`
  拦腰截断。现在清单挂到页面顶层再按输入框的位置摆放：
  - 完整显示，长清单（OpenRouter 这类几十上百个模型）在浮层内部滚动。
  - 输入框靠近屏幕底部时清单**向上展开**，不会再只露出一个头。
  - 页面滚动、窗口缩放时跟着输入框走。
- **知识库「记忆」标签遇到参数校验错误时会整页崩成「渲染失败」**。那几处直接把后端的
  `detail` 塞进了界面，而 FastAPI 的 422 里 `detail` 是对象数组 —— 真正的原因一个字
  都不会露出来。改走 `errText` 归一。

## [v1.12.16] - 2026-08-27

### 新增

- **知识库工作台多了「记忆」标签**：agent 长期记住的东西，现在全都看得见、改得动。
  - **待确认**：agent 从你们的对话里总结出的规律，先放这儿等你点头，不会直接当成事实。
    每条写清"第几次观察到"和依据是什么，你可以确认或驳回。
  - **核心记忆**：`USER.md` / `AGENTS.md` —— 这两份每一轮对话都在它上下文里，可直接编辑。
  - **分类记忆**：可搜、可看溯源、可删。「⚠ 它推断的」和「你说过的」一眼区分；
    退出常驻目录的会标「不常用」（仍然能被检索到，不是丢了）。
  - **统计**：三层记忆各自的健康状况，以及「立即整理」。
  - 读要登录，改要管理员。

### 变更

- agent 的记忆召回块（拼在你那句话尾巴上喂给模型的上下文）不再出现在会话预览和
  对话气泡里。

---

## [v1.12.15] - 2026-08-27

### 新增

- **任务台：切走再切回来，能看到后台跑到哪了**。打开一条正在跑的会话会接进
  IvyeaAgent 的活轮日志：先把这一轮已经发生的过程回放一遍，再实时跟着往下跑。
  刷新、换台机器、断链重连都走这条路。此前这些情况下页面上只剩自己发的那句话，
  执行过程和正文要等整轮跑完、再刷新一次才"一下子全出来"。
- **任务台：一轮按发生顺序读**。正文和工具不再是"所有工具一坨、所有话一坨"，
  而是「说一段 → 做几件事 → 再说一段 → 结论」，和刷新之后从存档恢复出来的形态
  一致（见 [ADR-0027](./docs/decisions/0027-a-turn-reads-as-it-happened.md)）。
  中间的旁白只留一条引线，结论才是正文块。

### 修复

- **实时状态坞把图标名画成了文字**：卡片左上角会冒出 `tool-read` 这样几个字母压着
  标题（用户原话"文字有些错乱"）。图标名本来就该交给图标组件画。
- 状态坞顺带做了一遍：长路径/长命令改成**从中间省略**（尾部截断正好把文件名切掉）、
  计划完成度旁边给一小条进度、用时用等宽数字（否则每 250ms 刷一次整行都在抖）、
  展开的计划区加了标题和层次。
- 执行过程里记忆类工具显示成 `memory...`（英文原名被那一列的定宽截断）—— 补上中文名。

- **Windows 上「系统配置 → 测试连接」报 `All connection attempts failed`**：内置的
  IvyeaAgent 服务其实是**启动即崩** —— 它的输出被重定向后，Windows 的 Python 按系统
  代码页（中文机器 = GBK）编码，日志里的 `✓` 和中文编不出来就整个进程退出。修在两处：
  IvyeaAgent 每个入口自己钉 UTF-8；本仓库的启动器把 UTF-8 修复**提到 `agent-serve`
  分支之前**（原来那份修复排在分支之后，agent 永远轮不到）。

### 变更

- **文案不再管本机叫"服务器"**：很多人就是把 IvyeaOps 装在自己的 Windows 电脑上，
  "凭据存在服务器上"会让人误以为传去了别处。订阅登录的警示语改成"运行 IvyeaOps 的
  这台机器上"，新手引导和通知那两处同款措辞一并改。

## [v1.12.14] - 2026-08-24

### 新增

- **运营驾驶舱新增「促销日历」标签页**：已报活动与优惠券的**结束倒计时**。优惠券 /
  秒杀（Best Deal、Lightning Deal）/ 管理促销 / 会员折扣四类一屏，快结束的排最前，
  6 小时内标红、24 小时内标橙；带预算消耗进度条（券的预算花完就不再展示，这跟到期
  一样要命）；展开能看到这条活动**具体涉及哪些 ASIN**。
  - 倒计时按**店铺所在站点的时区**算。领星给的是站点当地时间的裸字符串，用服务器
    时区去算，UK 的活动会差 7~8 小时 —— 正好是"以为还有一天、其实已经结束"。
  - 面板顶部常驻**数据新鲜度**：领星的促销数据是「LINGXING助手」浏览器插件抓的，
    插件掉线时接口照样返回旧数据，倒计时会安静地停住。超过 24 小时会明确提示。
- **运营驾驶舱新增「广告看板」标签页**，做亚马逊后台不做的四件事：
  - **目标 ACOS 自动由毛利率推**（平衡 = 毛利率，目标 = 0.7 × 毛利率），每个活动
    拿自己产品的毛利定目标；后台只告诉你 ACOS 是多少，不告诉你这个数好不好。
  - **今日预算消耗进度**，"下午三点就烧完"在列表里一眼可见。
  - **异常自动标注**：预算耗尽停投 / 有花费零销售额 / ACOS 破位 / 曝光归零 /
    CPC 跳涨，每条都写清楚"为什么这是问题"，并给出可以直接点的调整建议。
  - **单个活动的 24 小时曲线**（累计花费），后台最难看的那块。
  - 未开通广告的店铺自动跳过并说明原因，不再让人看一排 `code=102` 报错。
- **看板里可以直接调整广告**：改日预算 / 竞价 / 启停，走的仍是原来的受控写通道
  （确定性护栏 → 复核 → 人工确认 → 回滚快照）。新增**快车道**：小幅止血动作
  （降预算 / 降 bid / 暂停，幅度 ≤ 15%）跳过三重 AI 复核，直接进"等你确认"——
  改一个 bid 要等十几秒 AI 复核，没人会用，运营就又回后台去改了。
  - 快车道**默认关**（系统配置 → 领星）。它只省掉 AI 复核那一步：确定性护栏、
    人工确认、回滚快照一道没少；提预算 / 加 bid / 大幅调整永远走全复核；
    「自主执行」档下一律不走快车道（没有人在闸口时，复核就是最后一道）。
- **驾驶舱后台预热**（系统配置，默认关）：广告看板冷启动实测 9 个店 × 1 天要 24.7 秒，
  开了预热之后页面读缓存，打开就有数。
- **飞书提醒新增 4 条促销规则**（在 IvyeaAgent 巡检里）：活动即将结束（提前 24 / 6
  小时各一次）、活动即将开始、优惠券预算见底（80% / 95% 两档）、促销数据停更。

### 修复

- **领星读写路由判定修正**。原来按"路径里含某个子串"判定，两个方向都会错：
  查询「管理促销活动列表」的路由因为含 `/manage/` 被当成写操作拒掉（整块促销数据
  在只读通道上取不到）；而真正会改数据的「归档否定词」一个子串都没撞上，被当成读。
  改为按路径最后一段的动词全词匹配 + 写路由显式登记。


### 移除

- **删掉 `amazon-image-workflow/` 子项目**。v1.12.13 起 Listing 采集已完全不依赖它
  （本机 curl → 本机无头浏览器 → Sorftime），仓库里没有任何代码再调用，留着只会让人
  以为还要装 Docker。发行包因此也不再携带这套 Express + Next.js + Prisma 的源码。
  连带清掉：服务监控里那两条进程条目、nginx 模板里的 `/imgflow`、`/imgflow-api` 三个
  location 与 `IMGFLOW_WEB_PORT` / `IMGFLOW_API_PORT` 两个部署变量。

## [v1.12.13] - 2026-08-23

### 变更

- **Listing 采集不再需要 Docker**。以前采不到完整主图组时，界面会让你去装 Docker Desktop
  再起一套采集服务（`amazon-image-workflow`），安装脚本也会主动劝装 —— 为一个兜底
  多背几个 GB 和一次镜像构建。现在整条采集链都在 IvyeaOps 自己进程里：
  **本机 curl 直连 Amazon → 本机浏览器（Chrome / Edge / Chromium）无头渲染 → Sorftime 单图兜底**。
  Windows 自带 Edge，等于这一层不用装任何东西；本机确实没有浏览器时会明说少了哪一档。

  连带修掉：新建 Listing 项目时会先去连那个 Docker 服务，没装的人**每次新建都要干等一次
  连接超时**；「系统配置」里那个只为它存在的 `imgflow_url` 也一并去掉了。

### 新增

- **成图可以直接下 PSD 了**。「③ 视觉套图」的单张检视区和「④ 交付」的成图墙都加了
  PSD 下载按钮（成图墙同时给 PNG / PSD 两个）。PSD 里是**两层**：
  成图本身，加一层默认隐藏的产品真值白底图（换产品、抠图重排时直接可用）。
  画面上的英文是图片模型直接写进像素的，我们没有文字层可以还原 —— 与其编几个假图层，
  不如给你一个诚实的分层文件。

## [v1.12.12] - 2026-08-23

### 变更

- **安装和更新 IvyeaAgent 时自动带上飞书接收端所需的依赖**，配完飞书就能用，
  不用再点「一键安装接收端」，也不用开终端。接收端和巡检节拍器现在跟着
  IvyeaAgent 的服务一起跑（agent v1.15.13）。

  少了这个依赖的后果是：卡片收得到、一点按钮什么都不发生，而且不报错 ——
  缺的东西不在用户机器上，报错也就无从产生。

## [v1.12.11] - 2026-08-23

### 修复

- **配置页现在会把"缺件"直接变成一个按钮**。飞书接收端和巡检触发器这两样
  以前只能开终端装 —— 对只用网页的人，等于这两个功能不存在：卡片按钮点了没反应、
  巡检开关打开了也永远不触发，而且都不会报错。现在检测到缺就给红色提示条 +
  「一键安装接收端」/「一键启用触发器」，装完自己刷新状态。
  提示写的是后果不是状态：「卡片按钮现在点了没反应」比「relay 未运行」有用。

## [v1.12.10] - 2026-08-23

### 新增

- **系统配置里能填亚马逊官方 API 了**（SP-API + Ads API）。填 LWA 凭据和站点，
  保存即用：巡检规则自动改吃官方数据，官方优先、领星兜底 ——
  同一个站点两边填同一个 SID 就会自动接上；只用亚马逊、完全不用领星也能跑。
  站点从下拉里选（不用手抄 `A1F83G8C2ARO7P` 这种串），广告档案 ID 可以点
  「列出广告档案」直接看；「自检」会真的换一次 token、真打一次库存接口、
  真列一次广告档案，逐步告诉你卡在哪 —— 最常见的是「SP-API 批下来了、
  广告还在排队」，那时库存那半边照样能用。

  凭据只存 IvyeaAgent 一侧，ops 不留副本：这里没有"agent 挂了也要能用"的场景，
  存两份只会长期不一致。**前提是你得先有亚马逊开发者账号并通过应用审批**，
  周期可能数周，越早申请越好。

- **飞书配置搬进了系统配置页，一处填完四件事都能用**。以前这里只有一个「飞书通知」
  区块、且藏在「高级选项」里，实际只喂本机 CPU 告警一条链路；店铺巡检卡片、
  审批按钮、飞书对话那三条各自读 IvyeaAgent 与 relay 的配置文件，界面上完全看不见。
  同一个飞书应用要在三个地方各填一遍，任何一处漏填的表现都一样：
  「保存成功，但就是收不到消息」，没有任何报错。

  现在凭据只填一次，保存时自动同步给 IvyeaAgent。区块本身也从折叠区提到了页面主干，
  并且带一条**按真实状态点亮的 7 步向导**（凭据 → 权限 → 收消息的群 → 谁能点审批 →
  长连接 relay → 巡检开关 → 发一条真消息验收）。每一步的 ✓ 都来自可核实的状态，
  不是"你点过下一步"。

- **能力矩阵**：文本告警 / 交互卡片 / 点按钮改领星 / 飞书对话 / 巡检推送，
  哪条通、哪条差什么，一眼看到。最常见的误会是只配了群机器人 Webhook：
  它能发文本，但**没有回调通道，永远点不了按钮**——现在这句话就写在界面上。

- **审批人可以从群成员里勾选**，不用再去飞书后台抄 `ou_` 开头的 ID。
  白名单存在 IvyeaAgent 侧，改完 relay 立刻生效，不用重启。
  留空仍然是「谁都不能点」——改钱的权限不设默认放行。

- **店铺巡检的开关也在这里**，一档一块：实时层 L1（默认每小时）、日内层 L2（每 12 小时）、
  每日早报、每周周报、每月月报，各自开关、各自调间隔，每一档写清它在管什么；
  范围可选全部店铺或指定 SID。应用时会**收编已有的同类任务**，
  避免手工注册过的单店任务和新的全店任务重复推送。
  档位清单和默认间隔**由 IvyeaAgent 给**，界面不再写第二份默认值 ——
  两处各写一份时，实际生效的永远是小的那个，而且没人记得改另一处。

### 变更

- 「高级选项」的副标题不再宣称包含飞书 —— 它已经搬走了。

### 修复

- **任务台把已登录的订阅账号显示成「未配置密钥 · 去登录」**。Codex / Claude 订阅 /
  Gemini CLI 这类走订阅登录的，登录成功后状态是 `authenticated`，而模型选择器的
  就绪判定只认 `configured` 和 `expired+refresh` —— 连**已过期**（靠 refresh 自动续）
  都算就绪，唯独刚登录成功的不算，纯属遗漏。于是系统配置显示"已登录"、
  任务台却让你去登录，点进去发现已经登录了。能力总览页的「已配置」标签同一个毛病。

- **领星 MCP 地址默认写成了 http**。它会 302 跳到 https，而客户端默认不跟随重定向
  （POST 更不会）—— 表现是"地址填得对、key 也对，就是连不上"。默认值改成 https，
  并在**读取时**纠正：只改默认值救不了库里已经存了 http 的机器。
  自建/内网的 http 地址不动，那是用户自己的选择。

- **领星 MCP key 保存后输入框变空、只显示「已配置」，看着像没存上**。
  密钥保存后不回显是有意的（和 AppSecret 一样），但措辞没说清。
  现在与 AppSecret 统一为「已配置，留空不改」，输入框占位符显示 `••••••••（已保存）`，
  保存提示也会写明"已加密存库，输入框按惯例清空"。

## [v1.12.9] - 2026-08-22

### 新增

- **服务器监控的 Token 统计换成了 GitHub 贡献图那样的日历热力图**。原来是一条只画 14 天的
  柱状图，看不出用量分布；现在一格一天、最多铺满 26 周，鼠标停在格子上能看到当天的
  输入/输出/缓存、会话数和费用。深浅按分位数分档，不按最大值线性分 —— 日用量从几万到
  十几亿跨四个数量级，线性分档会把一半的日子压成最浅一格，整张图看着像没在用。
- **系统配置页顶部多了「说明」开关**。嫌每一项下面的说明文字碍事，点一下全收起来，
  只留标签和输入框，页面短掉两成；关过一次就记住，下次进来还是收着的。
  默认仍是显示 —— 那些说明里写着「登录 sorftime.com → 账户设置 → API」这类取 key 的
  步骤，第一次配置的人需要它。安全提示（比如订阅登录那句「账号存在服务器上、由
  IvyeaAgent 全局共用」）不受开关影响，一直都在。

### 修复

- **服务器终端在手机上点开终端列表是一片黑、几条终端的名字叠在一起**。列表项被误当成
  遮罩，每一项都变成了整屏半透明黑色，叠在一起把抽屉刷黑。
- **手机端多处卡片比屏幕宽**：服务器监控的 Token 用量卡、知识库工作台「页面」里的文件行。
  表格现在在自己的框里横向滚动，不再把整块内容顶出屏幕。
- **用户管理在手机上没法用** —— 六列表格塞不进屏幕，「状态」被挤成两行、「操作」那一列
  整个滚到屏幕外。现在窄屏下一个用户一张卡片，六项信息和全部按钮都在。
- **右下角悬浮球里，跑完一轮后底部的统计信息叠在上下文进度条上**（「1 轮 · 6 步」和
  「用时」压成一团，最右边的 token 用量跑出面板）。

### 变更

- **手机端任务台输入框底下压回一行**。工作区和审批档位只留图标（三档各有各的形状：
  只读=眼睛、审批放行=盾、完全放行=闪电，配色和边框也不同），模型名照常显示、太长才
  省略。以前这一排要占两行，第一行右边还空着一大片。平板和桌面不变，文字照旧。
- **运营驾驶舱、打法推荐的顶栏在手机上重新对齐**：数据源和站点两个下拉平分整行，
  「大盘流量」不再在标签页和面板里各写一遍，「添加类目基线」输入框不再被截成半截，
  日/周/月 那个三档开关也不再占满整行。
- **能力市场的技能卡片改成等高**，简介超过三行用省略号收尾 —— 以前同一行里简介短的卡片
  下半截全是空白，行与行也高低不齐。卡片名和简介的字号拉开了层级。

## [v1.12.8] - 2026-08-21

### 新增

- **右下角悬浮球换成了任务台本体**。以前它是另一份简化实现：只有流式正文和一行工具叙述，
  没有审批档位、没有写操作确认卡、没有执行步骤流、没有模型切换、没有附图和 @ 引用 ——
  同一个 Agent 换个入口能力差一大截。现在面板里直接渲染任务台（嵌入模式），
  确认卡、步骤流、待办、上下文进度条、统计条、模型切换、`/` 命令全都在；
  以后任务台加什么，悬浮球自动就有。收起面板不再丢掉正在跑的那一轮，翻历史也不会打断它。
- **Kimi Code 订阅可以授权登录**（系统配置 → 订阅登录）。走设备码，和 Qwen / Codex 一样：
  显示一段代码，去授权页确认完这边自动完成。需要 IvyeaAgent ≥ v1.15.6。
- **GLM Coding Plan 加了两个专用选项**（Z.AI / 智谱）。

### 修复

- **GLM 订阅此前根本接不上**。Coding Plan 官方要求用 coding 专用地址
  `/api/coding/paas/v4`，而配置里给的是通用地址 `/api/paas/v4` —— 拿订阅的 key 填进去
  不通，报错还完全指不到"地址填错了"上。现在「GLM Coding Plan」在 Provider 列表里
  单列两条，选中即用对地址；普通 API key 仍然用原来那两条。

- **订阅制模型可以直接在网页上登录了**（系统配置 → 订阅登录，仅管理员）。Claude 订阅、
  OpenAI Codex、Gemini Code Assist、Qwen、GitHub Copilot 这几家不是填 API Key 而是要走一次
  授权，此前只能去 IvyeaAgent 的命令行敲 `ivyea model auth <id> --login` —— 不会用命令行的人
  等于接不上自己已经付过钱的订阅。现在按流程分三种引导：Qwen / Codex 显示一段大号代码，
  去授权页输完这边自动完成；Claude / Gemini 给授权链接，把回调内容整段粘回来；Copilot 填
  一个 GitHub Token。登录完成后它们会出现在任务台模型选择器的「已配置」分组里。
  需要 IvyeaAgent ≥ v1.15.5。

- **任务台的模型芯片可以直接换主脑了**。点输入框右下角那枚显示模型名的芯片（或在输入框里
  打 `/model`），弹出已配置的和中转商支持的模型清单，带搜索。选中的模型**只影响当前会话**
  —— 别的用户和定时任务照旧用全局主脑。想真的改全局，面板底部另有「设为默认」，点两下确认。
  需要 IvyeaAgent ≥ v1.15.4；更老的版本仍然只跳「系统配置」，不会给一个点了没反应的假开关。
- **系统配置里的模型名不用手打了**。主脑 / 全局兜底 / 视觉复核 / 生图四个槽位的「模型名称」
  右边多了一个下拉，列出这套账号当前真正支持的模型；视觉槽和生图槽默认只列可能用得上的
  那几个（可切「显示全部」）。中转商拉不到清单时（比如 Apimart 余额不足会返回 402）会说明
  原因，输入框照旧可以手输，不挡人。
- **「沿用主脑账号」/「沿用兜底账号」**：全局兜底和视觉复核两个槽位一键把 Provider、密钥、
  地址抄过来，只剩挑一个模型。此前每个槽位都要把这四样各填一遍。

---

## [v1.12.7] - 2026-08-21

### 修复

- **贴图发送后，图不再赖在输入框里**。图和 `@` 引用现在和文字一起、在**按下回车那一刻**
  清空。此前它们要等整轮跑完才清，而一轮动辄几分钟 —— 中止或断链的轮次更是压根不清，
  图会一直粘到下一轮上。
- **模型不再否认自己收到过图**。附图读出来的文字此前塞在系统提示里，而系统提示每轮
  重建、落盘时被本轮那份覆盖：贴图那一轮答得好好的，下一轮问"你刚才是怎么看到那张图的"，
  它会说自己没收到过图、上一轮是编的。现在这段文字跟着这一轮的提问一起进历史和存档，
  多轮追问都还在，模型也答得出是哪个视觉模型代读的（需 IvyeaAgent ≥ v1.15.3；
  老版本自动退回原来的方式）。
- **会话记录里看得见自己发的图**。用户那条消息上方现在显示附图缩略图，刷新、换台机器
  打开同一条历史会话也还在（图片本体一直留在服务器上，只有句柄进模型）。太早的历史图
  （只保留最近 200 张）取不回来时那一格直接摘掉，不留碎图。

---

## [v1.12.6] - 2026-08-21

### 变更

- **默认主题换成「琉璃·浅」**。只影响没选过主题的新用户 —— 已经在用的人手上是
  什么还是什么，这次没有推迁移。想换的在左下角账户菜单 → 主题里选。

- **侧栏不再有「系统配置」**。左下角账户菜单里本来就有一个，而且那个入口开的是
  对话框（和整页设置是同一个组件、同一套内容），改配置不必把人从当前工作里赶出去。
  同一件事两个入口，迟早各自演化。`/hub-settings` 这个地址照旧可用，深链和别处的
  「前往系统配置」都不受影响。

---

## [v1.12.5] - 2026-08-21

### 修复

- **滚到底之后，最后那点内容不再蒙着一层灰**。对话区底部那层渐隐（意思是"下面还有"）
  以前是无条件挂着的，已经到底了照样罩在最后 44px 上，把回答的末行和「复制 /
  重新生成」那一行洗成浅灰 —— 看起来像渲染糊了。现在只在没滚到底时出现。

- **「重新生成」在多轮回答的最后一段也会出现了**。此前只看紧邻的上一格是不是提问，
  而一次提问常常对应好几段回答（Agent 边做边说，中间插着执行过程），于是最后一段
  底下只剩一个「复制」。现在往回找最近的那条提问。

- **Token 统计终于算对了 —— 缓存也是 token**。此前「总计」只算输入+输出，把缓存读写
  整个丢掉了。各家工具上报口径不一样，这么算等于把 Claude 的量抹成零、把 Codex 的
  照单全收（Codex 上报的 input 本身就含缓存，实测 96.5% 是缓存）。结果就是页面长期
  显示"Claude 用得比 Codex 少一个量级"，而真实情况**正好相反**。
  本机全量历史：Claude Code 从 1.07 亿修正为 320.0 亿（低估 298 倍），排行榜从
  "Codex 是 Claude 的 18 倍"翻转成"Claude 是 Codex 的 17 倍"。
  日/周/月明细表新增「缓存」列，累计卡片标明「含缓存读写」，可以自己对账。
  **升级后这些数字会突然变大一两个量级（含顶栏的本月 token），这是修正不是异常。**

- **参考金额按官方价目表重算**。Anthropic 一档此前写的是早已作废的旧价（opus 15/75），
  实际是 5/25，成本被高估 3 倍；而 Claude Opus 5 / Fable 5 / Sonnet 5、DeepSeek V4、
  gpt-5-codex 等现役型号压根不在表里，落到兜底价被反向低估。现已补齐。

- **模型分布里不再出现 `<synthetic>`**。此前取会话文件里第一个模型名，会取到
  Claude Code 为配额提示/报错本地构造的假名字，本机有 55 亿 token 挂在这个不存在的
  "模型"下。现按 token 量取众数，历史归档数据也会在启动时自动并进 `claude-code`
  （迁移幂等，总量不变）。

- **侧边栏「工作区」下的搜索框加了放大镜图标，且不再挤成一条**。它满宽、没内容时
  就是一块空板子，光靠占位文字挂在左上角读不出"这是搜索"；图标钉在左侧把它锚住。字号刻度在 2026-08-17 重排成阅读尺度后，
  这个框的内边距还停在旧尺寸，于是文字把框撑满、看着像"字太大"；它还是侧栏里唯一一个
  左右缩进对不齐的元素（12px，其余一律 8px）。现在框高与左右边沿都跟导航项对齐，
  字号退到会话标题之下 —— "工作区 / 搜索 / 会话列表"重新是三级而不是三样抢一样。
  同一区块的「来源筛选」和「加载更多」以及「新建工作区」输入框一并对齐。

- **工作区的会话计数不再骗人**。侧栏此前把"当前这页里属于它的条数"当成计数显示，
  于是一个有 211 条会话的工作区在只加载了 60 条时写着 60 —— 看着像会话丢了。
  现在显示服务端在分页前数出的真实条数。

- **折叠了就不再冒「加载更多」**。此前只要还有没加载的会话就挂着这个按钮，哪怕
  唯一有会话的工作区是折叠的 —— 点了什么都不会变，因为多出来的会话全落进那个
  折叠的组里。现在只在"有展开的工作区还没加载完"时出现。

### 新增

- **界面字体可以换成自带字库了**（设置 → 外观 / 显示 → 字体）：
  - **「Inter + 系统中文 · 推荐」** —— 数字、ASIN、SKU、型号、百分比这些拉丁字符
    换成 Inter，汉字仍走系统里最好的那支（苹方 / 微软雅黑）。中文界面里有一大半
    字符其实是拉丁的，而中文字体自带的拉丁字形是配角。只多下 48KB。
  - **「思源黑体 · 内置字库」** —— 汉字也不看用户机器脸色，Mac / Windows / 安卓
    观感完全一致。首次约 2MB。
  - 顺带修好了原来那档**「思源黑体」**：它只写了字体名，而原装 Windows 上根本
    没装这个字体，选了会一路回落到微软雅黑 —— 也就是选了没反应。现在指向内置字库。
  - 默认档「跟随主题」不受影响，**一个字节都不会下载**。

- **回答末尾多了一行动作**：复制 / 重新生成。此前一段回答的最后一行文字之后什么
  都没有，紧接着就是输入框。「重新生成」是用同一个问题**再跑一轮**，上面那轮留着 ——
  它的执行过程和审批记录是真发生过的，不该被界面抹掉。

- **新建工作区的绑定目录可以直接选了**，不用手打路径。点「选择绑定目录」弹出目录
  浏览器：逐级进入、上一级、直接输入路径、新建文件夹、显示隐藏文件。路径打错不会
  当场报错、要等 Agent 真去读写文件时才炸，那时候人早忘了自己填过什么。
  （浏览服务器目录仅管理员可用，非管理员这里照旧不提供绑定目录。）

- **侧栏「新建任务」做成了一块卡片按钮**（带边框、圆角、内容居中，图标换成 ⊕）。
  此前它和下面的一级导航项长得一模一样，只靠"字是绿的"区分 —— 混在一列里看不出
  这是整条侧栏唯一的主动作。

- **任务台「执行过程」重排**：
  - 图标全部换成同一套线性图标。此前用的是 ✓ ⊙ ✻ ☰ ▤ ⚑ ⑂ 这些**字符**，粗细跟着
    正文字体走、和中文标签差一两像素对不齐，而其中几个在原装 Windows 的中文字体里
    干脆没有（截图里那个像 └ 的东西就是缺字回退出来的）。
  - 常用工具各有各的形状 —— 联网、抓网页、读文件、写文件、执行命令、搜索、记忆，
    一屏几十行的时候扫一眼形状就知道在干什么。
  - 头部「执行过程」和下面每一行的类型名对齐到同一条竖线上；左边那条杵着的竖线
    去掉了 —— 它既不穿过藤叶也不穿过 ✓，不是时间轴，只是一根线。

- **正文和输入框现在是同一条居中的列**。此前对话区和输入坞各自铺满整个宽度，而
  回答被一条 92% 的宽度上限从**左边**顶着截短 —— 于是正文左边缘和输入框齐平、
  右边缘却短一截，整块看起来是歪的。现在两者上下两端完全对齐（静谧/琉璃 720px，
  其余主题 880px）。

- **会话里的输入框浮起来了**：更大的圆角 + 一层很轻的投影，和欢迎页那只一致；
  输入坞不再画横贯全宽的顶边线（线和投影是两种分层语言，一起上会打架）。
  空输入时的发送键**保留品牌色**（调淡），此前是纯灰底灰前景，读起来像坏了。

- **侧栏「工作区」这一块重排了**：
  - 头部收成三个图标 —— 搜索 / 按来源筛选 / 新建工作区。搜索框和筛选 chip 不再
    常驻，各由图标唤出；它们摊在那儿时这一块是"标题 / 满宽输入框 / 一排 chip /
    列表"四层，而九成时间用户只是想看一眼列表。筛选开着时图标高亮，免得列表被一个
    收起来的筛选器过滤着还不知道。
  - 工作区行加了文件夹图标，展开态用打开的文件夹。
  - 会话行缩进到工作区名下面。此前会话标题比它的父级还靠左，看着是一堆东西平铺着，
    没有从属关系。

- **Token 统计接入两个此前完全没统计的工具**：
  - **IvyeaAgent**（`~/.ivyea/sessions`）—— 它现在是自动链路的主脑，却一直不在统计里。
  - **DeepSeek Harness**（`~/.dsh/sessions`）—— 需要系统装了 `zstd` 命令才能读，
    没装则在「数据源覆盖」里明示跳过，不会静默按 0 计。

  两者的路径都可以在系统配置里改，留空则该源不启用。

---

## [v1.12.4] - 2026-08-21

### 新增

- **新主题「琉璃」两套（浅 / 深）**。在账户菜单 → 主题里选 `◌ 琉璃·浅` / `◍ 琉璃·深`。
  它和「静谧」的分歧不在配色，在**排版和层次**：
  - 正文 16px、默认字重 Medium、文字颜色整体压深一档 —— 治的是"整屏发灰"。
    大段正文（回答、Markdown、表格）此前挂在次级灰上，现在回到墨色。
  - 页面标题 26px、首屏标题 34px，中文标题不做负字距（挤在一起是上一版的毛病）。
    **大字用轻字重、小字用重字重**，让一屏上所有标题的视觉重量齐平。
  - 侧栏选中态是**染色胶囊**（品牌绿底 + 绿字），不再是一块中性灰 —— 灰底分不出
    "选中"和"鼠标悬停"。侧栏导航项和下面的会话标题现在是同一个墨色。
  - 菜单、浮层、模态、⌘K、toast、移动端侧栏是**真玻璃**（背后内容实时模糊）。
    卡片和面板有很轻的投影，鼠标悬停时抬起 1px。
  - 弹出和按压有物理感：出现带一点回弹，按下去整体缩一点；开了系统的"减弱动态效果"
    则只保留淡入淡出。

### 变更

- **外观设置里字重的「标准」档改名「跟随主题（默认）」**，含义也跟着变：它现在表示
  "让主题决定正文字重"，而不是写死 400。手动选「中等」/「加粗」照旧覆盖主题。
  其余 17 套主题没有定义自己的字重，观感与此前完全一致。

---

## [v1.12.3] - 2026-08-20

> 捆绑 **IvyeaAgent v1.15.2**：跑着的会话立刻进左栏、和亚马逊无关的问题不再被硬套技能、
> 只读档的提示，三件都要 agent 侧的新契约（开跑就落盘、`readonly_blocked`、技能打分修正）。
> 连着更老的 agent 时这三条不生效，界面行为退回改动前 —— 不会报错。

### 新增

- **执行过程铺成一条能读的时间线**（形态对标 DeepSeek Harness）。以前一轮任务只显示一行
  "思考 …最后半句话… 第 15 步"，底下一大片空白 —— 你既不知道刚才那 15 步干了什么，
  也不知道接下来要干什么，只能干等。现在**一件事一行**往下铺：思考、每一次工具调用、
  写了哪个文件、计划更新，一行一件，鼠标停上去看全文，点开看原始参数。
  **每行等高、绝不换行** —— 这是硬约束：会换行的话，流式的思考每来几个字就多一行，
  屏幕上所有文字都会跟着上下跳。
- **执行过程可以一键收起**，收起后只剩一行"执行过程 · 15 步 · 74.0s"。开关是常驻的、
  带文字的（上一版是行尾一个 9px 的小箭头，没人认得出那是开关）。
- **翻上去看历史时，状态跟着你走**。人在底部时时间线就在眼前，不重复显示；一旦往上翻，
  输入框上方会顶出一条状态坞（当前动作 + Agent 排的下一步 + 完成度 + 第几步 + 用时 +
  停止键），点开是完整计划清单。
- **会话标题按内容自动生成**。左栏此前显示你打的第一句话，而第一句常常是"帮我看下这个"
  "继续"，十条会话六条重名，只能一条条点开找。现在一轮结束后由模型起一个说清楚
  「这段对话在做什么」的短标题。**你手动改过的名字永远不会被覆盖**；起名失败就还是
  显示第一句话。
- **历史会话也看得到用时 / 输入 / 输出**。这些数以前只活在跑那一轮的浏览器内存里，
  刷新一下就没了，打开旧会话只剩"几轮几步"。现在整条会话的累计账随存档落盘
  （需要 IvyeaAgent ≥ 本次版本；更早存下的会话没有这笔账，仍然只显示几轮几步）。

### 变更

- **「+」按钮选中图片时，直接给 AI 看，不再当文档塞进知识库**。此前不管选的是什么都走
  知识库，于是"传张截图问这是什么"变成了：模型只拿到一个文件名，然后在磁盘上到处找它、
  找不到，最后说"我看不见这张图"。现在图片和粘贴/拖拽走同一条视觉链路，文档才进知识库；
  一次也可以选多张。
- **思考中的图标换成生长的常春藤**（品牌绿）。原来是一个紫色星号在原地转圈 —— 转圈是
  "进度未知"的通用符号，和这个产品没有关系。
- 首屏标题改为「意念所至，行动随行」，输入框提示语改为「告诉 Ivyea 你想做什么，剩下的
  交给我……」。

### 修复

- **执行过程那一块不再参差不齐**。思考行没有状态点，旧的弹性布局下它后面的每一列都
  整体左移一格，一屏看下来行行错位。现在每行按固定列排（状态 / 图标 / 类型 / 摘要 /
  耗时），所有行的每一列都从同一个位置起。
- **跑着的会话立刻出现在左栏**，不用等这一轮跑完。以前会话只在一轮结束时才落盘，
  于是跑到一半切去别的页面再回来，这段对话就找不回来了 —— 严重时"回到几小时前的
  某个时间点，之后的全部消失"。（需要 IvyeaAgent ≥ 本次版本。）
- **和亚马逊无关的问题不再被硬套上亚马逊技能**。中文分词把"为什么"切成两半，正好撞上
  技能触发词「为什么卖不好」，于是问代码、问报错、问服务器都会先匹配上一本 ASIN 审计
  手册，然后整轮被它带着跑，结尾还要引用知识。（需要 IvyeaAgent ≥ 本次版本。）
- **只读档挡下写操作时，界面直接说清楚**。只读档只分析不改动，**也不会产生待审批项** ——
  以前用户只看到模型转述的一句"被拦截"，然后跑去「待审批」页空等。现在这一轮下面会出现
  一条提示，写明是哪一档挡的、待审批页看不到东西是正常的，并且给一个按钮直接换成
  「审批放行」。
- **任务台里新开的会话不会再"切走一趟就没了"**。以前在空白任务台发第一条指令，会话 id
  只存在内存里，切到别的板块再回来（组件重建）就没有依据恢复会话，落地的是一片空白 ——
  对话其实一个字都没丢，但看起来像那条指令压根没发出去，只能再打一遍。现在第一条消息发出
  去就把会话写进地址栏：刷新、把链接发给别人、以及从侧边栏点回「任务台」，三条路都回到
  同一条会话；侧边栏的「任务台」也会记住刚才开着的那一条。「新建任务」照旧是干净的空白。
- **待审批不再挂着点不动的僵尸卡片**。审批记录此前只有在决策或超时回到本机时才销账，
  而关掉页面、断链、Agent 重启这三种情况下这一步在 Agent 那边早就收摊了 —— 于是会话都
  结束几天了，「待审批」里还留着一张点了只会报错的卡片。现在每次打开这一页都拿 Agent
  那边"真的还在等谁点"的清单对一次账。（问不到 Agent 时不动任何一条：宁可多显示一张
  过期卡片，也不能把真正等着的审批清掉。）
- **待审批的「去看完整上下文」真的跳到那条会话了**。此前它一律跳到空白的任务台，
  等于什么上下文也没看到。
- **回答的最后一句不会再被吞掉**。收尾的那几个字和结束事件常常在同一个网络分片里到达，
  此前收到结束事件会把还没落地的那一帧文字直接丢弃 —— 于是 AI 不回传规范终稿的那几档
  （老版本 IvyeaAgent、兜底通道）里，回答会莫名其妙少最后一段。

## [v1.12.2] - 2026-08-18

> 捆绑 **IvyeaAgent v1.15.1**：审批第三档和上下文进度条都靠 agent 侧的新契约
> （`approval=auto`、`context` 事件）。连着更老的 agent 时，第三档会退回只读、
> 进度条整块不出现 —— 不会画一个编出来的百分比。

### 新增

- **任务台审批改成三档**：**只读** / **审批放行** / **完全放行**。以前只有前两档，
  长任务里"审批放行"意味着每一次写入都要人点一下确认卡，改十几个文件就得守着屏幕点
  十几次。「完全放行」是**一次性授权这一轮**，写操作直接执行。这一档在输入框里是红色
  加闪电图标的芯片，简约皮肤下也保留边框和底色 —— 它必须一眼看得出来。
  智能体预设（能力市场）同步支持第三档。
- **上下文进度条**。输入框下面多了一条细进度条和百分比：这条会话把模型的上下文窗口
  用掉多少了。点开是细账 —— 系统提示词 / 工具 / 对话消息各占多少，以及"窗口快满了，
  新开一轮会更快也更准"的提示。数字是**估算**（细账里写明了），老 agent 不回报这项时
  整块不显示。**打开历史会话就有**（由会话详情带回整份存档的占用），切换会话立刻换成
  那一条的数、新建任务清空 —— 不会把上一条会话的数留在屏幕上冒充当前会话。

### 变更

- **输入框里的「自动选技能」下拉去掉了**。技能本来就按对话自动匹配，那个下拉的默认值
  就叫"自动选技能"，手动挑一个反而是把自动匹配**关掉** —— 一个越用越错的控件。
  需要钉死某个技能时用 `/` 命令，定时任务那边的技能选择不受影响。
- **会话细账默认摊开，而且永远只占一行**。以前默认只露两项（几轮几步 + 用时），
  其余六项藏在「细账」按钮后面 —— 一轮跑完想知道钱花在哪还得再点一下。现在整行
  （上下文进度条 + 轮次 / 用时 / LLM 耗时 / 首字 / 速度 / 缓存命中 / token）
  一次摊开，**装不下就缩字号，绝不换行**：折行会把输入框整块往上顶，页面在跑任务的
  过程中自己跳一下。窄到手机竖屏时缩到下限还装不下，那一行可以横向滑动，一项都不丢。
- **输入框底栏和统计条的字号重排**。芯片（工作区 / 审批档位）此前和模型名"同一档"
  —— 因为「静谧」「门道」这两套主题把全局的 17 档字号压成 4 档，`--fs-105` 和 `--fs-10`
  落进同一个 14.5px，紧挨着 16px 的正文，整条底栏比输入区本身还抢眼。现在底栏按
  **相对正文的比例**取字号（芯片 .82em、统计条与进度条 .76em），四套刻度下都成立：
  静谧主题 16 / 13.1 / 12.2px，经典主题几乎逐像素不变。统计条与进度条并成一行、
  **随内容长短居中**在输入框下方。
- **输入框底栏重排**：左边是"这一轮怎么跑"（附件 / 工作区 / 审批档位 / 人设），
  右边是"用谁跑、发不发"（模型 / 发送）。芯片改成无框式、加了图标，发送键换成
  实心圆形箭头。芯片一多就换行、把发送键顶到第二行的老毛病一并修掉（手机上仍然折行，
  但会先把模型名收成图标，绝不裁掉审批档位）。
- **芯片下拉浮层重做**：选项标题和说明分两行、说明整句显示、当前档位带对勾。
  以前说明和标题挤在一行且不换行，最该看清的那半句被裁成「Agent 只分析和给方案，绝不改…」。

### 修复

- **「系统配置」弹窗里的字体选择点了没反应**。下拉浮层是 portal 到 `<body>` 的
  （不这样会被 overflow 祖先裁掉），于是它和弹窗是同级兄弟、谁在上面只看 z-index ——
  浮层 300、弹窗 9000，浮层**画在弹窗背面**：箭头翻成了 ▴、`elementFromPoint` 却打在
  弹窗的卡片上。现在浮层（含手机端抽屉）压过一切对话框。同一只弹窗里的令牌有效期等
  下拉一并修好。
- **侧边栏「全部工具」展开后，会话列表整块消失、工具树自己也滚不动**。上一版侧栏分成
  固定区/会话区/收纳区三段，而「全部工具」一展开固定区就长到 949px —— 比整条导航
  （791px）还高，会话区被压成 0 高。现在**只冻结「新建任务」这一栏**，一级项、全部工具、
  会话、我的工具都在同一条滚动里（对标 DeepSeek Harness 的侧栏）。
- 顺带修掉"收起「全部工具」时只有下半截能滚"—— 同一条侧栏两种滚动行为。

---

## [v1.12.1] - 2026-08-18

> 离线包捆绑 **IvyeaAgent v1.15.0**：那一版把"一句「测试」跑 2 分 16 秒"的老毛病
> 根治了，并按请求性质分了三条执行路线，闲聊类问题现在 2~5 秒内答完。

### 修复

- **输入框越打越大**。首屏那只输入框每敲一个字就长一截（实测 106→132→185px，
  最后顶到 200 上限）。自适应高度那段有个正反馈：`scrollHeight` 取的是
  `max(内容, 盒子内高)`，而首屏那只有 `min-height`，量出来永远从下限起步；
  代码又拿这个高度反推 `rows`，rows 抬高固有高度、下次量得更大。现在量之前先摘掉
  下限（量的是内容），rows 恒为 1。
- **「新建任务」「全部工具」整行都能点了**。`<button>` 在 Chrome 里即使
  `display:flex` 也按 fit-content 量宽（同类的 `<a>` 是铺满的），于是这两项**只有
  文字那一小块**可点，右边一大截是死区；「15」这个数量也因此贴在标题后面而不是行尾。
- **一段话滚到输入框底下不再被齐刷刷切一刀**（渐隐高度不足一行）。
- **新会话立刻出现在左栏**，不用刷新整页。以前只在**整轮跑完**时才刷新一次，
  而一轮动辄几分钟。
- **一次贴多张图时，刚贴的那张可能被当成"最旧的"清掉**，随后 agent 一调作图就报
  「附图引用已过期或不存在」。图落盘时的文件名 = 毫秒时间戳 + 随机尾巴，清理按文件名
  排序 —— 而一次贴 6 张在快机器上会全落进同一毫秒，前缀完全相同，排序就退回到那条
  随机尾巴。实测旧实现 40 次里有 **27 次**把最后贴的那张删掉。现在时间戳后面加了
  进程内自增序号，同一毫秒内也有严格先后。
- **深色主题下站标不再是一块白方块**（侧栏、左下角头像、首屏三处）。站标 PNG
  本身是不透明白底，现已抠成透明；浅色主题下逐像素零变化。

### 变更

- **任务台首屏重做**（对标 DeepSeek Harness / ChatGPT 的首屏版式）：输入框放大成
  整屏主角、加一团很淡的氛围光晕、场景入口从两列网格改成居中一行（原来 5 个入口
  必然剩一个落单挂在左下角）。
- **正文和侧栏的文字压深一档**。次级/三级文字原来是 `110 / 156`，其中 156 在纯白上
  只有 2.8:1、连 AA 都不到，而侧栏会话标题、活动行、统计条全挂在这两档上，整屏
  读起来是一片灰。现在 88 / 130（6.9:1 / 4.0:1），会话标题更进一步改用正文色。
- **执行过程那一行清理干净**：去掉与它完全重复的「正在处理 · 用时」行（同一个秒数
  说了两遍，两行还差 11px 缩进）；前面原本"绿色 ⟳ 在转 + 一枚 ✻"两枚图标并排、
  转的那枚跟它描述的事情无关，现在只留一枚 —— 跑的时候转的就是当前这件事自己的
  图标（思考是紫色 ✻），收尾才变 ✓。
- **输入框下方的统计条**默认只留「几轮几步 · 用时」，其余（LLM / 首字 / tok每秒 /
  缓存命中 / 输入输出）收进「细账」点开看；整条跟着输入框居中。老 agent 一项都不
  回报时，它原来会排出六个「—」钉在输入框底下。
- **正文段间距、会话行密度、左下角账户区高度**各松/收一档。
- 侧栏「全部工具」展开后末尾那条「在浮层里打开 ⌘K」删掉 —— ⌘K 和收起态点它开浮层
  这两条路都还在，它是重复的第三个入口。

---

## [v1.12.0] - 2026-08-18

> 本版需要 **IvyeaAgent v1.14.1+**（任务台指挥领星、以及"一句话的活不再被判成复杂任务"
> 都靠它）。离线包已捆绑对应版本。

### 变更

- **Agent 找工具不再兜圈子**。两个坑：领星那 9 个工具注册在 `admin` 模块下，
  Agent 按 `module=lingxing` 查是空的；工具搜索是**整串**子串匹配，
  Agent 打「广告 预算 领星 campaign budget」这种一串关键词必定返回空。
  实测它因此连着换了 5 种问法、调了 7 次工具清单才找到入口。
  现在模块归到 `lingxing`（权限边界不变，非管理员照样看不到），搜索改成按词匹配。
- **在任务台直接指挥领星**。Agent 新增三个工具：`lingxing_datasets`（有哪些数据）、
  `lingxing_read`（读任意数据集：广告活动 / 关键词 / 搜索词报表 / FBA 库存 / ASIN 利润…）、
  `lingxing_operate`（改预算 / 竞价 / 加词 / 否词）。以前它只拿得到"大盘"和"规则引擎候选"
  两个做好的结论，你问"UK 站上周哪个词最费钱"它连数都取不到。
- **新增「Agent 执行档位」**（系统配置 → 领星 → 总开关）：
  - **逐项确认**（默认）：Agent 只建工单，你点了才执行。
  - **自主执行**：Agent 直接改完，护栏、快照、审计、回滚一样不少。
  这个档位对应的设置以前**只在状态里显示、从来没被执行过** —— 界面写着"需要人工确认"，
  实际 Agent 传个参数就能执行。现在它是真的，并且有测试守着「没配过时默认要人确认」。

- **整套界面的排版尺度上调一档**。和 ChatGPT / DeepSeek Harness 并排一比，原来的正文
  10.5~12px 明显偏小、久看吃力，那两家的正文都在 14~16px。门道两套从 10.5/12/13.5/15
  抬到 12/13.5/15/17，静谧两套从 12/13/15/17 抬到 13/14.5/16/18.5。
- **强调色换成品牌绿 `#16a34a`**（logo 里那支嫩芽的颜色）。原来绑的是通用信息蓝，
  于是整套界面的"可点 / 选中 / 进行中"全是蓝的 —— 那不是这个产品的颜色。
  语义蓝仍然是蓝的，两者不混用；深色主题用亮一档的绿保证对比度。
- **「首页」板块改名「运营驾驶舱」**。
- **修 Listing 工作台在手机上步骤条文字重叠**。四个步骤按钮写死 `height:32px` +
  `line-height:1`，手机上一格只有约 84px，「① 素材与洞察」放不下就换行，
  而固定高度会让换出去的那行**直接溢出按钮盒子、压在相邻的字上**。现在放开高度、
  给正常行高、字号降一档，四步仍然一屏可见；页面副标题在手机上收成两行。
- **手机端跟着一起改**：抽屉从 196 加宽到 272（字号上调之后 196 装不下导航项），
  隐藏位移改成 `-100%` 而不是写死的 `-200px`（宽度和位移脱节时，抽屉收起会露出一条边）。
- **侧边栏重做层次**：默认宽度 196 → 264（会话标题基本不再截断）；左上角品牌加大加粗、
  收字距、去掉那条分隔线；导航项从"6px 密排 + 左边一条竖线"改成"圆角整块底 + 更重的字"。
- **「全部工具」移到「定时任务」下面，做成可展开折叠的分组**。它是导航的一部分，
  原来沉在侧栏最底下和账户挤在一起。收起侧栏时点它仍然开浮层。
- **删掉所有页面顶部那行面包屑**（`~/任务台`、`~/能力市场`…）。左边侧栏的高亮项已经
  回答了"我在哪"，再写一遍是重复，还平白占掉 40px。这一条现在只在**真有内容时**才出现
  （板块挂了动作，比如服务器终端的工具条），否则整条消失。
- **任务台首屏重排**：标题 26 → 34px 并收紧字距，输入框加宽到 780px、整体上移，
  场景芯片退成弱提示 —— 原来三样东西在抢同一个焦点。
- **对话页右侧的产物栏只在有产物时出现**。原来六个图标常驻，空会话里就是右边一竖排
  点不出内容的按钮；未打开时也不再画那条左边框。

### 变更

- **左下角的「系统配置」和「使用手册」改成弹窗**，不再整页跳转。这两样都不是"去了另一个
  地方"，而是"在当前工作上方看一眼" —— 跳页会让人丢掉上下文，看完还得想办法回来。
  弹窗左边是目录（系统配置的目录按页面实际分区自动生成）、右边是内容，Esc 或点背景关闭。
  花费芯片、任务台的模型行、能力市场的「去填密钥」也一并改成开弹窗，同一件事只有一种行为。
- **服务器终端页重排**：这一页的动作挂进顶栏，终端列表瘦身收窄。
  终端画面从占视口 **57% 面积变成 65%**（1391×595 → 1455×648）。
  - 顶栏原来只有一行「~/服务器终端」空着 46px，页面自己又画一行把同样的名字写第二遍
    再排按钮 —— 现在合成一行。
  - **终端列表收进顶栏的汉堡下拉**（☰ 当前终端 ▾），页面里不再占一列 ——
    它是"切换到哪个终端"用的，一天点几次，却常年占着整整一列。按钮上直接显示当前终端，
    不打开也知道自己在哪。终端画面因此到 **1659×648（占视口 74%）**。
  - **终端列表项从卡片压成一行**（177px → 33px）。一张卡原来四行，只有「名字 + 在不在跑」
    有用：状态徽标下面又写一遍「服务 active / running」、一段每次都一样的固定说明、
    还有三个和主区头部完全重复的按钮；会话卡则是几乎永远是 /root 的工作目录、
    「[terminal closed] reason=shutdown」这类噪音、和占一整行的完整日期时间。
    现在是「状态点 + 名字 + 状态词」，其余进悬停提示；这一列也从 260px 收到 196px。
  - 终端头部两行压成一行（标题和状态并排）。
  - 移动端不变：那边终端列表本来就是底部抽屉，不是常驻列。

- **知识库工作台大幅精简**：七个标签变四个，按"来这一页要干什么"排 ——
  **搜索**（找一条知识，最高频）→ **页面**（看/改）→ **上传**（新增）→ **治理中心**（审核·覆盖·时效·冲突）。
  - **「对话」标签删了**：它和任务台是同一个引擎、同样注入知识检索，却少了工具、审批、
    步骤时间线和引证渲染。想问知识库在任务台问就行，这一页专心管知识本身。
  - 「概览」那四个统计数字并进页头一行（知识卡数 / 分类数 / 引擎状态），看一眼不值得切标签；
    「设置」收进右上角齿轮。
- **右下角悬浮球只剩对话**。它的「知识库」「状态」两个标签分别重复了知识库工作台和系统配置 ——
  同一件事两个入口，两边还会各自演化。保留它唯一不可替代的那点：在任何板块上不离开当前
  工作就能问一句。

- **左上角改叫「IvyeaOps」**（原来是「个人工作台」）。
- **侧边栏会话列表的时间改成日期数字**：今天的显示时:分，今年的显示月/日，跨年补年份，
  并调淡一档。原来那句「3 小时前 / 2 天前」在一屏几十条时和会话标题抢注意力，
  而它本来只是排序的副产品。
- **「Skill 中心」并入「能力市场」的「技能」标签**，侧边栏里不再单列。
  这两个板块给人的感觉一直是重复的 —— 而真正重复的是**同一批技能被列了三遍**：能力市场的
  只读卡片、Skill 中心的可运行列表、Skill 中心的文件管理，还分在两个板块里。
  - 现在只有一份列表，运行 / 创建 / 管理是同一批技能上的三个动作，用分段控件切换。
  - Agent 内置技能和你自己的技能列在同一屏，按来源给不同动作：内置的「在任务台用」，
    自己的「运行 / 编辑」。
  - 老书签 `/skill-hub` 会自动跳转，连深链一起平移（`?tab=create` → `?tab=skills&seg=create`）。
  - 权限没有变化：「Skill 中心」这项授权仍然存在（显示名改为「技能（运行 / 创建 / 管理）」），
    没有这项权限的成员只看得到 Agent 内置技能。

- **知识库工作台偶发「页面渲染出错」的加固**。接口少给一个字段（`files`/`uploads`/`items`），
  下面的 `.length`/`.map` 就会抛，而 React 的错误边界会把**整页**换成报错、只能刷新 ——
  一个字段缺失不该让整页消失。这几处已改成缺字段时按空列表处理。
- **四个页面对"接口少给字段"更耐受了**（分析工具 / 资讯 / 服务器监控 / 用户管理）。
  和知识库那次同因：拿到的不是数组就直接 `.map`/`.filter`，一炸整页被换成「页面渲染出错」。
  返回数组的接口已在 API 层统一收口 —— 新页面天然就是安全的。
- **前端崩溃现在会报到服务端日志**。错误边界原来只 `console.error`，那条信息只存在于
  用户的浏览器里，维护者这边什么都看不到，只能靠猜。现在崩溃会带上是哪一页、什么报错、
  组件栈落进服务端日志（`journalctl -u ivyea-ops`，搜「前端崩溃」）。
- **右下角悬浮球在浅色主题下不再是一整块黑的**。它自己维护了一套写死的深色调色板，
  只给 `[data-theme="light"]` 配了浅色覆盖 —— 而主题表里有**三个**浅色主题
  （静谧·浅 / 门道·浅 / 月岩），那条覆盖只命中最后一个。现在直接用主题变量，
  16 套主题自动都对。

### 修复

- **账户菜单点「字体与字号」现在真的能到外观设置**。以前点了像是"跳到系统配置首页就没下文"，
  真正的原因是：外观区被折叠在「系统状态与更多设置」里，**元素压根还没渲染出来**。
  现在深链会自动展开那个折叠块，并滚到位置稳定为止（这一页的内容是异步来的，
  滚过去之后上面的分区还会继续变高、把目标一路往下推）。

### 移除

- **终端页的「会话内容快照」没了**，连同后台每 5 分钟一次的自动采集。终端会话的留存归
  「外部智能体」板块管，这里再存一份 tmux 面板截图既重复又没人看。
  终端本身**铺满了空出来的宽度**（原来那一栏占 360px）；收起终端列表时终端占满整行。
  **已经存下来的数据没有删** —— 只是不再产生新的，也不再有界面读它。

---

## [v1.11.0] - 2026-08-17

> 本版需要 **IvyeaAgent v1.14.0+**（技能库挂载靠它）。离线包已捆绑对应版本。

### 新增

- **任务台的回答里能直接看到图了**。以前 Agent 出的图只会显示成一串裸地址 —— 正文渲染器不认
  markdown 图片和链接。现在图就显示在回答里，链接也能点。导出的 HTML 报告同样保留图片。
- **贴一张图，说怎么改，就是在你这张图上改**。附图会被交给作图链路当原图（真·图生图，保留原图
  内容），不再只是被视觉模型读成文字。点回答里的任意一张图，就把它收进输入框当下一轮的原图，
  可以一轮轮改下去。
- **IvyeaAgent 没起来时，任务台还能纯聊**。自动退回「全局兜底大模型」那条多 provider 链，
  时间线上会明确标出这一轮走的是备用通道（无工具、不进会话库）。

- **Skill 中心的 amazon 技能现在能被任务台自动匹配到了**。以前这台机器上有两套互不相通的
  技能库：Skill 中心里建的技能，任务台怎么问都匹配不到 —— 界面上还没有任何地方解释这件事。
  现在技能库**原地挂**给 IvyeaAgent（需 IvyeaAgent v1.14+），说需求时自动命中，
  连技能里的脚本和参考文档它也读得到。**改完立即生效，没有同步这一步。**
  Skill 中心「管理」页新增一条状态，显示挂了几个、必要时可重新挂载。
  - 只挂 amazon 分类：全库近百个技能里有一堆和亚马逊运营无关的，全挂上去只会淹掉匹配。
    其余技能照旧在 Skill 中心「工具」页手动运行。
  - **仍然是只读的**：技能里的脚本是给模型读的参考资料，不是执行许可。
  - 技能作者可以在 SKILL.md 的 frontmatter 里写 `triggers: [搜索词, 否词]` 指定什么话
    该命中这个技能。**写成短词**，别写成「调研报告、选品调研、市场分析」这样的整串
    或者「帮我分析这个类目」这种口语 —— 那样会把不相干的提问也拉进来。

### 修复

- **能力市场不再对没有权限的用户显示一个必然报错的首屏**。「社区市场」需要 Skill 中心权限，
  而没有这个权限的成员打开能力市场，第一屏拿到的是「连不上门道社区」—— 明明是权限不够，
  看着像社区挂了。现在这一格连同「Skill 中心技能」区块会直接隐藏，落到「技能」页。
- **能力市场里的技能库路径说明写错了**。标着 `~/.hermes/skills`，实际早就迁到工作台数据
  目录下了，照着那行字去找文件会扑空。

### 移除

- **「AI 问答」和「AI 生图」两个板块并入任务台**，侧边栏里不再单列。
  - AI 问答本来就是任务台同一个 agent、同一个会话库，只是不带工具那一档 —— 直接在任务台问即可。
  - 作图说一句「画一张主图」就行，任务台会自动调同一条生图链路（模型/Key 仍在「系统配置 →
    图片生成服务」里配，没有变）。
  - **历史对话一条没丢**：过去在 AI 问答里的会话仍在任务台左栏，可按「AI 问答」来源筛选、
    点开继续聊。老书签 `/assistant`、`/imagegen` 会自动跳到任务台。

## [v1.10.1] - 2026-08-16

接上一版把 GBrain 摘干净之后的收尾，清掉它留下的最后几处痕迹。

### 移除

- **系统状态里的「兼容 · Ollama Embedding」没了**。那一行和它的安装按钮是给 GBrain 的语义检索用的（按钮拉的就是 `ollama pull nomic-embed-text`，400MB+），而 IvyeaAgent 的语义检索是随包自带的，装完即用、不需要任何服务。
  - 知识库页面那条「前往系统配置 → 智能体 → 知识库语义检索 → 选择服务商（Ollama 本地免费）」的提示同时删掉 —— **它指向的配置区在 v1.8.0 就已经不存在了**，点过去什么都没有。
  - 仍然可以把 Ollama 当**本地大模型**用（首启向导里那条「装 Ollama 之后提供商选自定义」照常有效），那和 embedding 是两回事。

### 变更

- **IvyeaAgent 离线时，知识库会明确告诉你「未连接」**，而不是悄悄返回空结果。以前还有个 GBrain 兜底，现在知识库只有 IvyeaAgent 一个后端 —— 返回空会让你以为库里根本没这些内容。
- 首次进入知识库的引导不再教你「配置 GBrain CLI、知识库根目录和 Embedding 模型」，这三样现在一个都不用配。

## [v1.10.0] - 2026-08-16

### 新增

- **孤儿进程告警**（本条为补记 —— 功能随本版发布，当时漏写）。CPU 看门狗此前只盯 IvyeaOps
  自己的进程，机器上跑飞的**其它**程序它一概看不见。现在会额外扫描「脱离了原会话（PPID=1）、
  又不归任何 systemd 服务管、且持续吃 CPU」的进程，默认持续 10 分钟 ≥50% 才告警，走已有的
  通知渠道。

  这条是被真事逼出来的：一个本该几毫秒就退出的一次性命令卡死空转了 8 天半，一直占满一个核，
  全程零告警，最后是人觉得"机器怎么这么卡"才发现的。

  **只报告，不自动杀** —— 告警里给出精确 PID，并明确提示不要用宽泛的 `pkill -f`（误杀一个
  正经进程比多烧几个 CPU 严重得多）。阈值和持续时长可在系统配置里调（`orphan_threshold` /
  `orphan_sustain`）。非 Linux 自动跳过。

### 变更

- **知识库不再需要 GBrain**。`/brain` 现在只靠 IvyeaAgent 就能完整工作——概览、统计、体检、搜索、页面、文件、上传、对话引用，全部走内置的治理知识库。装了 GBrain 的老机器仍可作回退，不装也毫无影响，可以直接删掉 `~/.bun` 和 GBrain 源码目录（约 450MB）。
  - v1.8.0 摘掉的是「必装 + 自动初始化」，**代码依赖一直还在**：13 个函数里有 8 个要启动外部 gbrain 二进制。
  - 最影响体验的一处是**对话引用检索**：它此前完全没有走 IvyeaAgent，导致每次对话要查两次知识库（一次外部二进制、一次 agent 自己），而外部那次的结果基本只用来显示界面上的「引用」。现在合并成一次，用的是语义 + 关键词双路召回，引用质量比原来的纯关键词检索更准。

### 修复

- **知识库页面「找不到」不再触发外部调用**。打开一个不存在的页面时，系统会错把「这张卡不存在」当成「服务出故障」，于是去启动已经不用的 GBrain。现在直接返回「页面不存在」。
- **历史知识卡按分类筛选不再为空**。从 GBrain 导入的卡片在新知识库里统一标成 `legacy_gbrain`，按分类过滤时会把它们**全部**滤掉——而那恰恰是知识库里内容最多的一批。现在会还原它们原本的分类。

## [v1.9.1] - 2026-08-16

### 修复

- **点「更新」拿到的 IvyeaAgent 现在是你看到的那个版本**。此前几个问题叠在一起，导致"提示有新版本"和"实际装到什么"是两回事：
  - 更新和安装一律装 `main` 分支，而"有新版本"的提示比的是 GitHub 最新 **release**。于是提示说更新到 v1.13.0、实际装的是含未发布代码的 main。现在统一装 release tag（安装脚本、面板更新按钮都是）；取不到 release 时**更新直接中止**而不是悄悄退回 main，安装脚本可以退但会明确告诉你"用的是未发布代码"。
  - 升级时跳过了依赖安装（`--no-deps`），版本之间新增的依赖装不上——v1.13.0 新增的本地视觉就属于这种，升级"成功"但功能装完即坏，还坏得很安静。现在正常装依赖。
  - 仍可用 `IVYEA_AGENT_REF=vX.Y.Z` 指定版本（回滚或装分支自测）。
- **Windows 安装脚本加了语法门禁**。`.ps1` 此前没有任何 CI 检查，改坏了只有用户装的时候才会发现——而那时他连 IvyeaOps 都还没跑起来，报错也回不到我们这里。
- **修好 `setup.ps1`（Windows Docker 一键部署）**。它从 2026-05-27 起就有语法错误、**根本跑不起来**：写 `.env` 那行的引号被改坏成了 `"ADMIN_PASSWORD=*** | "PORT=8080"`，PowerShell 直接解析失败。上面那条新门禁第一次跑就把它抓出来了。

## [v1.9.0] - 2026-08-16

### 新增

- **视觉能力改成三档降级，主脑不支持图片不再等于功能没了**。此前判 IvyeaAgent 能不能接带图任务，只看**主脑**有没有视觉能力；于是主脑一配 DeepSeek 这类纯文本模型，Listing 的图片分析就整块空转——产品视觉身份分析直接回退兜底、竞品套图版式逆向直接返回空，界面上一句提示都没有，看着像功能坏了。现在按实际能力分三档（需 IvyeaAgent v1.13.0+）：

  | 档 | 触发条件 | Listing 能做什么 |
  |---|---|---|
  | **T1 主脑直读** | 主脑自带视觉（`gpt-4o` / `claude` / `gemini` / `*-VL` 等） | 全部 |
  | **T2 视觉旁路** | 主脑不支持图片，但配了「视觉复核模型」 | 全部 |
  | **T3 本地量化** | 两者都没配 | 合规 / 比例 / 主体占比 / 配色 / 图上文字**照常分析**；版式逆向与审美判断跳过并明确告知 |

  - **T3 不是「坏了」**：图片在本机被 CV + OCR 量化成读数（尺寸、白底合规、主体占比与偏移、主色板、OCR 文字及其版面分布、套图查重）后交给文本模型判断，**图片不出网**。主图带促销文字、白底不合规、主体过小这类最常见的问题，T3 都查得出来。
  - **T3 查不了的会说出来**：竞品套图版式逆向这类必须真看懂画面的分析，会在方案里标注「本项已跳过」并写明原因和解法，不产出编出来的假版式。
  - 「系统配置 → 系统状态 → AI · 视觉识别」新增档位徽标（T1/T2/T3），直接告诉你当前在哪一档、这一档少了什么。
  - 想从 T3 升到 T2：在「**视觉复核模型**」区块配一个视觉模型即可（硅基流动免费档的 `Qwen/Qwen3-VL-30B-A3B-Instruct` 就够）。**这个配置会自动下推给 IvyeaAgent**，网页和命令行共用同一个视觉模型，不用配两遍。

### 修复

- **套图配色不再塌成三种颜色**。生成方案时模型在「给我五个配色」这类位置容易吐重复值（实测出过 `[白, 白, 红, 红, 黑]`），导致生图的背景 / 承载面 / 辅助 / 强调 / 深中性五个槽位实际只剩三色，整套图没了层次。现在统一去重。
- **视觉链顺序修正**。IvyeaAgent 在文本链里恒排第一，但视觉链照抄这条规矩是错的：它只在 T3（本地量化）时给的是读数而不是画面，会顶掉 OpenAI / 视觉复核模型槽里坐着的真视觉模型。现在只有 T3 的 agent 会排到真视觉模型之后（仍留在链上做兜底）。

## [v1.8.0] - 2026-08-16

### 移除

- **摘掉 GBrain**。知识库已经归 IvyeaAgent，GBrain 留着只会误导：
  - 设置页那个「知识库语义检索（Embedding）」三个键只写进 `~/.gbrain/config.json`，对 IvyeaAgent 的 `retrieval_embedding_*` 一个字都没动 —— 认真填完 key，agent 侧仍是默认后端，还不报错。该配置项已移除；**语义检索现在由 IvyeaAgent 自带，装完即用，不需要在这里配任何东西**（需 IvyeaAgent v1.12.0+）。
  - 监控不再把 `gbrain` / `gbrain serve` 当必检进程 —— 知识库跑在 agent 里，探不到就报「知识库功能不可用」是必然误报。
  - 安装器（`setup.sh` / `install.sh` / `install-components.ps1` / 面板一键安装）不再拉 bun + GBrain，也不再交互式问「要不要下 400MB 的 Ollama 做语义检索」。新装少 400MB 下载和一轮提问。
  - 面板加载时不再自动 `gbrain init --pglite` + 自动接 Ollama embedding（新机器上等于自动初始化一个用不到的库，只会抛一堆无关的错），改成只读判断。
  - `/brain` 对话里 GBrain 检索失败不再伪装成一条「引用」显示「检索失败：...」—— 回答本身来自 IvyeaAgent，不依赖这条路，改为只记日志。

  未动：`BRAIN_ROOT` 下的文件读写、`/brain` 的 overview/stats/page 仍走旧路径 —— 那是真正的迁移（要连带迁「点引用打开原文」），另开改动做。

## [v1.7.0] - 2026-08-15

### 变更

- **「静谧」主题 + 外壳收纳**：把界面从描边堆里拆出来。

## [v1.6.0] - 2026-08-14

### 变更

- **任务台的执行过程改成一行**。此前一轮里的每一步都铺开显示，192 步的任务能把整页糊满、把回答挤出屏幕。现在页面上常驻的只有**当前正在执行或思考的那一行**，新一步到达就顶掉上一步；想看全过程点右边的「展开」，一步一行、带时刻和耗时，面板内部滚动，不会再把页面撑长。收起它的开关也从行尾一个几乎看不见的小箭头换成了带文字的按钮。
- **能看到模型在想什么了**。会思考的模型（本机的 deepseek-v4-pro 就是）在调工具之间的思考流现在会显示在活动行上。此前网页端从来收不到这个 —— agent 一直只把它给了终端。
- **输入框下方新增一条会话统计**：几轮几步、用时、其中纯模型时间是多少（剩下的就是工具花掉的）、首字延迟、输出速度、缓存命中率、输入输出 token。哪一项测不到就显示「—」，不会拿 0 充数。

### 修复

- **刷新后再打开历史会话，不会再少掉你发过的指令**。此前会话详情固定只回最后 30 条消息，而一次提问会产生几十条消息（工具调用占大头），你自己打的那句话就被挤出了窗口 —— 本机一条 413 条消息、15 次提问的会话，刷新后只剩 1 次提问看得见，另一条 6 次提问的会话一条都不剩。现在按**轮**分页，默认给最近 8 轮，线程顶部有「加载更早的对话」。AI 问答与知识库对话吃的是同一个亏，一并修了。
- **刷新后执行过程也回得来了**。步骤此前只活在直播的事件流里，关掉页面就没了；现在它们和消息一起落盘，重新打开会话时按 call_id 挂回各自那一轮，工具名、状态、耗时和当时看到的一致。改动之前的老会话没有这份记录，打开时执行过程为空（不会伪造）。

### 新增

- 需要 IvyeaAgent v1.10.3 才有「模型思考」「纯模型时间」和「刷新后仍在的执行过程」；连着旧版 agent 时其余功能照常，这几项自动隐藏。
- **思考流不落盘**：它只在生成过程中可见，刷新后不会回来（一次普通提问就有几十段思考，存下来只会把会话文件撑大）。执行过程不受影响。

## [v1.5.3] - 2026-08-14

长任务流式输出下的两个硬伤，都在「你盯着屏幕等结果」的那几分钟里。

### 修复

- **同一段内容不再反复显示**。一轮里正文本来就会被吐好几遍（工具调用前的开场白、门禁打回后的整篇重写），此前前端把它们全拼进同一个气泡，看上去就是复读。现在按 agent 给出的边界处理：整篇重写则旧稿作废（时间线上留一行说明它为什么被推翻），只是说到一半则断段不丢字。任务台、AI 问答、悬浮球、知识库四处都改了。
- **输出没结束时也能往上翻了**。此前一滑就被弹回底部——判据是"离底部多远"，而滚动事件是异步的、token 是同步的，用户翻上去的那一下永远被下一个 token 抢先拍回去。现在按用户意图判：一旦你自己滚动就停止跟随，直到你真的回到底部或点「回到底部」。任务台补了「回到底部」药丸。

长回答的滚动与重绘也顺带变流畅了（此前每个 token 都会把整轮 markdown 重新解析一遍）。

配套修复见 IvyeaAgent v1.10.2 —— 那边是根治重复的源头，这边是消费侧。

## [v1.4.0] - 2026-08-09

这一批全部落在**你每天看得见的地方**：花费、审批、证据、导出、第一次打开的那五分钟。

### 新增

- **顶栏常驻「本月已花 $X」**。AI 花费是这个产品里唯一会在你不看的时候持续增长的东西 —— 放在设置页里，只有起疑心时才会去翻；放在顶栏，异常增长当天就能发现。悬停能看到预算用量和这个数是几分钟前算的。
- **AI 月度预算分两档**：用到 80% 提醒一次，到 100% 再提醒一次并**暂停自动任务**。手动操作照跑不误 —— 你明确要的东西不该被一个本地估算数按住，停的只是"没人盯着也会自己跑"的定时任务。被跳过的定时任务会在它自己的历史里写明原因，不会让你以为坏了。
- **待审批页（手机上能点）**。Agent 要动真实数据时会停下来问你，现在所有等待确认的操作汇总在一页，手机上点同意/拒绝就行，不必先找到是哪个会话。配了通知渠道的话还会先响一声。这是"只审批、不下达"——从手机上没法凭空发起一个新指令，少了一整类误操作。
- **证据可以再点进一层，看它依据的原始数据行**。此前证据只给到「指标 / 数值 / 时间窗 / 来源」，现在能直接翻到源报表里的那几行，原样显示、不做任何换算。找不到时会明说"没检索到"，而不是显示成"这条没有证据"——两件完全不同的事。
- **周报 PPTX 导出**：每条结论一页，证据就在同一页上（会上被问到"凭什么"时，翻页找附录已经晚了）。**PDF 导出**：服务器上有 Chrome 就能用，没有会告诉你从 HTML 报告里 Ctrl+P，效果一样。
- **首启向导加了「试跑一次」**。填完配置直接落在空首页上，是配置向导最常见的失败。现在离开向导之前会用本地知识库跑一次真实检索——不花钱、不联网、几百毫秒出结果，每条都带官方出处。密钥那一步也补上了「我没有 API Key 怎么办」，给的是三条真出路（先跳过 / 用 Ollama / 去买一个）。
- **领星广告规则引擎接上了统一结论契约**：日常走领星的那条链路现在也有结论卡片和带证据页的交付物导出，而且它的证据比 AI 那条更硬——是接口取回的真实指标，不是模型转述。

### 修复

- **开启能力市场后整页崩溃**。参数传错触发 422，而 FastAPI 的 422 里 `detail` 是对象数组，被直接当文案渲染——整页崩成「渲染失败」，真正的原因一个字都看不到。全站 99 处同类写法一并改掉，并加了门禁防止回潮。
- **能力市场里看不到门道社区的技能**。社区那一路此前只做在「Skill 中心」的子页面里，而「能力市场」板块从头到尾没有它。现在补上了，开关也直接放在这一页——之前藏在系统配置里太深。
- **Windows 上装不了任何社区技能**。安装路径的包含检查写死了正斜杠，在 Windows 上恒不成立，点安装永远得到"非法的安装路径"。同一处还有个同名前缀的漏洞（`community-evil` 会被判成在 `community` 之内），一并堵掉。
- **开了 include_media 的备份会把历史备份和自己装进去**，体积滚雪球且会嵌入半成品。

### 内部

- 花费聚合本机实测 8.81 秒，顶栏不能直接接——加了缓存层后降到 19ms。
- 新增评测案例脱敏工具：一条命令把真实任务变成脱敏案例骨架（ASIN 化名、金额按同系数缩放且比值守恒）。合格要点仍必须人工标注。

## [v1.3.0] - 2026-08-09

这一批的主题是"把自用工具做成能托付的产品"：出了问题查得到、数据丢不了、多人用时权限收得住；
再加上三件让它能被**别人**用起来的事 —— 技能来源、对外接口、和能发出去的交付物。

### 安全

- **子进程不再能读到会话签名密钥。** 此前 `server/.env` 被 `load_dotenv()` 灌进进程环境，于是**每个**子进程（终端里敲的命令、AI 决定的工具调用、Skill 脚本、外部 MCP server）都能直接读到 `IVYEA_OPS_SECRET` —— 拿到它就能伪造管理员会话。现在启动时就把凭据从环境里摘走，高危路径的子进程再单独剥一层。
- **配置里的 API 密钥在磁盘上加密了**（AES-256-GCM）。老装机的明文配置照常能用，下次保存时自动转成密文。
  > ⚠️ **换机器请用「带口令」的备份包**：解密要用 `data/.master.key`，这是个隐藏文件，手动拷 `data/` 极易漏掉。
  > 需要回退到旧版本时，先跑 `python -m app.core.secrets --decrypt-all` 把盘上还原成明文，否则旧版会把密文当成 key 去调 API，表现为"所有集成突然全部鉴权失败"。
- **智能体板块的越权收紧了。** 被授予该板块的普通成员不再能读项目目录以外的文件、浏览整个文件系统、在任意位置建项目 —— 这些仍归管理员。管理员的"上一级"浏览不受影响。

### 新增

- **能力市场接到门道社区**。可以浏览、查看能力清单、安装社区分享的 Skill。**默认关闭** —— 它会往外发请求，而这个产品的默认立场是数据不出你的机器；开启后也只在你主动浏览或安装时联网，请求匿名、不带机器标识。安装前先给你看这个 Skill 会读什么、跑什么、连哪里，确认后才落盘；安装包校验 sha256 与 Ed25519 签名。
- **对外 MCP：让别的 AI 用上你的数据**（系统配置 → 对外 MCP）。生成一个令牌，Claude Desktop、Cursor 或任何支持 MCP 的客户端就能调用这台机器上的广告结论、知识库和关键词调研。**令牌指向的是你自己的服务器** —— 数据不经过我们，也不经过任何第三方云。令牌只存哈希、可设有效期、可随时撤销，读写权限分开且写默认不给。设置页直接给出可粘贴的客户端配置片段。
- **通知渠道**：任务失败、AI 花费超预算、有操作等你确认，直接推到手机上。粘一个飞书 / 钉钉 / 企业微信 / Slack 的 webhook 就行 —— **是哪一家我们自己认**，不用你选。默认只发需要你动手的几类，不发"任务完成"。报文里只有事件类型、任务名和时间，不含任何店铺数据或密钥。
- **AI 月度预算**：填一个金额，超了推一条通知，**每月只提醒一次**。它**不会**掐掉你正在跑的任务 —— 这是按公开价目表对 token 的本地估算，不是账单。
- **带证据页的交付物导出**（广告审计 → 「交付物」/「结论摘要」）：三页 Excel —— 结论、证据、说明。每条结论后面跟着指标、数值、时间窗和数据来源，别人质疑"你凭什么这么说"时翻到第二页。不可回滚的动作单独标黄。另有同内容的 Markdown 版，可直接贴进飞书文档或 Notion。
- **结论有了统一格式**。各板块的 AI 结论现在都带结构化证据（指标 / 数值 / 时间窗 / 来源）和带阈值的建议动作。**没有证据支撑的结论会被显式标出来**，而不是混在里面看起来一样可信。
- **AI 输出质量评测框架**：五个维度打分，事实性错误一票否决。开放生态之前先有个尺子。
- **换机器搬家脚本**，并且"跨平台能迁"这句话现在由 CI 每次验证（Linux ↔ Windows 双向）。
- **一键诊断包**（系统配置页 / `GET /api/health/diagnostic-bundle`）：版本、日志尾部、脱敏配置、各库表行数打成一个 zip，报问题时直接附上。**不含密钥、不含店铺数据，导出过程不发起任何网络请求。**
- **备份 / 校验 / 恢复**。429MB 的数据目录约压成 30MB（数据库走 SQLite 在线快照，不停服；图片日志等可再生内容默认不收）。恢复默认只**干跑**，先告诉你会覆盖什么，确认后才执行。每天凌晨 3 点自动备份一次，本地保留 7 份。
- **统一审计流水**（`GET /api/audit`，管理员，支持 CSV 导出）：谁改了配置、谁触发了自动修复、谁停了服务、谁动了 MCP 配置。
- **任务账本**（`GET /api/admin/jobs`）：长任务不再因为重启而凭空消失。被打断的任务标为"孤儿"并显示在列表里 —— 和"执行失败"是两回事。改动过外部系统的任务**不会**自动重跑。
- **报错能查了**：每个请求带 `request_id`，出现在错误提示和日志里；日志默认落盘到 `data/logs/`（10MB × 5 轮转）。错误提示现在会告诉你下一步该做什么。

### 修复

- 智能体板块的**权限依赖绕过了测试替身**，导致 `server/app/tests` 里 61 项测试常年失败而无人知晓（CI 当时不跑那批）。现已修复并纳入 CI。
- Listing 分析解析模型回复时用 `strip("```json")` —— 那是按**字符集**剥离而不是去前缀，遇到"带说明文字包裹的围栏 JSON"（最常见的回复形态）直接解析失败。
- 删除一个内部死函数（调用即 `NameError`）；补上两处漏掉的类型导入（一旦变成接口依赖就会当场报错）。

### 内部

- 后端接入 `ruff` 门禁并进 CI；测试矩阵补上 macOS（此前只打包不测试）。
- 新增失败分类与自动恢复层：网络抖动会重试，**密钥过期和余额不足立刻停** —— 重试一百次也不会成功，只会烧掉你自己的 API 额度。
- **智能体页打开快了一倍**：首屏需要下载的 JS 从 2362 kB 降到 1189 kB（gzip 675 → 361）。终端、文件编辑器、数学公式、Git 面板、设置页等改为用到才加载。
- 清掉 186 处"静默吞掉异常"的写法 —— 那是"功能时好时坏又说不清原因"的结构性根因；ruff 门禁已把这条规则收进去，不许回潮。

---

## [v1.2.0] - 2026-08-08

见 [Releases](https://github.com/Hector-xue/IvyeaOps/releases) 页的发行说明。

## [v1.1.116] - 2026-08-06

自动链路全面改用 IvyeaAgent（此前是 hermes）。

---

更早的版本请看 [Releases](https://github.com/Hector-xue/IvyeaOps/releases)。
