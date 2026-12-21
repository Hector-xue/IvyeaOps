# ADR-0123 · Phase 34 IvyeaAgent status/version 只读本地元数据，升级保留 sidecar

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 34、现有 PR #187

## 背景

真实前端已经直接读取 `/api/ivyea-agent/status`、`/api/ivyea-agent/version`、`/upgrade` 和 `/upgrade/progress`。Python `ivyea_agent.py` 与 `ivyea_agent_service.py` 的 status/version 会探测本地 IvyeaAgent health、CLI 安装状态和 GitHub release；upgrade 会调用 CLI/pip、修改后台状态并控制服务。auth、service-control 和其它 `/api/ivyea-agent/*` aliases 还涉及 OAuth、凭据和进程副作用。Node-only Phase 34 必须保持 offline/no-network/no-shell，同时不能让前端路径无声地消失或把 fixture provider 伪装成真实 agent。

## 决策

Node 增加 `node/ivyea-agent-compat.mjs`，在未配置 `IVYEA_OPS_BACKEND_URL` 时仅接管登录保护的 `GET /api/ivyea-agent/status` 和 `GET /api/ivyea-agent/version`。status/version 只读取本地 settings/env 元数据：status 固定 `available=false`、`health=null`、`error=sidecar_required`；version 不推断 Node 包版本，版本字段为空并固定 `latest_known=false`、`update_available=false`。agent URL 只保留合法 HTTP(S) 的脱敏 scheme/host/port/path，userinfo、query、fragment 和 token 原值不返回；token 仅输出 `token_configured` 布尔值。

`POST /api/ivyea-agent/upgrade` 和 `GET /api/ivyea-agent/upgrade/progress` 在 Node-only 路径显式返回 HTTP 501、`error=sidecar_required`、`started=false` 或 `phase=idle`，不启动 CLI、pip、网络、重启或 service control。配置 `IVYEA_OPS_BACKEND_URL` 时 handler fall through，status/version/upgrade/progress 全部继续由现有 FastAPI proxy authoritative 处理。auth、service-control 和其它 IvyeaAgent aliases 不在 Phase 34 迁移，仍为 delegated/unsupported/sidecar_required。

## 理由

- status/version 是真实前端契约缺口，且可以只读本地配置，不需要复制 Python live probe 或引入外部副作用。
- 空版本、`available=false`、`health=null` 和显式 `sidecar_required` 比猜测版本或报告 fixture health 更诚实，能够区分 Node-native metadata、data gap 和 FastAPI live behavior。
- URL redaction 与 Boolean-only token contract 避免 userinfo、query token、fragment、加密 token 和环境变量泄露；Alice/Bob 返回相同的全局配置元数据，不建立错误的用户状态分支。
- 明确 501 upgrade boundary 防止前端把未实现的升级动作当成成功，也保留 FastAPI sidecar 的真实授权、CLI、release、restart 和 progress 语义。
- focused tests 与 fresh-process probe 验证认证、GET-only、no-network、URL/token redaction、owner/global consistency、backend fallthrough、跨进程 settings replay、隔离 data root 和无升级副作用。

## 后果

Node-only 部署可以让设置页和 agent dock 读取稳定、脱敏且可解释的本地 status/version metadata，但不能声称真实 IvyeaAgent 可用、已安装版本或可升级。配置 `IVYEA_OPS_BACKEND_URL` 的部署仍由 FastAPI 提供真实 status/version/upgrade；必须保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和 sidecar 路径。SellerSprite browser/storage/cookie/token/API proxy、Listing publish execution、LingXing operation writes 和 ERP writes 继续关闭或 candidate-only preview；事项 138 继续 In progress，health/bootstrap/manifest 仍为 `complete=false`、`not_complete=true`。
