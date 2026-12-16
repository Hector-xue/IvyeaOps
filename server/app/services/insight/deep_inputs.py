"""深度分析里能换数据源的四项（竞品反查、Listing 改写、关键词竞争、流量异动）的取数层。
（评论聚类要评论原文，只有 Sorftime 给；卖家精灵的 review 能给，但 2026-12-15 账户没额度、字段核对不了，没接。）

报告怎么算、怎么摆在 deep.py，只认这里交出去的统一字段，不知道背后是哪家：

    competitor(...) → {"detail": {title, brand, price, monthly_sales_volume, star_rating, review_count,
                                  days_on_shelf, online_date}（没有的给 None）,
                       "rows": [metrics.traffic_rows 那套], "organic": [{keyword, kind, search_volume, pos}],
                       "errors": [...], "calls", "spent"}
    listing(...)    → {"items": {asin: {"detail", "content", "terms", "error"}}, "calls", "spent", "unreachable"}
    keyword_market(...) → {"detail", "trend", "ext", "serp"（Sorftime 原样，给 market._build_keyword）,
                           "norm": None | {"serp", "ext", "series", "conv"}（别家已经是统一字段）,
                           "terms": 自己 ASIN 的流量词（traffic_rows 那套）, "errors", "calls", "spent"}
    daily(...)      → {"detail": {title, brand}, "metric": {label, unit, what}, "series": [(日, 值)],
                       "organic" / "ad": [(日, 值)]（能拆自然 / 广告的才有）, "prices", "bsr": [{name, series}],
                       "terms", "errors", "calls", "spent"}

取数器按数据源登记在 ``_COMPETITOR`` / ``_LISTING`` / ``_KEYWORD`` / ``_DAILY``：Sorftime 有自己更全的取法（月销、上架天数、核心词自然排名），
别的源一律走关键词数据源协议（keyword_sources.KeywordSession）—— 加一家 = 在 keyword_sources 登记一个适配器，
这里不用改。关键词竞争 / 流量异动还要会话多两个能力（keyword_trend / asin_daily，适配器的 CAPS 声明），
没有的那家在页面上灰掉，原因写在 NO_CAP。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from app.services.insight import fetch, keyword_sources, metrics as M

OnSpent = Optional[Callable[[int], None]]

DETAIL_KEYS = ("title", "brand", "price", "monthly_sales_volume", "star_rating", "review_count",
               "days_on_shelf", "online_date")


class Unreachable(RuntimeError):
    """数据源整个连不上 / 查不到这个 ASIN：报告不成立，原因原样给用户。"""


# ── 竞品反查 ────────────────────────────────────────────────────────────────

async def _competitor_sorftime(asin: str, site: str, on_spent: OnSpent) -> Dict[str, Any]:
    a = {"asin": asin, "amz_site": site}
    async with fetch.Session.open(on_spent=on_spent) as s:
        (det, e1), (t1, e2), (t2, e3), (t3, e4), (org, e5) = await s.many([
            ("product_detail", a), ("product_traffic_terms", a), ("product_traffic_terms", {**a, "page": 2}),
            ("product_traffic_terms", {**a, "page": 3}), ("competitor_product_keywords", {"asin": asin, "keyword_support_site": site})])
        if not det:
            raise Unreachable(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        organic = [{"keyword": fetch.text(r.get("keyword")), "kind": fetch.text(r.get("keyword_category")),
                    "search_volume": fetch.val(r.get("monthly_search_volume")), "pos": M.position(r.get("exposure_position"))}
                   for r in fetch.lst(org) if fetch.text(r.get("keyword"))]
        d = fetch.rec(det)
        return {"detail": {k: d.get(k) for k in DETAIL_KEYS},
                "rows": M.traffic_rows((t1 or []) + (t2 or []) + (t3 or [])), "organic": organic,
                "errors": [x for x in (e2, e3, e4, e5) if x], "calls": list(s.calls), "spent": s.spent()}


async def _competitor_session(source: str, asin: str, site: str, on_spent: OnSpent) -> Dict[str, Any]:
    src = keyword_sources.get(source)
    async with src.open(on_spent=on_spent) as s:
        prod = await s.product(asin, site)
        terms = await s.rival_terms([asin], site)
        det, errs = prod.get("detail") or {}, prod.get("errors") or {}
        rows = terms.get(asin) or []
        if not det and not rows:
            raise Unreachable(s.unreachable(errs.get("detail")) or
                              f"{src.label} 查不到这个 ASIN（{(errs.get('detail') or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        return {"detail": {k: det.get(k) for k in DETAIL_KEYS}, "rows": rows, "organic": [],
                "errors": [x for x in (errs.get("detail"),) if x] + ([] if rows else [f"{src.label} 没有反查到流量词"]),
                "calls": list(s.calls), "spent": s.spent()}


# ── Listing 改写 ────────────────────────────────────────────────────────────

async def _listing_sorftime(asins: Sequence[str], site: str, on_spent: OnSpent) -> Dict[str, Any]:
    async with fetch.Session.open(on_spent=on_spent) as s:
        items: Dict[str, Dict[str, Any]] = {}
        for asin in asins:
            a = {"asin": asin, "amz_site": site}
            (det, e1), (content, e2), (terms, _e3) = await s.many([("product_detail", a), ("product_content", a), ("product_traffic_terms", a)])
            items[asin] = {"detail": fetch.rec(det), "content": fetch.rec(content), "terms": M.traffic_rows(terms),
                           "error": None if det and content else (e1 or e2 or "未返回数据")}
        return {"items": items, "calls": list(s.calls), "spent": s.spent(), "unreachable": s.unreachable()}


async def _listing_session(source: str, asins: Sequence[str], site: str, on_spent: OnSpent) -> Dict[str, Any]:
    src = keyword_sources.get(source)
    async with src.open(on_spent=on_spent) as s:
        items: Dict[str, Dict[str, Any]] = {}
        for asin in asins:
            prod = await s.product(asin, site)
            own = await s.own_terms(asin, site)
            det, content, errs = prod.get("detail") or {}, prod.get("content") or {}, prod.get("errors") or {}
            items[asin] = {"detail": det, "content": content, "terms": own.get("terms") or [],
                           "error": None if det and content else (errs.get("content") or errs.get("detail") or "未返回数据")}
        return {"items": items, "calls": list(s.calls), "spent": s.spent(), "unreachable": s.unreachable()}


# ── 关键词竞争 ──────────────────────────────────────────────────────────────

async def _keyword_sorftime(kw: str, site: str, mine: str, on_spent: OnSpent) -> Dict[str, Any]:
    k = {"keyword": kw, "keyword_support_site": site}
    async with fetch.Session.open(on_spent=on_spent) as s:
        # keyword_trend（5 点）：趋势信号要用「近 3 个月同比」，和市场调研同一个口径。原来省掉它、拿数据源的
        # 「12 个月复合增长」顶替，那其实是单月对单月（同一个词市场调研 2 个红灯、这里 3 个红灯）
        jobs_ = [("keyword_detail", k), ("keyword_search_results", k), ("keyword_extends", k), ("keyword_trend", k)]
        if mine:
            jobs_.append(("product_traffic_terms", {"asin": mine, "amz_site": site}))
        res = await s.many(jobs_)
        (detail, e1), (serp, e2), (ext, e3), (trend, e4) = res[:4]
        if not detail and not serp:
            raise Unreachable(s.unreachable(e1, e2) or f"Sorftime 没有这个词的数据（{(e1 or e2 or '未返回数据')[:160]}），换一个更常见的说法试试")
        return {"detail": detail, "trend": trend, "ext": ext, "serp": serp, "norm": None,
                "terms": M.traffic_rows(res[4][0]) if mine else [], "complete": bool(detail and serp),
                "errors": [x for x in (e1, e2, e3, e4) if x], "calls": list(s.calls), "spent": s.spent()}


async def _keyword_session(source: str, kw: str, site: str, mine: str, on_spent: OnSpent) -> Dict[str, Any]:
    src = keyword_sources.get(source)
    async with src.open(on_spent=on_spent) as s:
        got = await s.keyword(kw, site)
        trend = await s.keyword_trend(kw, site)
        own = await s.own_terms(mine, site) if mine else {"terms": [], "error": None}
        m = got.get("metrics") or {}
        if got.get("empty"):
            errs = [e for e in got.get("errors") or () if e]
            raise Unreachable(s.unreachable(*errs) or
                              f"{src.label} 没有这个词的数据（{(errs[0] if errs else '未返回数据')[:160]}），换一个更常见的说法试试")
        serp = got.get("serp") or []
        # 关键词报告读的是这几个规范字段名（沿用最早接的 Sorftime 的叫法）；首页统计由前 20 个商品算
        detail = {"monthly_search_volume": m.get("search_volume"), "cpc": m.get("bid"),
                  "search_result_product_stats": M.serp_stats(serp)}
        errors = [e for e in (*(got.get("errors") or ()), trend.get("error"), own.get("error")) if e]
        return {"detail": detail, "trend": None, "ext": None, "serp": None,
                "norm": {"serp": serp, "ext": got.get("extends") or [], "series": trend.get("series") or [],
                         "conv": m.get("click_conversion")},
                "terms": own.get("terms") or [], "complete": bool(m and serp),
                "errors": errors, "calls": list(s.calls), "spent": s.spent()}


# ── 流量异动 ────────────────────────────────────────────────────────────────

async def _daily_sorftime(asin: str, site: str, on_spent: OnSpent) -> Dict[str, Any]:
    a = {"asin": asin, "amz_site": site}
    daily = {**a, "period": "Daily"}
    async with fetch.Session.open(on_spent=on_spent) as s:
        (det, e1), (units, e2), (price, e3), (bsr, e4), (terms, e5) = await s.many([
            ("product_detail", a), ("product_trend", {**daily, "type": "DailySalesVolume"}),
            ("product_trend", {**daily, "type": "Price"}), ("product_trend", {**daily, "type": "BsrRank"}),
            ("product_traffic_terms", a)])
        if not det:
            raise Unreachable(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        d = fetch.rec(det)
        return {"detail": {"title": fetch.text(d.get("title")), "brand": fetch.text(d.get("brand"))},
                "metric": {"label": "销量", "unit": "件", "what": "数据源给的是每天当天的销量（不是近 30 天累计）"},
                "series": fetch.series(fetch.rec(units).get("data")), "organic": [], "ad": [],
                "prices": fetch.series(fetch.rec(price).get("data")), "bsr": M.bsr_daily(fetch.rec(bsr).get("data")),
                "terms": M.traffic_rows(terms), "terms_growth": True,
                "errors": [x for x in (e2, e3, e4, e5) if x], "calls": list(s.calls), "spent": s.spent()}


async def _daily_session(source: str, asin: str, site: str, on_spent: OnSpent) -> Dict[str, Any]:
    src = keyword_sources.get(source)
    async with src.open(on_spent=on_spent) as s:
        prod = await s.product(asin, site)
        got = await s.asin_daily(asin, site)
        own = await s.own_terms(asin, site)
        det = prod.get("detail") or {}
        if not det and not got.get("series"):
            errs = [e for e in ((prod.get("errors") or {}).get("detail"), got.get("error")) if e]
            raise Unreachable(s.unreachable(*errs) or
                              f"{src.label} 查不到这个 ASIN（{(errs[0] if errs else '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        return {"detail": {"title": det.get("title") or "", "brand": det.get("brand") or ""},
                "metric": got["metric"], "series": got.get("series") or [], "organic": got.get("organic") or [],
                "ad": got.get("ad") or [], "prices": got.get("prices") or [], "bsr": got.get("bsr") or [],
                "terms": own.get("terms") or [], "terms_growth": False,
                "errors": list(got.get("errors") or []) + [x for x in (own.get("error"),) if x],
                "calls": list(s.calls), "spent": s.spent()}


# ── 登记 ────────────────────────────────────────────────────────────────────

_COMPETITOR: Dict[str, Callable[[str, str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _competitor_sorftime}
_LISTING: Dict[str, Callable[[Sequence[str], str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _listing_sorftime}

_KEYWORD: Dict[str, Callable[[str, str, str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _keyword_sorftime}
_DAILY: Dict[str, Callable[[str, str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _daily_sorftime}

# 能跑竞品反查 / Listing 改写的：关键词数据源协议里登记的每一家（协议给全了 product / own_terms / rival_terms）
SOURCES: Sequence[str] = tuple(keyword_sources.SOURCES)
# 关键词竞争要词的月搜索量走势（keyword_trend），流量异动要 ASIN 按天的数据（asin_daily）
KEYWORD_SOURCES: Sequence[str] = tuple(dict.fromkeys([*_KEYWORD, *keyword_sources.with_cap("keyword_trend")]))
DAILY_SOURCES: Sequence[str] = tuple(dict.fromkeys([*_DAILY, *keyword_sources.with_cap("asin_daily")]))
# 不会的那家为什么不会（页面上灰掉时写）
NO_CAP = {
    "deep_traffic": {"helium10": "要竞品按天的销量或流量：Helium 10 只有 BSR 和价格历史，没有"},
}


async def keyword_market(source: str, kw: str, site: str, mine: str = "", on_spent: OnSpent = None) -> Dict[str, Any]:
    own = _KEYWORD.get(source)
    return await (own(kw, site, mine, on_spent) if own else _keyword_session(source, kw, site, mine, on_spent))


async def daily(source: str, asin: str, site: str, on_spent: OnSpent = None) -> Dict[str, Any]:
    own = _DAILY.get(source)
    return await (own(asin, site, on_spent) if own else _daily_session(source, asin, site, on_spent))


def estimate_keyword(source: str, with_asin: bool) -> int:
    if source in _KEYWORD:
        return fetch.cost_of(["keyword_detail", "keyword_search_results", "keyword_extends", "keyword_trend"]
                             + (["product_traffic_terms"] if with_asin else []))
    src = keyword_sources.get(source)
    return src.estimate("keyword", 0, 0) + src.estimate_trend() + (src.estimate_asin(0, 1) if with_asin else 0)


def estimate_daily(source: str) -> int:
    if source in _DAILY:
        return fetch.cost_of(["product_detail", "product_traffic_terms"] + ["product_trend"] * 3)
    src = keyword_sources.get(source)
    return src.estimate_asin(1, 1) + src.estimate_daily()


async def competitor(source: str, asin: str, site: str, on_spent: OnSpent = None) -> Dict[str, Any]:
    own = _COMPETITOR.get(source)
    return await (own(asin, site, on_spent) if own else _competitor_session(source, asin, site, on_spent))


async def listing(source: str, asins: Sequence[str], site: str, on_spent: OnSpent = None) -> Dict[str, Any]:
    own = _LISTING.get(source)
    return await (own(asins, site, on_spent) if own else _listing_session(source, asins, site, on_spent))


def estimate_competitor(source: str) -> int:
    if source in _COMPETITOR:
        return fetch.cost_of(["product_detail"] + ["product_traffic_terms"] * 3 + ["competitor_product_keywords"])
    return keyword_sources.get(source).estimate_asin(1, 1)


def estimate_listing(source: str, n: int) -> int:
    if source in _LISTING:
        return fetch.cost_of(["product_detail", "product_content", "product_traffic_terms"]) * n
    return keyword_sources.get(source).estimate_asin(n, n)


def errors_of(items: Dict[str, Dict[str, Any]]) -> List[str]:
    return [f"{a} 没取到" for a, g in items.items() if g.get("error")]
