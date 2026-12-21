# ADR-0098 · Node Phase 8 MCP registry 与安全 tool-loop 边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / PR #187 Phase 8

## 背景

Node runtime 需要给 `/v1/chat`、`/v1/chat/stream` 和前端现有
`tool_use` / `tool_result` 消费方一个可验收的工具调用边界，但真实 MCP
配置与业务工具仍由 FastAPI 提供。Python `/api/mcp` 管的是用户级 Claude
MCP server 配置，IvyeaAgent MCP adapter 管的是 `~/.ivyea/mcp.json` 和
sidecar ops-tools；它们不是可以被 Node 内存 registry 静默替换的执行器。

同时，模型工具调用会跨越权限、Origin、schema、超时、取消、SSE 断开和
进程恢复边界。把参数和调用状态留在内存里，或者在失败后生成一个看似
成功的最终答案，都会破坏既有的 permission/question interrupt 和 durable
runtime contract，也可能把凭据或完整敏感 payload 写进日志。

## 决策

Node 增加独立的 `IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3`（schema version 1），
保存严格版本化的 MCP catalog、幂等调用状态和脱敏 audit。registry 只执行
显式注册的 Node fixture/native handler；FastAPI-owned tool 只保存
metadata，标记 `ownership=fastapi_sidecar`、`status=sidecar_required` 和
sidecar route，调用明确返回 `501 sidecar_required`。

catalog 必须有受支持的 JSON Schema 子集、schema version、source、scope、
risk/capability、read/write 标签和 provenance。未知 keyword/type、未来版本、
过期 schema、非法 scope/access/risk 都 fail-closed。list/call 统一检查
principal、scope、Origin、auth、读写权限、payload/result 大小、schema、
超时、AbortSignal 和持久化幂等 key；失败、拒绝、超时、取消和 sidecar
调用都产生明确错误，不伪造 `final`。

`/v1/chat` 与 `/v1/chat/stream` 的 tool-loop 最多八轮（或 `max_steps`），
模型的 tool call 先经过 permission/question interrupt，再由 registry 执行。
成功结果以脱敏的 `assistant.tool_calls` + `role=tool` 消息回传 provider，
只有 provider 正常完成才发布 `final`。工具事件复用现有 durable runtime
store 和 SSE：`tool_use`、`tool_result`、`error`、`audit` 与工具 checkpoint
都沿用已有 session/task 归属；重复幂等 key 回放已完成结果，失败只允许一次
显式 retry，running call 返回 duplicate，不自动重跑未知写操作。

Node 明确不读取 `~/.claude.json` 或 `~/.ivyea/mcp.json` 来执行工具，不启动
stdio，不调用真实外部 MCP、Amazon、领星、Feishu、SIF、SellerSprite、ERP
或生产写 API。现有 `/api/mcp` 和 `/api/ivyea-agent/*` 继续走 FastAPI
sidecar；Node 的 `/v1/mcp/tools` discovery response 只用 sidecar descriptor
说明 ownership，不宣称迁移完成。

## 理由

独立 SQLite 让 catalog、调用状态和 audit 具备跨进程锁、恢复和幂等语义，且
不会污染 Python 的 agent session 数据库。统一 registry gate 比在 provider、
HTTP route 和 fixture 各自复制权限检查更容易审计；严格 schema 比把非法
schema 静默变成空对象更能避免错误调用。

选择 fixture/native-only 是为了让本阶段可以在隔离进程和 mock provider 中
验收 tool-loop，而不把真实 MCP 凭据、外部网络或业务写操作引入 Node edge。
被否掉的方案是直接执行配置文件中的 http/sse/stdio server，或在工具失败后
让模型继续产出最终答复；前者扩大了未审计执行面，后者会把失败伪装成成功。

## 后果

本阶段可以验证 catalog/list/call、权限中断、多轮 tool-loop、SSE 生命周期、
取消、checkpoint、幂等回放、错误 retry 边界和敏感信息脱敏。前端已经能消费
兼容的工具事件，health 也明确报告 Node MCP discovery/tool-loop capability
以及 `mcp_external=false`。

代价是 Node 当前只能执行进程内显式注册的 fixture/native handler；真实 MCP
server、IvyeaAgent ops-tools 和 Amazon/领星/Feishu/SIF 等业务能力仍必须由
FastAPI sidecar 处理。`SELLERSPRITE_BROWSER_ENABLED`、浏览器 storage/Cookie/
localStorage/sessionStorage/token/API proxy、`LISTING_PUBLISH_EXECUTION_ENABLED`
和 ERP `candidate_only_preview` 安全边界不因本阶段改变。
