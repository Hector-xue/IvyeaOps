# IvyeaOps · 自托管亚马逊运营工作台

[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Hector-xue/IvyeaOps?label=release)](https://github.com/Hector-xue/IvyeaOps/releases/latest)
[![Stars](https://img.shields.io/github/stars/Hector-xue/IvyeaOps?style=flat&logo=github)](https://github.com/Hector-xue/IvyeaOps/stargazers)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

**开源、自托管的亚马逊运营工作台。** 广告巡检与优化、Listing 整套主图、市场调研、知识库，
用一句话交给 AI 去做；动真实店铺的每一步都要你点头。数据和密钥只留在你自己的机器上。

<p align="center">
  <img src="docs/assets/screenshot-console.png" alt="任务台：一句话跑完广告巡检，产出报告和否词清单" width="100%" />
  <br />
  <sub>任务台：一句话跑完广告巡检，直接给出浪费在哪、该怎么改、能省多少，报告和否词清单可下载</sub>
</p>

- **经营分析**：销售、流量、广告、利润按天存在本机，任意时间段对比上一期，按 ASIN / 店铺下钻，可导出。
- **广告**：经领星官方 OpenAPI 接入，多店铺广告看板、优化引擎、搜索词巡检；改竞价、加否词先进待审批，人工确认才执行。
- **Listing**：一张白底图锁定产品真值，整套主图 / A+ 一次直出，逐张质检、人工复核后交付；一键翻译成多站点语言。
- **数据私有**：装在自己的电脑或服务器上，不经过任何第三方 SaaS。
- **开箱即用**：Windows / macOS 有免环境安装包，双击就能用。

---

## 界面预览

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-bi.png" alt="经营分析 · 总览" width="100%" />
      <br />
      <sub><strong>经营分析</strong>：销售、广告、利润放在一张指标面板里，点哪个指标画哪条线，叠上一期对比</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-cockpit-ads.png" alt="我的店铺 · 广告" width="100%" />
      <br />
      <sub><strong>我的店铺</strong>：广告花费、ACOS 与目标对比，异常活动直接给出处理建议</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-listing-main-images.png" alt="Listing 工作台 · 套图分镜" width="100%" />
      <br />
      <sub><strong>Listing 工作台</strong>：整套主图逐张质检、人工核对后交付</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-approvals.png" alt="待审批" width="100%" />
      <br />
      <sub><strong>待审批</strong>：AI 要动真实数据时停下来问你，同意了才执行</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-capabilities.png" alt="能力市场 · 技能" width="100%" />
      <br />
      <sub><strong>能力市场</strong>：把好用的方法固化成技能，在任务台一句话调用</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/assets/screenshot-knowledge.png" alt="知识库 · 知识卡" width="100%" />
      <br />
      <sub><strong>知识库</strong>：团队打法、政策、税务资料集中管理，AI 回答时引用</sub>
    </td>
  </tr>
</table>

> 截图使用演示数据，不含任何真实店铺信息。

---

## 功能一览

| 板块 | 能做什么 |
|---|---|
| **任务台** | 用一句话交代任务：广告巡检、竞品分析、出图、写周报……AI 自己调工具做完，产物可下载 |
| **自动化** | 按业务线看 AI 在跑哪些活：类目机会扫描、广告巡检、否词周清理、库存预警、补货建议、买家来信分类与起草……每项写明状态、完成多少、几条在等你 |
| **收件箱 / 待审批** | 待确认的操作、工单、买家来信、数据源故障、ASIN 异动集中到一处；写操作先停下来等你确认 |
| **能力市场** | 技能、MCP 数据源、外部智能体统一管理；一句话生成新技能 |
| **经营分析** | 销售、流量、广告、利润的总览与明细，对比上一期，导出 CSV |
| **市场看板** | 大盘、关键词、竞品监控、自有 ASIN（Sorftime） |
| **我的店铺** | 广告看板与优化建议、利润、库存与补货、促销日历、工单（领星） |
| **Listing 工作台** | 采集 → 文案（标题 / 五点 / 描述）→ 整套主图与 A+ → 交付 |
| **一键图片翻译** | 一套图批量翻译成多站点语言，产品、版式、配色不变 |
| **市场调研 / 打法推荐 / 分析工具** | 关键词与类目洞察、品类打法、ASIN 深度审计、搜索词诊断、评论聚类 |
| **知识库工作台** | 上传、编辑、检索；治理中心做变更审核、时效看板、冲突检查 |
| **服务器终端 / 监控、外部智能体** | 给技术同事用：浏览器终端、资源监控、接入 Claude Code / Codex 等 CLI |

每个板块的用法见 [`docs/USAGE.md`](docs/USAGE.md)。

---

## 快速开始

**Windows**：到 [Releases](https://github.com/Hector-xue/IvyeaOps/releases/latest) 下载
`IvyeaOps-Windows-x64.zip`，解压后双击 **`IvyeaOpsServer.exe`**，不用装 Python / Node。

**macOS**：下载 `IvyeaOps-macOS.zip`，解压后双击 **`IvyeaOps.app`**。首次被拦截时右键 →「打开」一次即可。

**Linux**：

```bash
curl -L https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps.zip -o IvyeaOps.zip
unzip IvyeaOps.zip && cd IvyeaOps
bash scripts/install.sh && bash scripts/start.sh
```

浏览器打开 **http://127.0.0.1:8001**，首启向导会带你配好模型和密钥。

> 国内网络把下载地址换成 `https://ghfast.top/https://github.com/...` 即可，安装脚本会自动切到国内镜像。

**SKG AI / Node 部署**：平台使用根目录 `Dockerfile`，由 Node server 监听注入的 `PORT`，`GET /api/health` 是 readiness 探针；当前阶段已由 Node 本地提供五个基础认证入口、四个 settings/data-source 读取入口、管理员专用的 `PATCH /api/settings` 核心持久化、Phase 14 本地 knowledge parser/治理/hybrid retrieval/advanced memory，以及 Phase 15 的 `/v1/system/bootstrap`、`/v1/manifest`、fixture-only skills、受控 opaque-id files 和本地 service/config/auth 状态 facade。Phase 15 的技能只来自仓库内置 fixture，文件按 owner/session 隔离并使用大小/类型/路径/symlink/速率限制和 `0600` 原子落盘；service control、真实 OAuth、远程技能、非文本解析和 Feishu/Amazon 动作返回明确 `sidecar_required`，不启动子进程或生产服务。Node 使用 Python 兼容的 AES-256-GCM 和 `data/.master.key`（权限 `0600`），明文旧配置会在保存时升级；Hermes/IvyeaAgent/SIF/飞书同步、主动数据源探测、OAuth、完整知识治理/远程 provider、Amazon/领星/ERP/SellerSprite、生产 MCP 和其余业务能力仍需配置 `IVYEA_OPS_BACKEND_URL` 指向 FastAPI sidecar，并共享持久化数据目录和主密钥。Bootstrap/manifest 明确 `complete=false`，全量 Node 迁移尚未完成，详见 [`docs/deploy/skg-ai.md`](docs/deploy/skg-ai.md)、[`ADR-0103`](docs/decisions/0103-node-phase-fourteen-native-knowledge-parser-hybrid-retrieval-memory.md) 和 [`ADR-0104`](docs/decisions/0104-node-phase-fifteen-ivyea-agent-compatibility-core.md)。

Phase 16 新增 `/v1/mcp/rpc` native MCP JSON-RPC boundary（协议 `2025-06-18`），支持注入式 stdio、Streamable HTTP fixture、分块 SSE/JSON 解析和统一 tools discovery/call；默认不联网，`IVYEA_MCP_EXTERNAL_ENABLED` 未显式开启时外部 transport 返回 disabled。Node registry 统一执行 schema、trust、owner/session 隔离、approval、取消/超时、有限 retry、并发限制、幂等和脱敏审计，并注册 Amazon ASIN、领星、inventory/profit、cockpit、Listing evidence/preview 与 SellerSprite visible-DOM evidence 的只读 fixture adapters；缺 fixture 仍返回 sidecar/data-gap，不伪造生产结果。真实 `/api/mcp`、IvyeaAgent ops-tools、Amazon/领星/ERP/Feishu/SIF/SellerSprite transport、Listing publish 和写操作继续由 FastAPI sidecar 提供；`complete=false`，这不是完整 IvyeaAgent 或全量 Node 迁移。详见 [`ADR-0105`](docs/decisions/0105-node-phase-sixteen-native-mcp-transport-and-business-tool-registry.md)。

Phase 19 新增独立 `media_exports.sqlite3` 与 `media-export-files/` media/export slice：Node 原生提供 opaque UUID file/artifact IDs、owner/tenant/session isolation、受控上传、文本/JSON/CSV metadata、图片头 metadata、状态、受控 read、Range download、delete/TTL cleanup 和脱敏审计；文件使用 realpath/root/symlink confinement、原子 `0600` 落盘、MIME/扩展名/行列/ZIP central-directory 检查、每 owner 速率与磁盘配额，响应不暴露物理路径。CSV/JSON/Markdown/MD/HTML 导出支持列定义、分页、UTF-8/BOM、RFC4180/HTML/Markdown escaping、敏感字段脱敏和大小/行数限制；长导出复用 durable `export.native` jobs、progress events、cancel/timeout 和 opaque artifact downloads。XLSX/PDF/PPTX/PSD/deliverable/brief、复杂 Office/PDF/PSD 解析、ffmpeg 音视频和缩略图转换明确返回 `sidecar_required`/unsupported，不伪造内容；`/v1/desktop/*` 与 `/v1/windows/*` 只有 capabilities/status/plan，固定 plan-only/fail-closed，不启动 Shell、PowerShell、浏览器、updater 或 child process。Amazon/LingXing/ERP 保留 fixture-only read，Feishu/SIF/真实业务 transport 继续 delegation；SellerSprite browser/credential/API proxy 关闭，Listing publish 关闭且 ERP evidence 仅 candidate-only preview。`complete=false`，这不是完整 IvyeaAgent 或全量 Node 迁移；详见 [`ADR-0108`](docs/decisions/0108-node-phase-nineteen-media-exports-desktop-boundary.md)。

Phase 20 将 settings side effects 统一到 schema version 2 的本地 ledger：Hermes、IvyeaAgent、SIF、Feishu、Amazon、LingXing 和 custom-source relay 都有显式 action/boundary，默认 `fastapi_sidecar`，只有注入式 fixture adapter 可以在离线环境中完成 apply/rollback。计划保存脱敏 settings context，保留 idempotency、owner/version/concurrency lock、partial/partial_failed 和 rollback 结果；`GET /api/settings/effects/capabilities`、`/v1/manifest` 与 `/v1/health` 报告真实能力。`/api/data-sources/autoconfig` 与 `/api/data-sources/remap` 无 backend 时返回 `503 sidecar_required`，有 backend 时继续代理 FastAPI，只有显式 `dataSourceAdapters` fixture 才在 Node 内运行并重新校验/脱敏结果；不调用外部 MCP、Hermes、IvyeaAgent、Feishu、Amazon 或生产写操作。`complete=false` 保持不变，详见 [`ADR-0109`](docs/decisions/0109-node-phase-twenty-settings-effects-relay-autoconfig-boundary.md)。

Phase 21 增加 bounded business read/catalog aliases，但只在 `RuntimeService` 明确注入 `businessFixtures` 或 `businessTransport` 时由 Node 接管：`/api/lingxing/audit|dashboard`、`/api/insight/kinds|options`、`/api/market/history`、`/api/playbook/history`、`/api/home/watch|watch-snapshots|alerts`、`/api/amazon/audit/runners|sources` 和 `/api/amazon/listing/demo`，以及既有 LingXing/store/cockpit/ASIN readonly aliases，都复用 `/v1` route registry 的 schema、Origin/admin gate、owner/tenant/session isolation、rate/timeout/size limits、redaction、audit、query ID、provenance 和 `data_gap`。前端需要的历史/home raw arrays 保持数组 response body，Node 通过 `x-ivyea-query-id`、`x-ivyea-runtime=node-native` 和 JSON `x-ivyea-provenance` headers 传 metadata；没有显式 fixture 时不拦截 `/api`，继续走现有 FastAPI proxy 或明确 `503 sidecar_required`，不能把 sidecar 结果说成 Node native。MCP business registry 同步提供这些 bounded read tools，数组结果包装成 `items/count/response_kind`，避免改变 HTTP array contract。`reports/insight` 生成/下载、market research/playbook generate SSE、home pulses/backfills、Amazon audit execution、LingXing probe/optimizer/automation/operate、Feishu/SIF、ERP/Amazon/LingXing real transport 与所有业务写操作仍是 delegated/unsupported/sidecar-required；SellerSprite 与 Listing publish 约束不变，`complete=false` 保持，详见 [`ADR-0110`](docs/decisions/0110-node-phase-twenty-one-business-api-aliases-and-readonly-contracts.md)。

Phase 22 增加显式 fixture-only Insight job lifecycle facade：只有 `createServer`/`RuntimeService` 构造时注入 `insightFixtures`，Node 才接管 `/api/insight` 与 `/v1/insight` 的 kinds/options/estimate、job create/list/detail、cancel/delete/resume、`from=seq` durable progress SSE 和 HTML/Markdown/JSON downloads。job 使用 `fixture.insight` adapter 复用 `background_jobs.sqlite3`，映射内部 `succeeded` 为前端需要的 `done`，保留 idempotency、owner/tenant/session isolation、redaction、audit、cancel/recovery 和 replay；响应明确带 `source=node_insight_fixture`、`fixture=true`、`external_transport=false` 和 `data_gap.code=fixture_only`。XLSX 只有 fixture 明确给出 bytes 才发送，否则返回 `503 sidecar_required`，不生成合成 Office 文件。没有显式 `insightFixtures` 时不拦截这些路由，继续使用 FastAPI sidecar 或明确 503；真实 report/provider generation、market research/playbook generate SSE、Amazon/LingXing/ERP/Feishu/SIF transport 和业务写操作仍 delegated/unsupported，bootstrap/manifest 的 `complete=false` 保持不变，详见 [`ADR-0111`](docs/decisions/0111-node-phase-twenty-two-insight-fixture-job-lifecycle-boundary.md)。

Phase 23 增加显式构造注入的 `marketFixtures`、`playbookFixtures` 和 `homeFixtures`：Node 在离线 fixture 下对齐 market/playbook 的 history、research/generate、pulse、jobs、events、cancel、resume、download，以及 Home 的 bounded `pulse`、`category`、`category-result`、`market-series`、`keyword-pulse` structured reads。market/playbook 直接 POST SSE 保持 Python 的 data-only JSON frame 和 `phase/progress/attempt/source/crosscheck/token/warn/error/done` 事件 union；job 复用 `background_jobs.sqlite3` durable lifecycle，保留 progress、replay/resume、cancel、timeout、错误分类、审计、幂等和 owner/tenant/session isolation。fixture 结果强制标明 `provenance.fixture=true`、`external_transport=false`、`source=node_phase23_fixture` 和 `data_gap.code=fixture_only`；没有显式 fixture 时继续由 FastAPI sidecar 或 `503 sidecar_required` 接管，通用 report export/status/result-index、真实 provider/data-source transport、业务写入、Feishu/SIF、Amazon/LingXing/ERP、SellerSprite 和未等价 IvyeaAgent/CLI/PTY/media/desktop 路径不被伪装成 Node native。XLSX/PDF/PPTX 没有显式 sidecar artifact 时不合成文件，`complete=false`、`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false` 和 ERP `candidate_only_preview` 保持不变；详见 [`ADR-0112`](docs/decisions/0112-node-phase-twenty-three-market-playbook-home-fixture-boundary.md)。

Phase 24 新增受控的 fixture-only result archive/index/read/export facade：只有显式注入 `resultFixtures` 后，Node 才接管 `/v1/results`、`/v1/result-index`、结果 detail/status、dotted-path `/read`、`events?from=N`、cancel/resume/delete 和 `/api/ivyea-agent-bridge/result`。结果元数据和值分别按脱敏 JSON 写入 `result_archive.sqlite3`，job 生命周期、progress/error/final 事件、replay、timeout、retry、cancel、resume、audit 复用 `background_jobs.sqlite3`；结果 ID 是 24 位小写十六进制，TTL 3 天、最大 20 MiB，owner/tenant/session 不匹配按 404 处理，响应和下载带 `provenance.fixture=true`、`external_transport=false`、`source=node_phase24_fixture`、`data_gap.code=fixture_only`。读取契约保留 Python `results.py` 的 16K inline/page、列表行分页、长文本字符分页、dotted path、大小写不敏感 query 和 object overview；CSV/JSON/Markdown/HTML 复用受控本地 artifact，XLSX/PDF/PPTX/PSD/deliverable/brief 只接受显式 FastAPI artifact，不能合成伪文件。没有 `resultFixtures` 时 direct `/v1` result routes 返回明确 `503 sidecar_required`，真实 report/provider/data-source transport、Feishu/SIF/Amazon/LingXing/ERP writes、SellerSprite、Listing publish、CLI/PTY/media/desktop 和未迁移 IvyeaAgent paths 继续 delegated/unsupported/fail-closed；bootstrap/manifest 的 `complete=false` 保持。详见 [`ADR-0113`](docs/decisions/0113-node-phase-twenty-four-result-archive-boundary.md)。

Phase 18 新增独立 `terminal_runtime.sqlite3` terminal/process/streaming slice：Node 原生提供 `/v1/terminal/sessions`（含 history/events/process/input/resize/approve/close/audit）、`/v1/processes` 生命周期、`POST /v1/cli/parse` 和 `/v1/terminal/sessions/:id/ws` WebSocket upgrade。fixture-only adapter 只允许 `fixture.echo`、`fixture.progress`、`fixture.sleep`、`fixture.fail`，session/process 状态、退出码/信号、时间戳、durable history/audit、owner/tenant isolation、approval、timeout/cancel/kill/restart、output/runtime/concurrency/session limits、idle cleanup 和 orphan recovery 都落在独立 SQLite；SSE 支持 named event/data、heartbeat、`from=seq` replay、bounded backpressure，WebSocket 支持 output/exit/error/system/pong、masked client frames、ping/close 和 runtime close 清理。Node 不执行任意 shell、PTY 或 child process，cwd 只能 `fixture://workspace`、env 必须为空对象；真实 `/api/terminal/*`、`/api/agent-cli/*`、agent console、PTY、IvyeaAgent/Hermes CLI 继续由 FastAPI sidecar 负责，未等价迁移的真实 CLI 明确返回 `sidecar_required`/`delegation=fastapi_sidecar`。`complete=false`，这不是完整 IvyeaAgent 或全量 Node 迁移；详见 [`ADR-0107`](docs/decisions/0107-node-phase-eighteen-terminal-process-streaming-boundary.md)。

Phase 17 新增独立 `background_jobs.sqlite3` durable job/automation slice：`/v1/jobs` 支持 definition/run/attempt/status/progress/result/error、幂等、owner/tenant/session 隔离、lease/recovery、retry/backoff、timeout、cancel/resume、retention cleanup 和 durable progress SSE；`/v1/automations` 支持 manual、interval、cron/scheduled、record/event/webhook trigger metadata，以及 enable/disable、next-run、misfire、concurrency policy 和 pause/resume。Node worker/scheduler 使用 unref timer，不阻塞 HTTP server；启动会恢复过期 lease，fixture jobs 默认只在本地运行。`fixture.echo`、`fixture.progress`、`fixture.fail`、`fixture.sleep`、`fixture.redact` 和显式注入 fixture adapter 之外，Amazon/LingXing/ERP/SellerSprite/Feishu/SIF/MCP/report/insight 以明确 `delegated`/`sidecar_required`/data-gap 终态处理；`IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED` 不是默认联网开关，外部 transport 仍需显式 adapter、审批和 policy。旧 `/api/automation`、`/api/schedules`、`/api/insight` 继续由 FastAPI sidecar 负责，无 backend 时返回 delegation/503。SellerSprite 与 Listing 安全契约不变，`complete=false`，这不是完整 IvyeaAgent 或全量 Node 迁移；详见 [`ADR-0106`](docs/decisions/0106-node-phase-seventeen-durable-background-jobs-automation-progress.md)。

Phase 25 新增受控的 opaque-file `inspect` processing slice：调用方必须先通过既有 `/v1/media/files` 上传取得 owner/tenant/session scoped `file_id`，`POST /v1/media/files/:id/process` 或 `/v1/media/process/jobs` 只接受该 ID、`operation=inspect` 和最多 10 秒的 fixture delay；拒绝 path、URL、shell、command、raw content/base64 和其它任意本地文件输入。Node 原生读取文本最多 512 KiB，敏感 preview 最多 64 KiB 且遮蔽 Bearer/password/token/secret/cookie/authorization/api-key/private-key；图片只返回 magic/header 尺寸 metadata 并固定 `raw_available=false`。处理 job 复用 `background_jobs.sqlite3`，提供 durable progress、SSE `events?from=N` replay、cancel、timeout、retry、recovery、audit 和 idempotency；显式 `resultFixtures` 时结果再写入 `result_archive.sqlite3`，无 result fixture 时 native processing 仍可用但不返回 `result_id`。Office/PDF/PSD/audio/video 不由 Node 标准库伪解析，统一以 `delegated` + `error=sidecar_required` + `delegation=fastapi_sidecar` 返回；既有 `backup.mjs` 已将 media files、media/background/result SQLite 纳入备份边界。真实 console files、ffmpeg、Office/PDF/PSD rendering、广告审计/provider/report、Feishu/SIF、Amazon/LingXing/ERP、SellerSprite、Listing publish、CLI/PTY、desktop 和其它未迁移 IvyeaAgent 路径继续 delegated/unsupported/503，Bootstrap/manifest 的 `complete=false` 保持。详见 [`ADR-0114`](docs/decisions/0114-node-phase-twenty-five-file-processing-boundary.md)。

Phase 26 新增受控的 console/agent opaque-file lifecycle facade：Node 复用 `ivyea_compat.sqlite3` 与 `ivyea-compat-files/`，提供 `/v1/console/*`、`/v1/agent/*`、`/v1/chat/sessions/:session_id/files` aliases，以及 `/v1/files/import`、metadata、bounded text/raw/range、delete 和 fixture-only workspace labels。请求只接受 owner/tenant/session scoped opaque IDs、内置 `readme.txt`/`sample.md`/`sample.csv` fixture 或 bounded local JSON bytes；递归拒绝 path/file URL/command/shell/cwd/root 等字段，文件使用受控 data root、atomic `0600`、symlink/traversal 防护、MIME/大小/数量/速率/配额、幂等和脱敏审计。text 只原生预览受限 text/image，raw 默认 attachment，受控媒体可在 `download=0` 时 sandbox inline，HTML 永不 inline；Office/PDF/PSD/audio/video 解析、physical workspace、真实 IvyeAgent files/provider/report 和业务写操作继续 `sidecar_required`/delegated/unsupported。backup/restore 覆盖 compat DB/root，durable jobs/result archive 继续复用既有 store；`complete=false`、SellerSprite/Listing/ERP 安全边界保持，详见 [`ADR-0115`](docs/decisions/0115-node-phase-twenty-six-console-agent-file-lifecycle-boundary.md)。

Phase 27 扩展同一份 `BusinessReadonlyAdapter` / `FixtureReadonlyTransport` 只读契约：显式注入 `businessFixtures` 或带 `fixture=true` 的 mock transport 后，Node 对齐领星 optimizer runs/detail/findings、automation config/runs/detail、help、review providers、operate op-types，以及 Amazon audit list/detail；动态 run/job ID 经过 bounded decoded path-component 校验，响应保留原字段并附带 `surface=read`、deterministic `query_id`、fixture/source/sidecar/scope provenance 和明确的 `data_gap`。缺 fixture、超时、限流、权限、响应行数/字节超限和不完整 payload 分别保持 `503/504/429/403/413/502` 分类；MCP catalog 只登记 `read`/R0 fixture tools。`/v1/config/feishu` 与 `/v1/config/sif` 只返回 configured boolean 的脱敏 `status_only` 元数据，OAuth、probe、写入和外部 transport 关闭；Amazon audit 执行/下载、领星 optimizer/automation/operate 写路径、ERP、库存/订单、Listing publish、SellerSprite API 继续 `501`/sidecar fail-closed。默认离线、不出网，`SELLERSPRITE_BROWSER_ENABLED=false`、`LISTING_PUBLISH_EXECUTION_ENABLED=false`、ERP evidence 仍为 `candidate_only_preview`，bootstrap/manifest 继续 `complete=false`；详见 [`ADR-0116`](docs/decisions/0116-node-phase-twenty-seven-business-read-contract-boundary.md)。

Phase 28 补齐了可在本地 fixture 中验收的 IvyeaAgent v1 runtime lifecycle compatibility：`/v1/health`、bootstrap 和 manifest 共享 `runtime_compatibility` metadata，明确 native、fixture-only 与 sidecar-required 路由；`RuntimeStore`、`LiveStreamRegistry` 和现有 `RuntimeService` 继续负责 durable session/message/checkpoint/task/interrupt/event 生命周期。Node 规范化 `token`/`text`、`vision_tier`、`tool_use`、`tool_result` 和 provider `error` chunks，支持 SSE cursor replay/resume、跨进程 durable recovery、cancel、permission/question approval resume、messages-only rewind/branch，以及 bounded MCP tool-loop 的幂等、重试、审计和脱敏。默认 provider、MCP 和业务工具仍是 fixture-only/offline/no-network，真实 IvyeaAgent、OAuth、service control、remote retrieval/knowledge、Amazon/LingXing/ERP/Feishu/SIF transports、生产写操作、SellerSprite 和 Listing publish 继续由 sidecar 或 fail-closed 边界负责；`complete=false` 保持，详见 [`ADR-0117`](docs/decisions/0117-node-phase-twenty-eight-runtime-lifecycle-compatibility.md)。
Phase 31 接管 bounded Node-local console compatibility：`GET /v1/console/agent` 返回由 FixtureProvider health 派生的 agent brief；`GET/POST /v1/console/sessions`、`POST /v1/console/sessions/import`、`PATCH/DELETE /v1/console/sessions/:id` 提供 RuntimeStore session metadata、受控 import、owner/workspace/source/search/pagination、编辑和删除；`/v1/console/approvals/pending` 只返回当前 principal 的未解决 permission interrupts，session approvals 返回完整历史；`/v1/console/presets` 提供 owner-scoped upsert/list/delete。实现把 `runtime_sessions.meta_json`、`runtime_messages`、`runtime_interrupts` 和新 `runtime_console_presets` 统一落在 `ivyea_runtime.sqlite3` schema 3，响应明确 `runtime=node-native`、`source=node_fixture`、`provenance=runtime_store`、`fixture_only`、`external_transport=false`、redaction 和 FastAPI console index `data_gap`。Node 不读取或复制 `console_sessions.sqlite3`，不声称真实 IvyeaAgent console index；真实 agent auth/registry、filesystem workspace binding、外部 transport 和其它未迁移路径继续 `sidecar_required`。删除活跃 session 的 cancellation continuation 已在 publish boundary 做成幂等 no-op；`complete=false`、`not_complete=true`、SellerSprite/Listing/ERP 安全边界保持，详见 [`ADR-0120`](docs/decisions/0120-node-phase-thirty-one-console-compatibility-boundary.md)。

Phase 32 补齐 IvyeaAgent search configuration 的 bounded compatibility：`GET/POST /api/settings/search` 对齐普通登录用户的 settings consumer，`GET/POST /v1/config/search` 对齐 sidecar bridge；两条入口共享 provider choices、校验、redaction 和离线状态。Node-only 默认返回 `builtin`/`内置（离线）`，`clear=true` 只报告 `local_reset=true` 且 `sidecar_reset=false`；api key、base URL、provider 的真实配置和 probe 返回明确 `sidecar_required`，不联网、不持久化、不回显秘密。配置 `IVYEA_OPS_BACKEND_URL` 时 `/api/settings/search` 继续让 FastAPI sidecar 保持权威；health/bootstrap/manifest 标注 `search_config_status`、`search_config_clear` 和 `search_external_configure=false`，`complete=false`、`not_complete=true`、SellerSprite/Listing/ERP 安全边界保持，详见 [`ADR-0121`](docs/decisions/0121-node-phase-thirty-two-search-config-boundary.md)。

Phase 30 补齐受限的本地 service diagnostics facade：`GET /v1/system/service/logs` 复用既有 `ivyea_mcp.sqlite3` / `RuntimeMcpRegistry.auditLog`，按当前 principal 精确过滤，可用同一 principal 的 `session_id` 再收窄，并返回兼容的 `logs.lines`/`logs.limit` 与限长脱敏的结构化 `logs.entries`。`lines` 只接受数字并限制在 `1..500`；响应不返回 principal，`source=node_compat_audit`、`sidecar_logs_available=false`、`sidecar_probe=false`、`plan_only=true`、`fail_closed=true` 明确表示这是 Node 自身审计诊断，不是 FastAPI sidecar 日志，也不探测、启动、停止或重启真实服务。`/v1/system/service/status` 只报告 Node runtime health，sidecar health 保持 `not_probed`；start/stop/restart/autostart 仍为 `501 sidecar_required`，真实 IvyeAgent auth/OAuth/service control、外部 transport、业务写入和其余未迁移路径继续由 FastAPI sidecar 提供。`complete=false`、`not_complete=true`、SellerSprite/Listing/ERP 安全边界保持，详见 [`ADR-0119`](docs/decisions/0119-node-phase-thirty-local-service-diagnostics-boundary.md)。

Phase 29 补齐共享的媒体、导出、后台任务和 desktop compatibility metadata：health/bootstrap/manifest 现在登记实际的 `/v1/jobs`、`/v1/media/*`、`/v1/exports*`、`/v1/desktop/*` 和 `/v1/windows/*` route families，并明确 `background_jobs.sqlite3` 的 lease recovery、cancel/resume、durable SSE replay、owner/session scope，以及 `media_exports.sqlite3` 的 opaque `file_id` inspect 和 artifact scope。原生成功路径仍只使用 fixture/offline：后台 job 复用既有 `BackgroundJobService`，媒体处理只接受 scoped opaque file ID，导出只支持 `csv`/`json`/`md`/`markdown`/`html`；`xlsx`/`pdf`/`pptx`/`psd`/`deliverable`/`brief`、Office/PDF/PSD/audio/video、ffmpeg、桌面执行、shell、child process 和真实外部 transport 继续 `delegated`/`sidecar_required`，desktop/Windows 只提供 `plan_only` metadata。`complete=false`、SellerSprite/Listing/ERP 安全边界不变，详见 [`ADR-0118`](docs/decisions/0118-node-phase-twenty-nine-media-export-background-metadata.md)。

Phase 33 接管真实前端已消费但 Node 尚未覆盖的 settings diagnostics slice：`GET /api/settings/health` 只读取本地配置存在性、显式路径元数据和注入的 FixtureProvider health，`GET /api/settings/ai-log` 返回明确标记 `node_empty_compatibility_log` 的空 calls，并带有 `runtime=node-native`、`source=node_settings_diagnostics`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false` 和 provenance。Node 不执行网络、CLI/PATH、IvyeaAgent、视觉或 sidecar probe，不回显 settings secrets；配置 `IVYEA_OPS_BACKEND_URL` 时保持 FastAPI authoritative proxy。SellerSprite browser/cookie/token access、Listing publish、LingXing operate 和 ERP 写入继续关闭，ERP evidence 仍为 `candidate_only_preview`，health/bootstrap/manifest 仍为 `complete=false`、`not_complete=true`，详见 [`ADR-0122`](docs/decisions/0122-node-phase-thirty-three-settings-diagnostics-boundary.md)。

Phase 34 补齐真实前端使用的 IvyeaAgent status/version aliases，但只实现可诚实离线验证的 bounded slice：未配置 `IVYEA_OPS_BACKEND_URL` 时，登录用户可读取 `GET /api/ivyea-agent/status` 与 `GET /api/ivyea-agent/version` 的本地配置元数据。status 返回 `available=false`、`health=null`、脱敏 `base_url`、布尔 `token_configured` 和 `error=sidecar_required`；version 不猜测 Node 包版本，版本字段为空并标记 `latest_known=false`、`update_available=false`。这些响应固定 `runtime=node-native`、`fixture_only=true`、`external_transport=false`、`sidecar_probe=false`、`child_process=false`、`provenance.redacted=true`，不执行网络、CLI、子进程或真实 IvyeaAgent probe，Alice/Bob 只读结果保持全局配置一致。

`POST /api/ivyea-agent/upgrade` 与 `GET /api/ivyea-agent/upgrade/progress` 在 Node-only 路径明确返回 `501`、`error=sidecar_required`、`started=false`，不执行 pip、重启、服务控制或其它副作用；auth、service-control 和 `/api/ivyea-agent/*` 的其它 aliases 仍是 `delegated` / `sidecar_required`。配置 `IVYEA_OPS_BACKEND_URL` 时四条 aliases 都 fall through 到 FastAPI authoritative proxy。事项 138 继续 `complete=false` / `not_complete=true`，SellerSprite browser/storage/token、Listing publish、LingXing operate 和 ERP 写入仍禁用，ERP evidence 仍是 `candidate_only_preview`，详见 [`ADR-0123`](docs/decisions/0123-node-phase-thirty-four-ivyea-agent-status-version-boundary.md)。

Phase 35 补齐真实前端技能目录的两个只读 aliases：未配置 `IVYEA_OPS_BACKEND_URL` 时，登录用户可用 `GET /api/ivyea-agent/skills` 列出内置技能，或用 `GET /api/ivyea-agent/skills/search?q=...&limit=...` 搜索；Node 复用同一份 `ivyea_compat.sqlite3` 和 `/v1/skills` fixture/store，不复制第二套目录。响应明确标记 `source=node_fixture`、`trust_boundary=builtin_fixture_only`、`trust=builtin_fixture`、`executable=false`、`installable=false`、`sidecar_required=false`，选择状态仍按 principal owner + exact `x-ivyea-session` 隔离并可跨进程回放。

这两个 aliases 只接受登录保护的 GET，不安装、执行或读取远程/不受信任 `SKILL.md`；技能 mutation、远程安装、live IvyeaAgent catalog 和 execution 仍为 `sidecar_required`。配置 `IVYEA_OPS_BACKEND_URL` 时原始 path/query 原样 fall through 到 FastAPI authoritative proxy；本地 runtime 不可用时返回 503 `sidecar_required`，不会假成功。Phase 35 使用 fixture/mock/offline/no-network、临时 data root、redaction、owner/session security tests 和 fresh-process probe 验证；health/bootstrap/manifest 仍为 `complete=false` / `not_complete=true`，详见 [`ADR-0124`](docs/decisions/0124-node-phase-thirty-five-ivyea-agent-skills-alias-boundary.md)。

Phase 36 补齐真实前端模型选择路径的两个只读 aliases：未配置 `IVYEA_OPS_BACKEND_URL` 时，登录用户可读取 `GET /api/ivyea-agent/model/providers` 与 `GET /api/ivyea-agent/model/providers/{provider_id}/models`。Node 复用现有静态 model catalog，只返回脱敏 provider/model metadata；detail 保持 `{ok, catalog}` shape，fixture `refresh=1` 仍标记 `refresh_executed=false`，非 fixture refresh、provider probe、live catalog、OAuth/subscription auth 和真实 provider transport 继续 `501 sidecar_required` 或由 FastAPI authoritative proxy 处理。所有本地响应都保持 `external_transport=false`，不返回 key/header 值、不发网络、不启动子进程；local runtime 缺失返回 `503 sidecar_required`。这只是 Node-native metadata slice，不是完整 IvyeAgent provider parity，health/bootstrap/manifest 仍为 `complete=false` / `not_complete=true`，详见 [`ADR-0125`](docs/decisions/0125-node-phase-thirty-six-ivyea-agent-model-provider-alias-boundary.md)。

Phase 37 补齐真实 console consumer 使用的 IvyeAgent 运维工具目录只读 alias：未配置 `IVYEA_OPS_BACKEND_URL` 时，登录用户可用 `GET /api/ivyea-agent/ops-tools?module=...&query=...` 读取 25 条静态、审计过的 Node fixture label metadata。Node 只返回非破坏性或 candidate-preview 标签，响应带 `source=node_ivyea_ops_tools_fixture`、`fixture_only=true`、`metadata_only=true`、`executable=false`、`execution_available=false`、`execution_delegation=fastapi_sidecar`；module/board 精确过滤和大小写不敏感 query 过滤保持确定性。它不复制 Python 的动态 permission-aware registry，不实现 `POST /api/ivyea-agent/ops-tools/call`，不读取参数或凭据、不启动工具、不联网，也不暴露 SellerSprite、LingXing operate、Listing publish 或 ERP 写能力；动态目录、权限过滤和所有执行继续由 FastAPI sidecar 负责。配置 `IVYEA_OPS_BACKEND_URL` 时原始 path/query 原样 fall through；本地 runtime 不可用返回 `503 sidecar_required`，危险 method 返回 `405 Allow: GET`。health/bootstrap/manifest 继续区分 Node fixture metadata 与 sidecar-owned discovery/execution，`complete=false`、`not_complete=true`、SellerSprite/Listing/LingXing/ERP 安全边界和 FastAPI Docker sidecar 保持不变，详见 [`ADR-0126`](docs/decisions/0126-node-phase-thirty-seven-ivyea-agent-ops-tools-alias-boundary.md)。

Phase 38 补齐真实预设编辑器消费的 console workspace 只读 alias：`client/src/api/consoleSessions.ts::consoleWorkspaces()` 请求的 `GET /api/ivyea-agent/console/workspaces` 现在在 Node-only 模式复用已有 `ivyea_compat.sqlite3` fixture store，返回真实 `{ok, workspaces}` envelope、默认工作区和按 principal + tenant 过滤的 workspace names。每行的 `path` 都强制为空并标记 `redacted=true`，`x-ivyea-session` 不改变 scope；Node 不读取或暴露 filesystem binding。`POST /api/ivyea-agent/console/workspaces` 与命名 `DELETE` 明确返回 `501 sidecar_required`，实际 live index、管理员视图、路径绑定和写入仍由 FastAPI 负责；配置 `IVYEA_OPS_BACKEND_URL` 时 method/path/query/body 原样 fall through，本地 runtime 缺失返回 `503`，错误 method 返回带 `Allow` 的 `405`。此阶段仍 fixture/mock/offline/no-network，SellerSprite、LingXing、ERP、Listing publish 与外部 transport 安全边界不变，health/bootstrap/manifest 保持 `complete=false` / `not_complete=true`，详见 [`ADR-0127`](docs/decisions/0127-node-phase-thirty-eight-console-workspaces-alias-boundary.md)。

Phase 39 补齐真实 console artifact consumer 使用的文件生命周期 aliases：`client/src/api/consoleSessions.ts::consoleSessionFiles()`、`consoleFileText()` 和 `consoleFileRawUrl()` 分别消费 `GET /api/ivyea-agent/console/sessions/{session_id}/files`、`GET /api/ivyea-agent/console/files/{file_id}/text` 和 `GET /api/ivyea-agent/console/files/{file_id}/raw`。Node-only 模式把它们映射到已经验证的 opaque `/v1/console` lifecycle，按 owner + tenant + session 隔离，列表和文本只返回 `session://` display path，preview bounded/redacted，raw 保留 `download=0` inline 规则、Range、`nosniff` 和 CSP sandbox。aliases 只接受 GET，错误 method 返回 `405 Allow: GET`，Office/PDF/audio/video text parser 返回 `501 sidecar_required`，missing runtime 返回 `503`；配置 `IVYEA_OPS_BACKEND_URL` 时原始 method/path/query/body 在本地 auth 前原样 fall through 到 FastAPI。live console index、physical paths、上传、解析和 workspace writes 仍由 sidecar 负责；fixture/mock/offline/no-network、`complete=false` / `not_complete=true` 及 SellerSprite/Listing/LingXing/ERP 安全边界保持，详见 [`ADR-0128`](docs/decisions/0128-node-phase-thirty-nine-console-file-alias-boundary.md)。

Phase 40 补齐真实 session rail 和 console catalog 消费的 `GET /api/ivyea-agent/console/sessions` alias：`client/src/api/consoleSessions.ts::consoleSessions()` 传递 `workspace`、`limit`、`source`、`q`、`offset`，`SessionRail.tsx` 消费 rows、分页、搜索、source 和 workspace counts，`useConsoleCatalog.ts` 复用 `workspaces`。Node-only 模式复用既有 `RuntimeStore` console session lifecycle，返回真实 `{ok,sessions,workspaces,agent_available,total,offset,has_more}` envelope，按 principal owner 隔离，支持 workspace/source/search/pagination，返回脱敏标题/preview，并拒绝外部 `x-ivyea-session` 扩权；FastAPI 的邮箱/ID ownership 语义没有 tenant 列，因此此 alias 明确 `tenant_scoped=false` / `not_applicable`，不是 tenant isolation 的声明。

该 alias 仅接受 GET，严格对齐 FastAPI 的 `workspace<=120`、`source<=20`、`q<=120`、`offset=0..5000` 和 `limit=1..200` 边界；非法参数返回结构化 `422`，缺少本地 runtime 返回 `503 sidecar_required`，配置 `IVYEA_OPS_BACKEND_URL` 时原始 method/path/query/body 在本地 auth 前只 fall through 一次。Node 不读取或复制 Python `console_sessions.sqlite3`，不扫描 native `chat_sessions`、external console bridge rows、物理工作区或真实 IvyeaAgent；live index 仍由 FastAPI sidecar 负责。focused security tests 和 fresh-process/isolated no-network probe 覆盖认证、owner/admin isolation、redaction、参数边界、backend fallthrough、持久化和 `network_calls=0`；fixture/mock/offline/no-network、`complete=false` / `not_complete=true` 及 SellerSprite/Listing/LingXing/ERP 安全边界保持，详见 [`ADR-0129`](docs/decisions/0129-node-phase-forty-console-session-list-alias-boundary.md)。

Phase 41 补齐真实任务台模型位与 IvyeAgent Dock 消费的 `GET /api/ivyea-agent/console/agent` alias：`client/src/api/globalAgent.ts::getConsoleAgent(sessionId)` 传递可选 `session_id`，`useConsoleModel.ts` 消费 `agent`、`label`、`chip`、`display`、`per_turn_model` 和 `ready`，`IvyeaAgentDock.tsx` 消费新任务的 brief。Node-only 模式复用既有 `/v1/console/agent` 与 FixtureProvider health，返回同一 brief 字段并补充 `fixture_only`、`provenance`、owner/session scope 和 live registry data gap；指定 session 由 RuntimeStore 的 authenticated owner 校验，外部 `x-ivyea-session` 不能扩权，秘密和 session 内容不进入响应。

该 alias 只接受 GET，FastAPI-compatible `session_id` 按 Unicode code point 限制为最多 200 个字符，越界返回 `422`，错误 method 返回 `405 Allow: GET`，缺少本地 runtime 返回 `503 sidecar_required`。Node 不读取 Python global-agent registry、external console bridge 或真实 agent state；session 所属 agent、live registry、外部 transport 和 production semantics 仍由 FastAPI sidecar 负责。配置 `IVYEA_OPS_BACKEND_URL` 时原始 method/path/query/body 在本地认证前只 fall through 一次；focused security tests 与 fresh-process/isolated probe 保持 fixture/mock/offline/no-network、`network_calls=0`、`complete=false` / `not_complete=true` 及 SellerSprite/Listing/LingXing/ERP 安全边界，详见 [`ADR-0130`](docs/decisions/0130-node-phase-forty-one-console-agent-brief-alias-boundary.md)。

IvyeOps 与 sunward-desktop 是两个独立运行时：已核实的 Chat runtime 由 Electron Main 以 `ELECTRON_RUN_AS_NODE=1` 启动 stdio/NDJSON daemon，Creative Space 是 Electron Main embedded runtime；`@sunward/*` 是 private client assembly packages，不是可直接部署的 server harness。IvyeOps 只共享版本化 protocol/schema，不 import private 包，不把 Electron Main/renderer/preload/desktop Shell、本地凭据或浏览器自动化放进服务端；未来桌面专属能力必须通过窄化 allowlisted Desktop Adapter，服务端 session/approval/policy/audit 仍由 IvyeOps 负责，桌面客户端通过 HTTPS/SSE/WebSocket 连接。

> 服务器部署（nginx / HTTPS / systemd）、局域网共享、从源码构建见 [`docs/INSTALL.md`](docs/INSTALL.md)；
> 装不上先看 [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md)。

---

## 团队使用

- **多用户**：同事自助注册，管理员审批后启用。
- **按板块授权**：Listing、图片翻译、分析工具、知识库、终端等可逐项授予；内置运营专员、运营主管、设计、技术助理、客服五种岗位预设。
- **审计流水**：谁在哪个板块做了什么都有记录，凭据自动脱敏。
- **写操作护栏**：领星写操作默认关闭；开启后受店铺白名单、单次改动幅度上限、多模型复核与人工确认约束。

配置项、模型接入、领星对接、备份与升级见 [`docs/CONFIG.md`](docs/CONFIG.md)、
[`docs/lingxing-erp-guide.md`](docs/lingxing-erp-guide.md)、[`docs/OPERATIONS.md`](docs/OPERATIONS.md)。

---

## 二次开发

项目正在按阶段把完整业务后端从 FastAPI（Python）迁移到 Node.js；前端是 React + Vite（TypeScript）。Node server 已接管基础认证、settings/data-source 本地切片、provider-neutral/durable runtime、fixture-only MCP/业务只读 facade、Phase 13 model transport、Phase 14 本地 knowledge parser/治理/hybrid retrieval/advanced memory、Phase 15 受控 IvyeaAgent compatibility core、Phase 17 durable background jobs/automation/progress slice，以及 Phase 18 terminal/process/streaming fixture slice，并托管同一份 `client/dist`。Phase 35 的 skills list/search、Phase 36 的 model provider list/detail、Phase 37 的 ops-tools metadata 和 Phase 38 的 console workspace list 只接管真实前端消费到的、可在 fixture/offline/no-network 下诚实提供的 bounded slice；live IvyeAgent catalog/auth/probe/refresh、远程技能、workspace filesystem binding/writes、生产 service control、真实 PTY/CLI、Feishu/Amazon 动作、报告/Insight 生成、完整知识治理和其余业务仍由 FastAPI sidecar 提供。未迁移的 `/api/*`、真实业务 transport 和生产写操作不可解释为 Node 已实现；阶段路线、兼容边界和未迁移清单见 [`docs/decisions/0089-node-migration-roadmap-and-auth-slice.md`](docs/decisions/0089-node-migration-roadmap-and-auth-slice.md)、[`docs/decisions/0103-node-phase-fourteen-native-knowledge-parser-hybrid-retrieval-memory.md`](docs/decisions/0103-node-phase-fourteen-native-knowledge-parser-hybrid-retrieval-memory.md)、[`docs/decisions/0104-node-phase-fifteen-ivyea-agent-compatibility-core.md`](docs/decisions/0104-node-phase-fifteen-ivyea-agent-compatibility-core.md)、[`docs/decisions/0105-node-phase-sixteen-native-mcp-transport-and-business-tool-registry.md`](docs/decisions/0105-node-phase-sixteen-native-mcp-transport-and-business-tool-registry.md)、[`docs/decisions/0106-node-phase-seventeen-durable-background-jobs-automation-progress.md`](docs/decisions/0106-node-phase-seventeen-durable-background-jobs-automation-progress.md) 与 [`docs/decisions/0107-node-phase-eighteen-terminal-process-streaming-boundary.md`](docs/decisions/0107-node-phase-eighteen-terminal-process-streaming-boundary.md)。
Phase 16 的 native transport 和 tool registry 仍是受控 Node fixture/native slice：它不读取 `mcp.json`、不启动未经授权子进程或浏览器凭据，不替代 FastAPI `/api/mcp` ownership；Listing publish 仍关闭，ERP evidence 仅 candidate-only，SellerSprite 仅可见 DOM 输入且默认 disabled。
Phase 18 的 terminal/process slice 只执行四个 deterministic fixture commands，cwd 仅允许 `fixture://workspace`、env 必须为空对象，并通过独立 SQLite 保存 session/process/history/audit；SSE 支持 heartbeat、`from=seq` replay 和 bounded backpressure，WebSocket 支持 masked frames、ping/close 和 runtime cleanup。Node 不提供任意 shell、PTY 或 child process，真实 `/api/terminal/*`、`/api/agent-cli/*`、IvyeaAgent/Hermes CLI 继续由 FastAPI sidecar 提供，`/v1` 未迁移 CLI 明确返回 `sidecar_required`。
Phase 19 的 media/export slice 只保留 Node 能安全等价验证的能力：`media_exports.sqlite3`、opaque IDs、owner/tenant/session 隔离、realpath/symlink 防护、配额/速率/TTL、Range 下载、文本和图片头 metadata，以及 CSV/JSON/Markdown/HTML 导出。XLSX/PDF/PPTX/PSD、复杂 Office/ffmpeg/thumbnail/Chrome 和真实 desktop/Windows update 仍是 `sidecar_required`/unsupported；desktop facade 只做 plan-only capabilities/status，不能执行 shell、PowerShell、浏览器或 child process。Amazon/LingXing/ERP 仍是 fixture-only read，Feishu/SIF/真实 transport 继续 delegation；SellerSprite 和 Listing publish 安全合同保持关闭，`complete=false`。

前后端按板块拆分，路由、服务、页面一一对应，新增一个板块就是加一组这三样再挂到导航上。
目录结构与开发约定见 [`AGENTS.md`](AGENTS.md) 和 [`CONTRIBUTING.md`](CONTRIBUTING.md)。

---

## 商业合作

需要以下服务，可以联系作者：

- **私有化部署**：装到你公司的服务器或电脑上，接通领星，配好团队账号和权限
- **定制开发**：对接你们自己的 ERP 和数据源，定制报表、流程和板块
- **二次开发支持**：你们自己的技术团队改代码时，提供架构讲解和问题排查

联系方式：关注下方公众号，留言「商业合作」，写明需求和现有环境。

---

## 交流与反馈

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/assets/wechat-group-qr.png" alt="Ivyea 微信交流群二维码" width="260" />
      <br />
      <strong>微信群：Ivyea 的精神股东们</strong>
      <br />
      <sub>用户互助、交流运营经验、提改进建议</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/assets/wechat-official-account-qr.jpg" alt="Ivyea 公众号二维码" width="200" />
      <br />
      <strong>公众号</strong>
      <br />
      <sub>群二维码失效时，关注后获取最新版</sub>
    </td>
  </tr>
</table>

**提问和报 Bug**：先查 [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) 和已有
[Issue](https://github.com/Hector-xue/IvyeaOps/issues)；还没解决就提 Issue，附上**诊断包**（系统配置页一键导出，不含密钥和店铺数据）、复现步骤和版本号。
这是个人维护的项目，Issue 会在有精力时处理，不承诺响应时间；需要一对一远程协助请走上面的商业合作。

---

## 安全须知

- `server/.env`、`data/` 已加入 gitignore，**切勿提交**；备份时别漏 `data/.master.key`（配置里的密钥靠它解密）。
- 管理员账号约等于机器权限（内置终端可访问全盘），请谨慎分配。
- 威胁模型和漏洞报告方式见 [SECURITY.md](SECURITY.md)。

---

## 致谢

- CloudCLI UI (https://github.com/siteboon/claudecodeui) —— 「外部智能体」板块移植自该项目（AGPL-3.0）。本项目对其做了修改，并非 CloudCLI UI 原版。
- [Hermes Agent](https://github.com/NousResearch/hermes-agent)（NousResearch）—— 可选的外部智能体，作为独立程序调用，未内置其源码。
- FastAPI · React · Vite · xterm.js 等开源项目。

## 许可证

[AGPL-3.0](LICENSE)。可自由使用、修改、自托管；若修改后作为网络服务提供给他人使用，须向这些用户提供对应源码（第 13 条）。
版本变更见 [CHANGELOG.md](CHANGELOG.md)。

---

## ☕ 请作者喝杯咖啡

觉得好用的话，点个 Star 就是很大的支持；也欢迎请作者喝杯咖啡。

<p align="center">
  <img src="docs/assets/wechat-pay-qr.png" alt="微信收款码" width="240" />
</p>
