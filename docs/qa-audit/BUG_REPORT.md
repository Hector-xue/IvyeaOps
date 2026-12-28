# 问题与复现索引

被测基线为 2026-12-25 的 d414300。按一个可独立修复的原因计一项，多个数据样本失败可指向同一原因。严重度衡量已证实的影响。下列所有编号均保留，复现后的修复需另获授权。测试现场只有虚构商品和临时数据库，未推断线上发生相同损失。

## 分项记录

以下链接是本报告的组成部分，逐项列出入口、场景、环境、预期与实测、文件位置、影响、历史对照、建议、风险及回归用例。

- [经营数据 DAT-01 至 DAT-11](metrics/bugs.md) 涵盖店铺归属、币种、异常数值、Buybox 排序、升序导出、库存范围、舍入误差、缺失利润、工具诊断、混币、隐藏筛选。9 项 P1、2 项 P2。
- [工具 AT-B01 至 AT-B03](tools/bugs.md) 涵盖六项工具必填参数、Listing 非法建档及共享记忆的成功标志。3 项 P2。
- [浏览器 UI-01 至 UI-03](ui/bugs.md) 涵盖默认引导状态、固定广告周期和预构建包的图标断言。3 项 P3，限定为验证台或验收脚本缺陷。

下列复现使用 Linux x86_64、独立 HOME、无外部凭据。FLOW 使用 Python 3.9.25 FastAPI TestClient、从 v1.14.1 初始化的临时 SQLite 和测试管理员。执行 [journey.py](checks/journey.py) 时传入旧版副本，操作顺序及清理见 [运行说明](README.md)。

## HIST-01 · P0 · 打法报告历史静默覆盖

- **复现及影响**　[FLOW-COLLISION](evidence/journey.json) 先清空临时用户的历史，连续 POST 两次 /api/playbook/history。使用相同 ts=1700000000000，id 置空，mode 为 keyword，站点 US，query 和 report 第一次为 desk lamp，第二次为 book shelf。两次写入均成功，同用户 GET 列表只剩 book shelf。预期两份都能打开。只有时间戳冲突时触发，明确传入相同 ID 更新已有报告另有正常对照。按已落盘内容被另一条不同内容替换定为数据丢失，发生频率未知。
- **根因及回归归属**　server/app/routers/playbook.py 第 21–48 行默认接受空 ID，server/app/services/playbook_report.py 第 88–106 行先取非空的时间戳字符串作为 ID，再 INSERT OR REPLACE。client/src/pages/workbench/Playbook.tsx 第 384–395 行也使用时间戳。对比 v1.14.1，近期只改了该页面的历史提示，关键写入代码未变。旧版未独立复现此冲突。
- **建议与风险**　持久 ID 与时间分离。新建分配唯一 ID，重试保留幂等键，更新须指向已有记录。保留老时间戳 ID 的读取、删除和引用。直接给所有重试换新 ID 会产生重复，回归同时执行 FLOW-HISTORY、FLOW-COLLISION、并发同用户写入和跨用户同键。

## IMG-01 · P1 · Python 3.9 无法导入 Codex 生图实现

- **复现及影响**　在支持矩阵的 Python 3.9.25 进入 server 执行 python3 -m pytest tests/test_image_native.py。预期完成收集并执行 4 项。实际导入失败，默认整套 tests 也在收集时退出 2。Python 3.12.16 同文件 4 项通过。[日志](evidence/run.txt)。确认影响此后端的生图能力检查与调用、3.9 发布验收，未证实普通聊天或所有后端无法启动。
- **根因及回归归属**　server/app/services/agent_backends/codex_images.py 第 5、82 行使用 3.9 不提供的 contextlib.aclosing。codex.py 第 204、212 行按需导入。测试第 13 行直接加载。v1.14.1 无此文件，新实现由 0e23d06 引入，确认近期回归。
- **建议与风险**　保持已支持的解释器，补等价的异步关闭逻辑，确保正常、取消、异常路径均只清理一次。需防子进程遗留、吞掉取消。回归用 test_image_native.py、两个 Python 版本整套收集、能力查询及断流取消。

## SCH-01 · P2 · 修改计划任务可保存全空格指令

- **复现及影响**　[FLOW-BLANK](evidence/journey.json) 使用 prompt=check 建立有效任务，PATCH /api/schedules/{task_id} 把 prompt 改为三个空格并读回。预期拒绝并保留原指令。实际 200，存储值为三个空格。已证实可保存无效计划，未等待其实际触发，不能推断执行费用。
- **根因及回归归属**　server/app/routers/schedules.py 第 27–30 行更新只设长度上限。server/app/services/schedules.py 第 230–269 行新建先清理再判空，更新直接合并入库。近期差异只在每日备份逻辑，核心代码已存在。
- **建议与风险**　与新建共用清理和字段规则，区分未提供与空值。不可阻断已有异常任务的停用或修复。保留 FLOW-BLANK、FLOW-SCHEDULE，补空名、部分更新、旧记录停用和并发编辑。

## SPEC-01 · P3 · 兼容插件接口生成重复 OpenAPI 标识

- **复现及影响**　QA-OPENAPI。在 Linux 3.9 执行上述流程或生成 app.openapi()，预期每个方法有唯一 operationId。实际出现 Duplicate Operation ID plugin_unsupported… 警告，可能干扰按标识生成的客户端。[实测摘要](evidence/run.txt)。没有观察到五种 HTTP 方法相互误派。
- **根因及回归归属**　server/app/agents/routers/plugins.py 第 26 行将 GET、POST、PUT、PATCH、DELETE 合并声明，五项共用同一视图。v1.14.1 已有。明确不支持的第三方插件安装本身不计缺陷。
- **建议与风险**　让不同方法拥有唯一稳定 ID，保留空列表、501 和错误正文。避免既有客户端命名变化。回归生成完整 Schema，断言所有操作标识唯一并验证五种响应。

## DEP-01 · P1 · 前端锁文件命中高危及严重公告

- **复现及影响**　QA-NPM。在基线 client 目录以 Node 22 执行 npm audit --audit-level=high --json。预期没有高危及以上，实际退出 1，12 high、1 critical、11 moderate、6 low。详见[包和公告](evidence/dependencies.json)。Vite 5.4.21 属构建与开发工具，开发服务暴露条件有别于静态发布包。没有证据表明线上已受影响。
- **原因及回归归属**　client/package.json 与 package-lock.json 的版本选择包含当前公告命中版本及传递依赖。未按过去的公告时间重放，不归因于最近提交。
- **建议与风险**　按直接依赖升级，在临时工作区验证公共源 npm ci、类型、验证台、预构建包、静态资源缓存和升级。避免强制全量升级造成插件与打包行为变化。回归 QA-NPM、QA-TYPE、QA-BUILD、LIVE 系列。

## DEP-02 · P1 · 后端安装解析版本命中安全公告

- **复现及影响**　QA-PIP。在独立 Linux 3.12.16 环境按 server/requirements.txt 安装，固定本次解析的 [57 个版本](evidence/python.lock) 再执行 pip-audit。预期无命中，退出 1，Pillow 1、psd-tools 2、Starlette 5 个不同公告号。14 条原始记录去重后 8 个。影响候选依赖和安装验收，未验证应用可达性。
- **原因及回归归属**　server/requirements.txt 直接指定的图像库和间接解析出的 ASGI 依赖。未比较旧环境解析结果，来源待定。[清单](evidence/dependencies.json)。
- **建议与风险**　分开验证兼容修订版本，保留 3.9 可安装性及 FastAPI 兼容范围。慎防图像输出、分层文件、上传及中间件行为变化。回归 QA-PIP、文件读写、登录、流式传输和多平台安装。

## AUD-01 · P2 · 首次模型设置迁移缺审计记录

- **复现与范围**　Linux Python 3.12.16，独立 HOME 和空白 SQLite。从仓库根运行 python docs/qa-audit/checks/startup.py 新输出目录。首次启动读 models_migrated 和 settings/save 流水，再正常保存一次 bi_currency，重启后核对两类流水。只验证空白环境的首次迁移，未证明日常用户修改全部失去审计。
- **预期及实际**　每次设置落盘都记一条键名，重启不重复。迁移标志已写，流水为 0，随后正常保存流水为 1，重启仍是 0 和 1。日志提示 no such table: audit_log。[当前结果](evidence/startup.json) 和 [v1.14.1 对照](evidence/startup-v1.14.1.json) 一致，两次都以 1 退出。确认为既有问题。
- **根因**　server/app/main.py 第 91–92 行先执行 settings_migrate.run()，第 271 行才调用 audit.init_db()。core/settings_migrate.py 第 60–67 行写迁移标志，core/hub_settings.py 第 410–430 行写盘后尝试记录。core/audit.py 第 122–131 行捕获写入异常。迁移标志已成功保存，下一次启动直接跳过，不补录。
- **建议、风险与回归**　让审计库在首次迁移前就绪，或明确记录一次无敏感值的迁移事件。避免因审计库暂不可用阻断启动，也不能生成重复或伪造的历史流水。保留 QA-STARTUP，追加旧配置真实迁移、损坏审计库、只读文件系统和重启幂等性验证。

## SUS-01 · 疑似 P2 · Cursor 模型默认配置

- **复现及影响**　QA-CONTRACT。在 Linux 运行 checks/client.cjs 与 gate.py contracts，client/src/agents/components/chat/hooks/useChatProviderState.ts 第 401–421 行按 provider=cursor 请求配置。静态拼出的 GET /api/agents/cursor/config 无同方法声明。预期如支持此入口，应能回填默认模型。实际只确认模板无法匹配。[对照表](evidence/contracts.csv)。
- **待证原因及归属**　可能是遗留路径或动态转发。近期文件无对应修改。尚未证明可通过当前产品选择该 provider 并发起请求。复验时在无本地偏好的全新会话选择 Cursor，观测最终 URL、响应、错误提示和模型状态。确认后统一适配器，避免改变其他 provider 的配置顺序。静态契约失败保留，不计入确认 Bug。
