# ADR-0100 · Node Phase 11 Amazon / LingXing / ERP 只读领域边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / PR #187 / Phase 11 retry

## 背景

事项 138 的下一块 Node 迁移需要覆盖 Amazon、领星/ERP 和运营驾驶舱的查询、证据
与能力目录，但这些接口同时包含真实供应商请求、缓存回退、管理员权限和写入副作用。
不能根据路由名称重写接口，也不能因为 Node 能返回一个 JSON 就把 fixture 当成真实
Amazon、LingXing 或 ERP 运行结果。

本阶段实现前复核了目标副本的真实 FastAPI routers/services、前端 API clients 和
capability registry：

- `server/app/routers/lingxing.py`、`services/lingxing_console.py`、
  `services/lingxing_data.py` 确认了 status/accounts/datasets/read 的权限、
  `{params, force}` body、dataset registry、分页参数和真实返回 `{dataset, rows,
  count, synced_at, cached, params}`。
- `server/app/routers/store_insights.py`、`services/store_insights_service.py` 确认了
  inventory/profit 的 query 名称、分页/窗口、stale/cache fallback、days 约束和
  币种隔离。
- `server/app/routers/cockpit.py`、`services/promotions_service.py`、
  `services/ads_board_service.py` 确认了 promotions、ads、hourly、status 的返回
  字段、错误数组和 hourly 的 12 campaign 上限；adjust/sync 仍是写边界。
- `server/app/routers/asin.py`、`routers/amazon.py` 确认了 ASIN detail 的登录与
  管理员 store 可见性，以及 `asin/inspect` 是严格 10 位格式校验 stub，不是 Amazon
  page transport。
- `client/src/api/lingxing.ts`、`cockpit.ts`、`insights.ts`、`client.ts` 和
  `AsinDetail.tsx` 确认了真实前端消费的 path、method、query/body 和字段。
- `server/app/services/capabilities/table.py`、`capabilities/registry.py` 确认了
  capability 名称、R0/R1、legacy sidecar path、参数和 admin boundary。

## 决策

Node 在 `/v1/*` 下接管一组 provider-neutral、fixture-only 的只读 facade；旧的
`/api/*` 继续按原顺序代理 FastAPI sidecar。默认 transport 是内存中的
`FixtureReadonlyTransport`，任何没有显式 `fixture=true` 的 transport 都在构造时被
拒绝，Node 不会直接 fetch Amazon、LingXing、ERP、供应商或生产 MCP。

本阶段选定的 Node 路径是：

| Capability | Node path / method | FastAPI sidecar path | 范围 |
|---|---|---|---|
| `lingxing.status` | `GET /v1/lingxing/status` | `GET /api/lingxing/status` | admin |
| `lingxing.accounts` | `GET /v1/lingxing/accounts` | `GET /api/lingxing/accounts` | admin |
| `lingxing.datasets` | `GET /v1/lingxing/datasets` | `GET /api/lingxing/datasets` | admin |
| `lingxing.read` | `POST /v1/lingxing/read/{dataset}` | `POST /api/lingxing/read/{dataset}` | admin |
| `store.inventory` | `GET /v1/store/inventory` | `GET /api/store/inventory` | admin |
| `store.profit` | `GET /v1/store/profit` | `GET /api/store/profit` | admin |
| `cockpit.promotions` | `GET /v1/cockpit/promotions` | `GET /api/cockpit/promotions` | admin |
| `cockpit.ads` | `GET /v1/cockpit/ads` | `GET /api/cockpit/ads` | admin |
| `cockpit.ads_hourly` | `GET /v1/cockpit/ads/hourly` | `GET /api/cockpit/ads/hourly` | admin |
| `cockpit.status` | `GET /v1/cockpit/status` | `GET /api/cockpit/status` | admin |
| `asin.detail` | `GET /v1/asin/{asin}` | `GET /api/asin/{asin}` | authenticated |
| `asin.inspect` | `POST /v1/amazon/asin/inspect` | `POST /api/amazon/asin/inspect` | authenticated, R1 |

`lingxing.read` 仅允许已核对的 `sellers`、`fba_stock`、`asin_profit`、
`product_performance`、`sp_campaign_report`、`sp_campaign_hour`、`promo_coupon`、
`promo_seckill`、`promo_manage`、`promo_vip_discount` 和 `promo_listing` 数据集。
`fba_stock`、`product_performance`、`sp_campaign_report` 需要真实 registry 要求的
`sid`，`sp_campaign_hour` 需要 `campaign_id`；`length`、`offset` 和 campaign id
按真实契约做非负整数校验/规范化，`sid` 保留领星的字符串语义。其它未核对的数据集
仍由 sidecar 提供。

Facade 保留有效上游 response 的字段，并附加：

- `capability`、`surface: "read"` 和确定性的 SHA-256 `query_id`；失败响应的
  `query_id` 固定为空字符串。
- `provenance.runtime`、`source`、`fixture`、`sidecar_path`、`query_id` 和
  owner/session scope。`/v1/business/capabilities` 和 `/v1/health` 暴露静态能力
  元数据，明确 `fixture_only=true` 与 `fastapi_sidecar` boundary。
- stale 字符串、errors 数组/对象和其它上游缺口保留 HTTP 200，但附加 `data_gap`；
  空数组是合法空结果，不被改成失败或伪造数据。

上游缺失、fixture 缺失、超时、限流、权限、payload 不完整和大小超限有固定且可诊断
的结果：`503 sidecar_required`、`504 upstream_timeout`、`429 upstream_rate_limited`、
`403 upstream_forbidden`、`502 incomplete_payload/upstream_failed` 和 `413` body/row/
response limit。错误、响应、provenance 和 audit detail 都经过现有
`BusinessStore.redactValue`，不会泄露 bearer、cookie、token、password、secret 或
API key。

## 安全与边界

- 复用现有 session cookie、`_principal`、admin gate 和 `BusinessStore` audit；本阶段
  的 GET 也启用 configured Origin allowlist，缺少/不允许 Origin 时 fail closed。
- fixture 必须声明 owner，可选 session_id；foreign owner/session 不会匹配数据。
  wildcard owner 只有显式 `admin_only=true` 且管理员上下文才可使用。限流按
  owner/session/capability 组合保存在进程内，默认每 60 秒 60 次；timeout、row 和
  serialized response limits 可注入测试值。
- `LISTING_PUBLISH_EXECUTION_ENABLED` 仍固定为 false。SellerSprite 仍默认关闭，
  只允许用户主动 visible DOM/CSV/JSON/XLSX read-only ingest，不读 Cookie、
  localStorage、sessionStorage、token，不代理 SellerSprite API。Listing/ERP evidence
  继续是 `candidate_only_preview`，不调用 `product/publish` 或领星 operate。
- Amazon audit/listing/refresh/crawl/job、LingXing probe/account mutation/operate/
  optimizer/automation、广告调价/sync、库存/订单更新、Listing publish、ERP product
  publish、自动化、真实 MCP 和供应商 transport 明确保持 `fastapi_sidecar` 或
  `unsupported`，不能通过新 facade 静默开启。

## 验收

`node/server.test.mjs` 通过 HTTP 真实 dispatch 覆盖能力目录、source-field preservation、
分页/参数 coercion、空结果、partial/stale data gap、缺 fixture、timeout、permission、
不完整 payload、脱敏、body/row/response limits、认证、Origin、admin/user scope、
owner/session isolation、rate limit、method mismatch 和写路径 blockers。
`node/business-readonly-process-probe.mjs` 在两个独立子进程和临时数据目录中验证
scoped fixture success、opaque query/provenance、rate limit、foreign session denial、
missing fixture fail-closed 和 fixture-only/no-external-transport 标记。

## 后果

部署者可以在没有任何供应商凭据和网络请求的环境里验证前端所需的领域 contract，
并获得可追踪的 query/provenance 和明确的数据缺口；这为以后逐个接入真实 provider
留下了适配器边界，而不是把未经验证的字段或副作用带进 Node。

这不是 Amazon、LingXing 或 ERP 的真实 provider migration，也不是全量 Node 迁移。
没有 fixture 时这些 `/v1` 路径会明确要求 FastAPI sidecar；现有 `/api` 路由、真实
业务查询、所有写入、报告/自动化和生产 MCP ownership 均保持不变。
