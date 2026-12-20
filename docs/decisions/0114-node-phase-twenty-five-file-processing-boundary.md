# ADR-0114 · Node Phase 25 bounded opaque-file processing boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 25、PR #187

## 背景

Python 的文件消费分散在 `file_preview.py`、media video routes、广告审计上传/导出、IvyeaAgent console files 和结果下载路径。它们同时覆盖文本、图片、Office、PDF、PSD、音视频、ffmpeg、Chrome 和真实 provider/report 任务。Node 标准库可以安全检查受控本地文件的文本内容和图片头，但不能在不引入不受控执行链或改变语义的情况下等价解析 Office/PDF/PSD/媒体格式。任意路径、URL、shell 或原始内容入口也会破坏 Phase 15/19 已建立的 opaque-id、owner/session 和 no-network 边界。

## 决策

Phase 25 只提供基于既有 `MediaExportService` 的 bounded `inspect` operation：调用方必须先上传并取得 owner/tenant/session scoped opaque `file_id`，处理请求只携带该 ID、操作名和可选的最多 10 秒 fixture delay。`POST /v1/media/files/:id/process` 与 `/v1/media/process/jobs` 复用 `BackgroundJobService` 的 durable status、progress、SSE replay、cancel、timeout、retry、audit 和 recovery；不创建第二套文件或任务存储。

Node 原生只处理受界限的文本和图片。文本读取沿用 512 KiB source bound，结果 preview 最多 64 KiB，并遮蔽 Bearer、password/passwd、token、secret、cookie、authorization、api-key 和 private-key 等敏感模式；图片只返回 magic/header、尺寸等 metadata，并固定 `raw_available=false`。PDF、PSD、Office ZIP/DOCX/XLSX/PPTX、audio/video 仅返回 durable `delegated` 终态，`error=sidecar_required`、`delegation=fastapi_sidecar`、provenance 和 data-gap 清楚说明边界，不合成伪解析结果。显式 `resultFixtures` 时原生结果再复用 `ResultArchiveService`；没有它仍可完成 native processing，但不返回 `result_id`。

## 理由

opaque file ID 是前端和 Python consumer 都能接受的受控寻址方式，同时阻断路径穿越、任意本地读取、file URL、远端下载、隐式 shell 和 raw request body 泄露。复用已有 media storage、background jobs、result archive 和 backup/restore 让文件、任务、事件、结果及审计拥有一致的持久化、scope、redaction、idempotency 和 lifecycle 语义。仅承诺 text/image 是标准库可验证的等价 slice；对 Office/PDF/PSD/audio/video 明确 sidecar_required，比返回空文件或伪造成功更符合 Python consumer contract。

## 后果

Node 得到一个可离线验收、可跨进程恢复、可回放、可取消/超时的文件处理 facade，支持文本敏感内容脱敏和图片头 metadata；既有 `media_exports.sqlite3`、`media-export-files/`、`background_jobs.sqlite3`、`result_archive.sqlite3` 会由现有备份收集边界一并持久化。Phase 25 不迁移 ffmpeg、PDF/Office/PSD 语义、console files、广告审计/provider 生成、真实报告/导出、云盘、MCP、Feishu、Amazon、LingXing、ERP、SellerSprite、Listing publish、CLI/PTY 或 desktop execution；这些路径继续 delegated/unsupported/503，`complete=false` 和事项 138 未完成状态保持。