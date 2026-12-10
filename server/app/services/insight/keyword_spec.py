"""关键词策略的方案词汇：有哪些分组、阶段怎么叫、各阶段配额、广泛组出价系数。

keywords（定方案）和 keywords_report（写报告）都要用，放在两者之下，免得互相导入成环（ADR-0062）。
"""
from __future__ import annotations

BROAD_BID_FACTOR = 0.8          # 广泛组起步出价 = 推荐出价 × 0.8（发现词用，出价低于精准）

# 分组配额：挑战者（评论不够、价格没优势）先打长尾和词组，精准大词少放
QUOTA = {
    "challenger": {"exact": 10, "phrase": 40},
    "chaser": {"exact": 15, "phrase": 45},
    "leader": {"exact": 25, "phrase": 45},
}
STAGE_ZH = {"challenger": "挑战者", "chaser": "追赶者", "leader": "头部"}

GROUPS = [
    ("exact", "精准核心", "Exact", "主词和最贴近的变体：转化最稳、出价最高的一组"),
    ("phrase", "词组", "Phrase", "含主词核心成分的中等长度词：放量主力"),
    ("broad", "广泛长尾", "Broad", "3 个词以上的长尾：便宜、发现新词，跑出单的再收进精准"),
    ("brand", "品牌防守", "Exact", "自己的品牌词：守住搜你品牌的人，别被竞品截走"),
    ("rival_brand", "竞品品牌词（慎投）", "Exact", "含其他品牌名的词：转化通常差，只在价格或评分有明显优势时小预算试"),
]


# 一个词是从哪一步来的（角色），和是哪家给的（数据源）分开记：判定只看角色，不认数据源的名字。
ROLE_SUFFIX = {"main": "主词", "own": "本品流量词", "core": "本品核心词", "extend": "拓展词",
               "rival": "竞品流量词"}
HARVEST = "领星搜索词报表"
OWN_ROLES = frozenset({"own", "core", "harvest"})     # 本品确实从它拿到过流量 / 出过单


def role_of(source: str) -> str:
    """来源标签 →角色（「Helium 10 本品流量词」→ own）。附加数据源的标签对不上任何后缀，算 extra。"""
    if source == HARVEST:
        return "harvest"
    return next((r for r, suf in ROLE_SUFFIX.items() if source.endswith(" " + suf)), "extra")


def label(primary: str, role: str) -> str:
    return f"{primary} {ROLE_SUFFIX[role]}"
