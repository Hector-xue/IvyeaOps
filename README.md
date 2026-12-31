[![IvyeaOps](docs/brand/cover.webp)](https://ivyea.com/ops/)

**简体中文** · [English](README_EN.md)　　[下载安装](https://ivyea.com/deploy.html) · [28 秒实录](https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4) · [使用手册](docs/USAGE.md)

# IvyeaOps · 亚马逊 AI 运营工作台

[下载手机和桌面客户端](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.3) · [多设备使用指南](docs/decisions/0143-companion.md) · [Android 客户端](apps/android/README.md) · [桌面客户端](apps/desktop/README.md)（Android 和 Windows x64 支持应用内使用，多台电脑可独立登录。需连接已运行的工作台）

**开源，可自托管。** 卖家和运营团队可以在自己的电脑或服务器上复盘店铺，用自然语言派任务，核对原始报表、工具调用和待复核的工单。

[Windows x64](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-Windows-x64-v1.14.8.zip) · [macOS（Apple Silicon）](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-macOS-v1.14.8.zip) · [Linux](#linux) · [v1.14.8 发行说明](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8) · [AGPL-3.0](LICENSE)

<a href="https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4"><picture><source media="(max-width: 540px)" srcset="docs/demo/ops-phone.webp"><img alt="经营分析 · 30 天销售趋势 · 30-day sales trends" src="docs/demo/ops-bi.webp"></picture></a>

[桌面原图](docs/demo/ops-bi.webp) · [手机视图](docs/demo/ops-phone.webp) · [在官网试算广告目标](https://ivyea.com/ops/#workflow)

> v1.14.1 实拍。两家虚构店铺、12 款商品、180 天明细。经营分析由后端查询演示仓。店铺连接、名册状态和广告建议使用演示响应。录像停在预算复核，没有连接真实卖家、调用付费模型或修改广告。

## 从一笔广告费开始

**「昨天花费涨了，订单没跟上。先查哪条广告？」**

在「任务台」写明店铺、站点、日期和目标，要求只分析。先看经营分析的广告趋势和同期对比，再让广告员按活动拆花费、点击和归因订单。授权中有搜索词报告时，继续查高花费无订单的词。缺报表就先补齐，别把尚未归因的订单当成零。

[![两店投放与展开的收纳包活动](docs/demo/ops-campaigns.webp)](docs/demo/ops-campaigns.webp)

把窗口拉到近 7 天，两店合计 ACOS 是 **17.6%**。只看 8L 旅行收纳包的自动投放，246 次点击带来 7 笔广告订单，花费 168 美元，广告销售额 279.93 美元。**168 ÷ 279.93 ≈ 60.0%**。整体数字掩盖了这条活动。

目标若为 28%，在广告销售额不变的假设下，七天对应花费为 78.38 美元。这是复盘参照。另一个决定是要不要把日预算从 30 降到 25.50 美元。先核对利润、转化和促销，再决定保留原值、调整竞价或整理否词清单。

![日预算草案，等待人工复核](docs/demo/ops-ticket.webp)

**交付给主管** 一份列出证据和待补数据的诊断，以及按活动分开的调整草案。[本机工单和线上复核](docs/DATA-GATEWAY.md)有不同权限，执行后还要回查平台回执和后续表现。

## 把选品结论带到上架

**「美国站要不要做 8L 收纳包？哪些规格值得打样？」**

1. 在 **Bot 中控台 → 数字员工 → 新品上市** 试填品类词或参考 ASIN，先估算 Sorftime 点数。选品员从市场样本、竞品价格、关键词和差评里找机会，整理成产品定义书。把防水、拉链等需求列作待验证项，别照搬竞品参数。
2. 确认规格，建立独立 Listing 项目。打样、采购和发货由团队在线下完成。上传有权使用的实拍，核对尺寸和包装清单，再让上架员起草标题、五点、描述和搜索词。
3. 在 [Listing 工作台](docs/listing-visual-studio.md)检查主图、A+ 分镜和多站点译文。逐张对照实物，复核合规与库存，再决定是否提交。用同一张[工作单](docs/DIGITAL-EMPLOYEES.md)追踪卡片、产物、发布回执和广告起步。

![新品上市的起点与任务进度](docs/demo/ops-launch.webp)

在[AI 购物推荐监测](docs/shopping.md)添加同类商品，比较 Amazon Alexa 在不同购物问题下的推荐，点开商品卡核对顺序和理由。修改 Listing 后可按相同问题复测。采集使用 Pangolinfo 积分，默认关闭定时。

## 晨会前，先把问题分给合适的人

**「两家店近 30 天销售额 217,744.04 美元。哪些 ASIN 今天最需要处理？」**

按店铺和 ASIN 对比上一期的销售额、流量、广告和预估毛利，结合库存快照、补货周期与促销日历，导出明细。让数据员核对更新时间，广告员查花费，选品员和上架员补充市场及页面判断。

![Bot 中控台中的四个岗位](docs/demo/ops-staff.webp)

查看[手机广告视图](docs/demo/ops-phone-ads.webp)。在「一起讨论」选至少两位可用员工，读主持人汇总的结论和分歧。讨论消耗模型额度，只产出文字。需要执行时点「做成工作单」，核对目标、分工和验收条件。在任务台跟进多步工具调用，核对报告、文件与执行结果。把反复用到的检查做成 Skill，配置自动化前先用一间店验证数据口径。

## 第一次运行

从 [v1.14.8](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8) 下载并完整解压，核对 [SHA256SUMS.txt](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/SHA256SUMS.txt)。Windows x64 双击 `IvyeaOpsServer.exe`，最小化可保持运行，关窗会停止服务。Apple Silicon Mac 打开 `IvyeaOps.app`，按系统提示确认来源。关窗后服务继续运行，点 Dock 图标恢复窗口，按 ⌘Q 停止服务。预构建桌面包无需单独安装 Python 或 Node。

### Linux

在空目录运行。准备 Python 3.9+（建议 3.12）、venv、curl、unzip 和 sha256sum，安装依赖需要联网。

```bash
base=https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8
curl -fL "$base/IvyeaOps-v1.14.8.zip" -o IvyeaOps-v1.14.8.zip &&
curl -fL "$base/SHA256SUMS.txt" -o SHA256SUMS.txt &&
grep -F '  IvyeaOps-v1.14.8.zip' SHA256SUMS.txt | sha256sum -c - &&
unzip IvyeaOps-v1.14.8.zip &&
cd IvyeaOps &&
IVYEA_GH_PROXY=none bash scripts/install.sh &&
bash scripts/start.sh
```

安装时在终端设置管理员密码，或按回车生成并妥善保存。示例用 `IVYEA_GH_PROXY=none` 直连 GitHub。可另设 `IVYEA_CN=0` 关闭自动镜像选择。

### 登录与第一次查询

打开 `http://127.0.0.1:8001`，用 `admin` 和安装时的密码登录。Windows x64 和 macOS 桌面包首次创建管理员时，请保存一次性对话框显示的密码，首次登录后修改。已有安装请先备份并阅读[升级说明](docs/UPGRADE.md)。支持独立程序目录的 Windows 服务端可从左下角账户菜单检查更新。菜单中有「导入本地更新包」时，也可从[官网更新页](https://ivyea.com/updates/ivyeaops/)下载同版 ZIP 和签名清单，按[Windows 升级说明](docs/windows-install.md)离线更新。v1.14.4 和 v1.14.5 遇到 GitHub 限流时，可从单独解压的 v1.14.8 新包运行「更新 IvyeaOps Windows x64.bat」。

从左下角账户菜单打开 **新手引导**，或直接进入 **全部工具 → 本机数据仓 → 演示**。先点「演示第一次查询」，再点「再查一次」，离线体验结果复用。再按需要配置模型地址、名称和密钥。跨电脑只读查询可选用 [Windows 助手](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Windows-Local.zip)和[数据仓指南](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Warehouse-Guide.pdf)。直接在工作台授权无需助手。

从 **Bot 中控台 → 新工作单 → 生图历史** 找到当前账号保留的记录。服务商的图片链接可能过期，请及时下载。[图解教程](https://ivyea.com/deploy.html#create)

[部署指南](https://ivyea.com/deploy.html) · [Windows 安装](docs/windows-install.md) · [服务器与 HTTPS](docs/INSTALL.md) · [排障](docs/TROUBLESHOOTING.md) · [其他版本](https://github.com/Hector-xue/IvyeaOps/releases)

## 数据从哪里来

[![本机数据仓里的授权入口](docs/demo/ops-warehouse.webp)](docs/DATA-GATEWAY.md)

**先看本机。** 网页账号登录与查询限工作台管理员，请先确认网站允许自动访问。 查有效记录时要看站点、账号、原采集时间和覆盖日期。缓存命中会复用旧时间。按需查询和启用每日刷新是两件事。经营分析在缺数或过期时可能排队取数。广告和促销活动明细也可从对应页面导入 CSV 或 XLSX。

- **领星 ERP** 可选 OpenAPI 应用凭证，或单独授权网页登录，由浏览器读取、导出报表。网页验证、会员权限和页面变化会影响采集。两种来源的记录与同步设置各自维护。
- **卖家精灵** 支持 API Key 或授权网页账号，按具体工具查询竞品和流量词。**Helium 10** 的官方 OAuth 授权与网页会员登录分开，支持的查询取决于账号。
- **Sorftime** 使用 API Key 查询市场、关键词、类目和评论，注意点数。**SIF** 等工具可由 Agent 经 MCP 调用。MCP 是工具调用协议，各服务仍需独立授权。
- **亚马逊官方接口** 由已配置的 Agent 或对应广告通道按卖家授权使用。不要用网页会员资格推断 API 权限。订阅、调用额度及模型费用由各服务决定。首次连接请核对实际可用工具和结果。

[数据仓与文件导入](docs/DATA-GATEWAY.md) · [领星对接](docs/lingxing-erp-guide.md) · [配置](docs/CONFIG.md)

## 哪些动作会改变店铺

- 采集、建议和本机工单本身不会调整投放。转交线上复核时，先核对店铺、站点、对象和最新金额。受控 API 通道有独立的写入开关、白名单、复核与审批条件。领星写入默认关闭。
- [广告规则](docs/AD-RULES.md)另有逐店授权的自动执行条件，包括连续对账、规则资格和独立复核。**并非所有操作都逐次等人点击。** 在真实网页保存或提交也可能立即生效。遇到不明确的回执先查平台，避免重复操作。
- 数据库、上传文件、配置与授权会话主要保存在部署机器上。用远程服务器登录时，输入会经过该服务器。调用模型、外部智能体、MCP 或第三方 API 时，提示词、所选资料、业务字段、工具参数和结果可能发往相应服务。先用脱敏样本，按需授予最少权限。

同事注册后由管理员审批，按岗位开放板块并查看审计流水。内置终端有访问主机文件的能力，谨慎分配管理员权限。不要提交 `server/.env`、`data/` 或凭据。升级前保留原版本，迁机做带口令的备份，保管好 `data/.master.key` 和配置，另存重要素材。见[运维手册](docs/OPERATIONS.md)和[安全报告渠道](SECURITY.md)。

## 给开发者

![工作台架构示意，实线为本机组件，外部服务须另行配置](docs/brand/architecture.svg)

React、TypeScript 与 Vite 构建浏览器端，FastAPI 托管前端及业务接口。发行包内置 [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) v1.17.2。先用知识库组织团队资料，在能力市场管理 Skills 和 MCP，按需接入外部 CLI。不同引擎的工具、审批和会话能力各有差异。[接入 DeepSeek Harness](docs/decisions/0142-dsh-acp.md) 后，可在同一 DSH 资料目录查看任务台持久对话。

从 [CONTRIBUTING](CONTRIBUTING.md) 准备隔离环境和前后端依赖，开发入口为 `bash scripts/dev.sh`。容器部署先审阅 [Dockerfile](Dockerfile)、[Compose](docker-compose.yml) 的端口、环境文件和持久卷。另见 [AGENTS.md](AGENTS.md) 和[设计决策](docs/decisions/)。

## 交流、支持与合作

排障后仍有问题，可提交 [Issue](https://github.com/Hector-xue/IvyeaOps/issues)，附版本、复现步骤和检查脱敏后的诊断包。个人维护，不承诺响应时间。私有部署、领星与自有 ERP 接入、定制报表和流程、二次开发支持及一对一协助，请在公众号留言「商业合作」，附需求和环境。

**微信群「Ivyea 的精神股东们」与公众号** · 群码可能过期，届时请从公众号获取新码。

<img src="docs/assets/wechat-group-qr.png" width="158" alt="Ivyea WeChat group"> <img src="docs/assets/wechat-official-account-qr.jpg" width="158" alt="Ivyea official account">

[请作者喝杯咖啡 · 微信赞助](docs/assets/wechat-pay-qr.png)

**许可与致谢** · [AGPL-3.0](LICENSE) · [更新日志](CHANGELOG.md)。如将修改版作为网络服务提供给用户，须按第 13 条向这些用户提供对应源码。外部智能体界面改编自 [CloudCLI UI](https://github.com/siteboon/claudecodeui)（AGPL-3.0），含本项目修改。[Hermes Agent](https://github.com/NousResearch/hermes-agent)（NousResearch）作为可选独立程序调用，未内置其源码。感谢 FastAPI、React、Vite 与 xterm.js 社区。

**Ivyea 系列** · [命令行智能体](https://agent.ivyea.com/) · [千面内容工作台](https://qianmian.ivyea.com/) · [运营沙盘](https://ivyea.com/sandbox/) · [门道社区](https://ivyea.com/mendao/) · [全部产品](https://ivyea.com/)
