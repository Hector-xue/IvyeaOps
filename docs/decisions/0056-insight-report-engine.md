# 0056 统一报告引擎：数字由程序算，AI 只解读；市场调研 / 打法推荐 / 深度分析改成后台任务

日期：2026-12-02

## 背景
市场调研、打法推荐、深度分析五个小工具，原来都是「把 Sorftime 原始返回塞给模型，让模型写整篇报告」：

- 数字靠模型心算：打法推荐的利润、盈亏平衡 ACoS、每个词的出价全是模型估的，同一份数据跑两次结论不一样；评论聚类的「占比」是模型自己数的。
- 打法推荐「目标售价（必填，USD）」写死美元。实测 Sorftime 所有金额都是**站点本币**（日本站价格 1485、FBA 675、CPC 62，均为日元），文档里写的「(USD)」是错的，日本 / 英国 / 欧洲站的单位全错。
- 关键词竞争 / 竞品反查 / 流量异动只把原始返回铺成键值表，「竞争度」「排名」「流量占比」三列读的字段 Sorftime 根本没有，永远是「-」；流量异动只取了月销量，看不出是哪几天掉的。
- 报告在前端流式生成、完成时才保存：中途离开页面整份丢失。
- 只有 Markdown / CSV 下载；表格和图表下不来。

## 决策
**1. 一个引擎，四种出口**（`server/app/services/insight/`）
- `fetch.py` 取数（扣点表、调用记录、失败照记）；`metrics.py` 纯函数算数；各报告（`market.py` / `playbook.py` / `deep.py`）把数排成一份与渲染无关的文档结构（`doc.py`：stats / table / bars / columns / note / md / two）。
- 页面（前端 `pages/workbench/insight/DocView.tsx`）、HTML（`html_kit.py`）、Markdown、Excel 都从这一份结构渲染，四处数字天然一致。
- 模型只做两件事：在「AI 解读」一节解释程序算好的数（提示词只给事实包，不让它改判）；评论聚类里给每条评论打主题标签、Listing 改写里按字段出文案（JSON），**比例和校验由程序做**。
- 每个结论都写出判定规则（「≥2 个红灯：进入难度高」「盈亏平衡 < 主词 ACoS：主词广告打不平」），表格里每个数带来源（实测 / 用户 / 估算）和算法。

**2. 后台任务**（`jobs.py`，目录在 `user_data_dir()/insight/<id>`）：开始前显示预计扣点，结束显示实扣；可停止（取消在途调用）；服务重启时把中断的任务标失败；按用户隔离。页面每 1.5 秒拉一次进度，离开再回来自动接上还在跑的那份。

**3. 9 种报告**：市场调研（关键词 / ASIN）、打法推荐（关键词 / 竞品 ASIN）、深度分析五个（关键词竞争、竞品反查、流量异动、评论聚类、Listing 改写）。打法推荐的售价改为选填（不填按对标竞品现价或主流价格带中位价），成本只填「采购 + 头程」（FBA、佣金程序另算），单位按站点本币。

**4. 老路子保留**：选了别家数据源（卖家精灵、西柚、自定义源）的市场调研 / 打法推荐仍走原来的 AI 直写；不让一个按 Sorftime 字段写的引擎去硬解析别家数据。老历史只读兼容，和新报告合并在同一个历史列表里。

**5. 任务台**：`market_generate_report` / `playbook_generate_report` / `deep_generate_report` 改为跑新引擎（`bridge.py`），返回字段不变，`report` 是渲染好的 Markdown。每份报告头部「在任务台追问」把报告正文作为会话附件带过去（不进知识库）。

## 这次查实的 Sorftime 口径（写进代码注释和 source_health 登记）
- 金额一律站点本币。
- `product_trend` 的 `type` 有 SalesVolume / SalesAmount / Price / ListPrice / Rank / BsrRank / ReviewCount / DailySalesVolume / DailySalesAmount；`period=Daily` 默认近 180 天。Daily 的 BsrRank 是按类目分组的 `[{node_id, name, rank:[{date, value}]}]`；Daily 的 ReviewCount 全是 −1，不可用。
- 按月趋势的「当月」其实是近 30 天累计，要丢掉，只比完整月；按天趋势会多给一个「明天」（销量为 −1，价格 / 排名顺延当天值），要截到销量最后一个有效日。
- `product_variations` 实际字段是 `Asin / Property / SalesAmount`（文档写的是小写 + sales_volume），值是亚马逊页面上的「x+ bought past month」，−1 = 15 天内没更新。
- `product_reviews` 按日期倒序分页，数据可能很旧（实测某 ASIN 最新一条在 14 个月前）：报告标出评论的时间跨度，超过 90 天提示。
- `product_customers_say` 不支持 IN / BR / SA。
- `product_detail.sub_category` 从大类到细类排，取**最后**一个（选品同一处的 bug 一并修了）。
- `keyword_detail.click_conversion_rate_90d` 和销量 / 点击对不上，改为自己算「90 天成交 ÷ 90 天点击」；`theoretical_acos_90d` 是按前三页平均售价算的，打法推荐按**用户的售价**重算，数据源的只作参考。

## 后果
- 市场调研关键词模式约 28 点（原约 20 点），多出来的换来真实价格带、首页坑位和分页门槛；深度分析 3~17 点不等，都在开始前显示。
- 同一份数据跑两次，除「AI 解读」外每个数都一样；用户可以照着表格里的算法逐行手算。
- 测试：`tests/fixtures/insight` 是真调 Sorftime 录下来的返回（评论已去名），`tests/test_insight.py` 离线回放跑每种报告的全部渲染；验证台的 mock 由 `client/harness/gen_insight_sample.py` 用同一套引擎生成，不手写。
