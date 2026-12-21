# ADR-0106 · Node Phase 17 durable background jobs、automation triggers 与 progress streaming 边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138，PR #187，Phase 17 implementation

## 背景

原 FastAPI 的后台任务、自动化调度、报告和 insight 并不是一套统一的状态机：通用 jobs 使用独立的 `jobs.sqlite3`，schedules 使用 `schedules.sqlite3`，insight job 还使用用户数据目录下的 job 文件和内存 asyncio task；automation router 组合这些服务，并由 lifespan 负责恢复、清理和启动后台 loop。前端还分别消费 automation、schedule-run、insight job 的状态字段，运行中的进度通过既有 SSE/WebSocket 轨道展示。

Phase 17 需要在 Node runtime 上先提供可重启、可审计、可测试的 background job 基础，而不能凭路由名称把 Python 的不同业务流程假装成一个已经等价迁移的实现。它还必须保留 `ivyea_runtime.sqlite3` schema 2 的 chat/task 边界，不让新的 worker 破坏已有 runtime recovery 或 live event replay。

## 决策

Node Phase 17 使用独立的 `IVYEA_OPS_DATA_DIR/background_jobs.sqlite3`，schema version 为 1，启用 SQLite WAL、事务和 integrity/schema guard。数据库分为 `background_meta`、`job_definitions`、`job_runs`、`job_attempts`、`job_events` 和 `job_audit`，分别持久化 definition、run、attempt、状态、进度、结果/错误、owner/tenant/session、幂等键、时间戳、租约、策略和脱敏审计。

Node worker/scheduler 由 `BackgroundJobService` 管理，使用 unref timer，不阻塞 HTTP server。claim 在事务中完成租约与 definition concurrency policy 检查；启动和 tick 会恢复过期 lease，按 bounded retry/backoff 重新排队或标记 orphaned；AbortController 统一处理 timeout/cancel，终态事件使用兼容 runtime 的 `event/data/seq/terminal` SSE envelope 并支持 durable replay。调度定义支持 `manual`、`interval`、`cron`、`scheduled`、`record`、`event` 和 `webhook` metadata，cron 沿用本地时区五段语义，misfire 明确记录 `fire_once`、`skip` 或 `catch_up` 策略，暂停/恢复会保留 definition 并停止/重新计算 next-run。

Node HTTP facade 只承诺新 `/v1` contract：`/v1/jobs`、job detail/events/cancel/resume、`/v1/automations` 及 runs/run/trigger/enable/disable/pause/resume。owner/tenant/session 由 runtime principal 派生，非 admin 越权统一返回 404，避免泄露其他租户的存在。`/v1/reports` 和 `/v1/insight/jobs` 只创建带 `delegation`/data-gap 的 Node run，不生成假报告、假数据或外部导出；旧 `/api/automation`、`/api/schedules`、`/api/insight` 继续由 FastAPI sidecar 代理，无 backend 时返回明确 `sidecar_required`/503。

默认只允许本地 fixture adapter：`fixture.echo`、`fixture.progress`、`fixture.fail`、`fixture.sleep`、`fixture.redact`，以及测试显式注入的 fixture handler。外部 adapter 必须同时满足显式 `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` opt-in、adapter policy 和 approval gate；本阶段没有把真实 Amazon、LingXing、ERP、SellerSprite、Feishu、SIF、MCP transport 或生产写操作接入 Node。相应 domain kind 以 `delegated`/`sidecar_required`/data-gap 终态结束，并保留安全边界：`SELLERSPRITE_BROWSER_ENABLED=false`，不读 Cookie/localStorage/sessionStorage/token、不启用插件、不代理 SellerSprite API；`LISTING_PUBLISH_EXECUTION_ENABLED=false`，不调用 `product/publish`，ERP listing evidence 只能 `candidate_only_preview`。

## 理由

独立 store 能保持既有 `ivyea_runtime.sqlite3` schema 2 稳定，也能贴近真实 FastAPI jobs 的 durable 状态、claim、heartbeat、progress、终态和 recovery 语义；把不同 Python 数据源强行双写进一个 SQLite 会造成迁移期间的数据归属和回放不一致。事务内 claim、租约和幂等索引提供了跨进程可验证的 ownership boundary，SSE 事件先落盘再通知订阅者，因此断线或重启不会丢掉已经提交的进度。

fixture-only 是默认安全策略。它让 focused tests 和 child-process probes 能在离线环境验证 recovery、并发、timeout、cancel、redaction、resource limits 和恶意 child-process denial，而不需要读取凭据、启动 Hermes/MCP/agent 或调用 Amazon、领星、ERP、Feishu、SellerSprite。`external_enabled` 只打开 policy 评估条件，并不凭空创建 transport；未注册或未接管能力必须 delegation，而不是成功响应。

没有选择直接替换旧 `/api` router，因为真实 automation/report/insight 的响应、权限、数据来源和副作用由 FastAPI services/lifespan 共同定义，且前端仍依赖这些既有 shapes。保留 sidecar ownership 并提供明确 503/delegation，使 Node slice 可以逐步被真实 adapter 替换，同时让部署方知道哪些能力仍要求 FastAPI。

## 后果

Node 现在拥有可独立验证的 durable background execution 和 progress streaming foundation，可以从 API 创建、查询、取消、恢复任务，按 owner/tenant/session 隔离，并在重启后恢复 stale run；自动化 definition 也有可审计的 schedule/pause/resume/concurrency 基础。它不等于完整 FastAPI automation、reports 或 insight 迁移，尤其不等于完整 IvyeaAgent 或全量 Node migration。

新增 `background_jobs.sqlite3` 必须放在持久化、支持 SQLite 文件锁的 `IVYEA_OPS_DATA_DIR`；retention cleanup 会删除过期的终态 run、attempt、event 和 audit。部署仍须保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 依赖和 sidecar 配置。Phase 17 tests/probes 使用临时目录、deterministic clock、fixture/mock adapter 和本地 child process，不代表生产外部 transport 或 CI 已通过。
