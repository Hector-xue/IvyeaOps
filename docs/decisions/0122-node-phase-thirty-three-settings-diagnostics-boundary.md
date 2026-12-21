# ADR-0122 · Phase 33 settings diagnostics 只读本地元数据，真实探测保留 sidecar

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 33、现有 PR #187

## 背景

Python `hub_settings` 暴露 `GET /settings/health` 和 `GET /settings/ai-log`，前端设置中心和服务器监控页已经直接消费这两个契约。Python health 会执行网络、IvyeaAgent、CLI/PATH、视觉和集成探测；Python AI log 依赖进程内 `ai_synthesis_service` deque。Node 迁移必须默认 fixture/mock/offline/no-network，不能把这些 live probe 或进程内数据缺口伪装成 Node 已完成。

## 决策

Node 新增共享 `settings-diagnostics.mjs`，通过 `/api/settings/health` 和 `/api/settings/ai-log` 提供登录保护的本地兼容 facade。health 只读取加密 settings 解密后的配置存在性、显式本地路径元数据和注入 FixtureProvider 的 health metadata；AI log 返回 `calls: []` 并标明 `node_empty_compatibility_log`、`data_gap`、`sidecar_required`。任何网络、子进程、PATH 解析、IvyeaAgent/视觉探测和外部 transport 都保持关闭；配置 `IVYEA_OPS_BACKEND_URL` 时两条路径 fall through 到现有 FastAPI proxy。

## 理由

- 这覆盖了真实前端 consumer 尚未接管的 bounded settings slice，同时不重复实现已完成的 `/v1` runtime、console、files、jobs、media/export 或 search paths。
- 显式 `fixture_only`、`probe=false`、`external_transport=false`、`sidecar_probe=false`、`child_process=false` 和 provenance 能让 UI/运维区分 Node-native、fixture、delegated、unsupported、disabled 与 sidecar-required。
- 复制 Python live probes会违反离线开发和 SellerSprite/业务 transport 禁用边界；伪造 AI 历史则会把 Node 数据缺口误报成真实调用记录。
- 健康响应只返回 configured boolean 和受控路径状态，不返回 key/token/cookie/localStorage/sessionStorage；SellerSprite 的 browser/cookie/token access 固定为 false。

## 后果

Node-only 部署可以展示稳定的本地 settings health metadata，并让服务器监控页明确显示 AI log 当前为空；它不能声称外部服务已连接、真实 IvyeaAgent 可用或拥有 Python 进程历史。需要真实 integrations health、实时 AI 调用记录或 sidecar reset 的部署必须保留 `Dockerfile.fastapi`、`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent compatibility dependencies 和受保护的 `IVYEA_OPS_BACKEND_URL`。事项 138 继续 In progress，health/bootstrap/manifest 仍为 `complete=false`、`not_complete=true`。
