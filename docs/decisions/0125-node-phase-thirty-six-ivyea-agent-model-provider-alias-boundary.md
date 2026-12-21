# ADR-0125 · Phase 36 IvyeaAgent model-provider aliases 只接管脱敏本地 metadata

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 36、现有 PR #187

## 背景

真实前端在 `client/src/pages/workbench/capabilities/BrainProviders.tsx` 消费
`GET /api/ivyea-agent/model/providers`，`client/src/components/console/ModelPicker.tsx`
还通过 `ivyeaProviderModels()` 消费
`GET /api/ivyea-agent/model/providers/{provider_id}/models`。Python
`server/app/routers/ivyea_agent.py` 把这两条路径交给
`ivyea_agent_service.py`，后者调用 live IvyeaAgent `/v1/model/providers`、按需调用
`/health` 补 active，以及调用 provider model catalog 和 `refresh`。这些 live catalog、
provider auth、probe 和外部 transport 不适合在默认 fixture/mock/offline/no-network 的
Node-only 路径中伪装实现。

Phase 35 已经建立了 `/api/ivyea-agent` facade 的认证、GET-only、FastAPI fallthrough、
缺 runtime 时显式 `503 sidecar_required` 和 redaction 约束。Node Phase 13 已有静态
`NODE_MODEL_PROVIDERS`、`SIDECAR_MODEL_PROVIDERS`、脱敏 `modelProviderCatalog()` 与
`modelProviderModels()`，因此本阶段可以复用同一份 Node metadata，而不创建第二个
provider store、缓存或 transport。

## 决策

在没有配置 `IVYEA_OPS_BACKEND_URL` 时，Node 接管登录保护的：

- `GET /api/ivyea-agent/model/providers`：返回静态、脱敏的 Node model metadata，标记
  `source=node_model_catalog`、`fixture_only=true`、`external_transport=false`、
  `sidecar_required=false` 和 redacted provenance；active 只来自现有 provider health
  metadata，不触发网络。
- `GET /api/ivyea-agent/model/providers/{provider_id}/models`：对本地 Node provider
  返回前端所需的 `{ok, catalog}` shape，`catalog.models` 是字符串数组，并保留
  `provider_id`、默认模型和安全 metadata。fixture 的 `refresh=1` 仍返回静态本地目录，
  `refresh_executed=false`；非 fixture provider 的 live refresh 返回 `501 sidecar_required`。
  已知 FastAPI-only provider 返回 `501 sidecar_required`，未知 provider 返回
  `404 model_provider_not_found`。

两条 alias 都只接受 GET、先认证、不回显 key/header value、不会调用 fetch 或 child
process。配置 `IVYEA_OPS_BACKEND_URL` 时 facade 返回 `false`，原始 path/query 只由既有
FastAPI proxy 处理一次；本地 runtime 缺失时返回 `503 sidecar_required`，不伪造空目录。

## sunward-desktop 架构边界

coordinator 提供并复核的 sunward-desktop 证据显示：Chat runtime 入口是
`apps/runtime-daemon/src/index.ts`，由 Electron Main 的
`apps/desktop/src/main/runtime/runtime-daemon-connection.ts` 以
`ELECTRON_RUN_AS_NODE=1` 启动，并通过
`apps/runtime-daemon/src/transport/stdio-server.ts` 提供 Runtime V2 stdio/NDJSON
transport。Creative Space 的入口是
`packages/creative-space/runtime/embedded-runtime-entry.ts`，它绑定 Electron Main、
`ipcMain`、`webContents`、preload channel 和 renderer lifecycle。

这些路径使用的 `@sunward/chat-core`、`@sunward/claude-provider`、
`@sunward/local-storage`、`@sunward/runtime-contracts` 等是 private/internal client
assembly packages；没有确认到可独立部署、稳定版本化、Electron-independent 的
server-side harness。IvyeOps 因此保持独立的 server-side Node runtime，只能与
sunward-desktop 共享版本化 protocol/schema；IvyeOps 不 import 或依赖任何
`@sunward/*` private package，也不把 Electron Main、renderer、preload、desktop Shell、
本地凭据、浏览器自动化或桌面权限当成服务端能力。

未来桌面专属能力若确有需要，必须由窄化、allowlist 的 Desktop Adapter 明确暴露；
服务端 session、approval、policy、audit 和恢复状态仍由 IvyeOps authoritative store
负责，桌面客户端通过 HTTPS/SSE/WebSocket 连接。Phase 36 不实现该 adapter。

## 理由

- 真实前端 consumer 和 Python route/service contract 都有明确证据，选择的 surface
  不是报告层假迁移。
- 复用 Phase 13 的 model metadata 保持 provider id、model list、active health、key
  status 和 capabilities 的单一来源；`health()` 只产生 sanitized metadata，不泄露 API key。
- `refresh` 的语义涉及 live provider catalog。只对 fixture 保留本地静态响应，其他
  refresh 显式交给 sidecar，避免把旧目录冒充刚探测的真实结果。
- backend fallthrough、runtime-unavailable 503、GET-only、redaction 和 fresh-process
  no-network probe 让失败边界可见且可审计。
- 直接复用 sunward-desktop Electron runtime 会把本地凭据、桌面生命周期和 renderer
  coupling 引入自托管服务，并不能得到可部署的 server harness；独立 Node runtime
  与版本化协议/schema 是更窄且可验证的边界。

## 文档与部署边界

本 ADR 与 Phase 35 文档共同保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt` 及 IvyeaAgent compatibility dependencies。Node-only 默认路径永不联系真实 agent、provider、MCP、Amazon、LingXing、ERP、Feishu、SIF、SellerSprite、浏览器、Shell 或桌面服务；SellerSprite browser/storage/cookie/token access、Listing publish execution、LingXing operation writes 和 ERP writes 继续关闭或 candidate-only preview。事项 138 继续 In Progress，`complete=false`、`not_complete=true`，不宣称完整 Node.js migration 或 IvyeaAgent parity。

## 后果

Node-only 部署现在可以让能力页读取静态 provider metadata，让模型选择器读取 fixture
或已有 Node provider 的本地 model list；它不能提供 live IvyeAgent provider catalog、
OAuth/subscription auth、provider probe、动态 refresh、外部 MCP、桌面绑定或真实外部
provider parity。真实 provider 请求、live catalog、auth/probe 和 sidecar-owned model
semantics 继续保留 FastAPI sidecar；`Dockerfile.fastapi`、`docker-compose.yml`、
`server/requirements.txt` 和 IvyeaAgent compatibility dependencies 不得删除。

SellerSprite browser/storage/cookie/token access、Listing publish execution、LingXing
operation writes 和 ERP writes 继续关闭或 candidate-only preview。health/bootstrap/manifest
仍为 `complete=false`、`not_complete=true`，事项 138 继续 In Progress，不宣称完整
Node.js migration 或完整 IvyeAgent parity。
