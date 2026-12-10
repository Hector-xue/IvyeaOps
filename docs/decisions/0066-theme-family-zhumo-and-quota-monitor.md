# 0066 主题家族 + 朱墨主题；AI 命令行额度监控走官方命令行的本地接口

日期：2026-12-09

## 背景
用户看了 VibeBar（NanmiCoder/VibeBar，一个菜单栏额度监控工具）的界面，要两样东西：
1. 一套类似风格的主题：Swiss 浅灰底、白色大圆角卡、黑曜石色只给选中 / 主动作、朱红只给数据高亮、斜纹灰进度槽。
2. 服务器监控里加一块「各家 AI 命令行订阅额度」的监控，参考它的做法。

**主题这边的拦路虎**：常春藤精装层（refine.css 等五个文件）把 `ivy-light`、`ivy-white` 两个 id 写死在约 290 条选择器里
（`:is([data-theme="ivy-light"],[data-theme="ivy-white"])`）。想让新主题复用这层精装，只能往 290 条里再塞一个 id ——
下一套还得再塞一遍。另外 refine.css 里有一批绿色是字面量（热力图五档、侧栏/登录页的墨绿调发丝线和投影、登录页底色），
复用这层的主题会原样透出绿色。

**额度这边**：各家订阅额度没有公开接口；直接调各家后端要拿 OAuth 令牌（读钥匙串 / 配置文件里的凭据），既脆弱又碰用户凭据。
VibeBar 的做法是只驱动官方命令行自己的本地接口（「零 OAuth」）。

## 决策

**一、主题家族（`ThemeDef.family`）。**
- themes.ts 的主题可以声明 `family: "ivy"`；`applyThemeAttrs` 在 `<html>` 上设 / 撤 `data-family`。
- 家族共用的规则一律写 `[data-family="ivy"]`（和原来的 `:is(...)` 特异性相同，旧主题像素不变 —— 用样式快照对比过：
  三套主题 × 全部页面 × 两种宽度的计算样式逐项比对）。
- 守卫测试（test_theme_registry.py）：
  - 同一家族点名两个以上成员 id 的非变量规则 → 失败（防止再手抄家族）。
  - 家族成员如果换了主色，家族令牌块里每个写死成「带色相」颜色的变量都要自己重新定义 → 否则失败（防止透色）。
- refine.css 里写死的绿色全部改成令牌（`--rf-tint-rgb`、`--rf-heat-1…5`、`--rf-login-bg`、`--rf-glow-rgb`、`--rf-sb-bg`、`--rf-title`、
  `--rf-fill-rgb`、`--rf-on-soft`），常春藤的值不变。

**二、朱墨主题（`zhumo-light`，常春藤家族成员）。**
- `zhumo-tokens.css` 换掉家族的全部带色令牌：底 #f3f4f6、墨 #131416、朱红 #ff4522（文字用加深的 #d9381a）。
- `zhumo-skin.css` 只放朱墨自己的形状：侧栏选中项实心墨胶囊、分段控件胶囊轨道、斜纹灰进度槽。
- 用色照 VibeBar：**一屏只亮一处朱红**。图表普通柱压成浅灰、只有最新一天亮朱红（TrendChart 给柱子加了 `last / neg / pc`
  语义类，主题据此上色；别的主题不认这几个类，样子不变）；经营汇总条换成白卡。
- 不改默认主题：不做设置的老用户看到的和以前一样。

**三、AI 额度监控（`services/quota/`）。**
- 每家一个适配器（`providers/`），协议只有 `id / label / agent / exe / login / fetch(binary)`；service 不认是哪一家。
  - Claude Code：`claude auth status`（JSON）+ `claude -p /usage --output-format json`（本地命令，不花额度）。
  - Codex：`codex app-server --stdio` 的 JSON-RPC：`account/read`、`account/rateLimits/read`。
  - Antigravity：`agy usage --json`。
  - Grok：`grok agent --no-leader stdio`（ACP）：`initialize → authenticate(cached_token) → _x.ai/billing`。
- 解析全是纯函数，测试用 2026-12-09 本机各家命令行的**真实回答**。
- 子进程：空沙箱目录做 cwd（不读到某个仓库的项目配置）、`child_env` 摘掉 ops 自己的凭据、自成进程组、超时整组杀。
  JSON-RPC 支持「软超时」：grok 没登录时 `authenticate` 永远不回，但后面的 `billing` 会明确回「Authentication required」。
- 读不到就照实说是哪一种（没装 / 没登录 / 登录失效 / 版本不支持 / 超时 / 其他）+ 下一步 + 原文片段；账号邮箱一律打码。
- 刷新节奏照 VibeBar：后台随机 20–40 分钟一次，全挂时 ×1.8 退避（最长 150 分钟）；手动刷新 10 秒冷却。可在面板上关自动刷新。
- 剩余额度跌到阈值（默认 20 / 10 / 5%）：收件箱出一条（现读缓存、不起进程），同一重置周期同一档只提醒一次；
  通知事件 `quota.low` **不进默认事件**，在通知设置里勾上才推。

## 后果
- 加同家族的新主题 = themes.ts 一行 + 一个令牌文件（守卫测试会列出必须覆盖的变量）+ 可选的皮肤文件。
- 加一家额度来源 = providers 里一个适配器 + registry 一行。Kimi / MiniMax 这类本机没装、验证不了的先不做。
- 代价：额度数据依赖各家命令行的输出格式，格式一变解析就读不到 —— 读不到时页面会写「回答里没有额度那几行」并给出原文，不会显示错的数。
- 坑：`.bi-hero` 的薄荷底是全主题共用、写死的（v4.1g），朱墨只在自己的皮肤里覆盖了，没动其他主题。
