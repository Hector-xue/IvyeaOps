# ADR-0095 · Node provider-backed compatibility slice 与事项 140 fail-closed 边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 Phase 5 follow-up、现有 PR #187

## 背景

Phase 5 已经有独立的 Node runtime store、统一 SSE、MCP scope 和 interrupt 基础，但完整 IvyeaAgent、业务工具和生产 MCP 仍由 FastAPI 提供。下一切片需要让 `/v1/health`、`/v1/chat`、`/v1/chat/stream` 具备真实可验收的 provider-backed 行为，同时避免测试或默认部署意外访问外部模型；事项 140 的 Listing/SellerSprite 能力还没有完成等价迁移。

## 决策

- Node 继续使用 Chat Completions 兼容协议，支持 DeepSeek、OpenAI 和显式 OpenAI-compatible endpoint；`fixture`/`mock` 是默认测试 provider，只在进程内产生固定结果。
- 真实外部 provider 必须显式设置 `IVYEA_AGENT_EXTERNAL_ENABLED` 或等价 stored setting；未开启时 health 明确 `external_disabled`，chat/stream 返回 503，且不调用 fetch。API key 只进入 provider Authorization header。
- Node runtime 只承诺 Python consumer 可观察的 ChatBody、续聊、session/checkpoint、统一 SSE、取消和 permission/question interrupt 边界。`persist=false` 不写长期 session；provider tool call 即使用户批准也返回 `tool_execution_not_migrated`，不执行未审计工具。
- SellerSprite 浏览器、Cookie/localStorage/sessionStorage/token 访问和 API proxy 永远关闭；Listing publish execution 和 ERP 外部写入保持关闭。Node 对这些 `/v1` 路径返回明确的 501，并把真实业务留在 FastAPI sidecar；ERP 证据只允许 candidate-only/preview。

## 理由

显式 external opt-in 让默认安装、契约测试和隔离 probe 都能证明没有外部模型副作用；fixture provider 仍能覆盖完整请求、响应和 SSE 形状。聚合 provider tool-call delta 但不执行工具，可以把中断/恢复协议固定下来，同时不把“用户批准”误报成 Amazon、领星、SellerSprite 或 ERP 操作已经完成。事项 140 的安全开关采用强制关闭而不是读取请求值执行，避免浏览器凭据和生产写入在迁移期间悄悄进入 Node。

## 后果

Node `/v1/*` 在配置真实 provider 并明确开启出网后可以完成基础对话，但它仍不是完整 IvyeaAgent 替换；`/api/ivyea-agent/*`、知识库、视觉、业务工具、Listing/SellerSprite、报告、CLI/PTY、真实 MCP 和后台恢复继续依赖 FastAPI。需要未来逐能力完成 sidecar 对照、权限审计、取消、重启恢复和外部写入验收后，才能放宽对应边界。

## 验收

Node tests 使用临时目录、fixture provider、mock fetch 和进程内 MCP handler，不调用真实模型或业务系统；覆盖 external-disabled no-fetch、DeepSeek/OpenAI-compatible wire shape、tool-call delta 聚合、question resume、permission fail-closed、persist 生命周期和 Listing/SellerSprite/ERP 501 边界。
