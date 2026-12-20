# ADR-0107 · Node Phase 18 terminal/process/streaming boundary

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138，PR #187，Phase 18 implementation

## 背景

FastAPI 的 terminal、agent console 和真实 CLI/PTY 由不同 router/service 共同提供：terminal live session 使用 POSIX PTY 或 Windows ConPTY，agent console 通过 pty manager 启动真实 IvyeaAgent CLI，聊天和任务又分别有 SSE、WebSocket、permission/question、cancel 和 durable runtime contract。前端 xterm consumer 依赖 snapshot/output/exit/error/pong、input/resize/ping 以及既有 `/api/terminal/*` 和 `/api/agent-cli/*` 路径。

Phase 18 需要先交付一个可验证的 Node runtime slice，覆盖 terminal session lifecycle、process status、durable history/audit、SSE replay 和 WebSocket upgrade，而不能在离线 SKG 环境里启动真实 shell、PTY、IvyeaAgent、Hermes、Docker、浏览器或生产服务，也不能把未等价迁移的 `/api` capability 伪装成 Node native。

## 决策

Node Phase 18 使用独立的 `IVYEA_OPS_DATA_DIR/terminal_runtime.sqlite3`，schema version 为 1，启用 SQLite WAL、事务、integrity/schema guard 和脱敏 audit。表 `terminal_meta`、`terminal_sessions`、`terminal_processes`、`terminal_events` 和 `terminal_audit` 保存 owner/tenant/runtime session、状态、退出码/信号、时间戳、审批、尺寸、runtime/output limits、事件 seq、历史和 process lineage；事件先写入数据库，再通知 live subscribers。

Node 只提供 `/v1` native facade：`/v1/terminal/sessions`（以及兼容的 `/v1/terminal/live/sessions`）及 session detail/history/events/process/input/resize/approve/close/audit routes，`/v1/processes` 的 start/status/stop/cancel/kill/restart routes，`POST /v1/cli/parse`，以及 `/v1/terminal/sessions/:id/ws` 的 RFC6455 upgrade。SSE 使用 named `event/data` envelope、`: connected`、heartbeat、`from=seq` replay 和 bounded queue；WebSocket 只接受 masked client text/ping/close frames，输出 `output`、`exit`、`error`、`system` 和 `pong`，并在 close/error/backpressure/runtime close 时释放连接。

执行 adapter 固定为 `fixture.echo`、`fixture.progress`、`fixture.sleep`、`fixture.fail`。默认没有 `node:child_process` 或 PTY 执行路径；command 必须 allowlist，cwd 只能是 `fixture://workspace`，env 必须为空对象。approval、owner/tenant scope、max sessions/concurrency/runtime/output、input/resize bounds、idle cleanup、orphan recovery、AbortController timeout/cancel/kill 和 secret redaction 都在 service/store boundary 统一执行。非 admin 越权返回 404，避免泄露 session/process 存在；runtime 重启把 durable running process 标成 `orphaned`/`SIGKILL`，不把断连或崩溃报告为成功。

真实 `/api/terminal/*`、`/api/agent-cli/*`、agent console SSE、真实 PTY/CLI 和 IvyeaAgent/Hermes session 保持 FastAPI sidecar ownership。Node 的 CLI facade 只规范化 fixture JSONL/event array 的 text/tool/permission/question/error/usage/final/cancelled/start 事件并脱敏；真实 CLI session route 明确返回 `503 sidecar_required` 与 `delegation=fastapi_sidecar`。

## 理由

独立数据库避免修改 `ivyea_runtime.sqlite3` schema 2，也不把 FastAPI `terminal_live.sqlite3` 或 agent session/PTY 状态双写成一个假兼容表。durable event-before-notify 让 SSE/WS 断线后可以按 seq 回放；bounded queue 和显式 close 防止慢客户端、断连任务或 runtime close 无限占用资源。

fixture-only adapter 让测试可以真实覆盖 approval pause/resume、input/resize、timeout、cancel/kill/restart、output truncation、concurrency、heartbeat、backpressure、resume、owner isolation、redaction 和 orphan recovery，同时不读取 Cookie/localStorage/sessionStorage/token、不执行任意 shell、不暴露凭据，也不需要网络或真实 agent。直接替换 `/api` ownership 会破坏现有 FastAPI response/error/auth/PTY contract，因此只增加清晰的 `/v1` boundary。

## 后果

Node 获得了可审计、可重启验证的 terminal/process/streaming foundation，能够在本地 fixture 范围内提供 durable lifecycle、SSE replay、WebSocket protocol handling 和 CLI event normalization。它不是 POSIX PTY/ConPTY、真实 child process、IvyeaAgent/Hermes CLI、agent console 或完整 FastAPI terminal migration；部署仍须保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 依赖和 sidecar 配置。

`terminal_runtime.sqlite3` 必须位于持久化且支持 SQLite 文件锁的 `IVYEA_OPS_DATA_DIR`。本阶段的 focused tests 和 process probe 只使用临时目录、fixture adapter 和本地 child process，不代表真实 CLI/PTY 或 GitHub CI 已通过；compatibility manifest 继续保持 `complete=false`。
