# 自动化质量保障体系与实测

## 执行边界

已对默认分支 main 增加 [规则 30498463](https://github.com/Hector-xue/IvyeaOps/settings/rules/30498463)。[提交的规则定义](checks/ruleset.json) 无绕过名单，要求 PR、对话解决、分支保持最新以及来自 GitHub Actions 的 11 个既有检查。已读回 [实际生效的规则](evidence/applied.json)。原规则 17484164 保留。所需审批数仍为 0，沿用仓库既有自合并习惯。该操作会限制直接更新 main 和不完整的 PR。

**规则已生效，新的工作流代码仍在本地。** 远端现在只会执行现有版本的作业，旧的工作流没有本地新增的测试和发布依赖。未以故障分支测试 GitHub 的实际拒绝合并或发布行为，不能据此宣称正式门禁已完整上线。工作流修改须经授权推送与 PR。规则集不自动阻止其他渠道手工创建 Release。

## 运行层次

|时机|工作流|检查及失败处理|
|---|---|---|
|普通分支推送|quick.yml|Ruff、类型、错误消息与能力分支规范、审批模式、会话恢复、语法与编译检查|
|PR、合并队列与 main 推送|ci.yml|后端五组平台和解释器、app/tests、跨平台搬家、PowerShell、前端构建。新加 contracts、metrics、tools、browser、dependencies 五组独立运行|
|每周日 05:19 UTC 或手动|ci.yml|每周自动使用全视口、延长负载与容器重建，手动默认普通完整 CI|
|正式标签或指定标签手动触发|release.yml 调用 ci.yml|校验标签与源码一致，锁定同一 Agent 版本，执行扩展验收。平台包先暂存，发布作业要求 CI、现场证据和三个打包作业全部成功，核验六个归档、别名逐字节一致与说明，再由唯一有发布写权限的作业上传|

既有必需检查名称 client build + typecheck 用于汇总。它依赖全部八个直接作业，使用 always() 检查结果数与每项 success。详细机制参考 [GitHub 作业依赖](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-jobs) 和 [规则集的必需检查](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)。平台专属跳过只在指定模块和特定原因同时匹配时转交强制 Linux 套件，该套件不接受跳过。非 Windows 路径不能证明 Windows 原生行为。UI、数值、工具探针失败会保留证据并令作业失败。工具局部协议检查与真实外部验收分别判定，PARTIAL 不可用作现场通过。

## 负向验证记录

在隔离 Python 3.12 环境实跑 bash docs/qa-audit/checks/run.sh policy 新输出目录，退出 0。[隔离运行日志](evidence/isolated-policy.txt) 记录策略、临时变异和原始实现恢复的各项判定。

- [源码故障实验](evidence/mutation.txt) 使用临时复制的业务代码。20 花费、80 广告销售额、200 总销售额，正确 ACOS 0.25。把分母换为总销售额得到 0.10，断言失败退出 1，恢复原文后退出 0。错误方法、空缺结果、失败、跳过和采集错误均被相应规则拒绝。工具内存副本中移除工具、删除 ASIN 必填、降低邮件风险和丢失已通过结果均被检测。
- [工作流负向验证](evidence/policy.txt) 实际取 CI 中的 jq 表达式，成功退出 0，失败、取消、跳过、缺失退出 1。检验仅最终发布作业有写权限，依赖集合含完整验收。发布证据缺失状态、非通过或文件改变均不能放行。临时空 Git 仓库中仅改业务被拒，追加测试但未更新覆盖台账仍被拒，测试加台账后通过。所有故障只注入临时副本。此测试确认的是自动检查逻辑，无法判断人写的测试是否真正相关，审查仍需逐案核对。
- 真实业务负例使指标、工具、跨版本流程、契约及依赖审计返回非零。未经修复应当继续失败。独立运行 python docs/qa-audit/checks/test_policy.py、python docs/qa-audit/checks/mutations.py 和 python docs/qa-audit/tools/check_registry.py docs/qa-audit/tools/results.json --self-test 即可复验。
- 跨轮跟踪用 checks/watch.py。对比接口有效响应集合、已执行后端测试名称、业务场景、注册表和已通过状态。当前证据是第一期基线，尚无长期波动率。尚无统一的行覆盖数据。测试语义、外部服务真伪、动态页面和人工审批不能仅由文件差异证明。

## 规则核查与接续

在仓库 Settings → Rules → Rulesets 选择 IvyeaOps required CI，确保 Active、默认分支、无绕过者、要求 PR、所有讨论解决、严格最新、[11 个检查名称及应用来源](checks/ruleset.json) 一致。也可只读运行 gh api repos/Hector-xue/IvyeaOps/rules/branches/main。参考 [GitHub 仓库规则 API](https://docs.github.com/en/rest/repos/rules)。不要重复新建同名规则或移除原保护。授权后在隔离分支跑正常与故障 PR、检查日志下载、复核被拒原因并清理测试分支。发布演练应使用不能公开上传的独立测试仓，避免触发真实发版。CI 版本变动先验证新名称和来源，再同步规则。

## 完整契约套件复验

实际在隔离 Python 3.12.16 运行 run.sh contracts。旧版种子为 v1.14.1，最终退出 1。379 项输入判据再次通过。两个业务失败与 Python 3.9 主样本一致，静态客户端契约门禁同时返回非零。独立的 [业务结果](evidence/ci-journey.json) 和 [15 秒性能测量](evidence/ci-perf.json) 不重复累计。对该次首次启动的警告另加 checks/startup.py，正式版与开发版分别单跑均失败，已纳入后续 contracts 执行。此新增用例之后尚未再跑整组。
