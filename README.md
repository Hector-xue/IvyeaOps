[![IvyeaOps · 亚马逊 AI 运营工作台](docs/brand/cover.png)](https://ivyea.com/ops/)

# IvyeaOps

**把选品、上新和广告复盘交给同一支 AI 运营团队。** 在任务台写下目标，让数字员工查看数据、讨论分歧、拆解工作。你可以检查它们用了哪些资料，修改交付物，决定哪些调整值得执行。

[产品官网](https://ivyea.com/ops/) · [下载正式版](https://github.com/Hector-xue/IvyeaOps/releases/latest) · [快速开始](#快速开始) · [使用手册](docs/USAGE.md) · [参与开发](CONTRIBUTING.md) · [AGPL-3.0](LICENSE)

> **版本说明**　[正式版 v1.14.1](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.1) 内置 [IvyeaAgent v1.17.1](https://github.com/Hector-xue/ivyea-agent/releases/tag/v1.17.1)。支持 Windows、macOS 和 Linux 自部署，电脑与手机通过浏览器访问。文末的[开发预览](#开发预览)尚未发布。

![任务台里的广告巡检对话、执行步骤和可下载的分析结果](docs/assets/screenshot-console.png)

*任务台演示。文中界面采用虚构数据，截图所示版本与实际安装版本可能不同。*

## 从一个真实的运营问题开始

> 「上周哪些搜索词花了钱却没有带来订单？先检查归因窗口和库存，把值得否定的词和还需观察的词分开，附上依据。」

1. **先核对数据。** 在「我的店铺」选择店铺、授权来源和时间范围，查看搜索词、投放与广告活动。确认所需报表已齐，再让广告员分析。
2. **邀请同事一起判断。** 在「Bot 中控台 → 数字员工」请广告员和数据员一起讨论。可以先读主持人整理的结论与分歧，再展开原话。讨论只生成文字，会消耗模型额度。
3. **把判断变成工单。** 复查词、商品、竞价和预算，将合适的建议转为工单，登记人工处理结果。满足条件的 SP 调整可交给线上复核。真实写入需要相应授权和确认。
4. **回到经营数据。** 用「经营分析」查看销售、流量、广告及利润，按店铺或 ASIN 查明细，选择上一期对照，或导出 CSV 复算。

[广告规则与复盘](docs/AD-RULES.md) · [数字员工操作指南](docs/DIGITAL-EMPLOYEES.md) · [领星接入](docs/lingxing-erp-guide.md)

## 快速开始

首次使用选择完整的工作台包。Windows 本机数据仓助手是配套组件，单独下载它无法启动完整工作台。

| 平台 | 正式版下载 | 启动方式 |
| --- | --- | --- |
| Windows x64 | [IvyeaOps-Windows-x64.zip](https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps-Windows-x64.zip) | 完整解压，双击 `IvyeaOpsServer.exe`。已包含运行环境 |
| macOS | [IvyeaOps-macOS.zip](https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps-macOS.zip) | 解压后启动 `IvyeaOps.app`，按系统提示核对来源 |
| Linux | [IvyeaOps.zip](https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps.zip) | 使用下方命令，准备 Python 3.9+、venv、curl 和 unzip |

Linux 发行包已带前端构建产物。请在新的安装目录执行，升级先看[备份与运维](docs/OPERATIONS.md)。

```bash
curl -fL https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps.zip -o IvyeaOps.zip
unzip IvyeaOps.zip && cd IvyeaOps
bash scripts/install.sh && bash scripts/start.sh
```

打开 <http://127.0.0.1:8001>，按首启向导创建或登录管理员账号，选择 AI 模型。想先熟悉查询和展示，可以打开「本机数据仓 → 查数据 → 演示」。正式查询前再连接相应的账号或 API。

- **手机访问**　先在电脑或服务器上部署。在受控网络中配置可访问的 HTTPS 地址和允许的来源，再用手机浏览器打开该地址。手机上的 `127.0.0.1` 指向手机自身。
- **安装与排障**　[Windows 指南](docs/windows-install.md) · [服务器部署](docs/INSTALL.md) · [配置项](docs/CONFIG.md) · [常见问题](docs/TROUBLESHOOTING.md) · [版本记录](CHANGELOG.md)

## 一张工作单跟进新品上市

在「数字员工 → 新品上市」输入品类词、类目编号或参考 ASIN，也可以复用之前的产品定义报告。核对站点、样本与预计用量，再决定是否发起分析。

| 角色 | 你可以交给它的工作 |
| --- | --- |
| 选品员 | 从同类商品、价格带、差评与关键词中找规格差异，整理目标售价及风险。你来确认最终规格 |
| 上架员 | 将产品定义带进 Listing 工作台，整理标题、五点和描述，核对商品图片、分镜与刊登资料 |
| 广告员 | 按意图和匹配方式整理关键词，准备竞价与否定词，生成可检查的 SP 广告草稿 |
| 数据员 | 检查来源和采集记录，协助辨别缺失字段与可用样本，跟进数据是否需要刷新 |

工作台支持单聊、多 Agent 群聊、派工作单与复验。也能在任务台输入 `/bot` 加目标。讨论记录可以继续拆成任务卡，交给不同角色执行。实际刊登和广告投放分别确认。

![Listing 工作台中按分镜组织的商品图、素材与质检信息](docs/assets/screenshot-listing-main-images.png)

[图文工作台](docs/listing-visual-studio.md) · [新品上市与协作](docs/DIGITAL-EMPLOYEES.md)

## 从数据到决策

**本机数据仓** 可以按 ASIN、商品链接、关键词或店铺查记录。先看可复用的数据，再按权限补查。网页账号、官方 API、MCP 与自建 REST 接口各有独立的能力和使用条件。

- **领星 ERP**　经营分析和店铺看板可选择本机账号或 API。产品表现、结算利润、FBA 库存与广告报表各有用途。下决定前请核对来源、时区、报表期间、金额币种与广告归因范围。
- **卖家精灵**　授权后，可在市场看板和分析工具中使用可获得的商品、竞品与关键词资料。第三方估算销量与店铺成交量要分开看。当前页样本仅代表本次采集到的商品。
- **更多来源**　按能力选用 Sorftime、Helium 10 或自建接口。登录、账号权益、页面版本及网络条件都会影响结果。部分接口有调用费用或点数限制。

日均销量如果来自可售库存与历史供货天数的反推，只能用作估算。对比广告报表前应看实际起止日期。即使都选了「近 7 天」，覆盖区间也可能不同。

![经营分析中的销售、广告、利润指标与期间对比](docs/assets/screenshot-bi.png)

[本机数据仓使用指南](docs/DATA-GATEWAY.md) · [Windows 助手](https://github.com/Hector-xue/IvyeaOps/releases/latest/download/Ivyea-Windows-Local.zip) · [数据仓 PDF](https://github.com/Hector-xue/IvyeaOps/releases/latest/download/Ivyea-Warehouse-Guide.pdf)

<details>
<summary>展开查看店铺广告、人工审批、能力市场与知识库</summary>

**我的店铺**　查看活动花费、转化、预算与建议。还能检查库存、补货、促销和结算明细。

![店铺广告看板及活动明细](docs/assets/screenshot-cockpit-ads.png)

**收件箱与待审批**　查看工单、待确认的操作、买家来信、ASIN 异动和数据源故障。

![人工审批界面](docs/assets/screenshot-approvals.png)

**能力市场**　管理 Skills、MCP 数据源和外部智能体，把可复用的流程交给任务台。

![能力市场中的技能](docs/assets/screenshot-capabilities.png)

**知识库**　检索团队资料，检查知识卡来源、时效、冲突与待审核变更。

![知识库中的知识卡与来源](docs/assets/screenshot-knowledge.png)

</details>

## 工具与自动化

| 场景 | 工作台入口 |
| --- | --- |
| 发现机会 | 市场调研、竞品和关键词跟踪、选品分析、ASIN 审计、评论聚类与打法推荐 |
| 制作内容 | Listing 文案、主图与 A+ 素材、批量图片翻译。交付前逐张核对产品细节和译文 |
| 跟进日常工作 | 定时巡检、库存预警、补货建议、买家来信分类和草稿。按任务检查运行记录和待处理项 |
| 接入模型与工具 | 内置 IvyeaAgent，也能接入 Codex、Claude Code 等已安装并授权的 CLI。可选模型、推理档位与工具取决于具体引擎 |
| 运维与协助 | 服务器终端、资源监控与可选的 Windows 电脑节点。节点需要另行配对和授权 |

[外部集成](docs/INTEGRATIONS.md) · [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) · [Windows 节点](https://github.com/Hector-xue/ivyea-agent/blob/v1.17.1/docs/DESK.md)

## 开发预览

以下变化已在开发候选中实现，仍在验证，**未包含在 v1.14.1 正式包中**。

- 核查领星网页报表声明的币种和日期。经营明细补充广告销售额、ROAS 与结算毛利，CSV 标示数据缺口和空表类型。
- 区分换算金额与原币预算，标注库存反推的日均值，增加当前授权下最近一次成功读取时间。
- 优化网页取数排队和卖家精灵反查分页。大批量取数、部分广告明细与不同账号页面下的覆盖情况仍需验证。

实际经营决策请回到供应商原报表核对。缺少可靠币种、日期或采集范围时，先补齐依据，再做金额汇总和跨期比较。

## 团队使用与安全

- **权限**　同事可申请注册，由管理员审批，按板块授权。内置运营专员、运营主管、设计、技术助理、客服五种岗位预设。管理员可使用服务器终端，按主机管理权限分配。
- **写入**　领星接口写入默认关闭，开启时检查店铺白名单、改动幅度、复核与确认设置。网页中的「保存」或「提交」可能立即生效，请在供应商页面复查对象和金额。
- **数据**　工作台自托管。使用外部模型、图片服务、CLI 或数据源时，相应内容可能发送给服务提供方并消耗额度。先确认授权范围和费用，再提交材料。
- **备份**　`server/.env` 与 `data/` 请勿提交。备份时保护 `data/.master.key` 和配置，使用自定义 `IVYEA_OPS_DATA_DIR` 时按实际位置备份。复查审计流水和诊断包，分享前先脱敏。

漏洞请按 [SECURITY.md](SECURITY.md) 报告。

## 架构与贡献

浏览器运行 `client/` 下的 React、TypeScript 与 Vite 前端。`server/` 下的 FastAPI 托管构建产物并提供业务接口，向下连接本地数据、智能体与供应商。`scripts/` 存放安装和启动脚本，`deploy/` 提供部署模板。

从源码构建需要 Python 3.9+ 和 Node.js。前端锁定的 Vite 支持 Node 18 或 20 及以上，建议选择仍在维护的兼容版本。按[安装指南](docs/INSTALL.md)准备环境，再读[贡献约定](CONTRIBUTING.md)、[协作规范](AGENTS.md)和[设计决策](docs/decisions/)。

## 交流与反馈

在 [GitHub Issues](https://github.com/Hector-xue/IvyeaOps/issues) 提问或报错，请附版本、平台、复现步骤和脱敏后的诊断信息。项目由个人维护，问题处理时间视实际情况而定。

<details>
<summary>微信群、公众号和商业合作</summary>

微信交流群「Ivyea 的精神股东们」可交流使用经验。群码过期时请通过公众号获取新码。

<img src="docs/assets/wechat-group-qr.png" alt="Ivyea 微信交流群" width="210" />
<img src="docs/assets/wechat-official-account-qr.jpg" alt="Ivyea 公众号" width="180" />

私有化部署、定制报表与数据源对接、二次开发支持，可在公众号留言「商业合作」，附需求和现有环境。

</details>

## 致谢与许可证

- 「外部智能体」界面基于 [CloudCLI UI](https://github.com/siteboon/claudecodeui) 修改，遵循 AGPL-3.0。
- [Hermes Agent](https://github.com/NousResearch/hermes-agent) 可作为独立外部程序使用。本仓库未包含其源码。
- 感谢 FastAPI、React、Vite、xterm.js 等开源项目。

本项目使用 [AGPL-3.0](LICENSE)。修改后通过网络向他人提供服务时，请按第 13 条向相应用户提供对应源码。

[Ivyea 产品门户](https://ivyea.com/) · [IvyeaAgent](https://agent.ivyea.com/) · [为项目点 Star](https://github.com/Hector-xue/IvyeaOps/stargazers)

<details>
<summary>请作者喝杯咖啡</summary>

<img src="docs/assets/wechat-pay-qr.png" alt="支持作者的微信收款码" width="210" />

</details>
