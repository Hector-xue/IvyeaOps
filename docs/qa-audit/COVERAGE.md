# 变更和回归台账

|基线或变更|范围与受影响调用方|自动化用例|证据与限制|
|---|---|---|---|
|v1.14.1 → d414300|账号和来源、BI 汇总、店铺选择、Agent 分析、上新、图像、Bot、历史、桌面和窄屏导航|DATA、FLOW、AT、UI 系列及原有后端、浏览器套件|[矩阵](TEST_MATRIX.md) 和 [回归记录](REGRESSION_REPORT.md)，本轮未修复业务|
|本次审计设施|多平台 CI、工具登记、发布暂存、分支检查|checks/mutations.py、tools/check_registry.py、checks/gate.py|[运行记录](QA_SYSTEM.md)|
|第二阶段独立审计|两版历史报告、CI 矩阵、缺失验收凭据、归档和脱敏|history_probe.py、test_policy.py、test_public_evidence.py、test_archives.py、phase2/receipt.py|[云端检查](REMOTE_CI_VERIFICATION.md)、[故障演练](QUALITY_GATE_REPORT.md)、[双版复核](ROOT_CAUSE_REVIEW.md)，不包含线上操作|

后续每次变更追加一行，包含入口和上下游、可执行测试路径或稳定编号、失败与恢复证据、剩余盲区。导出矩阵时保留上轮结果，用稳定编号比对新增、移除、失去覆盖和间歇失败。新建场景需明确最终业务结果、异常和清理办法。
