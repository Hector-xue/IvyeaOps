# ADR-0113 · Node Phase 24 bounded result archive 与 sidecar boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 24、PR #187

## 背景

Python 的结果能力分散在报告/Insight 生命周期、`server/app/services/capabilities/results.py` 和 `server/app/routers/ivyea_agent.py` bridge 中。消费方需要稳定的 result metadata、index、dotted-path read、分页/query、进度事件和受控下载，但真实报告生成、provider transport、Office/PDF builder 和业务写入不能在默认 offline Node runtime 中被安全等价运行。Phase 22/23 已有各自边界清晰的 fixture services，不能把它们泛化成会吞掉真实 transport 差异的万能存储层。

## 决策

新增独立 `ResultArchiveService`，只在显式 `resultFixtures` 注入时提供 bounded fixture-only result lifecycle。结果 value 与 metadata 脱敏后持久化到 `result_archive.sqlite3`；`BackgroundJobService` 继续负责 `fixture.result.archive` 的 durable status/events/audit/replay/cancel/resume/timeout/retry，payload 只携带 opaque `result_id` 和小的 execution metadata。Node 对齐 Python reference contract：24 位小写十六进制 ID、3 天 TTL、20 MiB value 上限、16K inline/page、dotted path、列表/文本分页、query、object overview、owner/tenant/exact-session isolation 和 bridge bad-request shape。

CSV、JSON、Markdown/MD、HTML 复用受控 `MediaExportService` artifact；XLSX、PDF、PPTX、PSD、deliverable、brief 只有显式 FastAPI artifact 才 delegated，不能合成伪文件。无 explicit fixture 时 direct `/v1` routes 返回 `503 sidecar_required`，bridge 不冒充 Node native 而继续 FastAPI proxy/fail-closed。结果、事件、错误和下载都标注 `provenance.fixture=true`、`external_transport=false`、`source=node_phase24_fixture`、`data_gap.code=fixture_only`；bootstrap/manifest 继续 `complete=false`。

## 理由

独立 archive 保持 Phase 22 Insight 与 Phase 23 market/playbook/Home 的消费方契约和故障边界，不引入隐式生产 transport。让 job service 管生命周期、archive 管结果值、media service 管 artifact，分别复用已有的 SQLite、scope、审计、脱敏和 Range 下载实现，避免突破 job payload/result 限额。显式 fixture 注入让本地 HTTP contract、重启 replay 和负向安全测试可验证，同时没有把 fixture 数据说成真实 provider freshness。

## 后果

Node 获得一组可持久化、可分页、可恢复、可审计的通用结果生命周期，能支持受控本地 CSV/JSON/Markdown/HTML 导出和 IvyeaAgent bridge readback。结果 archive 与 background jobs 必须使用同一个 data directory；否则 metadata 存在而 event job 不存在，会导致 replay 404。真实报告生成、远程 provider/data-source transport、Feishu/SIF、Amazon/LingXing/ERP writes、SellerSprite、Listing publish、CLI/PTY/media/desktop、Office/PDF rendering 和未迁移 IvyeaAgent paths 仍需 sidecar 或明确 unsupported/503，事项 138 不能标记 Done，Node overall `complete=false`。
