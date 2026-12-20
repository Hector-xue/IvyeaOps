# ADR-0110 · Node Phase 21 business API aliases 与只读契约

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 21，现有 PR #187

## 背景

Phase 20 已经把 settings side effects、relay 和 autoconfig/remap 的真实副作用边界固定为 fixture-only 或 FastAPI sidecar。Phase 21 继续核对 Amazon、LingXing、ERP、reports/insight、market/home/playbook、cockpit、MCP 以及 IvyeaAgent `/v1/*` 的真实消费方契约，发现一批 bounded GET/catalog/history/status/read 响应可以在离线 fixture 中安全验证，但报告生成、研究/生成 SSE、真实外部 transport 和业务写入仍没有可等价的本地实现。

前端 history/home clients 直接把响应当数组使用；已有 business readonly adapter 已经集中提供 normalization、scope、权限、limits、redaction、audit、query/provenance 和 `data_gap` 处理。不能为 `/api` 再造第二份业务 store，也不能把 sidecar response 或空数组伪装成 Node native。

## 决定

### 1. 只在显式 fixture transport 下接管 `/api`

`RuntimeService` 只有在构造时收到 `businessFixtures` 或 `businessTransport` 时才启用 API alias interception。fixture 缺失时 `handleApiBusinessReadonlyRoute()` 返回未处理，保留现有 FastAPI proxy；没有 backend 时由既有 API unavailable path 返回明确 `503 sidecar_required`。这样 health/manifest 能区分 Node capability、fixture availability 和真实 sidecar ownership。

### 2. 复用同一 `/v1` registry 与 adapter

Phase 21 新增的 aliases 包括：

- `lingxing.audit`、`lingxing.dashboard`；
- `insight.kinds`、`insight.options`；
- `market.history`、`playbook.history`；
- `home.watch`、`home.watch_snapshots`、`home.alerts`；
- `amazon.audit.runners`、`amazon.audit.sources`、`amazon.listing.demo`；
- 既有 LingXing/store/cockpit/ASIN readonly paths 的 `/api` aliases。

所有路径复用 `BusinessReadonlyAdapter` 的 request normalization、required response shape、owner/tenant/session fixture lookup、admin/Origin/CSRF gate、rate/timeout/AbortSignal、row/response byte bounds、redaction、audit、opaque `query_id`、provenance 和 partial `data_gap`。LingXing audit/dashboard 保持 admin-only。

### 3. 保持 HTTP array contract，用 headers 传 metadata

market/playbook history 与 home watch/snapshot/alerts 的 body 保持真实前端契约要求的原始数组。Node 不把 query/provenance 作为 enumerable properties 写到数组；成功响应通过 `x-ivyea-query-id`、`x-ivyea-runtime=node-native` 和 JSON `x-ivyea-provenance` headers 暴露 metadata。MCP 层不复用 HTTP 的数组展开行为，显式返回 `items`、`count`、`response_kind`、`http_status`、可选 `query_id` 与 `provenance`。

### 4. API session fallback 只用于 alias scope

由于现有 Axios client 默认只带 cookie、没有 `x-ivyea-session`，API alias 在显式 header 缺失时以认证 principal 的 tenant/owner 生成稳定的 `api-<sha256>` session id；显式 header 优先。这个 fallback 保持同一用户的 fixture scope/rate key 稳定，并不改变 strict `/v1` route 的 session semantics。

### 5. 明确不接管的路径

本阶段不伪造或本地执行：

- reports/insight generation、download 和 AI pipeline；
- market research、playbook generate 以及相关 SSE；
- home pulse/category/market backfill/keyword collection；
- Amazon audit start/status/download/cancel/delete execution；
- LingXing probe、optimizer、automation、operate、product/publish 以及真实 dataset transport；
- Amazon/ERP/Feishu/SIF/MCP/SellerSprite real external transports；
- 调价、库存/订单修改、Listing publish、任何其他业务写操作；
- 未等价迁移的 IvyeaAgent `/v1/*` chat/session/stream/permission/question/cancel/rewind、skills/files、model/provider、retrieval/knowledge/memory、auth/config/service control 路径。

这些路径继续走既有 fixture facade、FastAPI sidecar、delegated 或明确 unsupported/503 boundary。SellerSprite browser/storage/cookie/localStorage/sessionStorage/token/API proxy 保持关闭；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，ERP listing evidence 保持 `candidate_only_preview`。

## 验收与后果

Phase 21 focused tests 和 isolated process probe 必须使用临时目录、mock/fixture 和 localhost-only server，并覆盖 raw array/object response、header metadata、principal-derived session、admin/owner/session isolation、wrong method、fixture shape/size failure、secret redaction、MCP array wrapper 和 no-fixture sidecar fallback。完整 Node tests、process probes、lint、typecheck、production build、Python compileall 与 diff check 必须在声明完成前运行；pytest、Docker、browser E2E 和 GitHub checks 若受环境阻塞，报告精确限制且不伪报成功。

这个决定让前端可消费的 bounded readonly slice 在 Node 中有可重复验证的契约，同时保留真实 transport、SSE pipeline、写入和 FastAPI compatibility ownership。它不改变 overall `complete=false`，不删除 `Dockerfile.fastapi`、Python requirements、IvyeaAgent dependencies 或 sidecar 路径，也不把 fixture injection 当成生产配置。
