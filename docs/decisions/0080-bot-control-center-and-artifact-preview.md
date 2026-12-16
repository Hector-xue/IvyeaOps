# 0080 Bot 中控台（一句目标 → 任务白板 → 自动派给本机各家智能体 / ops 程序 → 交叉验收 → 找人 → 汇报）；产物预览（表格 / Excel / PPT / Word / 网页 / 流程图 / 音视频）

日期：2026-12-16

接着 [0062](./0062-layering-and-decoupling.md)（分层）、[0064](./0064-agent-capabilities-not-identities.md)（智能体按能力不按身份）、
[0074](./0074-resume-after-usage-limit.md)（撞上限自动续）。方案原文：`/root/IvyeaOps-Bot中控台与产物预览方案-2026-12-16.md`（私人方案，不进仓库）。

## 背景
维护者 2026-12-16：「工作台多 bot 可以实现吗？有个中控台，盯 AI 干活的进度，列个任务白板，就会去挨个执行，自动完成全部工作再汇报，对齐。
可以根据任务自动调用本地其它的 agent、bot，自动跟进……有个 bot 按钮入口，点击之后就进入 bot 工作页面，此时侧边栏也变为 bot 的侧边栏。
另外能力市场里面的智能体下面那一大堆是干嘛用的？能在任务台的右侧或者输出的对话页面再加个功能吗？Claude 网页端有的功能，比如做的表格的预览，
图片视频的预览，html 的预览等。这些在 bot 能用吗？」

参照过的开源项目：Orca（stablyai/orca，多智能体并行 + 看板）、builderz-labs/mission-control（完成要有验收记录、心跳）、
BloopAI/vibe-kanban（任务卡 = 一次智能体运行；已停更）。只借结构，不引依赖。

## 决定

### 一、Bot 中控台（`server/app/services/bots/`，一层一文件）
| 文件 | 职责 |
|---|---|
| `model.py` | 卡片 / 工作单的状态与**纯函数**（能不能跑、上游死没死、验收后去哪、预算估算、环检测）。不碰 IO，单测直接测 |
| `assign.py` | 派活打分：能力过滤（程序卡只给 ops、智能体要能调工具）→ 角色字面匹配 +3、拆任务时建议的 +2、全局主脑 +1、每张在做的 −2；验收优先找**另一家** |
| `store.py` | `data_dir/missions/<id>/mission.json`（原子写）+ `events.jsonl`（序号，4000 条截断）+ 每张卡的工作目录 |
| `roster.py` | 名册 = 程序 Bot「ops」+ `agent_backends.registry.detect_all()` 每一家；角色 / 停用存 `data_dir/bots/roster.json`。**不带 account**（可能是邮箱） |
| `prompts.py` | 拆任务 / 执行 / 验收 / 汇报 / 追加 五段提示词与解析（宽松 JSON，先剥围栏） |
| `runner.py` | 唯一碰执行层的地方：智能体走 `limits.run_task`（撞上限自动换号仍只在那一处）；程序卡走 `ivyea_ops_tools.call_tool` |
| `scheduler.py` | 每个工作单一个循环：挑能跑的卡（并发 3，智能体每家 1 张、程序 2 张）→ 执行 → 验收 → 下一张；一处 `_update` 串行化读改写 |
| `service.py` | 归属校验（管理员或本人）、对外动作、收件箱来源 |

- **程序 Bot 只读**：`call_tool(..., BridgeContext(mode="none"))`，按 `policy.decide` 只放 R0/R1（291 个工具里 195 个），R2/R3 一律
  「需要你」并给页面链接。拆任务时也只把 R0/R1 列给模型。
- **写文件要批准**：卡片标了 `write` 的，开始前停在「需要你 · 要写文件」，批准后才以 `write=True` 跑。
- **验收**：每张卡做完由另一家（没有别家才自己）按卡上的验收标准逐条判；没过带修改意见返工，最多 3 次；判不出来 → 需要你。
- **预算**：按调智能体的次数算——拆任务、执行、验收、汇报、追加都算，程序卡不算；开始时给「已用 + max(6, 2×估算)」，估算 = 每张卡执行 + 验收 + 一次汇报；到了停下问你「再给 N 次」。
- **找人**：需要你的卡进收件箱（新来源 `bots`，处理掉自己消失）、发 `bot.needs_you`；做完发 `bot.report`。两个事件进默认清单——
  不用 Bot 的人永远触发不到，老用户体验不变。
- **重启恢复**：`recover()` 把执行中 / 验收中的卡放回待执行，正在拆的标失败，写汇报中的接着写；lifespan 里 `skip_bg` 时不起循环。
- **为什么智能体拿不到 ops 业务工具而要有程序 Bot**：`run_task` 给外部智能体的是共享层（数据源中转），不是 ops 的 291 个业务工具；
  而且 `write=False` 时 Claude 连文件都读不了——所以上游结果一律内联进提示词，不靠读文件。

### 二、Bot 页面（`client/src/pages/bots/`）
- 入口：新壳一级项「Bot 中控台」（`/bots`，模块键 `agents`）；旧壳不加（旧壳要和改造前一致）。
- **侧栏插槽**：`layouts/sidebarSlots.tsx` 按路径前缀登记「进去后整条侧栏换成谁」，MainLayout 只调 `sidebarSlotFor`，不认识页面。
  「回工作台」回进 Bot 之前最后待的页面（`lib/sidebarSlot` 记在 sessionStorage）。
- 总览：说目标（可选「拆完直接开始」，默认先给你看白板）、工作单列表、监控墙（每家此刻在做哪张——只列你看得到的工作单）。
- 工作单页：白板按状态分列（「需要你」在最前，空的「需要你」「失败 / 跳过」不占列；手机竖排）；卡片详情浮在右侧（挤白板的话六列只剩一半宽）；
  汇报页签 + 「接着做」（批注拆成新卡接在后面，已完成的不动）；动态页签。数据：长轮询 events，每来一批重取整份，前端不重放状态机。
- 能力市场 → 智能体：最上面是 Bot 名册（管理员可改角色、停用）；原来那二十多张卡其实是 **IvyeaAgent 主脑可切的模型服务商**，不是智能体，
  收进默认折叠的一块并把标题写明。

### 三、产物预览（`services/file_preview.py` + `components/preview/`）
- 一个预览器三处用：任务台右侧栏的文件、对话回答里的代码块 / 表格（`MarkdownReport artifacts`）、Bot 卡片产出。
- 后端：xlsx（openpyxl，500 行 × 60 列 × 30 个表）、pptx（python-pptx，逐页文字 + 备注）、docx（**不加依赖**，zipfile + ElementTree 转 markdown）；
  html **永远不 inline**；inline 响应带 CSP sandbox + nosniff；视频音频靠 Starlette FileResponse 自带的 Range。
- 前端 HTML 两档：静态（不跑脚本，`sandbox="allow-same-origin"`）/ 运行（`sandbox="allow-scripts"`，不透明来源，读不到 ops 的 cookie / 父页面；
  CSP 只放行几个常见 CDN，`connect-src 'none'`）。**两个 sandbox 值永不同时给**。
- 流程图：新依赖 `mermaid`（按需加载，securityLevel strict，渲染成 `<img>` 里的 svg）。表格「下载 Excel」走 `POST /api/preview/xlsx`（服务端生成，
  前导零的编号不转数字）。

## 后果
- 加一家能干活的智能体：在 `agent_backends` 注册即可，名册、派活、验收都自动认；Bot 代码里没有按智能体 id 分叉（`check-agent-neutral` 守着）。
- 加一个「进去换侧栏」的板块：`layouts/sidebarSlots.tsx` 加一行。
- 坑：`routers/bots.py` 里通配的 `POST /missions/{mid}/{action}` 必须**最后**注册，否则 `/followup`、`/cards` 被它截走（`test_routes_order_and_gate` 守着）。
- 坑：验证台会在路由后面拼 `?t=主题`，带查询串的路由要以 `&` 结尾（`/console?session=s3&`、`/capabilities?tab=agents&`），否则最后一个参数被读成 `s3?t=…`。
- 验证：`tests/test_bots.py`（纯函数 + 假执行层整单跑通：换号、拒绝、返工用尽、预算、追加、拆失败、归属、恢复、路由顺序）、`tests/test_file_preview.py`；
  `e2e/bots.mjs`（harness/mockBots.ts 有状态假后端）、`e2e/artifact-preview.mjs`。
