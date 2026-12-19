# 事项 138 · IvyeaOps SKG AI Node 迁移交付报告

- **工作区**：`/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`
- **源目录**：`/Users/lijiashuo/projects/IvyeaOps`
- **源分支 / HEAD**：`main` / `dfe7db0cb946934bc67c99d6dd198d1cde3da888`
- **副本分支**：`kiki905436-gif/mullet`
- **报告日期**：2026-12-19
- **安全边界**：本次构建、测试和探针没有登录 Amazon、调用真实店铺写 API、写生产数据或调用外部模型/ERP 服务。

## 交付结论

副本现在可以按 SKG AI 的 `node-server-dockerfile-v1` 契约构建和启动。根目录 `Dockerfile` 运行 `node node/server.mjs`；服务监听 `HOST=0.0.0.0` 和平台注入的 `PORT`，`GET /api/health` 独立返回 `{ "status": "ok" }`，并托管现有 Vite SPA。

**全量 Node.js 迁移尚未完成。** 当前 Node 运行时只负责 SKG edge、健康探针、静态资源和业务 API 的同源代理；完整 IvyeaOps 业务仍由现有 FastAPI 应用提供。Node server 对 `/api/*`（健康接口除外）支持可选的 `IVYEA_OPS_BACKEND_URL` sidecar 代理，保留 REST 方法、查询串、请求体、Cookie、授权头、SSE 响应流和 WebSocket upgrade；未配置 sidecar 时返回带诊断信息的 503。这个边界已经通过契约测试固定，不能把仅 Node edge 可启动解释为业务已完成 Node 化。

## 全量 Node.js 复核：仍依赖 Python 的生产路径

本轮复核的结论是：SKG AI 的 Node edge 可以独立启动，但 SKG 上的业务运行路径仍依赖 Python/FastAPI。没有 `IVYEA_OPS_BACKEND_URL` 时，登录、报告、数据源、智能体、终端和文件 API 都返回 503；配置它们后，请求实际进入 FastAPI sidecar。当前不能确认“业务运行路径不再依赖 Python”，全量迁移被以下范围和兼容性要求阻塞。

### 入口、启动和部署文件

| 生产路径 | 仍依赖的 Python/FastAPI 能力 | 当前状态 |
|---|---|---|
| `server/app/main.py` + `server/app/routers/**` + `server/app/agents/**` | FastAPI/Starlette 应用、生命周期初始化、认证/权限、REST、SSE、WebSocket；脚本化扫描得到 69 个生产路由文件、723 个生产路由装饰器 | 未迁移；Node 只代理 `/api/*` |
| `server/ivyeaops_server.py` | Python PyInstaller launcher、`uvicorn.run`、内置 IvyeaAgent 的 `agent-serve` / `ivyea` 分支、Windows/macOS 桌面启动逻辑 | 未迁移；桌面发行路径仍是 Python |
| `scripts/start.sh`、`scripts/dev.sh`、`scripts/start-hidden.ps1`、`启动 IvyeaOps*.bat` | `server/.venv`、`python -m app.main`、`python -m uvicorn app.main:app` | 未迁移；本地/Windows 启动仍要求 Python |
| `deploy/systemd/ivyea-ops.service.template` | `ExecStart=${PYTHON_BIN} -m uvicorn app.main:app`、`PYTHONPATH` | 未迁移；systemd 仍启动 Python |
| `Dockerfile.fastapi` + `deploy/docker/entrypoint.sh` + `docker-compose.yml` | `python:3.12`、pip、FastAPI、nginx；entrypoint 生成 bcrypt/secret 后启动 uvicorn | 保留为完整单容器部署，仍是 Python |
| `scripts/install.sh`、`scripts/install.ps1`、`scripts/install-components.ps1`、`setup.sh`、`setup.ps1` | Python 3.9+、venv、pip、IvyeaAgent 安装，以及 `server/.venv` 配置 | 未迁移；安装器仍会安装 Python 运行时 |
| `deploy/cron.d/ivyea-ops-cpu-alert.template` → `scripts/cpu_alert.py` | cron 直接执行 Python 监控脚本 | 未迁移；运维告警仍是 Python |
| `scripts/migrate.py`、`scripts/ci_migrate_export.py`、`scripts/ci_migrate_verify.py` | Python `sqlite3`、AES/主密钥、WAL 安全备份与恢复 | 未迁移；数据迁移工具仍是 Python，不能由 Node edge 替代 |
| 根 `Dockerfile` + `node/server.mjs` | Node 22 内置 HTTP/TLS/网络/文件模块 | 已迁移为 edge；不包含业务实现，业务 API 仍依赖上述 FastAPI 路径 |

### 仍由 FastAPI 提供的业务路径

`server/app/main.py` 注册的业务前缀全部仍由 Python 提供：`/api/auth`、`/api/amazon`、`/api/ad-audit`、`/api/monitor`、`/api/skill`、`/api/skill-market`、`/api/mcp`、`/api/mcp-admin`、`/api/notify`、`/api/brain`、`/api/listing`、`/api/image-translate`、`/api/terminal`、`/api/agents`（含 `/auth`、`/user`、`/projects`、`/providers`、`/git`、`/taskmaster`、`/settings`、`/commands`、`/mcp-utils`、`/plugins` 和文件操作）、`/api/ivyea-agent`、`/api/ivyea-agent-bridge`、`/api/deep-analysis`、`/api/selection`、`/api/skill-tools`、`/api/lingxing`、`/api/cockpit`、`/api/store`、`/api/asin`、`/api/inbox`、`/api/preview`、`/api/media`、`/api/mail`、`/api/automation`、`/api/bots`、`/api/bot-hooks`、`/api/bi`、`/api/market`、`/api/playbook`、`/api/insight`、`/api/home`、`/api/assistant`，以及挂在裸 `/api` 下的 health 以外的 schedules、settings、global-agent、data-sources、projects、git、setup、autofix、connections、help 路由。

这些路由不是空壳接口：它们分别调用 SQLite、文件/上传、后台任务、PTY、CLI agent、IvyeaAgent、Amazon/ERP/数据源/邮件/飞书/MCP 外部服务，并在报告、媒体、XLSX/PPTX/PSD/PDF、审计和备份路径中使用 Python 库。Node edge 的 HTTP/SSE/WS 转发保留了浏览器契约，但没有迁移这些业务语义。

### Python、系统和非 Node 依赖清单

- `server/requirements.txt`：`fastapi`、`uvicorn[standard]`、`httpx`、`python-dotenv`、`itsdangerous`、`bcrypt`、`pydantic`、`psutil`、`feedparser`、`markdown`、`openpyxl`、`python-pptx`、`imageio-ffmpeg`、`pypdf`、`psd-tools`、`Pillow`、`python-multipart`、`pyte`、`cryptography`，以及条件依赖 `pywinpty`、`eval_type_backport`、`tomli`。
- 容器/部署：`python:3.12-slim`、pip、nginx、curl、procps、git；完整服务还需要 ffmpeg、PTY/ConPTY、本机浏览器或 CLI agent，以及 GitHub/GitLab、Feishu/Lark、邮件和各家模型/ERP 凭据。
- 生产代码扫描结果：629 个 Python 文件；76 个生产模块导入 FastAPI，32 个生产模块直接导入 `sqlite3`，31 个生产模块直接导入 `httpx`，25 个生产模块使用 `subprocess`，3 个生产模块使用 `pty`。这些计数排除了 `server/app/tests` 和 `server/app/evals`，用于判断实际运行时边界。

### 不可安全等价迁移的内容、影响和所需决策

1. **认证、权限和数据模型**：登录会话、CSRF、管理员/模块授权、SQLite schema/migrations、WAL 备份、主密钥和 bcrypt 口令共同组成现有契约。只把路由改写成 Node 会产生双写、会话不兼容或数据丢失风险；需要先批准 schema/会话兼容方案和迁移窗口。
2. **数据源和报告业务**：Amazon、领星、Sorftime、SellerSprite、Helium 10、SIF、邮件、飞书/MCP 以及报告/选品/广告/Listing 解析分布在大量 Python service 中。它们有真实返回形状、计费、限流、单位和写入副作用；需要逐服务的 Node 适配器、固定 fixture、结果对比和外部凭据测试，不能凭接口名称机械重写。
3. **智能体、PTY、流式任务和后台调度**：CLI agent 驱动、shell/ConPTY、WebSocket 会话、SSE、审批/插话、额度恢复、定时任务和重启恢复依赖 Python `asyncio`、`subprocess`、`pty` 与 IvyeaAgent。Node 的 child process/PTY/stream 实现需要独立的并发、取消、权限和会话兼容设计，不能由当前静态 edge 代替。
4. **媒体、文档和导出**：Pillow、psd-tools、imageio-ffmpeg、openpyxl、python-pptx、pypdf、multipart 上传和报告文件都需要行为等价的 Node 库或系统工具；替换会改变图片、PSD、视频、XLSX/PPTX/PDF 和中文文件的输出，必须逐格式验收。
5. **桌面/Windows 发行路径**：PyInstaller、Windows GUI/ConPTY、桌面快捷方式、内置 `ivyea` CLI 和安装器需要另定 Node 打包方案；SKG 的 Node server 契约不能自动替代这些本地产品能力。

因此本次不进行“只迁一部分路由”的伪全量改写，也不把 FastAPI 作为隐藏运行时塞回 Node 镜像。需要维护者在两条路线中作出产品决策：

- **接受混合部署**：把当前 Node edge + 私有持久化 FastAPI sidecar 作为 SKG 方案，并明确 SKG Node image 不是全量 Node 版本；这是当前可验证、可回滚且保留业务契约的方案。
- **坚持全量 Node.js**：立项为独立迁移项目，先冻结路由/数据库/外部服务兼容矩阵，再按认证与数据层、基础服务、领域服务、agent/PTY、媒体导出和桌面发行分阶段重写；每阶段需要双栈 fixture 对比、SQLite/schema 迁移、权限/流式/WS 验收和完整回归。在该项目完成前，不能宣称 SKG 业务运行路径已经脱离 Python。

## 源项目审计证据

- 源目录是 Git 主工作树，分支 `main`，工作树状态为 `## main...origin/main`，无未提交改动。
- 副本初始 HEAD 与源相同；初始比对的 1791 个 tracked 文件 `missing=0`、`different=0`。
- 源项目的 `data/` 是 gitignored 的运行时数据目录，本次没有复制其中的数据库、密钥、缓存或上传文件；副本保持可审计的代码副本，避免把本机业务数据带入交付。
- 迁移前盘点：`server/` 有 629 个 Python 文件，`client/src/` 有 772 个文件；本轮脚本化复核排除测试/评估代码后得到 69 个生产路由文件、723 个 REST/WebSocket 路由装饰器、32 个生产 Python 文件直接引用 `sqlite3`（全 `server/` 含测试/评估为 42 个）。
- 迁移后再次核对源目录，源目录仍为干净的 `main`，HEAD 仍为 `dfe7db0cb946934bc67c99d6dd198d1cde3da888`。

## 运行时入口和边界

| 入口 | 用途 | 迁移后的处理 |
|---|---|---|
| `node/server.mjs` | SKG Node edge | 新增；静态 SPA、健康探针、REST/SSE/WS sidecar 代理 |
| `server/app/main.py` | 完整 FastAPI 应用 | 保留；注册全部 `/api/*` 路由、初始化 SQLite/后台任务并托管 `client/dist` |
| `server/ivyeaops_server.py` | PyInstaller / 桌面 launcher | 保留；支持 `agent-serve`、桌面运行和端口探测 |
| `scripts/start.sh` | Linux/macOS 完整服务 | 保留；要求 `server/.venv/bin/python` 并启动 FastAPI |
| `scripts/dev.sh` | 本地前后端开发 | 保留；FastAPI reload + Vite dev server |
| `scripts/build.sh` | 原有前端构建 | 保留；构建 `client/dist` |
| `deploy/systemd/ivyea-ops.service.template` | systemd 完整服务 | 保留；仍启动 uvicorn |
| `deploy/docker/entrypoint.sh` | 原 Docker 完整服务 | 保留；仍启动 uvicorn + nginx |
| `Dockerfile` | SKG 部署 | 改为 Node 22 runtime，构建前端并启动 `node node/server.mjs` |
| `Dockerfile.fastapi` | 原单容器完整部署 | 新增，为迁移前 `Dockerfile` 的逐字副本 |
| `docker-compose.yml` | 原 Compose 完整部署 | 显式使用 `Dockerfile.fastapi`，保留 `/app/data` volume |

前端继续只从 `client/` 的 React/Vite 工程构建，生产产物是 `client/dist`。原 FastAPI 入口按现有架构把真实文件和 SPA fallback 提供给浏览器；SKG Node 入口提供同一份产物，并把浏览器的 `/api/*` 请求转给 sidecar。

## Python、系统和非 Node 依赖

完整业务的 `server/requirements.txt` 仍包含 FastAPI 0.128.8、uvicorn 0.39.0、httpx、python-dotenv、itsdangerous、bcrypt、pydantic、psutil、feedparser、markdown、openpyxl、python-pptx、imageio-ffmpeg、pypdf、psd-tools、Pillow、python-multipart、pyte、cryptography，以及 Windows-only 的 pywinpty；Python 3.9 兼容路径还使用 eval_type_backport 和 tomli。

完整运行还依赖 IvyeaAgent、SQLite、文件系统、PTY / shell、浏览器或 CLI agent、ffmpeg（视频处理）和传统部署中的 nginx、curl、git。Node edge 没有复制这些依赖；它只使用 Node 20.19+ 内置的 HTTP、TLS、文件和网络模块，没有新增 npm runtime 依赖。

## 数据库、文件存储和外部服务

- 默认 `IVYEA_OPS_DATA_DIR` 是仓库根目录下的 `data/`，可由环境变量覆盖。SQLite 数据包括设置、领星、知识库、报告、任务、审计、token archive、终端会话和 agent 会话等。
- 文件存储包括技能目录、知识库上传、报告和导出物、媒体/图片、视频处理产物、会话附件、日志、备份、CLI agent 会话和运行缓存。
- 完整业务会连接 Amazon Ads / Seller Central、领星 OpenAPI、Sorftime、SellerSprite、Helium 10、SIF、IvyeaAgent，以及 OpenAI、Anthropic/Claude、DeepSeek、Groq、Kimi、SiliconFlow、Together、Z.ai、DashScope、BigModel、OpenRouter 等模型或中转服务。
- 代码还包含 GitHub/GitLab、Feishu/Lark、Apify/Google、邮件服务和本机浏览器/CLI agent 的集成。
- SKG Node 的存储模式按 `skg.deploy.json` 声明为 `ephemeral`；Node edge 自己不写状态。要运行完整业务，FastAPI sidecar 必须有持久化 `IVYEA_OPS_DATA_DIR`、原 Python 依赖、IvyeaAgent、CLI 工具和凭据，并应放在私有网络中。

## 变更文件

- `package.json`：新增根 Node 项目脚本、Node engine 和 `pnpm@10.12.3` package manager 声明。
- `pnpm-lock.yaml`：新增根项目锁文件；根项目没有额外 runtime npm 依赖。前端继续由现有公共 registry 的 `client/package-lock.json` 锁定。
- `node/server.mjs`：新增 Node edge；本地 health、静态文件安全路径检查、SPA fallback、API 503、HTTP proxy 和 WebSocket tunnel。
- `node/server.test.mjs`：新增 7 个无外部服务契约测试，覆盖 URL 校验、健康接口、静态 fallback、HTTP/WS 无 sidecar 503、HTTP 代理请求和 WebSocket upgrade 代理。
- `Dockerfile`：改为 SKG Node 22 multi-stage build，使用动态 `PORT` 和本地 healthcheck。
- `Dockerfile.fastapi`：保存迁移前 Python Dockerfile 的逐字副本。
- `docker-compose.yml`：原 Compose 明确指定 `Dockerfile.fastapi`。
- `skg.deploy.json`：声明 SKG profile、`0.0.0.0`、动态 `PORT`、`/api/health`、ephemeral 和单副本。
- `COOLIFY.md`、`docs/deploy/skg-ai.md`：运行命令、sidecar 配置、数据持久化和能力边界。
- `docs/decisions/0087-skg-node-edge-and-python-sidecar.md`、`docs/decisions/0088-full-node-migration-blocker.md`、`docs/decisions/README.md`：记录 Node edge + FastAPI sidecar 的现状，以及全量 Node.js 迁移的阻塞范围和待决路线。
- `README.md`、`CHANGELOG.md`：补充 SKG 运行方式和用户可见变化。

## 运行方式

### SKG Node edge

```bash
npm run build
HOST=0.0.0.0 PORT=3000 npm start
curl -fsS http://127.0.0.1:3000/api/health
```

需要完整业务 API 时：

```bash
IVYEA_OPS_BACKEND_URL=http://ivyea-ops-api:8001 \
HOST=0.0.0.0 PORT=3000 npm start
```

### 原 FastAPI 完整服务

```bash
bash scripts/install.sh
bash scripts/build.sh
bash scripts/start.sh
```

或使用 Compose；Compose 已切换到 `Dockerfile.fastapi`，继续挂载 `ivyea-ops-data:/app/data`。

## 实际验证

| 命令 | 结果 |
|---|---|
| `npm test` | 通过，Node 契约测试 7/7（新增无 sidecar WebSocket 503 边界测试） |
| `npm run lint` | 通过，`node --check` 覆盖 Node server 和测试 |
| `git diff --check` | 通过 |
| `python3` 脚本化扫描 `server/` 生产代码 | 通过：629 个 Python 文件；排除 tests/evals 后 69 个路由文件、723 个路由装饰器、76 个 FastAPI 导入模块、32 个 `sqlite3` 模块、31 个 `httpx` 模块、25 个 `subprocess` 模块、3 个 `pty` 模块 |
| `npm run typecheck` | 通过，现有 React/TypeScript 类型检查 |
| `npm run build` | 通过，`tsc -b`、Vite production build、旧 asset prune 均完成 |
| `npm --prefix client run test:stats` | 通过 |
| `npm --prefix client run test:console-derive` | 通过 |
| Python `python3 -m compileall -q server` | 通过，后端源码语法编译完成 |
| 真实进程探针 | 通过：`GET /api/health -> 200 {"status":"ok"}`；`GET /login -> 200`，读取真实 `client/dist` |
| `npm --prefix client run test:session-url` | 未完成：默认 `google-chrome` 不在 PATH；改用 macOS Google Chrome 后，测试进程遇到 `CDP socket closed`。这是本机浏览器/CDP 环境问题，未修改测试或产品代码来掩盖它 |
| `cd server && python3 -m pytest` | 未执行：当前 worktree 没有 `server/.venv`，系统 Python 没有 pytest；`python3 -m compileall` 已作为无依赖静态替代检查 |
| `docker build --file Dockerfile --tag ivyea-ops-skg-node:issue-138 .` | 未执行到构建阶段：Docker CLI 可用，但 daemon `/Users/lijiashuo/.docker/run/docker.sock` 返回 500。需在 Docker daemon 可用的机器上重跑 |

前端构建输出包含仓库原有的 Browserslist 数据过期提示、动态导入与静态导入共存提示及大 chunk 提示；构建仍成功。`npm ci` 审计显示 27 个依赖漏洞（6 low、11 moderate、9 high、1 critical），这是现有 `client/package-lock.json` 的依赖审计结果，未在本次迁移中升级以避免改变前端行为。

## 遗留风险与处理方案

1. **全量 Node.js 目标仍未完成。** 629 个 Python 文件、723 个生产 REST/WebSocket 路由装饰器、SQLite、PTY、媒体处理、IvyeaAgent、CLI agent 和外部 API 没有被假装重写。当前 SKG 方案必须部署持久化 FastAPI sidecar 并设置 `IVYEA_OPS_BACKEND_URL`；没有 sidecar 的业务请求会明确 503。全量重写范围和决策见 [ADR-0088](../decisions/0088-full-node-migration-blocker.md)。
2. **SKG ephemeral 不适合保存运营状态。** Node edge 只托管前端；数据库、密钥、上传和报告必须留在 sidecar 的持久卷，备份和恢复继续走 FastAPI 原能力。
3. **Docker image 尚未在本机 daemon 中真正构建。** Docker daemon 返回 500；CI 或 SKG 首次部署应验证 Node 22 基础镜像、Corepack、`pnpm install`、前端 npm ci 和 multi-stage copy。
4. **浏览器 E2E 尚未完成。** 系统 Chrome 启动后 CDP socket 关闭；需要在带稳定 Chrome/Chromium 和 harness 端口的环境重跑，不能把结果当成 Node server 失败。
5. **前端依赖审计仍有 27 项报告。** 迁移没有改变依赖版本；后续应单独安排依赖升级和完整前端回归。
6. **sidecar 网络和安全必须由部署方配置。** `IVYEA_OPS_BACKEND_URL` 不带凭据，代理会转发 Cookie/Authorization；应使用私有网络、HTTPS（如跨主机）和 FastAPI 原有 CSRF/权限配置，不能把 sidecar 直接暴露到公网。
