# ADR-0103 · Node Phase 14 原生知识解析、混合检索与高级记忆边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138、PR #187、Phase 14 implementation

## 背景

Phase 7 已经在 Node 中建立了 `ivyea_knowledge.sqlite3` 的 lexical knowledge/retrieval/memory
兼容层，Phase 13 建立了 provider transport，但知识文件解析、上传、目录导入、semantic/vector
index、治理和 memory reflection 仍是 FastAPI/IvyeaAgent sidecar 能力。前端真实消费方是
`client/src/api/ivyeaKnowledge.ts` 与 `client/src/api/ivyeaMemory.ts`，原始契约还要求
multipart upload、draft/apply、review/rollback 和 owner/session 权限。Phase 14 需要交付一个
可以在 Node 环境独立验证的本地切片，同时不把局部实现宣称成完整 IvyeaAgent 或全量迁移。

## 决策

1. **单一本地存储边界。** `node/knowledge-native.mjs` 复用 `KnowledgeStore` 的同一 SQLite
   连接，在 `ivyea_knowledge.sqlite3` 中增加 `native_documents`、`native_chunks`、
   `native_uploads`、`native_governance_events`、`native_audit_events`、
   `native_memory_meta` 和 `native_memory_events` 表。旧 schema version 1、WAL、
   `busy_timeout=10000`、`BEGIN IMMEDIATE`、integrity check、future-schema fail-closed 和
   0600 文件权限保持不变，不另造一个会绕过旧 owner/session 约束的数据库。

2. **解析器采用明确 allowlist。** Node 原生解析 text、Markdown、JSON、JSONL、CSV、TSV、
   HTML 和常见代码扩展；HTML 去除 script/style 等不可见内容，JSON/CSV/office 损坏输入返回
   明确 parser error，超过 25 MiB 返回 size-limit error。DOCX、XLSX、PPTX 使用 Node 内置
   zlib 与受限 ZIP local-entry reader，避免引入依赖、模型或网络。PDF、DOC、XLS、PPT、ODT、
   ODS、ODP、RTF 以及未知格式不猜测、不静默丢内容，返回 `status=unsupported`、
   `delegation=fastapi_sidecar` 和 warning。

3. **本地 embedding 只使用可重复 fixture。** 默认 embedding backend 是
   `node-local-deterministic`：对 token 做 SHA-256 映射到 32 维归一化向量，写入 SQLite
   chunk index。真实 embedding/model/provider 调用必须显式 opt-in；Phase 14 测试和 probes
   禁止外部网络。检索以 lexical score 与 cosine semantic score 计算确定性
   `0.65 * lexical + 0.35 * semantic` hybrid score，结果保留兼容的旧
   `capability.ranking=deterministic_lexical`，同时通过 native capability 和 provenance
   表达 `ranking_mode=hybrid_lexical_semantic`、embedding backend、parser/version、review
   与 publication 状态。

4. **文档治理是本地显式状态机。** ingest 先记录 metadata、版本、chunk、index state 和
   idempotency key；upload 原件落在 `knowledge-uploads` 且为 0600，confirm 才应用。review、
   publication、rollback、delete、reindex 都写 redacted/truncated governance/audit events，
   rollback 必须在 owner/tenant/session scope 内选择版本，重复请求返回幂等结果。HTTP 层复用
   前端/FastAPI 的 snake_case body 字段，并对 unsafe `/v1` mutation 统一执行 Origin guard。

5. **scope 和 redaction 先于检索注入。** native document、chunk、upload 和 memory 都按
   owner/tenant/session 过滤；legacy knowledge card 的 native shadow id 也在 merge 前隐藏，
   防止旧全局表把其他 owner 的 native 文档泄露出来。detail 可保留原始内容，但 search
   snippet、provenance metadata、memory episode 和 chat context 统一使用 redaction；token、
   bearer、key、password、secret、cookie、session、JWT 等敏感值不能进入审计或响应。

6. **高级记忆复用旧入口但扩展确定性语义。** facts/preferences/summaries 等 kind/category
   继续通过既有 `memory_entries`/`memory_versions` 兼容前端；native metadata/events 记录
   episodes、conflict 和审计。相同 owner/tenant/session/name/category 的相互矛盾更新保留
   最新内容并标记 `uncertain=true`、低 confidence 和 `source=conflict`；`valid_from` 未到
   的记忆不可检索，`valid_until` 到期即失效，prune 支持 dry-run。tenant 非空时使用稳定
   storage-owner namespace，避免旧唯一键让同一 owner 的不同 tenant 互相覆盖。

7. **无法等价迁移的能力继续显式 delegation。** 未迁移的 remote/full IvyeaAgent
   governance、watchlist/evidence、真实 provider embeddings、vision、Amazon/LingXing/ERP、
   MCP、Feishu、SIF、SellerSprite 和生产写操作不由 Phase 14 假装完成；相应 route 返回
   `sidecar_required`/501 或解析结果带 `fastapi_sidecar` delegation。`Dockerfile.fastapi`、
   Python requirements 和 IvyeaAgent 依赖继续保留。

## 理由

复用同一 SQLite 连接能让旧 lexical 调用方、Node native chunks 和 durable memory 共用事务、
权限及备份边界，避免双写或两套 owner 语义。手写受限 ZIP 解析只覆盖可稳定验证的办公格式，
而明确 unsupported 比返回空文本更安全、更容易让 sidecar 接管。确定性 hash embedding 不
代表生产模型质量，却能让排序、reindex、重启、并发和 child-process probes 可重复，并把
真实 provider 风险留在显式配置边界外。

## 后果

- Node 可以本地处理常见文本/结构化/代码和 DOCX/XLSX/PPTX 文件，持久化 chunks/vectors，
  提供可解释的 hybrid search、治理事件和高级 memory contract。
- 解析、embedding 和 ranking 是 fixture/local 能力，不等价于 IvyeaAgent 的远程语义模型、
  完整知识审核流或所有办公格式；部署需要完整能力时仍必须运行 FastAPI sidecar。
- `node/phase14.test.mjs` 与 `node/phase14-process-probe.mjs` 固定恶意/超大/损坏输入、
  isolation、redaction、idempotency、reindex、rollback、memory conflict/expiry 和并发
  语义，测试不访问真实模型或业务服务。
- SellerSprite 默认关闭、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、ERP listing evidence
  仍为 `candidate_only_preview`，本阶段没有削弱这些安全合同。
