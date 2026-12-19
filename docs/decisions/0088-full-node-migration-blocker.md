# ADR-0088 · 全量 Node.js 迁移不能在 edge 阶段宣称完成

- **日期**：2026-12-19
- **状态**：进行中；路线已由 ADR-0089 固化
- **依据**：事项 138 全量 Node.js 复核

## 背景

事项 138 的原始目标是把整个 IvyeaOps 项目改造成 Node.js 版本。当前副本已经有符合 SKG AI runtime contract 的 Node runtime，并已由 `node/auth.mjs` 接管五个基础认证入口；其余业务 `/api/*` 仍可代理到 `IVYEA_OPS_BACKEND_URL`，完整业务的其余部分仍由 `server/app/main.py` 组装的 FastAPI 应用提供。

本轮复核得到 629 个 Python 文件；排除测试和评估代码后，生产代码仍有 69 个路由文件、723 个 REST/WebSocket 路由装饰器、76 个 FastAPI 导入模块、32 个 `sqlite3` 模块、31 个 `httpx` 模块、25 个 `subprocess` 模块和 3 个 `pty` 模块。业务还依赖 IvyeaAgent、CLI agent、SQLite/WAL、文件和媒体处理、外部 Amazon/ERP/模型/邮件/飞书服务，以及桌面和 Windows ConPTY 运行路径。

## 决策

负责人已选择继续全量 Node.js 迁移。Node edge + FastAPI sidecar 是迁移期间的兼容部署，不是最终业务方案。ADR-0089 固化了从运行时边界、认证/SQLite、设置权限、数据源、领域写操作、agent/PTY/流式任务、媒体导出到桌面发行的分阶段清单、验收标准和兼容边界。

第一阶段已经落地：Node 优先处理基础认证五个入口，并保持现有 itsdangerous Cookie、bcrypt、users SQLite schema、状态和 CSRF/限流契约。其余入口继续明确代理到 FastAPI 或在无 sidecar 时返回 503，直到对应阶段完成双栈 fixture 对照和运行验收。

## 理由

把 629 个 Python 文件机械翻译成 JavaScript 会改变认证会话、权限、SQLite/WAL 事务、密钥恢复、后台任务、CLI/PTY 取消、WebSocket/SSE 时序、图片/PSD/视频/XLSX/PPTX/PDF 输出和供应商接口口径。现有前端的调用方数量和业务外部副作用也要求逐路由验证；只把 FastAPI 路由名复制到 Node 会造成接口能返回但数据、权限或写入语义错误。

当前 sidecar 方案保留了同源 REST、SSE、WebSocket、Cookie 和 Authorization 边界，能让 SKG 部署契约和现有业务实现同时可验证；它的限制已经在部署文档、事项报告和 ADR-0089 中显式写出。它仍不能满足“业务运行路径不再依赖 Python”，所以后续阶段必须继续推进，不能把阶段一或混合部署当作全量完成。

## 后果

- SKG Node image 的 health/static 路径不依赖 Python，可以独立构建和启动。
- 基础登录、注册、退出、会话查询和会话校验已经由 Node 本地提供；管理员用户管理、密码修改、setup、报告、店铺数据、智能体、终端、文件、备份、媒体和其他业务 API 仍需要可达且持久化的 FastAPI sidecar。
- 传统 Python Docker、systemd、脚本和桌面入口保留，直到 Node 重写达到逐项兼容验收。
- PR 和交付报告不得使用“全量 Node 已完成”或“Node-only 完整业务”表述；需要明确列出已迁移入口、sidecar 前提和未迁移范围。
