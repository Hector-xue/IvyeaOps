# ADR-0092 · Node 自定义数据源写入、MCP probe/test 与 OAuth 边界

- **状态**：已交付切片，整体迁移仍在进行
- **日期**：2026-12-19
- **依据**：[事项 138](../reports/issue-138-skg-node-migration.md)、[PR #187](https://github.com/Hector-xue/IvyeaOps/pull/187)
- **关联**：[ADR-0089](./0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0090](./0090-node-phase-two-read-slice.md)、[ADR-0091](./0091-node-settings-core-write-and-crypto.md)

## 背景

阶段二的 Node 只读路径已经能展示自定义数据源，但保存、删除、主动 probe、试跑和
OAuth 仍由 FastAPI 处理。第四阶段需要迁移一个可以独立验收的配置切片，同时保持
前端 `client/src/api/dataSources.ts` 的请求和响应形状、Python 的管理员/Origin 门禁、
密钥留存语义、业务失败响应以及 OAuth 回调安全边界。MCP、供应商、Amazon 店铺、
模型和 ERP 的真实外部调用不属于本阶段验证范围。

## 决策

### 1. Node 只接管精确的数据源动作

`node/server.mjs` 在通用 sidecar proxy 之前调用 `handleDataSourceRoute`，由 Node
本地处理：

- `POST /api/data-sources`
- `DELETE /api/data-sources/{slug}`
- `POST /api/data-sources/probe`
- `POST /api/data-sources/test`
- `POST /api/data-sources/oauth/start`
- `GET /api/data-sources/oauth/status`
- `GET /api/data-sources/oauth/callback`
- `POST /api/data-sources/oauth/logout`

`autoconfig`、`remap`、其它 data-source 动作和所有未迁移业务入口不被宽泛匹配，仍
代理到 `IVYEA_OPS_BACKEND_URL`；没有 sidecar 时返回带 `runtime=node-edge` 和配置
提示的 503。这样 Node 不会静默删除能力，也不会返回假成功。

### 2. 复用 Python 兼容的权限、Origin 和注册表契约

上述 data-source 路由沿用 FastAPI router 的管理员依赖：没有会话返回 401，普通
登录用户返回 403 `需要管理员权限`。unsafe 方法先检查允许的 `Origin`/`Referer`，
缺失或不允许时返回 403 `origin not allowed`，再读取请求体。

`custom-source-registry.mjs` 复刻 slug/id 规范化、transport/auth 校验、capability
清洗、surface 推导、timeout clamp、排序、删除 404 和空凭据回填：前端提交空的
`auth.value` 或 header value 时沿用已保存值；首次保存的空值仍为空；调用方提供的
`surfaces` 不参与持久化。自定义源保存在 `hub_settings.json` 的
`custom_data_sources` JSON 字符串中，`auth.value` 和 header 值单独用共享
`.master.key` 的 `enc:v1:` AES-256-GCM 加密；响应只返回空值与 `value_set`/
`headers_set` 标志。写入继续使用 `saveSettings` 的临时文件 + 原子 rename。

### 3. probe/test 只提供 provider-neutral 兼容层

`custom-source-mcp.mjs` 使用 Node 原生 `fetch`，支持裸 JSON、SSE `data:` 帧、MCP
initialize/session id、query/header/bearer/OAuth 鉴权、`tools/list` 和 `tools/call`。
HTTP 错误、JSON-RPC error、`result.isError`、非 OK code、限流标记和短错误文本会
被识别为失败。probe 失败仍以 HTTP 200 返回 `{ok:false,error,tools:[],count:0}`；
成功返回工具名、描述、参数和 required 列表，并明确提示工具清单不代表密钥有效。

Node test 覆盖 keyword/ASIN pipeline、ASIN 监控、拓展词和趋势等 provider-neutral
返回预览所需的映射/截断形状；校验错误（未知 capability、未配置 capability、空
query）返回 400，供应商或网络异常返回 `{ok:false,errors,result:null}`，不升级成
500。本阶段不把 Python 全部 provider 适配器、计费、限流策略或外部数据源搬进 Node。

### 4. OAuth token 与 callback 维持独立安全边界

`mcp-oauth.json` 独立保存 token/client 记录；access token、refresh token、
client secret 使用同一主密钥加密，文件和临时文件为 0600。resource key 按 scheme、
netloc、path 规范化并去掉 query/末尾斜杠。metadata discovery、动态注册、PKCE
S256、authorization code、refresh、status 和 logout 均由 Node 实现；pending state
只在进程内保存 15 分钟，绑定发起用户，单次消费。

status 只返回 `connected`、`issuer`、`scope`、`expires_at`、`can_refresh`、`expired`，
绝不返回 token/client secret。OAuth start 只允许 HTTPS 端点，回调 origin 只允许
HTTPS 根地址或 localhost/127.0.0.1 的 HTTP 根地址。回调页面对 HTML 文案做 escape，
postMessage payload 额外转义 `<`、`>`、`&`、U+2028/U+2029，并只投递到
`location.origin`。

### 5. 保存/删除的 relay 配置同步由 ADR-0093 取代

阶段 4a 当时只确认 `hub_settings.json` 的本地结果，不声明 relay 已同步。阶段 4b
已由 [ADR-0093](./0093-node-phase-four-b-relay-and-sidecar-boundaries.md) 补上可隔离
的配置同步：有明确 sidecar/shared relay URL 时 Node 复用 Python 兼容的受管 entry、
read token、hash 和 0600 文件边界；没有 sidecar 时不创建假 relay，完整 `/api/mcp`
handler 及其它 settings side effects 仍必须保留 FastAPI。

## 验收

- 本地 HTTP MCP fixture 覆盖 JSON/SSE、session id、query/header 鉴权、probe 成功与
  失败、tool error/non-OK code/短文本错误、test 成功与业务失败。
- 临时 data directory 覆盖 save/update/delete、空凭据留存、嵌套 `enc:v1:`、脱敏
  response、master key/mcp OAuth 文件权限和无 sidecar autoconfig/remap 503 诊断。
- 覆盖管理员 401、普通用户 403、Origin 缺失/错误/允许、OAuth HTTPS/root origin、
  state 单次消费、用户绑定、token 脱敏和 callback XSS 防护。
- 只使用本地 fixture、mock 或 recorded shape；不登录 Amazon，不写生产店铺，不调用
  外部模型、ERP、真实供应商或生产 MCP。
