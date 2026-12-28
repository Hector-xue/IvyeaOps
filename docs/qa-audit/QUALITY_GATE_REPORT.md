# 第二阶段门禁与故障演练

**真实红灯已验证。未验证合并请求被服务器拒绝。** [临时草稿 #191](https://github.com/Hector-xue/IvyeaOps/pull/191) 的 SHA 为 `3717304`。已关闭且未合并，远端与本地临时引用均已清理。主审计分支没有演练工作流或变异脚本。演练产生的源码和数据库只存在于临时目录，未在 Git 中提交故障业务代码。原脚本可在[演练提交](https://github.com/Hector-xue/IvyeaOps/commit/3717304fd99e67ff116299d8ec1e111be233bd7c)追溯。

## 故障与恢复

[远端负例工作流](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820803) · [九组实测结果](phase2/fault-results.json) · [作业与步骤状态](phase2/51799820803.json)

Ubuntu 托管机、Python 3.12。每项使用单独临时目录，先验正常结果，再注入一项错误，最后恢复原字节、换空数据目录并复验。9 项的首尾子进程均返回 0，故障阶段退出及观测值均符合预期。远端下载的 trial.json 与本机 Python 3.9 两个业务树的结果逐字节一致。d414300 只在本机叠加同一套门禁与快照。表内 PASS 指检错和复原成功，observe 作业传递第一项错误码 42，因此整体仍是失败。九组共用一项 Actions 作业。

|用例|独立预期和变异后实际|退出|验证层次|
|---|---|---:|---|
|acos|花费 20、广告销售 80、总销售 200。25% 变 10%|42|BI derive 真函数|
|tacos|10% 变 25%|42|同上|
|roas|4 倍变 10 倍|42|同上|
|api-method|客户端 GET，服务端 GET 改 POST，未配对数 0 → 1|42|从真实前后端源码提取，静态契约，未传输 HTTP|
|remove|AT-AGENT-task_log 删除被发现|1|注册表快照对比|
|required|AT-OPS-listing.create_project 丢失必填 asin 被发现|1|参数快照对比|
|risk|AT-OPS-mail.send 降至 R0 被发现|1|权限元数据，无真实发送|
|warehouse-overview|吞掉入仓写入，上期金额从 300 变为 0|42|真实仓储至 BI 汇总测试|
|csv-cap|恢复 34053b0 曾消除的 5,000 行等价截断，应为 5,005 行含表头，读回 5,001|42|真实 CSV 导出及历史回归断言|

## 失败、缺失和取消

|实测操作|可核查结果|边界|
|---|---|---|
|临时 Git 库只加 server/app/new_feature.py|[必需 lint 作业](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820690/job/160140209006) 在附加的 gate.py changes 步骤报 missing automated test changes，退出 1|仅演练把该探针接入必需作业。常规策略在 contracts 执行。只能证明完全缺测试被拦，无法证明每个变更和测试语义对应|
|必需用例主动跳过|[pytest 记录 1 skipped，JUnit 检查退出 1](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820803/job/160140209231)|非平台豁免。另有普通条件作业 [skip-job](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820803/job/160140210880) 实际 SKIPPED，未冒充必需检查|
|必需 XML 不存在|[缺文件退出 1](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820803/job/160140209114)|必需 context 整项缺失另用汇总脚本负测|
|中断|[独立等待作业取消](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799810032)。[临时 PR 的 CI](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820690) 在失败证据取得后明确取消|7 个必需项取消。另有无测试变更失败，不能归因为单独取消|
|总判定|[汇总](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820690/job/160140822310) 在取消后运行并失败，GraphQL 的 11 项 isRequired 均为 true，rollup FAILURE，PR BLOCKED|[逐项回执](phase2/51799820690.json)中 2 成功、7 取消、2 失败。MERGEABLE 表示 Git 可合并性，和 BLOCKED 同时存在|
|仅改变一项结果|远端运行原汇总表达式，全部成功退出 0，单个失败、取消、跳过、缺项各退出 1|扩展后的 [策略测试](checks/test_policy.py) 在本地逐个替换 8 个上游的四类异常，32 个负例全部拒绝。未伪造 GitHub 状态|

GitHub [必需检查文档](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/troubleshooting-required-status-checks)说明部分 skipped、neutral 结果可能满足平台条件。因此使用 always 汇总，要求八组全部 success，并检查真实执行凭据。[草稿 PR 本身限制合并](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/about-pull-requests)。本次没有转正式、尝试合并、直接推送 main、测试管理员写入或更改规则。没有声称草稿的 BLOCKED 唯一由测试失败造成。

## 发布隔离演练

- [缺失现场回执](https://github.com/Hector-xue/IvyeaOps/actions/runs/51799820803/job/160140209205) 对虚拟版本参数 v0.0.0 退出 1。未创建同名引用。远端策略测试确认有效样本通过，FAIL、PARTIAL、BLOCKED、NOT TESTED、NOT APPLICABLE 和篡改证据均拒绝。候选树、标签、配套 Agent、评审标识、观测值、文件路径和哈希都要存在并匹配。
- [离线包验收](checks/test_archives.py) 只执行已校验摘要的发布工作流只读验证段，使用空目录与合成 ZIP。完整六包和说明通过。缺包、多包、CRC 无法检验、别名不一致、空说明均失败，见[退出记录](phase2/archive-policy.txt)。未执行上传动作。
- 草稿发布工作流需精确标签、复用 CI、现场证据、通用包与 Windows 和 macOS 构建全部成功。只有 publish 能写 contents。手动运行必须选择同一提交且标签已存在。现有默认分支工作流未替换。源码证据无法单独担保最终包的登录、升级和读回，正式包摘要与实际安装验证仍需对齐。未验证手工发布渠道、其他分支旧工作流或授权人员是否能独立发布。
- 新增检查将全部 ENV 与 GAP 等现场缺口并入候选验收，从 515 增至 525 个 ID。环境未获准或没有实际证据时保留阻断。来源与文件哈希只能验证一致性，无法证明评审内容真实。禁止自动填 PASS。
