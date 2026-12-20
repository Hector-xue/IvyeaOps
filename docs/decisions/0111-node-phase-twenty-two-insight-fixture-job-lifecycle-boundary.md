# ADR-0111 · Phase 22 Insight fixture job lifecycle 与真实报告 sidecar 边界

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 / PR #187 / Node Phase 22

## 背景

FastAPI 的 Insight consumer contract 同时包含 catalog、估算、后台 job、进度事件、取消/恢复、历史列表、报告详情和 HTML/Markdown/XLSX/JSON 下载。Phase 21 只迁移了 `kinds`/`options` 只读 aliases，真实报告生成仍依赖 report sources、AI synthesis、provider 和外部业务 transport；直接在 Node 中返回合成报告会掩盖真实数据缺口，也会改变前端对 job 状态、数组 body、下载 MIME 和 SSE replay 的预期。

Phase 17 已有 durable background job store/service，可以在本地 fixture-only adapter 中提供 owner/tenant/session 隔离、幂等、进度落盘、取消、恢复、超时和事件 replay。需要选择一个有明确消费方契约、能在 offline 环境完整验证的切片，同时保留真实 provider/report pipeline 的 sidecar ownership。

## 决策

Phase 22 增加显式注入的 `insightFixtures` facade。它把经过校验的 fixture catalog 注册为内部 `fixture.insight` job kind，复用 `BackgroundJobService` 的 durable lifecycle，并对 `/api/insight/*` 与 `/v1/insight/*` 提供 FastAPI-compatible 的 bounded contract：catalog/options/estimate、裸 `InsightJobMeta` create、裸数组 history、detail、cancel、delete、resume、`from=seq` SSE events，以及 HTML/Markdown/JSON 下载。

fixture job 的内部 `succeeded` 映射为 consumer 看到的 `done`；结果和事件明确带 `provenance.fixture=true`、`external_transport=false`、`source=node_insight_fixture` 与 `data_gap.code=fixture_only`。HTML/Markdown/JSON 只从经过脱敏和大小校验的 fixture doc 渲染；XLSX 只有 fixture 明确提供 bytes 时才发送，否则返回 `503 sidecar_required`，绝不生成合成 Office 文件。

`insightFixtures` 只允许通过 `createServer`/`RuntimeService` 的显式构造注入启用，不新增或读取生产环境变量。没有注入时 Node 不拦截 Insight `/api` 请求，保持 FastAPI proxy 或无 sidecar 时的明确 `503 sidecar_required`；真实 report/provider generation、market research/playbook generate SSE、Amazon/LingXing/ERP/Feishu/SIF transport、业务写操作和未迁移 IvyeaAgent `/v1/*` 继续由 sidecar、unsupported 或 fail-closed boundary 负责。

## 理由

- 复用既有 durable job/event rail，能验证重启后的 detail、进度事件和 `from=0` replay，而不用再造一套只服务 Insight 的状态库。
- 保持前端的真实消费 shape：POST 返回裸 meta，GET history 返回裸数组，status 使用 `done`，下载返回正确 MIME/attachment headers；headers 承载 query/provenance，不污染数组的 enumerable fields。
- 显式 fixture gate 和 provenance/data-gap 让离线结果可测试但不可冒充外部业务数据；无 fixture 的路径仍然保留 sidecar 选择，不会因 Node 新路由静默吞掉生产能力。
- Origin/CSRF、owner/tenant/session scope、admin/access checks、size bounds、redaction、audit、idempotency、cancel 和 timeout 继续沿用 runtime/job policy。删除活动 job 先拒绝，终态删除保留 `run_deleted` audit。

## 后果

Node now has a useful, deterministic Insight lifecycle for contract tests and local deployments, including bounded report rendering and resumable SSE replay. It does not make real report sources, provider calls, external data freshness, XLSX generation, market research, or playbook research native; deployments that need those operations must keep the authenticated FastAPI sidecar and the original Python dependencies. Health/bootstrap/manifest and issue 138 remain `complete=false`, and future phases must add a separately reviewed adapter rather than widening `fixture.insight` into an implicit external transport.
