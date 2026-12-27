# 变更与覆盖

本目录记录可重复判据。合成回放只证明相应组件，业务验收与发布证据另存。当前不具备发布条件。

| 范围 | 主要永久检查与判据 |
|---|---|
| 写入、登录和恢复 | test_data_generation、test_writer_boundary、test_history_protocol、test_report_history、test_backup_restore、test_session_grants。恢复到空目录，旧端拒绝，重启核对删除、撤权与回执。 |
| 会员网页 | test_member_recovery、test_member_boundary、test_lingxing_web_evidence、test_sprite_member_contract。登录来源、身份隔离、续期、撤销、限流和异常。仍须会员实读与原表对账。 |
| 审计与安装 | test_settings_audit_recovery、test_migration_audit、test_dependency_compat、test_setup_routes、test_build_safety。核对失败收据、依赖、实际驱动和包协议。 |
| 业务与工具 | metrics、tools、ui 和 checks 的基线按标识核对。本机回归不能替代原生设备、独立恢复、线上供应商及最终业务验收。 |

历史库的跨身份演练仅适用于受控 Linux 专机。checks/cold_upgrade.py 要求隔离运行目录、临时盘、独立合成数据、真实旧版归档与完整可见的进程表。禁止直接在工作站和生产目录执行。

Windows 安装回归由 `WindowsInstaller.test_single_verified_agent_start` 检查版本、依赖和启动顺序，Windows 原生解析与安装另验。

`WindowsInstaller.test_windows_password_pipe_encodings` 在实际 Python 子进程中校验两种管道编码、非 ASCII 密码与非法输入。

收件箱回归 `test_paused_member_is_sticky_admin_only_and_scoped` 核对权限、已读状态与目录隔离。原有通知顺序和异常断言保留。

`test_policy.workflow` 检查指标和工具组在执行前都安装配套 Agent。DATA-018、020、022 保留原始输入与全部期望值。

`test_optional_installer_flags_under_nounset` 在系统 Bash 核对空参数与含空格的依赖锁路径。macOS 3.12 安装对照平台锁。

`agent_ui.py` 的旧会话回归要求不请求已失效的 Cursor 配置接口，原模型偏好和刷新行为仍须满足原有断言。
