"""数据仓的规则（纯函数，可单测）：哪些调用能复用、能复用多久、怎么认「同一次查询」。

只缓存**读数据**的工具，且按数据本身变化的快慢定有效期：
- 商品详情 / 原文 / 变体 3 天；类目 Top100（含月销）3 天；
- 评论、买家声音、流量词、竞品关键词、关键词详情 / 拓展词 7 天；
- 关键词月度趋势、按商品名找类目、专利 30 天；
- 走势（product_trend，含按天）1 天；搜索结果页 1 天。
没登记的工具（余额查询、写操作、别家不认识的工具）一律不缓存 —— 宁可多花一次，也不拿旧数当新数。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Mapping, Optional

HOUR = 3600
DAY = 24 * HOUR

#: (数据源, 工具) → 有效期（秒）。数据源 id 与 shared_layer.datasources 一致（sorftime / sellersprite / custom:xxx）。
TTL: Mapping[str, Mapping[str, int]] = {
    "sorftime": {
        "product_detail": 3 * DAY, "product_content": 3 * DAY, "product_variations": 3 * DAY,
        "category_products": 3 * DAY, "category_report": 3 * DAY,
        "product_reviews": 7 * DAY, "product_customers_say": 7 * DAY,
        "product_traffic_terms": 7 * DAY, "competitor_product_keywords": 7 * DAY,
        "keyword_detail": 7 * DAY, "keyword_extends": 7 * DAY,
        "similar_product_feature": 7 * DAY, "potential_product": 7 * DAY, "ali1688_similar_product": 7 * DAY,
        "category_search_from_top_node": 7 * DAY, "search_categories_broadly": 7 * DAY,
        "keyword_trend": 30 * DAY, "category_search_from_product_name": 30 * DAY,
        "patent_search_from_keyword": 30 * DAY,
        "product_trend": 1 * DAY, "keyword_search_results": 1 * DAY,
    },
}


#: 设置页上给人看的名字（工具名用户看不懂）
LABELS: Mapping[str, str] = {
    "product_detail": "商品详情", "product_content": "商品原文（属性表 / 五点）", "product_variations": "变体",
    "category_products": "类目 Top100", "category_report": "类目报告", "product_reviews": "评论",
    "product_customers_say": "买家声音", "product_traffic_terms": "流量词", "competitor_product_keywords": "竞品关键词",
    "keyword_detail": "关键词详情", "keyword_extends": "拓展词", "similar_product_feature": "同类商品特征",
    "potential_product": "潜力商品", "ali1688_similar_product": "1688 同款", "category_search_from_top_node": "按大类找类目",
    "search_categories_broadly": "类目海选", "keyword_trend": "关键词月度趋势", "category_search_from_product_name": "按商品名找类目",
    "patent_search_from_keyword": "专利", "product_trend": "商品走势（含按天）", "keyword_search_results": "搜索结果页",
}


def ttl_for(source: str, tool: str) -> int:
    """能复用多久（秒）；0 = 不缓存。"""
    return int((TTL.get(str(source or "")) or {}).get(str(tool or ""), 0))


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in value.items() if v is not None and v != ""}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    return value


def canonical(args: Optional[Dict[str, Any]]) -> str:
    """参数的规范写法：键排序、字符串去首尾空白、空值去掉（{"page": 1, "x": ""} 和 {"page": 1} 是同一次查询）。"""
    return json.dumps(_norm(dict(args or {})), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def key(source: str, tool: str, args: Optional[Dict[str, Any]]) -> str:
    raw = f"{source}\x1f{tool}\x1f{canonical(args)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def fresh(fetched_at: float, ttl: int, now: float) -> bool:
    return ttl > 0 and 0 <= now - fetched_at < ttl


def age_text(seconds: float) -> str:
    """「3 小时前」「2 天前」：报告里说清复用的是多久以前取的数。"""
    s = max(0, int(seconds))
    if s < HOUR:
        return f"{max(1, s // 60)} 分钟前"
    if s < DAY:
        return f"{s // HOUR} 小时前"
    return f"{s // DAY} 天前"
