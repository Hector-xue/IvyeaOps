# 事项 138 · IvyeaOps SKG AI Node 迁移交付报告

- **工作区**：`/Users/lijiashuo/orca/workspaces/IvyeaOps/mullet`
- **源目录**：`/Users/lijiashuo/projects/IvyeaOps`
- **源分支 / HEAD**：`main` / `dfe7db0cb946934bc67c99d6dd198d1cde3da888`
- **副本分支**：`kiki905436-gif/mullet`
- **报告日期**：2026-12-19
- **安全边界**：本次构建、测试和探针没有登录 Amazon、调用真实店铺写 API、写生产数据或调用外部模型/ERP 服务。

## 交付结论

副本现在可以按 SKG AI 的 `node-server-dockerfile-v1` 契约构建和启动。根目录 `Dockerfile` 运行 `node node/server.mjs`；服务监听 `HOST=0.0.0.0` 和平台注入的 `PORT`，`GET /api/health` 独立返回 `{ "status": "ok" }`，并托管现有 Vite SPA。

完整 IvyeaOps 业务仍由现有 FastAPI 应用提供。Node server 对 `/api/*`（健康接口除外）支持可选的 `IVYEA_OPS_BACKEND_URL` sidecar 代理，保留 REST 方法、查询串、请求体、Cookie、授权头、SSE 响应流和 WebSocket upgrade；未配置 sidecar 时返回带诊断信息的 503，不把静态外壳误报为完整运营系统。

## 源项目审计证据

- 源目录是 Git 主工作树，分支 `main`，工作树状态为 `## main...origin/main`，无未提交改动。
- 副本初始 HEAD 与源相同；初始比对的 1791 个 tracked 文件 `missing=0`、`different=0`。
- 源项目的 `data/` 是 gitignored 的运行时数据目录，本次没有复制其中的数据库、密钥、缓存或上传文件；副本保持可审计的代码副本，避免把本机业务数据带入交付。
- 迁移前盘点：`server/` 有 629 个 Python 文件，`client/src/` 有 772 个文件，解析到 70 个路由文件和 721 个 REST/WebSocket 路由装饰器；40 个 Python 文件直接引用 `sqlite3`。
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
- `node/server.test.mjs`：新增 6 个无外部服务契约测试，覆盖 URL 校验、健康接口、静态 fallback、无 sidecar 503、HTTP 代理请求和 WebSocket upgrade 代理。
- `Dockerfile`：改为 SKG Node 22 multi-stage build，使用动态 `PORT` 和本地 healthcheck。
- `Dockerfile.fastapi`：保存迁移前 Python Dockerfile 的逐字副本。
- `docker-compose.yml`：原 Compose 明确指定 `Dockerfile.fastapi`。
- `skg.deploy.json`：声明 SKG profile、`0.0.0.0`、动态 `PORT`、`/api/health`、ephemeral 和单副本。
- `COOLIFY.md`、`docs/deploy/skg-ai.md`：运行命令、sidecar 配置、数据持久化和能力边界。
- `docs/decisions/0087-skg-node-edge-and-python-sidecar.md`、`docs/decisions/README.md`：记录为什么采用 Node edge + FastAPI sidecar。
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
| `npm test` | 通过，Node 契约测试 6/6 |
| `npm run lint` | 通过，`node --check` 覆盖 Node server 和测试 |
| `git diff --check` | 通过 |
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

1. **完整业务不是 Node-only。** 629 个 Python 文件、SQLite、PTY、媒体处理、IvyeaAgent、CLI agent 和外部 API 没有被假装重写。SKG 上要使用它们，部署持久化 FastAPI sidecar 并设置 `IVYEA_OPS_BACKEND_URL`；没有 sidecar 的请求会明确 503。
2. **SKG ephemeral 不适合保存运营状态。** Node edge 只托管前端；数据库、密钥、上传和报告必须留在 sidecar 的持久卷，备份和恢复继续走 FastAPI 原能力。
3. **Docker image 尚未在本机 daemon 中真正构建。** Docker daemon 返回 500；CI 或 SKG 首次部署应验证 Node 22 基础镜像、Corepack、`pnpm install`、前端 npm ci 和 multi-stage copy。
4. **浏览器 E2E 尚未完成。** 系统 Chrome 启动后 CDP socket 关闭；需要在带稳定 Chrome/Chromium 和 harness 端口的环境重跑，不能把结果当成 Node server 失败。
5. **前端依赖审计仍有 27 项报告。** 迁移没有改变依赖版本；后续应单独安排依赖升级和完整前端回归。
6. **sidecar 网络和安全必须由部署方配置。** `IVYEA_OPS_BACKEND_URL` 不带凭据，代理会转发 Cookie/Authorization；应使用私有网络、HTTPS（如跨主机）和 FastAPI 原有 CSRF/权限配置，不能把 sidecar 直接暴露到公网。
