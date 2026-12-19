# ADR-0093 · Node 阶段 4b relay 配置同步与 sidecar 边界

- **状态**：已交付切片，整体迁移仍在进行
- **日期**：2026-12-19
- **依据**：[事项 138](../reports/issue-138-skg-node-migration.md)、[PR #187](https://github.com/Hector-xue/IvyeaOps/pull/187)
- **关联**：[ADR-0089](./0089-node-migration-roadmap-and-auth-slice.md)、[ADR-0091](./0091-node-settings-core-write-and-crypto.md)、[ADR-0092](./0092-node-custom-data-source-write-probe-oauth-slice.md)

## 背景

阶段 4a 已由 Node 接管自定义数据源的 save/update/delete、MCP probe/test 和 OAuth
精确入口。Python 保存或删除数据源后还会把受管的 `ivyea-ops` MCP relay 写入
IvyeaAgent 的 `mcp.json`，并维护共享层 token；Python 的 `autoconfig`/`remap` 则是
一个包含工具清单、样例调用、字段匹配、数值类型和 scale 规则的业务流程，不是简单的
请求转发。settings PATCH 还会触发 Hermes、IvyeaAgent model、SIF 和 Feishu 等副作用。

Node edge 当前没有本地 `/api/mcp` JSON-RPC handler，也不能安全等价复刻 autoconfig /
remap 或外部 settings side effects。若 Node-only 部署写入一个指向不存在 handler 的
relay，用户会看到配置成功但智能体运行失败；若把复杂 autoconfig 改成假结果，则会污染
数据源能力映射。

## 决策

### 1. Node 只同步 relay 配置，不伪造 MCP handler

新增 `node/mcp-relay.mjs`，复用 Python 的文件和 token 兼容契约：

- 有启用的 custom source 且存在明确 relay URL 时，写入 `mcp.json` 的受管
  `ivyea-ops` entry：`transport=http`、`url`、Bearer read token、`trusted=true`、
  `readOnly=true`、`managedBy=ivyea-ops`。
- relay URL 优先取 `IVYEA_OPS_SHARED_MCP_URL`，否则由无凭据的
  `IVYEA_OPS_BACKEND_URL` 派生 `<backend>/api/mcp`。URL 含 username、password、query
  或 hash 时拒绝；显式无效 shared URL 不回退到 backend URL。
- 没有 sidecar/relay URL 时，启用数据源不会创建 `mcp.json`、
  `shared_layer_tokens.json` 或 `mcp_tokens.sqlite3`，也不会返回假 relay 已启用。
- 删除最后一个启用源时，只删除 `managedBy=ivyea-ops` 的 entry、撤销自己的 token 并
  删除自己的共享 token 记录；用户自有的同名 entry 永远不覆盖、不发 token。
- `mcp.json`、共享 token 文件和临时文件使用 0600 及原子 rename；共享 token 用与
  Python 相同的 `enc:v1:` AES-256-GCM，SQLite 只存 `ivmcp_` token 的 SHA-256 hash，
  scope 为 `read`，明文只进入 `mcp.json` 的 Authorization header，不进入响应、日志或
  relay 错误诊断。
- 已有 `mcp.json`、`mcpServers` 或共享 token JSON 损坏时 fail closed，不覆盖原文件。

save/delete 和 settings PATCH 仍先完成本地持久化，再 best-effort 调用 relay sync；同步
失败不改变原有成功响应 shape（save 仍为 `{source}`，delete 仍为 `{ok:true}`，settings
仍为 `{settings,secret_keys}`），也不把 token、URL 或文件路径细节暴露给客户端。

### 2. autoconfig/remap 保留 FastAPI 兼容契约

Node 不重写 `POST /api/data-sources/autoconfig` 和 `POST /api/data-sources/remap`。有
`IVYEA_OPS_BACKEND_URL` 时保留请求体、Cookie、状态码和响应体原样代理；没有 sidecar
时返回明确的 503 `runtime=node-edge` 诊断。Node 测试只用 fake sidecar 固定真实契约，
不调用供应商、Amazon、模型或生产 MCP。

### 3. settings side effects 只隔离 relay 这一项

Node `PATCH /api/settings` 继续只负责 settings schema 校验、known-key 过滤、加密和
原子持久化，并触发上面的可隔离 relay config sync。Hermes YAML/.env、IvyeaAgent
builtin/model 配置、SIF auto-wire、Feishu sync、settings probes/actions 和所有其它
外部网络或业务副作用继续由 FastAPI 提供；Node 不以本地 200 声称这些副作用已经完成。

### 4. 权限和 Origin 不因旁路改变

relay sync 只能从已通过现有 admin gate 的本地 save/delete/settings 请求触发。Node
unsafe 路由保持 FastAPI 等价的 Origin/Referer 检查顺序：先 Origin，再 admin，再读
body；普通登录用户继续收到 403，未登录继续收到 401。relay 模块本身不开放新 HTTP
入口，也不执行 MCP command。

## 后果

Node+FastAPI 部署可以在数据源保存后得到与 Python 兼容的只读 IvyeaAgent relay 配置，
并可安全复用 token 生命周期；Node-only 部署仍不会生成不可用 relay，删除最后一个源
也能清理 Node 自己管理的旧 entry/token。代价是完整 `/api/mcp` 仍必须由 FastAPI
sidecar 提供，且 relay URL 指向的 handler 必须可达。

`autoconfig`/`remap` 和 Hermes、IvyeaAgent model、SIF、Feishu 等 settings side effects
仍是迁移边界，不能把它们从 sidecar 列表中删除。后续若迁移 `/api/mcp`，必须继续验证
Bearer scope、60/min 限流、工具 scope 过滤和 token revoke，而不是仅凭 `mcp.json` 已写入
就扩大 Node 本地能力。

## 验收

- Node `server.test.mjs` 使用本地 fake sidecar、临时 data directory 和临时
  `IVYEA_HOME`，覆盖 relay save/update/delete、token/hash/encryption/0600、settings
  relay side effect、无 sidecar、不覆盖用户 entry、非法 relay URL、损坏配置 fail-closed。
- 覆盖 autoconfig/remap 请求体和响应 shape 原样 sidecar forwarding，以及无 sidecar
  的明确 503；覆盖 admin、Origin、响应脱敏和原有 save/delete/settings shape。
- 不登录真实 Amazon/店铺，不写供应商 API，不调用外部模型、ERP 或生产 MCP command。
