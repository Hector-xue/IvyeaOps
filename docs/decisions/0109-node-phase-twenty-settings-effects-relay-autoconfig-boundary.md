# ADR-0109 · Node Phase 20 settings effects, relay and data-source diagnostics boundary

- **状态**：已采纳
- **日期**：2026-12-20
- **背景**：settings side effects、managed relay、custom-source autoconfig/remap 和 IvyeaAgent Feishu/Amazon compatibility routes 仍与 FastAPI sidecar 并存。Phase 12 的 effect ledger 已有幂等、版本和锁，但需要覆盖更多配置域、可恢复 partial 状态和安全的跨进程 schema migration。

## 决定

1. `ivyea_settings_effects.sqlite3` 升级到 schema version 2。v1 数据库启动时只增加 `settings_json` 列并完成 `PRAGMA user_version` migration；未来版本 fail closed。计划、事件、owner、版本、idempotency key 和 O_EXCL mutation lock 继续由同一个 ledger 管理。
2. plan 中只保存脱敏 settings context。fixture adapter 的 apply/rollback 可以接收 changed settings keys 和 redacted values，但永远不能拿到原始 API key、token、header、webhook、custom-source auth 或 nested header secret。敏感字段既不进入响应、事件，也不进入 backup 明文。
3. settings actions registry 明确登记 Hermes、IvyeaAgent model、SIF、Feishu、managed data-source relay、Amazon 和 LingXing。没有显式注入 adapter 时所有这些 action 都是 `sidecar_required` / `fastapi_sidecar`；Node 不写 Hermes config、IvyeaAgent MCP、relay token、Feishu/Amazon/LingXing 外部状态，也不启动 child process。
4. mixed action plans 保留真实结果：纯 sidecar 为 `sidecar_required`，纯 fixture 为 `completed`，fixture + sidecar 为 `partial`，含 fixture failure 的混合计划为 `partial_failed`。已完成 fixture action 可以通过 rollback adapter 回滚；无 rollback adapter 时返回 `rollback_unsupported`，不伪造回滚成功。
5. `GET /api/settings/effects/capabilities`、`/v1/manifest` 和 `/v1/health` 报告 schema、action boundary、adapter status 和 sidecar delegation。公开 manifest 不暴露 settings dependency names；bootstrap/manifest 继续 `complete=false`。
6. `/api/data-sources/autoconfig` 和 `/api/data-sources/remap` 默认保持离线。没有 backend 时返回 `503`、`error=sidecar_required`、`delegation=fastapi_sidecar` 和 `external_network=false`；配置 backend 时由现有代理转给 FastAPI。只有 server 显式注入 `dataSourceAdapters` fixture 时 Node 才执行 bounded local adapter，并在返回前重新 validate/redact source/spec/report。
7. custom data-source save/delete 仍通过 `data_sources.sync_relay` effect 记录 relay operation。默认 relay result 是 sidecar delegation；fixture relay 只能在显式 adapter 下完成，绝不调用 `mcp-relay`、不写 `~/.ivyea/mcp.json`，也不覆盖 user-owned MCP server。
8. IvyeaAgent `/v1/system/service/*`、`/v1/auth/*`、`/v1/config/feishu*` 和 `/v1/config/amazon*` 继续复用 Node session/admin/Origin/CSRF boundary，但 service control、OAuth、真实 configure/action 和 external transport 都是 `501 sidecar_required` 或 status-only，不把 sidecar 能力标成 Node native。Amazon、LingXing、ERP 仍只读 fixture/provenance/query/data-gap；SellerSprite browser/storage/API proxy 和 Listing publish 始终关闭，ERP listing evidence 只能 `candidate_only_preview`。

## 校验

Phase 20 使用 temporary data directories、SQLite fixtures、mock/fixture adapters 和 localhost-only HTTP。focused tests 覆盖 v1 migration、redaction、partial/rollback、idempotency、owner isolation、Origin/admin、capability reporting、relay/autoconfig/remap、backup schema 和 SellerSprite/Listing safety；process probe 覆盖跨进程 persistence、migration、relay state、idempotency 和 redaction。生产 Hermes、IvyeaAgent、MCP、Feishu、Amazon、LingXing、ERP、SellerSprite、browser、shell、PowerShell 和写操作均未执行。

本 ADR 不宣称完整 IvyeaAgent 或全量 Node.js migration 完成；overall `complete=false` 保持，未迁移业务仍需要受保护的 FastAPI sidecar。
