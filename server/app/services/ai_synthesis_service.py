"""板块文本 AI 与看图的统一出口：全部走 IvyeaAgent 主脑，没有降级链。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from datetime import datetime
from typing import Any, AsyncGenerator, Dict

import httpx


logger = logging.getLogger("ivyea.services.ai_synthesis_service")

_log = logging.getLogger(__name__)

# In-memory observability: last N text-chain calls, surfaced in 系统配置 →
# 「最近 AI 调用」 so admins can see which provider answered without journald.
_AI_CALL_LOG: "deque[dict[str, Any]]" = deque(maxlen=50)


def record_ai_call(provider: str, ok: bool, *, chars: int = 0,
                   failures: list[str] | None = None, kind: str = "text") -> None:
    _AI_CALL_LOG.appendleft({
        "ts": datetime.now().isoformat(timespec="seconds"),
        "provider": provider,
        "ok": ok,
        "chars": chars,
        "kind": kind,
        "failures": list(failures or []),
    })


def recent_ai_calls(limit: int = 50) -> list[dict[str, Any]]:
    return list(_AI_CALL_LOG)[:limit]


def _text_provider_chain() -> list[str]:
    """文本 AI 只有一个出口：IvyeaAgent 主脑。

    以前是「主脑 → DeepSeek → 全局兜底 → Codex → Claude」的降级链。坏了会悄悄换一个模型顶上，
    用户看到的是答案变差、花钱的账号对不上，却不知道主脑早就坏了。现在坏了就直说坏了、坏在哪。
    """
    return ["ivyea-agent"]

_ANSI_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

# ─── MCP-native prompts (the agent calls sorftime tools itself) ───────────────
# Used on the native path — no pre-fetched data needed. ivyea-agent has
# sorftime MCP registered as trusted in ~/.ivyea/mcp.json, so it can
# call each tool directly and synthesise from live data in one pass.

_MCP_KEYWORD_NATIVE_PROMPT = """你是亚马逊跨境电商市场分析专家。

## 第一阶段：数据采集（必须全部完成，不得跳过任何一步）

**重要：在调用完下列全部10个工具之前，禁止输出任何报告内容。先把数据收齐，再写报告。**

你的工具列表中有 `mcp_sorftime_*` 系列工具，请**严格按顺序**依次调用：

**步骤 1** — 调用 `mcp_sorftime_keyword_detail`
  参数：keyword="{query}", keyword_support_site="{marketplace}"
  目的：获取关键词月搜索量、CPC、转化率等核心指标

**步骤 2** — 调用 `mcp_sorftime_keyword_trend`
  参数：keyword="{query}", keyword_support_site="{marketplace}"
  目的：获取12个月搜索趋势数据

**步骤 3** — 调用 `mcp_sorftime_keyword_extends`
  参数：keyword="{query}", keyword_support_site="{marketplace}"
  目的：获取长尾词扩展列表（用于第五章长尾词矩阵）

**步骤 4** — 调用 `mcp_sorftime_keyword_search_results`
  参数：keyword="{query}", keyword_support_site="{marketplace}"
  目的：获取首页竞品列表；**记录返回结果中前2个产品的 asin 字段，步骤9和10需要用到**

**步骤 5** — 调用 `mcp_sorftime_category_search_from_product_name`
  参数：product_name="{query}", amz_site="{marketplace}"
  目的：获取品类节点；**记录返回结果中的 node_id 字段，步骤6需要用到**

**步骤 6** — 调用 `mcp_sorftime_category_report`
  参数：node_id=<步骤5返回的node_id值>, amz_site="{marketplace}"
  目的：获取该品类 TOP 100 产品数据（价格分布、销量分布、市场格局）

**步骤 7** — 调用 `mcp_sorftime_similar_product_feature`
  参数：product_name="{query}", amz_site="{marketplace}"
  目的：获取同类产品的共同特征与差异点

**步骤 8** — 调用 `mcp_sorftime_potential_product`
  参数：search_name="{query}", amz_site="{marketplace}"
  目的：获取该品类潜力产品列表

**步骤 9** — 调用 `mcp_sorftime_product_detail`
  参数：asin=<步骤4记录的第1个ASIN>, amz_site="{marketplace}"
  目的：获取首页第一名竞品详细数据

**步骤 10** — 调用 `mcp_sorftime_product_detail`
  参数：asin=<步骤4记录的第2个ASIN>, amz_site="{marketplace}"
  目的：获取首页第二名竞品详细数据

---

## 第二阶段：生成报告

**以上10个工具全部调用完毕后**，根据收集到的真实数据，填写以下报告模板。

**硬性要求（必须遵守，违反则报告无效）：**

【数据真实性——最高优先级】
1. **所有数字必须来自工具实际返回的数据**，包括 ASIN、品牌、月销量、评分、评论数、价格、CPC 等，禁止自行虚构或凭印象填写
2. **工具未返回的字段一律标注"N/A"**，不得用推测值、行业均值或"大约"替代
3. **正文分析中的每个结论必须有数据支撑**，禁止无依据的主观推测；若数据不足以支撑某结论，必须明确注明"数据有限，仅供参考"
4. **竞品 ASIN 必须是工具实际返回的真实 ASIN**，禁止自行编造 ASIN 编号
5. **数据来源存疑时必须标注来源口径**（如"基于 TOP20 样本估算"）

【格式要求】
6. 所有量化数据必须用Markdown表格呈现，禁止在正文段落中罗列数字
7. 月度趋势表必须包含12行（1月–12月），不得省略
8. 价格区间表必须包含每个区间的产品数、销量、占比三列
9. 市场格局表至少列出TOP5产品的ASIN、月销量、市场份额%
10. 长尾词矩阵至少15行
11. 每个章节正文分析不少于80字，禁止只有表格没有分析

---

# 「{query}」市场调研报告（亚马逊 {marketplace} 站）

> **执行摘要**：
> ① **市场规模与趋势**：（月搜索量级别 + 近期趋势方向，一句话）
> ② **竞争格局**：（垄断程度 + 新卖家破局空间，一句话）
> ③ **头部产品核心痛点**：（当前头部产品2–3个具体的产品层面共性问题，如"防水失效/夜视差/续航误报"）
> ④ **可操作切入口**：（具体到价格带 + 目标用户场景 + 差异化功能组合，一句话）
> ⑤ **主要风险**：（最大的1–2个风险点，一句话）
>
> **综合机会评分**：x/10 ｜ **建议决策**：强烈推荐进入 / 谨慎进入 / 暂不推荐

---

## 一、关键词核心指标

| 指标 | 数值 | 说明 |
|------|------|------|
| 月搜索量 | | |
| 90天搜索趋势 | | 上升↑ / 下降↓ / 平稳→ |
| 点击竞价（CPC） | $ | |
| 购买转化率 | % | |
| 直接竞品数 | | |
| 精准搜索结果数 | | |
| 首页产品均价 | $ | |
| 首页产品平均评论数 | | |
| 首页产品平均评分 | / 5.0 | |

（正文分析：解读以上数据说明该关键词的市场热度、竞争强度、变现效率）

---

## 二、市场容量 × 价格区间分析

**整体市场容量：**

| 指标 | 数值 |
|------|------|
| 品类月总销售额（TOP100估算） | $ |
| TOP100产品月总销量 | 件 |
| 平均客单价 | $ |
| 品类月均增长趋势 | % |

**各价格区间销量分布：**
（根据 `category_report` 实际价格分布划分区间；以下区间为示例，**请按品类真实价格段自行调整边界**，确保每个区间有产品且合计覆盖 90%+ 产品）

| 价格区间 | 产品数 | 月均销量 | 月销售额估算 | 销量占比 | 竞争强度 |
|---------|--------|---------|------------|---------|--------|
| （低价区间） | | | $ | % | |
| （中低价区间） | | | $ | % | |
| （中高价区间） | | | $ | % | |
| （高价区间） | | | $ | % | |
| $100+ | | | $ | % | |
| **汇总** | | | $ | 100% | |

**各价格区间头部卖家 × 评论分析：**

| 价格区间 | 代表 ASIN | 月销量 | 评分 | 评论数 | 核心卖点（高频好评） | 主要差评痛点 | 可改进空间 |
|---------|---------|--------|------|--------|-----------------|------------|---------|
| （低价区） | | | /5.0 | | | | |
| （中低价区） | | | /5.0 | | | | |
| （中高价区） | | | /5.0 | | | | |
| （高价区） | | | /5.0 | | | | |
| $100+ | | | /5.0 | | | | |

（每个价格区间列月销量最高的代表产品；"可改进空间"填写后来者针对该区间差评可做的具体改进；价格区间边界与上方分布表保持一致）

**各价格区间切入机会评估：**

| 价格区间 | 切入难度 | 机会点 | 切入条件 | 建议 |
|---------|---------|-------|---------|-----|
| （低价区） | 高/中/低 | | | 推荐/谨慎/不推荐 |
| （中低价区） | | | | |
| （中高价区） | | | | |
| （高价区） | | | | |
| $100+ | | | | |

**最优切入价格带**：$xx–$xx（理由：xxx）
（正文分析：说明各价格带的市场容量和竞争饱和度，重点分析推荐切入价格带的空间逻辑——头部卖家弱点在哪里、新品靠什么切入、毛利空间是否支撑广告投入）

---

## 三、月度搜索趋势（淡旺季分析）

| 月份 | 搜索指数 | 环比变化 | 季节性 |
|------|---------|--------|-------|
| 1月 | | | |
| 2月 | | | |
| 3月 | | | |
| 4月 | | | |
| 5月 | | | |
| 6月 | | | |
| 7月 | | | |
| 8月 | | | |
| 9月 | | | |
| 10月 | | | |
| 11月 | | | |
| 12月 | | | |

**旺季**：x月–x月（峰值搜索指数 xxx）｜**淡季**：x月–x月
**备货节点**：旺季前 x 个月开始备货，首批建议库存 xxx 件
（正文分析：分析季节性驱动因素，说明与节假日/消费场景的关联）

---

## 四、市场格局与垄断度

**TOP 产品竞争矩阵：**

| 排名 | ASIN | 品牌 | 月销量 | 月销额 | 市场份额% | 评分 | 评论数 | 上架时长 |
|------|------|------|--------|--------|---------|------|--------|---------|
| 1 | | | | $ | % | | | 个月 |
| 2 | | | | $ | % | | | 个月 |
| 3 | | | | $ | % | | | 个月 |
| 4 | | | | $ | % | | | 个月 |
| 5 | | | | $ | % | | | 个月 |
| 6–10名合计 | — | — | | $ | % | — | — | — |

**市场集中度指标：**

| 垄断度指标 | 数值 | 评级 |
|-----------|------|------|
| TOP3市场份额 | % | 高垄断(>60%) / 中等(30-60%) / 分散(<30%) |
| TOP10市场份额 | % | |
| 最大单品市场份额 | % | |
| 近90天新品数量 | 款 | |
| 新品平均月销 | 件 | |
| 首页新卖家占比 | % | <12个月算新 |
| 头部品牌集中度 | | 品牌集中 / 多品牌分散 |

（正文分析：评估市场垄断程度，分析新卖家生存空间，判断是否存在市场破局机会）

---

## 五、长尾词机会矩阵

| 关键词 | 月搜索量 | CPC | 竞争品数 | 首页均价 | 机会指数 | 推荐优先级 |
|--------|---------|-----|---------|---------|---------|----------|
| | | $ | | $ | /10 | 高/中/低 |
| | | | | | | |
| | | | | | | |
（≥15行，按机会指数从高到低排列）

（正文分析：说明长尾词布局逻辑，推荐重点攻克的3–5个词及原因）

---

## 六、用户需求痛点与差异化机会

**数据来源：similar_product_feature、category_report TOP100 产品特征、长尾词修饰词分析**

| 痛点维度 | 当前市场普遍问题 | 消费者真实诉求 | 可切入的差异化方向 |
|---------|--------------|-------------|----------------|
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
（至少5行，每行代表一个独立痛点方向，结合长尾词中的修饰词如"waterproof/long battery/easy setup/no subscription"等推断）

**新品定义速查：**

| 维度 | 当前市场主流 | 建议新品方向 |
|------|-----------|-----------|
| 功能重点 | | |
| 目标用户场景 | | |
| 最优价格带 | $ | $ |
| 核心卖点方向（标题前5词） | | |
| 需规避的同质化雷区 | | |

（正文分析：综合以上痛点，说明哪个产品方向最有可操盘性，给出具体"做什么产品"建议，越具体越好）

---

## 七、品类市场结构

| 品类指标 | 数值 | 说明 |
|---------|------|------|
| 一级品类 | | |
| 所属节点（Browse Node） | | |
| 品类在售产品总数 | | |
| 品类月总销售额估算 | $ | |
| 品类增长趋势（YoY） | % | |
| 主要头部品牌 | | |
| 品牌注册产品占比 | % | |
| 中国卖家占比 | % | 供应链竞争程度 |
| 上线3个月内新品销量占比 | % | 新品破局可能性 |
| TOP100平均评论数 | 条 | 入场评论门槛参考 |
| TOP100平均评分 | 星 | 品质门槛参考 |
| 亚马逊自营占比 | % | 平台竞争风险 |

（正文分析：描述品类整体发展阶段，分析头部品牌打法和白牌生存空间）

---

## 八、入场门槛评估

| 门槛维度 | 基准要求 | 达标难度 |
|---------|---------|---------|
| 最低起评数（上架3个月） | 条 | 高/中/低 |
| 推荐最低评分 | ≥ 星 | |
| 最优价格定位 | $–$ | |
| 预估启动资金 | $ | （含首批库存+广告费） |
| 图片/视频配置 | | |
| A+页面 / 品牌注册 | | 必须/建议/可选 |
| 合规认证要求 | | |

（正文分析：综合评估入场成本和时间，给出适合什么体量卖家进入的建议）

---

## 九、综合决策建议

**SWOT 速览：**
| | 机会(O) | 威胁(T) |
|--|---------|---------|
| 优势(S) | | |
| 劣势(W) | | |

**利润空间估算：**
- 预估采购成本：$xx–$xx（参考头部均价）
- 头程运费：$xx/件
- FBA费用：$xx/件
- 广告占比：xx%（新品期）
- **预估净利率：xx%–xx%**

**可操盘行动清单：**
1. 【产品】[具体产品差异化方向]
2. 【价格】[具体定价策略]
3. 【关键词】[具体词布局策略]
4. 【时机】[建议几月开始准备，几月上架]
5. 【资金】[建议首期投入规模和节奏]"""


_MCP_ASIN_NATIVE_PROMPT = """你是亚马逊跨境电商市场分析专家。

## 第一阶段：数据采集（必须全部完成，不得跳过任何一步）

**重要：在调用完下列全部8个工具之前，禁止输出任何报告内容。先把数据收齐，再写报告。**

你的工具列表中有 `mcp_sorftime_*` 系列工具，请**严格按顺序**依次调用：

**步骤 1** — 调用 `mcp_sorftime_product_detail`
  参数：asin="{query}", amz_site="{marketplace}"
  目的：获取产品基础画像、月销量、价格、评分、BSR等核心数据

**步骤 2** — 调用 `mcp_sorftime_product_trend`
  参数：asin="{query}", amz_site="{marketplace}"
  目的：获取最近12个月的销量和价格趋势

**步骤 3** — 调用 `mcp_sorftime_product_traffic_terms`
  参数：asin="{query}", amz_site="{marketplace}"
  目的：获取该产品的主要流量词列表；**记录搜索量最大的关键词，步骤6和7需要用到**

**步骤 4** — 调用 `mcp_sorftime_product_reviews`
  参数：asin="{query}", amz_site="{marketplace}"
  目的：获取用户评价摘要、好评/差评分布、高频问题

**步骤 5** — 调用 `mcp_sorftime_product_variations`
  参数：asin="{query}", amz_site="{marketplace}"
  目的：获取全部变体（颜色、尺寸、规格）及各变体销量占比

**步骤 6** — 调用 `mcp_sorftime_keyword_detail`
  参数：keyword=<步骤3记录的最大流量词>, keyword_support_site="{marketplace}"
  目的：获取主流量词的月搜索量、CPC、竞争强度

**步骤 7** — 调用 `mcp_sorftime_keyword_search_results`
  参数：keyword=<步骤3记录的最大流量词>, keyword_support_site="{marketplace}"
  目的：获取主流量词的首页竞品格局，用于竞品对比表

**步骤 8** — 调用 `mcp_sorftime_competitor_product_keywords`
  参数：asin="{query}", keyword_support_site="{marketplace}"
  目的：获取竞品词机会列表（本品流量盲区）

---

## 第二阶段：生成报告

**以上8个工具全部调用完毕后**，根据收集到的真实数据，填写以下报告模板。

**硬性要求（必须遵守）：**

【数据真实性——最高优先级】
1. **所有数字必须来自工具实际返回的数据**，包括 ASIN、品牌、月销量、评分、评论数、价格等，禁止自行虚构或凭印象填写
2. **工具未返回的字段一律标注"N/A"**，不得用推测值或"大约"替代
3. **正文分析中的每个结论必须有数据支撑**，禁止无依据的主观推测；数据不足时必须注明"数据有限，仅供参考"
4. **竞品 ASIN 必须是工具实际返回的真实 ASIN**，禁止自行编造 ASIN 编号
5. **数据来源存疑时必须标注口径**（如"基于流量词样本估算"）

【格式要求】
6. 所有量化数据必须用Markdown表格呈现
7. 月度趋势表必须包含最近12个月数据（每月一行）
8. 竞品对比表至少列出5个竞品
9. 流量词表至少15行
10. 差评改进点必须具体到产品层面，不能泛泛而谈
11. 每章节正文分析不少于80字

---

# 「{query}」竞品市场调研报告（亚马逊 {marketplace} 站）

> **执行摘要**：
> ① **产品当前表现**：（月销量 + 价格带 + BSR，一句话）
> ② **竞争定位**：（本品在市场中的位置，优势和短板，一句话）
> ③ **核心产品痛点**：（用户差评中最高频的2–3个具体问题）
> ④ **最大洞察**：（市场正在向哪个方向迁移，或本品流量的关键风险，一句话）
> ⑤ **后来者切入建议**：（具体到价格带 + 改进方向 + 时机，一句话）
>
> **产品综合评分**：x/10 ｜ **跟进该市场建议**：强烈推荐 / 有机会 / 谨慎 / 不推荐

---

## 一、产品基础画像

| 属性 | 数值 |
|------|------|
| 产品名称 | |
| 品牌 | |
| ASIN | {query} |
| 当前售价 | $ |
| 历史价格区间 | $–$ |
| 综合评分 | / 5.0 |
| 总评论数 | |
| 月销量（估算） | 件/月 |
| 月销售额（估算） | $/月 |
| 上架时间 | |
| 当前 BSR 排名 | |
| 品类节点 | |
| FBA / FBM | |
| 是否品牌注册 | 是 / 否 |

（正文分析：综合评价该产品的市场表现，说明其在同品类中的竞争位置）

---

## 二、月度销量 & 价格趋势（最近12个月）

| 月份 | 月销量 | 环比 | 售价 | BSR | 趋势信号 |
|------|--------|------|------|-----|---------|
| （最新月） | | % | $ | | |
| （次新月） | | % | $ | | |
（共12行，按时间倒序填写）

**产品生命周期阶段**：导入期 / 成长期 / 成熟期 / 衰退期
（正文分析：分析销量变化趋势、价格策略演变，判断产品处于哪个生命周期阶段及其影响）

---

## 三、流量词结构分析

| 关键词 | 流量类型 | 月搜索量 | 自然排名 | 流量占比估算 | 竞争指数 | 价值评级 |
|--------|---------|---------|---------|------------|---------|---------|
| | 自然/广告/两者 | | 第X页第X位 | % | /10 | 高/中/低 |
（≥15行，按流量占比从高到低排列；"流量类型"填自然/广告/两者三选一；"自然排名"具体到"第X页第X位"或"第X位"）

**流量健康度评估：**
| 指标 | 数值 | 评价 |
|------|------|------|
| TOP3词流量集中度 | % | 风险高/中/低 |
| 品牌词占比 | % | |
| 长尾词覆盖数 | 个 | |
| 广告依赖度 | % | |

（正文分析：分析该产品的流量结构健康度，指出依赖单一词的风险或多词覆盖的优势）

---

## 四、变体策略分析

| 变体类型 | 规格/颜色 | 售价 | 评论数 | 销量占比估算 | 库存状态 |
|---------|---------|------|--------|------------|---------|
| | | $ | | % | 充足/偏少/缺货 |
（列出全部变体，无变体则标注"单一SKU"）

**变体策略洞察**：[哪个变体销量最好？颜色/尺寸偏好是什么？有哪些空白变体可以切入？]

---

## 五、用户评价深度拆解

**评分分布：**
| 星级 | 占比 | 主要评论主题 |
|------|------|------------|
| ★★★★★ (5星) | % | |
| ★★★★☆ (4星) | % | |
| ★★★☆☆ (3星) | % | |
| ★★☆☆☆ (2星) | % | |
| ★☆☆☆☆ (1星) | % | |

**高频好评点（前5）：**
| 好评维度 | 提及频率 | 具体描述 |
|---------|---------|---------|
| | | |

**高频差评点（改进机会）：**
| 差评维度 | 提及频率 | 具体问题 | 改进建议 | 改进优先级 |
|---------|---------|---------|---------|----------|
| | | | | 必改/建议/可选 |

（正文分析：从差评提炼产品改进机会，说明如何通过差异化设计规避这些问题）

---

## 六、竞争格局 & 价格带分布

**市场整体情况：**
| 指标 | 数值 |
|------|------|
| 主关键词月搜索量 | |
| 首页竞品总数 | |
| 本品估算市场份额 | % |
| 品类月总销售额估算 | $ |
| 市场价格区间 | $–$ |
| 最优价格带 | $–$ |
| 头部垄断程度 | 高/中/低 |
| TOP3市场份额合计 | % |

**主要竞品对比：**
| 竞品 | ASIN | 价格 | 月销量 | 评分 | 评论数 | 上架时长 | 核心差异 |
|-----|------|------|--------|------|--------|---------|---------|
| 本品 | {query} | $ | | | | | — |
| 竞品1 | | $ | | | | | |
| 竞品2 | | $ | | | | | |
| 竞品3 | | $ | | | | | |
| 竞品4 | | $ | | | | | |
| 竞品5 | | $ | | | | | |

**各价格区间销量分布：**
（根据 `keyword_search_results` 实际价格分布划分区间；**请按品类真实价格段自行调整边界**，确保每个区间有产品且合计覆盖 90%+ 产品）

| 价格区间 | 产品数 | 月均销量 | 月销售额估算 | 销量占比 | 竞争强度 |
|---------|--------|---------|------------|---------|--------|
| （低价区） | | | $ | % | |
| （中价区） | | | $ | % | |
| （高价区） | | | $ | % | |
| **汇总** | | | $ | 100% | |

**各价格区间头部卖家 × 评论分析：**

| 价格区间 | 代表 ASIN | 月销量 | 评分 | 评论数 | 核心卖点（高频好评） | 主要差评痛点 | 可改进空间 |
|---------|---------|--------|------|--------|-----------------|------------|---------|
| （低价区） | | | /5.0 | | | | |
| （中价区） | | | /5.0 | | | | |
| （高价区） | | | /5.0 | | | | |

（每个价格区间列月销量最高的代表产品；"可改进空间"填写针对该区间差评可做的具体产品改进；本品所在价格区间单独标注）

**各价格区间切入机会评估：**

| 价格区间 | 切入难度 | 机会点 | 切入条件 | 建议 |
|---------|---------|-------|---------|-----|
| （低价区） | 高/中/低 | | | 推荐/谨慎/不推荐 |
| （中价区） | | | | |
| （高价区） | | | | |

**最优切入价格带**：$xx–$xx（理由：xxx）

（正文分析：分析本品所在价格区间的竞争态势，指出本品与竞品的核心差距；后来者应进入哪个价格区间，差异化改进点是什么，毛利空间能否支撑广告投入）

---

## 七、竞品词机会（本品流量盲区）

| 机会关键词 | 月搜索量 | CPC | 竞品排名情况 | 本品现状 | 获取难度 | 优先级 |
|---------|---------|-----|-----------|---------|---------|-------|
（≥10行，优先列高搜索量、低竞争的词）

（正文分析：给出具体的词布局攻坚建议，哪些词通过优化Listing可以自然获取，哪些需要广告投入）

---

## 八、综合评估与差异化操盘建议

**产品优劣势评分卡：**
| 维度 | 得分(/10) | 说明 |
|------|----------|------|
| 销量表现 | | |
| 流量结构 | | |
| 评价质量 | | |
| 价格竞争力 | | |
| 差异化空间 | | |
| 市场时机 | | |
| **综合评分** | | |

**产品升级路径速查（基于差评痛点）：**

| 层级 | 当前本品问题 | 最低可行改进 | 高阶差异化方向 |
|------|-----------|-----------|-------------|
| 功能层 | | | |
| 结构/材质层 | | | |
| 使用体验层 | | | |
| 配件/附件层 | | | |
| 包装/说明层 | | | |

**差异化切入4步策略：**
1. **产品层**：[基于差评改进的具体产品差异化方向，要具体到材质/功能/包装]
2. **价格层**：[定价策略，建议比该品低x%/高x%，原因是...]
3. **流量层**：[Listing关键词布局，哪些词主攻自然，哪些词用广告补充]
4. **时机层**：[建议几月开始备货，几月上架，理由是季节性/竞争周期]"""


def _build_mcp_native_prompt(mode: str, query: str, marketplace: str) -> str:
    """Build a tool-calling prompt for the agent to collect and synthesise itself."""
    template = _MCP_KEYWORD_NATIVE_PROMPT if mode == "keyword" else _MCP_ASIN_NATIVE_PROMPT
    return template.format(query=query, marketplace=marketplace)


# ─── Fallback prompt builder (codex / claude — no MCP tools) ─────────────────
# Derives the report structure from the MCP-native prompts so there is
# only ONE template to maintain. Strips the tool-calling phase and appends
# the pre-fetched sorftime data instead.


def _build_prompt(mode: str, query: str, marketplace: str, data: Dict[str, Any],
                  source: str = "Sorftime", extra: str = "") -> str:
    """Build fallback prompt (codex / claude path) from the MCP-native template.

    Strips the tool-calling phase from the native prompt and appends the
    pre-fetched data. `source` is the human name of the data source (Sorftime /
    卖家精灵 / …) so the report's 数据声明 doesn't always say "Sorftime".
    """
    from app.services.sorftime_service import summarize_for_prompt
    # Budget per source rather than cutting the tail: a raw pipeline dump is
    # ~148KB, and a blind cut drops whole sources (the category report and
    # potential products sit last) so those chapters get written blind.
    data_summary = summarize_for_prompt(data)

    native = _MCP_KEYWORD_NATIVE_PROMPT if mode == "keyword" else _MCP_ASIN_NATIVE_PROMPT
    native_filled = native.format(query=query, marketplace=marketplace)

    # Strip the data-collection phase; keep only the report template section.
    phase2_marker = "## 第二阶段：生成报告"
    idx = native_filled.find(phase2_marker)
    if idx != -1:
        # Skip the "以上X个工具全部调用完毕后" instruction line
        after_header = native_filled.find("\n\n", idx + len(phase2_marker))
        report_body = native_filled[after_header:].strip()
        # Replace MCP-tool-specific preamble with data-dump preamble
        report_body = report_body.replace(
            "以上10个工具全部调用完毕后**，根据收集到的真实数据，填写以下报告模板。",
            f"请根据下方{source}原始数据，生成完整的市场调研报告。",
        ).replace(
            "以上8个工具全部调用完毕后**，根据收集到的真实数据，填写以下报告模板。",
            f"请根据下方{source}原始数据，生成完整的市场调研报告。",
        )
    else:
        report_body = native_filled

    role = (
        "你是亚马逊跨境电商市场分析专家，擅长从原始数据中提炼可操盘的市场洞察。"
        if mode == "keyword"
        else "你是亚马逊跨境电商市场分析专家，擅长从竞品数据中提炼选品策略和差异化机会。"
    )
    # extra：多源交叉验证的对比表和用法（cross_source.prompt_block），没有就是空串
    return f"{role}\n\n{report_body}\n\n---\n原始数据（来自{source}）：\n{data_summary}{extra}"


async def generate_text(prompt: str,
                        inject_retrieval: bool = True) -> str:
    """Plain text-only LLM generation — NO tools, NO Sorftime MCP.

    inject_retrieval=False 给的是**要被机器读的输出**（标题、JSON）：开着检索注入时 agent 会在正文后面
    缀上 [K1] 之类的引用标记，一条 14 字的标题能被它顶掉三分之一。
    """
    try:
        parts: list[str] = []
        async for chunk in _stream_ivyea_agent(prompt, inject_retrieval=inject_retrieval):
            parts.append(chunk)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(brain_error(exc)) from exc
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError(brain_error("模型返回了空内容"))
    return text


def brain_error(exc: Any) -> str:
    """主脑没回答：给用户看的一句话，说清坏在哪、去哪修。"""
    return f"AI 没有回答：{str(exc)[:300]}。到 系统配置 → AI 模型 检查主脑"


async def generate_text_provider(provider: str, prompt: str) -> str:
    """用**指定**的 provider 生成（领星复核要几个不同的模型各看一遍）。没有就报错，不换别的顶替。"""
    if (provider or "").lower().strip() != "ivyea-agent":
        raise RuntimeError(f"未知 provider: {provider}")
    return await generate_text(prompt)


async def generate_openai_compat(base_url: str, api_key: str, model: str, prompt: str) -> str:
    """Generate text via any OpenAI-compatible endpoint (custom model slots)."""
    if not (base_url and model):
        raise RuntimeError("自定义模型缺少 base_url/model")
    parts: list[str] = []
    async for chunk in _stream_openai_compat(api_key or "", base_url.rstrip("/"), model, prompt):
        parts.append(chunk)
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError("自定义模型返回空")
    return text


# OpenAI-compatible base URLs per provider name, for when base_url is left blank.
ASSISTANT_PROVIDER_BASE = {
    "deepseek":   "https://api.deepseek.com",
    "openai":     "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "dashscope":  "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "zhipu":      "https://open.bigmodel.cn/api/paas/v4",
    # GLM Coding Plan（订阅）走的是**另一个地址**：官方明确要求 coding 专用端点
    # /api/coding/paas/v4，填成上面那个通用端点不通，而报错完全指不到"地址错了"上。
    "zai-coding":  "https://api.z.ai/api/coding/paas/v4",
    "glm-coding":  "https://open.bigmodel.cn/api/coding/paas/v4",
    # Kimi Code 订阅（授权登录后用）。
    "kimi-code":   "https://api.kimi.com/coding/v1",
    "groq":       "https://api.groq.com/openai/v1",
    "together":   "https://api.together.xyz/v1",
    "xiaomi":     "https://token-plan-sgp.xiaomimimo.com/v1",
    "kimi":       "https://api.kimi.com/coding/v1",
}


def has_text_provider() -> bool:
    """主脑在不在线。"""
    try:
        from app.services import ivyea_agent_service as ivyea
        return bool(ivyea.availability().get("available"))
    except Exception:  # noqa: BLE001
        return False


async def _stream_ivyea_agent(
    prompt: str,
    *,
    inject_retrieval: bool = True,
    use_tools: bool = False,
    plan_mode: bool = True,
    max_steps: int = 3,
    system: str | None = None,
) -> AsyncGenerator[str, None]:
    """Stream text from the embedded IvyeaAgent service.

    ``inject_retrieval=False`` is for structured-output tasks (strict JSON):
    retrieval injection makes the agent append 引用说明/[K1] citation markers
    that corrupt machine-parsed responses.

    ``use_tools=False`` (the default) runs the turn with no tool schemas at all.
    Every caller here hands the agent the material it needs and wants prose or
    JSON back — with tools attached the agent instead spends its steps hunting
    for data (and in plan_mode it is refused anyway), and that narration streams
    straight into the panel as if it were the report.

    ``plan_mode=False`` + ``use_tools=True`` + a raised ``max_steps`` is the
    MCP-native mode (市场调研 / 打法 的原生取数路径): plan mode refuses
    ``mcp_call_tool``, so leaving it on means the agent can never reach sorftime
    and silently writes from nothing. Same shape as asin_audit._run_ivyea_agent.
    """
    from app.services import ivyea_agent_service as ivyea

    status = await asyncio.to_thread(ivyea.ensure_available)
    if not status.get("available"):
        raise RuntimeError(status.get("error") or "IvyeaAgent 服务未连接")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    token = ivyea._token()  # same bridge auth path; secret never leaves backend
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "message": prompt,
        "max_steps": max_steps,
        "use_tools": use_tools,
        "plan_mode": plan_mode,
        # persist=False — this is IvyeaOps' internal text engine (report/analysis/
        # ingest cleaning), not a user chat. Persisting would spam the shared
        # agent session history that the dock and workbench chat now both read.
        "persist": False,
        "inject_retrieval": inject_retrieval,
        # We consume the token stream and ignore the agent's `final` event, so a
        # superseded draft can never be taken back. The citation gate makes the
        # model rewrite the whole answer with [K#] markers — without this we
        # streamed both copies and the panel showed the report twice.
        "defer_citation_text": True,
        "system": system or (
            "你正在作为 IvyeaOps 的内置文本生成引擎。"
            "直接基于输入数据生成最终成品，不要输出查数据/找工具一类的过程叙述。"
        ),
    }
    got_token = False
    final_text = ""
    event = "message"
    # 纯文本生成 300s 够用；带工具的原生取数要先跑一串 MCP 调用再写报告，
    # 沿用 hermes 时代给这条路径的 600s（当时就是被 MCP 往返拖长才加的）。
    read_timeout = 600 if use_tools else 300
    async with httpx.AsyncClient(timeout=httpx.Timeout(read_timeout, connect=30)) as client:
        async with client.stream("POST", f"{ivyea.base_url()}/v1/chat/stream", json=payload, headers=headers) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    event = "message"
                    continue
                if line.startswith("event:"):
                    event = line[6:].strip() or "message"
                    continue
                if not line.startswith("data:"):
                    continue
                try:
                    data = json.loads(line[5:].strip() or "{}")
                except Exception:
                    continue
                if event == "token":
                    text = str(data.get("text") or "")
                    if text:
                        got_token = True
                        yield text
                elif event == "final":
                    final_text = str(data.get("text") or "")
                elif event == "error":
                    raise RuntimeError(str(data.get("detail") or data.get("error") or data))
    if not got_token and final_text:
        yield final_text


_NATIVE_SYSTEM = (
    "你正在作为 IvyeaOps 的{role}。"
    "先用 mcp_list_tools 发现已配置的数据源工具，再用 mcp_call_tool 抓真实数据，"
    "然后基于真实数据写{deliv}。抓不到数据时必须直说“未取到数据源数据”，不要编造数字。"
    "把【完整{deliv}正文】作为你最后一条消息一次性完整输出——不要在正文之后再追加"
    "“已输出完毕/已交付”之类的收尾轮次，也不要说“{deliv}在上方”。"
)


async def run_ivyea_native(prompt: str, system: str, *, max_steps: int = 40) -> str:
    """MCP-native turn: let the agent fetch its own data, return the FULL report.

    为什么不复用 _stream_ivyea_agent 的 token 流：agent 是多步循环，token 流只
    是**最后一轮**的内容，而正文往往产在更早一轮，最后一轮只剩一句「报告已输出
    完毕」的收尾（实测 823s 只流回 159 字）。所以这里照搬 asin_audit 验证过的
    做法——跑完后从落盘的完整会话里捞出真正的报告：
      1) 完整持久化会话（未截断，正文可能在几十条之前）
      2) final 事件带回的 messages（末 30 条）
      3) final.text / token 流兜底
    也刻意不边流边发：流出去的是收尾句，末尾再补全文会让面板出现两份内容
    （这个双份渲染以前就踩过）。
    """
    from app.services import ivyea_agent_service as ivyea

    status = await asyncio.to_thread(ivyea.ensure_available)
    if not status.get("available"):
        raise RuntimeError(status.get("error") or "IvyeaAgent 服务未连接")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    token = ivyea._token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "message": prompt,
        "max_steps": max_steps,
        "use_tools": True,
        "plan_mode": False,      # 计划模式会拒绝 mcp_call_tool，取不到真实数据
        "persist": True,         # 必须落盘，否则下面捞不回正文
        "inject_retrieval": False,
        "system": system,
    }
    streamed: list[str] = []
    final_text = ""
    final_messages: list[dict] = []
    session_id = ""
    event = "message"
    # 取数轮次多、单步可能几十秒，给足读超时（实测一次完整 10 步调研约 14 分钟）。
    async with httpx.AsyncClient(timeout=httpx.Timeout(1800, connect=30)) as client:
        async with client.stream("POST", f"{ivyea.base_url()}/v1/chat/stream",
                                 json=payload, headers=headers) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    event = "message"
                    continue
                if line.startswith("event:"):
                    event = line[6:].strip() or "message"
                    continue
                if not line.startswith("data:"):
                    continue
                try:
                    data = json.loads(line[5:].strip() or "{}")
                except Exception:
                    continue
                if not session_id and data.get("session_id"):
                    session_id = str(data["session_id"])
                if event == "token":
                    streamed.append(str(data.get("text") or ""))
                elif event == "final":
                    final_text = str(data.get("text") or "")
                    if isinstance(data.get("messages"), list):
                        final_messages = data["messages"]
                elif event == "error":
                    raise RuntimeError(str(data.get("detail") or data.get("error") or data))

    from app.services.asin_audit import _best_report_from_messages, _report_from_session
    candidates = [
        _report_from_session(session_id) if session_id else "",
        _best_report_from_messages(final_messages),
        final_text,
        "".join(streamed),
    ]
    # 取最长的那份：正文一定比「已输出完毕」的收尾句长得多。
    return max((c or "" for c in candidates), key=len).strip()


async def _try_ivyea_agent(
    prompt: str, failures: list[str], *, inject_retrieval: bool = True
) -> AsyncGenerator[tuple[str, str], None]:
    yield "_attempt", "ivyea-agent"
    try:
        got = False
        async for chunk in _stream_ivyea_agent(prompt, inject_retrieval=inject_retrieval):
            got = True
            yield "ivyea-agent", chunk
        if not got:
            failures.append("IvyeaAgent 返回空")
        return
    except Exception as exc:  # noqa: BLE001
        failures.append(f"IvyeaAgent 调用失败：{exc}")
        _log.warning("ivyea-agent failed: %s", exc)


# ---------------------------------------------------------------------------
# Vision provider helpers
# ---------------------------------------------------------------------------

_VISION_CHAIN_CACHE: tuple[float, dict] = (0.0, {})
# 缓存窗口。取 5 秒是因为它只需要覆盖**一次请求内部的扇出**：
# _vision_provider_chain / vision_tier / vision_tier_label 会连环调这个函数，
# 不缓存的话一次设置页刷新就是五六个 HTTP 往返（每个还带 2 秒超时）。
# 窗口再长就会让"刚配好视觉模型"的用户刷新后仍看到旧档位。
_VISION_CHAIN_TTL = 5.0


def _agent_vision_chain(*, fresh: bool = False) -> dict:
    """agent 自报的视觉三档链状态（/health 的 vision_chain）。

    老版本 serve 没有这个字段，回 {} —— 调用方要按"老行为"处理，
    不能把缺字段当成"没有视觉"。
    """
    global _VISION_CHAIN_CACHE
    now = time.monotonic()
    if not fresh:
        stamp, cached = _VISION_CHAIN_CACHE
        if now - stamp < _VISION_CHAIN_TTL:
            return cached
    try:
        from app.services import ivyea_agent_service as ivyea
        avail = ivyea.availability()
        chain = (avail.get("health") or {}).get("vision_chain") if avail.get("available") else None
        result = chain if isinstance(chain, dict) else {}
    except Exception:
        result = {}
    _VISION_CHAIN_CACHE = (now, result)
    return result


def _ivyea_agent_vision_available() -> bool:
    """ivyea-agent 能不能接带图任务。

    **看整条链，不是看主脑。** agent v1.13 起内部有三档降级：
      T1 主脑自带视觉 / T2 第三方视觉模型旁路代读 / T3 本地 CV+OCR 量化。
    此前这里只读 `model.capabilities.vision`（主脑那一档），于是用户主脑一旦是
    DeepSeek 这类纯文本模型，整条视觉链就被判死，Listing 的图片分析静默空转。

    老版本 serve 没有 vision_chain → 退回旧判据（只有主脑有视觉才算数），
    行为与升级前完全一致，不会把老 agent 判成能力更强。
    """
    chain = _agent_vision_chain()
    if chain:
        return bool(chain.get("effective"))
    try:
        from app.services import ivyea_agent_service as ivyea
        avail = ivyea.availability()
        if not avail.get("available"):
            return False
        caps = (((avail.get("health") or {}).get("model") or {}).get("capabilities") or {})
        return bool(caps.get("vision"))
    except Exception:
        return False


def vision_tier() -> int:
    """当前实际生效的视觉档位：1 主脑直读 / 2 旁路 / 3 本地 CV / 0 无。

    Listing 要靠它决定哪些分析做得了、哪些必须明说"跳过"——CV 能量化的
    （合规/比例/占比/配色/文字）照做，语义类的（版式逆向、审美）在 T3 下
    做不了就不要产出假结果。
    """
    if not _vision_provider_chain():
        return 0
    tier = _agent_vision_chain().get("tier")
    if isinstance(tier, int) and tier > 0:
        return tier
    return 1        # 老 serve：能进链就说明主脑有视觉


def vision_tier_label() -> str:
    labels = {1: "主脑直读", 2: "视觉旁路", 3: "本地 CV 度量", 0: "无视觉能力"}
    tier = vision_tier()
    base = labels.get(tier, "未知")
    if tier == 2:
        model = ((_agent_vision_chain().get("sidecar") or {}).get("model") or "").strip()
        return f"{base} · {model}" if model else base
    if tier == 3:
        ocr = ((_agent_vision_chain().get("local_cv") or {}).get("ocr_engine") or "").strip()
        return f"{base}（OCR：{ocr}）" if ocr else f"{base}（无 OCR）"
    return base


def _vision_provider_chain() -> list[str]:
    """看图只走 IvyeaAgent：主脑能看就主脑看，不能就用「看图模型」槽（由 ops 推给 agent），再不行本地量化。"""
    return ["ivyea-agent"] if _ivyea_agent_vision_available() else []


def has_vision_capability() -> bool:
    """True if at least one vision provider is currently configured."""
    return bool(_vision_provider_chain())


async def _stream_ivyea_agent_vision(prompt: str, images_b64: list[str],
                                     observed: dict | None = None) -> AsyncGenerator[str, None]:
    """ivyea-agent 作视觉 provider：serve /v1/chat/stream 带 images（v1.8.3+）。

    persist=False —— 成图复核/图片分析属于内部管线调用，不进 agent 会话历史。
    max_steps=1 —— 看图回答是单步任务，不需要 agent 工具循环。

    `observed` 传进来时，会把 agent 上报的**本次请求实际档位**（vision_tier 事件）
    写进去。用它而不是 /health 快照：旁路在请求中途失败会就地降到 T3，快照还停在
    T2，标签就会虚报成"真看见了"。
    """
    from app.services import ivyea_agent_service as ivyea

    status = await asyncio.to_thread(ivyea.ensure_available)
    if not status.get("available"):
        raise RuntimeError(status.get("error") or "IvyeaAgent 服务未连接")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    token = ivyea._token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "message": prompt,
        "images": [uri for uri in images_b64[:4] if str(uri).startswith("data:image/")],
        "max_steps": 1,
        "plan_mode": True,
        "persist": False,
        "inject_retrieval": False,
    }
    got_token = False
    final_text = ""
    event = "message"
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=15)) as client:
        async with client.stream("POST", f"{ivyea.base_url()}/v1/chat/stream", json=payload, headers=headers) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    event = "message"
                    continue
                if line.startswith("event:"):
                    event = line[6:].strip() or "message"
                    continue
                if not line.startswith("data:"):
                    continue
                try:
                    data = json.loads(line[5:].strip() or "{}")
                except Exception:
                    continue
                if event == "token":
                    text = str(data.get("text") or "")
                    if text:
                        got_token = True
                        yield text
                elif event == "vision_tier":
                    if observed is not None and isinstance(data, dict):
                        observed.update(data)
                elif event == "final":
                    final_text = str(data.get("text") or "")
                    if observed is not None and isinstance(data.get("vision_tier"), dict):
                        observed.update(data["vision_tier"])
                elif event == "error":
                    raise RuntimeError(str(data.get("detail") or data.get("error") or data))
    if not got_token and final_text:
        yield final_text


async def stream_vision(prompt: str, images_b64: list[str]) -> AsyncGenerator[tuple[str, str], None]:
    """看图。images_b64 是 data-URI；yield (标签, 文本)，失败 yield ('error', 原因)。"""
    if not _vision_provider_chain():
        yield "error", "现在看不了图：IvyeaAgent 没连上。到 系统配置 → AI 模型 检查"
        return
    # 标签带上档位：上层（Listing）要按档位决定哪些分析做得了。先用 /health 快照兜底，拿到 agent 上报的
    # vision_tier 事件后换成**本次实测**的档位——旁路中途失败会就地降到 T3，只信快照会把做不了的报成真看见了。
    snapshot = _agent_vision_chain().get("tier")
    label = f"ivyea-agent/t{snapshot}" if isinstance(snapshot, int) and snapshot else "ivyea-agent"
    observed: dict = {}
    got = False
    try:
        async for chunk in _stream_ivyea_agent_vision(prompt, images_b64, observed):
            got = True
            live = observed.get("tier")
            yield (f"ivyea-agent/t{live}" if isinstance(live, int) and live else label), chunk
    except Exception as exc:  # noqa: BLE001
        _log.warning("vision failed: %s", exc)
        yield "error", brain_error(exc)
        return
    if not got:
        yield "error", brain_error("模型返回了空内容")


async def stream_text(prompt: str) -> AsyncGenerator[tuple[str, str], None]:
    """generate_text 的流式版：yield (provider, 文本)，失败 yield ('error', 原因)。"""
    failures: list[str] = []
    got = False
    async for prov, chunk in _try_ivyea_agent(prompt, failures):
        if prov != "_attempt":
            got = True
            yield prov, chunk
    if not got:
        yield "error", brain_error("；".join(failures) or "模型返回了空内容")


async def _stream_openai_compat(
    api_key: str, base_url: str, model: str, prompt: str
) -> AsyncGenerator[str, None]:
    """Stream tokens via any OpenAI-compatible chat/completions endpoint."""
    payload = {
        "model": model,
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=30)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                try:
                    event = json.loads(raw)
                except Exception:
                    continue
                choices = event.get("choices", [])
                if not choices:
                    continue
                text = choices[0].get("delta", {}).get("content", "")
                if text:
                    yield text


async def synthesize(
    mode: str,
    query: str,
    marketplace: str,
    data: Dict[str, Any],
    source: str = "Sorftime",
    extra: str = "",
) -> AsyncGenerator[tuple[str, str], None]:
    """Async generator yielding (provider_name, text_chunk) tuples.

    任务台里的 agent 也走这里。以前会把 ivyea-agent 从链里摘掉防嵌套，结果只配了 agent
    主脑的用户从任务台永远出不了报告；而这条路本来就是 use_tools=False 的纯文本生成，
    它调不了工具，也就套不了娃。
    """
    prompt = _build_prompt(mode, query, marketplace, data, source=source, extra=extra)
    async for prov, chunk in _stream_or_error(prompt):
        yield prov, chunk


async def _stream_or_error(prompt: str) -> AsyncGenerator[tuple[str, str], None]:
    """synthesize 一类的公共出口：'_attempt' 是给界面看的，失败最后给一条 ('error', 原因)。"""
    failures: list[str] = []
    got = False
    async for prov, chunk in _try_ivyea_agent(prompt, failures):
        yield prov, chunk
        got = got or prov != "_attempt"
    if not got:
        yield "error", brain_error("；".join(failures) or "模型返回了空内容")


async def synthesize_native(
    mode: str,
    query: str,
    marketplace: str,
    prompt_override: str | None = None,
) -> AsyncGenerator[tuple[str, str], None]:
    """MCP-native path: skip sorftime pre-fetch, hand the agent a tool-calling
    prompt so it fetches the data through its own MCP servers and writes the
    report from real numbers.

    Runs on ivyea-agent (2026-08-06; previously hermes). ~/.ivyea/mcp.json has
    sorftime / sellersprite / sif_mcp registered as trusted, so the MCP access
    that used to be hermes' exclusive advantage is now the agent's too.
    Yields (provider, chunk) tuples; on failure yields ('error', detail).
    Caller should fall back to standard ``synthesize()`` with pre-fetched data
    if this generator yields an error.

    ``prompt_override`` replaces the generic mode prompt with a task-specific
    one (e.g. 评论聚类 / Listing 改写) while keeping the same agent+MCP path.
    """
    prompt = prompt_override or _build_mcp_native_prompt(mode, query, marketplace)
    try:
        report = await run_ivyea_native(prompt, _NATIVE_SYSTEM.format(
            role="市场调研智能体", deliv="报告"))
    except Exception as exc:  # noqa: BLE001
        _log.warning("ivyea-agent native path failed: %s", exc)
        yield "error", f"IvyeaAgent 原生取数失败：{exc}"
        return
    if not report:
        yield "error", "IvyeaAgent 无输出"
        return
    yield "ivyea-agent", report


async def run_text_chain(prompt: str, *, agent_retrieval: bool = True) -> tuple[str, str]:
    """各板块「写一段文字」的统一入口，返回 (provider, text)；失败抛 RuntimeError，带原因和去处。"""
    try:
        text = await generate_text(prompt, inject_retrieval=agent_retrieval)
    except RuntimeError as exc:
        record_ai_call("(none)", False, failures=[str(exc)])
        raise
    record_ai_call("ivyea-agent", True, chars=len(text), failures=[])
    return "ivyea-agent", text
