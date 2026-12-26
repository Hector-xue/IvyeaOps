## 浏览器与验证台

### UI-01 · P3 · 原有验证台把外部智能体默认入口送进 Git 引导

- **模块与环境**　验证台夹具和外部智能体。工作台 `d414300`，Linux，Chrome 147.0.7727.137，Playwright 1.60，朱墨 390×844，新浏览器配置，无业务账号。
- **复现**　单独构建原版 `client/vite.harness.config.ts`。在已有离线验证台打开 `/?r=/agents&t=zhumo-light`，不用审计目录的补充夹具。等待默认用户进入外部智能体工作区。用浏览器查看 `fetch("/api/agents/user/onboarding-status").then(r=>r.json())`，对照后端默认值与 `server/app/tests/test_agents_p0.py:77-80`。
- **预期与实际**　后端未配置时返回已完成引导，应能看到文件夹、智能体和任务台入口。原验证台只显示英文 Git Configuration 和必填的姓名、邮箱，12 秒内未出现目标工作区。见 [失败截图](diagnostics/UI-R023-initial.png) 与 [运行记录](diagnostics/UI-R023-initial.json)。原包 UI-F01 [再次验证](fixture-cases.json) 返回 HTTP 200，完成引导字段缺失，Git 配置标题可见。已确认原验证台与默认接口契约不一致，未证明真实部署会要求填写 Git 身份。
- **原因与范围**　`client/harness/mockApi.ts:2666-2670` 对未登记的接口统一返回空对象，未覆盖 `client/src/agents/utils/api.js:248` 的引导查询。内嵌根在 `client/src/agents/components/auth/context/AuthContext.tsx:55-70` 转换缺失布尔值后进入向导。后端默认值在 `server/app/agents/routers/user.py:86-90`。影响原验证台对外部智能体的视觉巡检和按钮覆盖。
- **回归归属**　旧问题，`v1.14.1` 同样缺此映射，旧验证台 `mockApi.ts:2641-2645` 与后端默认值相同。未重跑该标签的浏览器包。
- **建议与风险**　维护原验证台的默认、待引导两种场景以及空项目、提供商状态契约。不要将产品引导固定成已完成，也不要把其他未登记接口都扩成成功值。审计脚本把默认情形限制在 `ui/agent-fixture.js` 的三条离线 GET。用 UI-F01 检验原版夹具。回归用例 UI-R023 应同时核对返回形状、可用性提示及空文件夹。单独保留用户确需引导的分支，避免向导损坏时漏检。

### UI-02 · P3 · 验证台广告建议切换报告时段后仍固定显示 14 天

- **模块与环境**　我的店铺 → 广告 → 优化建议。工作台 `d414300`，Linux，Chrome 147.0.7727.137，Playwright 1.60，朱墨 390×844，验证台的本机账号样例。
- **复现**　按 [说明](README.md) 跑原始验证台 `fixture_check.py` 的 UI-F02，或打开 `/?r=/store&t=zhumo-light&gw=shop&source=web&tab=ads&seg=suggest`，关键词默认选中，依次选近 7、14、30 天和昨天。每次核对选中态、`window.__lastAdvice.scope` 和建议区日期，按首尾日期均计入重新计算自然日数。
- **预期与实际**　`server/app/services/data_gateway/ad_detail_grid.py:11-15,162-164` 将请求天数和首尾日期差加一核对。四次实际请求分别为 `keywords_7d`、`keywords_14d`、`keywords_30d` 和 `keywords_1d`，显示均为 2026-11-24 至 2026-12-07，只有第二次匹配。见 [日志](diagnostics/fixture.txt)、[七天](shots/ads-390-zhumo-light.png) 和 [昨天](diagnostics/UI-F02.png)。
- **原因与范围**　`client/src/pages/workbench/Home.tsx:217-226` 和 `home/AdSuggestions.tsx:41,56,104` 依据选择构造请求并显示返回的期间。`client/harness/mockGateway.ts:141-149` 记录了 scope 却总返回同一对日期。会让验收人员误解区间，无法通过该夹具校验日期切换后的归属，不据此认定生产报表存在同样错误。
- **回归归属**　`v1.14.1:client/harness/mockGateway.ts:96-104` 返回同样的固定区间，属历史夹具问题。未跑旧版本浏览器。
- **建议与风险**　根据 scope 构造对应期间及相关数据，保留 settlement 的独立结算期。同步检查建议和工单依赖的快照与日期，避免只更改文案而保留错误样本。UI-F02 应保留所有四种切换断言，另用 UI-J01 核对不同投放类型与工单取消。

### UI-03 · P3 · 打包后的验证台让智能体设置 E2E 在正确的图标上失败

- **模块与环境**　系统配置和额度浮标，Linux，Node 22.22.2，Chrome 147，`d414300`，Vite 验证台 preview，1280×900。
- **复现**　先按 [运行说明](README.md) 单独打包验证台。在隔离副本的 `client` 中运行 `IVYEA_HARNESS_BUNDLE="$work/bundle" HARNESS_PORT=15289 node e2e/agent-settings.mjs`。在首个断言处比较图标的实际 src 与原始资源。
- **预期与实际**　应校验浮标为可用的 Claude，并继续检查连接、额度、模型切换、手机布局。当前脚本在 `client/e2e/agent-settings.mjs:53-57` 退出 1，内联 URI 没有小写的 claude。解码 URI、统一单双引号后，内容与 `client/src/components/quota/logos/claude.svg` 一致，见 [内容校验](diagnostics/agent-settings.txt)。后续断言在该次运行中没有执行。取消预构建环境变量后在同一源码的开发服务器执行原脚本，退出 0，见 [对照试验](extended.md) 与 [截图](diagnostics/quota-fab-pop.png)。
- **原因和范围**　`client/src/components/quota/ProviderMark.tsx:17,39-45,61-66` 以模块形式引入图标。打包后 SVG 以 data URI 交付，标题为 Claude。脚本使用区分大小写的文件名正则，误判了正确资源。已确认影响 preview 模式测试门禁，不能推断用户看到错误的模型。
- **回归归属**　相对 `v1.14.1`，`f67fa0b` 在 `client/e2e/harnessServer.mjs:31-35` 引入预构建包预览模式，原断言未随该路径扩展。只在本版确认新运行方式与旧断言不兼容，未实跑旧版同一命令。
- **建议、风险及回归**　用名称、可用状态和实际加载图标内容共同验证选中的供应商，覆盖开发服务器和预览包。只放宽匹配大小写会漏掉同名错误图标。回归 NODE-agent-settings，保留切换、机型和额度等后续断言。另使用错误供应商图标检验误报防护，禁止把内容诊断当成原脚本通过。
