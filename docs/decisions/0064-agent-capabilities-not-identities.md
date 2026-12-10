# 0064 调用方只认能力、不认是哪一家：审计统一执行器、适配器不往上依赖、守卫测试

日期：2026-12-09

## 背景
0063 把全局智能体做成了可插拔（协议 + 注册表 + 每家一个适配器），但复查时发现五处没解耦干净：

1. **审计各写一套执行**：`runners._build_runner_cmd` 按执行器名 if/elif 拼 hermes / codex /
   antigravity / claude 的命令行，ASIN 审计、广告审计各自起子进程、读 stdout、发 SIGTERM；
   同样的事每家适配器里又写了一份。两份已经对不上（审计的 claude 走 `--print` 纯文本，
   适配器走 stream-json），ASIN 审计的 IvyeaAgent 路径更是另写了一份 HTTP 流 + 停止。
2. **共享层和适配器互相 import**：`shared_layer/connect.py` 里按 agent 名写各家的接入代码，
   适配器又 import 共享层取 MCP 地址 —— 绕成环。
3. **调用方按 id 分叉**：知识库（3 处）、知识库前门、连接中心、任务台外部会话桥都写着
   `current_id() == "ivyea"`。这已经造成一个实际问题：知识库上传后只在全局是 IvyeaAgent 时才重建索引，
   换成别家后新上传的知识搜不到。
4. **前端也按 id 分叉**：系统配置 → 智能体 写死 `r.id === "ivyea"` 判断「共享层内置」「模型在别处配」。
5. **任务台 Console.tsx 1168 行**，会话状态、发一轮、接活轮、停止、审批、打开历史、版面全在一个组件里。

## 决策

**一、能力替代身份。** `Capabilities` 加上调用方真正关心的几件事，调用方只问它们：

| 旗子 | 意思 | 谁在问 |
|---|---|---|
| `builtin_shared` | 共享层（数据源 / 知识库 / 技能 / 记忆）是它自带的，不用接 | 全局智能体选择、设置页 |
| `model_override` | 能在 ops 里单独指定它用哪个模型 | 设置页「各家用哪个模型」、`set_model` |
| `native_console` | 任务台对话走它自己的会话协议 | 任务台外部会话桥 |
| `native_knowledge` | 知识库住在它这儿 | 知识库对话 / 状态 |
| `vision_chain` | 自带视觉降级链 | 看图路由 |

需要它额外提供方法的，用可选的 runtime-checkable 协议：`SharedConfigurable`（把共享层写进它自己的配置）、
`KnowledgeHome`（知识库在线流式 / 离线通道 / 一次性回答）、`VisionChain`。看图路由的种类相应从
`"ivyea"` 改成 `"chain"`，是谁放在单独的 `agent` 字段。

**二、审计统一执行器**（`services/audit_runner.py`）。审计只调 `registry.get(id).run_task(TaskRequest)`：
- 选谁跑：`auto` = 审计单独指定的那家（`audit_default_runner`，老配置的 `hermes` 按随包那一家处理，
  不打断不做设置的老用户）/ 全局智能体；它不能干活时按目录里的 `fallback_rank` 找替补
  （Hermes / Antigravity 不当替补）。手动指定的只用它，用不了就把原因原样给用户。
- 停止 = 取消 `run_task` 所在的协程，由适配器让那一家真停（命令行杀进程树；IvyeaAgent 调 serve 的
  停止接口 —— serve 设计成调用方断开不打断轮次）。
- 进度 = 适配器经 `on_progress` 回传正文增量（写进实时日志）和「正在调用 X…」。
- `TaskRequest` 分开 `skill`（Skill 中心里的名字，外部智能体经共享层读）和 `builtin_skill`
  （随包那一家技能库里的 id）：同一个 ASIN 审计技能在两个目录里名字不一样。
- `runners.py` 只剩「按名字找可执行文件」。

**三、适配器不往上依赖。** `agent_backends` 只许依赖 `app.core` 和 IvyeaAgent 自己的服务客户端；
要 ops 的东西（共享层地址、给外部智能体的说明、知识检索、确保已接入）走 `agent_backends/ops_port.py`，
由组装根 `app.main` 在启动时 `shared_layer.port.install()` 注入。`shared_layer/connect.py` 改成通用逻辑，
只经 `SharedConfigurable` 干活，不写任何一家的名字。

**四、守卫。** 后端 `tests/test_architecture.py` 新增四条：业务层 / 路由层不许按智能体名字分叉（`app/agents/`
CloudCLI 移植子树例外，它按 provider 分派到各家会话格式，另一套体系）；适配器不许往上依赖（白名单写明理由，
过期即红）；几个中立模块整个不许出现任何一家的名字；守卫正则自检。前端 `scripts/check-agent-neutral.mjs`
（进 CI）守同一条规则和 Console.tsx ≤ 400 行。

**五、任务台拆成组装根。** Console.tsx 只做组装（246 行），逻辑进 `pages/workbench/console/`：
`useSessionState` / `useComposerState` / `useLiveTurn` / `useSendTurn`（附件整理在纯函数
`prepareTurnInput`）/ `useStopTurn` / `useTurnDecisions` / `useSessionLoader` / `useConsoleEntry` /
`ConsoleViews`。行为不变，14 个真实组件树用例照旧全过。

顺带：`agent_registry`（外部会话页的命令行驱动表）里按 id 的分叉改成定义字段
（`model_flag` / `resume_subcommand` / `live_models` / `live_models_complete` / `auth_probe`）。

## 后果
- 加一家智能体 = 写一个适配器 + 在 `catalog` 登记；审计、知识库、设置页、任务台不用改。
- 广告审计不再拒绝手动选的 IvyeaAgent / Antigravity（老白名单只有 hermes / codex / claude）。
- 外部智能体跑审计时也有逐步进度和过程记录（steps.json），停止对每一家都真停。
- 知识库上传后不管全局是谁都重建索引。
- 留着没动：`app/agents/` 里按 provider 的分派（CloudCLI 移植，守卫里列为例外并写明理由）。

## 以后写代码的规矩
- 不写 `if agent_id == "xxx"`：要么问 `capabilities()`，要么定义可选协议让那一家实现，差异写进适配器。
- 适配器要 ops 的东西走 `ops_port`，不 import 业务层。
- 状态机 / 解析 / 拼参数抽纯函数单测；一个文件一件事，组件只做组装。
