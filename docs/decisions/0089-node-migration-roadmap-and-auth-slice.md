# ADR-0089 · 全量 Node.js 迁移路线与第一、二阶段业务切片

- **状态**：进行中
- **日期**：2026-12-19
- **关联**：[事项 138](../reports/issue-138-skg-node-migration.md)、[ADR-0088](./0088-full-node-migration-blocker.md)、[PR #187](https://github.com/Hector-xue/IvyeaOps/pull/187)

## 背景

负责人已选择继续完成整个 IvyeaOps 的 Node.js 迁移，Node edge + FastAPI
sidecar 只能作为迁移期间的兼容部署，不能作为最终业务方案。当前生产扫描包含
629 个 Python 文件；排除测试和评估代码后，仍有 69 个路由模块、723 个
REST/WebSocket 路由装饰器、76 个 FastAPI 导入模块、32 个直接使用
`sqlite3` 的模块、31 个直接使用 `httpx` 的模块、25 个启动子进程的模块和
3 个使用 `pty` 的模块。它们不能通过改 `package.json` 或复制路由名称完成等价
迁移，因为认证签名、SQLite/WAL、密钥恢复、供应商数据口径、CLI/PTY 时序和
文件导出格式都属于消费方契约。

## 决策

按依赖从基础设施到高副作用领域分阶段迁移。每阶段必须同时满足四项条件：

1. Node 实现覆盖该阶段列出的生产入口和消费方契约；
2. 使用临时 fixture 或双栈对照验证状态、错误码、权限和输出形状；
3. 明确列出仍由 FastAPI 提供的入口，sidecar 不得被隐藏或静默删除；
4. 完成构建、静态检查、单元/集成测试和最小运行探针后，才可把该阶段标记为完成。

迁移期间 Node 入口优先处理已经完成的路径，其他请求可通过同源代理进入 FastAPI。
最终阶段完成后才移除 Python sidecar、Python 依赖和旧部署入口。

## 分阶段清单

### 阶段 0：Node 运行时与同源边界（已完成）

- **范围**：SKG AI `HOST`/`PORT` 进程、`/api/health`、安全静态托管、SPA
  fallback、REST/SSE/WS 同源代理、Dockerfile、部署元数据。
- **依赖**：Node 22.5+，生产镜像必须以 Node server 为进程入口。
- **验收**：健康探针返回 200 `{status:"ok"}`；构建产物可访问；路径穿越被拒绝；
  方法、查询、Cookie、流式响应和 WebSocket upgrade 在 fixture sidecar 中保持；无
  sidecar 的未迁移业务返回明确 503。
- **兼容边界**：不声明任何数据库、店铺、agent、终端或媒体业务已经迁移。

### 阶段 1：认证与 users SQLite（当前已实现）

- **范围**：`server/app/routers/auth.py` 的五个基础入口由 Node 接管：
  `POST /api/auth/login`、`POST /api/auth/register`、`POST /api/auth/logout`、
  `GET /api/auth/me`、`GET /api/auth/verify`；对应的 Python
  `core/security.py` 会话语义、`core/users.py` users 表读取/写入、bcrypt 校验、
  pending/active/suspended 状态和 5 分钟 8 次登录限流。
- **依赖**：Node 22.5+ `node:sqlite`、`bcryptjs`、现有
  `users.sqlite3` schema、稳定 `IVYEA_OPS_SECRET`、管理员用户名和 bcrypt hash。
  Session token 采用 `itsdangerous.URLSafeTimedSerializer` 的同一 salt、签名和
  时间格式。
- **验收**：固定 Python token 向量完全一致；管理员登录/me/verify/logout 闭环；
  注册用户写入现有 SQLite、审批后可登录、停用立即失效；篡改/过期 Cookie、错误
  JSON、CSRF Origin、重复注册和限流有测试；Node 无 sidecar 可运行这些入口。
- **兼容边界**：`/api/auth/change-password`、所有 `/api/auth/admin/*`、
  `/api/setup/status` 和所有其他业务路由仍由 FastAPI 提供。Node 与 sidecar
  必须共享 `IVYEA_OPS_DATA_DIR/users.sqlite3`、`hub_settings.json`、
  `IVYEA_OPS_SECRET`、`IVYEA_OPS_USER` 和 `IVYEA_OPS_PASSWORD_HASH`；SKG
  的 ephemeral storage 不能作为持久生产配置。

### 阶段 2：设置/SQLite 边界与只读数据源切片（核心写入增量已完成，阶段仍进行中）

- **已完成范围**：`node/sqlite.mjs` 统一 users schema、WAL、10 秒 busy timeout 和
  `BEGIN IMMEDIATE` 事务；`node/config.mjs` 读取 127 个已知 settings 键和 36 个环境
  回退映射；`node/data-sources.mjs` 接管 `GET /api/settings`、
  `GET /api/connections/sources`、`GET /api/data-sources` 和
  `GET /api/data-sources/configured`。
- **依赖**：阶段 1 的身份和角色；只读切片使用现有 users Cookie 和本地 JSON/SQLite
  边界，不出网、不执行 MCP command、不启动 connections background refresh。
- **已验收**：临时 fixture 验证 settings shape/default/redaction、catalog 缓存状态和
  agent 路由、自定义源 capability/surface 过滤、WAL/事务/schema、未登录 401、非法
  surface 400，以及写入/探测请求继续转发 sidecar。
- **本轮已完成**：`node/config.mjs` 实现 Python 兼容的 AES-256-GCM、`data/.master.key` 0600 创建、明文兼容与 fail-closed 解密；`saveSettings()` 过滤 known keys、保留 retired keys，并以临时文件 + 原子 rename 写入；startup 执行一次 `models_migrated` 配置迁移；`PATCH /api/settings`、settings/data-source GET 加入 admin gate，`connections/sources` 保持 login-only。
- **仍待完成**：管理员改密/审批/权限目录、`/api/setup/status`、`db_migrations.py`、WAL 备份恢复、数据源保存/删除/probe/autoconfig/remap/test/OAuth、主动健康检查，以及 Python `patch_settings()` 的 Hermes/IvyeaAgent/SIF/Feishu 旁路副作用迁移。
- **兼容边界**：Node 只替代 settings 核心文件持久化，不冒充完整 Python patch；settings probes/actions、data-source writes/OAuth 和其它业务继续走 FastAPI 或无 sidecar 503。Node 与 FastAPI 共享写入时必须使用同一 `IVYEA_OPS_DATA_DIR/.master.key`，不能无协调地写不同数据目录；保留 `Dockerfile.fastapi`、systemd/nginx 和 Python `scripts/migrate.py` 作为回滚路径。

### 阶段 3：供应商只读适配器、店铺基础数据和报告原语

- **范围**：数据源主动健康检查和供应商只读 API：Amazon Seller/Ads 查询、
  Sorftime、SellerSprite、Helium 10、西柚、SIF、领星只读网关、
  `/api/store`、`/api/asin`、`/api/market`、`/api/selection` 的只读部分，以及报告
  历史、通用分页/缓存/台账原语。阶段二已完成的本地数据源目录 GET 不重复迁移。
- **依赖**：阶段 2 的密钥解密、用户权限和可持久缓存；先按适配器登记供应商
  能力和单位，不在报告里按供应商名称分叉。
- **验收**：每个供应商用脱敏的 recorded response 对照 Python 字段路径、单位、
  空值和错误分类；同一 fixture 的报告 JSON/历史行稳定；成本积分、美元/美分、
  周/月搜索量等口径有断言；只读测试不使用真实店铺或外部额度。
- **兼容边界**：未核对字段形状的接口继续走 FastAPI；没有真实凭据时只做 fixture
  测试，不把 503 或空数据伪装成“没有该数据源”。

### 阶段 4：领域业务与写操作护栏

- **范围**：listing、广告审计/广告操作、图片翻译任务编排、库存/订单/利润、
  `/api/amazon`、`/api/ad-audit`、`/api/listing`、`/api/lingxing`、
  `/api/monitor`、`/api/insight` 等领域服务；报告生成和调度中的读写状态。
- **依赖**：阶段 3 的适配器与报告原语；先完成幂等键、审计事件、权限、白名单、
  人工确认、预算和重试，再暴露写路由。
- **验收**：所有写入口在 dry-run fixture 中记录相同的意图、审批、审计和幂等
  结果；默认只读、人工确认和店铺白名单守卫在 Node/FastAPI 对照中一致；真实
  Amazon/ERP 写操作继续被禁止，直到维护者单独批准生产验收。
- **兼容边界**：任何无法证明副作用等价的写入口保留在 FastAPI 并明确返回/文档
  标记，不能仅凭 HTTP 200 认为迁移完成。

### 阶段 5：agent、PTY、SSE、WebSocket 和后台任务

- **范围**：`/api/agents`、`/api/ivyea-agent`、`/api/ivyea-agent-bridge`、
  `/api/terminal`、`/api/bots`、`/api/bot-hooks`、`/api/assistant`、
  `/api/automation`、`/api/brain`、任务队列、审批/插话/取消/重启恢复，
  以及 `subprocess`/`pty` 相关的 25/3 个生产模块。
- **依赖**：阶段 2 的持久状态和阶段 4 的审计/权限；需要 Node child process、
  Unix PTY、Windows ConPTY 替代方案、背压、取消、超时、并发上限和会话恢复设计。
- **验收**：fake agent/PTY fixture 覆盖启动、逐步输出、工具事件、SSE 顺序、
  WebSocket close、审批、插话、取消、超时、进程孤儿清理和重启恢复；对同一输入
  的状态机事件序列与 Python golden trace 一致；生产命令和真实 agent 不在测试中启动。
- **兼容边界**：平台不支持 PTY 或 agent 协议时，能力必须报告为不可用并保留
  FastAPI 路径；不能退化成只返回最终文本而丢失审批和取消语义。

### 阶段 6：媒体、文档和导出

- **范围**：`/api/media`、`/api/image-translate`、预览、上传、图片/PSD/Pillow、
  ffmpeg 视频档案、XLSX/PPTX/PDF/Word/CSV/HTML/SVG 导出，以及本地文件存储。
- **依赖**：阶段 2 的密钥/文件权限、阶段 4 的任务审计、阶段 5 的异步作业；
  明确 npm/native 二进制或 WASM 依赖、临时目录、大小限制和清理策略。
- **验收**：固定 PNG/PSD/视频/表格/幻灯片/PDF fixture 的元数据、页数、文本、
  图像尺寸和下载响应与 Python golden files 一致；大文件、断点、失败清理和
  路径穿越有测试；没有 ffmpeg 或原生库时返回明确 501/能力状态。
- **兼容边界**：无法保持像素/排版/编码等价的格式先由 Python 输出，Node 不能
  静默改变下载内容或把未处理文件标记为成功。

### 阶段 7：桌面、Windows 和发布入口

- **范围**：`server/ivyeaops_server.py`、PyInstaller、Windows console/ConPTY、
  `scripts/install.sh`/`start.sh`/`dev.sh`、systemd/nginx/Compose、桌面凭据、
  端口探测和浏览器打开逻辑。
- **依赖**：阶段 0–6 的 Node 业务实现与所有运行时依赖清单；需要 macOS、Linux、
  Windows CI 或可重复的交叉验证机。
- **验收**：Node CLI/installer 在三类平台可安装、启动、升级、备份、恢复和卸载；
  systemd/nginx/Compose/SKG 入口都指向同一 Node server；Windows PTY、文件锁、
  路径和凭据存储通过真实平台 smoke test；Python 入口只在迁移兼容验证后移除。
- **兼容边界**：在 Windows ConPTY、桌面密钥链和打包体积经过验收前，保留 Python
  桌面发行版和 `Dockerfile.fastapi`，不能宣称发行链已完成。

## 当前交付

### 阶段一认证与 users SQLite

`node/auth.mjs` 和 `node/server.mjs` 已实现阶段 1，覆盖五个基础认证入口、
Python `itsdangerous` 兼容会话、bcrypt、注册审批状态、CSRF、限流和认证优先于
sidecar 的边界。

### 阶段二只读业务切片

`node/sqlite.mjs`、`node/config.mjs`、`node/data-sources.mjs` 和 `node/settings.mjs`
已落地共享 SQLite 边界、settings 读取、核心 PATCH 持久化和数据源目录路径。
`node/server.test.mjs` 当前有 21 个测试，覆盖阶段一回归、WAL/事务/schema、AES-GCM
跨语言向量、密钥失败关闭、主密钥权限、原子保存失败保护、retired 槽迁移、admin
权限/Origin/错误码、settings redaction、connections cache/status/agent route、custom
source capability/surface，以及写入/探测继续走 sidecar。Node 与 Python 默认配置已逐键
核对：127 个 `_DEFAULTS` 和 36 个 `_ENV_MAP` 均一致。

阶段二整体仍进行中：本轮完成 Node 的 settings 核心写入、AES-GCM、管理员权限和一次性
迁移契约，但不执行数据源保存/删除/探测/autoconfig/remap/test/OAuth，不启动
connections background refresh，也没有替代 setup、管理员管理、备份恢复或 Python
settings patch 的外部副作用。FastAPI 仍是阶段二剩余路径和阶段三至七的生产实现；
[ADR-0090](./0090-node-phase-two-read-slice.md) 与 [ADR-0091](./0091-node-settings-core-write-and-crypto.md)
记录了这条边界。
