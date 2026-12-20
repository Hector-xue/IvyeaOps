# ADR-0104 · Node Phase 15 采用受控 IvyeaAgent compatibility core，而不是伪装完整 agent

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / PR #187 / Phase 15

## 背景

FastAPI bridge 已经把 IvyeaAgent 的 bootstrap、manifest、skills、文件抽取、service
control、订阅登录和 Feishu/Amazon 配置暴露为 `/v1/*` upstream contract，但这些能力的
真实实现仍依赖本机 IvyeaAgent、CLI、子进程、外部网络或生产凭据。Node edge 需要在
SKG 环境中启动并提供稳定的兼容路由，同时不能因为一个 facade 让用户误以为完整 agent
已经迁移。

文件接口还必须与旧的 path-oriented `/api/agent-files` 分开：前者需要 opaque id、owner /
session scope、受控读取和可清理的本地存储，不能接受前端传入任意路径。技能也不能把
IvyeaAgent 的技能库、Ops Skill Center 和远程安装源混成一个可执行系统。

## 决策

Phase 15 新增独立 `node/ivyea-compat.mjs` 与 `ivyea_compat.sqlite3`，只实现以下
Node-native compatibility slice：

- `GET /v1/system/bootstrap`、`GET /v1/manifest` 和固定本地 fixture skills；技能带版本、
  能力、来源、trust boundary，`executable=false`、`installable=false`，选择按 owner /
  session 持久化，enable/disable 仅管理员可做。
- `/v1/files/*` 使用 generated UUID opaque id 和 owner hash 目录；上传限制 10 MiB 文件、
  16 MiB request、扩展名/MIME、敏感文件名、速率和幂等 key，原子 `0600` 落盘，每次读写
  检查 containment 与 symlink。纯文本由 Node 解析，PDF/Office/ODF/RTF/图片等需要
  sidecar 或仅允许受控 download。
- `/v1/system/service/status|health|config|logs` 只报告 Node 本地状态；start/stop/restart/
  autostart 返回 `501 sidecar_required`、`executed=false`、`plan_only=true`、`fail_closed=true`。
- `/v1/auth/*`、`/v1/config/feishu*`、`/v1/config/amazon*` 复用 RuntimeService 的现有
  session、管理员权限和 Origin/CSRF gate；Node 只返回脱敏状态或 delegation，不保存 OAuth
  token，不回显配置 secret，不重复实现 AuthService 或配置加密。

bootstrap/manifest 固定 `api_version=v1`、`compatibility_version=15.0.0`、
`schema_version=1`、`complete=false` / `not_complete=true`，同时列出 fixture-only
provider、FastAPI sidecar delegation、无 child process/systemctl/network，以及
SellerSprite/Listing/ERP 的既有 fail-closed safety metadata。

## 理由

选择独立 compatibility store 是为了避免把临时附件、skill selection 和既有 knowledge /
Skill Center schema 互相污染，也让跨进程 WAL、future-schema rejection 和 cleanup 能够
单独验收。opaque id 比路径参数更容易维持 owner/session 访问边界；owner hash 子目录、
原子写入和逐级 `lstat` 检查可以把 traversal 与 symlink 风险挡在文件系统边界外。

选择 fixture-only skills 和 plan-only service facade，是为了让 Node-only 部署的返回值与
真实能力一致，而不是执行未知 SKILL.md、安装远程内容、启动 Hermes/IvyeaAgent 或调用
systemctl。选择 delegation 而不是复制 OAuth、Feishu/Amazon 凭据流，则保留 FastAPI
sidecar 的审计、加密和生产权限边界，避免两套认证和配置状态漂移。

## 后果

Node edge 可以独立提供 bootstrap、manifest、技能发现/选择、纯文本附件和明确的服务/配置
状态；本地文件上传有持久化、清理和 owner/session 隔离能力，测试可在无网络环境完成。
代价是完整 agent auth、远程技能、非文本解析、真实 service control、Feishu/Amazon
配置动作以及完整 IvyeaAgent governance 仍必须运行 FastAPI sidecar。这个阶段不是完整
IvyeaAgent，也不是全量 Node.js 迁移完成；后续阶段必须继续扩展能力清单而不能删除
`Dockerfile.fastapi`、Python requirements 或 IvyeaAgent 依赖。
