## AT-B01 · P2 · 已确认 · 任务台向模型声明的参数与执行器不一致

- **问题与影响**　市场数据采集、市场报告、打法报告、生成图片、查询图片、展示图片六个公开工具接受空参数通过 Schema 校验，进入实际执行器后全部失败。依赖声明生成调用的模型需要额外回合补参。没有证据表明所有模型都会漏传参数。
- **环境与复现**　Linux Python 3.9，Ops `d414300`，空白临时配置。运行 `python3 -B docs/qa-audit/tools/probe.py --out /tmp/ivyea-tools`。从管理员工具目录取这六项声明，逐个以 Draft 2020-12 检查空对象，再向 `call_tool` 传空对象。均在本地缺参处终止，无真实采集或作图。
- **预期与实际**　前三项要求 query，后三项依次要求 prompt、task_id、path。应当在工具清单标明必填。实际六项 `required=[]`，执行器均报 `tool_error` 并明确指出缺少该参数。证据为 `tools/results.json` 中六个 `AT-FLOW-schema-*`。
- **原因与定位**　`server/app/services/ivyea_ops_tools.py:159–160` 的 `_obj` 固定将必填项置空，225–252、271–312、344–348 行的处理器逐项强制检查。IvyeaAgent 的 `ops_bridge.py:102–117` 按此数组渲染星号。对照 v1.14.1 的同一函数及六处检查，代码已存在，未在旧版再次执行。
- **修复与风险**　为每个旧工具显式传入必填数组，让缺参在执行前得到一致的参数错误。避免将存在有效默认值或允许多种入参组合的字段一并提升为必填。回归时保留六个缺参用例，并补已授权测试服务中的有效参数正例及旧协议的发现结果。

## AT-B02 · P2 · 已确认 · Listing 新建工具允许写入无法对应商品的项目

- **问题与影响**　兼容工具允许漏填 ASIN，新工具允许只含感叹号的 ASIN。列表持久保存空白或非法商品标识，可能影响后续采集、查找和项目切换。未观察到真实上架或外部写入。
- **环境与复现**　同 AT-B01，使用临时 SQLite 和自动放行的测试身份。先用两个工具各创建一个测试 ASIN 的德国站点项目并回读详情。再给旧名 `listing_create_project` 传空对象，给 `listing.create_project` 先传空字符串，再传 `!`。每一步重查 `listing.projects`。
- **预期与实际**　按 ASIN 建项目时应拒绝缺失或明显无效的标识，不新增行。实际列表从 2 变为 3 行，旧名返回成功并保存空 ASIN。新名接受空字符串时返回 422、保持 3 行，随后接受感叹号并保存第 4 行。证据为 `tools/results.json` 的 `AT-FLOW-listing_create_project-blank`、`AT-FLOW-listing.create_project-blank`、`AT-FLOW-listing.create_project-punctuation` 和同前缀正例。
- **原因与定位**　`server/app/services/ivyea_ops_tools.py:411–417` 将缺失值折为 `""`。路由 `server/app/routers/listing/projects.py:24–26` 与旧工具共用 `server/app/services/listing/projects.py:28–32,59–72`，只验字符串类型并直接保存。前端 `client/src/pages/workbench/listing/ProjectRail.tsx:61,84` 仅拦空白。v1.14.1 到本次目标提交的关键入库和旧工具代码无变化，未复跑旧版。
- **修复与风险**　按 ASIN 新建时集中校验去空格后的 10 位字母数字标识，新旧工具及 API 共用。若需要手工录入无 ASIN 的商品，另给明确的项目模式，避免破坏既有草稿和手动填写入口。保留上述五个回归用例，再测历史项目读取、大小写、前后空格及跨站点。

## AT-B03 · P2 · 已确认 · 共享 MCP 将读取不存在的记忆标为成功

- **问题与影响**　IvyeaAgent 已报告查无该条记忆，Ops 对 MCP 调用者却返回成功标志。只检查 MCP 错误字段的上游无法区分读到正文与查无结果。正文 JSON 仍保留失败信息，本轮未观测到真实模型据此编造答案。
- **环境与复现**　Linux Python 3.9，Ops `d414300` 与 IvyeaAgent 1.17.1，临时用户目录。按 AT-B01 命令执行 `memory_contract`，用临时令牌先走 `ivyea_memory_save`、`ivyea_memory_search` 及 `ivyea_memory_get` 读回已存条目，然后读取不存在的 `absent-qa`。传输使用内存字节流，Ops MCP 服务和 Agent HTTP 处理器、记忆读写与响应解码均为业务实现。
- **预期与实际**　获取成功应返回正文，未找到时应在 MCP 层明确失败。正例写入、查询、读回一致。反例 `ok=false`、`error=not_found`，外层 `isError=false`。详见 `tools/results.json` 中 `AT-FLOW-memory` 与 `AT-FLOW-memory-not-found`。
- **原因与定位**　Agent `ivyea_agent/service.py:2352–2356,3073–3075` 用 HTTP 200 包裹业务失败。Ops `server/app/services/shared_layer/tools.py:124–130,308–326` 直接返回业务对象，只把抛出的异常标为错误，未检查内层 ok。该文件在 v1.14.1 到当前提交无变化，旧版组合未实际重跑。
- **修复与风险**　优先在共享记忆适配器将明确的业务失败映射为工具错误，同时保留可读原因。避免统一把工具的空列表和部分数据误判为失败。保留上述正反例，并覆盖重复写入、只读令牌、读服务不可达与搜索无匹配。
