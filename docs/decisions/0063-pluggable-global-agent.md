# 0063 全局智能体可插拔：协议层 + 注册表 + ops 共享层（MCP）+ 任务台外部智能体桥

日期：2026-12-09

## 背景
ops 里所有要用到 AI 的地方都直接绑死在 IvyeaAgent 上：分析工具调 `ai_synthesis_service` 时
内部是一串写死的降级链，任务台把每一轮原样转发给 agent serve，看图另走一套「看图模型」配置。
用户本机同时装着 Claude Code、Codex、Antigravity、Hermes，想把其中一家当作「全局智能体」，
同时要求：

1. 换了以后**所有**用 AI 的地方都跟着换，任务台也一样；
2. 知识库、记忆、技能不能因为换智能体就丢；
3. 全局智能体能看图就直接让它看，不能看才用单独的看图接口；
4. 发版包照旧自带 IvyeaAgent（用户选「继续打包，同时支持切换」）。

## 决策

**一、协议层**（`services/agent_backends/protocol.py`）
- `AgentBackend`：`capabilities()` / `detect()` / `generate(TextRequest)` / `see(VisionRequest)` /
  `run_task(TaskRequest)`，以及可选的 `chat(ChatRequest)`（任务台一轮，流式 + 原生续聊）。
- 各家只翻译成统一事件：`session` / `text` / `tool_start` / `tool_end` / `done`。
- 失败一律抛 `AgentError(agent, message, kind)`，`kind` 区分没装、没登录、超时、失败，
  界面据此告诉用户下一步。
- `Capabilities` 只声明 **ops 真接通了的**能力，否则界面会摆出点了没用的按钮。
  - Claude Code：逐步审批、提问卡、插话都接上了（stdin 控制协议，见下）。
  - Codex / Antigravity / Hermes：命令行没有这类回调，这几项是 False。
- `ChatRequest` 里和「问人」有关的字段：
  - `ask` 是回调，`approve_writes` 表示审批放行档，`questions` 表示允许弹提问卡。
  - `inbox` 是跑着时插话用的队列，元素是 `(text, ack)`，`ack` 是同步回调。

**二、注册表**（`registry.current()` / `current_id()`）
- 全局智能体存在系统配置里，默认 `ivyea`。
- `ai_synthesis_service` 对外函数签名不变，内部改为走注册表，所有调用方自动跟随。
- 单独指定过的（例如审计的 `audit_default_runner`、领星复核的多模型）照旧生效；
  领星复核默认改为「跟随全局」。

**三、共享层**（`services/shared_layer`）
- ops 自己的 MCP 端点 `/api/mcp` 就是共享层：知识库、共享记忆、技能、数据源直通。
- 每家智能体签一枚自己的令牌（`token_for`），一键写进它的配置。Claude Code 跑任务时用
  `--strict-mcp-config` 只挂这一个。
- 记忆不跟着某一家智能体走，存在 ops 里，换智能体时不会丢。

**四、看图路由**
全局智能体能看图就由它看，不能看就走「看图模型」那一档，再不行退回 IvyeaAgent。
看不了时报出原因，不再吞掉。

**五、任务台外部智能体桥**（`services/console_bridge`）
- `store`
  - 外部智能体的会话由 ops 自己存（sqlite），id 以 `ext-` 开头，记下那一家的原生会话 id
    以便 `--resume`。
  - 详情按 agent serve 的同一格式吐出（按轮分页、`turn_times`、工具步骤按
    `tool_calls` / `call_id` 锚定），前端的 restoreSession 不用写两套。
- `frames`
  - 统一事件 → 任务台事件（start / token / step / final / error / cancelled）的纯函数状态机。
  - 只产出 `(事件名, 数据)`，编成 SSE 是路由层 `routers/_sse.encode_named` 的事（ADR-0062）。
- `turns`
  - 一轮由独立的 asyncio task 生产、经队列给 SSE 生成器消费：关掉页面只是没人看了，
    这一轮照跑、照样落库（和 IvyeaAgent 的「断开不打断」一致）。
  - 「停止」会 cancel 这个 task，`CliRun` 杀掉整棵进程树。
  - 没实现 `chat()` 的后端退回 `run_task`，把之前几轮写进提示词，一次出整段。
- 分流规则：
  - 续一条会话时，会话在哪家就由哪家接着聊：IvyeaAgent 的老会话即使全局已经切走，
    也仍回 IvyeaAgent。
  - 新开会话交给当前的全局智能体。
- 权限映射（Claude，`ClaudeBackend.chat_mode_args`）：
  - 「只读」：`--tools ""`，只开共享层工具，碰不到本机文件。开了提问卡时只额外留
    AskUserQuestion，这个工具不写东西，只是停下来问人。
  - 「审批放行」：工具全开，`default` 加 `--permission-prompt-tool stdio`。
    - 每一步写操作发 `can_use_tool` → `console_bridge/asks` 发出审批卡（和 IvyeaAgent 同格式）
      → 用户在任务台点了以后，从路由线程送回 → 写回 `control_response`。
    - 归属、留痕、推送和 IvyeaAgent 那条路用同一套记账（经 `Hooks` 注入，桥不认识那些表）。
  - 「完全放行」：`bypassPermissions`。开了提问卡时也走 stdio，但只有提问会停下来问人。
- 接不上逐步审批的那几家选「审批放行」：**按只读跑，并在回答开头写一句说明**。
  悄悄放开写是越权，悄悄挡掉用户会以为它坏了。
- Claude 的 stdin 控制协议（`agent_backends/claude_control`，纯函数，2.1.337 实测）：
  - 先发 `initialize` 握手，之后每次要许可都会收到 `can_use_tool`。
  - AskUserQuestion 走同一条路，答案放进 `updatedInput.answers`，格式是 `{问题原文: 选项}`，
    正好是任务台提问卡发回来的格式。
  - 跑着时再写一条用户消息，会并进**当前这一轮**（只出一个 `result`），所以第一个 `result`
    一到就关 stdin。之后才到的插话回 `accepted:false`，前端排到下一轮。
- 外部智能体会话的回退返回 409，前端不显示按钮。「接进活轮」返回 404，前端退回
  「等落盘的回答」。

## 理由
- **否掉「发版不带 IvyeaAgent、只给安装按钮」**：用户选了继续打包。
- **否掉「任务台对外部智能体走 run_task 一次出整段」**：
  - 任务台的核心体验就是看着它一步步做、能停、能接着聊。
  - Claude Code 的 stream-json 自带增量正文、工具起止和会话 id，原生续聊比回放历史更省 token，
    也更忠实。
  - run_task 只作为没有 `chat()` 的那几家的退路。
- **否掉「把外部会话也塞进 agent serve 的会话库」**：
  - 那要改 agent 仓库并让它认识别家的事件格式，耦合方向反了。
  - ops 自己存一份，详情对齐同一格式，前端零分叉。
- **审批放行没有退成只读**：第一版因为以为 `-p` 模式接不上审批，就退成了只读。后来查到
  `/agents` 页面的 claude_driver 早就在用 stdio 控制协议，实测审批、提问、插话都能接上，于是改成了
  真审批。教训：说「外部接口做不到」之前，先查本仓库里有没有人已经做到了。
- **不在只读档用 `--permission-mode plan`**：那会让 Claude 停下来等确认，而 -p 模式没人能点确认。
  用 `--tools ""` 只留共享层 MCP，边界由工具面而不是提示词保证。

## 后果
- 新增一家智能体 = 写一个适配器 + 注册。要进任务台流式就再实现 `chat()`，不实现也能用
  （退回整段）。
- 外部智能体会话都不支持按轮回退：几家都不记文件快照。逐步审批、提问卡、插话只有
  Claude Code 接上了，其余几家的命令行没有回调。
- 坑（已在代码里写明）：
  - **只读档必须在系统提示里讲清「你没有文件和命令工具」**。实测不讲的话，Claude 会在正文里
    「演」一段 `<invoke name="Bash">` 文本，界面上就是一坨假代码。见 `claude.READONLY_NOTE`。
  - Claude Code 按工作目录存会话，`--resume` 要在**同一个 cwd** 里跑，所以每条外部会话固定一个
    目录（工作区路径，或 `data_dir/console_external/<id>`）。已实测同目录续聊能记住上一轮
    （2.1.337），换目录的反例没测。
  - 业务层产出 SSE 文本违反 ADR-0062，但守卫测试拦不住（`ivyea_agent_service` 透传 agent
    字节流的那一处是合理例外，加守卫要开例外清单）。评审时要看。
- 顺带拆分：
  - `Console.tsx` 从 1736 行拆到 1167 行：纯计算抽到 `console/derive.ts`，各块状态拆成 hook。
  - 修了 `useStickToBottom` 的监听依赖渲染时的 `ref.current`、时序一变就挂不上的问题。
    改为在 layout effect 里核对真实节点。
