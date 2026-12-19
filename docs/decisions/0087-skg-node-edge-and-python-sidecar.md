# ADR-0087 · SKG 部署采用 Node 边缘服务，完整业务保留 FastAPI sidecar

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / SKG AI Node 迁移

## 背景

IvyeaOps 的完整业务后端由 FastAPI 提供，包含 70 组路由、SQLite 数据、文件存储、后台调度、PTY/WebSocket、IvyeaAgent 和大量 Python 依赖。SKG AI 的可部署契约要求生产进程是监听 `0.0.0.0` 和注入 `PORT` 的 Node server；Node-only 容器没有这些 Python 运行时能力。

## 决策

根目录 `Dockerfile` 和 `node/server.mjs` 提供 SKG AI 所需的 Node 部署边界：本地健康检查、Vite 静态资源托管，以及可选的同源 FastAPI sidecar 代理。完整 FastAPI 应用和传统 Docker 运行方式保留在 `Dockerfile.fastapi` 与原有 `scripts/start.sh` 路径中。

## 理由

完整重写 629 个 Python 文件和 721 个 REST/WebSocket 路由会改变业务契约、数据迁移、权限和外部服务行为，无法在本次迁移中安全等价完成。Node 边缘服务复用现有前端 API 边界，保留 REST、SSE、WebSocket、Cookie 和授权头，sidecar 配置后即可继续使用现有业务实现；未配置 sidecar 时明确返回 503，避免把只有静态页面的部署误报成完整运营工作台。

根 Dockerfile 必须是 Node 入口才能被 SKG 的 Dockerfile 部署配置直接识别，因此原 Python Dockerfile 复制为 `Dockerfile.fastapi`，Compose 显式指向它，传统部署的持久化数据和启动脚本继续有效。

## 后果

SKG Node 部署的状态是 ephemeral，健康检查不依赖数据库或外部 API。要在 SKG 上使用登录、报告、终端、AI、店铺数据和写操作，必须另行提供安全可达且带持久化数据目录、Python 依赖、IvyeaAgent、CLI 工具和凭据的 FastAPI sidecar；副本扩展时还要按引擎和数据一致性配置单副本或共享后端。没有 sidecar 的部署只提供前端外壳和健康探针，业务 API 会返回诊断性 503。
