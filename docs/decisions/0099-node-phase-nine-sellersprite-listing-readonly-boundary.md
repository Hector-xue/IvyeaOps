# ADR-0099 · Node Phase 9 SellerSprite 可见导入与 Listing 只读边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / 事项 140 / PR #187 Phase 9

## 背景

事项 140 的 SellerSprite 和 Listing 交接包含浏览器桥、竞品/关键词导出、Amazon
product search、getProductType、ERP Listing 证据和发布预览。它们的真实返回形状、
字段含义和副作用边界已在 `lingcod` HEAD `210c8a8` 中核对；不能因为 Node 路由名称
相同就把未验证字段当成官方属性，也不能把用户浏览器凭据或 ERP 证据带入写操作。

Node 需要一个可测试的本地切片，同时保持现有前端的错误、来源、查询 ID 和数据缺口
语义。真实 SellerSprite API、插件/后台浏览器控制、Amazon/领星写操作及复杂业务
仍属于 FastAPI sidecar。

## 决策

Node 新增独立的 `IVYEA_OPS_DATA_DIR/ivyea_business.sqlite3`（schema version 1），
与 runtime、knowledge 和 MCP 数据库分离。SellerSprite 只接收用户主动提交的可见
`title`、SellerSprite HTTPS `url`、可见 `text` 和 `tables`，或者用户选择的 CSV、
JSON、XLSX 文件；pairing token 5 分钟有效且只能消费一次，token 只保存 SHA-256
hash。所有导入限制 2 MiB ingest body、20 MiB 文件、1000 行、200000 字符和每用户
每 60 秒 10 次，并记录脱敏 provenance/audit、owner/session 归属和导入历史；历史
不保存原始全文。Origin 仅允许 HTTPS `sellersprite.com` 子域，未知 DOM 字段、凭据/存储/
token 字段、URL 查询/片段/认证信息和路径穿越均拒绝。

`SELLERSPRITE_BROWSER_ENABLED` 默认关闭；显式开启只打开上述 visible DOM/upload
bridge，仍强制 `credential_access=false`、`network_api=false`、无 Cookie、
localStorage、sessionStorage、token、插件和后台控制。关闭时 pair/upload/ingest
返回明确 `BRIDGE_DISABLED`/403，不能隐式降级为开启。

Listing 只提供 fixture-backed read/preview：product search 只在 opaque attributes
非空且身份完全匹配时生成 `query_id`；product type 只接受包含 Object `properties`
的有效 JSON Schema；ERP evidence 只投影 review-safe 字段，完整 SKU/ASIN/store/
marketplace/product type 身份匹配时才生成 query ID。查询失败、身份不匹配、缺少
fixture 或 schema 无效保留 `data_gap`、`error`、`provenance` 和空 `query_id`，不猜
字段。标题、五点、描述和 ERP 证据在 preview 中只能是 `candidate_only`，图片 URL
不是官方 image locator；`official_request=null`、`write_gate.ready=false`、
`external_writes=false` 和 `lingxing_operate_enabled=false` 固定不变。

## 理由

独立业务库避免把可见导入和 Listing 查询状态混入 Phase 8 MCP 或 Agent session，
也让跨进程持久化、锁、owner/session 过滤、撤销和一次性消费可以被单独探针验证。
只接受用户明确提交的可见数据和文件，能够支持现有工作流而不扩大浏览器凭据和远程
控制的权限面。opaque attributes、身份匹配和空 query ID 规则避免把未知接口字段或
ERP 内部字段伪装成 Amazon 官方属性。

被否掉的方案是读取浏览器 Cookie/localStorage、启动插件或后台浏览器、代理 SellerSprite
API、调用领星 product/publish，或者把 ERP 标题/品牌/价格直接复制到 publish body；这些
都会跨越用户主动触发、凭据、外部网络或写入审批边界。

## 后果

Node 现在可以在无外部服务的 fixture/本地环境中验收 SellerSprite pair/ingest/upload/
imports/revoke、CSV/JSON/XLSX bounded parsing、Listing query/evidence/preview 和
candidate mapping。`business-process-probe` 验证跨进程业务库持久化、重复消费、
owner/session 隔离、0600、JSON/SQLite 损坏和未来 schema fail-closed。

真实 SellerSprite API、插件/后台浏览器、Amazon/ERP/领星写操作、Listing publish 和
未迁移的 Listing 复杂流程仍由 FastAPI sidecar 负责；Node 不宣称完整业务迁移，且
`/api/sellersprite-browser/*`、真实 publish 和其它复杂业务 ownership 不变。
