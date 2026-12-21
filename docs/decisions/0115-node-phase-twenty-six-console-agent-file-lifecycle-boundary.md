# ADR-0115 · Node Phase 26 console/agent opaque-file lifecycle boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 26、PR #187

## 背景

IvyeaAgent 的文件能力分散在 `console_sessions.py`、`agent_console.py`、`agent_files.py`、`file_preview.py`、workspace routes 和 `/v1/files/*` bridge。Python consumer 使用 session file index、owner/principal access check、现场 stat、text preview、raw/download headers 和 workspace path semantics；通用 agent-files API 还接受本地 path。Node 需要接管可离线验收的文件生命周期，但不能把任意 path 读取、符号链接、URL、shell 或真实 provider 写操作带进新的 edge facade。

## 决策

Phase 26 复用既有 `ivyea_compat.sqlite3` 和 `ivyea-compat-files/`，不创建第二套 console/agent 文件根。Node 只通过 UUID opaque `file_id` 和受控 `session://` display path 访问文件；`/v1/files/*`、`/v1/console/*`、`/v1/agent/*`、`/v1/chat/sessions/:session_id/files` 的 native slice 统一经过 owner/tenant/session scope、Origin/CSRF、MIME/extension、size/count/rate/quota、idempotency、atomic `0600` persistence、root/symlink checks、redacted audit 和 7-day TTL。

允许的 import 输入只有同一 scope 下的 opaque file clone、三个仓库内置 fixture（`readme.txt`、`sample.md`、`sample.csv`）或 bounded JSON text/base64。`path`、`file_path`、`local_path`、`source_path`、URL、command、shell、cwd、root、directory 等字段递归拒绝；Node 不调用 Python path-based API，不读取任意本地文件，也不启动 child process。

Console text native slice 只读取受控 text/image：文本最多 512 KiB 并脱敏，图片只返回 metadata/raw availability；raw/download 默认 attachment，只有受控图片、PDF、音频、视频在 `download=0` 时允许 inline，并设置 `nosniff`、CSP sandbox 和 Range headers，HTML 永不 inline。Office、PDF/PSD 语义解析、audio/video decode、ffmpeg、workspace physical path 和其它复杂 parser 保持 `501 sidecar_required`/delegated，不伪造解析结果。workspace native slice 仅保存 fixture-only label；给出物理 path 时交 FastAPI sidecar。

文件处理若需要异步任务继续复用 Phase 25 的 `BackgroundJobService`、SSE replay/resume、cancel/timeout/retry/recovery、`ResultArchiveService` 和现有 `backup.mjs` 收集边界；Phase 26 不另建 job/result/backup store。bootstrap/manifest 增加能力与 route ownership metadata，但继续 `complete=false`、`not_complete=true`，真实 IvyeaAgent、报告/provider/data transport、Feishu/SIF、Amazon/LingXing/ERP 写操作、SellerSprite、Listing publish、CLI/PTY、desktop 和其它未迁移 paths 仍由 sidecar/unsupported/fail-closed 边界负责。

## 理由

复用 compat store/root 保留 Phase 15 的 UUID、错误分类、future-schema、scope、backup 和权限契约，同时让 console、agent、chat aliases 看到同一份 durable file lifecycle。opaque ID 是 Python session index 和 Node edge 都能共享的最小寻址契约；display path 只展示 `session://` 标识，避免物理路径泄露。递归 unsafe-field rejection、root/symlink confinement、quota/rate/request bounds 和 redaction 把本地 fixture 能力限定在可审计的受控 data root。

对复杂格式继续 delegation 而不是返回空内容或伪成功，能保持 Python consumer 对 `sidecar_required`、provenance 和 data-gap 的可见语义。复用 durable jobs/result archive/backup 也避免文件、进度、结果、恢复和审计各自出现不一致的第二生命周期。

## 后果

Node 现在可以在默认 offline/fixture 模式下完成上传、fixture import、列表/查询/分页、metadata、bounded text/image read、raw/range download、delete、workspace label lifecycle、重启后持久化和备份恢复验证。现有前端 console text/raw consumer 可继续使用 opaque IDs；无须把 Python 的任意 path API暴露给 Node。

代价是 Node 仍不能解析 Office/PDF/PSD/audio/video 或执行真实 workspace/agent provider 任务；这些调用必须走 FastAPI sidecar 或明确返回 501/503。兼容 store schema 会为旧库补充 tenant/kind/action/first_seen/last_seen/source 字段，旧时间戳回填，future schema 仍 fail closed。事项 138 仍未完成，`Dockerfile.fastapi`、`server/requirements.txt`、IvyeaAgent dependencies 和 sidecar routes 必须保留。
