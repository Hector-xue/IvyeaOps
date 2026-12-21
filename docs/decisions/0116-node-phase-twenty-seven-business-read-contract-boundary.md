# ADR-0116 · Node Phase 27 business-read contract and sidecar boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 27、PR #187

## 背景

Phase 21-23 已经提供了部分 Amazon、LingXing、store、cockpit、insight、market、playbook 和 Home 的 fixture-only read facade，但 Python 消费方仍使用 LingXing optimizer/automation metadata、Amazon audit list/detail、Feishu/SIF config status 以及 IvyeaAgent business tool catalog 的剩余契约。真实 transports 需要凭据、网络、重试和副作用边界，不能在 Node edge 迁移时用空对象或未验证的 HTTP client 代替。

同时，Amazon audit 的 `/{job_id}` 动态路径和 LingXing run ID 路径与启动、取消、下载等副作用路径相邻；如果 matcher 过宽，POST/下载请求可能被误当成只读 fixture。Feishu/SIF 的 configured 状态也不能把本地配置存在解释为 OAuth 已连接或 transport 已可用。

## 决策

Phase 27 复用 `BusinessReadonlyAdapter`、`FixtureReadonlyTransport`、`businessReadonlyRoute`、`normalizeBusinessReadonlyRequest` 和现有 runtime dispatch 顺序，不新建业务 transport、job/result/store 或外部 API client。仅在显式注入 fixture 或 `fixture=true` mock transport 时接管以下只读能力：

- LingXing optimizer runs/detail/findings、automation config/runs/detail、help、review providers 和 operate op-types；
- Amazon audit list/detail；
- 既有 LingXing/store/cockpit/insight/market/playbook/Home/ASIN read registry 的统一 metadata 与 limits；
- MCP catalog 中对应的 read-only/R0 fixture tools。

动态 ID 必须是 bounded decoded path component，拒绝空值、slash、反斜杠和控制字符；Amazon `download`、`start`、`cancel`、`clear-failed` 保留为 reserved sidecar/write paths，不能被 detail route 接管。响应保留 Python consumer fields，并统一附加 `surface=read`、deterministic `query_id`、owner/session provenance、fixture/source/sidecar path 和 data-gap 语义；数组 body 不被 metadata 污染，使用现有 `x-ivyea-query-id`、`x-ivyea-runtime` 和 `x-ivyea-provenance` headers。missing fixture、timeout、rate limit、forbidden、incomplete payload、row/response byte overflow 继续返回明确的 `503`、`504`、`429`、`403`、`502`、`413` 分类。

`GET /v1/config/feishu` 和 `GET /v1/config/sif` 只提供脱敏 status-only metadata：读取本地 configured boolean，返回空 secret values、`external_network=false`、`oauth=false`、`writes=false`、`probe=false` 和 `sidecar_required=true`。POST/action、真实 Feishu/SIF transport、OAuth、目录/knowledge/file/report 访问和业务写操作仍由 FastAPI sidecar 或明确的 `501/503` boundary 负责。SellerSprite browser/storage/Cookie/token/API proxy、Listing publish execution、ERP external write、Amazon/LingXing/ERP publish/adjust/inventory/order mutation 继续 fail-closed；ERP listing evidence 只能是 `candidate_only_preview`。

## 理由

复用现有 adapter rail 让 Phase 27 的 response shape、query ID、provenance、scope、redaction、audit、timeout、retry/取消边界和 Phase 21-23 的 array/SSE precedence 保持一致，也避免建立第二份业务路由清单或生命周期 store。显式 fixture 注入把可验证 contract 与生产 transport 分开，缺 fixture 时清晰返回 sidecar requirement，而不是伪造已连接或成功数据。

动态路由的 reserved ID 排除和 bounded identifier 校验把读取路径与 audit job side effects 分开；MCP 同步使用 read-only metadata，防止工具 catalog 变成隐式写执行器。Feishu/SIF 状态只报告配置存在性且清空凭据值，能满足连接中心/compatibility consumer 的状态展示而不泄漏 secret 或扩大权限。

## 后果

Node 在离线环境可以验证新增 LingXing/Amazon read contracts、MCP dynamic handler、owner/session isolation、provenance/query ID、redaction、data gaps、error mapping 和 negative write gates。运维和 migration report 可以明确列出已接的 fixture read 与仍 delegated 的 reports/provider/real data transport/Feishu/SIF/IvyeaAgent paths。

代价是 Node 仍不能查询真实店铺、执行 Amazon audit、调用 LingXing optimizer/automation/operate、下载真实报告、写 ERP/库存/订单、发布 Listing、读取 SellerSprite credentials 或完成 Feishu/SIF OAuth/写入；这些路径必须继续使用 authenticated FastAPI sidecar 或返回 `501/503`。`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent compatibility dependencies、sidecar routes 和 bootstrap/manifest `complete=false` 必须保留，事项 138 仍不得标记 Done。
