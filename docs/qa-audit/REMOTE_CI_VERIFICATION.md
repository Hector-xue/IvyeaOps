# 远端 CI 实测 · 第二阶段

**禁止合并或发布。** [主审计草稿 #190](https://github.com/Hector-xue/IvyeaOps/pull/190) 基于 main 的 345be12。下述实测按提交区分。[最新的逐项检查](https://github.com/Hector-xue/IvyeaOps/pull/190/checks)和草稿正文记录更新后的运行号与结论。不得用前一提交替代新提交。

## 推送前复核

- 向前核查 v1.14.1 至 4dc7d46 的 12 个本地提交，374 条路径、516 个文件版本和 33 张图片。图像为隔离样例。检查元数据、敏感标识、外发路径和日志内容。Gitleaks 8.30.1 的 6 项匹配均是 evidence/build.json 中前端 auth 资源的内容摘要，逐项对照构建文件重新哈希。未发现应上传范围内的真实业务数据、私有凭据或用户截图。历史开发提交、个人作者信息、未脱敏原始运行输出均未带入新分支。未把扫描结论当作绝对安全证明。
- 在独立工作树将原审计目录按字节固化，保留原始来源和 [SHA-256 清单](phase2/baseline.json)。新增提交逐次复核范围、作者身份、空白差异与敏感命中。每次推送前重扫从 main 到待推 HEAD 的历史。业务代码净差异为零。测试辅助文件只涉及 client/e2e/harnessServer.mjs 和 client/vite.harness.config.ts。
- 远端默认只读 token，不能批准 PR。使用 GitHub 托管机，未发现自托管执行器或部署环境。注册的推送钩子为仓库镜像同步，第三方镜像内部行为不在可查范围。未触发已配置的部署。依赖下载、GitHub 官方接口、IvyeaAgent 公开发行版和依赖公告查询需要公共网络，不等同于全程断网。
- 非 main 分支 push 只触发 Quick，PR 触发 CI。临时分支另有两个只读演练工作流。付费评测仅定时或手动触发，未触发。Release 仅 v 开头标签或手动触发，未运行。CI 未引用业务 Secrets。读取配套版本时使用短时 GitHub 只读令牌，安装前清除。测试无生产配置挂载，隔离 HOME、临时用户库、合成样本及回环服务。未授权外部写入或付费调用。未独立取得托管机全流量审计。
- 本地主机内存约 3.5 GiB，工作期间根分区可用约 5.1–5.3 GiB，负载较高。托管机承担构建、全套后端、Windows、macOS 和浏览器。本地只做审计核对、限量临时试验和回执处理。未启动或重启生产服务，未操作生产数据库或清理其他服务文件。

## 主审计与临时检查

[快速构建 51799661055](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799661055) 成功。包含后端 lint、前端类型检查、脚本约束、审批模式和恢复会话两个 Node 测试、脚本语法和编译检查。[完整 CI 51799677490](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490) 的业务底座是 v1.14.1，审计 HEAD 为 e415def。PR 运行检出 GitHub 测试合并树。客户端预构建单独成功，原名称 client build + typecheck 被保留用于八组上游的总判定。

|必需检查名称|GitHub 结论与证据|实际核验|
|---|---|---|
|PowerShell 脚本语法门禁|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139741018)|解析仓库 PowerShell 文件，未执行安装|
|client build + typecheck|[FAILURE](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160146233780)|八组上游独立判定，实际构建见 Frontend 作业|
|ruff (后端 lint 门禁)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740884)|ruff 扫描 server 与审计检查脚本|
|server tests (macos-latest · py3.12)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740815)|pytest 通过 2212，平台延后 19，其中 Linux 已通过 19|
|server tests (ubuntu-22.04 · py3.9)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740874)|pytest 通过 2212，平台延后 19，其中 Linux 已通过 19|
|server tests (ubuntu-latest · py3.12)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740899)|pytest 通过 2212，平台延后 19，其中 Linux 已通过 19|
|server tests (windows-latest · py3.12)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139741059)|pytest 通过 2191，平台延后 40，其中 Linux 已通过 40|
|server tests (windows-latest · py3.9)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740980)|pytest 通过 2191，平台延后 40，其中 Linux 已通过 40|
|server tests · app/tests (ubuntu · py3.12)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740521)|隔离 API 套件通过 448|
|跨平台迁移 (Linux 导出 → Windows 还原)|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139740808)|构造隔离数据并导出，上传迁移文件|
|跨平台迁移 · Windows 还原|[SUCCESS](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140002779)|下载同轮文件，还原后按值核验|

## 逐组证据

|实际执行的动作|观察与判断|
|---|---|
|[前端](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160139741062)|npm ci、类型、错误显示与 Agent 约束、生产构建及上传均成功，不能单独替代交互验收|
|[契约](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140297443)|374 项请求样本通过，11 个流程中 8 项通过，FLOW-READS、FLOW-COLLISION、FLOW-BLANK 失败。另有契约、审计事件和基线差异信号。新旧版本请求范围不同，不能从旧版额外失败直接增加首轮 Bug 数|
|[指标](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140297279)|收集错误 ImportError，41 项未测且未完整收齐首轮的 43 项。browser_metrics.py 顶层导入的 business_time 在 345be12 不存在。后续测试将导入放至相应用例夹具，保留缺模块错误并继续其他指标|
|[工具](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140297268)|561 项中 60 PASS、492 PARTIAL、9 FAIL。失败集中在记忆未找到的外层反馈、六个必填参数和两条空白或标点建档。与 AT-B01、AT-B02、AT-B03 相互印证。另有 Skills pytest 6 项和严格 Linux 后端 2,231 项通过。均不代表真实付费模型或外部业务 E2E|
|[依赖](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140297264)|npm 30 条，其中低 6、中 11、高 12、严重 1。Python 去重 8 个公告 ID。核查工具退出失败。依赖解析与公告库会变化，需再核部署清单，不能据此推断生产损失|
|[浏览器](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799677490/job/160140297250)|harness 97 通过、4 失败，涉及固定仓库导航与三个登录批准续接场景。32 个 Node 脚本中 agent-settings、deep-tools-and-head、global-agent、knowledge-governance、video-attach 失败。UI 快测 89 通过、20 失败，另两个诊断夹具失败。并列套件有重叠，不相加为缺陷数|

平台五组均实际安装 v1.17.1。五组 pytest 各执行或登记 2,231 条，同一用例在不同平台重复运行不可累加。5 组共 137 个延后记录按完整测试名称摘要回查，全部在严格 Linux 取得 PASS。这不等于 Windows、macOS 的对应平台功能已通过。图形桌面应用和实体手机仍缺验收。

[11 项逐项回执](phase2/51799677490.json) 与 [11 份报告摘要](phase2/51799677490-reports.json) 记录运行 51799677490。GitHub 返回 10 SUCCESS、1 FAILURE，PR 为草稿、BLOCKED、未开启自动合并。共 17 个作业，11 个成功、6 个失败。11 份测试报告均已下载，29 个合成 PNG 中有 4 张为 harness 断言失败截图，已校验摘要、文件头及 PNG 结构。未将二进制截图重复提交到 Git。下载时保留各 artifact 独立目录。失败原图限于托管测试样例，不含本机浏览器资料。

本实测截至 e415def。随后审计改动将使新 head 自动重跑。读者应对照[草稿正文的运行号和最终读回结果](https://github.com/Hector-xue/IvyeaOps/pull/190)与实时 Checks，避免为写回同一提交的运行号反复改变被测 SHA。

## 分支保护与权限

2026-12-25 读回 [活动规则 30498463](phase2/rules.json)，默认分支作用域，无 bypass，须 PR、讨论解决、分支最新，11 个名称及来源应用 15368 与[配置](checks/ruleset.json)逐一一致。旧规则 17484164 也生效，防删除、防非快进及 PR 约束有管理员绕过角色，不是对 30498463 的豁免。直接写主分支和管理员变更未试。未调整任何设置。PR 要求审批数为零，未强制独立代码所有者审批。GitHub 的检查名和来源不能单独保证将来的工作流内容不被更改。变更测试或工作流仍需审阅，不能保证普通路径绝无漏判。建议单独评估工作流变更审核和发布权限隔离，未经授权不调整规则。

临时分支 [Quick](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799809963) 正常。[故障演练与清理](QUALITY_GATE_REPORT.md) 记录红灯、跳过、缺失、实际取消与草稿边界。查询 GraphQL 的 required 状态，交叉核对 gh pr checks --required、job ID、Actions 结论与源提交。未尝试合并，未验证 GitHub 对非草稿的最终写入拒绝。未修改 main 的工作流，因此新增发布验收尚未成为线上正式发版门禁。

## 证据留存与再执行

- 只上传规范化测试记录、限定位置的合成截图、用于 CI 传递的静态包和合成迁移包。禁止放入生产配置、真实浏览器资料、敏感原图或完整 stdout。原始日志、异常文本、参数值和 JUnit 不公开。导出器按来源及格式筛选，不具备自动识别人像和商业数据的能力。套件引入真实集成前必须禁用其截图导出或逐张脱敏审查。
- 公开报告保留 7 天，前端中间包 2 天。无凭据导出测试使用哨兵验证。进程在写 XML 前被终止、文件损坏或步骤被取消时，可能没有完整失败证据，必须按失败或取消处理。报告的摘要与 ID 不替代故障堆栈。需要详情时应在隔离环境按相同版本复现。
- 后续工作流用本次 attempt 的 5 份后端、1 份 app、5 份 QA 报告检查必需作业。平台条件延后的案例必须在严格 Linux 套件找回相同哈希且实际 passed。部分重新运行无法提供整套同轮凭证时须完整重跑。另核对 JUnit 声明数量、app、harness、Skills、指标、Node 和 API 测试集合。首轮被测树多出的场景在公开旧版本上会被如实拒绝，不能删除预期以匹配旧树。
- 运行 `python3 docs/qa-audit/phase2/receipt.py RUN_ID NEW_FILE --pr 190` 只读核验当前头的 11 项并导出最少元数据。仅在终态执行。红灯仍以非零退出，同时留下结果。旧运行在头变化后请直接用 RUN_ID 核对，不能挂靠新 PR 头。运行 `python3 docs/qa-audit/checks/verify_reports.py DOWNLOAD_DIR 1` 检查保留子目录结构的报告，第二个参数为实际 attempt。
