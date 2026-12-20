# ADR-0108 · Node Phase 19 media/exports/file security 与 desktop plan-only 边界

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 / PR #187 Phase 19

## 背景

FastAPI 的 media、文件预览、PSD、Office、报告导出和 setup/Windows 路径拥有不同的资源限制、权限检查和 Python/ffmpeg/Chrome 依赖。前端消费方既需要文件上传、状态、下载和报告导出，也需要知道某项处理仍由 sidecar 负责。把这些路径按名称直接搬到 Node，容易把任意本地路径、符号链接、压缩炸弹、敏感字段或未完成的桌面执行能力暴露出来，也会把不等价的空结果误报为成功。

Phase 15 已经有独立的 compatibility file store，Phase 17 有 durable jobs，Phase 18 有 terminal/streaming store；媒体和导出需要自己的生命周期、配额、文件权限和 artifact 归属，不能混用这些数据库或把真实桌面/命令执行带进 Node runtime。

## 决策

Phase 19 在 Node 中增加独立的 `media_exports.sqlite3` 和 `media-export-files/` 存储边界。文件只以 UUID opaque id 暴露，按 owner/tenant/session 隔离，真实路径经过 root/realpath/symlink confinement；上传使用大小、类型/MIME、文本行列、ZIP central-directory、速率、owner/总容量和临时文件权限限制。文件使用原子落盘、`0600` 文件、`0700` 目录、TTL cleanup、Range 下载和脱敏审计，响应不得暴露本地路径。

Node 原生只实现有明确安全边界的文本/JSON/CSV metadata、图片头 metadata、受控 read/download/delete/cleanup，以及 CSV、JSON、Markdown/MD、HTML 导出。导出支持列定义、分页、UTF-8/BOM、RFC4180/HTML/Markdown escaping、敏感字段递归脱敏、行列/字节上限和安全文件名；长导出注册为 `export.native` durable job，artifact 仍用 opaque id 和可恢复 Range 下载，取消或超时不得完成为 succeeded。

XLSX、PDF、PPTX、PSD、deliverable、brief、复杂 Office 解析、ffmpeg 音视频处理、缩略图转换和 Chrome rendering 不在 Node 中伪造等价能力，统一返回 `sidecar_required`/delegation 或 `unsupported`。视频、音频、PDF、Office 和 PSD 原件可以受控保存和下载，但解析状态必须明确说明 owner 是 FastAPI sidecar 或未支持能力。

桌面/Windows facade 只提供 `/v1/desktop/*` 和 `/v1/windows/*` 的 capabilities、status、plan；响应固定声明 `complete=false`、`plan_only=true`、`executed=false`、`fail_closed=true`、`sidecar_required=true`，并把 shell、PowerShell、browser、updater、child_process、external network 和 platform update 标成关闭。plan 的敏感字段脱敏；Node 不启动桌面、浏览器、Shell、PowerShell、updater、子进程或生产服务。

manifest、health 和 business inventory 继续列出 Amazon/LingXing/ERP 的 fixture-only 只读路径、Feishu/SIF 的 status/delegation、SellerSprite disabled/credential-free/api-proxy-free 以及 Listing publish disabled/candidate-only-preview。真实 transport、报告/Office builder、setup/update、桌面执行和业务写操作仍由 FastAPI sidecar 负责，整体 `complete=false`。

## 理由

- 独立数据库和根目录让 media/export TTL、配额、artifact cleanup 与 Phase 15 files、Phase 17 jobs、Phase 18 terminal 各自保持可恢复的所有权边界。
- opaque id、realpath containment、O_EXCL 临时文件和不解压 ZIP central-directory 检查可以在 Node 内验证最重要的文件安全属性，而不需要引入重量级媒体或 Office 依赖。
- 明确 delegation 比返回空 XLSX、假 PDF、伪 thumbnail 或虚构报告更符合 FastAPI 的真实契约，也让前端能够展示可行动的能力缺口。
- 复用 Phase 17 durable job/event machinery，避免再发明一套长任务流；Range 下载沿用单一 artifact 访问路径，取消语义由同一 AbortSignal/终态规则保证。
- 桌面安装器和 Windows updater 会执行本地命令或外部下载，不能因为 SKG Node 能返回状态就宣称已部署。plan-only facade 允许探测和 UI 兼容，同时保持 fail closed。

## 后果

Node 部署现在可以离线、安全地接收受控文件并生成有限的文本/表格导出，也能持久化可恢复的 native artifact job；部署必须为 `media_exports.sqlite3` 和 `media-export-files/` 提供可写、支持 SQLite 锁的持久卷。默认限制是单文件 10 MiB、请求 16 MiB、文本 512 KiB、最多 5,000 行/100 列、导出 10 MiB、owner 64 MiB、总量 512 MiB、owner 100 文件和每分钟 30 次上传。

XLSX/PDF/PPTX/PSD/report、视频/音频处理、thumbnail、真实 desktop/Windows update 和未迁移业务仍需要 FastAPI sidecar；Node-only 部署不能把这些能力当作已完成。Phase 19 的 tests/probes 只使用临时目录、fixture/mock 和 localhost child process，不访问真实 agent、MCP、Feishu、Amazon、LingXing、ERP、SellerSprite 或生产写 API。
