# ADR-0088 · 全量 Node.js 迁移暂不能宣称完成

- **日期**：2026-12-19
- **状态**：待决
- **依据**：事项 138 全量 Node.js 复核

## 背景

事项 138 的原始目标是把整个 IvyeaOps 项目改造成 Node.js 版本。当前副本已经有符合 SKG AI runtime contract 的 Node edge，但它只托管 `client/dist`、提供本地 `/api/health`，并把业务 `/api/*` 代理到 `IVYEA_OPS_BACKEND_URL`。完整业务仍由 `server/app/main.py` 组装的 FastAPI 应用提供。

本轮复核得到 629 个 Python 文件；排除测试和评估代码后，生产代码仍有 69 个路由文件、723 个 REST/WebSocket 路由装饰器、76 个 FastAPI 导入模块、32 个 `sqlite3` 模块、31 个 `httpx` 模块、25 个 `subprocess` 模块和 3 个 `pty` 模块。业务还依赖 IvyeaAgent、CLI agent、SQLite/WAL、文件和媒体处理、外部 Amazon/ERP/模型/邮件/飞书服务，以及桌面和 Windows ConPTY 运行路径。

## 决策

当前交付明确标记为 **Node edge + FastAPI sidecar**，不把它称为全量 Node.js 版本。根 `Dockerfile` 可以满足 SKG 的 Node 进程、动态 `PORT` 和 readiness 契约；未配置 sidecar 的业务 API 和 WebSocket 统一返回诊断性 503，避免静态前端伪装成完整运营工作台。

本次不进行只迁移部分路由的伪全量改写，也不在 Node 进程中偷偷依赖 Python。若要满足全量 Node.js 目标，必须另立分阶段迁移工作：先冻结路由、认证/权限、SQLite schema、外部服务、文件格式和流式协议的兼容矩阵，再按基础层、领域服务、agent/PTY、媒体导出和桌面发行逐阶段实现，并在每阶段保留双栈 fixture 对比和数据迁移验证。

## 理由

把 629 个 Python 文件机械翻译成 JavaScript 会改变认证会话、权限、SQLite/WAL 事务、密钥恢复、后台任务、CLI/PTY 取消、WebSocket/SSE 时序、图片/PSD/视频/XLSX/PPTX/PDF 输出和供应商接口口径。现有前端的调用方数量和业务外部副作用也要求逐路由验证；只把 FastAPI 路由名复制到 Node 会造成接口能返回但数据、权限或写入语义错误。

当前 sidecar 方案保留了同源 REST、SSE、WebSocket、Cookie 和 Authorization 边界，能让 SKG 部署契约和现有业务实现同时可验证；它的限制已经在部署文档和事项报告中显式写出。它不能满足“业务运行路径不再依赖 Python”，因此维护者必须在接受混合部署和启动独立全量 Node 重写之间作出决策。

## 后果

- SKG Node image 的 health/static 路径不依赖 Python，可以独立构建和启动。
- 登录、报告、店铺数据、智能体、终端、文件、备份、媒体和所有业务 API 仍需要可达且持久化的 FastAPI sidecar。
- 传统 Python Docker、systemd、脚本和桌面入口保留，直到 Node 重写达到逐项兼容验收。
- PR 和交付报告不得使用“全量 Node 已完成”或“Node-only 完整业务”表述；需要明确列出 sidecar 前提和未迁移范围。
