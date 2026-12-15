"""板块文本 AI 与看图的统一出口：全部走「全局智能体」，没有降级链。

全局智能体在 系统配置 → 智能体 里选（IvyeaAgent / Claude Code / Codex / Antigravity / Hermes），
具体怎么调哪一家在 services/agent_backends 里，这里只认协议（2026-12-09，ADR-0063）。
对外函数名一个没改：25 个调用方不用动，换智能体对它们透明。
"""
from __future__ import annotations

import contextvars

import json
import logging
import re
from collections import deque
from datetime import datetime
from typing import Any, AsyncGenerator, Dict

import httpx


logger = logging.getLogger("ivyea.services.ai_synthesis_service")

_log = logging.getLogger(__name__)

# In-memory observability: last N text-chain calls, surfaced in 系统配置 →
# 「最近 AI 调用」 so admins can see which provider answered without journald.
_AI_CALL_LOG: "deque[dict[str, Any]]" = deque(maxlen=50)



# 这一次请求指定的智能体（市场调研 / 打法推荐页面上「AI 分析」选的那家）。"" = 跟随全局。
# 只作用于设置它的那个请求自己的协程，别的请求照旧用全局的。
preferred_agent: contextvars.ContextVar[str] = contextvars.ContextVar("preferred_agent", default="")


def _backend():
    """这次该用哪家：请求里指定了就用它（用不了照实报错，不换别家），否则全局智能体。"""
    from app.services.agent_backends import registry
    pick = preferred_agent.get()
    return registry.get(pick) if pick else registry.current()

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
    """文本 AI 只有一个出口：全局智能体。

    以前是「主脑 → DeepSeek → 全局兜底 → Codex → Claude」的降级链。坏了会悄悄换一个模型顶上，
    用户看到的是答案变差、花钱的账号对不上，却不知道主脑早就坏了。现在坏了就直说坏了、坏在哪。
    """
    from app.services.agent_backends import registry
    return [registry.current_id()]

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
    """纯文本生成（不带工具）。

    inject_retrieval=False 给的是**要被机器读的输出**（标题、JSON）：开着知识库注入时模型会在正文
    后面缀上 [K1] 之类的引用标记，一条 14 字的标题能被它顶掉三分之一。
    """
    from app.services.agent_backends.protocol import TextRequest
    backend = _backend()
    try:
        parts = [chunk async for chunk in backend.generate(TextRequest(prompt=prompt, retrieval=inject_retrieval))]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(brain_error(exc)) from exc
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError(brain_error(f"{backend.label} 返回了空内容"))
    return text


def generate_text_sync(prompt: str, *, inject_retrieval: bool = True, timeout: float = 300) -> str:
    """同步代码里用的 generate_text（会话压缩、知识整理这些老的同步路径）。

    调用方可能本身就跑在事件循环里（比如异步路由里同步调用了压缩），这时不能 asyncio.run，
    就开一个线程给它自己的循环。失败抛 RuntimeError（同 generate_text）。
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    def run() -> str:
        return asyncio.run(generate_text(prompt, inject_retrieval=inject_retrieval))
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="text-sync") as pool:
        return pool.submit(run).result(timeout=timeout)


def brain_error(exc: Any) -> str:
    """全局智能体没回答：给用户看的一句话，说清坏在哪、去哪修。"""
    return f"AI 没有回答：{str(exc)[:300]}。到 系统配置 → 智能体 检查"


async def generate_text_provider(provider: str, prompt: str) -> str:
    """用**指定**的智能体生成（领星复核要几个不同的模型各看一遍）。没有就报错，不换别的顶替。"""
    from app.services.agent_backends import registry
    from app.services.agent_backends.protocol import AgentError, TextRequest
    try:
        backend = registry.get(provider)
    except AgentError as exc:
        raise RuntimeError(f"未知 provider: {provider}") from exc
    try:
        parts = [chunk async for chunk in backend.generate(TextRequest(prompt=prompt))]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(brain_error(exc)) from exc
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError(brain_error(f"{backend.label} 返回了空内容"))
    return text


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


def has_text_provider() -> bool:
    """全局智能体现在能不能干活（探测结果缓存 20 秒）。"""
    try:
        from app.services.agent_backends import registry
        return registry.detect(registry.current_id()).ready
    except Exception:  # noqa: BLE001
        return False


_NATIVE_SYSTEM = (
    "你正在作为 IvyeaOps 的{role}。"
    "先列出可用的数据工具（IvyeaAgent 用 mcp_list_tools；其它智能体看 ivyea-ops 这组 MCP 工具），"
    "调用它们抓真实数据，然后基于真实数据写{deliv}。抓不到数据时必须直说“未取到数据源数据”，不要编造数字。"
    "把【完整{deliv}正文】作为你最后一条消息一次性完整输出——不要在正文之后再追加"
    "“已输出完毕/已交付”之类的收尾轮次，也不要说“{deliv}在上方”。"
)


async def run_native(prompt: str, system: str, *, max_steps: int = 40) -> str:
    """带工具的完整任务：智能体自己调数据源工具取数、写报告，返回**完整**正文。

    各家怎么挂工具、怎么从多轮输出里捞出真正的正文（而不是最后那句「已输出完毕」）在适配器里。
    """
    from app.services.agent_backends import limits, registry
    from app.services.agent_backends.protocol import TaskRequest
    result = await limits.run_task(registry.current(), TaskRequest(prompt=prompt, system=system, max_steps=max_steps))
    return result.text


async def _try_agent(
    prompt: str, failures: list[str], *, inject_retrieval: bool = True
) -> AsyncGenerator[tuple[str, str], None]:
    from app.services.agent_backends.protocol import TextRequest
    backend = _backend()
    yield "_attempt", backend.id
    try:
        got = False
        async for chunk in backend.generate(TextRequest(prompt=prompt, retrieval=inject_retrieval)):
            got = True
            yield backend.id, chunk
        if not got:
            failures.append(f"{backend.label} 返回空")
        return
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{backend.label} 调用失败：{exc}")
        _log.warning("%s failed: %s", backend.id, exc)


# ---------------------------------------------------------------------------
# 看图：路由规则在 agent_backends.vision_router（全局智能体能看就它看，不能就看图模型槽）
# ---------------------------------------------------------------------------

def vision_tier() -> int:
    """当前看图档位：1 直接看 / 2 另一个模型代看 / 3 本地 CV 度量 / 0 看不了。

    Listing 靠它决定哪些分析做得了、哪些必须明说「跳过」——CV 能量化的（合规/比例/占比/
    配色/文字）照做，语义类的（版式逆向、审美）在 T3 下做不了就不要产出假结果。
    """
    from app.services.agent_backends import vision_router
    return vision_router.tier()


def vision_tier_label() -> str:
    from app.services.agent_backends import vision_router
    return vision_router.route().label


def has_vision_capability() -> bool:
    from app.services.agent_backends import vision_router
    return vision_router.available()


async def stream_vision(prompt: str, images_b64: list[str]) -> AsyncGenerator[tuple[str, str], None]:
    """看图。images_b64 是 data-URI；yield (来源标签, 文本)，失败 yield ('error', 原因)。"""
    from app.services.agent_backends import vision_router
    async for label, chunk in vision_router.see(prompt, images_b64):
        yield label, chunk


async def stream_text(prompt: str) -> AsyncGenerator[tuple[str, str], None]:
    """generate_text 的流式版：yield (provider, 文本)，失败 yield ('error', 原因)。"""
    failures: list[str] = []
    got = False
    async for prov, chunk in _try_agent(prompt, failures):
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
    async for prov, chunk in _try_agent(prompt, failures):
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
    """带工具取数路径：不预取数据，让全局智能体自己调数据源工具取数、写报告。

    IvyeaAgent 用它自己挂的数据源 MCP；别家经 ops 共享层的 ``ivyea_datasource_call`` 直通
    （密钥不出 ops）。yield (智能体 id, 正文)；失败 yield ('error', 原因)，调用方可退回
    「ops 先取数、再交给智能体写」的 ``synthesize()``。

    ``prompt_override`` 换成具体任务的提示词（评论聚类 / Listing 改写），走同一条路。
    """
    backend = _backend()
    prompt = prompt_override or _build_mcp_native_prompt(mode, query, marketplace)
    yield "_attempt", backend.id
    try:
        report = await run_native(prompt, _NATIVE_SYSTEM.format(role="市场调研智能体", deliv="报告"))
    except Exception as exc:  # noqa: BLE001
        _log.warning("%s 原生取数失败: %s", backend.id, exc)
        yield "error", f"{backend.label} 自己取数没成：{exc}"
        return
    if not report:
        yield "error", f"{backend.label} 没有输出"
        return
    yield backend.id, report


async def run_text_chain(prompt: str, *, agent_retrieval: bool = True) -> tuple[str, str]:
    """各板块「写一段文字」的统一入口，返回 (provider, text)；失败抛 RuntimeError，带原因和去处。"""
    from app.services.agent_backends import registry
    agent = preferred_agent.get() or registry.current_id()
    try:
        text = await generate_text(prompt, inject_retrieval=agent_retrieval)
    except RuntimeError as exc:
        record_ai_call(agent, False, failures=[str(exc)])
        raise
    record_ai_call(agent, True, chars=len(text), failures=[])
    return agent, text
