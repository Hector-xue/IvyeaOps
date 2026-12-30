# 变更与覆盖

## 2026-12-29 总管工作单

| 范围 | 复核入口 | 验收条件 |
|---|---|---|
| 讨论和调度 | `server/tests/test_bots_manager.py` | 版本、身份、旧接口、暂停改案、重启、过期待决操作、同一临时工作树的真实失败与复测。模型替身只验证调度。 |
| 资料与回执 | `test_bots_research.py`、`test_bots_workspace.py` | 路径、链接、敏感材料、权限、经营开关、CLI 结构化帧、缺尾帧和非预期工具。合成帧不证明真实引擎可用。 |
| 界面 | `client/harness/test_manager.py` | 真实组件、模拟 HTTP 响应。覆盖桌面和手机、慢回复、补充后再确认、暂停与回合记录。 |
| 真实协作 | [专项](checks/bot_manager_live.py) · [前置条件](../BOT_MANAGER.md) | 仅在授权的独立环境按需运行。预检、首轮即通过、无独立复核或没有真实后续指令均不计通过。 |

## 2026-12-29 验证范围调整

下表列出复核入口和预期条件。实际结果以对应提交的检查记录为准。历史记录中的阻断、未测与部分覆盖保留当时结论，现行规则见 [0140](../decisions/0140-release-verification.md)。

| 编号 | 复核入口 | 应核实的行为 |
|---|---|---|
| CI-CORE | [CI](../../.github/workflows/ci.yml) | 日常开发按范围运行核心检查。必要检查未执行、失败或缺结果应阻止放行。 |
| RELEASE-PAIR | [发布流程](../../.github/workflows/release.yml)、`checks/agent_release.py` | 只采信与对应源码及配套组件匹配的成功结果。安装包与标签分别核验。 |
| SEC-REVIEW | `checks/dependency_risk.py`、`checks/test_dependency_risk.py`、`checks/image_surface.py` | 已审查的无修复低中风险项保留警告，范围变化、新发现、高危、可修复、工具失败与漏扫均应阻断。 |
| QA-SPECIAL | `checks/run.sh`、`checks/release.py --plan` | 按需选择验证，回执与原始失败分开保留。生成计划不计作已完成验收。 |

## 2026-12-29 候选回归范围

| 编号 | 复验入口 | 验收内容 |
|---|---|---|
| BI-SUMMARY | test_business_mcp、test_console_bridge | 临时会话权限、汇总脱敏、分段续读、重复任务与错误参数 |
| DB-SCHEMA | test_db_migrations、test_report_receipts | 拒绝较新或负版本、DDL 中断回滚、审计目标与来源兼容 |
| REPORT-PROOF | test_report_import、test_report_receipts | 原件关联、同摘要异内容、忽略写入和写后变化 |
| IMAGE-ORIGIN | test_policy、test_public_evidence、agent_source、image_scan、image_surface | 配套来源、公告覆盖、运行包与结果完整性 |

这些入口验证各自范围。真实模型、跨平台安装及同版发布核验单独留证。

## 2026-12-28 发布候选复核

首轮 PR 复核后，将原先在非特权进程跳过的 18 项首次纳管用例完整移入 Linux 隔离迁移作业，沿用私有挂载和断网环境。contracts 校验所有原用例及参数，汇总作业复核同次运行的回执。用例缺失、重复、失败或跳过都会阻断。普通测试和工具组仍以非特权身份运行。经营分析的四项排序与下载结果单独列出。依赖回执按平台列出公告编号及未审计数。

工具目录和缓存测试以已登记能力构造请求，同时验证未登记工具与撤权后的拒绝。分层验证沿用 test_architecture 与 test_frontend_layers。

| 编号 | 复验入口 | 验收内容 |
|---|---|---|
| BI-CONTEXT | test_business_mcp、test_core_history、test_archive_view | 查询来源与版本、缺日、零值提示、下一页和本轮存档分段读取。仅本人可见的记录仍不提供给 Agent |
| REPORT-GRAIN | test_report_import、test_report_jobs、test_store_amounts、test_ad_evidence | 同一期间拒绝混用汇总和明细、跨店账号与推断币种。较晚到达的旧请求不得回退快照 |
| REPORT-RECEIPT | test_report_receipts、test_writer_fence、test_cold_reconciliation | 本地回执与任务状态一致，投递中断可重试。检查历史登记、在途写入和原件保留 |
| RELEASE-PAIR | test_policy、test_build_safety、agent_source、image_scan | 清理九个分支专用诊断工作流并同步清单。PR 核对发行锁、镜像文件、依赖和系统组件，来源核对不替代安全扫描 |

AT-OPS 的工具清单补入汇率写缓存、三项回补和四项报表能力。五项 R4 仅验证不可发现和禁止执行，汇率需审批、进度和明细读权限保留 PARTIAL。经营总览、明细、导出、查询和毛利诊断同步币种及范围参数，既有 PASS 和历史失败判据不变。用 probe.py、check_registry.py 和 gate.py 分别核对五档权限、签名变化与调用结果。

工具与报表回归使用临时账号和受控输入。不能据此证明远端会员恢复、真实写入、实机平台、长期稳定性或跨设备灾备。正式证据按 checks/release.py 对应源码和配套版本单独签核。

## 2026-12-28 店铺导航与经营分析旧链接

- STORE-NAV-01 在 `client/harness/test_local_history.py` 用 `test_store_without_history` 核对五标签及旧偏好落到广告，`test_old_history_detail_link` 检查明细、搜索、来源和锚点，`test_history_tool_link_and_non_admin` 检查账号面板和普通成员隔离。
- STORE-NAV-02 在 `client/harness/test_history_filters.py` 用 `test_history_store_switch_and_late_response` 核对 API 旧书签直达分析页且迟到响应不覆盖结果。合成数据不验证外部账号联网能力。

## 2026-12-28 经营分析只读提示布局

- BI-UI-01 在 `client/harness/test_local_history.py` 的 `test_history_status_and_coverage_layout` 用合成数据覆盖 15/30 天、权限待核对、读取时间和数据健康入口。经营分析覆盖 390、1536、1920 像素，店铺历史旧链接覆盖 390、1440 像素。用元素坐标、滚动定位和截图核对状态在页头下方、时间和链接分开、无横向溢出，旧链接跳到只有一个页头的独立经营分析。
- BI-UI-02 用 `test_history_filters.py`、`test_local_history.py` 及 `test_digital_employee.py` 的 `test_bi_shared_*` 复核日期、币种、来源切换、空数据、响应先后和断开后隐藏。以上均为 Chromium 模拟视口，未覆盖实体手机和真实领星在线会话。

## 2026-12-28 领星报表管理与受管冷迁移

[设计和限制](../decisions/0136-report-recovery-and-custody.md)。下表列出回归入口和判据，执行结果及生产验收需单独记录。

| 范围 | 回归入口 | 判据 |
|---|---|---|
| 下载中心与原件 | `server/tests/test_report_jobs.py` | 同名候选核对日期与币种，超时恢复不二次申请，重登后优先解析已存文件，未核实的中心文件限制下载。原件去重、摘要异常、切换账号和并发租约分别核对。 |
| 业务入库 | `server/tests/test_report_import.py` | 对照产品表现、广告、库存和利润等报表。核实预览与确认的账号、授权、文件、期间及仓内状态。验证重复行、冲突行、错误日期、币种与公式处理，并复读经营数据。 |
| 调度与权限 | `test_lingxing_backfill`、`test_backfill_audit`、`test_member_recovery`、`test_web_report_lease` | 核对日常刷新与历史回补互斥，普通过期与权限拒绝分开，暂停或取消后不复活，授权变化后禁止发布迟到结果。 |
| 报表管理界面 | `client/harness/test_warehouse_reports.py` | 在 390 和 1440 像素宽度检查重解析、预览确认、筛选、过期与拒绝。上传后取消确认不得入库。使用合成响应，真实下载中心与供应商状态另验。 |
| Linux 首次纳管 | `server/custody/test_stage_root.py` | 模拟介质边界，检查旧标记、未核销任务、占用、源变化、指纹、双登记、只读封存与一次激活。实际写端停用、加密保管、恢复及 systemd 凭据需在目标部署核实。 |

报表管理复用 `/warehouse?tab=reports`。新增四个管理员接口和三张账本表，见[接口与表清单](checks/inventory.json)。无须新增后台采集循环。

## 2026-12-28 第九阶段

[决策与边界](../decisions/0133-release-evidence.md)。本轮只计本轮有证据的链路，详见 [QA 报告](https://github.com/Hector-xue/IvyeaOps/blob/qa/quality-audit-20261225/docs/qa-audit/phase9/FINAL_RELEASE_REVIEW.md)。

- test_auto_sync_skipped_with_other_startup_tasks 在临时库启动真实应用，确认跳过后台任务时不会触发配套升级。正常升级和失败重试仍由同文件其他用例覆盖。
- FX-09 用 test_other_currency_coverage_only_for_authorized_store_and_period 和同名跨站题核对经营工具的缺日说明。仅计授权范围内已验证、非空、已结束的异币日表，仍禁跨币汇总。
- FLOW-RESTART、FLOW-BI 由 cold_journey.py 先验证旧目录直接启动受阻，再在隔离 Linux 上经停写、独立保管卷、不同用户、封存和重新激活执行。无归属旧日表只能离线核对，授权日表另按已知输入建仓。宿主必须支持独立挂载和网络命名空间，普通本机不得自行提权。
- AGENT-09 由 test_adapter_codex_terminal、test_business_mcp 及隔离任务台实测覆盖。验证状态探测、慢启动、只读声明、分页、终稿与重开。合成题与匿名样本分列。
- ADS-09 由 test_ad_evidence、test_agent_report_inputs、test_web_operations、test_keyword_strategy 覆盖。跨页变化、无证金额与归因、失效工单分开判定。合成窗口不证明供应商结清。
- HIST-OLD-03 和 AUD-01 见 test_cold_reconciliation、test_data_generation、test_backup_restore 及 cold_upgrade.py。已拦截部分回退和撤权后操作。独立介质和同权旧端覆盖仍需实证。
- IMAGE-09 在 QA 和正式容器检查中对同一构建分别运行 pip-audit 和 Trivy。test_policy.py 核对两步均不能因前一步失败而跳过，任何缺失或失败阻断。三平台检查实际锁依赖，桌面打包另验。
- CONTRACT-09 登记受分支限制的 B、C 和本轮诊断工作流。授权辅助函数不注册独立定时任务。保留静态清单严格比对、旧版迁移和路由检查。正式集成时单独移除诊断工作流和对应登记。
- PAIR-09 在 test_policy.py 校验版本相同但来源漂移等负控。正式发布仍要求稳定标签、实装校验和通过的依赖与镜像扫描。未签发发行物。

## 2026-12-28 第八阶段 C

- [按轮授权](../decisions/0132-scoped-business-mcp.md)见 test_business_mcp、test_business_samples、test_shared_layer、test_adapter_codex_terminal、test_console_bridge、test_schedules 和 test_skill_terminal_receipts。真实无登录 CLI 互操作见 checks/codex_transport.py，合成界面见 checks/console_ui.py。两者都不测试模型推理。独立经营题见 [自主验收题](./GLOBAL_AGENT_CASES.md)。
- 搜索词跨页、店铺归属、导表和证据限度见 test_keyword_strategy。配对协议、进度和撤权见 test_data_gateway、test_desk、checks/paired_ui.py 及[配对说明](./PAIRED_TABLES.md)。
- 多次编辑和旧端离线证据见 test_cold_reconciliation、checks/cold_upgrade.py。同步回执见 test_config_robustness。隔离冷演练没有验证物理备份介质。

## 2026-12-28 第八阶段 B

- 两期日表、父体变更、明细、CSV、Agent 目录及合计见 test_bi_two_periods、test_ops_tool_discovery、test_bi_multiday_reconciliation。business_model.py 仅在隔离托管机上用合成数据观察自主选择，须逐题复核。
- 广告同页口径、覆盖回退、跨店与延迟归因见 test_ad_detail_integrity。配对读批次、授权与长表见 test_data_gateway、test_desk、test_sprite_paging 及 sprite_capacity.py。维护接口仍为 R4，items 只供明确指定的配对批次。
- 冷封存和未知回执见 test_cold_reconciliation、test_migration_audit、cold_upgrade.py。新增 Ubuntu 对照选项 --separate-installer，保留原容器门禁。详见 [0131](../decisions/0131-business-evidence.md)。真实会员再采、全程长稳、实机恢复和安全门禁单列。

## 2026-12-27 第八阶段候选复核

- 领星明细、无商品费用、利润口径、数据仓检索与任务完成条件由 test_lingxing_business_readiness 和 test_ops_tool_discovery 覆盖。卖家精灵分页、样本与浏览器回收由 test_sprite_paging 和 test_sprite_member_contract 覆盖。
- 冷迁移、代次保管、审核回执和撤权由 test_cold_reconciliation、cold_upgrade、test_settings_migrate 覆盖。见 [0130](../decisions/0130-cold-custody.md)。
- Windows 终端生命周期由 test_pty_eof、test_terminal_frames 和 test_windows_terminal_lifecycle 覆盖。运行时与容器由 test_stage_runtime、test_installer_security 和 image_surface 核查。原生矩阵、介质演练及安全扫描须单独通过。

## 2026-12-27 第八阶段定向整改

- 网页订单日表、原币结算和 CSV 质量标记见 test_web_amount_followup、test_bi_sort_export。广告期间、明细切换和预算见 test_ad_web_period、test_lingxing_web_evidence、test_ad_report_period。
- 网页取消、授权与分页见 test_web_report_lease、test_sprite_paging。冷迁移与审计见 test_cold_reconciliation、cold_upgrade。离线引导与容器组件见 test_installer_security。详见 [0129](../decisions/0129-web-report-evidence.md)。局部验收，保留 NO-GO。

本目录记录可重复判据。合成回放只证明相应组件，业务验收与发布证据另存。当时不具备发布条件。

| 范围 | 主要永久检查与判据 |
|---|---|
| 写入、登录和恢复 | test_data_generation、test_writer_boundary、test_history_protocol、test_report_history、test_backup_restore、test_session_grants。恢复到空目录，旧端拒绝，重启核对删除、撤权与回执。 |
| 广告切店 | test_lingxing_web_evidence。真实浏览器加载隔离页面，验证表格延迟出现时等待和店铺漂移拒绝。 |
| 结算金额 | test_store_amounts。单行缺币种保留原始金额，店铺和商品汇总停算，工具同口径。明确币种的零值和亏损保留。 |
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

会员回归覆盖授权版本、已保存、暂停、缺失、配对和断开。数据健康与账号页面都不能从本地记录或任务次数推断在线。浏览器用例 `test_warehouse_grant_state_is_not_live_login` 核对四档视口、官方接口与网页分离、暂停后管理入口和无自动探测。真实会员复核须另取得获准的网页原件并逐行对账。

`test_campaigns` 保留无币种原样本，验证金额未知和计数有效，再用显式美元样本做独立十进制复算及原始全量断言。CI 安装 Trio 并保留 asyncio 与 Trio 两组视觉测试的基线核对。

Windows Git 文件回归保持原始箭头字符串解析，原生路径另测合法文件名和非法字符拒绝。生命周期和 BI 权限复核先创建事件循环再禁止联网，保留全部应用导入与断言的隔离检查。

跨平台回归核对固定时间戳的北京时间，Windows 子进程仅补充操作系统根目录。保留原有 stdin 阻塞、输出关闭、取消及资源回收断言，增加同一轮 I/O 完成与取消竞态检查。

Windows 身份绑定与原系统命令的 SID 及完整目录标识必须一致，身份无效仍须拒绝。生命周期测试保留子进程和联网禁令。Python 3.9 的 BI 权限恢复回归在事件循环中加载应用。

浏览器检查要等市场页面可见、第二次快捷键聚焦且目标选项正确，才能回车。设置页检查在原 4 秒时限内验证「去看看」的滚动位置和卡头可点击，再按原条件核对选择按钮稳定性及三个真实鼠标事件。

## 领星历史回补专项

- 取消与历史读取分离。见 `test_backfill_audit.py` 的 `test_owner_can_cancel_after_permission_alert_without_restoring_access` 与 `test_cancel_in_quarantine_or_without_receipt_keeps_job`。原管理员提交原来源、授权版本与任务 ID。权限受限只返回 ID 与终态，其他人或错误标识拒绝。恢复隔离与回执失败不得改任务。未验证供应商真实撤权原因。

- AUD-01 和 HIST-OLD-03 见 `server/tests/test_backfill_audit.py`、`test_lingxing_backfill.py`、`test_writer_fence.py` 与 `test_cold_reconciliation.py`。覆盖任务回执、审计重投、授权变化、迟到提交、重启、未来版本和封存冲突。跨库中断按待核账处理。同权旧进程和异地恢复仍由部署验收。
- 历史金额见 `test_web_amount_followup.py` 与 `test_core_history.py`。核对网页合计、未分配毛利、缺商品保护、日期、币种、离线查询及撤回权限。实读结果和未验证项见质量报告分支的 `pre-release/HISTORICAL_BACKFILL_REVIEW.md`，公开仓库不包含经营原件。
