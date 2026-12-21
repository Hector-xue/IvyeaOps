# ADR-0096 · Node Phase 6 durable runtime recovery 与非破坏性分支边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 Phase 6、现有 PR #187

## 背景

Phase 5 已提供 provider-backed Node runtime、session/checkpoint 基础表、SSE、取消和
permission/question interrupt，但状态仍不足以支持跨进程读取、进程异常退出后的显式恢复、
并发恢复序列化以及与 Python bridge 相同的 session 操作边界。只把状态留在一个 Node
进程或把恢复成功写死，会在服务重启、SSE 断开、provider 失败和重复 resume 时产生丢消息或
伪造完成状态。

同时，Python bridge 的 rewind 语义可以涉及文件快照和业务副作用，而这些能力尚未等价迁移。
Node 必须提供可验证的最小 session list/read/recover/cancel/rewind/branch contract，但不能
把消息分支误报成文件恢复或 Amazon、领星、SellerSprite、ERP 写入已经回滚。

## 决策

1. **durable store 使用独立 SQLite 文件。** Node 继续写
   `IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3`，不双写或自动迁移 Python 的
   `agent_sessions.sqlite3`。schema version 2 由 `runtime_meta` 和 `PRAGMA user_version`
   共同记录；打开时执行 `PRAGMA integrity_check`，拒绝高于当前版本的 schema、完整性失败的
   数据库以及损坏的 JSON 字段。写入使用 WAL、`busy_timeout=10000` 和 `BEGIN IMMEDIATE`，
   session/message/checkpoint/task/event 的状态变化在事务中原子提交。

2. **完整运行状态落盘。** 保留原始 user/assistant/tool 消息、tool call、permission/question
   pending/resolved/expired 状态、checkpoint version/expiry/lineage、task request/turn/
   process/lease/attempt/recovery 状态、最终结果、错误和取消状态。所有 SSE lifecycle 事件
   先追加到 `runtime_events`，再发给同进程订阅者；没有同进程 stream 时从 durable events
   polling/replay，客户端断开不会自动取消后台 task。

3. **恢复按 lease 和 child lineage 处理。** task claim 由 SQLite 事务、`process_id`、
   `lease_expires_at` 和 session active-task 检查保护；heartbeat 续租并观察跨进程
   `cancel_requested`。进程异常退出不会伪造 final；显式 resume 只接受有效 request、未过期
   checkpoint 和可恢复 task，原 task 标记 `restart_failed`/`consumed`，新 provider task
   使用新的 recovery turn 和 `parent_task_id`。活动 lease 返回 busy，重复 resume 返回
   duplicate/terminal error，过期 checkpoint 返回 `checkpoint_expired`，同一 session 不得
   并发启动第二个 recovery task。

4. **rewind/branch 只做 messages-only 的非破坏性分支。** 原始 session、messages、events
   和 task lineage 保留；Node 创建带 `parent_session_id`、`branch_anchor_seq` 的新 session，
   只复制 anchor 之前的消息并记录 `branch_created`。响应明确 `restore.files=false`，并列出
   `file_restore_not_migrated` 与 `listing_erp_external_writes_disabled`，不执行文件恢复、
   Amazon/领星/ERP 写入或其它业务 side effect。`dry_run` 只返回计划，不创建分支。

5. **未迁移能力继续 fail closed。** fixture/mock provider 是默认测试路径，真实 provider 仍须
   显式 external opt-in。provider 失败只写 failed/error，不写 final；用户 cancel 写
   cancelled；SSE 断开只清理订阅者；provider tool call 即使批准仍返回
   `tool_execution_not_migrated`。事项 140 的 SellerSprite browser/storage/token/API proxy、
   Listing publish execution 和 ERP external writes 继续关闭，真实业务 MCP、知识库、视觉
   T1/T2/T3、Amazon/领星工具、PTY/CLI、media/exports 和其它未迁移 API 继续由 FastAPI
   sidecar 提供。

## 理由

SQLite WAL、`BEGIN IMMEDIATE` 和 lease 是现有 Node 依赖中最小且可审计的跨进程锁边界，避免
引入第二套文件锁或只能在单进程内工作的内存状态。严格 integrity/JSON/schema 校验比静默
恢复为空对象更安全，因为 session 与 task 不能被悄悄截断；durable event log 让 SSE 断开、
跨进程读取和服务重启后的观察结果保持一致。

恢复创建 child task 而不是覆盖旧 task，既保留异常退出证据，也让重复 resume 能被事务拒绝。
messages-only branch 是当前 Python sidecar 能力的诚实子集：它满足会话历史和消费方的 branch
边界，同时不把无法回滚的文件或外部副作用包装成成功。

## 后果

Node 现在可以在多个 RuntimeStore/Node 子进程之间读取同一 session、checkpoint、task 和 event，
并在 lease 过期后通过显式 resume 恢复 fixture/provider task；代价是部署必须把 runtime DB
放在支持 SQLite locking 的持久卷上，备份需要包含该文件，损坏或版本不支持时 runtime 会
fail closed 并返回 503。跨进程 live replay 使用 durable event polling，不等同于任意进程间的
低延迟内存广播。

这仍不是完整 IvyeaAgent 替换。Python bridge 的文件快照 rewind、知识库、视觉、Amazon/领星
业务工具、真实生产 MCP、PTY/CLI、media/exports、后台业务调度和其它 `/api/ivyea-agent/*`
仍需要 FastAPI sidecar；Node 不得宣称这些能力已迁移。

## 验收

- `pnpm test`：52 个 fixture/integration tests，覆盖跨 store 读写、strict corruption/schema
  failure、event persistence、recovery child、duplicate/parallel resume、expired checkpoint、
  provider failure、cancel、SSE disconnect/background final、tool execution fail-closed 和
  non-destructive rewind/branch lineage。
- `node node/runtime-process-probe.mjs`：隔离 seed/recover 子进程模拟异常退出，验证跨进程
  recovery、原始 user message 不重复、duplicate resume、过期 checkpoint 和并发恢复序列化。
- `pnpm run lint`、`pnpm run typecheck`、`pnpm build`、`python3 -m compileall -q server` 和
  `git diff --check` 作为交付前校验；真实模型、Amazon、领星、SellerSprite、ERP 和生产 MCP
  默认不调用。
