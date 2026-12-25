# 现有浏览器套件的补充验收

这是 [专项报告](../UI_UX_REPORT.md) 之外的上游用例。两部分由上级矩阵分别按 Node 脚本名、pytest 的 JUnit 名登记，不重复计入专项的 111 例。部分 Node 脚本只检查派生逻辑，不能把脚本数全部算成浏览器业务流程数。

## 隔离和复跑

在 `d414300` 的干净临时副本使用 Linux、Chrome 147、Node 22.22.2、Python 3.12。测试有独立 HOME 和 TMPDIR，Chrome 禁用后台联网并拦截站外域名解析。所有写操作留在验证台样例、临时浏览器配置或本地测试产物中。知识库脚本需要同一源码构建的产品包，本次先把本机部署包的 `client/dist` 副本复制至临时工作区并用 `diff -qr` 核对一致，随后独立重建，317 份新文件均与部署包同名文件逐字节相同，未修改原仓库构建目录。

复跑在仓库副本安装完整依赖后，从副本的 `client` 目录运行。设置 `qa` 为当前审计目录绝对路径，`work` 为新建的独立目录，测试配置和临时文件都应位于该目录。请使用含 WebSocket、pytest-timeout、Chrome 和 CJK 字体的环境。

```bash
qa="$(cd ../docs/qa-audit && pwd)"
work="$(mktemp -d)"
mkdir -p "$work/home" "$work/tmp" "$work/browser"
export HOME="$work/home" TMPDIR="$work/tmp" LANG=C.UTF-8 GOMAXPROCS=2
npm run build
node_modules/.bin/vite build --config vite.harness.config.ts --outDir "$work/bundle"
python3 "$qa/checks/web.py" "$work/bundle" "$work/browser" --suite node
python3 "$qa/checks/web.py" "$work/bundle" "$work/browser" --suite harness --checkpoint
```

两条测试命令各自检查退出码。控制台只要一条失败就应保留失败，另一条还可以独立执行。Node 原始脚本由 `client/e2e/*.mjs` 反查，排除仅导出方法的 cdp 和 harnessServer。每个脚本结束后立即把名称、退出状态和秒数追加至 `browser.ndjson`，附单独标准输出和上游脚本保存的截图。重新完整运行 Node 须用新目录，避免混合不同批次。

`--checkpoint` 仅供本地固定副本被外界中断后使用。先按原始 pytest 收集项取出全部参数 ID，按文件分成至多 12 例一批，每批由 pytest 自己生成 JUnit。二次执行相同命令时校验 Python 测试文件、脚本包、清单和 XML 摘要，复用已结束的批次和失败状态。若依赖、浏览器、源码、样式或其他条件变化，请用空目录完整重跑。CI 仍运行全量模式，不读取此本地快照。

旧进程只输出过进度点，未能写完 JUnit。后续仅采纳完整 XML。进度日志 `pytest-progress.ndjson` 的 setup、call、teardown 记录和被中止的旧输出不算通过。pytest 各批收集结果必须与各自的 XML 测试名完全匹配，失败和跳过都会阻断。

## 诊断

`agent-settings.mjs` 在首个 SVG 正则断言退出。保留 Node 失败状态，另用 `python3 "$qa/ui/check_inline.py" "$work/browser/agent-settings.txt"` 复核实际图标。详见 [UI-03](bugs.md)。

## Node 实际结果

逐个运行所有 32 个脚本，其中 31 个退出 0，1 个退出 1，整组命令退出 1。串行墙钟耗时合计 555.63 秒，中位脚本 13.47 秒，含启动 Vite、加载浏览器或单独打包的时间，不能代替交互延时。对照 `e2e/*.mjs` 验证 ID 无多余、遗漏和重复。

- `bots` 走工作单、巡视、成员、群聊等模拟流程，`header-clip` 报告检查 34 页次。保留 [群聊截图](diagnostics/bots-mobile-discuss.png)。
- `listing-truth` 走商品图片角色、竞品校验和拆解面板，校验了 ASIN 无效提示和超长标题标识。见 [手机 Listing](diagnostics/listing-truth-mobile.png)。右下浮标会压住部分滚动区文字，未证实滚动后无法查看。
- `report-back` 检查市场调研、打法推荐、关键词等历史报告的收起、抽屉、Esc、搜索和选中两份对比。`knowledge-governance` 使用本次打包的产品前端和浏览器拦截数据完成。
- `global-agent`、`quota-panel` 各自退出 0。二者无法代替上述 `agent-settings` 在首个断言之后没有执行的步骤。图标诊断也没有将该脚本改记为通过。

### 同一脚本的对照实验

预构建模式的首轮失败后，在同一临时副本、同版本 Chrome 和相同测试脚本中，移除预构建包变量并重新启动独立开发服务器。测试退出 0，见 [对照日志](diagnostics/agent-settings-dev.txt) 与 [额度弹层](diagnostics/quota-fab-pop.png)。试验没有改动业务代码、脚本或断言。两次运行模式不同，仍将必需的预构建检查记作 FAIL，对照实验不另计通过数。

```bash
mkdir -p "$work/dev"
env -u IVYEA_HARNESS_BUNDLE HARNESS_PORT=15289 SHOT_DIR="$work/dev" node e2e/agent-settings.mjs
```

## pytest 实际结果

本次所有 175 个唯一参数 ID 均有独立的 setup、call、teardown 记录，525 项阶段均通过。复核 17 份原始 JUnit，完整匹配收集清单，0 失败、0 跳过。各 pytest 子进程墙钟合计 949.23 秒，包含 Chrome 启停，不含最初两次中断的未完整运行。使用独立临时用户目录，每次测试启动一个新 Chrome，全程串行。仅模拟后端。部分脚本使用 DOM click，能验证状态流转，不能证明每处控件的真实触摸命中。

|测试文件|通过数|覆盖举例|
|---|---:|---|
|test_orders_and_images.py|10|自动化预览、图片配置、作图结果与引用、慢响应及未登录|
|test_market_followup.py|14|提醒、数据源、审计、慢看板、图表联动|
|test_mobile_regressions.py|18|目标审批、巡视日程、费用、工单来源、图库、收件箱和浮标|
|test_digital_employee.py|133|配对、数字员工、多人讨论、上新、广告、库存、促销、数据仓、BI、终端和权限|

总计上游套件 **207 项中 206 PASS、1 FAIL**。详见 [逐批数量、Node 脚本及用时](diagnostics/extended.txt)。原始文件在本次受限测试目录 `/tmp/opsqa/out/browser2/`，可复核 `browser.ndjson`、`collection.json`、`pytest-progress.ndjson` 和各批 `*.xml`。持久化逐用例结果以审计总矩阵为准。
