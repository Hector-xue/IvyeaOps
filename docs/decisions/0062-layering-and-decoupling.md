# 0062 分层解耦整改：路由只做传输层、业务层不认识 HTTP、前端只走 api 层；边界由守卫测试锁住

日期：2026-12-08

## 背景
整改前的依赖图（`import` 含函数内延迟导入）：

- **后端**：业务层 import 路由层多处（Agent 工具、报告服务直接调路由函数）；core 反向 import services 3 条；
  业务层 / 底座里 8 组循环依赖；路由文件里有建表和 SQL；`routers/ivyea_agent.py` 2199 行、`home.py`
  1499 行、`monitor.py` 1405 行，业务逻辑大量写在路由函数体里，Agent 工具想复用只能 import 路由。
  业务层抛 `HTTPException`，离开 HTTP 就没法用。
- **前端**：领星 8 个页面 + 设置面板直接拿 axios 实例拼 43 处地址；12 处绕过 api 层的 `fetch`；
  通用组件反向引用页面（浮窗嵌整个 Console 页、ToolsOverlay 引 listing 页的接口、设置对话框引设置页的常量）；
  lib 引组件的类型。
- **样式**：17 个全局样式文件，`!important` 1604 处，`:not(#x)` 纯提权 376 处。

## 决策
**后端三层，只许往下依赖**：路由层（`app.routers.*`、`app.agents.routers.*`、`app.agents.router`、
`app.agents.ws`、`app.main`）只解析参数、鉴权、包响应（SSE / 文件 / HTML / WebSocket）；业务层
（`app.services.*`、`app.agents.*` 其余）不认识 HTTP；底座 `app.core.*` 不依赖上面两层。

1. 失败一律抛 `core.errors.ServiceError(status, detail)`，main 把它映射成和 `HTTPException` 一样的响应体；
   照搬 Node 的接口（agents 的 git 接口回 `{error, details}`）用 `ContractError(status, body)` 原样输出。
   `try/except Exception` 里抛出的 `ContractError` 要先 `except ContractError: raise`，否则被吞成 500。
2. 流式接口：业务层 yield 事件（dict / 元组 / 文本行 / `core.streaming.HEARTBEAT`），帧格式
   （`data: …\n\n`、`:hb`）由路由的 `routers/_sse.encode` 加。
3. core 需要通知上层时只发事件、上层登记监听（`core.jobs.add_terminal_listener`，notify 在导入时登记）——
   依赖倒置，不反向 import。
4. 循环依赖拆法：把双方共用的那一块抽成更低的模块（`token_report`、`agent_context`、`lingxing_ai`、
   `source_canary`、`automation_steps`、`watchlist.asins.recent_alert_items`…）。
5. **不留兼容转发**：搬家后调用方和测试一次改到位，旧位置不保留「为老调用方」的再导出。
6. 超大文件按职责拆：`listing/visuals.py` 2075 行 → 词汇表 / 提示词编译 / 视觉画像 / 计划规范化 / 任务入口五个模块。

**前端分层**：`pages · layouts` → `components · hooks` → `lib` → `api · types`。页面和组件只调 api 层的函数；
挂整页的容器（设置对话框、Agent 浮窗）放 `layouts/`；跨层用的触发器（`openSettings`、事件常量）放 `lib/`。
agents 子树只用宿主的 `lib/` 与 `api/`；唯一例外是「添加文件夹」弹窗用宿主的 FolderPicker——
它经 createPortal 挂在 body 上，在 agents 的 Tailwind 作用域之外，子树的样式到不了。

**守卫测试**：`server/tests/test_architecture.py`（后端五条）与 `server/tests/test_frontend_layers.py`
（前端五条，含裸 fetch 白名单与「白名单别过期」的反向检查）。两份都在副本里植入违规实测过会红。

## 理由
- 逻辑在路由函数体里时，Agent 工具、定时任务、报告服务想复用只能 import 路由，路由又 import 它们 → 环；
  业务层抛 HTTPException 则离开请求上下文就语义不明。把 HTTP 关在最外一层，业务层才能被任何入口调用。
- 「转发一下老名字」看似无害，但测试对旧模块打桩时，**被搬走的函数根本不读旧模块的全局**，补丁静默失效、
  测试照绿。整改中逐个核对过：取值找定义处、打桩找调用处（`listing/visuals` 拆分时 9 处打桩据此改到新模块）。
- 守卫只防新增：规则一旦写进测试，下一次图省事把逻辑写回路由、在组件里直接 axios，CI 当场红。

否掉的做法：
- **样式整体改 `@layer`**：很多 `!important` 是为了压内联样式，层内普通声明压不过内联；`!important` 在层里
  优先级还会反转。机械替换必然改变外观。
- **把 FolderPicker 挪进 agents 子树让规则好看**：它的原注释写明是给主侧栏（非隔离区）写的宿主样式组件，
  宿主的 SessionRail 也在用；挪过去是为了过规则而违背设计，已撤回。

## 后果
- 依赖图：业务层 / 底座 → 路由层 0 处；core → 上层 0 处；路由层以下循环依赖 0 组；路由里建表 / SQL 0 处；
  业务层 import fastapi 只剩两处有理由的（`core.security` 鉴权依赖本身就是 FastAPI 依赖项、
  `capabilities.registry` 职责就是读路由表）。
- 前端：页面 / 组件 / 布局里直接 axios 0 处；裸 fetch 只剩白名单里 5 个文件（崩溃上报、重启期探活、下载文件 / 图片，
  它们故意不走 axios 拦截器）。listing 的接口保留自己的 axios 实例——生图请求很长，不能套公共实例的 30 秒超时。
- `HubSettings` 类型补了 lingxing_* / mail_* / cockpit_sync_* 共 57 个字段（由服务端默认值生成）；类型一补，
  当场查出领星首页上下文里一处改形状后的 `st.data.master_enabled` 取值。
- 样式：删掉 95 条「同文件内必然被后面覆盖」的死声明（判定：后面有选择器文本完全相同、同一条 at-rule 链、
  同属性、重要性不低的声明）。提权写法的处理见下节。
- 代价：测试对私有符号的打桩跟着模块搬家，改测试时必须按「调用方在哪」改，不能按「定义在哪」改。

## 样式提权写法（`:not(#x)`）的处理
refine.css 的 `:not(#rf)` / `:not(#rw)` 和 ds-craft.css 的 `:not(#ds-x)` / `:not(#fit…)` 是给选择器白加一个 id 的
特异性，用来压过前面 lucent-skin / quiet-skin / ds 里更具体或带 `!important` 的规则。整改前共 295 条规则带这种写法。

**判定方法（静态证明，不依赖页面上碰巧有什么元素）**：去掉提权只会让该规则的特异性少 (1,0,0)；同来源、
同重要性的两条声明谁赢只看（特异性，出现顺序）。所以对每条带提权的声明，枚举所有可能与它落在同一元素上、
争同一个计算值（同名属性、简写 / 展开关系、`all`）、重要性相同、能在同一套主题下同时成立的声明，比较去掉
提权前后胜负是否翻转；多条一起去时双方都按「去后」的特异性算，有翻转的退出候选集，迭代到稳定。
- 主题条件按 `lib/themes.ts` 真实映射算：ivy 主题下 `data-skin` 是 lucent、`data-mode` 是 light，
  所以 lucent-skin 的规则在 ivy 下照样生效，必须算进去。
- 按需加载的样式块（agents 的 Tailwind、Brain、Listing 等分块）和组件里注入的 `<style>` 顺序不确定，
  只要前后任一状态特异性相等就按危险处理。
- `#root` 是 index.html 里的裸 `<div>`、一个元素只有一个 id、元素本身和它的 `::before` 是两套计算样式——
  这几条用来排除不可能落在同一元素上的组合。

**结果**：能证明零影响的只有 3 条（refine.css 里重复写了两遍的 `.dsx-tab.on::after` 与侧栏 `.ni.active::before`），
已去掉；其余 292 条每条都至少能找到一种主题 / 元素 / 加载顺序会因此换赢家——按被它压住的规则所在文件分：
ds.css 91、workbench.css 63、quiet-skin.css 36、ds-craft.css 35、agents 的 Tailwind 分块 26、refine.css 自身 21、
lucent-skin.css 12、insight.css 7、selection.css 1（一条规则只记第一个翻转原因）。这些提权是**有意的覆盖**，保留。

**验收**：删死声明和去提权两步，都用 2 个 ivy 主题 × 桌面 / 手机 × 35 个路由的全元素计算样式快照（含
`::before`/`::after`）比对前后，零差异才提交。快照哈希前先按属性名排序——Chrome 枚举 CSS 变量的顺序会随
样式表注入顺序变，不排序会出现「每个元素都不同」的假差异。同一份代码拍两遍，每次仍会有一页整页不同
（页面数据没稳定就被拍到）；侧栏会话的时间标签过了零点会从「时:分」变成日期、服务器监控是实时数据——
这类差异一律把那一页在前后两种状态下各重拍一次，两边一致才算排除。实测：删死声明前后、去提权前后都是零差异
（每份 140 页、约 5.5 万个元素，其中伪元素 264 个）。

否掉的做法：**把提权改写成 `@layer` 或提高前面规则的顺序**——要动被压的那一侧（多为 lucent/quiet 皮肤，
所有主题共用），波及面比 ivy 专属的提权大得多，而且收益只是写法好看。
