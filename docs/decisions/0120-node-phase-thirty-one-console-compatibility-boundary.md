# ADR-0120 · Node Phase 31 console compatibility 与 sidecar index 边界

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 31，PR #187

## 背景

Python 的 console consumer 仍通过 `/ivyea-agent/console/*` 使用 agent brief、会话索引、导入、标题/工作区编辑、删除、审批待办/历史和 presets。真实 Python 实现的会话索引与 presets 位于 `console_sessions.sqlite3`，并包含真实 IvyeaAgent chat sessions；Node 不能读取、复制或把这份 sidecar index 说成自己的数据源。Phase 28 已经提供了独立的 `RuntimeStore` durable session/message/task/interrupt/event 生命周期，因此本阶段需要选择一组可以离线验证、又不会制造第二份真相的 bounded compatibility slice。

## 决策

Phase 31 在 Node 内接管以下本地兼容契约：

- `GET /v1/console/agent` 返回 FixtureProvider health-derived agent brief；`ready` 只代表本地 fixture provider 可用，不代表真实 IvyeAgent reachable。
- `GET/POST /v1/console/sessions`、`POST /v1/console/sessions/import`、`PATCH/DELETE /v1/console/sessions/{id}` 提供 RuntimeStore session metadata、创建、受控导入、编辑和删除；列表支持 owner、workspace、title/source/search、pagination，并复用现有 compatibility workspace accessor。workspace 只是显示标签，patch 不绑定 filesystem path。
- `GET /v1/console/approvals/pending` 只返回当前 principal 的 unresolved `permission` interrupts（`status=pending`）；`GET /v1/console/sessions/{id}/approvals` 返回当前可见会话的完整 approval history，包括 resolved、expired/timeout rows。RuntimeStore 毫秒时间戳按 Python consumer 约定转换为秒。
- `GET/POST /v1/console/presets` 与 `DELETE /v1/console/presets/{name}` 使用同一 `ivyea_runtime.sqlite3` 的 `runtime_console_presets` 表，主键为 `(name, owner)`；同一 owner 同名 upsert，list/delete 严格按当前 principal，不给 admin 额外跨 owner preset 可见性。

所有 Phase 31 durable state 复用既有 `RuntimeStore`：`runtime_sessions.meta_json` 保存 console metadata，`runtime_messages` 保存 import messages，`runtime_interrupts` 映射 permission approval，`runtime_events` 保留 runtime event rail，`runtime_console_presets` 保存 owner-scoped presets。schema version 从 2 升为 3；不新增 console SQLite、approval database、worker、stream registry、process controller、shell bridge 或 sidecar probe。

响应固定声明 `runtime=node-native`、`source=node_fixture`、`provenance.source=runtime_store`、`fixture_only=true`、`external_transport=false`；无法等价表示的真实 IvyeaAgent registry、Python console index、真实 agent auth/transport 使用 `data_gap` 和 `sidecar_required` 明确标出。session metadata、preview、approval fields 和 preset text 通过既有 redaction helper 处理并限长；普通 principal 精确 owner scope，admin 只按既有 runtime-session visibility 规则查看 session/approval。

删除活跃 session 时先 abort 本地 task，再删除 durable rows 并结束 live stream。取消 continuation 可能在下一个 microtask 运行，`RuntimeService._publish` 在 session 已不存在时安全 no-op，避免删除后的事件追加把成功的取消请求变成 500。

## 理由

RuntimeStore 已经是 Node runtime 的唯一 durable source，复用它可以让 metadata、messages、interrupts、events 和 presets 在 fresh process replay 中保持同一 owner/session 约束。使用显式 fixture provenance 可以让前端消费方得到真实契约形状，同时不误导使用者认为 Node 已经读取 Python `console_sessions.sqlite3` 或连接真实 IvyeAgent。

pending 与 history 分开查询是必要的兼容语义：Python `pending_approvals()` 只返回 `decision=''` 的未解决审批，而 `session_approvals()` 返回留痕历史。Node 使用 RuntimeStore 的 `status=pending` 和全状态 history 两条查询路径分别对齐这两个 consumer。

没有迁移真实 console index、agent auth、sidecar session discovery、文件 workspace binding 或外部 approval transport，因为这些需要读取 Python sidecar 状态或产生外部副作用，无法在 fixture/offline/no-network 发布验证中等价证明。

## 后果

Node-only 测试部署现在能提供可回放的 console metadata、导入消息、owner-scoped presets 和 permission approval lifecycle，并能验证 redaction、越权拒绝、pending/history 语义、删除取消和 fresh-process persistence。真实 console index、完整 agent brief、外部 transport、Python sidecar session/file index 和其它未迁移 IvyeaAgent paths 仍由 FastAPI sidecar 提供；`Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 authenticated sidecar 必须继续保留。

本阶段默认 fixture/mock/offline/no-network，保持 `SELLERSPRITE_BROWSER_ENABLED=false`、`sellersprite_browser_enabled=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、`lingxing_operate_enabled=false` 和 ERP listing evidence `candidate_only_preview`。事项 138 继续 In progress，`complete=false`、`not_complete=true` 不得改变。
