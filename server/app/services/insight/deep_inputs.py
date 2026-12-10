"""深度分析里能换数据源的两项（竞品反查、Listing 改写）的取数层。

报告怎么算、怎么摆在 deep.py，只认这里交出去的统一字段，不知道背后是哪家：

    competitor(...) → {"detail": {title, brand, price, monthly_sales_volume, star_rating, review_count,
                                  days_on_shelf, online_date}（没有的给 None）,
                       "rows": [metrics.traffic_rows 那套], "organic": [{keyword, kind, search_volume, pos}],
                       "errors": [...], "calls", "spent"}
    listing(...)    → {"items": {asin: {"detail", "content", "terms", "error"}}, "calls", "spent", "unreachable"}

取数器按数据源登记在 ``_COMPETITOR`` / ``_LISTING``：Sorftime 有自己更全的取法（月销、上架天数、核心词自然排名），
别的源一律走关键词数据源协议（keyword_sources.KeywordSession）—— 加一家 = 在 keyword_sources 登记一个适配器，
这里不用改。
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


# ── 登记 ────────────────────────────────────────────────────────────────────

_COMPETITOR: Dict[str, Callable[[str, str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _competitor_sorftime}
_LISTING: Dict[str, Callable[[Sequence[str], str, OnSpent], Awaitable[Dict[str, Any]]]] = {"sorftime": _listing_sorftime}

# 能跑这两项的数据源：关键词数据源协议里登记的每一家（协议给全了 product / own_terms / rival_terms）
SOURCES: Sequence[str] = tuple(keyword_sources.SOURCES)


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
