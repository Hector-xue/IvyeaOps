"""认得的数据源：每项看板能力「先试哪个工具、怎么填参、数据在返回的哪一层、哪几个字段名对不上」。

只是**提示**，不是写死：自动配置照样真调一次、照样按别名对字段、对不上必需字段照样不收；提示只是把候选
排到最前、补上通用规则猜不出的那一点（入参里的 cycleFilter、价格是美分、日期字段叫 reportToDate）。
按 MCP 端点的域名认，不按用户起的名字认。加一家 = 在 PRESETS 里加一段数据，自动配置的代码不用改。

为什么要有：Helium 10 官方 MCP 有一百三十多个工具，按名字和描述打分挑出来的是「评论历史」「Walmart 关键词」
这种（2026-12-10 实测），看板的趋势、拓展词、类目大盘全落空；西柚的拓展词工具不传 cycleFilter 直接报错。

每个候选：
    tool    工具名
    args    入参模板（占位符见 custom_source_provider.template_vars）
    rows / record   数据在返回里的路径，从最外层写起（两家都包成 {data, error} / {cost_credits, data}，
                    通用拆信封认不出这两种，所以路径里带上 data.）；不给 = 自动找
    fields  通用别名对不上的字段：{目标字段: 路径 或 {"path", "scale"}}；其余字段仍按别名自动对
"""
from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

_WEEK_TO_MONTH = round(52 / 12, 4)

PRESETS: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
    "mcp.helium10.com": {
        # 关键词脉搏：建议出价叫 suggested_bid_usd，通用别名对不上（2026-12-10）。
        # 没有 0-100 的竞争指数（competing_products 是竞品个数），不拿它硬凑
        "home_keyword_pulse": [{
            "tool": "analyze_keywords", "record": "data.keywords[0]",
            "args": {"keywords": ["{keyword}"], "marketplace": "{marketplace}"},
            "fields": {"monthly_search_volume": "search_volume", "recommended_cpc_bid": "suggested_bid_usd"},
        }],
        "home_keyword_trend_series": [{
            "tool": "get_keywords_search_volume_history", "rows": "data.points",
            "args": {"marketplace": "{marketplace}", "keyword": "{keyword}",
                     "start_date": "{days_ago_365}", "end_date": "{today}"},
        }],
        "home_keyword_extends": [{
            "tool": "get_keywords_by_keyword", "rows": "data.keywords",
            "args": {"seed_keyword": "{keyword}", "marketplace": "{marketplace}", "limit": 50},
            "fields": {"keyword": "phrase"},
        }],
        # Niche 搜索：这个词下的商品（价格是美分）+ 一段汇总
        "home_category": [{
            "tool": "search_niche_by_keyword", "rows": "data.niche_products",
            "args": {"phrase": "{keyword}", "marketplace": "{marketplace}"},
            "fields": {"asin": "amazon_standard_identification_number",
                       "price": {"path": "price", "scale": 0.01}},
        }],
        "home_market_metrics": [{
            "tool": "search_niche_by_keyword", "record": "data.summary",
            "args": {"phrase": "{keyword}", "marketplace": "{marketplace}"},
        }],
    },
    "mcp.xydc.com": {
        # ASIN 月订单：数据在 data.trends，通用识别会把整包当成一行、只取到 trends[0] 一个点（2026-12-10）
        "home_product_trend_series": [{
            "tool": "get_asin_order_trends", "rows": "data.trends",
            "args": {"asin": "{asin}", "country": "{marketplace}",
                     "start_month": "{month_ago_12}", "end_month": "{month_dash}"},
            "fields": {"day": "date", "value": "orders"},
        }],
        "home_keyword_trend_series": [{
            "tool": "get_keyword_aba_trends", "rows": "data.entities[0].trends",
            "args": {"keywords": ["{keyword}"], "country": "{marketplace}",
                     "start_week": "{days_ago_365}", "end_week": "{today}"},
            "fields": {"day": "reportToDate", "value": {"path": "weeklySearchVolume", "scale": _WEEK_TO_MONTH}},
        }],
        "home_keyword_extends": [{
            "tool": "find_related_keywords", "rows": "data.list",
            "args": {"keyword": "{keyword}", "country": "{marketplace}",
                     "cycleFilter": {"period": "last7days"}, "pageSize": 50},
            "fields": {"cpc": "searchTermInfo.cpc.value"},
        }],
        # 关键词反查 ASIN：这个词下拿流量的商品
        "home_category": [{
            "tool": "get_keyword_asin_analysis", "rows": "data.list",
            "args": {"keyword": "{keyword}", "country": "{marketplace}", "page_size": 30},
            "fields": {"image": "asinInfo.picUrl"},
        }],
        "home_market_metrics": [{
            "tool": "get_keyword_info", "record": "data.list[0]",
            "args": {"keywords": ["{keyword}"], "country": "{marketplace}"},
        }],
    },
}


def host_of(url: str) -> str:
    return urlparse(str(url or "")).netloc.lower()


def candidates(url: str, cap_id: str) -> List[Dict[str, Any]]:
    """这个端点的这项能力有没有提示；没有返回 []。"""
    return list((PRESETS.get(host_of(url)) or {}).get(cap_id) or [])
