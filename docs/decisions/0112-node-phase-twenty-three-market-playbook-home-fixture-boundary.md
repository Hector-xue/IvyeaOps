# ADR-0112 · Phase 23 market/playbook/Home fixture lifecycle 与真实 transport sidecar 边界

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 / PR #187 / Node Phase 23

## 背景

Phase 21 只迁移了 market/playbook history、Home watch 类只读 aliases，Phase 22 只提供了 Insight fixture lifecycle。Python routers 和 React API clients 仍要求 market research、playbook generate 的 data-only SSE、market pulse 以及 Home 的多种 structured response；这些路径的真实结果依赖 Sorftime/MCP/provider、AI synthesis 或外部业务 transport。Node 需要补可离线验证的兼容切片，但不能把 fixture 结果冒充为真实业务数据，也不能让新增路由吞掉生产 sidecar 能力。

Phase 17 已提供 durable background job store/service，能够持久化 definition/run/attempt/event/audit，处理 lease、progress、timeout、cancel、resume、replay 和 scope。需要把它复用于 market/playbook 的 fixture jobs，并保留 direct SSE 的原 wire contract、Home 的字段形状和现有安全边界。

## 决策

Phase 23 增加显式 `createServer`/`RuntimeService` 构造注入的 `marketFixtures`、`playbookFixtures`、`homeFixtures`。匹配 fixture 时，Node 提供 bounded market history/research/pulse/jobs/events/cancel/resume/download、playbook history/generate/jobs/events/cancel/resume/download，以及 Home `pulse`、`category`、`category-result`、`market-series`、`keyword-pulse` structured reads；不匹配 fixture 时 `/api` 继续 FastAPI proxy，direct `/v1` 返回 `503 sidecar_required`。

market/playbook direct POST stream 通过 `BackgroundJobService` 的可选 encoder 输出 Python 兼容的 data-only SSE：每帧只有 `data: JSON`，事件类型限定为 `phase`、`progress`、`attempt`、`source`、`crosscheck`、`token`、`warn`、`error`、`done`。generic job events 仍保持 named-event formatter，不改变其它 consumers。durable job lifecycle 复用 `background_jobs.sqlite3`，保留 progress、replay/resume、cancel、timeout/error classification、audit、idempotency 和 owner/tenant/session isolation。

fixture results/events 强制带 `provenance.fixture=true`、`external_transport=false`、`source=node_phase23_fixture`、`data_gap.code=fixture_only`；source/provider/token/done data-source 等 fixture fields 归一为 `fixture`/`Local fixture`。history/home raw arrays 不增加 enumerable metadata，query/provenance/session metadata 通过 headers 传递。XLSX/PDF/PPTX 只有显式 sidecar artifact 才可下载，没有 artifact 返回 `503 sidecar_required`，Node 不合成 Office/PDF 文件。

## 理由

- 复用既有 durable job/event rail 能在离线 child process 中验证重启后的 detail、event replay、cancel、resume、timeout、审计和隔离，避免另造 market/playbook 专用状态库。
- 保留 Python/React 已实际消费的 data-only SSE 和 raw array shapes，避免前端依赖 generic named events 或把 header metadata 当成业务字段。
- 显式构造注入和 provenance/data-gap 让 fixture 只承担可重复的 contract verification；真实 provider、数据源、AI synthesis、业务写入和 report export ownership 不会被静默挪到 Node。
- Home 只接管 bounded structured reads；watchlist mutation、backfill、keyword extension、live provider pulls 和 Amazon/LingXing/ERP/Feishu/SIF transport 继续使用原 sidecar/fail-closed boundary。Origin/CSRF、schema/size/rate limits、redaction、audit 和 owner/session checks 继续由现有 runtime services 执行。

## 后果

Node 现在可以本地验证 market/playbook job lifecycle、data-only progress SSE、market pulse 和 Home structured read contracts，并能在重启后 replay durable events。它仍不提供真实报告、provider/data-source freshness、通用 report export/status/result-index、XLSX/PDF/PPTX builder、真实业务 transport 或业务写入；部署必须保留 `Dockerfile.fastapi`、Python requirements、IvyeaAgent dependencies 和认证 sidecar。SellerSprite browser/storage/API proxy、Listing publish 和 ERP `candidate_only_preview` 约束不变，health/bootstrap/manifest 与事项 138 继续 `complete=false`。后续阶段若需要真实 transport，必须新增显式 adapter 和独立安全审查，不能把 `fixture.*` 扩成隐式联网路径。
