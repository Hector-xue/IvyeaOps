# 运维手册：备份、升级、配置与部署

> 从 README 拆出来的进阶内容。安装入门见 [README](../README.md#快速开始)，排障见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

## 备份与迁移

在「本机数据仓 → 记录与健康 → 数据健康中心」查看最近备份、恢复预检和磁盘空间。文件保存在运行工作台的设备上。只在手机浏览器打开工作台时，服务端的备份包仍保存在服务器。

- 从本次更新起，服务端本地时间凌晨 3 点只做经营对账，停止自动生成和轮换日备 ZIP。已有备份保留。版本更新仍需核实回退条件，程序回退沿用当前数据。手动创建备份时，每个 SQLite 数据库分别在线生成快照，包含各用户子目录内已经提交的事务。备份前检查空间，完成前核验快照、文件完整性并做恢复预检。
- 需要保留图片等媒体时，在健康中心选择「创建含媒体的备份」。记下成功提示中的服务端路径。这些手动包单独保留，定期移至其他安全位置并核对可读性。默认路径为 `data/backups/`。
- 换机器需要原主密钥才能读取已加密的登录信息和接口配置。可在健康中心使用至少 12 个字符的独立口令下载 `ivyea-master.enc`。妥善分开保管口令、密钥文件和压缩包。口令保护的是主密钥，压缩包中的业务报表和媒体仍需限制访问。
- 管理员手动调用备份接口时，普通无口令备份按 keep 参数保留，默认最近 7 份。可通过 `POST /api/admin/backup` 或 `scripts/migrate.py export` 生成备份。提供口令时，主密钥会以密文随包保存。使用旧版备份前请检查主密钥和媒体是否随包保存。没有密钥标识的旧包无法自动验证独立密钥文件。

### 从含媒体的备份和单独下载的密钥恢复

将文件复制到目标机器，在安装了服务端依赖的环境中进入源码目录。在与运行根不相交的全新目录预检。先按[恢复核对步骤](UPGRADE.md)确认路径、保管人和摘要。口令在提示时输入。

```bash
python scripts/migrate.py import backup.zip --key-file ivyea-master.enc --into /isolated/review
```

核实无冲突后追加 `--yes` 仅生成离线核对副本，保留隔离标记。在线恢复接口只提供预检。不得覆盖活动库、启用旧登录或用副本启动定时任务。

### 查看领星来源与日表

在「我的店铺」或「经营分析」手动选择来源。选择保存在当前工作台用户下，页面再次进入会重新获取。巡视可固定其他来源。两套授权的店铺和币种可能不同。若数据未齐，在健康中心展开对应来源的店铺和日期，核对登录状态、最近成功读取时间和后台刷新原因。本机账号可请求补齐近七天，API 按经营分析的同步设置执行。

## 更新升级

请按[隔离升级与恢复](UPGRADE.md)准备独立安装目录、身份和最新停写副本。现有数据目录禁止覆盖、降级或交回旧服务。Linux 更新脚本只快进尚未安装的干净源码。Windows 已有实例的原地更新暂停，等待原生验收。

---

## 配置模型（两层）

IvyeaOps 采用两层配置：

**第一层 · 启动配置（`server/.env`）**：仅启动时读取一次。
必填：`IVYEA_OPS_SECRET`、`IVYEA_OPS_PASSWORD_HASH`、`IVYEA_OPS_ALLOWED_ORIGINS`。
由 `install.sh` / `install.ps1` 自动生成。

**第二层 · 运行时配置（`data/hub_settings.json`）**：在网页「系统配置」里编辑。
存放各类 API 密钥、集成路径、告警阈值等。留空时自动回退到对应的 `IVYEA_OPS_*` 环境变量，
再回退到内置默认值。该文件已 gitignore，不入代码库。

> 完整配置项参考 [`docs/CONFIG.md`](CONFIG.md)。

---

## AI 智能体

IvyeaOps 默认内置 IvyeaAgent：右下角常驻图标提供会话、知识库上传、搜索和本地检索。外部 CLI 是**可选增强项**，没装也不影响，AI 功能走内置的 IvyeaAgent。首启向导和「系统配置 → 运维 → 系统状态」都提供安装 / 修复入口：

| 智能体 / 组件 | 说明 |
|---|---|
| **IvyeaAgent** | 默认内置主链，提供 Agent、知识库、上传文档、本地检索和 IvyeaOps 桥接 API |
| **Hermes Agent** | 旧兼容 / 可选增强，支持 MCP / 工具调用 / Skill |
| **Ollama** | 可选本地模型运行环境；用于本地模型工作流 |
| **Claude Code** | 「外部智能体」原生移植 claudecodeui，走 stream-json 结构化输出，支持会话 resume、工具调用可视化 |
| **Codex** *(可选)* | OpenAI Codex CLI；如不使用可忽略 |

安装后 IvyeaOps 会从 `$PATH` 自动探测，多数情况下无需手动配置路径。

---

## 领星 ERP 接入

「领星 ERP」板块经领星**官方 OpenAPI**把店铺数据与广告操作接入工作台，覆盖四类需求，
并以**自建网关作唯一咽喉**做安全隔离：

- **浏览分析**：数据浏览 / 大盘 / 多店铺对比，只读拉取真实经营与广告数据。
- **优化引擎**：确定性**规则引擎**产出否词 / 出价 / 加词等建议（数据不足不动手），LLM 仅复核。
- **自动化建议**：定时分析产出优化建议（仅建议，不直接写入）。
- **受控写操作**：默认**双开关全关**；开启后写操作强制**三重复核 + 确定性护栏 + 人工确认**，
  执行前抓回滚快照、失败自动熔断、全程审计。

> 详细使用说明见 [`docs/lingxing-erp-guide.md`](lingxing-erp-guide.md)，或板块内「帮助」tab。
> 凭证（AppID / AppSecret 等）写入后端 `data/hub_settings.json`，不入代码库。

---

## 生产环境部署（Linux）

生产环境推荐 nginx 反向代理 + Let's Encrypt + systemd：

```bash
cp deploy/install.conf.example deploy/install.conf
$EDITOR deploy/install.conf   # 设置 SERVER_NAME、INSTALL_DIR 等
bash scripts/render-deploy.sh
# 按打印出的 sudo cp 指引落地 nginx / systemd 配置
```

服务以 systemd 单元 `ivyea-ops` 运行（监听 :8001，托管 `client/dist`）。
完整指南见 [`docs/INSTALL.md`](INSTALL.md)，可选集成见 [`docs/INTEGRATIONS.md`](INTEGRATIONS.md)。

---

## 项目结构

```
IvyeaOps/
├── server/                FastAPI 后端（Python）
│   ├── app/
│   │   ├── core/          配置、设置、安全、集成
│   │   ├── routers/       每个功能一个路由（lingxing / brain / market / listing / agent_hub …）
│   │   ├── services/      各功能的业务逻辑
│   │   └── agents/        智能体（providers / projects 等）
│   ├── .env.example
│   └── requirements.txt
├── client/                React + Vite 前端（TypeScript）
│   └── src/
│       ├── pages/workbench/   各工作台板块
│       ├── agents/            「外部智能体」原生移植子应用
│       ├── components/        通用组件
│       ├── layouts/           侧边栏 / 主框架
│       └── api/               类型化 API 客户端
├── data/                  运行时数据（SQLite、hub_settings.json）— gitignore
├── deploy/                nginx / systemd / cron / docker 模板
├── scripts/
│   ├── install.sh         Linux / macOS 一键安装
│   ├── install.ps1        Windows 普通包一键安装
│   ├── install-components.ps1  Windows 安装 / 修复 IvyeaAgent 与可选外部组件
│   ├── update-exe.ps1     Windows x64 免 Python 包更新检查，禁止已有安装原地更新
│   ├── windows-action-gui.ps1  Windows x64 更新 / 停止图形窗口
│   ├── start.sh           Linux / macOS 启动
│   └── render-deploy.sh   渲染生产部署配置
└── docs/
    ├── CONFIG.md          完整配置参考
    ├── INSTALL.md         生产部署指南
    ├── INTEGRATIONS.md    可选集成
    ├── OPERATIONS.md      运维手册（备份 / 升级 / 配置 / 部署）
    ├── TROUBLESHOOTING.md 常见问题排查
    └── lingxing-erp-guide.md  领星 ERP 使用文档
```
