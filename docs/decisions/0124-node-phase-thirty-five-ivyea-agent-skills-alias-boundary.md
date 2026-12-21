# ADR-0124 · Phase 35 IvyeaAgent skills aliases 复用 builtin fixture，live skill store 保留 sidecar

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 35、现有 PR #187

## 背景

真实前端的能力页、排程页和 console catalog 已消费 `/api/ivyea-agent/skills` 与 `/api/ivyea-agent/skills/search`。Python `server/app/routers/ivyea_agent.py` 通过 `ivyea_agent_service.py` 连接 live IvyeaAgent skill catalog；该路径涉及 sidecar transport、真实技能存储、远程安装和潜在的不受信任 `SKILL.md` 执行，不能在默认 fixture/mock/offline/no-network 的 Node-only 部署中被假装本地实现。Node Phase 15 已有受控 `/v1/skills` builtin fixture、selection mutation、owner/session scope 和 `ivyea_compat.sqlite3` 持久化，因此这次需要补的是 API alias contract，而不是再造一个目录。

## 决策

在未配置 `IVYEA_OPS_BACKEND_URL` 时，Node 仅接管登录保护的 `GET /api/ivyea-agent/skills` 和 `GET /api/ivyea-agent/skills/search?q=...&limit=...`。handler 复用 `RuntimeService.compat` 的现有 `/v1/skills` 与 `/v1/skills/search` 实现，沿用同一 store、审计、redaction、selection owner/session isolation 和 query/limit bounds；响应明确标记 `source=node_fixture`、`trust_boundary=builtin_fixture_only`、`trust=builtin_fixture`、`executable=false`、`installable=false`、`external_transport=false` 和 `sidecar_required=false`。

这两个 aliases 是只读列表/搜索表面；既有 `/v1/skills/:id/select` 是唯一的本地 fixture selection mutation。Node 不读取 `~/.ivyea/skills`，不安装远程技能，不执行 `SKILL.md`、外部命令或不受信任技能。技能 mutation、installation、live IvyeaAgent catalog 和 execution 继续标记为 `sidecar_required`；配置 `IVYEA_OPS_BACKEND_URL` 时 alias handler 原样 fall through，让 FastAPI 保持 authoritative。local compatibility runtime 缺失时返回明确的 `503 sidecar_required`，而不是空成功或第二次网络请求。

## sunward-desktop 架构边界

已核实的 sunward-desktop 证据显示，Chat runtime 入口 `apps/runtime-daemon/src/index.ts` 由 Electron Main 的 `apps/desktop/src/main/runtime/runtime-daemon-connection.ts` 以 `ELECTRON_RUN_AS_NODE=1` 启动，并通过 `apps/runtime-daemon/src/transport/stdio-server.ts` 提供 Runtime V2 stdio/NDJSON transport。Creative Space 入口 `packages/creative-space/runtime/embedded-runtime-entry.ts` 是 Electron Main embedded runtime，绑定 `ipcMain`、`webContents`、preload channel 和 renderer lifecycle。

这些路径依赖的 `@sunward/chat-core`、`@sunward/claude-provider`、`@sunward/local-storage`、`@sunward/runtime-contracts` 等是 private/internal client assembly packages；未确认存在可独立部署、稳定版本化、Electron-independent 的 server-side harness。IvyeOps 必须保持独立的 server-side Node runtime，只共享版本化 protocol/schema，不 import 或依赖 `@sunward/*` private packages，也不把 Electron Main、renderer、preload、desktop Shell、本地凭据或浏览器自动化当作服务端能力。未来桌面专属能力若需接入，必须通过窄化、allowlist 的 Desktop Adapter；服务端 session、approval、policy、audit 和恢复状态仍由 IvyeOps authoritative store 负责，桌面客户端通过 HTTPS/SSE/WebSocket 连接。Phase 35/36 都不实现该 adapter。

## 理由

- 复用 `/v1/skills` 是唯一能保持 fixture catalog、selection metadata、owner/session isolation 和跨进程 replay 一致的实现，避免前端 alias 与现有 runtime 产生两份状态。
- builtin fixture 的 trust boundary 可以明确证明列表只是可展示的本地数据，`executable=false` / `installable=false` 防止把目录条目误解为可执行或可安装能力。
- live catalog、remote installation 和 untrusted skill execution 需要真实 IvyeaAgent 与 sidecar 授权；把它们留在 FastAPI 比读取本地用户技能目录或复制 agent store 更诚实，也避免引入任意代码执行面。
- 配置 backend 时保留原始 URL/query fallthrough，避免 Node 对同一请求做二次 transport 或改变 FastAPI 的 live contract。
- GET-only、认证、redaction、no-network、runtime-unavailable 503 和 fresh-process owner/session probe 让 bounded slice 的失败是可观察且可审计的。

## 后果

Node-only 部署可以让真实前端在离线模式下读取稳定的 builtin skill list/search，并回放同一份 local selection metadata，但不能显示真实 IvyeAgent catalog、远程安装状态或执行结果。`health`、`bootstrap` 和 `manifest` 继续 `complete=false`、`not_complete=true`；必须保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeAgent compatibility dependencies 和 authenticated sidecar。SellerSprite browser/storage/cookie/token access、Listing publish execution、LingXing operation writes 和 ERP writes 继续关闭或 candidate-only preview；事项 138 继续 In Progress，不标记 Done。
