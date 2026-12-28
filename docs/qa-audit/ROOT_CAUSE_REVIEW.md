# 第二阶段问题复核

**发布结论仍为 NO-GO。** [首轮台账](BUG_REPORT.md) 的 24 项确认问题和 1 项疑似问题全部保留。本轮建议把 AT-B03 从 P2 调至 P1。首轮确认数为 P0 1、P1 12、P2 7、P3 4、P4 0。按建议排序则为 P0 1、P1 13、P2 6、P3 4、P4 0，另有疑似 P2 1 项。等级调整不改变首轮原始测量和覆盖率。本轮补测确认市场调研另一路同类丢失，作为 HIST-01-M 子项单独验收，按历史主键冲突的根因合并计数。未实施业务修复。

## 复核方法与证据边界

- 对照上次正式标签 v1.14.1（345be12）和首轮业务基线 d414300。使用首轮留存结果、源文件和两个版本间的净差异。下文行号按 d414300，路径分别从仓库根、`server/app/`（routers、services、core、agents）或 `client/src/`（pages、api、components）起算。[基线与环境](evidence/run.txt) 包含 Linux、Python 3.9.25 与 3.12.16、Agent 1.17.1、Node 22、Chrome 147。复核没有重跑全套、读取生产数据、调用外部业务服务或验证线上部署版本。
- **双版复现**表示两版留有同类错误输出。**两份记录**表示两份本地运行结果一致，不能当作两次托管 CI 通过。**单轮**表示只有一个有效测量批次，确定输入能解释差异，修复前仍要在干净环境独立再次复现。**旧码**只证明关键实现已存在。版本间外部配置、真实发生率、损失金额均未知。安装扫描结果受公告库与依赖解析时间影响。
- 复现入口见[运行说明](README.md)。每项均列现有回归入口或定位检查。现有证据不足以自动验收的部分在[分批方案](FIX_PLAN.md)列为新增断言。建议用相同输入、独立空库、两个独立进程重复，核对持久化状态和响应。并发测试用屏障或冻结时钟控制顺序，再打乱执行顺序。单次偶然通过不能销项。

## 一、历史完整性与可追溯性

[基本流程](checks/journey.py) 第 253–279 行可对照[首轮结果](evidence/journey.json)和[本地门禁结果](evidence/ci-journey.json)。旧版在该流程中只用于种入迁移数据。

|编号与级别|复现稳定性及历史|已核实的原因与入口|下游影响和修复风险|
|---|---|---|---|
|HIST-01 P0|两份 FLOW-COLLISION 均失败。相同用户、空 ID、同一毫秒顺序提交两个不同主题，均成功，读回只剩 book shelf。FLOW-HISTORY 同 ID 同正文重复、删除通过。双版直接重放均复现，详见下表。|routers/playbook.py:24–49 允许空 ID。services/playbook_report.py:40–54,77–108 每用户库以 id 为主键，空值优先采用非空时间字符串，替换已有行。pages/workbench/Playbook.tsx:383–395 也用时间做显式 ID，api/playbook.ts:23–30 未读取服务端分配的 ID。|可能覆盖同用户报告、影响重开及引用。服务层双线程同样丢失，不同用户同键对照未混写。单改服务端空值会漏掉前端显式同键，单改为每次新 ID 又会重复保存重试。|
|AUD-01 P2|双版 QA-STARTUP，见[当前](evidence/startup.json)及[旧版](evidence/startup-v1.14.1.json)。首次标志已写，迁移事件 0，普通保存 1，重启仍为 0 和 1。|main.py:91–92,271 先迁移再初始化审计表。core/settings_migrate.py:60–67、core/hub_settings.py:410–430 已保存标志。core/audit.py:122–131 捕获缺表异常。|首次配置变更追踪中断，普通保存对照成功。调整初始化顺序要防止重复记账、记录敏感值或引发启动中断。|

**HIST-01 边界。** 服务默认保留 60 行，按 ts 倒序，连接为自动提交。测试只有两行，已排除容量淘汰。第 61 行的保留顺序、并发写入与淘汰是否原子、删后迟到重试、网络错误时本地列表是否与数据库一致，需要另测。常规生成分支在 services/playbook_report.py:173–176 显式传 UUID，统一引擎分支第 137–144 行写入 insight_jobs，不能将本次丢失推及所有 Agent 生成。

### HIST-01 与 HIST-01-M 双版本离线复现

**HIST-01-M 市场调研历史，P0。** 另一份独立实现 services/market_research.py:38–59,76–107 同样以时间戳作为回退主键，并使用替换写入。routers/market.py:23–46 接受空 ID。pages/workbench/Market.tsx:392–399 也传时间戳 ID。两版服务均确认会在相同用户、不同主题、同毫秒时回执两次成功却只保留一条。影响本地市场报告重开及引用，不能据此断言所有研究引擎、真实用户或外部数据受到损失。只修打法报告不会改变市场调研的独立实现。两入口需分别保留旧历史及重试兼容，禁止恢复时用整库覆盖后续报告。

[离线脚本](history_probe.py)在 Linux、Python 3.9.25、SQLite 3.34.1 运行。仅从本地 Git 读取两个提交的 server/app 下 Python 源码。每版使用独立进程和空目录，每次试验新建独立用户库。直接使用原版 HistoryEntryIn、add_history、get_history、实际服务与 SQLite，使用虚构请求用户上下文，未经过 HTTP 鉴权、浏览器和外部生成。线程在建表后用屏障同时开始保存，写入完成后通过新连接交叉核对 ID、主题、正文、时间、行数和 quick_check。固定输入时间戳 1700000000000。线程实际调度顺序可变。

|试验模式及业务预期|v1.14.1 打法|v1.14.1 市场|d414300 打法|d414300 市场|
|---|---|---|---|---|
|same_ms_serial　空 ID、相同时间依次新建两份，应保留两份|失败 3/3|失败 3/3|失败 3/3|失败 3/3|
|same_ms_concurrent　空 ID、相同时间并发新建，应保留两份|失败 3/3|失败 3/3|失败 3/3|失败 3/3|
|browser_timestamp_collision　按页面格式以同一时间串作 ID，新建不同正文不得均成功却丢一份|失败 3/3|失败 3/3|失败 3/3|失败 3/3|
|different_ms　空 ID，时间相差 1 ms，应保留两份|通过 3/3|通过 3/3|通过 3/3|通过 3/3|
|different_ids　并发同时间不同显式 ID，应保留两份|通过 3/3|通过 3/3|通过 3/3|通过 3/3|
|identical_retry　并发同 ID 同正文重放，应只留一份|通过 3/3|通过 3/3|通过 3/3|通过 3/3|
|different_users　两个用户并发同 ID，各自只见自己的一份|通过 3/3|通过 3/3|通过 3/3|通过 3/3|

[逐次证据](history-results.json)中每个版本 42 次，24 次通过、18 次失败。合计 84 次，48 次通过、36 次失败。失败时两次返回的 ID 都是时间串，串行总剩 book shelf，并发可能剩任一条。数据库完整性检查和业务读回一致，确认丢失发生在逻辑写入，不能靠 SQLite 完整性检查发现。另一次本地运行得到相同的各场景状态和原因，未重复计数。这里的 84 次是同一组 7 种场景在双版双入口下各重复 3 次，未并入首轮用例总数，也不能用来估算线上发生率。

复现时在已安装后端依赖并持有两个版本本地对象的 Linux 隔离副本根目录执行。脚本拒绝覆盖输出，临时用户库和代码随进程清理。

```bash
out=$(mktemp -d)
TMPDIR="$out" python3 -IB docs/qa-audit/history_probe.py --out "$out/history-results.json"
```

两版原样运行返回 1，须同时核对 JSON 完整记录，环境或导入异常不能算业务复现。修复后加 `--ref HEAD` 只验已提交的候选版本，并另选新输出文件。此脚本对两个成功回执要求都能读回。若显式冲突改为可见拒绝，另须验证冲突状态、旧文保留和前端重试后两份均可读，不能把未处理异常视为通过。

## 二、经营数据、统计范围与下游解释

以下 DAT 编号对应[实测输入与断言](metrics/test_metrics.py)、[浏览器联测](metrics/browser_metrics.py)、[现版记录](metrics/cases.json)与[旧版重放](metrics/base.json)。十个旧版失败样本对应九个不同根因。旧版部分接口没有质量字段，双版结论限定于相同错误值。严格区分已有数值偏差、当前版本新增的完整性标记以及新增的触发路径。下表中的 bi、data_gateway 文件均位于 server/app/services。

|编号与级别|复现稳定性及历史|已核实的原因与入口|下游影响和修复风险|
|---|---|---|---|
|DAT-01 P1|双版 DATA-006-sid。请求店 1，回包嵌套店 2，120.25 写给 1，现版报 complete。|bi/source.py:47–60,108–122 只取首个 ASIN，丢掉其 sid。bi/warehouse.py:112–130 按请求归属入库。|污染店铺汇总、排行、同步健康与工具。样本是模拟异常回包，无真实跨账号读取证据。只验首行或全局唯一 sid 仍会错配。|
|DAT-02 P1|双版 DATA-006-currency。空币种金额 120.25 归 USD，现版报 complete。|bi/source.py:117 允许空币种，bi/warehouse.py:112–130 写请求币种。|影响跨期、利润、广告费率及导出。未证明实际汇率错误。须区分供应方明确担保的统一折算和无证据推断。|
|DAT-03 P1|双版 DATA-006-spend、DATA-006-orders。字符串 NaN 使花费和 ACOS 均为 0，订单项 −2.5 进入结果。|bi/source.py:29–36,59–62,117 将非法和缺失求和列折零，计数沿用浮点。bi/warehouse.py:23–30,40–50 求和列非空且默认 0。|影响 ACOS、客单价与转化。入库后难区分真实零与此前默认零。统一拒绝负数会误拒负利润、冲销和退款金额。|
|DAT-04 P2|双版 DATA-009。现版另有 DATA-023 [实图](metrics/buybox.png)，已发 buy_box 降序，80% 排 95% 前。|pages/workbench/bi/BiPage.tsx:461,519,537 和 biShared.tsx:185–197 允许点击。bi/query.py:33–39,280,339 白名单漏项，退回销售额。|排行和首屏样本失真。要同步处理缺值、并列和分页，排序修复不能改变加权口径。|
|DAT-05 P2|双版 DATA-010。表格升序 B、A，导出 A、B。|api/bi.ts:137–147、routers/bi.py:122–144 与 bi/query.py:399–404 都未将表格方向传到底。|人工核对和二次分析顺序错位，未证明金额丢失。须兼容旧请求缺省降序及导出全量。|
|DAT-06 P1|双版 DATA-011。仅选子体 A 时销售额为 120.25，可售仍为 24，预期 18。|bi/query.py:247–274,285–291,308 在期间合计应用过滤，库存时点查询包含同父子体 B 的 6。|影响补货和父体判断。库存不可跨日累加，也不可用其他店或另一子体补缺。|
|DAT-07 P1|双版 DATA-012。3,000 个等额商品，10% 到 11.2%，两项归因均为 0。|bi/diagnose.py:49–63,109–111 每行 0.0004 个百分点先舍到三位，再求总和。|工具和摘要对变动解释失真。只提高展示位数不能保证大批量加总，排序也要使用未舍入值。|
|DAT-08 P1|双版 DATA-015。销售 100 和 300，毛利 20 和缺失，现版展示 20 / 400 = 5% 并称完整。|data_gateway/performance_grid.py:206–213 留空。bi/query.py:139–185,366–379 求和忽略 NULL，日期和店铺覆盖不能代表字段齐全。|利润率、趋势、建议及 CSV 可能低估或高估。不能删掉缺毛利商品的已知销售，也不能把全局部分缺失扩散成全部字段无效。|
|DAT-09 P1|单轮 DATA-016。两期毛利均缺，面板为 null，bi_margin_diagnosis 输出 0% 到 0%。旧版无相同网页工具入口。|bi/diagnose.py:38–48,77–83 把空毛利按零计算。新增 data_gateway/store_scope.py:51–67、services/ivyea_ops_tools.py:605–607 接入网页，已有算法新增触发路径。|工具业务结果错误，即使传输成功仍会误导。未验证模型会引用错误结论。须区分两期确实无该商品、毛利为零与有销售但缺毛利。|
|DAT-10 P1|双版 DATA-019 同店无站点及币种，美元和欧元合为销售 150、毛利 40。现版 DATA-025 上传 CSV，花费 30、广告销售 150、ACOS 20%，未标混币，无报错。|data_gateway/store_fields.py:216–240,297–309 清除符号，缺站点时无币种。store_boards.py:24–39,98–130,136–155,208–222 在同一空币种聚合。services/store_insights_service.py:371 以有店铺判断完整。|结算、广告、工单依据均需复核。符号可能多义，单按符号或站点猜货币也会错。旧版未单测上传。|
|DAT-11 P1|单轮 DATA-024 [实图](metrics/store-filter.png)。查 A 再切店铺，搜索框隐藏，请求仍含 q，显示 120.25，预期 200。旧码，未用旧包复测。|pages/workbench/bi/BiPage.tsx:529–533,552–563 切维度保留延迟搜索值，并继续用它发请求。|店铺总量被无提示缩小。须防旧响应覆盖新筛选，保留仍有效的时间、店铺和来源选择。|

### 用 Amazon 官方定义复核关键口径

[首轮复算](DATA_ACCURACY_REPORT.md) 的金额与比例通过只覆盖构造输入。Amazon 公开字段用于对照业务概念，不能证明第三方提供方的同名字段等价，也未核验真实订单、广告归因或结算账本。要求按本地 d414300 的 docs/decisions/0116-store-scope-and-data-health.md记载来源、授权、站点、店铺、自然日、币种、归因窗口、数据版本和完整性。

|项目|官方对照与本系统证据|修复前需要确定的边界|
|---|---|---|
|订单、订单项、件数|[Amazon 销售与流量报表定义](https://github.com/amzn/selling-partner-api-models/blob/main/schemas/reports/sellerSalesAndTrafficReport.json#L954-L979) 明确区分订单、订单项和件数。单个订单买 A 两件、B 三件，三项分别为 1、2、5。bi/query.py:155–156 以 order_items 算客单价及转化。|DATA-001 的 5 个 order_items 和 7 件只证明 200 / 5 = 40、5 / 100 = 5%。若上游按项计数，不能据此声称有 5 张唯一订单。增加跨 ASIN 同单明细及订单级对照。|
|Sessions、PV、Buybox|[Amazon 流量字段](https://github.com/amzn/selling-partner-api-models/blob/main/schemas/reports/sellerSalesAndTrafficReport.json#L1168-L1239) 按页面浏览量描述 Buybox。bi/query.py:166,180–182 与 pages/workbench/bi/biShared.tsx:23 显式按 Sessions 加权，样本为 83%。|83% 只是在该权重下吻合。补充同组 PV 20、80 与 Sessions 80、20 的对照，按 PV 则为 92%。商品访问会话累计不可直接当去重访客，7 件 / 100 会话的 7% 也不同于 5%。|
|广告指标|[Amazon Ads 指标指南](https://advertising.amazon.com/library/guides/basics-of-success-understanding-amazon-advertising) 和 [Ads 常见问题](https://advertising.amazon.com/resources/faq) 对照 ACOS、CPC、CTR，[广告报表定义](https://advertising.amazon.com/help/G3HEFZYWZF84NPS9) 对照 ROAS，[TACOS 指南](https://advertising.amazon.com/library/guides/backlist-books-advertising-strategy) 使用全部销售额。|DATA-001 花费 20、归因销售 80、总销售 200，ACOS 25%、ROAS 4 倍、TACoS 10%。40 点击 / 2,000 展示得到 CTR 2%，CPC 0.5。先合金额与计数再相除，同币且同范围。零分母保留不可计算。|
|广告转化|[Amazon Attribution 点击购买率](https://advertising.amazon.com/help/GCJNVSR57T9BHPVJ) 有特定点击归因窗口。DATA-020 的 5 个广告订单 / 25 点击为 20%。|补核归因事件、投放类型、购买与件数、点击或浏览归因、归因滞后及回补时间。不得把一个报表的 14 日规则套给其他产品。|
|退款、退货与负订单|[Amazon 退款字段](https://github.com/amzn/selling-partner-api-models/blob/main/schemas/reports/sellerSalesAndTrafficReport.json#L1010-L1023) 单列退款件数。bi/query.py:165,392 取 return_count / volume。DATA-001 为 1 / 7，另有 return_goods_count 为 2。|标清订单数、退款事件、退款件数、退货实物件数、退款金额及日期。1 / 7 未证明退货率、退单率或官方同名指标。−2.5 不可作为件数或订单项。负整笔先查交易类型，毛计数非负整数，退款、取消、冲正、净额按源契约独立核算。|
|销售额与利润|[Amazon 销售与流量报表](https://developer-docs.amazon.com/sp-api/docs/report-type-values-analytics) 与结算明细用途不同。bi/query.py:163–164 订单估算毛利 20 / 200，结算毛利 8 / 200。|核对订单日与结算日、未分摊费用、促销、退款、税费、广告费是否已扣、汇率日期及回补。10% 和 4% 各自成立，不可混作已实现净利润。|

**输入与质量约束。** 真零要有明确来源，参与统计。缺列、空格、空单元格和占位符保留缺失原因。无适用字段标为不适用。未知归属、未知币种、未知分母不得用于跨组归并。有格式错误、非有限值、非法计数、冲突标识时隔离或拒收并保留上次可用快照。展示旧快照必须标日期和失败状态。部分覆盖需同时给出已知数、覆盖范围及受影响字段，依赖不完整分子的比率和归因停止。旧库已写为零或已去符号的字段无法自动还原。未经独立源报表核对，不能用更新后的代码倒推旧值。

## 三、Agent、MCP、Skills 与任务反馈

[工具实测](tools/results.json)采用临时数据库和业务处理器，模型自主选参、真实模型理解、对外写入及真实消息发送均未验证。[工具探针](tools/probe.py)使用内存传输完成记忆服务往返。不能仅凭某个处理器复现就认定整个注册表都会失败。

|编号与级别|复现稳定性及历史|已核实的原因与入口|下游影响和修复风险|
|---|---|---|---|
|AT-B01 P2|单轮六个 AT-FLOW-schema-*，市场数据采集、市场报告、打法报告、生图、查任务、展示图片均出现空对象过 Schema 后执行报错。旧码。|services/ivyea_ops_tools.py:159–160 把 required 固定为空。第 225–252、271–312、344–348 行分别要求 query、prompt、task_id 或 path。|模型可能漏参和多次补问。错误有返回，不属于假成功。只补明确必填项，保留可替代组合与默认值。|
|AT-B02 P2|单轮 AT-FLOW-listing_create_project-blank、AT-FLOW-listing.create_project-blank、AT-FLOW-listing.create_project-punctuation。旧工具空对象使 2 行变 3，新工具空字符串 422 后感叹号使 3 行变 4。旧码。|services/ivyea_ops_tools.py:411–417 缺值转空串。routers/listing/projects.py:24–26、services/listing/projects.py:28–32,59–72 缺统一商品校验。pages/workbench/listing/ProjectRail.tsx:61,84 仅拦空白。|无有效商品标识的项目落库，影响选取及采集，未证实外部上架。需保留手工草稿及已存旧项目读取。|
|AT-B03 首轮 P2，建议 P1|单轮 AT-FLOW-memory 保存、查找、回读通过，AT-FLOW-memory-not-found 读取不存在的具体条目失败。内层 ok=false、error=not_found，MCP isError=false。Ops 旧码，未跨版复跑完整组合。|Agent ivyea_agent/service.py:2352–2356,3073–3075 以 HTTP 200 返回业务失败。services/ivyea_agent_service.py:1126–1128、services/shared_layer/tools.py:124–130,304–325 将未抛异常的结果直接打包为成功。|仅检查外层状态的上游会误判读取成功。正文保留原因，未观察模型编造、未授权写入或数据丢失。避免把正常空搜索、部分结果一律改判失败。|
|SCH-01 P2|两份 FLOW-BLANK 均为 200 且存储三个空格，FLOW-SCHEDULE 可正常停用、修改、删除。旧码。|routers/schedules.py:27–30 更新仅限长度，services/schedules.py:230–269 新建去空、更新直接合并。|任务入库成功但指令不可用，未观察实际定时触发、扣费。验证空值同时保留只更新开关及修复历史异常任务的路径。|

**AT-B03 调级依据。** [MCP 工具错误规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) 将业务执行错误通过结果中的 isError 传给调用者。此处请求读取指定记忆，处理器明确报告失败。公共协议出现相反信号，已足以影响依此决定完成、重试或继续交接的消费者。按严重逻辑缺陷建议 P1，需在解除阻断前验证跨层一致性。尚无 P0 级实际损害证据。AT-B01 的缺参会明确失败，AT-B02 限于错误建档，保留 P2。DAT-09 的数值误报已计 P1，不重复计数。共享工具、知识库、Skills 及任务链需分别验证找不到指定对象、正常无匹配、执行中、部分完成、明确失败、超时未知和取消。确认其他消费者受影响后再扩大修复范围。

## 四、运行环境、依赖与兼容契约

|编号与级别|复现稳定性及历史|已核实的原因与入口|下游影响和修复风险|
|---|---|---|---|
|IMG-01 P1|[默认收集与版本对照](evidence/run.txt) 中 3.9.25 导入报错，3.12.16 同文件 4 项通过。0e23d06 新增模块，确认新回归。|services/agent_backends/codex_images.py:5,82 使用 3.9 缺少的 aclosing。codex.py:204,212 延迟导入，server/tests/test_image_native.py:13 直接导入。|影响该生图后端和 3.9 整套收集。28 个环境问题补测通过没有消除此错误。替代实现须保留异步生成器关闭和取消传播。|
|DEP-01 P1|单次 QA-NPM 退出 1，[清单](evidence/dependencies.json) 为 12 high、1 critical、11 moderate、6 low。旧版两份依赖声明文件无净差异，未按历史公告复扫。|client/package.json:49,79,86 及 client/package-lock.json:2686,7676 等涉及直接和传递依赖。critical 在 Vite 5.4.21。|开发、构建和浏览器运行环境风险应分开。命中公告不证明线上可达。批量升级可能破坏插件、资源路径、内联和桌面打包。|
|DEP-02 P1|单次 QA-PIP 退出 1。[解析版本](evidence/python.lock)及[命中](evidence/dependencies.json)为 Pillow 1、psd-tools 2、Starlette 5 个不同公告号。声明与旧版无净差异，旧部署解析未核实。|server/requirements.txt:1,21–22 及 evidence/python.lock:13,32,34,48 对应 FastAPI 0.128.8、Pillow 13.0.0、psd-tools 1.10.2、Starlette 0.52.1。|只确认 3.12 测试依赖集合。更新要验证 3.9 安装、图像处理、ASGI、上传和事件流，不能只改历史审计锁文件。|
|SPEC-01 P3|[QA-OPENAPI 两处警告](evidence/run.txt)。旧码。|agents/routers/plugins.py:26 同一路径五种方法合并注册，共用 operationId。|可能造成客户端生成冲突。未证实方法误派。保留既有空列表及不支持操作的 501 响应。|
|SUS-01 疑似 P2|[静态契约](evidence/contracts.csv) 已补双版真实 ASGI 和旧会话离线回放。404 确认，实际默认模型回填影响仍待证。|client/src/agents/components/chat/hooks/useChatProviderState.ts:278–288,401–421 在 cursor 分支请求配置并依赖已有本地偏好，拼接为 GET /api/agents/cursor/config。|历史会话可能保留前端默认值，无证据证明新会话可选该提供方。须从真实可选入口记录最终请求及状态，不能照字符串直接加接口或删除功能。|

### SUS-01 新增证据

在 v1.14.1 和 d414300 两个全新临时库内以随机凭据实际登录并核对当前用户，再执行 GET /api/agents/cursor/config。均返回 [404](phase2/cursor/asgi.json)，不能回填模型。使用 FastAPI TestClient 进程内调用，无真实网络或 CLI。第一次探针读取已被启动流程清除的临时变量，另一次在受限环境等待超时。提前保存临时值后在隔离环境完成两版复验，以上探针失败不计入产品缺陷。

[合成历史会话](phase2/cursor/fixture.py)按现有表定义、查询与项目投影得到 cursorSessions。[Node 源码回放](phase2/cursor/reach.mjs)执行选择、恢复、Hook 和真实路径转换，浏览器 API、调度器与响应使用离线夹具。8 组中 5 组产生该 GET，包含旧会话侧栏点击、MemoryRouter 内按会话 ID 恢复及已存偏好。未模拟地址栏深链或浏览器刷新。两个新会话场景都回退至 Claude，未请求 Cursor 配置。见[逐例输出](phase2/cursor/verified.json)。这确认了历史路径契约断点，不足以确认真实界面上可选择 Cursor、旧模型是否应由此服务回填，以及用户任务是否中断。仍按疑似 P2 保留，先对完整浏览器与实际支持范围做验证。此回放是固定版本的行为记录，不能把复现 404 当成修复成功。

在隔离副本仓库根、后端依赖和 Node 22.22.2 下复验。第一条命令应当非零且留下两条已认证的 JSON 记录，只有本地持有 d414300 时才传该引用。

```bash
python3 -IB docs/qa-audit/phase2/cursor_probe.py --ref v1.14.1 --ref d414300
python3 -B docs/qa-audit/phase2/cursor/fixture.py | diff docs/qa-audit/phase2/cursor/fixture.json -
node docs/qa-audit/phase2/cursor/reach.mjs
```

## 五、浏览器验证台与界面

|编号与级别|复现稳定性及历史|已核实的原因与入口|下游影响和修复风险|
|---|---|---|---|
|UI-01 P3|原包 [UI-R023](ui/diagnostics/UI-R023-initial.json) 与 [UI-F01](ui/fixture-cases.json) 均出现 Git 配置向导。旧码。|client/harness/mockApi.ts:2666–2670 未覆盖引导状态，空对象经 client/src/agents/utils/api.js:248、components/auth/context/AuthContext.tsx:55–70 转为未完成。后者位于 client/src/agents 下。真实默认见 agents/routers/user.py:86–90。|阻挡验证台工作区覆盖。补充夹具通过只说明隔离条件有效，不能代替原包。必须保留确实需要引导的场景。|
|UI-02 P3|[UI-F02](ui/diagnostics/fixture.txt) 单轮切 7、14、30、1 天，各次请求范围不同，均显示同一 14 天。旧码。|client/harness/mockGateway.ts:141–149 固定返回期间。pages/workbench/Home.tsx:217–226、home/AdSuggestions.tsx:41,56,104 随请求和响应展示。真实时段检查见 services/data_gateway/ad_detail_grid.py:11–15,162–164。|遮蔽建议和工单周期错误。未实证生产周期错误。只改标题会留下错误期间的数据。|
|UI-03 P3|NODE-agent-settings 在 preview 退出 1，[内联内容检查](ui/diagnostics/agent-settings.txt) 与原图一致，[开发服务器](ui/extended.md) 通过。f67fa0b 新增预览模式，旧版无等价运行对照。|client/e2e/harnessServer.mjs:31–35、client/e2e/agent-settings.mjs:53–57 依赖小写文件名。components/quota/ProviderMark.tsx:17,39–45,61–66 打包后使用内联 SVG。|误报阻断剩余设置测试，未证明错误图标展示。必须验证实际图标内容和状态并保留错误图标反例。|

## 上一正式版在用时的临时风险控制

以下均为**条件建议**。优先核对实际部署版本、配套 Agent 版本、启用入口和数据来源。只有得到授权后才能核对客户报表、现场配置与备份。没有生产访问记录或生产变更，不能估算受影响用户比例。

|若满足条件|可能受影响的结果|临时控制与核查依据|
|---|---|---|
|HIST-01 含市场调研子项，同一用户有多个窗口、重试或导入相同时间戳|先前报告可能被同键替换，列表本身不足以证明从未丢失|建议错开保存，每次独立保留报告副本并刷新回读。冻结可用备份的轮换需另获授权。恢复时先在独立副本按用户、时间、内容核对，禁止覆盖新记录。|
|DAT-01、DAT-06、DAT-11 使用同步、多子体筛选或切换维度|收入、可售和店铺总量可能不在同一范围|逐来源、账号、店铺、站点、日、ASIN 核对。清空商品条件后重开店铺，库存按子体查原表。范围未核清时暂不依赖相关补货或调价建议。|
|DAT-02、DAT-03、DAT-10 数据缺币种、异常费用、负数量或跨币上传|旧库数值可能已无法反推原状态，费率及策略误导|限定单一明确币种及报表期间，逐行查原始异常与币种。暂缓由这些数字驱动的广告、预算和利润决策。不要把无标记旧零值批量重写。|
|DAT-07、DAT-08 大量 SKU 或毛利字段不齐|分解不守恒、毛利率失真|核算同口径总额及毛利覆盖率，保留估算和结算两套结果。缺失时仅采信可追溯字段，不引用归因摘要。DAT-09 仅在新增网页工具路径实证。|
|AT-B03 使用相同适配器和返回契约|未找到记忆可能被认为已读|同时核对外层、内层及目标正文标识，不据空结果继续有副作用的操作。无明确成功回执不得盲重试写入。旧版 Agent 组合未核实。|
|DEP-01、DEP-02 在用版本也落入公告范围|开发工具、服务端或打包运行依赖存在条件风险|先按锁文件、最终安装清单和交付形态分开对照公告。建议限定开发服务访问、只处理可信输入、安排兼容修订。不能从本次命中推断客户环境已受损。|

**下一步**见[六批修复、回归与回滚计划](FIX_PLAN.md)。整体回退到 v1.14.1 不能消除已复现的旧问题。对缺失历史、旧零值和混币结果的恢复或重算需单独核准和独立取证。
