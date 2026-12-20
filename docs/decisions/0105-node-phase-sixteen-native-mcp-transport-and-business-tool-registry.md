# ADR-0105 · Node Phase 16 采用 native MCP transport 与只读业务 tool registry，而不是复制生产 sidecar

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / PR #187 / Phase 16

## 背景

真实 FastAPI `/api/mcp` 已复核为受 Bearer MCP token、scope、client IP 限流和工具权限保护的
Streamable HTTP JSON-RPC 入口，协议版本是 `2025-06-18`；IvyeaAgent bridge 还支持 `http`、`sse`
和 `stdio` 配置，但 stdio command 的启动和生产 MCP 配置仍属于 FastAPI/IvyeaAgent 边界。Node
需要在原生 runtime 中提供可测试的 transport、discovery 和 call contract，同时不能读取
`mcp.json`、启动任意 command，或把 fixture 结果冒充真实 Amazon、领星、ERP、Feishu、SIF、
SellerSprite 数据。

Phase 9/11 已有 fixture-only MCP 与只读业务 facade；如果再造一套 catalog，会让 schema、
幂等、审计、permission/approval 和 owner/session isolation 出现两份不一致的状态。业务
响应还必须保留既有 `query_id`、`provenance`、`data_gap`、`sidecar_required` 和
`candidate_only_preview` 语义，Listing publish 与 SellerSprite credential boundary 不能因
transport 迁移而放宽。

## 决策

Phase 16 扩展既有 `RuntimeMcpRegistry`，不创建第二个 tool catalog；新增
`node/runtime-mcp-transport.mjs` 作为可替换的 transport boundary：

- 服务端处理 JSON-RPC 2.0 的 `initialize`、`ping`、notifications、`tools/list` 和
  `tools/call`，固定 MCP protocol `2025-06-18` 与 `ivyea-ops/1` server info；
  `POST /v1/mcp/rpc` 使用同一 registry，旧的 `/api/mcp` 继续由 FastAPI sidecar 负责。
- stdio 只处理调用方注入的 readable/writable streams；Streamable HTTP 只使用注入的
  `fetchImpl`，支持 JSON、分块 SSE 和 line-delimited JSON 解析。`McpTransportRegistry`
  只登记显式 transport，外部 transport 必须同时满足 `IVYEA_MCP_EXTERNAL_ENABLED=1|true|yes|on`
  和调用方注册条件，默认拒绝并返回 `external_transport_disabled`。
- registry metadata 增加 `builtin_fixture`/`trusted`/`untrusted` trust scope、`none`/`owner`/
  `owner_session` isolation、approval requirement、最多两次受控 retry，以及全局/每 principal
  并发限制。调用先过 scope、principal、owner/session、trust、schema、approval 和资源限制，
  再执行 timeout/AbortSignal；幂等键按隔离上下文分区，`ivyea_mcp.sqlite3` 继续保存 call
  replay/retry 状态和脱敏 audit/checkpoint。
- `node/ivyea-business-tools.mjs` 只注册 read tools：Amazon ASIN inspect/detail、LingXing
  status/accounts/datasets/read、inventory/profit、cockpit、Listing stores/product/type/ERP
  evidence/preview/capability 和 SellerSprite visible-DOM evidence query。它们调用既有
  fixture facade，不直接请求供应商；缺 fixture 返回 sidecar/data-gap，保留完整 response、
  provenance、query_id 和 identity mismatch 字段。
- Listing publish executor 不注册，`LISTING_PUBLISH_EXECUTION_ENABLED=false` 保持生效；ERP
  evidence 只允许 `candidate_only_preview`。SellerSprite 默认返回
  `browser_bridge_disabled`，只接受用户主动提供的可见 DOM snapshot，绝不读取 Cookie、
  localStorage、sessionStorage、token 或代理 SellerSprite API。

## 理由

复用既有 registry 可以让 HTTP JSON-RPC、stdio fixture、chat tool-loop 和 discovery 共享同一
套 schema、权限、审计、幂等和 sidecar ownership；transport 只是边界替换，不会复制工具清单。
注入 streams/fetch 而不是启动子进程或直接联网，使 chunk/SSE/取消/超时可以在离线测试中真实
验收，也避免 Node 误读 IvyeaAgent 的生产凭据。

trust 与 owner/session isolation 是分开的约束：来源不可信时必须有显式 policy grant，业务
fixture 的幂等 replay 又不能跨用户或会话泄露。业务 registry 只适配已存在的 facade，因此
`data_gap`、`query_id` 和 `candidate-only` 语义不会被 transport 层吞掉；真正的 `/api/mcp`、
IvyeaAgent ops-tools 和生产业务仍由 FastAPI sidecar 继续提供。

## 后果

Node runtime 现在能在无网络环境中提供 MCP initialize/list/call、可替换 fixture transports、
approval/cancellation/resource controls 和只读业务 tool catalog，并可通过同一 SQLite store
跨进程回放幂等结果和查询脱敏审计。Phase 16 的 focused tests 与 child-process probe 覆盖
JSON-RPC、stdio、chunked SSE、schema mismatch、approval、retry、AbortSignal、timeout、redaction、
跨 session isolation、恶意工具、并发限制和 durable replay。

代价是外部 MCP、真实 Amazon/领星/ERP/Feishu/SIF/SellerSprite transport、写操作和完整
IvyeaAgent tool registry 仍未迁移；没有显式 fixture 或 sidecar 时必须返回明确的
`sidecar_required`/disabled 状态。这个阶段不是完整 IvyeaAgent，也不是全量 Node.js 迁移完成，
`Dockerfile.fastapi`、Python requirements 和 IvyeaAgent 依赖必须继续保留。
