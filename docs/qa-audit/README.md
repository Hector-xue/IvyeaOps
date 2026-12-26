# IvyeaOps 可重复质量检查

第二阶段从 [接续记录](HANDOFF.md) 进入。核对[远端检查](REMOTE_CI_VERIFICATION.md)、[门禁实测](QUALITY_GATE_REPORT.md)、[根因复核](ROOT_CAUSE_REVIEW.md)和[逐项待验收清单](COVERAGE_GAP_PLAN.md)。当前禁止发布。

首轮从 [审计总结](AUDIT_SUMMARY.md) 进入，查看 [发布判定](RELEASE_READINESS.md)、[缺陷与复现](BUG_REPORT.md)、[修复顺序](FIX_PLAN.md)、[功能清单](FUNCTION_INVENTORY.md)、[测试矩阵](TEST_MATRIX.md) 和 [剩余工作](RESUME.md)。

专项报告覆盖 [数据](DATA_ACCURACY_REPORT.md)、[工具与模型](AGENT_TOOL_REPORT.md)、[业务](BUSINESS_FLOW_REPORT.md)、[UI](UI_UX_REPORT.md)、[安全](SECURITY_REPORT.md)、[性能](PERFORMANCE_REPORT.md)、[回归](REGRESSION_REPORT.md) 与 [门禁验证](QA_SYSTEM.md)。

## 从干净的副本启动

使用独立 Linux 测试机、Git 完整标签历史、Python 3.12、Node 22、Chrome、中文字体、ffmpeg、zstd、jq 和 Bash。另保留 Python 3.9 的兼容性作业。使用与候选发行版配套的 IvyeaAgent 源码，放在同级 ivyea-agent 目录。此次工具专项版本为 1.17.1。不要从生产目录复制 .env、数据、登录浏览器资料、部署产物或系统服务配置。不要以真实运营账户执行。依赖安装与公告查询需要公共软件源访问。业务执行使用临时数据，建议仅允许本机回环通信。

下列操作在仓库根、空白开发副本执行。npm ci 会重建当前副本依赖。run.sh 仅打包 Git 已跟踪的当前源码，未登记的新测试不会自动带入。检查失败保留退出码，不要把日志管道的成功当成测试成功。

```bash
set -euo pipefail
tmp=$(mktemp -d)
python3.12 -m venv "$tmp/env"
source "$tmp/env/bin/activate"
python -m pip install -r server/requirements.txt -r docs/qa-audit/checks/requirements.txt
python -m pip install -r skills/amazon/zach-search-term-report-analyzer/requirements.txt ../ivyea-agent ruff
npm ci --prefix client --no-audit
npm run typecheck --prefix client
npm run build --prefix client
ruff check server docs/qa-audit/checks
python docs/qa-audit/checks/test_policy.py
out="$tmp/results"
mkdir -p "$out"
printf '%s\n' "$out"
```

## 分层执行

独立执行各套件，任何失败保留非零。完整模式会运行扩展视口和 300 秒的短时稳定性检查。若仅在本机复验单个问题，见各专项命令。每个输出目录必须是新目录。Linux 脚本自动清理本次临时源码、数据库、HOME 与缓存。保留独立输出和虚拟环境直至审阅完成。请使用短生命周期 runner，避免强制中断后保留浏览器资料。

```bash
qa=docs/qa-audit
rc=0
export DEEP_QA=true
export BASE_SHA="$(git merge-base HEAD origin/main)"
for suite in contracts metrics tools browser dependencies; do
  bash "$qa/checks/run.sh" "$suite" "$out/$suite" || rc=1
done
(
  cd server
  env -i HOME="$tmp" PATH="$PATH" PYTHONPATH="$PWD/../$qa/checks" QA_TRACE="$out/app.ndjson" \
    python -m pytest -p trace_qa app/tests --timeout=180 --tb=short -q --junitxml="$out/app.xml"
) || rc=1
python "$qa/checks/gate.py" junit "$out/app.xml" || rc=1
printf 'result=%s\n' "$rc"
test "$rc" = 0
```

- contracts 从上一标签归档加载旧服务，生成合成会话、报告和任务，再重开并核对新服务。包括 API 匹配、输入与空库、调用图、清单、业务和故障注入。单独复验用 python docs/qa-audit/checks/journey.py 新输出目录 --previous 旧版仓库根目录 --seconds 60。对本次审计须用 v1.14.1 的独立归档。输入测试可独立运行 python docs/qa-audit/checks/inputs.py 新输出目录。首次审计留痕复现用 python docs/qa-audit/checks/startup.py 新输出目录。
- metrics 在 server 目录执行两个明确指定的测试文件，需真实 client/dist。见[数据说明](DATA_ACCURACY_REPORT.md)。tools 拦截外部访问，核对注册项、权限、业务结果及协议变更，再运行技能与后端套件。**外部可用性另验**。
- browser 同时使用发布前端与验证台。真实登录、刷新和注销用隔离 Uvicorn，验证台由 Vite 构建，CDP 脚本使用回环 5217 与 15289。需保持端口空闲。详见 [浏览器指南](ui/README.md)。CI 不使用断点缓存。
- dependencies 仅检查公开依赖名称、版本和公告。失败必须核查具体报告或安装错误。不要在脚本中运行自动强制修复。
- Windows、macOS、Ubuntu 与跨平台还原走 [.github/workflows/ci.yml](../../.github/workflows/ci.yml)。容器脚本限 GitHub 托管 runner，使用虚构管理员和新卷，容器运行时断网。仅清理本次创建的容器、卷。

## 维护清单与证据

1. 变更前读 [AGENTS.md](../../AGENTS.md) 和 [ADR-0118](../decisions/0118-quality-gates.md)。在 [COVERAGE.md](COVERAGE.md) 登记调用方、结果、稳定 ID 和未验范围。修复先在旧实现上保留失败证据。不要编辑历史快照让当前 CI 变绿。
2. 更新自动化及对应清单。路由入口见 ui/routes.py，数值见 metrics/conftest.py，工具声明及流转见 tools/probe.py。接口、任务、表及 CI 清单由 checks/gate.py 的 inventory 生成，先运行 contracts，审查变更后更新 checks/inventory.json、checks/http-baseline.json 和必要的业务用例。新工具与协议要同步审阅 tools/results.json 与 tools/cases.json。旧端点移除需要迁移说明和经验证的替代路径。
3. 上述命令生成的新结果用于汇总。在输出根准备本轮 scenarios.json，字段同 [场景表](evidence/scenarios.json)。先将所有未复验状态置为 NOT TESTED，清空上轮实测值，再用本次实证更新，禁止复制旧 PASS。运行 python docs/qa-audit/checks/snapshot.py "$out" "$tmp/snapshot" --base "$BASE_SHA"。缺失任何必需文件均报错。跨轮比较用 python docs/qa-audit/checks/watch.py trends docs/qa-audit/evidence "$tmp/snapshot"。PASS 消失或用例缺失将非零退出，重复受阻与混合结果列入复核。解释器变化会改变测试组，先核对同名测试和版本。
4. 矩阵保存方法与路径、输入判据、状态和证据。完整原始运行日志仅留在无生产凭据的 runner，按失败保存并限期清理。入库前去掉密码、令牌、Cookie、设备与客户内容，只保留合成样本和必要截图。复核稳定 ID、总数、跳过与重试原因。发版前另做 [发布验收](RELEASE_READINESS.md)。
