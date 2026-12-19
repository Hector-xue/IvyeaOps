# ADR-0094 · Node 阶段五先落地 provider-neutral runtime 基础层

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 Phase 5、现有 PR #187

## 背景

IvyeaOps 目前由 React/Vite 前端、FastAPI 业务服务和本机 IvyeaAgent 共同提供完整能力。
阶段 4b 已把 Node 的自定义数据源写入、probe/test、OAuth 和受 sidecar 门控的 relay
配置同步边界固定下来，但 `/api/ivyea-agent/*`、知识库、视觉 T1/T2/T3、Amazon、领星、
报告、CLI/PTY、后台任务和生产 MCP 仍由 FastAPI 及 IvyeaAgent 提供。

负责人确认当前没有可直接替换 IvyeaAgent 的 Node drop-in runtime，因此本阶段不能把一个
“能返回 200 的聊天壳”宣称成完整替换；同时需要为后续迁移建立可测试、可回滚、provider-neutral
的原生 Node 基础层。

## 决策

Node 只在新的 `/v1/*` facade 接管最小 runtime 基础能力：

- 用 Chat Completions 兼容协议抽象 provider，内置 DeepSeek、OpenAI 和显式配置的
  OpenAI-compatible endpoint；API key 只进入请求 Authorization header，不进入 health、响应、
  日志或固定错误正文。
- 用独立的 `ivyea_runtime.sqlite3` 保存 runtime sessions、messages、checkpoints、tasks 和
  permission/question interrupts。它不双写 Python 的 `agent_sessions.sqlite3`，也不声称复刻
  Python 完整 branch、summary 或任务恢复语义。
- 用统一 SSE event/data frame 和进程内 live registry 提供 `start`、`token`、`final`、`error`、
  `cancelled`、`injected`、permission/question request 等最小事件；客户端断开只移除订阅者，
  显式 cancel 才中止 provider task。
- 提供 `/v1/health`、`/v1/chat`、`/v1/chat/stream`、sessions/checkpoints、cancel/inject/resume、
  pending permission/question 和 MCP discovery/call facade。无 provider 配置时返回 503，不能
  返回假文本或假外部副作用。
- MCP 只接受进程内显式注册的 metadata + handler，工具带 input schema、read/write scope 和
  fixture 标记；Node 不读取生产 `mcp.json`、不启动 stdio/command、不调用 Amazon、领星、供应商、
  ERP 或生产 MCP 写操作。批准 provider tool call 也明确返回 `tool_execution_not_migrated`。
- interrupt 的 owner、kind、status、expires_at 和 response 持久化；unknown 返回 404，过期、重复、
  类型/归属冲突返回 409，恢复只在当前进程存在 waiter/task 时发生。进程重启后的 background task
  不伪造恢复，resume 明确返回 `process_restart_not_recoverable`。

现有 `/api/ivyea-agent/*` 和其他 `/api/*` 路径保持 FastAPI sidecar 兼容边界；Node 的 `/v1/*`
路由在静态 fallback 和 `/api/*` proxy 之前处理，但不改变现有 Python consumer contract。

## 理由

方案一的独立 runtime store 让 Node 可以先验证会话、流式、取消、中断、权限和 provider 契约，
又不会和 Python 数据库并行双写造成会话冲突或数据丢失。Chat Completions 是 DeepSeek、OpenAI
及多数兼容服务共同支持的窄协议，适合先做 provider-neutral 适配器；provider URL 会拒绝
非 HTTP(S)、凭据、query 和 fragment，减少把 secret 误带入请求目标的风险。

把 MCP 限定为显式 in-process fixture/handler，保留后续注册真实 capability 的位置，同时避免
把 `mcp.json`、stdio 子进程和未审计生产写操作偷偷带入 Node。permission/question 采用显式
pending state，能让前端和 sidecar 清楚区分“用户已批准”“等待中”“过期”“能力未迁移”，不以
本地 200 冒充外部操作已经完成。

直接复制 Python IvyeaAgent 全部 `/v1/*`、任务恢复、知识库或业务工具会把真实 session、权限、
MCP、视觉和外部服务契约压缩成未经验证的近似实现，因此本阶段不采用。

## 后果

正面后果：Node-only 在配置 provider 后可以进行受认证和 session ownership 保护的基础对话，
能流式 replay、落盘消息/checkpoint、显式取消任务，并可用 fixture 验证 MCP scope 和中断恢复；
provider/network 错误、断开连接和进程重启边界都有可观察的状态。测试全部使用临时目录、fake
provider、fixture handler 和本地 fetch，不接触真实模型或生产 MCP。

代价和剩余边界：`ivyea_runtime.sqlite3` 不是 Python `agent_sessions.sqlite3` 的迁移替代物，
当前没有跨进程 task recovery、完整 rewind/branch、真实 MCP registry、知识库、视觉链、Amazon/
领星/报告、CLI/PTY 或前端切换；`/api/ivyea-agent/*` 仍必须有 FastAPI sidecar。真正执行外部
工具前还要单独完成 capability、scope、审计、限流、取消、重启和双栈 fixture 验收。

## 验收边界

本阶段至少由 Node tests 固定以下事实：

- DeepSeek/OpenAI-compatible 配置默认值、URL 校验、Chat Completions JSON/SSE 请求解析和 secret redaction；
- `/v1/health`、chat、stream、sessions、checkpoint、provider unavailable 503；
- 客户端断开后后台任务仍可完成，显式 cancel 会让 provider 收到 abort 并返回真实 cancelled 状态；
- session ownership、unknown/expired/duplicate interrupt 的 404/409、question waiter resume；
- MCP read/write scope gate、invalid scope/arguments、fixture handler 和未迁移 tool execution；
- `pnpm test`、`pnpm run lint`、前端 typecheck/build、Python compileall、git diff check 和隔离 Node process probe 的结果按环境如实落档。
