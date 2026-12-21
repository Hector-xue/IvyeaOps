# ADR-0118 · Node Phase 29 媒体、导出与后台生命周期共享兼容元数据

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 29，PR #187

## 背景

Phase 25 已经提供受控 opaque-file processing，Phase 17/22-24 已经提供共享的 durable background job、结果归档和 SSE replay，Phase 19 已经提供本地 media/export 与 desktop plan facade。RuntimeService 实际已经注册这些路径，但 health、bootstrap、manifest 的 IvyeaAgent v1 compatibility registry 没有完整表达 `/v1/jobs`、`/v1/media/*`、`/v1/exports*`、`/v1/desktop/*` 和 `/v1/windows/*` 的 native、fixture-only 与 sidecar-required 边界。若只靠分散的路由实现或文档，消费方无法可靠判断哪些能力可以离线运行，也容易把 delegated job 误认为真实外部迁移。

## 决策

Phase 29 复用现有 `BackgroundJobService`、`MediaExportService`、`ResultArchiveService`、`DesktopCompatibilityService` 和 `RuntimeService`，只补齐共享 compatibility metadata 及 contract/security/process tests。Node 原生成功路径固定为 fixture/offline：后台任务支持持久化、租约恢复、取消/恢复、幂等和 SSE replay；媒体处理只接受 owner/tenant/session scoped opaque `file_id` 的 inspect；原生导出只允许 `csv`、`json`、`md`、`markdown`、`html`，产物继续存放于现有 media export store；desktop/Windows 只提供 plan-only status/capabilities。

XLSX、PDF、PPTX、PSD、deliverable、brief、Office/PDF/PSD/audio/video parsing、ffmpeg、thumbnail/Chrome rendering、桌面执行、shell、child process、真实 IvyeAgent/provider/MCP、Amazon/LingXing/ERP/Feishu/SIF 和业务写入继续明确登记为 delegated、unsupported 或 `503 sidecar_required`。`complete=false`、`not_complete=true`、`SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false` 和 ERP `candidate_only_preview` 继续是兼容合同的一部分。

## 理由

复用既有 store 和 lifecycle rail 可以让跨进程恢复、scope isolation、redaction 和 SSE cursor replay 的行为只有一份实现，也避免把 fixture 验证误写成真实 transport 迁移。共享 registry 让 health、bootstrap、manifest 和前端能力探测看到同一份 route/capability/boundary 信息；显式 delegated metadata 则保留 FastAPI sidecar 的消费方契约，不以空文件、伪解析或计划成功替代未等价的能力。

本阶段不引入 Office/媒体第三方解析器、浏览器自动化、桌面 shell 或外部 API client，因为这些会改变默认网络和执行安全模型，也不能在当前 fixture/offline 环境中完成等价发布验证。

## 后果

Node-only 部署可以可靠使用本地 fixture 的后台、opaque-file inspect、原生小格式导出、artifact download 和 plan-only desktop metadata；这些行为可以通过 focused HTTP contracts 和 fresh-process probes 验证。生产部署仍需保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 authenticated sidecar，才能提供真实 agent、外部 provider/data transport、Office/PDF/PSD/audio/video、桌面执行、CLI/PTY 和业务写入。事项 138 继续 In progress，bootstrap/manifest 不得标记迁移完成。
