# ADR-0117 · Node Phase 28 runtime lifecycle compatibility

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 / PR #187 Phase 28

## 背景

Phase 15-27 已在 Node 中建立 IvyeaAgent compatibility facade、durable runtime、MCP registry、fixture-only business reads 和 opaque file/media slices，但 stream/tool-loop 的兼容形状、事件元数据和跨进程生命周期边界仍分散在既有实现中。真实 IvyeaAgent、模型 provider、外部 MCP、业务 transport、OAuth 和 service control 仍由 FastAPI sidecar 负责，不能用一个 fixture facade 声称全量迁移完成。

Phase 28 需要在不重复创建 persistence 或 stream abstraction 的前提下，对照 Python bridge、真实 Ivyea backend 和 `/v1` consumers，提供可在离线 fixture/mock 中验收的 lifecycle contract：provider chunk normalization、durable SSE replay/resume、tool-loop retry/idempotency/audit、permission/question interrupt resume、cancel、rewind/branch、错误分类、redaction 和 owner/session isolation。

## 决策

复用既有 `RuntimeStore`、`LiveStreamRegistry` 和 `RuntimeService`，新增共享 `ivyeaRuntimeCompatibility` metadata，并让 health/bootstrap/manifest 明确声明 runtime-native、fixture-only 和 sidecar-required route families。Node 只在内置或显式注入的 fixture provider/MCP handler 下执行本阶段 success path；默认 external provider、external MCP、真实 IvyeaAgent 和业务 writes 均保持关闭或 fail-closed。

provider `token`/`text`、`vision_tier`、`tool_use`、`tool_result` 和 `error` chunks 统一映射到现有 durable event rail。RuntimeStore 作为跨进程 source of truth，live registry 只负责在线订阅；事件按 session/task sequence replay，request recovery 复用既有 task lineage，cancel 使用 AbortSignal 和 durable state，permission/question 通过 owner/session 校验恢复，rewind/branch 明确为 messages-only。MCP tool-loop 继续使用现有 registry、bounded retry、idempotency、audit 和 redaction，而不是在 Phase 28 另建执行器。

## 理由

复用既有生命周期实现可以保持已有 session/checkpoint/task/interrupt 语义、降低重复持久化造成的分歧，并让 Python bridge 的 SSE consumers 看到稳定的 named events。共享 metadata 让 UI、健康检查、部署人员和测试读取同一份能力边界；显式 fixture-only 注入能验证真实请求/响应/事件形状，又不会把网络、密钥、生产写操作或外部工具带进测试。

没有选择直接接入真实模型或 sidecar 作为测试依赖，因为那会使 focused/process tests 不可重复、泄露凭据并混淆 Node-native 与 delegated ownership。没有把 rewind/branch 扩展成文件或外部 side-effect rollback，因为现有 Python/业务契约不足以安全证明这种回滚等价性。

## 后果

Phase 28 能诚实地覆盖离线 runtime lifecycle：text/token/vision/tool/error event normalization、durable replay/resume、interrupt approval、cancel、tool-loop retry/idempotency、audit/redaction 和 scope isolation。测试可在 localhost、temporary dataDir 和独立 child processes 中运行，默认不访问真实网络。

这仍是部分兼容层。真实 IvyeaAgent transport、OAuth/subscription auth、model synchronization、remote knowledge/retrieval、service process control、PTY/CLI/media/desktop、Feishu/SIF/Amazon/LingXing/ERP transports、SellerSprite browser/API/storage/token 和 Listing publish 继续 sidecar-owned、unsupported 或 disabled；`complete=false` / `not_complete=true` 必须保持。部署仍需保留 `Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent 依赖和 authenticated FastAPI sidecar。
