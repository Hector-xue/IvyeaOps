"""任务台能力表：每个业务接口 → 名字、风险级别、给人看的标题、给模型看的说明。

**这里是唯一的人工标注处**。参数结构、路径、鉴权都从接口定义自动取（见 registry.py），
这张表只补机器推不出来的三样：叫什么、有多危险、什么时候该用它。

新增一个业务接口却没在这里登记 → ``tests/test_capabilities.py`` 直接失败。
这是刻意的：任务台的能力不许再靠"有人记得"来跟上板块。

风险级别
--------
R0  只读                     R1  不改业务数据，但花额度/花时间（采集、AI 合成、作图）
R2  改工作台内部数据，可撤销   R3  对外动作：影响真实店铺、外部的人，或往机器上装代码
R4  不开放给对话（理由写在说明里，界面上给跳转）
X   不是"工作台功能"：取文件字节、进度流、知识库自己的会话 —— 任务台另有等价物

行格式：``METHOD 路径 | 名字 | 级别 | 标题 | 说明 [| 标志]``
标志：``L`` 长任务；``legacy=<工具名>`` 已由那个专门的工具覆盖，不再重复列出。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 板块 → (显示名, 可见条件, 页面地址)。可见条件只决定"列不列出来"，
#: 真正的鉴权由接口自己做（进程内调用走的就是那条路，见 invoke.py）。
#: ``admin`` 管理员；``open`` 所有登录用户；其余 = 模块授权 key。
BOARDS: dict[str, tuple[str, str, str]] = {
    "amazon": ("ASIN 审计", "tools", "/tools"),
    "ad_audit": ("广告审计", "tools", "/tools"),
    "monitor": ("服务器监控", "servmon", "/servmon"),
    "skill": ("技能管理", "skill-hub", "/capabilities"),
    "skill_market": ("能力市场", "skill-hub", "/capabilities"),
    "skill_tools": ("技能运行", "tools", "/capabilities"),
    "notify": ("通知与预算", "admin", "/settings"),
    "brain": ("知识库", "brain", "/brain"),
    "shopping": ("AI 购物推荐监测", "admin", "/shopping"),
    "listing": ("Listing 工作台", "listing", "/listing"),
    "image_translate": ("图片翻译", "image-translate", "/image-translate"),
    "deep_analysis": ("分析工具", "tools", "/tools"),
    "selection": ("选品分析", "tools", "/tools"),
    "schedules": ("定时任务", "agents", "/automation"),
    "hub_settings": ("系统配置", "admin", "/settings"),
    "warehouse_operations": ("本机账号操作", "admin", "/store?source=web&tab=tickets"),
    "data_sources": ("数据源", "admin", "/settings"),
    "digital": ("数字员工", "admin", "/bots?tab=employees"),
    "desk": ("电脑节点", "admin", "/hub-settings#desk"),
    "lingxing": ("领星", "admin", "/store"),
    "cockpit": ("经营驾驶舱", "admin", "/store"),
    "store_insights": ("我的店铺", "admin", "/store"),
    "asin": ("ASIN 详情", "open", "/asin"),
    "inbox": ("收件箱", "open", "/inbox"),
    "connections": ("连接中心", "open", "/settings"),
    "mail": ("买家来信", "mail", "/inbox"),
    "automation": ("自动化", "agents", "/automation"),
    "bi": ("经营分析", "admin", "/bi"),
    "market": ("市场调研", "open", "/market"),
    "playbook": ("打法推荐", "open", "/playbook"),
    "home": ("市场看板", "open", "/dashboard"),
    "assistant": ("作图与助手", "open", "/console"),
    "help": ("帮助文档", "open", "/console"),
}

_TABLE = """
GET /api/shopping/board | shopping.board | R0 | AI 购物推荐看板 | 查 Amazon Alexa 模拟购物推荐样本、卡片位置、正文提及、场景变化及竞品。按 ASIN、站点或任务筛选，不代表曝光份额
POST /api/shopping/analyze | shopping.analyze | R1 | AI 推荐诊断与 Listing 优化报告 | 使用已有任务的成功样本生成认知诊断、竞品分析、可追溯的改稿建议。仅调用全局智能体，不追加购物采集 | L
GET /api/shopping/settings | shopping.settings | R4 | 购物接口状态 | 额度与账号设置仅在配置页查看
POST /api/shopping/settings | shopping.configure | R4 | 配置购物接口 | 接口密钥及预算须管理员手动填写
POST /api/shopping/check | shopping.check | R4 | 购物接口连接 | 由管理员手动核实额度
GET /api/shopping/tasks | shopping.tasks | R4 | 监测任务管理 | 商品资料与采集计划由管理员在页面管理
POST /api/shopping/tasks | shopping.save | R4 | 保存监测任务 | 可能启用计费定时计划，须人工操作
POST /api/shopping/run | shopping.run | R4 | 发起购物监测 | 涉及积分消耗，须管理员核实预算
POST /api/shopping/stop | shopping.stop | R4 | 停止监测 | 由管理员在页面终止正在采集的任务
POST /api/shopping/questions | shopping.questions | R4 | 草拟购物问题 | 管理员在任务编辑器核对商品依据和问题
POST /api/shopping/changes | shopping.changes | R4 | 记录 Listing 变更 | 优化上线时间和前后版本须运营人员核实
GET /api/shopping/samples/{sample_id} | shopping.sample | R4 | 购物原始响应 | 完整上游数据仅供管理员在页面查证
POST /api/amazon/asin/inspect | asin.inspect | R1 | 抓取 ASIN 页面 | 抓一个 ASIN 的亚马逊页面信息（标题、五点、价格、评分等） | L
GET /api/amazon/listing/demo | asin.demo | X | 示例数据 | 前端演示用的假数据
GET /api/amazon/audit/runners | asin_audit.runners | R0 | 审计执行器 | 看 ASIN 审计可用的执行器
GET /api/amazon/audit/sources | asin_audit.sources | R0 | 审计数据源 | 看 ASIN 审计可选的数据源（哪家已接入、没接入的原因）
POST /api/amazon/audit/start | asin_audit.start | R1 | 启动 ASIN 审计 | 启动 ASIN 深度审计，返回 job_id | legacy=asin_audit_start
GET /api/amazon/audit/list | asin_audit.list | R0 | ASIN 审计列表 | 列出最近的 ASIN 审计 | legacy=asin_audit_list
POST /api/amazon/audit/clear-failed | asin_audit.clear_failed | R2 | 清理失败审计 | 清掉失败的 ASIN 审计记录
DELETE /api/amazon/audit/{job_id} | asin_audit.delete | R2 | 删除 ASIN 审计 | 删除一条 ASIN 审计记录
GET /api/amazon/audit/{job_id} | asin_audit.get | R0 | ASIN 审计结果 | 查一条 ASIN 审计的状态与结果 | legacy=asin_audit_status
GET /api/amazon/audit/{job_id}/download | asin_audit.download | R0 | 下载 ASIN 审计 | 导出审计报告文件
POST /api/amazon/audit/{job_id}/cancel | asin_audit.cancel | R2 | 停止 ASIN 审计 | 停掉一条正在跑的 ASIN 审计（叫执行器真停，不只是断开）
GET /api/ad-audit/runners | ad_audit.runners | R0 | 广告审计执行器 | 看广告审计可用的执行器
POST /api/ad-audit/upload | ad_audit.upload | R2 | 上传广告报表 | 上传一份搜索词报表，返回 job_id；带 job_id 则追加到同一个任务
DELETE /api/ad-audit/{job_id}/source/{source_id} | ad_audit.remove_source | R2 | 移除报表 | 从未开始的广告审计里移除一份报表
PATCH /api/ad-audit/{job_id}/source/{source_id} | ad_audit.edit_source | R2 | 编辑报表信息 | 改报表的活动名或日预算
POST /api/ad-audit/start | ad_audit.start | R1 | 启动广告审计 | 对已上传报表启动广告审计 | legacy=ad_audit_start
GET /api/ad-audit/list | ad_audit.list | R0 | 广告审计列表 | 列出最近的广告审计 | legacy=ad_audit_list
POST /api/ad-audit/clear-failed | ad_audit.clear_failed | R2 | 清理失败广告审计 | 清掉失败的广告审计记录
DELETE /api/ad-audit/{job_id} | ad_audit.delete | R2 | 删除广告审计 | 删除一条广告审计
GET /api/ad-audit/{job_id} | ad_audit.get | R0 | 广告审计结果 | 查一条广告审计的状态与结论 | legacy=ad_audit_status
GET /api/ad-audit/{job_id}/evidence | ad_audit.evidence | R0 | 广告审计证据 | 看一条结论背后的原始数据行
GET /api/ad-audit/{job_id}/download | ad_audit.download | R0 | 下载广告审计 | 导出广告审计文件
POST /api/ad-audit/{job_id}/cancel | ad_audit.cancel | R2 | 停止广告审计 | 停掉一条正在跑的广告审计
GET /api/monitor/snapshot | monitor.snapshot | R0 | 服务器快照 | CPU、内存、磁盘、网络 | legacy=monitor_snapshot
GET /api/monitor/services | monitor.services | R0 | 服务状态 | systemd 服务状态 | legacy=monitor_services
GET /api/monitor/logs | monitor.logs | R0 | 访问日志 | nginx 访问日志最近若干行
GET /api/monitor/processes | monitor.processes | R0 | 进程列表 | 服务器进程及影响说明
POST /api/monitor/processes/stop | monitor.stop | R4 | 停止进程/服务 | 会直接停掉线上服务，只能在服务器监控页由人操作
POST /api/monitor/processes/start | monitor.start | R4 | 启动服务 | 启停服务只能在服务器监控页由人操作
GET /api/monitor/token-usage | monitor.token_usage | R0 | Token 用量 | 各来源 Token 用量与费用 | legacy=monitor_token_usage
GET /api/monitor/quota | monitor.quota | R0 | AI 额度 | 各家 AI 命令行（Claude Code / Codex / Antigravity / Grok）的订阅额度：每个窗口剩多少、多久后重置；读不到时给原因和下一步（读缓存，不起进程）
POST /api/monitor/quota/refresh | monitor.quota_refresh | R1 | 刷新 AI 额度 | 马上起各家命令行重读一遍额度（不花额度；10 秒冷却，最慢约 1 分钟）
POST /api/monitor/quota/settings | monitor.quota_settings | R2 | 改额度监控设置 | 开关后台自动刷新、改低额度提醒阈值（百分数列表）
GET /api/monitor/accounts | monitor.accounts | R0 | AI 命令行账号 | 各家 AI 命令行存了哪些订阅账号、当前用的是哪个、每个账号的额度（读缓存，不起进程）
POST /api/monitor/accounts/refresh | monitor.accounts_refresh | R1 | 刷新各账号额度 | 起官方命令行把每个账号的额度重读一遍（不花额度）
POST /api/monitor/accounts/settings | monitor.accounts_settings | R2 | 改自动切换设置 | 开关「额度快用完时自动切到剩得最多的账号」、改触发阈值、开关「撞上限后自动接着做」
DELETE /api/monitor/accounts/login/{login_id} | monitor.accounts_login_cancel | R2 | 取消登录 | 放弃一次还没贴验证码的账号登录（杀掉登录进程、删临时目录）
POST /api/monitor/accounts/{provider}/login | monitor.accounts_login | R4 | 登录新账号 | 要人在浏览器里授权并贴回验证码（或输入一次性码）；这些是登录凭据，不经对话（不发给模型），只能在服务器监控页由人操作
POST /api/monitor/accounts/{provider}/terminal-hook | monitor.accounts_terminal_hook | R3 | 终端会话撞上限自动续 | 在服务器上那一家命令行的用户设置里装 / 卸 ops 的撞上限钩子：终端里开的会话撞上限后自动换号或等重置再接着做（会改那一家的设置文件）
POST /api/monitor/accounts/{provider}/{account_id}/switch | monitor.accounts_switch | R3 | 切换账号 | 把这台服务器上这一家命令行（Claude Code / Codex）当前用的订阅账号换成另一个已存的账号（所有会话下一条消息起生效，对话和记忆不受影响；可再切回来）
POST /api/monitor/accounts/{provider}/{account_id}/name | monitor.accounts_rename | R2 | 给账号改备注名 | 只改显示用的名字
DELETE /api/monitor/accounts/{provider}/{account_id} | monitor.accounts_remove | R3 | 移除账号 | 删掉一个存着的账号和它的登录副本（当前在用的不能移除；要用时重新登录即可）
GET /api/skill/stats | skill.stats | R0 | 技能库概况 | 技能总数、分类、最近改动
GET /api/skill/list | skill.list | R0 | 技能列表 | 列出/搜索技能库
GET /api/skill/item/{name:path} | skill.get | R0 | 技能详情 | 读一个技能的全文与附属文件清单
GET /api/skill/file/{name:path} | skill.read_file | R0 | 读技能文件 | 读技能目录下的一个文件
POST /api/skill/item | skill.create | R2 | 新建技能 | 新建一个技能
PUT /api/skill/item/{name:path} | skill.update | R2 | 修改技能 | 覆盖技能的 frontmatter 和正文
POST /api/skill/item/{name:path}/rename | skill.rename | R2 | 重命名技能 | 重命名或移动分类
DELETE /api/skill/item/{name:path} | skill.delete | R2 | 删除技能 | 移进回收站，7 天内可恢复
PUT /api/skill/file/{name:path} | skill.write_file | R2 | 写技能文件 | 新建或覆盖技能目录下的文件
DELETE /api/skill/file/{name:path} | skill.delete_file | R2 | 删技能文件 | 删技能目录下的文件
POST /api/skill/snapshots | skill.snapshot | R2 | 技能快照 | 给技能存一份快照
GET /api/skill/snapshots | skill.snapshots | R0 | 技能快照列表 | 列出一个技能的快照
GET /api/skill/snapshots/{snapshot_id}/diff | skill.snapshot_diff | R0 | 快照对比 | 看快照与当前的差异
POST /api/skill/snapshots/{snapshot_id}/restore | skill.snapshot_restore | R2 | 恢复快照 | 把技能回滚到某个快照
DELETE /api/skill/snapshots/{snapshot_id} | skill.snapshot_delete | R2 | 删除快照 | 删除一个快照
POST /api/skill/import/github | skill.import_github | R3 | 从 GitHub 导入技能 | 从公开仓库导入技能（会往本机放外部内容）
GET /api/skill/trash | skill.trash | R0 | 技能回收站 | 列出回收站
POST /api/skill/trash/{trash_id}/restore | skill.trash_restore | R2 | 恢复技能 | 从回收站恢复
DELETE /api/skill/trash/{trash_id} | skill.trash_purge | R4 | 彻底删除技能 | 不可恢复，只能在技能管理页由人操作
GET /api/skill/audit | skill.audit | R0 | 技能操作记录 | 技能库的改动流水
GET /api/skill/settings | skill.settings | R0 | 技能库设置 | 看技能库设置
PUT /api/skill/settings | skill.settings_update | R2 | 修改技能库设置 | 改快照保留数、回收站天数等
POST /api/skill/generate-from-idea | skill.generate | R1 | 一句话生成技能 | 用 AI 从一句话生成技能草稿（不落盘） | L
POST /api/skill/architect/plan | skill.architect_plan | R1 | 技能规划 | 严谨模式第一步：理解需求并出规划 | L
POST /api/skill/architect/generate | skill.architect_generate | R1 | 按规划生成技能 | 严谨模式第二步：按确认的规划生成 | L
POST /api/skill/architect/oneshot | skill.architect_oneshot | R1 | 快速生成技能 | 一次跑完规划和生成 | L
GET /api/skill/architect/prompts | skill.architect_prompts | R0 | 技能生成提示词 | 看各阶段提示词
GET /api/skill/agent-sync | skill.agent_sync_status | R0 | 技能挂载状态 | 技能库有没有挂给 Agent
POST /api/skill/agent-sync | skill.agent_sync | R2 | 重新挂载技能库 | 把技能库重新挂给 Agent
GET /api/skill-market/status | skill_market.status | R0 | 能力市场状态 | 市场开关和连接状态
GET /api/skill-market/skills/{slug:path}/detail | skill_market.detail | R0 | 市场技能详情 | 看市场上一个技能的详情
GET /api/skill-market/skills | skill_market.search | R0 | 搜索能力市场 | 搜索/浏览市场技能
GET /api/skill-market/skills/{slug:path}/{version}/download | skill_market.download | R0 | 下载技能包 | 取技能安装包的下载地址
POST /api/skill-market/preview | skill_market.preview | R1 | 安装前检查 | 拉包、校验、静态分析，返回能力清单和 confirm_token | L
POST /api/skill-market/install | skill_market.install | R3 | 安装市场技能 | 安装一个市场技能，必须先 preview | L
POST /api/skill-market/uninstall | skill_market.uninstall | R2 | 卸载市场技能 | 移进回收站
GET /api/notify/config | notify.config | R0 | 通知配置 | 哪些事件会通知、渠道是否已配
POST /api/notify/test | notify.test | R3 | 发测试通知 | 往通知渠道真发一条消息
GET /api/notify/budget | notify.budget | R0 | AI 预算 | 本月估算花费与预算
GET /api/notify/budget/summary | notify.budget_summary | R0 | AI 预算简报 | 缓存的预算概况
GET /api/brain/overview | brain.overview | R0 | 知识库概况 | 知识库页数、分类、最近更新
GET /api/brain/stats | brain.stats | R0 | 知识库统计 | 知识库统计数据
GET /api/brain/doctor | brain.doctor | R0 | 知识库体检 | 检查知识库是否正常
POST /api/brain/search | brain.search | R0 | 搜索知识库 | 在知识库里检索
GET /api/brain/page/{slug:path} | brain.page | R0 | 读知识页 | 读一篇知识库页面
POST /api/brain/page | brain.page_post | X | 读知识页 | 与 brain.page 等价的 POST 入口
GET /api/brain/files | brain.files | R0 | 知识库文件 | 列出知识库文件
GET /api/brain/file | brain.read_file | R0 | 读知识库文件 | 读一个知识库文件
PUT /api/brain/file | brain.write_file | R2 | 写知识库文件 | 新建或覆盖知识库文件
DELETE /api/brain/file | brain.delete_file | R2 | 删知识库文件 | 删除一个知识库文件
POST /api/brain/import | brain.reindex | R1 | 重建索引 | 重建知识库检索索引 | L
GET /api/brain/git/status | brain.git_status | R0 | 知识库版本状态 | 知识库 git 状态
POST /api/brain/upload | brain.upload | R2 | 上传资料 | 上传文件进知识库 | L
GET /api/brain/uploads | brain.uploads | R0 | 上传记录 | 最近上传的资料
POST /api/brain/ingest/text | brain.ingest_text | R2 | 文本入库 | 把一段文字收进知识库 | L
POST /api/brain/ingest/url | brain.ingest_url | R2 | 网页入库 | 抓一个网址、整理成 Markdown 收进知识库 | L
POST /api/brain/chat/migrate-to-agent | brain.chat_migrate | X | 迁移旧会话 | 一次性迁移工具
GET /api/brain/chat/status | brain.chat_status | X | 知识库会话状态 | 知识库页自己的会话
GET /api/brain/chat/sessions | brain.chat_sessions | X | 知识库会话列表 | 知识库页自己的会话
POST /api/brain/chat/sessions | brain.chat_create | X | 新建知识库会话 | 知识库页自己的会话
GET /api/brain/chat/sessions/{session_id} | brain.chat_get | X | 知识库会话 | 知识库页自己的会话
PATCH /api/brain/chat/sessions/{session_id} | brain.chat_update | X | 改知识库会话 | 知识库页自己的会话
POST /api/brain/chat/sessions/{session_id}/messages | brain.chat_send | X | 知识库提问 | 知识库页自己的会话，任务台直接用 knowledge_search
POST /api/brain/chat/sessions/{session_id}/messages/stream | brain.chat_stream | X | 知识库提问流 | 知识库页自己的会话
DELETE /api/brain/chat/messages/{message_id} | brain.chat_delete | X | 删知识库消息 | 知识库页自己的会话
GET /api/listing/jobs/{job_id} | listing.job | R0 | Listing 任务 | 查 Listing 后台任务的进度和结果
GET /api/listing/projects/{project_id}/publish | listing.publish_options | R0 | 刊登配置 | 读取项目可用通道、已核对成图、文案和回执
GET /api/listing/projects/{project_id}/publish/fields | listing.publish_fields | R1 | 商品类型 | 按店铺检索商品类型和字段定义
POST /api/listing/projects/{project_id}/publish/preview | listing.publish_preview | R2 | 生成刊登预览 | 按选定渠道预校验并冻结待审工单
POST /api/listing/projects/{project_id}/publish/{order_id}/submit | listing.publish_confirm | R4 | 确认刊登 | 原管理员输入 SKU 确认后提交，桌面提交前还需双重确认
POST /api/listing/projects/{project_id}/publish/{order_id}/check | listing.publish_check | R1 | 刊登回查 | 回查平台收录、可售状态、问题和目标字段
POST /api/listing/projects/{project_id}/publish/{order_id}/restore-preview | listing.publish_restore_preview | R2 | 刊登恢复预览 | 用官方接口核实过的原字段生成恢复预览，仍需人工确认
POST /api/listing/projects/{project_id}/publish/{order_id}/reconcile | listing.publish_reconcile | R4 | 刊登对账 | 人工登记未决回执的核对结果
GET /api/listing-media/{token} | listing.media | X | 取刊登成图 | 只读限时图片令牌
GET /api/desk-node/tasks/{task_id}/images/{index} | desk.node_image | X | 下载任务成图 | 仅正在执行的指定电脑可以读取
GET /api/listing/projects/{project_id}/jobs | listing.project_jobs | R0 | 项目任务 | 项目最近任务与当前任务
GET /api/listing/jobs/{job_id}/events | listing.job_events | X | 任务进度流 | 进度流，用 listing.job 轮询即可
GET /api/listing/projects | listing.projects | R0 | Listing 项目列表 | 列出 Listing 项目 | legacy=listing_projects
POST /api/listing/projects | listing.create_project | R2 | 新建 Listing 项目 | 按 ASIN 建项目 | legacy=listing_create_project
GET /api/listing/projects/{project_id} | listing.project | R0 | Listing 项目详情 | 读一个项目 | legacy=listing_get_project
DELETE /api/listing/projects/{project_id} | listing.delete_project | R2 | 删除 Listing 项目 | 删除一个项目
POST /api/listing/projects/{project_id}/product-info | listing.set_product_info | R2 | 填写产品信息 | 填产品名、描述、卖点、人群
POST /api/listing/projects/{project_id}/upload-image | listing.upload_image | R2 | 上传产品图 | 给项目上传产品参考图
GET /api/listing/projects/{project_id}/reference-images | listing.reference_images | R0 | 参考图列表 | 项目的所有参考图
DELETE /api/listing/projects/{project_id}/uploaded-image/{filename} | listing.delete_image | R2 | 删参考图 | 删一张上传的参考图
POST /api/listing/projects/{project_id}/uploaded-image/{filename}/role | listing.set_image_role | R2 | 设产品图角色 | 把上传的产品图标成主图/角度/细节/包装/使用中/尺寸，出图时按分镜挑着参考
GET /api/listing/images/{project_id}/{filename} | listing.image_file | X | 取图片文件 | 取文件字节，图片地址本身可直接展示
POST /api/listing/projects/{project_id}/scrape | listing.scrape | R1 | 采集 Listing | 采集亚马逊页面数据和主图 | legacy=listing_scrape
POST /api/listing/projects/{project_id}/ai-analyze | listing.analyze | R1 | AI 分析产品 | 启动项目的 AI 分析，返回 job，用 listing.job 查
POST /api/listing/projects/{project_id}/copy | listing.generate_copy | R1 | 生成 Listing 文案 | 给项目一键生成标题五点描述，返回 job
GET /api/listing/copy-jobs | listing.copy_jobs | R0 | 文案任务列表 | 列出批量文案任务 | legacy=listing_copy_jobs
POST /api/listing/copy-jobs | listing.create_copy_job | R2 | 新建文案任务 | 新建批量文案任务 | legacy=listing_create_copy_job
POST /api/listing/copy-jobs/{job_id}/images | listing.copy_job_images | R2 | 文案任务传图 | 给文案任务上传图片
POST /api/listing/copy-jobs/{job_id}/start | listing.start_copy_job | R1 | 启动文案任务 | 启动批量文案任务 | legacy=listing_start_copy_job
GET /api/listing/copy-jobs/{job_id} | listing.copy_job | R0 | 文案任务结果 | 查文案任务 | legacy=listing_get_copy_job
DELETE /api/listing/copy-jobs/{job_id} | listing.delete_copy_job | R2 | 删文案任务 | 删除文案任务
POST /api/listing/projects/{project_id}/plan-image-set | listing.plan_images | R1 | 策划套图 | 策划主图/A+ 整套分镜，返回 job
POST /api/listing/projects/{project_id}/creative-set | listing.save_creative_set | R2 | 保存套图编辑 | 保存分镜改动（body 为整份 creative_set）
POST /api/listing/projects/{project_id}/review-render | listing.review_image | R1 | 复核单图 | AI 复核一张成图 | L
POST /api/listing/projects/{project_id}/review-image-set | listing.review_image_set | R1 | 复核套图 | 整套复核，返回 job
POST /api/listing/projects/{project_id}/render-image | listing.render_image | R1 | 渲染单图 | 渲染一张分镜，返回 job
POST /api/listing/projects/{project_id}/render-set | listing.render_set | R1 | 渲染整套图 | 渲染整套图，返回 job
GET /api/listing/projects/{project_id}/psd | listing.psd | R0 | 导出 PSD | 把一张成图导出成 PSD，返回下载地址
GET /api/image-translate/langs | image_translate.langs | R0 | 可翻译语言 | 图片翻译支持的语言/站点
GET /api/image-translate/workspace | image_translate.workspace | R0 | 翻译图库 | 列出图片翻译工作区
POST /api/image-translate/workspace/upload | image_translate.upload | R2 | 上传待翻译图 | 上传一张图到翻译工作区
DELETE /api/image-translate/workspace/{image_id} | image_translate.delete | R2 | 删翻译图 | 删一张图
GET /api/image-translate/folders | image_translate.folders | R0 | 翻译文件夹 | 列出文件夹
POST /api/image-translate/folders | image_translate.create_folder | R2 | 新建文件夹 | 新建文件夹
PATCH /api/image-translate/folders/{folder_id} | image_translate.rename_folder | R2 | 重命名文件夹 | 重命名文件夹
DELETE /api/image-translate/folders/{folder_id} | image_translate.delete_folder | R2 | 删文件夹 | 删文件夹，图片回到未分类
POST /api/image-translate/workspace/{image_id}/move | image_translate.move | R2 | 移动图片 | 把图移到某个文件夹
GET /api/image-translate/images/{filename} | image_translate.image_file | X | 取图片文件 | 取文件字节，图片地址本身可直接展示
POST /api/image-translate/translate | image_translate.translate | R1 | 翻译图片 | 把工作区里的图翻译成若干语言 | L
GET /api/deep-analysis/history | analysis.history | R0 | 分析历史 | 分析工具历史报告 | legacy=deep_analysis_history
DELETE /api/deep-analysis/history/{entry_id} | analysis.delete | R2 | 删分析记录 | 删一条分析历史
POST /api/deep-analysis/keyword | analysis.keyword | R1 | 关键词竞争 | 关键词竞争格局数据 | legacy=deep_keyword_competition
POST /api/deep-analysis/competitor | analysis.competitor | R1 | 竞品反查 | 竞品流量词反查 | legacy=deep_competitor_lookup
POST /api/deep-analysis/traffic | analysis.traffic | R1 | 流量诊断 | 流量下跌根因 | legacy=deep_traffic_diagnosis
POST /api/deep-analysis/reviews | analysis.reviews | R1 | 评论分析 | 差评聚类、成因与修复建议 | L
POST /api/deep-analysis/listing-rewrite | analysis.listing_rewrite | R1 | 批量改写 Listing | 多个 ASIN 的标题/五点/QA 批量改写 | L
GET /api/selection/config | selection.config | R0 | 选品配置 | 选品能用的数据源、默认画像、海选预设、剩余额度
POST /api/selection/discover | selection.discover | R1 | 选品海选 | 按品类词(mode=name)、大类词(top)、条件(filter)或 ASIN 找细分市场，给每个候选打机会分；每页扣 1 点
POST /api/selection/jobs | selection.start | R1 | 发起选品评估 | 对一个细分市场(node_id)按选品 SOP 做深度评估（市场、竞争、关键词、买家痛点、利润、专利、评分结论），后台跑约 30~90 点，返回任务 id | L
GET /api/selection/jobs | selection.list | R0 | 选品记录 | 列出选品评估任务和结论
GET /api/selection/jobs/{job_id} | selection.get | R0 | 选品报告 | 查一条选品评估的进度、评分、红线和完整报告
POST /api/selection/jobs/{job_id}/cancel | selection.cancel | R2 | 取消选品评估 | 停掉一条正在跑的选品评估
DELETE /api/selection/jobs/{job_id} | selection.delete | R2 | 删选品记录 | 删除一条选品评估
GET /api/selection/jobs/{job_id}/download | selection.download | R0 | 下载选品报告 | 导出选品报告（md/json/xlsx）
GET /api/skill-tools/list | skill_tools.list | R0 | 可运行技能 | 列出可直接运行的技能 | legacy=skill_tools_list
GET /api/skill-tools/pinned | skill_tools.pinned | R0 | 置顶技能 | 钉在侧栏的技能
POST /api/skill-tools/pin | skill_tools.pin | R2 | 置顶/取消置顶 | 把技能钉到侧栏
POST /api/skill-tools/run | skill_tools.run | R1 | 运行技能 | 带参数运行一个技能 | L
GET /api/skill-tools/runs | skill_tools.runs | R0 | 技能运行记录 | 一个技能的运行历史
GET /api/skill-tools/runs/{run_id} | skill_tools.run_detail | R0 | 技能运行详情 | 一次运行的结果
DELETE /api/skill-tools/runs/{run_id} | skill_tools.delete_run | R2 | 删运行记录 | 删一次运行记录
POST /api/skill-tools/enrich | skill_tools.enrich | R1 | 补全技能参数 | 给文档型技能生成输入参数定义（草稿） | L
POST /api/skill-tools/repair | skill_tools.repair | R1 | 修复技能 | 给运行失败的技能出修复稿（草稿） | L
GET /api/schedules | schedules.list | R0 | 定时任务列表 | 列出定时任务
POST /api/schedules | schedules.create | R2 | 新建定时任务 | 新建定时任务：name、cron、prompt。用户说"以后每天…"时用它
PATCH /api/schedules/{task_id} | schedules.update | R2 | 修改定时任务 | 改时间、内容、启停
DELETE /api/schedules/{task_id} | schedules.delete | R2 | 删除定时任务 | 删除定时任务
GET /api/schedules/{task_id}/runs | schedules.runs | R0 | 定时任务记录 | 一个任务的运行记录
POST /api/schedules/{task_id}/run | schedules.run | R1 | 立即跑一次 | 手动触发一次定时任务（只读） | L
POST /api/schedules/preview-cron | schedules.preview_cron | R0 | 校验时间表达式 | 校验 cron 并给出接下来几次触发时刻
GET /api/settings | settings.get | R4 | 读系统配置 | 返回里带全部密钥，不给对话读；看连接状态用 connections.list
PATCH /api/settings | settings.update | R4 | 改系统配置 | 会改密钥和执行档位，只能在系统配置页由人操作
GET /api/settings/feishu | settings.feishu | R0 | 飞书状态 | 飞书接入状态（不含密钥）
POST /api/settings/feishu | settings.feishu_action | R4 | 改飞书配置 | 会改审批白名单，只能由人操作
GET /api/settings/search | settings.search | R0 | 网页搜索状态 | Agent 联网搜索用的是哪一家
POST /api/settings/search | settings.search_update | R4 | 改网页搜索密钥 | 写入密钥，只能由人操作
GET /api/settings/amazon | settings.amazon | R0 | 亚马逊 API 状态 | 亚马逊官方 API 接入状态（不含密钥）
POST /api/settings/amazon | settings.amazon_update | R4 | 改亚马逊凭据 | 写入密钥，只能由人操作
POST /api/settings/amazon/action | settings.amazon_action | R1 | 校验亚马逊 API | verify 真打一次接口 / profiles 列广告档案
POST /api/settings/model-catalog | settings.model_catalog | R4 | 列模型 | 需要密钥参数，只能由人操作
POST /api/settings/test | settings.test | R4 | 测试配置项 | 需要密钥参数，只能由人操作
POST /api/settings/self-check | settings.self_check | R1 | 一键自检 | 对每个已配置项做真实在线测试 | L
POST /api/settings/autodetect | settings.autodetect | R0 | 探测本机集成 | 扫描本机已装的集成
GET /api/settings/ai-log | settings.ai_log | R0 | AI 调用记录 | 最近的 AI 调用由谁应答
GET /api/settings/health | settings.health | R0 | 集成健康 | 各服务的连通情况
GET /api/data-sources | data_sources.list | R0 | 数据源列表 | 自定义数据源（已脱敏）
GET /api/digital | digital.overview | R0 | 数字员工 | 四个运营分身、最近检查和可用的选品报告
POST /api/digital/team | digital.install | R4 | 启用数字员工 | 安装四位员工并开始每日检查，只能本人操作
POST /api/digital/check | digital.check | R2 | 立即检查 | 使用本地记录重新检查并清理超过保留期的缓存
POST /api/digital/launch | digital.launch | R4 | 新品上市 | 由本人选择复用报告或确认预计费用，创建新品工作单
POST /api/digital/launch/{mid} | digital.decide | R4 | 新品关键确认 | 原创建人选择规格、标记备货、核对回执和提议启用
GET /api/desk | desk.overview | R0 | 电脑节点 | 连着的电脑（在线 / 锁屏 / 驱动）、最近的桌面任务、等你确认的步骤
POST /api/desk/nodes | desk.add_node | R4 | 添加电脑 | 签发一台电脑的节点令牌（能让那台电脑领桌面任务），只能由人操作
DELETE /api/desk/nodes/{node_id} | desk.revoke_node | R2 | 移除电脑 | 吊销一台电脑的节点令牌，它之后领不到任务
POST /api/desk/tasks | desk.create_task | R3 | 派桌面任务 | 让电脑上的桌面操作员去读窗口 / 按目标操作真实软件；智能体提议要人批准，执行中的提交 / 发布 / 付款步骤还会再停下等确认
GET /api/desk/tasks/{task_id} | desk.task | R0 | 桌面任务回放 | 一件桌面任务的每一步：做了什么、结果、耗时
POST /api/desk/tasks/{task_id}/resume | desk.resume | R3 | 恢复桌面任务 | 恢复因锁屏或窗口最小化挂起且尚未操作的任务
POST /api/desk/tasks/{task_id}/cancel | desk.cancel | R2 | 取消桌面任务 | 让桌面操作员停下（下一步之前停）
POST /api/desk/confirms/{cid} | desk.decide | R4 | 确认桌面关键步骤 | 同意 / 拒绝桌面操作员的提交、发布、付款这类关键步骤，只能由人操作
POST /api/desk-node/hello | desk.node_hello | X | 节点上线 | 用户电脑上的节点程序自己调的，不是工作台功能
POST /api/desk-node/poll | desk.node_poll | X | 节点领活 | 节点程序自己调的
POST /api/desk-node/tasks/{task_id}/report | desk.node_report | X | 节点上报 | 节点程序自己调的
POST /api/desk-node/tasks/{task_id}/confirms/{cid}/wait | desk.node_wait | X | 节点等确认 | 节点程序自己调的
POST /api/desk-node/tasks/{task_id}/finish | desk.node_finish | X | 节点交差 | 节点程序自己调的
GET /api/data-sources/operations/strategy/{job} | data_sources.strategy_ads | R0 | 读取广告分组 | 读取已完成关键词策略的广告批量表，包括否定词和定投
GET /api/data-sources/operations/profile | data_sources.product_profile | R0 | 本机商品档案 | 以店铺、站点、ASIN 和 MSKU 对照本机利润、投放、搜索词及自然排名
POST /api/data-sources/operations/terms | data_sources.local_terms | R1 | 本机卖家精灵词表 | 关键词挖掘或反查 ASIN 流量词，缺数时从登录网页补齐，refresh 强制刷新，不转 MCP
GET /api/data-sources/operations/orders | data_sources.web_orders | R0 | 本机领星网页工单 | 查看最近的工单与人工回执
POST /api/data-sources/operations/orders | data_sources.web_preview | R2 | 预览领星网页操作 | 从刊登项目、SP 活动草稿、关键词策略分组生成待确认工单，只做预览
POST /api/data-sources/operations/task/{tid} | data_sources.web_change | R2 | 准备领星广告调整 | 从逐词广告建议工单准备网页调整，交管理员核对
POST /api/data-sources/operations/orders/{oid}/receipt | data_sources.web_receipt | R4 | 人工回执 | 由原操作人核对实际提交结果
POST /api/data-sources/operations/orders/{oid}/window | data_sources.web_window | R4 | 领星操作窗口 | 仅管理员本人逐单授权，填写原表单并提交
GET /api/data-sources/lingxing-products | data_sources.local_products | R0 | 本机店铺商品 | 查询授权版本、店铺、站点、ASIN、MSKU 和库存
GET /api/data-sources/lingxing-reports/{kind} | data_sources.local_report | R0 | 本机店铺报表 | 本机仓内投放、广告商品、分组搜索词和库存利润报表
GET /api/data-sources/ad-advice | data_sources.local_advice | R0 | 本机逐词优化 | 读本机广告候选和已有复核，关键词 keywords_7d、分组搜索词 queries_7d 或商品投放 targets_7d
GET /api/data-sources/ad-tasks | data_sources.local_ad_tasks | R0 | 本机广告工单 | 查看建议、证据和处理状态
POST /api/data-sources/ad-tasks | data_sources.local_ad_prepare | R2 | 生成本机建议工单 | 选已核对的关键词或投放，不改广告
POST /api/data-sources/members/{source}/cap | data_sources.member_cap | R4 | 会员授权保护 | 仅由管理员修改授权
GET /api/data-sources/backfill | data_sources.backfill_status | R0 | 领星回补进度 | 分来源核对当前管理员的任务、失败日期、已完成批次和原件摘要
GET /api/data-sources/backfill/report | data_sources.backfill_report | R0 | 领星回补明细 | 只读 OpenAPI 指定店铺日明细，每页 50 行，归因未验证不得用于建议
POST /api/data-sources/backfill | data_sources.backfill | R4 | 领星历史回补 | 仅管理员本人可发起、暂停、恢复及取消回补
GET /api/data-sources/reports | data_sources.reports | R4 | 本机报表记录 | 仅在管理员报表管理页核对任务编号和原件
POST /api/data-sources/reports/upload | data_sources.report_upload | R4 | 预览报表 | 管理员本人选择原件，检查授权和币种
POST /api/data-sources/reports/{id} | data_sources.report_command | R4 | 入仓或恢复 | 管理员本人核对范围、确认写入或恢复任务
GET /api/data-sources/reports/{id}/file | data_sources.report_file | R4 | 取回原件 | 原始文件仅允许管理员在报表管理页下载
GET /api/data-sources/refresh | data_sources.web_refresh_status | R0 | 刷新进度 | 查看本机网页报表刷新进度及每日计划
POST /api/data-sources/refresh | data_sources.web_refresh | R4 | 维护网页刷新 | 管理员操作本机刷新、停止、定时计划和配对电脑只读批次
GET /api/data-sources/lingxing-boards/{kind} | data_sources.local_board | R0 | 本机店铺看板 | 读本机领星库存、利润、广告或促销
POST /api/data-sources/lingxing-reports/{kind}/import | data_sources.local_import | R4 | 导入报表 | 管理员选择上传文件
POST /api/data-sources/ad-advice | data_sources.local_review | R4 | 复核原词 | 人工选择发送到分析模型的词与商品资料
POST /api/data-sources/ad-tasks/{tid} | data_sources.local_task_update | R4 | 处理建议 | 手工回执或交给受控执行渠道
POST /api/data-sources/lingxing-products | data_sources.local_sync | R4 | 领星商品同步 | 仅由管理员授权查询
POST /api/data-sources/members/{source}/login | data_sources.member_login | R4 | 网站登录 | 管理员核对本人账号
POST /api/data-sources/helium10 | data_sources.member_h10 | R4 | 连接 Helium 10 | 管理员授权
POST /api/digital/schedule | digital.schedule | R4 | 维护数字员工排程 | 由管理员设置
GET /api/data-sources/store-preference | data_sources.current_store_preference | X | 个人店铺来源 | 页面读取本人保存的经营来源
POST /api/data-sources/store-preference | data_sources.store_preference | X | 个人店铺来源 | 本人选择经营读取来源
GET /api/data-sources/health | data_sources.health | X | 数据健康 | 仅管理员查看本机数据和备份范围
GET /api/data-sources/gateway | data_sources.gateway | R0 | 取数能力表 | 已配置的接口与各指标的缓存时间、口径
POST /api/data-sources/gateway | data_sources.ttl | R2 | 调整缓存时间 | 修改按需查询结果的有效天数
GET /api/data-sources/members | data_sources.members | R0 | 会员通道状态 | 网页查询开关、暂停原因和本月次数
GET /api/data-sources/warehouse-files/{kind} | data_sources.warehouse_download | X | 下载数据仓组件 | 仅供管理员手动下载已部署的 Windows 助手或 PDF 说明
POST /api/data-sources/members/{source} | data_sources.member_grant | R4 | 会员通道授权 | 管理员确认网站授权和风险，绑定本机及上限
POST /api/data-sources/shop-bridge | data_sources.shop_bridge | R4 | 领星自建接口 | 管理员登记或移除只读店铺接口和独立令牌
POST /api/data/{capability} | data_sources.member_query | R4 | 按需查询单条数据 | 管理员主动查询，缺数据时只联系选定的授权网页或领星自建接口
GET /api/data/{capability} | data_sources.lookup | R1 | 按需查询数据 | 一次只查一个 ASIN 或关键词，先读缓存，再查选定来源
GET /api/data-sources/warehouse | data_sources.warehouse | R0 | 数据仓 | 本月复用了几次已取过的数据、省了多少点，开关状态和各类数据存多久
POST /api/data-sources/warehouse | data_sources.warehouse_switch | R2 | 数据仓开关 | 开 / 关「有效期内同样的查询复用已取的数据、不再扣点」，可随时再打开
DELETE /api/data-sources/warehouse | data_sources.warehouse_clear | R2 | 清空数据仓 | 删掉已存的数据，之后的查询重新去数据源取（会重新扣点）
GET /api/data-sources/configured | data_sources.configured | R0 | 已配置的数据源 | 某个板块现在真能取数的数据源（只有名字，不含密钥），交叉验证用
POST /api/data-sources | data_sources.save | R4 | 保存数据源 | 带密钥、会决定往哪里发请求，只能由人操作
DELETE /api/data-sources/{slug} | data_sources.delete | R2 | 删除数据源 | 删一个自定义数据源
POST /api/data-sources/probe | data_sources.probe | R4 | 探测数据源 | 会连任意地址/起任意命令，只能由人操作
POST /api/data-sources/autoconfig | data_sources.autoconfig | R4 | 自动配置数据源 | 会连任意地址/起任意命令，只能由人操作
POST /api/data-sources/remap | data_sources.remap | R4 | 重配数据源映射 | 会连任意地址/起任意命令，只能由人操作
POST /api/data-sources/test | data_sources.test | R4 | 试跑数据源 | 会连任意地址/起任意命令，只能由人操作
POST /api/data-sources/oauth/start | data_sources.oauth_start | R4 | 数据源登录授权 | 要人在浏览器新窗口里登录对方账号（如 Helium 10），只能在配置页由人操作
GET /api/data-sources/oauth/callback | data_sources.oauth_callback | X | 授权回调 | 对方授权页跳回来的地址，不是工作台功能
GET /api/data-sources/oauth/status | data_sources.oauth_status | R0 | 数据源登录状态 | 看一个需要登录的数据源是否已授权、何时过期
POST /api/data-sources/oauth/logout | data_sources.oauth_logout | R2 | 退出数据源登录 | 删掉一个数据源已保存的授权令牌（重新登录即恢复）
GET /api/lingxing/status | lingxing.status | R0 | 领星状态 | 领星集成状态 | legacy=lingxing_status
POST /api/lingxing/probe | lingxing.probe | R1 | 领星连通测试 | 真打一次领星两条链路 | L
GET /api/lingxing/audit | lingxing.audit | R0 | 领星调用流水 | 领星读写审计流水
GET /api/lingxing/accounts | lingxing.accounts | R0 | 领星账号 | 列出接入的领星账号（主账号 + 另外加的公司/品牌）和各自的连接状态，不含密钥
POST /api/lingxing/accounts | lingxing.account_save | R4 | 添加领星账号 | 要填 AppSecret，只能在「领星工具 → 配置 → 更多领星账号」由人操作
POST /api/lingxing/accounts/{acc_id}/test | lingxing.account_test | R1 | 测试领星账号 | 对一个领星账号真换一次令牌并读店铺列表
DELETE /api/lingxing/accounts/{acc_id} | lingxing.account_delete | R2 | 删除领星账号 | 删掉一个额外的领星账号，它的店铺从各板块消失（已同步的历史数据保留，重新添加即恢复）
POST /api/lingxing/accounts/primary-name | lingxing.account_primary_name | R2 | 主账号显示名 | 改主领星账号在多账号界面里显示的名字
GET /api/lingxing/optimizer/run | lingxing.optimizer_run_legacy | X | 旧版优化入口 | 已被后台任务版取代
POST /api/lingxing/optimizer/run | lingxing.optimizer_run | R1 | 跑规则引擎 | 启动一次规则引擎 | legacy=lingxing_optimizer
GET /api/lingxing/optimizer/runs | lingxing.optimizer_runs | R0 | 优化运行列表 | 规则引擎运行历史
GET /api/lingxing/optimizer/runs/{run_id} | lingxing.optimizer_result | R0 | 优化运行结果 | 一次规则引擎运行的候选操作
GET /api/lingxing/optimizer/runs/{run_id}/findings | lingxing.optimizer_findings | R0 | 优化结论 | 带证据的结论清单
GET /api/lingxing/optimizer/runs/{run_id}/deliverable | lingxing.optimizer_export | R0 | 导出优化报告 | 导出结论/证据/说明，返回下载地址
GET /api/lingxing/dashboard | lingxing.dashboard | R0 | 领星广告大盘 | 广告大盘聚合 | legacy=lingxing_dashboard
GET /api/lingxing/datasets | lingxing.datasets | R0 | 领星数据集 | 可读数据集清单 | legacy=lingxing_datasets
POST /api/lingxing/read/{dataset} | lingxing.read | R0 | 读领星数据 | 读一个数据集 | legacy=lingxing_read
GET /api/lingxing/auto/config | lingxing.auto_config | R0 | 领星自动化配置 | 看自动分析配置
PATCH /api/lingxing/auto/config | lingxing.auto_config_update | R3 | 改领星自动化 | 改自动分析/执行配置，会影响真实店铺
GET /api/lingxing/auto/runs | lingxing.auto_runs | R0 | 自动分析记录 | 自动分析运行历史
GET /api/lingxing/auto/runs/{run_id} | lingxing.auto_run | R0 | 自动分析结果 | 一次自动分析的结果
POST /api/lingxing/auto/run | lingxing.auto_trigger | R1 | 立即自动分析 | 后台跑一次分析+建议，不写店铺
GET /api/lingxing/help | lingxing.help | R0 | 领星使用说明 | 领星板块使用手册
GET /api/lingxing/review/providers | lingxing.review_providers | R0 | 复核模型 | 可用的复核模型
GET /api/lingxing/ads/start | lingxing.launch_options | R0 | 起步广告选项 | 店铺、执行通道及最近的起步活动工单
POST /api/lingxing/ads/start/preview | lingxing.launch_preview | R2 | 拆分起步广告 | 测算出价与预算，只生成预览
POST /api/lingxing/ads/start/{order_id}/submit | lingxing.launch_submit | R4 | 确认创建活动 | 由预览人确认后创建暂停的广告活动
POST /api/lingxing/ads/start/{order_id}/reconcile | lingxing.launch_reconcile | R4 | 核对广告回执 | 由原确认人核对并记录平台结果
GET /api/lingxing/ads/rules/{sid} | lingxing.rules | R0 | 广告规则档位 | 逐店查自动档、战绩和额度
POST /api/lingxing/ads/rules/{sid} | lingxing.rule_config | R4 | 广告对账授权 | 启用对账、授权达标规则或手动锁定
POST /api/lingxing/ads/rules/{sid}/sync | lingxing.rule_sync | R1 | 广告对账 | 只读核对日报和促销，生成建议
GET /api/lingxing/ads/rules/{sid}/weekly | lingxing.rule_weekly | R0 | 广告周报 | 每条规则的执行次数、有效率和升降档
GET /api/lingxing/operate/op-types | lingxing.op_types | R0 | 可用操作类型 | 能发起哪些广告操作、各要什么参数
POST /api/lingxing/operate/manual | lingxing.create_ticket | R2 | 建广告工单 | 建一张操作工单 | legacy=lingxing_operate
POST /api/lingxing/operate/batch-tickets | lingxing.create_tickets | R2 | 批量建工单 | 把一批候选操作转成待确认工单
POST /api/lingxing/operate/tickets/batch | lingxing.batch_decide | R3 | 批量处理工单 | 批量确认或驳回工单；确认会真改广告
POST /api/lingxing/operate/enable | lingxing.enable_write | R4 | 打开领星写开关 | 总开关只能由人在领星配置页打开
POST /api/lingxing/operate/disable | lingxing.disable_write | R2 | 关闭领星写开关 | 恢复只读 | legacy=lingxing_operate_disable
GET /api/lingxing/operate/tickets | lingxing.tickets | R0 | 工单列表 | 操作工单列表 | legacy=lingxing_operate_tickets
GET /api/lingxing/operate/tickets/{tid} | lingxing.ticket | R0 | 工单详情 | 一张工单的详情、护栏结果、回滚快照
POST /api/lingxing/operate/from-run/{run_id} | lingxing.tickets_from_run | R2 | 建议转工单 | 把一次分析的建议转成待确认工单
GET /api/lingxing/operate/tickets/{tid}/report | lingxing.ticket_report | R0 | 工单报告 | 操作报告，返回查看地址
POST /api/lingxing/operate/tickets/{tid}/confirm | lingxing.confirm_ticket | R3 | 确认执行工单 | 真的改广告；dry_run=true 只演练
POST /api/lingxing/operate/tickets/{tid}/reject | lingxing.reject_ticket | R2 | 驳回工单 | 驳回一张工单
POST /api/lingxing/operate/tickets/{tid}/reconcile | lingxing.ad_reconcile | R4 | 核对调整回执 | 核对无法自动查明的调整后由管理员登记结果
POST /api/lingxing/operate/tickets/{tid}/rollback | lingxing.rollback_ticket | R3 | 回滚工单 | 用快照把广告改回去
GET /api/cockpit/promotions | cockpit.promotions | R0 | 促销倒计时 | 已报活动、优惠券倒计时 | L
GET /api/cockpit/ads | cockpit.ads | R0 | 广告看板 | 总览/分店/分活动/趋势/异常 | L
GET /api/cockpit/ads/hourly | cockpit.ads_hourly | R0 | 广告小时曲线 | 活动当天的小时曲线 | L
POST /api/cockpit/ads/adjust | cockpit.adjust | R2 | 看板发起调整 | 从看板发起一次广告调整（建待确认工单）
GET /api/cockpit/ads/adjust/{tid} | cockpit.adjust_get | R0 | 调整详情 | 看一次调整的详情
POST /api/cockpit/ads/adjust/{tid}/confirm | cockpit.adjust_confirm | R3 | 确认调整 | 真的改广告；dry_run=true 只演练
POST /api/cockpit/ads/adjust/{tid}/reject | cockpit.adjust_reject | R2 | 驳回调整 | 驳回一次调整
GET /api/cockpit/status | cockpit.status | R0 | 驾驶舱状态 | 数据来源和上次刷新时间
POST /api/cockpit/sync | cockpit.sync | R1 | 刷新驾驶舱 | 手动预热一次数据 | L
GET /api/store/inventory | store.inventory | R0 | 库存与补货 | 断货/快断货/冗余与补货建议 | legacy=store_inventory
GET /api/store/profit | store.profit | R0 | ASIN 利润 | 按 ASIN 的毛利 | legacy=store_profit
GET /api/asin/{asin} | asin.detail | R0 | ASIN 全景 | 一个 ASIN 在各板块的全部数据（监控、审计、报告、Listing 项目）
GET /api/inbox | inbox.list | R0 | 收件箱 | 待处理事项：审批、任务失败、工单、告警
POST /api/inbox/read | inbox.mark_read | R2 | 标记已读 | 把若干条标记已读
POST /api/inbox/read-all | inbox.mark_all_read | R2 | 全部已读 | 全部标记已读
GET /api/connections | connections.list | R0 | 连接状态 | 各外部服务通不通、失败原因、下一步
GET /api/connections/sources | connections.sources | R0 | 数据源清单 | 全部数据源（内置 + 自己接的 Helium 10 / 西柚等）：填没填、上次检查好不好、智能体怎么用得到
GET /api/connections/source-health | connections.source_health | R0 | 数据源接口健康 | Sorftime 接口有没有变：契约比对、实测、使用中发现的解析为空
POST /api/connections/source-health/check | connections.source_health_check | R1 | 检查数据源接口 | 立刻比一次接口清单（不花点）；canary=true 再真调一遍（约 30 点） | L
POST /api/connections/source-health/recheck | connections.source_health_recheck | R1 | 重新检查一条接口问题 | 只查这一条：接口清单类不花点，其余只真调这一个接口 | L
POST /api/connections/source-health/fix | connections.source_health_fix | R2 | 让智能体修接口 | 带上接口真实返回和调用点，交给自动修复在隔离副本里改；人看过 diff 再合并 | L
POST /api/connections/{cid}/check | connections.check | R1 | 检查连接 | 真测一个连接；cid: ai/lingxing/amazon/market/mail/feishu | L
POST /api/mail/detect | mail.detect | R0 | 识别邮箱服务器 | 按地址推收发服务器
POST /api/mail/sync | mail.sync | R1 | 收取买家来信 | 立即收一次邮件 | L
GET /api/mail/stats | mail.stats | R0 | 来信统计 | 来信数量、分类、待回
GET /api/mail/messages | mail.list | R0 | 买家来信列表 | 列出来信，可按状态/分类筛选
GET /api/mail/messages/{mid} | mail.get | R0 | 来信正文 | 读一封来信
PATCH /api/mail/messages/{mid} | mail.update | R2 | 改来信草稿/状态 | 保存回复草稿或改状态
POST /api/mail/messages/{mid}/draft | mail.draft | R1 | 起草回复 | AI 起草一封回复（不发送） | L
POST /api/mail/messages/{mid}/send | mail.send | R3 | 发送回复 | 真的把回复发给买家
GET /api/automation/overview | automation.overview | R0 | 自动化总览 | 各业务线环节的状态
POST /api/automation/reminders | automation.reminders | X | 忽略或恢复本次提醒 | 用户在总览里选择，只影响自己的显示
GET /api/automation/steps/{step_id} | automation.step | R0 | 自动化环节 | 一个环节的详情和运行记录
GET /api/automation/digest | automation.digest | R0 | 自动化首页 | 要处理的、接下来什么时候跑、跑得稳不稳、还没开的
GET /api/automation/steps/{step_id}/insight | automation.insight | R0 | 环节走势 | 一个环节跨多次运行的走势、问题台账、运行健康
POST /api/automation/steps/{step_id}/enable | automation.enable | R3 | 启停自动化环节 | 打开后会无人值守运行
POST /api/automation/steps/{step_id}/mode | automation.mode | R3 | 改环节档位 | 改成自动执行会影响真实店铺
POST /api/automation/steps/{step_id}/run | automation.run | R1 | 立即跑环节 | 手动跑一次 | L
POST /api/automation/steps/{step_id}/stop | automation.stop | R2 | 停止环节 | 停掉正在跑的环节
POST /api/automation/steps/{step_id}/config | automation.config | R2 | 调整环节 | 改环节的时间和参数
POST /api/automation/steps/{step_id}/mute | automation.mute | R2 | 不再提醒 | 让环节的某一条结论以后不再出现
GET /api/automation/steps/{step_id}/live | automation.live | R0 | 环节现状 | 常驻监控、同步类环节现在的状态
GET /api/automation/runs/{run_id} | automation.run_detail | R0 | 环节结论 | 看一次运行的完整结论：要处理的条目、依据、数字
POST /api/automation/runs/{run_id}/act | automation.act | X | 执行结论里的动作 | 报告里的按钮由人点；对话里直接调对应的板块能力
GET /api/bi/status | bi.status | R0 | 经营分析状态 | 数据仓覆盖范围和同步状态
POST /api/bi/exchange-rates | bi.exchange_rates | R2 | 更新历史汇率 | 读取欧洲央行参考汇率并更新本机缓存
POST /api/bi/sync | bi.sync | R2 | 同步经营数据 | 立刻跑一轮同步；enable 决定是否开自动同步
GET /api/bi/overview | bi.overview | R0 | 经营总览 | 区间总览 | legacy=bi_query
GET /api/bi/table | bi.table | R0 | 经营明细 | 明细表 | legacy=bi_query
GET /api/bi/export | bi.export | R0 | 导出经营明细 | 导出全量明细，返回下载地址
GET /api/market/history | market.history | R0 | 调研历史 | 市场调研历史 | legacy=market_history
POST /api/market/history | market.save | X | 写调研历史 | 由报告生成流程自己写，不单独调用
DELETE /api/market/history/{entry_id} | market.delete | R2 | 删调研记录 | 删一条市场调研
DELETE /api/market/history | market.clear | R4 | 清空调研历史 | 不可恢复，只能在页面由人操作
POST /api/market/research | market.research | R1 | 市场调研 | 完整市场调研 | legacy=market_generate_report
POST /api/market/pulse | market.pulse | R1 | 关键词脉搏 | 一个关键词的详情和趋势 | L
GET /api/playbook/history | playbook.history | R0 | 打法历史 | 打法推荐历史 | legacy=playbook_history
POST /api/playbook/history | playbook.save | X | 写打法历史 | 由报告生成流程自己写，不单独调用
DELETE /api/playbook/history/{entry_id} | playbook.delete | R2 | 删打法记录 | 删一条打法推荐
DELETE /api/playbook/history | playbook.clear | R4 | 清空打法历史 | 不可恢复，只能在页面由人操作
POST /api/playbook/generate | playbook.generate | R1 | 打法推荐 | 完整打法推荐 | legacy=playbook_generate_report
GET /api/home/watch | home.watch | R0 | 监控 ASIN | 已关注的 ASIN | legacy=home_list_watch
POST /api/home/watch | home.add_watch | R2 | 关注 ASIN | 加一个监控 ASIN | legacy=home_add_watch
DELETE /api/home/watch/{wid} | home.remove_watch | R2 | 取消关注 ASIN | 取消监控一个 ASIN
POST /api/home/pulse | home.pulse | R1 | 刷新 ASIN | 抓最新快照 | legacy=home_pulse
GET /api/home/watch-snapshots | home.snapshots | R0 | ASIN 快照 | 每个监控 ASIN 的最新快照
GET /api/home/alerts | home.alerts | R0 | 异动提醒 | 监控 ASIN 的价格、排名、评分异动
POST /api/home/category | home.category | R1 | 类目分析 | 分析一个类目/关键词的大盘 | L
GET /api/home/category-result | home.category_result | R0 | 类目分析结果 | 上次的类目分析（缓存）
GET /api/home/market-watch | home.market_watch | R0 | 关注的大盘 | 已关注的类目/关键词大盘
POST /api/home/market-watch | home.add_market_watch | R2 | 关注大盘 | 加一个大盘关注 | L
DELETE /api/home/market-watch/{mid:path} | home.remove_market_watch | R2 | 取消关注大盘 | 取消大盘关注
GET /api/home/market-series | home.market_series | R0 | 大盘趋势 | 大盘的历史曲线
POST /api/home/market-record | home.market_record | R1 | 记录大盘 | 立刻给所有关注的大盘记一笔 | L
GET /api/home/auto-record | home.auto_record | R0 | 每日自动记录开关 | 后台每天给监控的 ASIN 和大盘记一笔，开着没有
PUT /api/home/auto-record | home.set_auto_record | R2 | 开关每日自动记录 | 停掉或恢复后台每天的自动拉数（手动刷新不受影响）
POST /api/home/market-daily-backfill | home.market_daily_backfill | R1 | 补大盘日数据 | 补最近 31 天以内的日销量 | L
POST /api/home/market-backfill | home.market_backfill | R1 | 补大盘历史 | 补大盘历史数据 | L
GET /api/home/keywords | home.keywords | R0 | 监控关键词 | 已关注的关键词
POST /api/home/keyword | home.add_keyword | R2 | 关注关键词 | 加一个监控关键词
DELETE /api/home/keyword/{kid:path} | home.remove_keyword | R2 | 取消关注关键词 | 取消监控一个关键词
POST /api/home/keyword-pulse | home.keyword_pulse | R1 | 刷新关键词 | 抓关键词详情和趋势 | L
POST /api/home/keyword-extends | home.keyword_extends_refresh | R1 | 拓展词 | 抓拓展词并打分 | L
GET /api/home/keyword-extends | home.keyword_extends | R0 | 拓展词（缓存） | 上次的拓展词
POST /api/home/keyword-extends-sales | home.keyword_extends_sales | R1 | 拓展词出单验证 | 给高分拓展词补出单证据 | L
POST /api/assistant/image | assistant.image | R1 | 作图 | 提交作图 | legacy=image_generate
POST /api/assistant/image/ref | assistant.image_ref | X | 存附图 | 前端上传附图用
GET /api/assistant/image/ref/{ref_id} | assistant.image_ref_get | X | 取附图 | 取文件字节
GET /api/assistant/session-file/{name} | assistant.session_file | X | 取会话附件 | 取文件字节
GET /api/assistant/session-image/{name} | assistant.session_image | X | 取会话图片 | 取文件字节
GET /api/assistant/image/history | assistant.image_history | X | 作图历史 | 前端查看本人作图记录
GET /api/assistant/image/status | assistant.image_status | R0 | 作图状态 | 查作图任务 | legacy=image_status
GET /api/assistant/status | assistant.status | R0 | 助手状态 | 兜底模型和作图是否可用
GET /api/help/docs | help.docs | R0 | 帮助文档列表 | 有哪些使用手册
GET /api/help/doc/{name} | help.doc | R0 | 读帮助文档 | 读一篇使用手册。用户问"这个功能怎么用"时先查它
"""

RISKS = ("R0", "R1", "R2", "R3", "R4", "X")


@dataclass(frozen=True)
class Note:
    method: str
    path: str
    name: str
    risk: str
    title: str
    description: str
    long_running: bool = False
    legacy: str = ""


def _parse(text: str) -> dict[tuple[str, str], Note]:
    out: dict[tuple[str, str], Note] = {}
    names: set[str] = set()
    for raw in text.strip().splitlines():
        cols = [c.strip() for c in raw.split(" | ")]
        if len(cols) not in (5, 6):
            raise ValueError(f"能力表这一行列数不对：{raw!r}")
        method, _, path = cols[0].partition(" ")
        if cols[2] not in RISKS:
            raise ValueError(f"能力表风险级别不认识：{raw!r}")
        flags = cols[5].split() if len(cols) == 6 else []
        legacy = next((f.split("=", 1)[1] for f in flags if f.startswith("legacy=")), "")
        key = (method, path)
        if key in out or cols[1] in names:
            raise ValueError(f"能力表重复登记：{raw!r}")
        names.add(cols[1])
        out[key] = Note(method, path, cols[1], cols[2], cols[3], cols[4],
                        long_running="L" in flags, legacy=legacy)
    return out


NOTES: dict[tuple[str, str], Note] = _parse(_TABLE)

#: 老工具（ivyea_ops_tools.TOOLS）的风险级别。它们的 ``destructive`` 标记太粗：
#: 启动一次审计和改广告预算同属"破坏性"，审批弹多了人就不看了。
LEGACY_RISK: dict[str, str] = {
    "home_list_watch": "R0", "home_add_watch": "R2", "home_pulse": "R1",
    "market_history": "R0", "market_generate_report": "R1", "market_collect_data": "R1",
    "playbook_history": "R0", "playbook_generate_report": "R1",
    "image_generate": "R1", "image_status": "R0", "show_image": "R0",
    "asin_audit_start": "R1", "asin_audit_list": "R0", "asin_audit_status": "R0",
    "ad_audit_list": "R0", "ad_audit_status": "R0", "ad_audit_start": "R1",
    "listing_projects": "R0", "listing_create_project": "R2", "listing_get_project": "R0",
    "listing_scrape": "R1", "listing_copy_jobs": "R0", "listing_create_copy_job": "R2",
    "listing_start_copy_job": "R1", "listing_get_copy_job": "R0",
    "deep_keyword_competition": "R1", "deep_competitor_lookup": "R1",
    "deep_analysis_history": "R0", "deep_generate_report": "R1", "deep_traffic_diagnosis": "R1",
    "monitor_snapshot": "R0", "monitor_services": "R0", "monitor_token_usage": "R0",
    "skill_tools_list": "R0",
    "lingxing_status": "R0", "bi_query": "R0", "store_inventory": "R0", "store_profit": "R0",
    "bi_margin_diagnosis": "R0", "keyword_strategy": "R1", "launch_check": "R1",
    "lingxing_dashboard": "R0", "lingxing_optimizer": "R1", "lingxing_datasets": "R0",
    "lingxing_read": "R0",
    # 它永远先建工单；当场执行只发生在用户自己把领星设成「自主执行」时，那道闸在里面。
    "lingxing_operate": "R2", "lingxing_operate_tickets": "R0",
    "lingxing_operate_enable": "R4", "lingxing_operate_disable": "R2",
}
