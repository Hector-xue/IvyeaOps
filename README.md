[![IvyeaOps](docs/brand/cover.webp)](https://ivyea.com/ops/)

<p align="center">
  <strong>中文</strong> · <a href="README_EN.md">English</a>　<a href="https://ivyea.com/ops/">官网</a> · <a href="https://ivyea.com/deploy.html">安装图解</a> · <a href="docs/USAGE.md">手册</a>
</p>

# 亚马逊 AI 运营工作台

**IvyeaOps** 开源，可自托管。和数字员工一起选品、写 Listing、跟踪 Amazon Alexa 的购物推荐、复盘广告。

**[下载](#快速开始)** · [购物监测](#ai-购物推荐监测) · [广告复盘](#广告复盘) · [新品上市](#新品上市)

## AI 购物推荐监测

**Alexa 提到了品牌，商品卡里有我的 ASIN 吗？**

以美国站一只虚构的 8L 旅行收纳包为例。三个问题各问四次，12 次有效回答中有 **9 次提到品牌，6 次展示这款商品，3 次排在第一**。

<a href="docs/demo/ops-shopping.webp"><picture><source media="(max-width: 540px)" srcset="docs/demo/ops-shopping-phone.webp"><img src="docs/demo/ops-shopping.webp" alt="v1.14.8 自然购物看板，正文品牌提及率 75%，商品卡推荐率 50%，首位占比 25%。虚构数据"></picture></a>

问「周末出游带哪款收纳包」，四次都入选。换成「哪款能把鞋和衣服分开装」，四次都没入选，正文却有两次提到品牌。点开这道题，先看 Alexa 推荐了什么、理由是什么，再核实自己的商品有没有独立鞋袋。

- **比较多款商品**　管理员在「全部工具 → AI 购物推荐监测」添加 ASIN。同站点、同品牌的同类商品可以批量复用问题。切换商品即可查看各自的记录。
- **改稿后复测**　登记 Listing 实际生效时间，用原题复测。在同一任务版本和模式内比较。自然购物和对照测试分开看，指定商品问答只用于核对商品信息。

> 看板为 v1.14.8 实拍，回答为模拟数据。模拟推荐率不能推算实际曝光或销量。正式采集消耗 Pangolinfo 积分，每日预算默认为 0，定时采集默认关闭。保存任务不会启动采集。[配置、计费与指标说明](docs/shopping.md)

## 广告复盘

**两家店的 ACOS 只有 17.6%，为什么还要查这只收纳包？**

先看经营分析。演示中的两家店近 30 天销售额合计约 21.77 万美元。把日期切到近 7 天，按广告活动展开，才能看清这款商品的花费。

<picture><source media="(max-width: 540px)" srcset="docs/demo/ops-phone.webp"><img src="docs/demo/ops-bi.webp" alt="经营分析，按天查看两家虚构店铺近 30 天的销售额和订单趋势"></picture>

这条自动广告获得 246 次点击、7 笔归因订单。花费 168 美元，广告销售额 279.93 美元，**ACOS 为 60.0%**。若目标是 28%，按同样的销售额试算，七天对应花费是 **78.38 美元**。日预算要不要调整，还要看利润、促销和归因是否完整。

> **给广告员的任务**　只分析美国站近 7 天的收纳包广告。按活动列出花费和归因订单，标出高花费无订单的搜索词。缺报表就列出来，先别改投放。

[看 28 秒复盘实录](https://ivyea.com/ivyea-v31/ops/a3c0ad0445146baeb79b/media/ops-demo.mp4) · [查看活动明细](docs/demo/ops-campaigns.webp) · [试算其他 ACOS 目标](https://ivyea.com/ops/#workflow)

## 新品上市

**如果要做带鞋袋的款式，下一步该验证什么？**

在「Bot 中控台 → 数字员工 → 新品上市」填品类词或参考 ASIN，先估算 Sorftime 点数。让选品员用关键词、竞品差评和价格样本确认需求，再请上架员列出页面需要的参数和实拍角度。

![数字员工与新品上市工作单，展示调研、产品定义和上架阶段](docs/demo/ops-launch.webp)

1. **把讨论变成工作单**　邀请至少两位可用员工「一起讨论」。讨论消耗模型额度，只生成文字。点「做成工作单」，确认分工、交付物和验收条件。[数字员工手册](docs/DIGITAL-EMPLOYEES.md)
2. **核对实物再写文案**　确认隔层、容量和包装清单，建立 [Listing 项目](docs/listing-visual-studio.md)，用有权使用的实拍起草标题、五点和 A+ 分镜。「新工作单 → 生图历史」可找回保留的记录，下载原图或[继续修改](https://ivyea.com/deploy.html#history)。
3. **交接原件和结果**　把 ZIP 拖到任务台，点「复制路径」交给同机终端。「原件」表示文件已保存，模型未必读过内容。跟进工具调用、产物和平台回执。反复用到的检查可保存为 Skill。

经营分析、新品上市和视频拍自 v1.14.1。店铺、商品、员工状态和广告建议均为演示数据，录像停在预算复核，未修改真实投放。

## 快速开始

**搭建工作台**　[Windows x64](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-Windows-x64-v1.14.8.zip) · [macOS（Apple Silicon）](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-macOS-v1.14.8.zip) · [Linux](#linux) · [v1.14.8 发行说明](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8)

**已有工作台**　用浏览器打开团队网址，或[下载 Android 和 Windows 客户端](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.3)连接正在运行的工作台。

### 第一次运行

在自己的电脑或服务器上选择对应安装包，核对 [SHA256SUMS.txt](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/SHA256SUMS.txt)，完整解压到空目录。Windows 和 Mac 包已包含运行环境。

- **Windows x64**　双击 `IvyeaOpsServer.exe`。最小化启动窗口可保持运行，关闭该窗口会停服。
- **Apple 芯片 Mac**　打开 `IvyeaOps.app`，按系统提示确认来源。关窗后服务继续运行，点 Dock 图标恢复，按 ⌘Q 退出。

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

在终端设置管理员密码，或按回车生成并妥善保存。示例直连 GitHub。可设 `IVYEA_CN=0` 关闭自动镜像选择。[服务器与 HTTPS](docs/INSTALL.md)

### 登录与第一次查询

1. 桌面包首次创建管理员时，保存一次性窗口显示的账号和密码。打开启动器显示的地址，默认是 `http://127.0.0.1:8001`。用 `admin` 登录，在「系统配置 → 更多设置 → 账号安全」修改密码。
2. 打开「全部工具 → 本机数据仓 → 演示」，点「演示第一次查询」，再点「再查一次」。两次都看到 **7,654**，网页查询累计 **1 次**。这是离线练习，无需店铺账号或模型密钥。
3. 要启用 AI，在「系统配置 → 连接」里配置全局智能体。左下角账户菜单可重看新手引导。[安装与登录图解](https://ivyea.com/deploy.html) · [排障](docs/TROUBLESHOOTING.md)

<details>
<summary>升级已有工作台</summary>

等任务完成，备份整个原目录和配置，再按[升级说明](docs/UPGRADE.md)操作。兼容的 Windows x64 服务端可从账户菜单「检查更新」。有「导入本地更新包」时，可在[官网](https://ivyea.com/updates/ivyeaops/)下载配套 ZIP 和签名清单离线升级。

v1.14.4 和 v1.14.5 遇到 GitHub 限流时，停止服务、备份原目录，从单独解压的新版包运行「更新 IvyeaOps Windows x64.bat」。更早版本请先读 [Windows 安装与升级](docs/windows-install.md)。请勿覆盖原目录。[历次发行](https://github.com/Hector-xue/IvyeaOps/releases)

</details>

<details>
<summary>手机提醒、多台电脑与跨电脑查询</summary>

[Android](apps/android/README.md) 和 [Windows Workspace](apps/desktop/README.md) 客户端可分别登录多台工作台。主机需要在线且网络可达。Android 可配对任务提醒，后台检查可能因省电策略延迟。[多设备指南](docs/decisions/0143-companion.md)

跨电脑只读查询可选 [Windows 数据仓助手](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Windows-Local.zip)和[数据仓指南](https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.1/Ivyea-Warehouse-Guide.pdf)。直接在工作台授权无需助手。

</details>

## 数据与权限

工作台优先复用已有记录。先核对店铺、站点、覆盖日期和原采集时间。广告和促销明细可从相应页面导入 CSV 或 XLSX。[本机数据仓与导入](docs/DATA-GATEWAY.md) · [配置](docs/CONFIG.md)

<details>
<summary>领星、卖家精灵、Helium 10、Sorftime 与亚马逊授权</summary>

网页账号登录与查询限管理员，请先确认网站允许自动访问。复用的记录保留原采集时间，按需查询和每日刷新分别设置。经营分析在数据缺失或过期时可能排队取数。

- **领星 ERP** 可选 OpenAPI 应用凭证，或单独授权网页登录，由浏览器读取、导出报表。网页验证、会员权限和页面变化会影响采集。两种来源的记录与同步设置各自维护。
- **卖家精灵** 支持 API Key 或授权网页账号，按具体工具查询竞品和流量词。**Helium 10** 的官方 OAuth 授权与网页会员登录分开，支持的查询取决于账号。
- **Sorftime** 使用 API Key 查询市场、关键词、类目和评论，注意点数。**SIF** 等工具可由 Agent 经 MCP 调用。MCP 是工具调用协议，各服务仍需独立授权。
- **亚马逊官方接口** 由已配置的 Agent 或对应广告通道按卖家授权使用。不要用网页会员资格推断 API 权限。订阅、调用额度及模型费用由各服务决定。首次连接请核对实际可用工具和结果。

[领星对接指南](docs/lingxing-erp-guide.md)

</details>

### 哪些动作会改变店铺

- 采集、建议和本机工单本身不会调整投放。转交线上复核时，先核对店铺、站点、对象和最新金额。受控 API 通道有独立的写入开关、白名单、复核与审批条件。领星写入默认关闭。
- [广告规则](docs/AD-RULES.md)另有逐店授权的自动执行条件，包括连续对账、规则资格和独立复核。**部分操作可自动执行。** 在真实网页保存或提交也可能立即生效。遇到不明确的回执先查平台，避免重复操作。
- 数据库、上传文件、配置与授权会话主要保存在部署机器上。用远程服务器登录时，输入会经过该服务器。调用模型、外部智能体、MCP 或第三方 API 时，提示词、所选资料、业务字段、工具参数和结果可能发往相应服务。先用脱敏样本，按需授予最少权限。

同事注册后由管理员审批，按岗位开放板块并查看审计流水。内置终端有访问主机文件的能力，谨慎分配管理员权限。不要提交 `server/.env`、`data/` 或凭据。升级前保留原版本，迁机做带口令的备份，保管好 `data/.master.key` 和配置，另存重要素材。见[运维手册](docs/OPERATIONS.md)和[安全报告渠道](SECURITY.md)。

<details>
<summary>开发、架构与智能体接入</summary>

![工作台架构示意，实线为本机组件，外部服务须另行配置](docs/brand/architecture.svg)

React、TypeScript 与 Vite 构建浏览器端，FastAPI 托管前端及业务接口。发行包内置 [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent) v1.17.2。先用知识库组织团队资料，在能力市场管理 Skills 和 MCP，按需接入外部 CLI。不同引擎的工具、审批和会话能力各有差异。[接入 DeepSeek Harness](docs/decisions/0142-dsh-acp.md) 后，可在同一 DSH 资料目录查看任务台持久对话。

从 [CONTRIBUTING](CONTRIBUTING.md) 准备隔离环境和前后端依赖，开发入口为 `bash scripts/dev.sh`。容器部署先审阅 [Dockerfile](Dockerfile)、[Compose](docker-compose.yml) 的端口、环境文件和持久卷。另见 [AGENTS.md](AGENTS.md) 和[设计决策](docs/decisions/)。

</details>

## 交流、支持与合作

排障后仍有问题，可提交 [Issue](https://github.com/Hector-xue/IvyeaOps/issues)，附版本、复现步骤和检查脱敏后的诊断包。个人维护，不承诺响应时间。私有部署、领星与自有 ERP 接入、定制报表和流程、二次开发支持及一对一协助，请在公众号留言「商业合作」，附需求和环境。

**微信群「Ivyea 的精神股东们」与公众号** · 群码可能过期，届时请从公众号获取新码。

<img src="docs/assets/wechat-group-qr.png" width="158" alt="Ivyea WeChat group"> <img src="docs/assets/wechat-official-account-qr.jpg" width="158" alt="Ivyea official account">

[请作者喝杯咖啡 · 微信赞助](docs/assets/wechat-pay-qr.png)

**许可与致谢** · [AGPL-3.0](LICENSE) · [更新日志](CHANGELOG.md)。如将修改版作为网络服务提供给用户，须按第 13 条向这些用户提供对应源码。外部智能体界面改编自 [CloudCLI UI](https://github.com/siteboon/claudecodeui)（AGPL-3.0），含本项目修改。[Hermes Agent](https://github.com/NousResearch/hermes-agent)（NousResearch）作为可选独立程序调用，未内置其源码。感谢 FastAPI、React、Vite 与 xterm.js 社区。

**Ivyea 系列** · [命令行智能体](https://agent.ivyea.com/) · [千面内容工作台](https://qianmian.ivyea.com/) · [运营沙盘](https://ivyea.com/sandbox/) · [门道社区](https://ivyea.com/mendao/) · [全部产品](https://ivyea.com/)
