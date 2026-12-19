# ADR-0097 · Node Phase 7 knowledge/retrieval/memory compatibility boundary

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138 / PR #187 Phase 7 Node migration slice

## 背景

IvyeaAgent 的 knowledge、retrieval 和 memory API 已被 Python bridge、FastAPI
router 以及前端直接消费。它们同时包含本地条目、上传文件、解析器、审核/发布治理、
向量索引、反思和情节记忆等不同能力。若 Node 只按接口名称返回成功，会把未迁移的
sidecar 能力误报为已完成；若直接复用 Python 的 agent session DB，又会造成双写、
权限边界和损坏数据处理不一致。

## 决策

Node 在共享 `IVYEA_OPS_DATA_DIR` 下新增独立的
`ivyea_knowledge.sqlite3`，以 schema version 1 保存本地 knowledge entries、完整
来源/版本/审核/发布字段、migration marker、memory entries/history/core 和
确定性 lexical 检索所需的索引数据。SQLite 复用 WAL、`busy_timeout=10000`、
`BEGIN IMMEDIATE` 和启动 `integrity_check` 边界；数据库 `0600`，正文和条目数量有
硬限制，knowledge path 只接受安全相对路径，JSON 损坏或未来 schema fail closed。

Node 只声明 `node-sqlite-lexical` / `deterministic_lexical` 能力，结果带
`source`、`provenance`、`score` 和 `capability`；`semantic=false`、
`embeddings=false`、`vector_index=false`。memory 以 principal owner 隔离，并可
限定到同一 owner 的 user scope 或 session scope；越权 session 直接返回
`403 session_forbidden`，不以空结果掩盖。chat 仅在 `inject_retrieval=true` 时注入
本地结果，模型上下文和检索摘要脱敏，持久化原文保留以避免静默丢失。

完整文档解析、上传/目录导入、semantic/vector index、retrieval sync、治理、审核、
发布、reflection、prune、episodes 以及所有其它 knowledge/memory API 继续由
FastAPI sidecar 提供，Node 对这些路径返回 `501 sidecar_required`。本地 draft
不会写库；knowledge apply 只有管理员显式 `confirm=true` 才写入并生成版本。

## 理由

- 独立 SQLite 避免与 Python `agent_sessions.sqlite3` 双写，且可以在 Node 进程间
  复用既有事务和锁语义。
- lexical baseline 可离线、可解释、可用 fixture 验证，不伪造 embedding 或语义
  排名能力；sidecar 缺失时不会把空索引说成完整知识库。
- 版本、来源、审核/发布字段和 migration marker 保留迁移信息，未支持治理状态不会
  被静默抹掉。
- owner/session 过滤、管理员写入 gate、敏感数据脱敏和 fail-closed corruption
  handling 把本地兼容层限制在可审计的安全范围内。

## 后果

Node-only 部署可以在无网络 fixture 环境运行本地条目、搜索和用户/session memory，
并能将明确注入的结果带给 provider；它不能解析上传文档、建立向量索引、执行治理/发布
或反思任务。部署必须把 `IVYEA_OPS_DATA_DIR` 放在支持 SQLite WAL/文件锁的持久卷，
备份时保留 `ivyea_knowledge.sqlite3`。`node/knowledge-process-probe.mjs` 覆盖
跨进程并发写入、重启读取、owner/session 隔离、0600 权限、损坏 JSON 和未来 schema
拒绝；真实模型、Amazon、领星、SellerSprite、ERP、生产 MCP 和外部知识库不在 probe
或测试中调用。
