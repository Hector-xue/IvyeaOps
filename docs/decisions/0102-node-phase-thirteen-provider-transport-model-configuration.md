# ADR-0102 · Node Phase 13 provider transport 与 model configuration 边界

- **日期**：2026-12-19
- **状态**：已采纳
- **依据**：事项 138、PR #187、Phase 13 implementation

## 背景

Phase 5/6 已经提供 provider-neutral Node runtime、Chat Completions 基础请求、SSE、session
和 durable event rail；Phase 12 又把 settings 保存和 IvyeaAgent side effects 收进了可审计的
settings effect ledger。原 FastAPI/IvyeaAgent 仍拥有 `/api/ivyea-agent/*` 的 provider
catalog、model list、probe、真实配置同步、vision、ops-tools 和其余复杂能力。继续迁移时
需要让 Node 能够真实验证 HTTP provider transport 与模型配置，却不能把一个 compatibility
slice 说成完整 IvyeaAgent，也不能让测试或默认部署意外访问真实模型。

## 决策

1. Node 只登记并原生支持 `fixture`、`deepseek`、`openai` 和 `openai-compatible`。
   DeepSeek/OpenAI-compatible transport 使用 Chat Completions JSON/SSE，配置 base URL、model、
   API key 或严格 `env:NAME` reference，以及经过安全名称校验的额外 headers。
2. Node 提供登录保护的 `/v1/model/providers`、`/v1/model/providers/{provider_id}/models`、
   `/v1/model/status`、`/v1/model/health`，以及管理员 + Origin guard 的
   `/v1/model/configure`。配置复用 Phase 12 settings effect ledger；默认的
   `ivyea_agent.sync_model` 结果是 `sidecar_required`，只有显式 fixture adapter 才可以在
   Node 内 apply/rollback。
3. 真实外部 provider 默认关闭，只有 `IVYEA_AGENT_EXTERNAL_ENABLED` 或存储设置显式开启才
   允许出网；fixture/mock 永远离线。HTTP adapter 使用可取消 timeout、有限 retry/backoff
   和 caller `AbortSignal`：只对 429、5xx 和 network error retry，取消后不 retry，stream
   已发事件后不 retry，以避免重复 token/tool-call。
4. 错误按 authentication、endpoint-not-found、rate-limit、other HTTP、network、timeout、
   protocol/JSON/SSE 和 upstream unavailable 分类。上游原始 body、API key、Authorization、
   settings secret 不写入日志、响应、事件、audit 或测试输出。public health/status 只返回
   key status/source、header names、bounded controls 和 boolean capabilities。
5. `usage`、`finish_reason`、text token 和按 index 聚合的 tool call 作为 provider meta/runtime
   events 进入现有 live/durable event rail； malformed JSON/SSE 和 upstream SSE error 不静默
   丢弃。测试使用 in-process mock 或 localhost fixture server，至少有隔离 Node child-process
   probe 验证加密配置、跨进程 health 和 transport。
6. `/api/ivyea-agent/*`、FastAPI provider catalog/auth/probe/configure、vision、知识治理、
   Amazon/LingXing/ERP transport 和写操作、生产 MCP、Feishu/SIF、SellerSprite API/browser
   storage 及 Listing publish 继续由 FastAPI sidecar 提供。Node 不实现真实 business side
   effects，也不改变 `SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`
   和 ERP `candidate_only_preview` 安全边界。

## 理由

直接复用现有 provider/runtime 抽象，能保持 Chat Completions wire shape、tool-call 聚合、
interrupt、session 和 durable event 语义；独立的 model-config facade 把 catalog、字段校验
和 public-safe view 收在一个边界，避免在路由中复制 provider 名单。复用 settings effect
ledger 可以保证保存顺序、版本、幂等和 sidecar delegation 一致。

没有把所有 FastAPI provider endpoint 名称直接当成 Node 支持，是因为真实 IvyeaAgent 的
catalog、登录、模型发现和副作用契约仍由 Python service 负责。没有默认出网或把上游 error
body回传，是因为 provider credentials、prompt 和供应商诊断都可能成为敏感数据；显式 opt-in
和 localhost/mock-only verification 让部署与测试结果可解释。stream 在已发事件后不 retry，
是为了宁可报告明确失败，也不重复不可撤销的 token 或 tool-call。

## 后果

- Node 可以在没有完整 IvyeaAgent 的情况下验证真实 Chat Completions JSON/SSE transport，且
  model configure 的本地持久化、health/status 和错误行为可独立验收。
- 真实 DeepSeek/OpenAI 仍需要部署方明确开启 external gate、网络和凭据；默认安装和所有
  自动化测试不出网。API key reference 依赖进程环境，环境缺失时只报告 `missing`，不把引用
  解析成响应值。
- 非 Node-native provider、完整 IvyeaAgent model catalog/auth/side effects 和业务能力仍需
  FastAPI sidecar；PR 和部署文档必须持续把此阶段标为 compatibility slice，而不是全量迁移。
- timeout/retry 参数有范围和有限次数，取消不会继续重试；调用方得到更细的 provider error
  code，但不能依赖上游原始错误正文进行 UI 展示。
