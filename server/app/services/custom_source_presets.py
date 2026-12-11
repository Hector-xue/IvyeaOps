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
    totals  大盘指标专用：{"rows": 路径, "sum": {目标字段: 行内路径}} —— 对方汇总里没有、要把各行加起来的数
            （Helium 10 Niche 汇总只有总销售额、没有总销量，得把每个商品的 child_monthly_sales 加起来；
            不能加 monthly_sales，那是父体销量，同一父体的几个变体各算一遍会翻倍，实测 19 万 vs 11 万）
    also    大盘指标专用：再调哪几个工具补缺的字段（每个是一份小的 {tool, args, record, fields}）。
            一个工具给不全时用：西柚的搜索量在关键词指标里、类目总销量在类目搜索里
    complete  True = 映射已写全，用户的配置里没有这项能力时可以直接用（不用重新点「自动配置」）

**生效时机**：自动配置时按提示试；**之后提示表更新了，已配好的源也跟着用上**（runtime_spec）——
同一个工具的 totals / also 叠加到已存的配置上，新增能力里 complete 的条目直接补上。否则改了提示表，
每个用户都得自己去点一遍「自动配置」才看得到（2026-12-10：看板换 Helium 10 / 西柚后「类目总销量」一直是空的）。
"""
from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

_WEEK_TO_MONTH = round(52 / 12, 4)

#: 西柚「类目搜索」：按关键词找类目，只要最相关的一个（每 5 条收 5 积分，要 1 条就是最低一档）
_XIYOU_CATEGORY_ARGS = {
    "country": "{marketplace}", "query": "{keyword}", "page": 1, "pageSize": 1,
    "cycleFilter": {"cycle": "monthly", "startDate": "{month_first}"},
}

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
        # 汇总里只有 average_price（美元）和 total_revenue；总销量要把各商品的子体月销量加起来（2026-12-10 实调）。
        # 搜索量不在 Niche 里，另调关键词分析补
        "home_market_metrics": [{
            "tool": "search_niche_by_keyword", "record": "data.summary",
            "args": {"phrase": "{keyword}", "marketplace": "{marketplace}"},
            "fields": {"avg_price": "average_price"},
            "totals": {"rows": "data.niche_products", "sum": {"total_sales": "child_monthly_sales"}},
            "also": [{
                "tool": "analyze_keywords", "record": "data.keywords[0]",
                "args": {"keywords": ["{keyword}"], "marketplace": "{marketplace}"},
                "fields": {"search_volume": "search_volume"},
            }],
        }],
        # 没有「市场销量走势」：Niche 只有当月数，没有历史；关键词销量历史（get_keywords_sales_history）
        # 是「这个词带来的销量」，量纲和类目总销量差一个数量级，不能接在同一条线上冒充。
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
        # 搜索量在关键词指标里；类目总销量在「类目搜索」里（按关键词找到最相关的那个类目，第一条，
        # 上个完结月的销量；2026-12-10 实调：一个品类词对上它的细分类目，取到当月销量）。每天记一次约 5 积分
        "home_market_metrics": [{
            "tool": "get_keyword_info", "record": "data.list[0]",
            "args": {"keywords": ["{keyword}"], "country": "{marketplace}"},
            "also": [{
                "tool": "search_market_insight_categories", "record": "data.list[0]",
                "args": _XIYOU_CATEGORY_ARGS,
                "fields": {"total_sales": "sales.value", "category_name": "categoryName.original",
                           "node_id": "categoryId",
                           "avg_price": {"path": "salesRevenue.value", "per": "sales.value"}},
            }],
        }],
        # 同一个类目的完整月度销量（35 个月），导入历史用它填「类目总销量」
        "home_market_sales_series": [{
            "tool": "search_market_insight_categories", "rows": "data.list[0].salesTrend.trends",
            "args": _XIYOU_CATEGORY_ARGS,
            "fields": {"day": "localDate", "value": "sales.value"},
            "complete": True,
        }],
    },
}


def host_of(url: str) -> str:
    return urlparse(str(url or "")).netloc.lower()


def candidates(url: str, cap_id: str) -> List[Dict[str, Any]]:
    """这个端点的这项能力有没有提示；没有返回 []。"""
    return list((PRESETS.get(host_of(url)) or {}).get(cap_id) or [])


#: 叠加到已存配置上的键（只加不改：用户 / 自动配置写下的映射优先）
_LAYERED = ("totals", "also")


def to_spec(hint: Dict[str, Any]) -> Dict[str, Any]:
    """提示条目 → provider 认的配置形状：行数据的映射叫 row_fields，单条记录的叫 fields。"""
    spec: Dict[str, Any] = {"tool": hint["tool"], "args": hint.get("args") or {}}
    if hint.get("rows"):
        spec["rows"] = hint["rows"]
        spec["row_fields"] = dict(hint.get("fields") or {})
    else:
        if hint.get("record"):
            spec["record"] = hint["record"]
        spec["fields"] = dict(hint.get("fields") or {})
    for key in _LAYERED:
        if hint.get(key):
            spec[key] = hint[key]
    return spec


def runtime_spec(url: str, cap_id: str, stored: Any) -> Any:
    """运行时这项能力用哪份配置（纯函数）。

    - 已存了：同一个工具的提示里有 totals / also、已存的没有 → 叠上去；提示里映射了、已存的没映射的字段也补上；
      已存的映射一个不改；
    - 没存：提示里标了 complete 的条目直接转成配置用；
    - 都没有：原样返回（None）。
    """
    hints = candidates(url, cap_id)
    if isinstance(stored, dict):
        same = next((h for h in hints if h.get("tool") == stored.get("tool")), None)
        if not same:
            return stored
        extra: Dict[str, Any] = {k: same[k] for k in _LAYERED if same.get(k) and k not in stored}
        slot = "row_fields" if same.get("rows") else "fields"
        have = stored.get(slot) if isinstance(stored.get(slot), dict) else {}
        more = {t: p for t, p in (same.get("fields") or {}).items() if t not in have}
        if more:
            extra[slot] = {**have, **more}
        return {**stored, **extra} if extra else stored
    complete = next((h for h in hints if h.get("complete")), None)
    return to_spec(complete) if complete else stored
