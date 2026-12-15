# 0074 撞到额度上限后自动接着做；Codex 也进多账号

日期：2026-12-15

接着 [0073](./0073-cli-subscription-accounts-switch.md)。

## 背景
0073 做完后，账号快用完时可以手动或自动切号。但真正撞上限的那一刻（一轮跑到一半被拒）还是要人回来处理：
任务台那一轮报错停下，报告 / 审计直接失败，终端里开的 Claude Code 会话卡在「You've hit your session limit」。
维护者要的是撞上限后**自动接着做**：有别的号就换号继续，没有就等额度重置后继续。用 Codex 的人也不少，Codex 要同样能存多个号。

## 决定

**一、认出来和怎么办分开，方向只往下。** 适配器只负责认：那一家说额度用完了就抛
`AgentError(kind="limit", resets_at=…)`。怎么办（换号 / 等重置）由账号库经
`agent_backends.limits.register` 登记进来，智能体层不认识账号库，也不按「是哪一家」分叉。
- Claude Code：stream-json 里的 `rate_limit_event` 带 `status: "rejected"` 和 `resetsAt`（2.1.347 实测），
  或者结果文字是「You've hit your session / weekly limit」。
- Codex：`turn.failed` 的错误文字「You've hit your usage limit」/ `usage_limit_reached`（0.177 程序里的原文）。
- 「API Error: Rate limit reached」这种过几秒就好的请求频率限制**不算**，不换号。

**二、ops 自己跑的活：换了号就当场重跑。**
- 任务台（console_bridge）：同一轮里重来。能原生续聊的（Claude）在同一个会话里说「接着做，别重复已完成的」；
  不能的（Codex 走整段提示）把原话再跑一遍，并提醒先看看做了一半的改动。最多换 3 次。
- 报告 / 审计 / 自动修复 / 综合分析：`limits.run_task` 代替 `backend.run_task`，换号后重跑。
- 没有别的号：任务台排一个「到点接着做」（`console_external/_resume.json`，重启不丢），重置后多等 90 秒再跑一轮；
  用户在那之前在这条会话里发了消息就作废（以人为准）。周额度要等好几天的（超过 26 小时）不排。
  后台报告不等：等几个小时再出报告没有意义，按「额度用完了，几点重置」报错。

**三、换号的规则（policy.pick_spare，纯函数）**：当前号标记「用完了，到几点」，那之前不再选它；
先把其他号的额度重读一遍，挑剩得最多、且至少剩 10% 的；读不到额度的号不选。
两分钟内又有活撞上来（多半是同一次见底）不再换第二次，直接用刚换上的号。读到额度恢复了，标记提前作废。

**四、终端里自己开的会话：装一个钩子，默认不装。** Claude Code 有 `StopFailure` 钩子（撞上 API 错误时触发），
登记成 `async` + `asyncRewake` 后，钩子以退出码 2 结束就会把空闲的会话叫醒、把 stderr 当提示开始新的一轮
（2.1.347 实测）；而且运行中的进程每次请求前会重读凭据文件（实测：换掉凭据文件后下一句就用上新的），
所以换号后不用重启会话。打开「终端会话也续」= 在 `~/.claude/settings.json` 的 `StopFailure`（matcher `rate_limit`）
里加一条 ops 的钩子，其余设置原样保留，关掉就删掉那一条。
- 钩子和 ops 之间走文件，不走 HTTP：钩子把请求写进账号库的 `_hits/<id>.req`（目录 0700），ops 每 2 秒看一眼、
  回 `<id>.ans`。这样钩子不用拿 ops 的登录凭据。
- 换好号了马上叫醒；没号可换就睡到重置时间（最长 5.5 小时，钩子的 timeout 登记成 6 小时）再叫醒。
- ops 自己起的 `claude -p` 也会加载用户设置里的钩子：ops 给它的环境带 `IVYEA_OPS_TASK=1`，钩子看到就不管（ops 当场处理了）。
- Codex 没有能叫醒会话的钩子，这一项不支持（`hook_state` 回 None，界面不显示开关）。

**五、Codex 多账号**：Codex 的登录整个在 `$CODEX_HOME/auth.json`，切号只换这个文件。认账号看 id_token 里的
用户 id + 工作区 id（同一个 Team 工作区的成员共用 `account_id`，只看它会认错人）。
- 登录用设备码（`codex login --device-auth`）：页面显示登录链接和一次性码，命令行自己等登录完成，网页每次来问最多等 20 秒。
  不用 `codex login` 默认那种回调到 `localhost:1455` 的方式 —— 回调落在用户自己的电脑上，到不了服务器。
- **`codex login` 一启动就删掉所在 CODEX_HOME 里现有的登录**（0.177 实测，开发时因此把维护者的 Codex 登出了一次）。
  所以登录只在临时目录里做；原来没登录的，加完的号直接生效。
- 配了 `cli_auth_credentials_store = "keyring"` 的登录在系统钥匙串里，这里不碰，直接说做不了。

## 取舍
- 默认开「撞上限自动续」：以前撞上限只会报错，现在多做的只是「换号重跑 / 到点续一轮」，不做任何设置的老用户
  没有账号库时只会多一个「几点自动接着做」，这一轮的结果和以前一样是停下。不想要可以在账号区关掉。
- 终端钩子默认不装：它会改 Claude Code 自己的设置文件，必须用户明确打开。
- 后台报告不等重置：把「等几个小时」藏在一个进度条后面，比直接说「几点重置」更难理解。

## 后果
- 适配器新增 `kind="limit"` 时，`raise_if_failed` 之外的路径（比如生成文本 `generate`）同样会抛它；调用方没接的照旧当错误处理。
- 账号适配器协议多了 `login_kind` / `parse_login` / `hook_state` / `hook_install` / `hook_remove`，新增一家要写全（做不到的回 None / 抛错）。
- 守卫：`tests/test_limit_resume.py`（认出来、换号重跑、任务台续跑 / 排队、换号规则、钩子安装与脚本、Codex 身份与设备码登录）。
