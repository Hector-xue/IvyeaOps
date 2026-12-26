# 第二阶段接续记录 · 2026-12-25 UTC

**暂停在业务修复授权之前。** [审计草稿 #190](https://github.com/Hector-xue/IvyeaOps/pull/190) 请保持草稿，分支 `qa/quality-audit-20261225`。无主分支更新、合并、标签、发布、生产数据操作、上线或服务重启。临时 #191 已关闭并清理。未修改业务逻辑。分支是基于公开版本的审查载体，不能直接拿它覆盖后续业务版本。

## 先核对源码和结果

|对象|如何复核|解释|
|---|---|---|
|上一正式版 v1.14.1|345be12，与审计分支的 main 底座相同|[原 CI](https://github.com/Hector-xue/IvyeaOps/actions/runs/51700111657) 和[历史发布](https://github.com/Hector-xue/IvyeaOps/actions/runs/51700155105) 在本次工作前已完成，不能作为新增门禁的证据|
|本地被测树 d414300|相对 345be12 多 10 个业务提交，净差异 219 文件|报告中的业务行号以此为准。未将这些业务提交或其私人历史推送。两版数据不可直接混算|
|本地 f7c6a77|新增首轮审计目录 146 文件，含测试、失败与未完成项|[脱敏身份重建的原件 74e66a8](https://github.com/Hector-xue/IvyeaOps/tree/74e66a8ac636a2ad6aaba9c87278b5970c278f0b/docs/qa-audit) 与此目录每个文件 SHA-256 相同|
|本地 4dc7d46|在 f7c6a77 之上变更 7 文件，291 行添加、65 行删除|CI、Quick、Release、AGENTS、CONTRIBUTING、决策 0118 和决策索引。未改上述 146 文件，无产品逻辑变更。七个原文件的独立摘要也保存在[清单](phase2/baseline.json)|
|远端 e415def|原审计树之上移植工作流和规范，适配公开版决策索引、两项前端验证台辅助文件，并控制证据公开范围|[远端实测报告](REMOTE_CI_VERIFICATION.md)。不能视为 4dc7d46 整个提交在 GitHub 执行|
|审计分支后续提交|[PR 最新检查](https://github.com/Hector-xue/IvyeaOps/pull/190/checks) 与 PR 正文按实际 head 记录|增加两个历史入口、证据完整性、指标收集与现场验收约束。每次更新 head 后重新核验，旧绿灯不可复用|

原始汇总含 4,273 项、2,641 个交互声明、785 接口、528 工具、11 Skills、4,104 用例、24 确认和 1 疑似。首轮用例为 3,544 PASS、34 FAIL、504 PARTIAL、11 BLOCKED、10 NOT TESTED、1 NOT APPLICABLE。按 ID 做版本对比，保留未完成状态。在有完整审计分支历史的副本中执行下列只读复核。浅克隆或仅有压缩合并历史时先取回原快照对象。

```bash
git status -sb
git log --oneline -4
python3 docs/qa-audit/phase2/baseline.py
git diff --stat 74e66a8 HEAD -- docs/qa-audit
out=$(mktemp -d)
python3 -B docs/qa-audit/phase2/gaps.py --audit-dir docs/qa-audit --output-dir "$out"
cmp docs/qa-audit/phase2/gaps.csv "$out/phase2/gaps.csv"
gh pr checks 190 --repo Hector-xue/IvyeaOps --required
```

保留首轮快照的方式是独立 Git 对象和逐文件摘要。禁止改写历史或用新结果替换旧数据。仓库管理员仍能改引用，Git 无法替代不可变存储。独立备份时将 74e66a8 的 docs/qa-audit 与 phase2/baseline.json 一起归档。重新测量写到新目录，以提交、运行号、attempt、环境和用例 ID 为键。

## 交接顺序

1. 读取[发布条件](RELEASE_READINESS.md)、[故障演练](QUALITY_GATE_REPORT.md)、[根因复核](ROOT_CAUSE_REVIEW.md)与[分批修复](FIX_PLAN.md)。首批建议 HIST-01 含 HIST-01-M，AUD-01 单独变更。待授权后在实际业务树建立独立修复分支，先复现再分别修复。禁止以本草稿的旧业务底座替代开发分支。
2. 同步测试设施时先比较两份源码和验证台文件。保留原用例、阈值和失败。对目标候选运行[隔离命令](README.md)和 history_probe.py --ref HEAD，核对原始行、API、跨页、刷新、并发与重启。先前 d414300 还需真实远端回归，尤其 IMG-01、工具注册变化及新增 API。业务树公开范围需另行确认。
3. 继续[逐项验收](COVERAGE_GAP_PLAN.md)，先处理 298 个未命中 API 和 240 个仅有非成功状态的 API，再补 528 工具的实际结果、12 个跨系统目标和 2,641 个控件。各层选用不同的验收结论。ENV-REMOTE 现有分支演练仅补足一部分，保留首轮 BLOCKED 原记录。桌面打包、实体设备、外部只读、必需沙箱、计费、长稳和实际操作反馈均未取得完整证据。
4. 线上风险仅提供控制建议。若另获授权，先识别实际运行的版本与许可范围，保全报告原件并以只读副本核对历史。没有任何对生产写入、迁移或恢复的许可。涉及真实服务或对外消息需另行核实授权与成本。
5. [旧接续页](RESUME.md)、[旧体系说明](QA_SYSTEM.md)和[首轮汇总](AUDIT_SUMMARY.md)的远程状态以当时为准。第二阶段状态以本页、远端回执以及 PR 当前 head 为准。不得因为一批修复通过就自动合并或发布。
