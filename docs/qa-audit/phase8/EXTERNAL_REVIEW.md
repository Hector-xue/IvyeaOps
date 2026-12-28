# IvyeaOps 第八阶段双仓远程 CI 及跨平台诊断复审

2026-12-27　|　**NO-GO，不具备进入第九阶段或正式发布的条件**

本轮执行了授权范围内的独立候选推送、GitHub 托管作业、旧版隔离恢复、安装、组件扫描和定点整改。未合并默认分支、创建发布标签、发布版本、部署或迁移生产数据。真实会员核心门禁单列于[核心数据准确性专项](../phase7/CORE_DATA_ACCURACY_REVIEW.md)。本报告保留[上轮阻断与历史反例](https://github.com/Hector-xue/IvyeaOps/blob/6a340236706fa7f7de2734e8950d57b9e6b3d32b/docs/qa-audit/phase7/FINAL_BLOCKER_REVIEW.md)，不累计不同提交的通过项为一次放行。

## 1. 候选、边界和来源

| 项目 | 远程固定验收提交 | 独立非发布分支和 PR |
|---|---|---|
| IvyeaOps | [b816ef0e6abf3f6296906afee90c25839351d693](https://github.com/Hector-xue/IvyeaOps/commit/b816ef0e6abf3f6296906afee90c25839351d693) | [qa/phase8-20261227](https://github.com/Hector-xue/IvyeaOps/tree/qa/phase8-20261227)。未创建 Ops PR，避免常规流程使用旧配套。 |
| IvyeaAgent | [3aaded49cbd2efc2af190f008534452e3a70f2c7](https://github.com/Hector-xue/ivyea-agent/commit/3aaded49cbd2efc2af190f008534452e3a70f2c7) | [qa/phase8-20261227](https://github.com/Hector-xue/ivyea-agent/tree/qa/phase8-20261227)，[Draft PR #111](https://github.com/Hector-xue/ivyea-agent/pull/111)，未合并。 |
| 全矩阵工作流 | [c0598509e9ba510b94969f136d140cbaa763c913](https://github.com/Hector-xue/IvyeaOps/blob/c0598509e9ba510b94969f136d140cbaa763c913/.github/workflows/phase8.yml) | [qa/phase8-diagnostics-20261227](https://github.com/Hector-xue/IvyeaOps/tree/qa/phase8-diagnostics-20261227)。对应业务快照 6、第 9 次诊断。 |
| 本轮最后一次专项工作流 | [c7c9e4b63ead13bfdc686811fa05a9552e3b99c6](https://github.com/Hector-xue/IvyeaOps/blob/c7c9e4b63ead13bfdc686811fa05a9552e3b99c6/.github/workflows/phase8.yml) | 同一诊断分支，对应业务快照 9、第 14 次诊断。 |

- Ops 初始干净候选以公开 v1.14.1 解引用的 345be12e2f85661987f91dad1876d2e3b3e056a7 为父，仅一笔独立提交。664 个变更文件中 596 个在质量目录以外，68 个为必要检查和合成基线。首次映射的服务端、前端、Skills 与 CI 树均已和第七阶段本地冻结成果核对，六份决策文档仅替换私有链接。未携带开发分支祖先、原始审计档案、会话、经营明细或本机配置。
- 后续八笔净变更 44 个文件，增加 588 行、删除 177 行。逐项核对父提交、路径、正文和必要门禁。公开覆盖说明单独维护，不上传私人记录。独立复核确认第一版会员专项候选的 server、client、scripts、skills、.github 与本机活动树对象一致。第 6 个快照的增量仅含 3 个业务文件、4 个测试文件和 2 份公开说明，在独立远端候选上形成，未改动已运行的隔离台。第 7 个快照只改变两个浏览器回归文件和一份公开覆盖说明。第 8 个快照补结算金额保护、三条测试和两份说明。第 9 个快照补广告切店后的表格等待和同一店铺验证回归。最终 server 树 cee1f784bf24ca373b57195580bc24de0d414cb4，client 树 ab4c449518a371a6273ad661a8cc695b86b65579。
- Agent 以 v1.17.1 的 65b3e9f026fb43cf962ba600cb5eb313de5a646e 为公开基线，候选含两笔修改，28 个文件，新增 33 个测试函数。包源码树 453c1078068f838a33ea5a7336a5a9dd5bbb280d。其 PR 测试合并树已和候选树比对。安装时核对 VCS 地址和确切提交、包元数据和 MCP 文件统一换行后的 SHA-256。版本字符串 1.17.1 仍与旧发布同号，不可据此认定包含修复。
- 公开仓的 Actions 可用，实际分支写入、工作流写入和运行回读均已成功。只使用公开仓标准 GitHub 托管机，未购买、充值、升级或选用付费机型。按 [Actions 计费说明](https://docs.github.com/en/billing/concepts/product-billing/github-actions)核实运行器范围，本轮标准托管机运行计算费用按该政策为 0。账户计费汇总接口返回 404，无法独立核验账户余额、其他仓用量、存储费用及最终账单。诊断工件仅含合成证据及汇总，保留期有限，应以固定源码和本报告同时追溯。

## 2. 远程运行与源码索引

两条 Ops 分支逐条核对了 37 个不同的运行 ID，涵盖 9 次业务快速检查、14 次配套诊断和 14 次设施快速检查。计入第 11 次诊断的重跑，共 38 次执行。Agent 另有 1 个运行 ID、2 次执行。第一表编号标识业务源码快照，第二表按诊断次序列出工作流与业务快照的对应关系。诊断分支的快速检查不计为配套验收。

| 编号 | 业务提交 | Quick checks | 变化 |
|---|---|---|---|
| 1 | [2a77b7e5d35bf283ce6d64fb160e41a4601bf0ee](https://github.com/Hector-xue/IvyeaOps/commit/2a77b7e5d35bf283ce6d64fb160e41a4601bf0ee) | [52112629184](https://github.com/Hector-xue/IvyeaOps/actions/runs/52112629184) | 第七阶段干净快照，公开版后的全部修复、业务及必要测试 |
| 2 | [471c8f1284d6f8bffdf9e1a6bdd4c1dc7ece8b2e](https://github.com/Hector-xue/IvyeaOps/commit/471c8f1284d6f8bffdf9e1a6bdd4c1dc7ece8b2e) | [52112973497](https://github.com/Hector-xue/IvyeaOps/actions/runs/52112973497) | 去除 PowerShell 损坏尾段，增加唯一启动和顺序检查 |
| 3 | [3a748cda47dc21dd7274ce3b408d247446649f86](https://github.com/Hector-xue/IvyeaOps/commit/3a748cda47dc21dd7274ce3b408d247446649f86) | [52114349535](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114349535) | 修复 Windows 管道编码、通知目录隔离和配套指标安装 |
| 4 | [38b07e867ca97b7f77d5363093f675e94747871e](https://github.com/Hector-xue/IvyeaOps/commit/38b07e867ca97b7f77d5363093f675e94747871e) | [52114740307](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114740307) | 修复系统 Bash 空数组、macOS 约束和失效客户端请求 |
| 5 | [f4d9150fcf8b620c1eec977f34ecf34563e7a68b](https://github.com/Hector-xue/IvyeaOps/commit/f4d9150fcf8b620c1eec977f34ecf34563e7a68b) | [52117535757](https://github.com/Hector-xue/IvyeaOps/actions/runs/52117535757) | 会员授权状态、数据质量回归、Trio 与原生用例 |
| 6 | [cad026b72802e23f45c5188c8ff82a722745b6c7](https://github.com/Hector-xue/IvyeaOps/commit/cad026b72802e23f45c5188c8ff82a722745b6c7) | [52119115445](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119115445) | Windows 运行身份、日期、子进程、超时和取消边界 |
| 7 | [75409242d4511111d0a483ff8e171c528c4c5781](https://github.com/Hector-xue/IvyeaOps/commit/75409242d4511111d0a483ff8e171c528c4c5781) | [52123192670](https://github.com/Hector-xue/IvyeaOps/actions/runs/52123192670) | 仅两个 UI 回归文件和覆盖说明 |
| 8 | [83fe2342c52341a852650e95fd48b55ff24189c0](https://github.com/Hector-xue/IvyeaOps/commit/83fe2342c52341a852650e95fd48b55ff24189c0) | [52125214791](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125214791) | 会员实读暴露单行缺币种被汇总，补店铺及商品组保护 |
| 9 | [b816ef0e6abf3f6296906afee90c25839351d693](https://github.com/Hector-xue/IvyeaOps/commit/b816ef0e6abf3f6296906afee90c25839351d693) | [52130376280](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130376280) | 领星广告明细切店加载与身份复查 |

| 诊断次序 | 业务快照 | 固定工作流 | 诊断运行 | 设施 Quick | 目的 |
|---|---|---|---|---|---|
| 1 | 1 | [464cf505aa](https://github.com/Hector-xue/IvyeaOps/blob/464cf505aab3ef16c7561199f3e27b5376561c3c/.github/workflows/phase8.yml) | [52112759282](https://github.com/Hector-xue/IvyeaOps/actions/runs/52112759282) | [52112759099](https://github.com/Hector-xue/IvyeaOps/actions/runs/52112759099) | 初始安装脚本与旧版冷迁移 |
| 2 | 2 | [a694dfad47](https://github.com/Hector-xue/IvyeaOps/blob/a694dfad4799ad3b991ef8e9314f922185481035/.github/workflows/phase8.yml) | [52113082440](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113082440) | [52113082417](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113082417) | 首次配套矩阵、迁移和质量门禁 |
| 3 | 2 | [0b3b67d982](https://github.com/Hector-xue/IvyeaOps/blob/0b3b67d982bd32405a01c5d6227114c9bcccb8aa/.github/workflows/phase8.yml) | [52113436290](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113436290) | [52113436220](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113436220) | 原生实装、打包、冷升级和依赖 |
| 4 | 2 | [baea4dab6b](https://github.com/Hector-xue/IvyeaOps/blob/baea4dab6bc337954dd5e1d7fe9209270b1b7a42/.github/workflows/phase8.yml) | [52113833345](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113833345) | [52113833265](https://github.com/Hector-xue/IvyeaOps/actions/runs/52113833265) | 容器、指标、旧库与新库对照 |
| 5 | 3 | [4752344026](https://github.com/Hector-xue/IvyeaOps/blob/4752344026ad1e83fa02ae4265c3767560539004/.github/workflows/phase8.yml) | [52114422825](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114422825) | [52114422877](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114422877) | Windows、容器与升级重验 |
| 6 | 4 | [e6bfb58644](https://github.com/Hector-xue/IvyeaOps/blob/e6bfb58644ffa83408a782cd5def3b6789161cfe/.github/workflows/phase8.yml) | [52114916869](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114916869) | [52114916811](https://github.com/Hector-xue/IvyeaOps/actions/runs/52114916811) | 双仓门禁与原生复查 |
| 7 | 5 | [8115fc678b](https://github.com/Hector-xue/IvyeaOps/blob/8115fc678b757abccdaecdae1c4e4a23e3c0beb9/.github/workflows/phase8.yml) | [52117659787](https://github.com/Hector-xue/IvyeaOps/actions/runs/52117659787) | [52117659764](https://github.com/Hector-xue/IvyeaOps/actions/runs/52117659764) | 核心数据与安装包、跨平台配套 |
| 8 | 5 | [5dbdf13479](https://github.com/Hector-xue/IvyeaOps/blob/5dbdf134799cd9fe335e02c085a632b4ec40f7dc/.github/workflows/phase8.yml) | [52118306485](https://github.com/Hector-xue/IvyeaOps/actions/runs/52118306485) | [52118306528](https://github.com/Hector-xue/IvyeaOps/actions/runs/52118306528) | Windows 失败对照与当前冷升级 |
| 9 | 6 | [c0598509e9](https://github.com/Hector-xue/IvyeaOps/blob/c0598509e9ba510b94969f136d140cbaa763c913/.github/workflows/phase8.yml) | [52119144931](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931) | [52119144950](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144950) | 运行代码全矩阵、实际交付组件与冷升级 |
| 10 | 6 | [991c2643f9](https://github.com/Hector-xue/IvyeaOps/blob/991c2643f95cfc395f495895fd01e8067ad7a112/.github/workflows/phase8.yml) | [52120524592](https://github.com/Hector-xue/IvyeaOps/actions/runs/52120524592) | [52120524580](https://github.com/Hector-xue/IvyeaOps/actions/runs/52120524580) | 原键盘导航失败复现 |
| 11 | 6 | [db5ba7c3ad](https://github.com/Hector-xue/IvyeaOps/blob/db5ba7c3ad1869e4f3668edb2fb51219353000dc/.github/workflows/phase8.yml) | [52121553130 初次](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553130/attempts/1) / [还原补跑](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553130/attempts/2) | [52121553141](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553141) | 补 macOS 容量取消和跟踪焦点、点击 |
| 12 | 7 | [51488f7fe0](https://github.com/Hector-xue/IvyeaOps/blob/51488f7fe02ec57efad7738d12cd42a477565bb5/.github/workflows/phase8.yml) | [52123202242](https://github.com/Hector-xue/IvyeaOps/actions/runs/52123202242) | [52123202240](https://github.com/Hector-xue/IvyeaOps/actions/runs/52123202240) | 同运行代码、加强到位与聚焦断言的浏览器专项 |
| 13 | 8 | [ef552525dd](https://github.com/Hector-xue/IvyeaOps/blob/ef552525dd6f95b2902ef77614b88996656748ab/.github/workflows/phase8.yml) | [52125300402](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402) | [52125300321](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300321) | 同用例修复前后对照、完整后端平台矩阵、应用、构建、指标与工具 |
| 14 | 9 | [c7c9e4b63e](https://github.com/Hector-xue/IvyeaOps/blob/c7c9e4b63ead13bfdc686811fa05a9552e3b99c6/.github/workflows/phase8.yml) | [52130477926](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477926) | [52130477912](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477912) | 广告明细修前修后、五个后端组合的受影响模块、Linux 严格全量、应用及指标 |

Agent [首次运行](https://github.com/Hector-xue/ivyea-agent/actions/runs/52112605507/attempts/1) 的 macOS 3.12 因运行器问题取消，保留首次结论。[第二次尝试](https://github.com/Hector-xue/ivyea-agent/actions/runs/52112605507/attempts/2)补该项后共 10 项成功。没有把先前成功项再累加。检查与暂缺环境分开记录。

| Agent 托管平台 | Python 3.9 | Python 3.11 | Python 3.12 |
|---|---|---|---|
| Ubuntu | 2816 过 / 65 跳 | 2816 过 / 65 跳 | 2816 过 / 65 跳 |
| Windows | 2748 过 / 133 跳 | 2748 过 / 133 跳 | 2748 过 / 133 跳 |
| macOS | 2815 过 / 66 跳 | 2815 过 / 66 跳 | 2815 过 / 66 跳 |

每格 2881 项，日志无测试失败。Agent lint 日志通过，其自身设置为非阻塞。跳过涉及沙箱工具、浏览器、伪终端、词表及系统特有能力，日志未逐项列出全部理由。macOS 还涉及 Linux 资源限制，Windows 另有 POSIX 差异。补充 Ubuntu 环境安装所需组件后 6 个相关模块 385 项通过、零跳过，不能代替其他平台的缺项。

## 3. 失败保留与最小整改

下表按索引中的诊断运行顺序记录。作业退出非零、平台取消和工具不可识别分别保留。未修改正式标签规则，未将提交保护或测试断言降级。

| 次序 | 失败和对照 | 处置及永久保障 |
|---|---|---|
| 1 | Windows 安装器尾部正则损坏且启动段重复，PowerShell 四处解析错误。冷迁移在上级目录信任检查中止。 | 修复损坏尾段，加入语法、唯一启动及调用顺序检查。冷迁移换用可信父目录。 |
| 2 | 两组 Linux 后端各 3802 过、2 败、1 跳。Windows 3.9 为 3760/12/33，3.12 为 3766/6/33。macOS 后端排队取消。冷迁移再因源目录权限失败。 | 收件箱两项受测试目录单例影响。Windows 的 Git 路径与应用生命周期另有失败。3.9 再有撤权后重启、中文日期、三项超时和任务取消失败。保留 1 项 Agent 夹具缺失和平台跳过。冷迁移以受限创建权限重建独立测试目录。 |
| 2 | 严格工具组 3803 过、2 败。Skills 36 过。指标 42/45，DATA-018、020、022 失败。浏览器夹具 272 过，界面 108/109，UI-J05-1440 失败。含验证台的 35 条命令中 agent-settings 失败。旧仓旅程在写入保护拒绝后缺少后续路由证据。 | 诊断中安装精确 Agent 后 018 和 022 恢复，020 仍失败。新增验证台与配套包的独立对照。保留旧版原地接管失败。 |
| 3 | 冷迁移通过。实际 Windows 输入初始化失败，macOS 系统 Bash 3.2 在空数组和 nounset 下退出，初次容器诊断脚本误解释参数。Windows 扫描工具解包缺 unzip，macOS 目录扫描无结果。 | Windows 管道显式使用 UTF-8 BOM 兼容与 Base64 传递，释放临时 BSTR。macOS 保留空参数语义并使用 3.12 约束，增加系统 Bash 用例。修正诊断脚本，保留正式 Dockerfile 发布约束。 |
| 4 | 容器旧卷隔离实跑成功，组件扫描失败。新库 300 秒 11/11，旧库运行仍遭拒。收件箱和审计专项 58 项通过。 | 以独立目录消除通知状态串用，增加加密暂停管理员场景。并行核对旧版、新版和对照组。 |
| 5 | Windows 四项安装专项、实际启动及覆盖保护通过。依赖与冻结包未过安全检查。新库 11/11，但发现正在调用已失效的 Cursor 路由，返回 404。 | 去掉失效请求，加强配套页面检查。保留禁止再次引入该请求的检查，旧适配器定义仍有静态登记。 |
| 6 | 两组 Linux 和 macOS 后端各 3806 全过，应用 460 过。Windows 3.9 为 3764/10/32，3.12 为 3770/4/32。macOS 原生安装未获运行器。工具清单检查发现少收集 5 项 Trio 视觉测试，新增 1530、丢失响应 0。指标 44/45。浏览器 272 过，35 条命令均成功，UI-J05-1440 再次失败。 | 安装 Trio 保留原用例。Git 测试区分平台分隔符、Windows 非法文件名和合法路径，保留原箭头解析。隔离前创建事件循环，保留网络禁用约束。补缺币种与显式美元两套 DATA-020 断言。 |
| 7 | 两组 Linux 各 3814 过，应用 460 过，工具 3814、Skills 36 全过，少收集 0、新增 1533、丢失响应 0。Windows 3.9 为 3776/6/32，3.12 为 3781/1/32。macOS 后端排队取消。指标 45 与下载 4 通过。浏览器 276 过、109 个界面用例成功，agent-settings 返回 1。 | Windows 两端仍有启动身份失败，3.9 另有飞书、超时和取消失败。三平台实际安装与两种冻结包健康检查有成功证据，安全结论仍失败。会员误报的修复前后对照见专项。 |
| 8 | Windows 13 项定向用例在 3.9 失败 7 项、3.12 失败 1 项。3.9 子进程不传 SYSTEMROOT 时退出 1，传入后 0。3.12 两者均 0。3.9 同轮取消 3/3 丢失，3.12 为 3/3 保留。3.9 单测顺序变化另暴露导入时无事件循环。 | 只给合成子进程保留必要系统变量。平台身份查询改为读取当前进程 SID，避免禁用子进程时调用 whoami 失败。新增和系统身份对照及空值拒绝。飞书中文后缀移出 strftime，精确核对北京时间。BI 用例在运行循环导入。 |
| 9 | Windows 两个版本各 16 项专项全过。严格后端和新库组通过，历史契约、原生包安全及容器安全仍失败。 | 对 Python 3.9 至 3.11 的 I/O 等待保留外部取消与总时限，耗尽预算时拒绝新工作，维持超时终止和回收。3.12 保留原实现。新增同时完成、已超时和取消回归。其他版本未获同等平台实证。 |

Windows 变化仍核对目录、文件身份和当前用户。对应的系统接口为 [GetTokenInformation](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-gettokeninformation) 和 [ConvertSidToStringSidW](https://learn.microsoft.com/en-us/windows/win32/api/sddl/nf-sddl-convertsidtostringsidw)。对照 [第六笔快照差异](https://github.com/Hector-xue/IvyeaOps/compare/f4d9150fcf8b620c1eec977f34ecf34563e7a68b...cad026b72802e23f45c5188c8ff82a722745b6c7)及[从原始候选开始的净差异](https://github.com/Hector-xue/IvyeaOps/compare/2a77b7e5d35bf283ce6d64fb160e41a4601bf0ee...b816ef0e6abf3f6296906afee90c25839351d693)可复核永久用例和兼容边界。

## 4. 快照 6 实跑矩阵与快照 7 的复验边界

[配套诊断](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931)首轮 29 个作业中成功 16、失败 10、平台取消 3、整作业跳过 0。逐项检查作业步骤和工件。16 个依赖组的汇总要求全成功，实际退出失败。[汇总作业](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161170594790)另一步能读到同一尝试的 Linux 严格清单、5 组平台、应用和 5 个专项的回执，两个 Windows 各 32 个暂缓 ID 在 Linux 均有通过记录。该交叉检查不能替代 Windows 本机或取消的 macOS 作业。

| 目标 | 实际完成 | 未过判据 |
|---|---|---|
| Ubuntu 22.04 Python 3.9、ubuntu-latest Python 3.12 | 各 3817 过、0 败、0 跳。3.12 app/tests 另 460 过。 | 无此组失败 |
| macos-latest Python 3.12 | 3817 过、0 败、0 跳。 | 原矩阵不含 macOS 3.9，不主张该组合通过 |
| windows-latest Python 3.9、3.12 | 各 3785 过、0 败、32 跳。两组实际执行后的门禁均报错。另 16 项兼容测试各全过。 | test_pty_eof 的真实 POSIX PTY 测试不在门禁允许范围内。未扩充允许范围。另有终端帧等未执行 |
| 前端、Node、语法 | 类型、生产构建、错误提示与智能体中立检查、Node 独立脚本、ruff、PowerShell 语法通过。 | 生产构建的分块告警保留 |
| 浏览器 | [回执](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161160964697)含 276 项验证台、109 项 UI、2 项对照通过和 8 张合成图。35 个命令中 34 个成功。 | agent-settings 退出 1。早先快捷键失败仍有独立复现。真实桌面与手机设备未签核 |
| 数据和工具 | 45 个指标、4 个下载、3817 项严格 Linux、36 项 Skills、4 组变异检测通过。清单新增 1536，移除 0，丢失响应 0。 | 561 个工具场景 69 PASS、492 PARTIAL，不能计为全量行为验证 |
| 契约与历史 | 379 输入、两种历史库 7 场景各 3 遍共 42 份核验通过。新库 15 秒 11/11，收件箱、设置审计、授权和 BI 专项 59 过。 | 旧库启动时保护拒绝直接接管，旅程未完成并缺少路由等后续产物。历史升级单项通过不能弥补。保留 FLOW-READS、FLOW-BI、FLOW-LOAD |
| 安装及恢复 | Linux 到 Windows、Linux 冷升级通过。Windows 和 Linux 原生与 Windows 冻结包进入安全步骤。 | 5 个作业未获安全通过，包括上述三项、容器及依赖。另有 macOS 三项未分配运行器，后续单列 |

Windows 两格每格跳过 agent_backends 12、cli_accounts 4、custom_cli 3、limit_resume 1、pty_eof 1、secrets_at_rest 1、terminal_frames 10。不同操作系统的安装、打包和工具依赖只执行本平台分支。短期检查不会开启全套发布步骤。无测试列表的作业只据其实际命令、退出码和输出判定。没有公开原始异常上下文、登录材料或明细。安全失败后未绕过门禁。

- 第 10 次诊断保持原 UI-J05。390 成功，1440 三遍有一次在第 138 行首次聚焦失败。第 11 次增加事件观测，复现 Ctrl+K 没有被接收，另一次在 Enter 后未抵达仓库。agent-settings 3/3 在第 170 行选择 Claude 时未能确认按钮落点。独审发现打开设置卡后有延后平滑定位，可能覆盖测试自己的居中滚动。
- 第 12 次只改测试和公开覆盖说明。等待市场页可见，要求两次聚焦及所选文本正确。设置页在原四秒内先核对卡头到达位置与命中，再居中选择按钮，保留稳定 180 毫秒和三个可信鼠标事件断言。没有改产品输入处理。极早按键仍可能落在页面就绪之前。
- [专项结果](https://github.com/Hector-xue/IvyeaOps/actions/runs/52123202242/job/161172616818)在快照 7 逐一核对快照 6 的 client/src、server、scripts、skills 和工作流无变更，3 次触屏宽度、3 次桌面宽度键盘旅程及 3 次完整设置测试均成功。快照 7 未重跑整套门禁。所有前置、后续快速检查通过，旧失败持续留档。

### 快照 8 的结算复验

[第十三次诊断](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402)重新固定两个仓库的实际 SHA。会员实读发现网页结算只有一行时会误用缺币种的原值，影响店铺合计和单个商品组。原聚合函数允许单行通过，调用方没有区分原值和看板合计。本次仅在网页看板保护金额，保留原始报表和数量。新增原始金额与工具同口径、逐商品单行、明确币种零值与亏损三个用例。[修前二败一过、修后三过](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402/job/161179349975)，同批隔离实数复验分组差异归零。对照[业务提交](https://github.com/Hector-xue/IvyeaOps/commit/83fe2342c52341a852650e95fd48b55ff24189c0)和[核心专项](../phase7/CORE_DATA_ACCURACY_REVIEW.md)。

| 该次作业 | 实际结果 |
|---|---|
| 代码规范、前端与对照 | ruff、前端类型和构建、修前修后对照成功，分支快速检查均成功。 |
| Linux 3.9 与 3.12 | 各 3820 过、零跳过，应用测试另 460 过。 |
| Windows 3.9 与 3.12 | [3.9](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402/job/161179349996)、[3.12](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402/job/161179350051)各 3788 过、32 跳、0 用例失败。两组门禁均拒绝 test_pty_eof 的 test_closed_slave_yields_exact_exit_once 跳过。对比工件，两组跳过集合相同，按文件计数与快照 6 相同。 |
| macOS 3.12 | [未获得托管机](https://github.com/Hector-xue/IvyeaOps/actions/runs/52125300402/job/161179350097)，平台取消。未生成后端结果，不能引用老提交替代。 |
| 业务指标、工具和 Skills | 指标 45 过，严格后端 3820 过、Skills 36 过，4 个变异被检出。工具清单 561 项中 69 PASS 和 492 PARTIAL。 |

11 个作业中 8 成功、2 失败、1 取消，整作业跳过 0。四份完成的平台回执覆盖同一组 3820 个测试编号。实收四个平台、应用、工具、指标和前端共 8 个工件。一个 Windows 汇总中的日志标记有两处 Traceback 和 ValueError，脱敏工件无法独立还原其全文。JUnit 不含失败用例，明确退出非零的步骤为执行清单检查。Actions 对部分 Node 20 动作在 Node 24 上执行有弃用提示。这是受变更影响的补充诊断。本次保留项目后端支持矩阵和实际执行门禁。未修改正式工作流、已有测试范围或发布条件。没有把不同快照的原生安装、浏览器、跨系统恢复、安全和完整必需作业并成同版通过。依赖未变，发现仍阻断。定版后应完成同一配套提交的全部正式检查及独立复核。

### 快照 9 的广告明细复验

[第十四次诊断](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477926)固定最终配套 SHA。实读发现跨店加载首行的等待比首次加载短，实际曾在失败后一瞬间看到表格。只统一首次和切店后可见首行的等待上限为 30 秒。保留整个任务时限、权限、身份、时期、分页、防重、质量和错误处理。没有调整供应商账号权限、测试超时或允许跳过项。[产品和用例](https://github.com/Hector-xue/IvyeaOps/commit/b816ef0e6abf3f6296906afee90c25839351d693)及[前后对照](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477926/job/161195927919)可复查。

本次共 11 个作业，全部成功，整作业跳过 0。实收 9 份工件，覆盖 5 组平台、应用、指标、工具和前端。Linux 3.9、3.12，Windows 3.9、3.12 及 [macOS 3.12](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477926/job/161195927876) 均实际执行 test_lingxing_web_evidence、test_web_operations、test_store_amounts、test_data_gateway 四个受影响模块。逐份比对 JUnit，五组用例编号集合一致，各 216 过、0 败、0 跳。[等待与店铺漂移对照](https://github.com/Hector-xue/IvyeaOps/actions/runs/52130477926/job/161195927919)覆盖两例，旧版 1 败、1 过，修复后 2 过。Linux 3.12 严格后端 3822 项、Skills 36 项、应用 460 项、指标 45 项均通过。4 个变异全部检出。工具清单 561 项中 69 PASS、492 PARTIAL。前端类型、静态检查、生产构建和 ruff 成功。真实广告商品在修后通过原切店步骤，后续筛选重绘在内存压力下中断，未得到有效新快照。另两个未完成的明细范围没有重放。

本轮为增量诊断，配置了项目规定的五种操作系统与 Python 组合，实际执行范围见上文。它不覆盖 Windows 整套测试、旧版全量恢复、交付物、供应链或全部发布门禁。快照 8 的 Windows 执行清单失败和平台取消完整保留。

## 5. 安装、升级和原生恢复

以下为快照 6 及更早快照的交付试验，快照 8 和 9 未重新打包。部署、依赖与安全结论仍须在最终交付物复验。

- [Linux 原生](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720995)、[Windows 原生](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720839)、[macOS 后续原生](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553130/job/161167364861)在标准托管机上实际安装。三端 Python 3.12 环境均有精确 Agent 身份、依赖闭包、MCP 正反调用、两次健康启动和拒绝覆盖已有安装的验证。Windows PowerShell 安装专项 4 过，POSIX 系统 Bash 专项通过。健康探针关闭启动期后台任务。未在真实旧电脑执行完整就地升级，也未部署生产系统服务。
- [Linux 导出](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720940)与[Windows 恢复](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159868586)核对同一合成档案，含 SQLite、嵌套文件、测试密钥解密、错误口令和试运行不落盘。早期快照 Windows 和 macOS 均有 3 文件、3 行的正例。该档案不能证明整套旧工作站及设备绑定资料均可恢复。
- 快照 6 的 macOS 首轮有原生、应用包和迁移三项因未获得托管运行器取消，注释明确提到 ARM64 容量受限。三项定向补跑沿用相同源码和 Linux 档案，原生实装成功但安全检查失败，其余两项再次取消。[再单独补跑迁移](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553130/attempts/2)仍未取得 ARM64 运行器，[注释](https://github.com/Hector-xue/IvyeaOps/actions/runs/52121553130/job/161173729305)确认由平台取消，未继续重复触发。
- [Windows EXE](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720833)和快照 5 的 macOS APP 有冻结程序内嵌 Agent 运行及健康响应。只证明 agent-serve 健康探针，未覆盖完整桌面使用、签名、公证、Keychain、Intel Mac、旧快捷方式、自动启动、各类安装器卸载及灾难恢复。
- [容器诊断](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720959)按固定配套构建独立诊断镜像，检查安装来源、锁及依赖。在禁网下用新数据卷和控制卷执行登录、写入合成历史、销毁重建及核读。真实旧版生成的非空旧卷被拒绝，旧 UID 无法追加到新卷。未走正式发布 Dockerfile 的标签入口，未验证同时回滚两个卷、同 UID 或特权旧写端。

### HIST-OLD-03 仍为 P0

[快照 6 冷迁移](https://github.com/Hector-xue/IvyeaOps/actions/runs/52119144931/job/161159720863)沿用真实 v1.14.1 和合成数据。旧端在其有权限的对照副本仍可写，同权限升级拒绝。三种非特权身份、两次换代后，旧身份恢复、追加、清空受保护代均被拒绝。检查仍持有句柄、删除、授权撤销、任务取消、冲突重放、停机封存、低空间和中断注入及重启核账。末段先篡改技能再写登录资料，两项没有分离复位，不能独立归因于后一项。早期丢失新数据的同权恢复反例仍成立。

必须另有可信最新原件及代次，继续证明旧端确实失去写权限、同权和特权场景有独立保护、最新数据不丢、已删及已撤销内容不复活、在途任务与回执不重复。文件中断注入不覆盖物理掉电、整卷同时退回、首次建库断电、实体设备丢失或异地恢复。

### AUD-01 及权限仍未关闭

设置收据异常恢复 12 项、迁移审计 17 项、旧 BI 访问 13 项通过。保留替换后提交失败、重放与结果不明的证据。只补记已观察到的未知状态，文件、数据库和独立审计没有共同的原子提交。无历史收据、跨存储同时回退仍不可追证。撤权、会话、WebSocket 和重启回归只证明已覆盖的模拟情形。跨账号、旧客户端、离线配对端、迟到回执、外部任务终态和真实跨设备重新连接仍需核销。

## 6. 依赖和实际交付组件安全

| 实测对象 | 证据及未关闭问题 |
|---|---|
| 前端及 Python 锁 | npm audit 当次为 0。pip-audit 对当前 Python 依赖和三平台 3.12 锁仍检出 Pillow 13.0.0 [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)。核对时未列修复版。未证明产品可被利用，也未排除间接调用。 |
| 实际安装 | Linux、macOS 原生各有 Pillow 命中。Windows 13 条原始记录涉及 Pillow 和 pip 25.0.1，按包、版本和公告 ID 共 7 个组合。非索引来源的 Agent 从普通包索引检查中排除，另核对其来源与实装身份，未证明全部组件无漏洞。 |
| 兼容环境 | 快照 2 的 Linux 3.9 实装 8 包 121 条、84 个去重公告 ID，3.10 为 3 包 60 条、52 个 ID。含安装工具，跨环境重叠。前轮 75、43、1 个 ID 是不同时间及集合，不能相减得到修复量。3.11 在 Agent 矩阵中实跑，未取得 Ops 全套 3.11 交付物证明。 |
| 浏览器及媒体 | 实装 3.12 采用 Playwright 1.66.1 和内嵌 Node 26.15.1，Linux Chrome 159.0.8154.58、FFmpeg 9.0.2，Windows、macOS 见 Chrome 159.0.8154.59，macOS ARM64 FFmpeg 9.0。3.9 的 Playwright 1.60 和 Node 24.15.0 仍需单列。镜像 Chromium 156.0.8078.159 的离线页可运行。启动、摘要和版本不等于完整浏览器、媒体、系统动态库安全审计。 |
| 冻结包 | Windows PYZ 3335 模块、映射 54 包、未映射 2 个非标准根。快照 5 macOS 为 3314、53、3。两种映射均命中 Pillow。Trivy 未从解包目录产出可判定结果，不能记为零。未完成每个归档内动态库和捆绑二进制的完整清单及签名核验。 |
| 实际容器镜像 | 核对工具摘要后使用 Trivy 0.77.0，348 个组件、838 条命中、436 个不同公告 ID。严重 1、高 109、中 351、低 316、未知 61。严重项为 libxml2 [CVE-2026-6653](https://security-tracker.debian.org/tracker/CVE-2026-6653)。这是扫描匹配，不能据此推断实际可利用性。 |

DEP-01 和 DEP-02 继续阻断。需在不移除原支持环境的情况下处置高风险依赖、确认修正路径，补齐各交付形态的清单、签名、组件来源、更新后的同版复扫和独立复审。未将 npm 的零结果外推到 Python、二进制或镜像。

## 7. 长稳、独立复核与正式交付前提

第七阶段长稳先核查运行及资源。因独立工作台和该任务共用互斥资源，按补充授权用原控制器停止。未修改运行中候选、数据或保护阈值。2026-12-27 UTC 12:41:35 至 13:24:46，状态 STOPPED，内外退出码 2，两个子段均为 0。实际工作 2577.291 秒，末次采样 2554.275 秒，86 轮、344 回执。最大采样间隔 30.129 秒，峰值 RSS 145874944 字节，CPU 3.27%，文件描述符 63。重启 5.006 秒，核对会话、历史、回执和中断任务。未达 86400 秒。原证据保留，不能拼接。后续代码涉及授权、进程和启动身份，需最终配套重做完整 24 小时。

本轮独立复核覆盖候选树、版本映射、旧仓隔离边界、组件安全输出、Windows 补丁、浏览器时序和会员授权解释。复核提示超时预算耗尽仍可开始工作，已纳入快照 6 修复及回归。另独立检查快照 8 的金额、可用计数、工具和前端路径，确认缺币种按组停算的边界。复核也确认原生健康探针和冻结包、迁移小样本的证明范围有限。独立读日志时一次文本解析进程占用约一个核心约 90 秒，核对后仅停止了该解析进程。该时段原长稳已经停止，未据此排除并行资源影响。没有外部发布签核。

正式交付的 Agent 必须由另行授权的新版本标签指向包含 3aaded49 全部修复及必要版本变更、已复审的提交。当前正式配置依赖语义版本标签，未取得可用的新配套版本，不能回退使用 v1.17.1、默认最新或改写仓库变量。必须再核对解引用 SHA、实装包、安装来源、MCP、签名、软件物料清单和最终交付的每一平台。诊断内的精确 SHA 不替代正式流程。

**放行条件尚未满足。** 除上述 P0、历史与依赖安全、权限、旧写端、真实灾备、最终同版证据和长稳之外，会员原件对账、AI 事实依据和任务完整性、图片规格与真实素材一致性、关键交互及实体设备仍有缺口。此前十二个跨系统业务目标完整签核仍为 0/12。没有可用授权或额度的服务单列。必须补齐全部必要作业与缺失证据、独立复审并另获正式授权。停留在第八阶段，维持 NO-GO。
