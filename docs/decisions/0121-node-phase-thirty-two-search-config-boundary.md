# ADR-0121 · Node Phase 32 search configuration compatibility boundary

- **日期**：2026-12-20
- **状态**：Accepted
- **范围**：事项 138 Phase 32

## 背景

真实 Python settings consumer 在 `server/app/routers/hub_settings.py` 暴露了普通登录用户可用的 `GET/POST /api/settings/search`。`settings_center` 通过 `ivyea_agent_service.search_status()` 和 `search_configure()` 调用 IvyeaAgent bridge 的 `GET/POST /v1/config/search`；前端 `SearchSection` 依赖 `ok`、provider、label、configured、detail、need_provider 和 choices，并以 60 秒 timeout 保存 api key、base URL、provider 或 clear。此前 Node 没有这两个兼容入口。

本阶段必须保持 fixture/mock/offline/no-network，不接触真实 IvyeaAgent、搜索 provider、密钥、生产服务或外部 transport；同时不能把 sidecar 的真实配置结果伪装成 Node 已完成。

## 决策

1. 在 `node/search-config.mjs` 建立共享契约模块，供 `/api/settings/search` 与 `/v1/config/search` 共用 choices、类型/长度/provider allowlist/base URL 校验、默认 status、clear 语义和 redaction。支持的 provider choice 仅为 `bocha`、`tavily`、`brave`、`serper`、`searxng`。
2. Node-only status 固定为内置离线 provider：`provider=builtin`、`configured=false`、`fixture_only=true`、`external_transport=false`、`credentials_persisted=false`、`provider_probe=false`。这描述的是兼容层状态，不是搜索 provider 已连接。
3. `POST {"clear":true}` 只执行 local compatibility reset，返回 `local_reset=true`、`sidecar_reset=false`。它不读写真实 IvyeAgent 配置，因此不能声称清理 sidecar。
4. 外部 `api_key`、`base_url` 或 provider configuration 永远不在 Node 本地执行。`/v1/config/search` 返回 `501 sidecar_required`；为保留 Python settings-center/frontend 的 body error branch，Node-only `/api/settings/search` 返回 HTTP 200、`ok=false`、`error=sidecar_required`，且两个入口都不回显提交值。
5. 若设置 `IVYEA_OPS_BACKEND_URL`，`/api/settings/search` 不拦截请求，继续走现有 FastAPI proxy。sidecar 是真实 external configuration、provider probe 和 reset 的权威实现。
6. 不把搜索凭据、默认 provider 或 base URL 加入 `DEFAULT_SETTINGS`、`SECRET_KEYS`、RuntimeStore、audit detail 或任何新的持久化表。health/bootstrap/manifest 只暴露 capability/boundary metadata，并持续声明 `complete=false` / `not_complete=true`。

## 取舍与边界

- Node-native：离线 status、provider choices、输入验证、local-only clear、capability/manifest metadata。
- Fixture/mock：测试中的 FixtureProvider、fixture auth、localhost server 和临时 data roots；它们不代表真实搜索 transport。
- Delegated：真实 api key/base URL/provider configure、provider discovery/probe、search requests、真实 reset，以及配置 backend 时的 `/api/settings/search`。
- Unsupported/disabled：Node 不启动 sidecar、不调用 provider、不读取浏览器或系统凭据、不连接网络；SellerSprite、Listing publish、LingXing operate 和 ERP 写入边界保持原值。

## 验证

`node/phase32.test.mjs` 覆盖未认证、Origin/CSRF、status/reset/delegation、invalid provider/base URL/body、secret redaction、capability metadata、principal/data-root isolation 和 settings/logs 不泄露。`node/phase32-process-probe.mjs` 在 fresh child processes 中验证外部配置与 clear 不落盘、不 replay，且 isolated data root 保持空状态。所有 Phase 32 probe 默认使用 `IVYEA_AGENT_EXTERNAL_ENABLED=0`、`IVYEA_MCP_EXTERNAL_ENABLED=0`、`IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`、`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false` 和 `lingxing_operate_enabled=false`。

事项 138 仍为 In progress，`complete=false`、`not_complete=true`；本 ADR 不表示全量 Node 迁移完成，也不允许删除 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 或 sidecar 路径。
