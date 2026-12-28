# 离线浏览器质量门禁

在仓库根运行。先准备 Node 22、系统 Google Chrome 或 Chromium、中文字体和包含 `server/requirements.txt` 的 Python 测试环境。Linux 实测 Chrome 147、Playwright 1.60、Pillow 11.3，中文字体包含 Noto Sans CJK。

```bash
work="$(mktemp -d)"
(cd client && npm ci && node_modules/.bin/vite build --config vite.harness.config.ts --outDir "$work/bundle")
python3 docs/qa-audit/ui/run.py --bundle "$work/bundle" --output "$work/check"
```

只在干净的开发副本或 CI 装依赖。使用现有依赖可省略 npm ci。临时目录保留测试包和日志，浏览器配置、HOME 与回环端口随测试进程退出清理。禁止将这里的 bundle 部署到生产。脚本检查验证台标题，不接受生产 URL，不复制业务数据。回环服务仅供应验证台静态文件和离线图片。外部 HTTP 由浏览器路由阻断，站外连接与真实 WebSocket 不参与验收。用例的登录身份、授权、经营样本、模型事件均来自已有 harness。

- `run.py` 逐项核对 `App.tsx` 注册路径与 `routes.py`，额外走旧链接、二级页、角色、深色和加载异常分支。新增路由必须补真实地址、预期落点与对应业务断言。新模块还应在 `journeys.py` 用按钮或触摸操作覆盖结果。
- `--quick` 仅将布局巡检缩到 390×844 与 1440×900，仍运行桌面和手机业务交互。默认布局多测 9 档尺寸。同一页面先按手机进入，再实际改变 Chromium 的 CSS 视口、触控模式与屏幕尺寸。交互用例则各自使用新浏览器上下文。
- `metrics.jsonl` 每行一组路由记录，可用 `id` 关联 `cases.json`。主要断言覆盖落地路径与指定参数、内容特征、真实主题、CSS 尺寸、页面横溢、未捕获异常和 React 错误页。对局部裁切、遮挡、疑似无标签、短边不足 24px 仅记录复核线索。弹层、内滚动、父级 label 和装饰性伪元素都可能造成误判。交互步骤用 Playwright 的实际点击或触摸、角色、键盘和结果断言。
- `journeys.jsonl` 为各业务脚本的结果与失败来源。异常保留 `shots/`，CI 归档整个输出目录。任何断言失败或未完成执行均使命令非零退出。未连接真实模型、广告、工单执行或手机硬件，不能据此放行这些外部验收项。

## 视觉对照维护

广告页只为优化建议的「关键词、搜索词明细、搜索词、商品投放、活动」控件建基线。分别在手机和桌面验证实际字体、字形数、尺寸和 60×6 区块灰度差。尺寸容差 2 CSS px，均方根差上限为 15/255，防止次像素抗锯齿造成误报。浏览器实际字体码与基线不一致会阻断，先排查系统字体与资源加载。检查中文标签、选中项、换行、点击结果时还需结合脚本与全页截图。

```bash
python3 docs/qa-audit/ui/candidate.py --bundle "$work/bundle" --output "$work/candidate"
```

新候选只写入空目录。变更设计时把候选和旧基线逐项比较，检查相邻控件和页面场景。确认设计要求后，在同一评审中提交经过复核的 PNG 与同名 JSON 并重跑完整脚本。禁止在 CI 中用失败截图覆盖基线。不要把候选画面当成上一版实测证据。

外部智能体的内嵌 React 根使用 `agent-fixture.js` 补三条只读响应。两条与 `server/app/tests/test_agents_p0.py` 钉住的空项目和已完成引导契约一致，第三条按 providers/overview 返回一条未安装样例。原验证台对未登记接口回空对象，首次审计因此进入 Git 配置引导。保留这次失败记录，并在明确响应后另验项目列表与正文。该用例没有执行任何 Git 命令、安装智能体或发起外部模型请求。

## 原验证台与完整性检查

原验证台保持不变，另起进程核验默认引导和广告时段。该命令在本次审计版本应以 1 退出，两项原始问题未修复前保持失败。运行后同时检查生成的 `fixture-cases.json` 和截图，避免将环境故障误判成相同的问题。

```bash
python3 docs/qa-audit/ui/fixture_check.py --bundle "$work/bundle" --output "$work/check/diagnostics"
python3 docs/qa-audit/ui/check_policy.py
```

`required.json` 固定布局地址、业务脚本名及两档业务宽度。新增入口同步补充用例和清单，保留已有 ID 的含义，检查 `run.py` 的登记顺序。页面清单与应用挂载路由不一致、所需 ID 缺漏或重复、结果出现任意非 PASS 都会阻断本地命令。第二条命令使用合成状态单独验证拒绝规则。它不会生成业务通过证据。原夹具检查另外固定 UI-F01、UI-F02 两个编号。审计目录根下的 UI 报告记录本次实际测量范围。
