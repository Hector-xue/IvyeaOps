"""Persistent runtime settings stored in {data_dir}/hub_settings.json.

Use hub_settings.get(key) from anywhere in the backend.
Empty stored values fall back to the corresponding env var.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

from app.core.settings_io import _path, _publish_json, _unique_fields, settings_lock

#: 下线的键。值原样留在配置文件里（回退版本还读得到），但不再进默认值、不给界面、不收写入。
#: 只有 core/settings_migrate 会读它们，把还在用的账号搬到新槽。
RETIRED: Dict[str, Any] = {
    "apimart_key": "", "apimart_base": "", "text_ai_providers": "", "vision_ai_providers": "",
    "deepseek_api_key": "", "openai_api_key": "", "dashboard_url": "",
    "assistant_provider": "", "assistant_model": "", "assistant_vision_model": "", "assistant_api_key": "", "assistant_base_url": "",
    "hermes_provider": "", "hermes_model": "", "hermes_api_key": "", "hermes_base_url": "",
    "hermes_fallback_provider": "", "hermes_fallback_model": "", "hermes_fallback_api_key": "", "hermes_fallback_base_url": "",
    # 2026-12-10 下线：审计单独指定执行器。界面上从来没有这一项，存量值全是早年迁移脚本写的
    # （hermes → ivyea-agent），不是用户选的；留着它，换了全局智能体审计也还跑在老的那家上。
    # 现在审计「自动」一律跟随全局智能体；没换过全局的老装机全局就是 IvyeaAgent，行为不变。
    "audit_default_runner": "",
}

_DEFAULTS: Dict[str, Any] = {
    # ── 模型只有三槽：主脑（ivyea_agent_*）、看图（vision_*）、生图（image_*）──
    # 看图：主脑自己能看图时可以空着。Listing 成图质检、竞品套图分析用它。
    "vision_provider": "",
    "vision_model": "",
    "vision_api_key": "",
    "vision_base_url": "",
    # IvyeaAgent local service — primary embedded agent/runtime. New installs
    # should not need to edit these; they are here so self-hosted deployments can
    # point Ops at a different local/remote agent service if needed.
    "ivyea_agent_url": "http://127.0.0.1:8765",
    "ivyea_agent_token": "",
    "ivyea_agent_auto_start": True,
    "ivyea_agent_provider": "",
    "ivyea_agent_model": "",
    "ivyea_agent_api_key": "",
    "ivyea_agent_base_url": "",
    # 生图：任务台作图、图片翻译、Listing 出图共用（services/image_model.py）
    "image_source": "",  # 未选过的旧安装有 API 时沿用，主动选择后严格遵从
    "image_model": "",
    "image_api_key": "",
    "image_base_url": "",
    # 语义检索的 embedding 配置曾经在这里（gbrain_embed_*），已随 GBrain 一起移除：
    # 知识库前门是 IvyeaAgent，它的检索后端由 agent 自己管（ivyea retrieval embeddings），
    # 这三个键写的是 ~/.gbrain/config.json，配了对 agent 一点作用都没有——纯误导。
    # Market data
    "sorftime_key": "",      # sorftime.com — 市场调研、关键词趋势
    "sif_key": "",           # sif.com — 深度分析工具箱（独立账号和 key）
    "sellersprite_key": "",  # sellersprite.com — 竞品关键词分析
    # 用户自建的 MCP 数据源（JSON 数组，见 services/custom_source_registry）。
    # 内置三家与这里互不影响；默认空数组 = 老装机升级后一切照旧。
    "custom_data_sources": "",
    "data_warehouse": "1",  # 沿用仓库原约定，默认启用，"0" 关闭。
    # 知识库文件根目录（笔记/上传落盘位置，与 GBrain 无关，前门是 IvyeaAgent）
    "brain_root": "",           # empty = use env / default /root/brain
    # 通知渠道（见 services/notify）。notify_webhook 留空则退回 alert_webhook，
    # 老部署不用重配。notify_events 存 JSON 数组，留空用 notify.DEFAULT_EVENTS。
    "notify_webhook": "",
    "notify_events": "",
    # AI 花费预算（美元/月）。0 = 不设预算。超了发一次通知，见 services/budget。
    "ai_budget_monthly_usd": 0,
    "ai_budget_alerted_month": "",
    # 飞书 / Lark：**一处填写，两处落地**。
    # 这一组既喂 IvyeaOps 自己的服务器告警（scripts/cpu_alert.py），
    # 也在保存时下推给 IvyeaAgent，供店铺巡检卡片 / 审批回调 / 飞书对话使用
    # （见 services/ivyea_agent_service.sync_feishu_settings）。
    # 键名保留 alert_ 前缀是为了不动存量安装的配置文件和环境变量。
    "alert_webhook": "",
    "alert_app_id": "",
    "alert_app_secret": "",
    "alert_chat_id": "",
    # feishu = open.feishu.cn（国内）；lark = open.larksuite.com（国际）
    "alert_feishu_domain": "feishu",
    # CPU alert thresholds
    "alert_threshold": 80,
    "alert_sustain": 5,
    "alert_cooldown": 30,
    # Embedded service URLs (frontend iframes)
    "terminal_url": "",
    # Account — stores new password hash set via UI (overrides IVYEA_OPS_PASSWORD_HASH)
    "password_hash": "",
    # First-run setup wizard completion flag.
    # False/absent = wizard has not been completed; True = skip wizard on next login.
    # 能力市场（门道社区的 Skill 来源）。**默认关闭**：这是个会往外发请求的功能，
    # 而这个产品的卖点是"数据不出本机"。默认开会让用户在不知情的情况下产生外联 ——
    # 哪怕请求完全匿名，这个信任成本也不该由我们替他付。
    "skill_market_enabled": False,
    # 可换源：用户能指向自建镜像。签名校验保证换源之后依然安全。
    "skill_market_url": "",
    # 门道社区的市场公钥（校验安装包签名）。
    # 校验和只能证明"没传坏"，签名才能证明"是那边发布的那份" —— 这正是
    # 用户把市场换成自建镜像之后，安全性依然成立的前提。
    "skill_market_pubkey": "R3li0pMksP_Ls5lmu5kH86L_PvhH6NMhParfS8lGCXE=",
    # 允许安装含可执行脚本的 B 类技能。**默认关，但它是个真开关，不是死路。**
    # 关着的时候也不是"只能看"：安装包随时可以下载下来自己审、自己放进技能库。
    # 打开之后每次安装仍要逐条确认脚本清单 —— 开关只降低摩擦，不替用户判断。
    "skill_market_allow_class_b": False,
    "models_migrated": False,   # settings_migrate 跑过没有
    "setup_done": False,
    # Auto bug-fix: when a feature/tool operation fails, offer to launch an AI
    # repair flow (hermes in an isolated worktree, review-first). Off by default
    # — when off the frontend interceptor and backend engine never fire.
    "autofix_enabled": False,
    # --- 领星 (LingXing) ERP -----------------------------------------------
    # All LingXing traffic funnels through the IvyeaOps gateway; agents never
    # see these credentials. Two backends: OpenAPI (data + ad-write) and the
    # optional MCP (AI-native tools for the analysis agent).
    # OpenAPI backbone (data reads + ad-write operations). Credentials from
    # 领星 ERP 开放接口. Token is fetched/refreshed by the gateway and cached
    # in data_dir/lingxing_token.json (never exposed to agents).
    "lingxing_openapi_host": "https://openapi.lingxing.com",
    "lingxing_openapi_appid": "",
    "lingxing_openapi_secret": "",
    # 额外的领星账号（多家公司 / 多个品牌，见 services/store_accounts）。JSON 数组，
    # 其中 secret 字段由 store_accounts 自己加密（这个键名不命中 secret 关键词）。
    # 默认空 = 老装机升级后只有主账号，行为一字不变。
    "lingxing_accounts": "",
    "lingxing_accounts_retired": "",   # 删过的账号编号（号段只增不复用）
    "lingxing_primary_name": "",       # 主账号在多账号界面里显示的名字，空 = 「主账号」
    "lingxing_openapi_min_interval_ms": 340,  # conservative pacing (~3/s) to avoid bans
    # MCP backbone (optional — AI-native tools for the analysis agent once an
    # X-Mcp-Key is generated in 领星后台).
    "lingxing_mcp_key": "",
    # 必须 https：http 会 302 到 https，而 httpx 默认不跟随重定向（见 lingxing_service._url）
    "lingxing_mcp_url": "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp",
    # Master enable for the whole integration (panels + automation). Off = the
    # gateway refuses every call. Default off.
    "lingxing_enabled": False,
    # WRITE switch ("操作领星"). Off = gateway is strictly read-only and never
    # advertises/permits write tools. Default off. Turning it on starts a
    # countdown after which it auto-reverts to read-only (defence against
    # leaving it on). 0 disables auto-expiry.
    "lingxing_operate_enabled": False,
    "lingxing_operate_expires_at": "",   # ISO ts; gateway treats write as off past this
    "lingxing_operate_ttl_minutes": 120,  # how long the write switch stays on per activation
    # Every write requires a human final confirmation in the UI (locked on by
    # decision — no threshold-based auto-execute tier).
    "lingxing_operate_require_human": True,
    # Circuit breaker: set (with a reason) when an execution fails; operate is
    # forced off and stays off until an operator re-enables (which clears this).
    "lingxing_circuit_reason": "",
    # Heterogeneous triple review: provider per persona (data-rigour / devil's-
    # advocate / business-balance). Missing provider falls back to the default
    # embedded text chain.
    # global = 跟随全局智能体（系统配置 → 智能体）；也可填某家智能体 id 或 custom:<id>
    "lingxing_review_providers": "global,global,global",
    # Model for the weekly advisory analysis (自动化建议). Same provider space as
    # review (ivyea-agent/claude/codex/custom:<id>);
    # empty/unavailable falls back to the default embedded text chain.
    "lingxing_analysis_provider": "global",
    # Custom review/analysis model slots: JSON list of
    # {"id","label","base_url","api_key","model"} (OpenAI-compatible). Reference
    # in lingxing_review_providers as "custom:<id>". CLI agents
    # (hermes/claude/codex) are also valid providers.
    "lingxing_custom_models": "[]",
    # Editable optimization methodology. Shown in the UI and injected into the
    # LLM review (and analysis) as the rubric the model must apply.
    "lingxing_rules_doc": (
        "# 亚马逊广告(SP)优化方法论\n"
        "## 数据充分性（底线：数据不足一律不动手）\n"
        "- 否词：搜索词 ≥15 点击且 0 单（或花费 ≥2×目标CPA 且 0 单）\n"
        "- 改 bid：≥15 点击才足以相信 ACOS\n"
        "- 放量(加bid)：≥3 单且 ACOS ≤ 0.8×目标\n"
        "- 收割：搜索词 ≥3 单\n"
        "- 窗口：bid/预算 14–30 天，否词/收割 30–90 天；剔除最近 1–2 天（归因延迟）\n"
        "## 目标\n"
        "- 盈亏平衡 ACOS = 毛利率；目标 ACOS = 系数×毛利率（默认 0.7）\n"
        "- 不同活动目标可不同（打榜可高于平衡换排名；利润收割低于平衡）\n"
        "## 各杠杆规则\n"
        "- 降bid(高ACOS)：新bid = RPC×目标ACOS，单步 ≤15%，不破下限\n"
        "- 加bid(放量)：ACOS≤0.8×目标且有单 → +≤15%，新bid ≤ RPC×目标\n"
        "- 高花费0单词：花费≥目标CPA → 重降或暂停；若是搜索词则否定\n"
        "- 预算：打满且ACOS≤目标 → +X%；超标且没打满 → 先修bid/否词，别加预算\n"
        "- 否词：达阈值 → negative exact；多周期一致才升 phrase\n"
        "- 收割：auto/broad ≥3单搜索词 → 加精准活动(bid≈RPC×目标) + 原活动否定它（毕业）\n"
        "## 顺序与护栏\n"
        "- 顺序：否词 → 收割 → 调bid → 预算；同一对象冷却 7 天内不重复动\n"
        "- 护栏：保护赢家(达标不准降/停)、放量bid不破平衡点、bid上下限、写白名单、单步幅度封顶\n"
    ),
    # Deterministic guardrails (hard caps, enforced in code regardless of AI
    # reviews). Empty scope lists = nothing is writable until you whitelist.
    "lingxing_scope_stores": "",          # comma-separated store ids/names allowed for writes
    "lingxing_scope_asins": "",           # comma-separated ASINs allowed for writes ("*" = any in-store)
    "lingxing_max_ops_per_run": 10,       # max write ops a single automation run may propose
    "lingxing_max_change_pct": 20,        # max +/- % change a single op may make (bid/budget)
    # Weekly advisory automation (P2 — analyse + recommend, never writes).
    # 数据源每周实测：每周用自己监控的词/ASIN/类目真调一遍 Sorftime，检查我们解析得出该有的字段。
    # 每次约 30 点，所以默认关；接口清单比对（不花点）不受它控制，配了 Sorftime 就每天跑。
    "source_canary_enabled": False,
    # AI 额度监控（服务器监控 → AI 额度）：后台随机 20–40 分钟读一次各家命令行的订阅额度；
    # 剩余额度跌到这几档时进收件箱（逗号分隔的百分数）。
    "quota_auto_refresh": True,
    "quota_alert_pct": "20,10,5",
    # AI 命令行多账号（服务器监控 → AI 额度）：当前账号剩得 ≤ 这个百分数时自动切到剩得最多的账号。
    # 默认关：不做设置的老用户和以前一样，只有手动切换。
    "cli_accounts_auto_switch": False,
    "cli_accounts_switch_at": 5,
    "cli_accounts_resume": True,           # 撞上限后自动接着做（ADR-0074）
    "lingxing_auto_enabled": False,       # master enable for the scheduled run (default off)
    "lingxing_auto_weekday": 0,           # 0=Mon … 6=Sun
    "lingxing_auto_hour": 9,              # local hour to fire
    "lingxing_auto_minute": 0,            # local minute to fire
    "lingxing_auto_report_days": 7,       # how many days of ad reports to aggregate
    "lingxing_auto_stores": "",           # sids scope (csv); empty = all accessible stores
    "lingxing_auto_max_campaigns": 40,    # cap campaigns sent to the model per run
    # --- 广告优化规则引擎 (deterministic optimizer) ------------------------
    # Target ACOS is derived from product margin (break-even ACOS = margin):
    #   target_acos = target_acos_factor * margin. Manual overrides win if set.
    "lingxing_target_acos_factor": 0.7,
    "lingxing_margin_override": 0,        # >0 = use this margin (fraction, e.g. 0.35) instead of profit data
    "lingxing_target_acos_override": 0,   # >0 = use this target ACOS directly
    "lingxing_opt_window_days": 30,       # aggregation window for the optimizer
    "lingxing_opt_exclude_recent_days": 2,  # drop the most recent N days (attribution lag)
    # conservative significance + step thresholds (user-set: 保守)
    "lingxing_neg_min_clicks": 15,        # negate a search term: >= clicks AND 0 orders
    "lingxing_bid_min_clicks": 15,        # min clicks before trusting ACOS for a bid-down
    "lingxing_scale_min_orders": 3,       # min orders before scaling a winner (bid up)
    "lingxing_harvest_min_orders": 3,     # min orders before harvesting a search term
    "lingxing_bid_step_pct": 15,          # max bid step per change (%)
    "lingxing_cooldown_days": 7,          # don't re-touch the same entity within N days
    "lingxing_bid_floor": 0.02,           # min bid
    "lingxing_bid_ceiling": 0,            # max bid (0 = no cap beyond break-even logic)
    # --- 驾驶舱直调「快车道」 ------------------------------------------------
    # 小幅止血动作（降预算 / 降 bid / 暂停）跳过三重 LLM 复核，直接进"等人确认"。
    # 三条硬约束写在 lingxing_operate.fast_lane_decision 里，不可绕过：
    #   ① 只放行**变小**的方向和 paused，放量一律走全复核；
    #   ② 幅度必须 ≤ fast_lane_max_pct；
    #   ③ **只在「逐项确认」档生效** —— 自主执行档下复核是最后一道闸，不能省。
    # 默认关：老用户升级后行为与升级前一模一样，要不要放开由他自己决定。
    "lingxing_fast_lane_enabled": False,
    "lingxing_fast_lane_max_pct": 15,     # 快车道允许的最大改动幅度(%)
    # --- 市场看板后台每日记录 -------------------------------------------------
    # 监控的 ASIN 和大盘基准每天自动拉一次数（每项一次数据源调用，Sorftime 点数 / 西柚积分 /
    # Helium 10 次数都算）。不用 AI。默认开：老用户升级后照旧每天记，关不关由他决定。
    # 关掉只停后台那一次；看板上「全部刷新」「立即记录」这类手动操作照常可用。
    "watch_auto_record": True,
    # --- 驾驶舱后台预热 ------------------------------------------------------
    # 广告看板冷启动实测 9 个店 × 1 天要 24.7 秒（限流 340ms/次），页面直连没法看。
    # 后台按周期把数据灌进缓存，页面永远读缓存。
    "cockpit_sync_enabled": False,        # 默认关，用户开了才后台拉数据
    "cockpit_sync_minutes": 30,           # 预热间隔（分钟）
    "cockpit_sync_days": 7,               # 预热多少天的广告报表
    # --- 经营分析（BI）数据仓 -------------------------------------------------
    # 每店每天调一次领星「产品表现」入本地库。默认关：这个接口的令牌桶是**整个领星
    # 账号所有应用共享**的（官方文档原话），后台拉数会挤占你其他系统的配额，得你点头。
    "bi_sync_enabled": False,
    "bi_backfill_days": 90,               # 回填多少天（领星单次跨度上限 92 天，这里按天调，不受限）
    "bi_currency": "CNY",                 # 金额折算币种：CNY / USD（领星按它的汇率折算）
    # --- 买家来信（邮箱接入，ADR-0044）---------------------------------------
    # 只填地址 + 授权码；服务器按后缀 / MX 推断（services/mail_providers）。端口 0 = 自动。
    # 默认关：mail_enabled 在用户点「连接」成功后才打开 —— 装上不动它就什么都不会发生。
    "mail_address": "",
    "mail_password": "",                  # 授权码（名字带 password，会自动加密落盘）
    "mail_imap_host": "",
    "mail_imap_port": 0,
    "mail_smtp_host": "",
    "mail_smtp_port": 0,
    "mail_enabled": False,
    "mail_poll_minutes": 5,
    "mail_auto_draft": False,             # 新邮件自动起草回复（仍要人点发送）；自动化页「回复起草」环节开关
    # 注意：促销临期 / 广告异常的**飞书提醒不在这里**，在 IvyeaAgent 的巡检规则里
    # （它有节流去重、卡片版式、审批按钮和定时器）。这边再放一套阈值只会变成
    # 两处配置打架、或者一个根本不生效的开关。阈值在「系统配置 → 飞书」那一屏。
    # --- External-integration paths ----------------------------------------
    # Optional: IvyeaOps works standalone without any of these, but the
    # monitor page and agent picker light up when you point at the right
    # binaries / databases.  Leave empty to fall back to PATH lookup or
    # disable the corresponding feature.
    "hermes_bin": "",            # `hermes` CLI absolute path
    "codex_bin": "",             # `codex` CLI absolute path
    "claude_bin": "",            # `claude` CLI absolute path
    "kiro_cli_bin": "",          # `kiro-cli` CLI absolute path
    "hermes_db": "",             # /root/.hermes/state.db (token-usage)
    "codex_db": "",              # /root/.codex/state_5.sqlite
    "feishu_codex_db": "",       # /root/feishu-codex-relay/.codex-home/state_5.sqlite
    "kiro_gateway_db": "",       # /root/kiro-gateway/usage.db
    "kiro_cli_db": "",           # /root/.local/share/kiro-cli/data.sqlite3
    "kiro_cli_sessions_dir": "", # /root/.kiro/sessions/cli
    "claude_projects_dir": "",   # /root/.claude/projects (jsonl token logs)
    "ivyea_sessions_dir": "",    # /root/.ivyea/sessions (ivyea-agent 会话账本)
    "dsh_sessions_dir": "",      # /root/.dsh/sessions (DeepSeek Harness 会话)
    "hermes_node_bin": "",       # /root/.hermes/node/bin (PATH augment for spawns)
    "bun_bin": "",               # /root/.bun/bin (bun-based CLIs)
    # ASIN/广告审计的「自动」= 全局智能体。以前另有一个 audit_default_runner 单独给审计指定，
    # 已下线（见 RETIRED 的注释）。
    # ── 全局智能体（2026-12-09，ADR-0063）─────────────────────────────────
    # 空 = IvyeaAgent。所有板块的 AI（文本/看图/带工具取数）都跟随它。
    "global_agent": "",
    # 通用命令行智能体（ADR-0081）：[{preset: "gemini", enabled: true}] 或自定义 {key, label, bin, args, write_args, check}
    "custom_agents": [],
    # 各家智能体用哪个模型：JSON {"claude": "sonnet", "codex": "gpt-5.5"}；空 = 用它自己的默认
    "agent_models": "",
    # 同时最多跑几个外部智能体命令行（每个都是一个子进程，吃内存）
    "agent_cli_concurrency": 3,
    "antigravity_bin": "",       # agy 可执行文件（自动探测找不到时手填）
    "dsh_bin": "",               # DeepSeek Harness 可执行文件（可选）
    "grok_bin": "",              # grok 可执行文件（自动探测找不到时手填）
}

_ENV_MAP: Dict[str, str] = {
    # 下线的键：只有 settings_migrate 第一次启动时读
    "apimart_key": "APIMART_KEY",
    "text_ai_providers": "IVYEA_OPS_TEXT_AI_PROVIDERS",
    "ivyea_agent_url": "IVYEA_AGENT_URL",
    "ivyea_agent_token": "IVYEA_AGENT_TOKEN",
    "ivyea_agent_auto_start": "IVYEA_AGENT_AUTO_START",
    "ivyea_agent_provider": "IVYEA_AGENT_PROVIDER",
    "ivyea_agent_model": "IVYEA_AGENT_MODEL",
    "ivyea_agent_api_key": "IVYEA_AGENT_API_KEY",
    "ivyea_agent_base_url": "IVYEA_AGENT_BASE_URL",
    "deepseek_api_key": "DEEPSEEK_API_KEY",
    "sorftime_key": "SORFTIME_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "brain_root": "IVYEA_OPS_BRAIN_ROOT",
    "alert_webhook": "IVYEA_OPS_ALERT_WEBHOOK",
    "alert_app_id": "IVYEA_OPS_ALERT_APP_ID",
    "alert_app_secret": "IVYEA_OPS_ALERT_APP_SECRET",
    "alert_chat_id": "IVYEA_OPS_ALERT_CHAT_ID",
    "alert_feishu_domain": "IVYEA_OPS_ALERT_FEISHU_DOMAIN",
    "alert_threshold": "IVYEA_OPS_ALERT_THRESHOLD",
    "alert_sustain": "IVYEA_OPS_ALERT_SUSTAIN",
    "alert_cooldown": "IVYEA_OPS_ALERT_COOLDOWN",
    # External integrations
    "hermes_bin": "IVYEA_OPS_HERMES_BIN",
    "codex_bin": "IVYEA_OPS_CODEX_BIN",
    "dsh_bin": "IVYEA_OPS_DSH_BIN",
    "claude_bin": "IVYEA_OPS_CLAUDE_BIN",
    "kiro_cli_bin": "IVYEA_OPS_KIRO_CLI_BIN",
    "hermes_db": "IVYEA_OPS_HERMES_DB",
    "codex_db": "IVYEA_OPS_CODEX_DB",
    "feishu_codex_db": "IVYEA_OPS_FEISHU_CODEX_DB",
    "kiro_gateway_db": "IVYEA_OPS_KIRO_GATEWAY_DB",
    "kiro_cli_db": "IVYEA_OPS_KIRO_CLI_DB",
    "kiro_cli_sessions_dir": "IVYEA_OPS_KIRO_CLI_SESSIONS_DIR",
    "claude_projects_dir": "IVYEA_OPS_CLAUDE_PROJECTS_DIR",
    "ivyea_sessions_dir": "IVYEA_OPS_IVYEA_SESSIONS_DIR",
    "dsh_sessions_dir": "IVYEA_OPS_DSH_SESSIONS_DIR",
    "hermes_node_bin": "IVYEA_OPS_HERMES_NODE_BIN",
    "bun_bin": "IVYEA_OPS_BUN_BIN",
}


def _read_file(*, strict: bool = False) -> Dict[str, Any]:
    try:
        raw = json.loads(_path().read_text("utf-8"), object_pairs_hook=_unique_fields)
        if not isinstance(raw, dict):
            raise ValueError("配置文件不是对象")
    except FileNotFoundError:
        return {}
    except Exception:
        if strict:
            raise
        return {}
    # 凭据在盘上是密文（见 core/secrets 的说明）。解密收口在这里，是因为
    # load() 和 get() 都走它 —— 放到上层去解，漏一条路径就是一处明文泄漏。
    # 没有 enc:v1: 前缀的值原样返回，老装机的明文配置照常能用。
    from app.core import secrets as _secrets
    stored = _secrets.decrypt_mapping(raw)
    if strict and any(_secrets.is_encrypted(v) and not stored[k] for k, v in raw.items()):
        raise ValueError("配置解密失败")
    return stored


def _with_defaults(stored):
    result = {**_DEFAULTS, **stored}
    # Never turn a missing expiry on a legacy write grant into an explicit
    # indefinite grant during a read, migration or unrelated settings save.
    if result.get("lingxing_operate_enabled") is True and "lingxing_operate_expires_at" not in stored:
        result.pop("lingxing_operate_expires_at", None)
    return result


def load() -> Dict[str, Any]:
    """Return stored settings merged with defaults for missing keys."""
    return {k: v for k, v in _with_defaults(_read_file()).items() if k in _DEFAULTS}


def image_source(values: Dict[str, Any]) -> str:
    return values.get("image_source") or ("api" if values.get("image_api_key") and values.get("image_base_url") else "agent")


def visible() -> Dict[str, Any]:
    """给界面的那份：不含内部标记。"""
    # lingxing_accounts 里是加密后的 AppSecret，界面走 /api/lingxing/accounts 拿脱敏的那份
    values = {k: v for k, v in load().items() if k not in ("models_migrated", "lingxing_accounts")}
    values["image_source"] = image_source(values)
    return values


def legacy() -> Dict[str, Any]:
    """下线的键现在的值（文件里的，没有就看环境变量）。只给 settings_migrate 用。"""
    return {k: get(k, v) or v for k, v in RETIRED.items()}


def get(key: str, default: Any = None) -> Any:
    """Read one setting; empty/missing falls back to env var then default."""
    # A corrupt file must not reactivate a retired password or provider grant
    # via an old environment fallback. An absent first-run file is still valid.
    stored = _read_file(strict=key == "password_hash" or key.startswith("lingxing_"))
    val = stored.get(key) if key in stored else None
    if val is not None and val != "":
        return val
    env_key = _ENV_MAP.get(key)
    if env_key:
        from app.core import secret_env
        env_val = secret_env.get(env_key, "")
        if env_val:
            if isinstance(_DEFAULTS.get(key), int):
                try:
                    return int(env_val)
                except (ValueError, TypeError):
                    pass
            return env_val
    return _DEFAULTS.get(key, default)


def _persist(values: Dict[str, Any]) -> None:
    p = _path()
    # 只加密磁盘副本，调用者保留在内存中用于同步的明文。
    from app.core import secrets as _secrets
    _publish_json(p, _secrets.encrypt_mapping(values))


def save_migration(stored: Dict[str, Any], updates: Dict[str, Any]) -> None:
    """仅供首次迁移使用。流水由调用者的审计事务统一提交，保留旧配置。"""
    _persist(_with_defaults({**stored, **updates}))


def admin_credentials():
    """同一份严格读取的快照，避免密码与变更标记来自不同版本。"""
    from app.core.config import settings
    stored = _read_file(strict=True)
    password = stored.get("password_hash", "")
    epoch = stored.get("_admin_epoch", "")
    if not isinstance(password, str) or not isinstance(epoch, str):
        raise ValueError("无效的管理员凭据")
    return password or settings.admin_password_hash, epoch


BRAIN_FIELDS = {"ivyea_agent_provider", "ivyea_agent_api_key", "ivyea_agent_model", "ivyea_agent_base_url"}


def auditable_keys():
    return (_DEFAULTS.keys() | RETIRED.keys()) - {"models_migrated"}


def save(updates: Dict[str, Any], *, expected_password_hash=None, expected_epoch=None,
         expected_operate_expiry=None) -> Dict[str, Any]:
    """Merge updates and atomically persist; returns full settings."""
    # 内部迁移标志不能被普通设置 PATCH 重置或伪造。
    allowed = auditable_keys()
    updates = {k: v for k, v in updates.items() if k in allowed}
    with settings_lock():
        stored = _read_file(strict=True)
        if expected_operate_expiry is not None and stored.get("lingxing_operate_expires_at") != expected_operate_expiry:
            raise ValueError("写授权到期时间已变更")
        if expected_epoch is not None and stored.get("_admin_epoch", "") != expected_epoch:
            raise ValueError("密码已变更，请重新登录")
        if "password_hash" in updates and updates["password_hash"] != stored.get("password_hash", ""):
            stored["_admin_epoch"] = os.urandom(16).hex()
        if expected_password_hash is not None:
            from app.core.config import settings
            if (stored.get("password_hash") or settings.admin_password_hash) != expected_password_hash:
                raise ValueError("密码已变更，请重新登录")
        applied = {k: v for k, v in updates.items() if k in _DEFAULTS}
        if BRAIN_FIELDS.intersection(applied):
            # Explicit selection or clearing supersedes a deferred first-run import.
            stored.pop("_legacy_brain_pending", None)
        merged = _with_defaults({**stored, **applied})
        current = {k: v for k, v in merged.items() if k in _DEFAULTS}
        # Keep unknown/retired keys and the private receipt out of the public return value.
        # Publish the receipt in the same replacement as the settings. A later
        # save or startup can now account for a crash before the audit commit.
        from app.core import audit
        item = audit.prepare_settings_save(stored, applied.keys(), allowed, ignored=updates.keys() - applied.keys())
        _persist({**stored, **current})
        audit.record_settings_save(item)
    return current
