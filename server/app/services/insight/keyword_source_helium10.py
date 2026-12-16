"""关键词策略的 Helium 10 适配器（走用户已接入的 Helium 10 官方 MCP，登录授权）。

字段契约 2026-12-09 实调核对（样本落在开发机，不进仓库）：
  · 外层一律 ``{"data": …, "error": null}``；error 非空 = 对方报错（如 ASIN 和站点对不上）。
  · get_keywords_by_asin（Cerebro）/ get_keywords_by_keyword（Magnet）→ data.keywords[]：
    phrase、search_volume（月）、suggested_bid_usd（**美元**，非美元站点不用）、organic_rank / organic_page、
    sponsored_rank / sponsored_page（只有出现过广告位时才有）。没有点击转化率、没有 12 / 3 个月增长率。
  · analyze_keywords → data.keywords[]，**顺序不保证**，按 phrase 对。
  · search_niche_by_keyword → data.niche_products[]：price 是**美分**（9999 = $99.99）、
    child_monthly_sales / monthly_sales、organic_rank、brand、reviews_rating、review_count。
  · get_listing_details → data.seed_data：title、price（美元，不是美分）、review_count、reviews_rating、
    category_title；**没有品牌**（品牌由页面上「品牌」一栏补，或留空）。
  · retrieve_listing_by_asin → data：product_name、bullet_points[]、item_highlight。
  · get_asin_review_analysis → data.topics_mentions.topics.{positiveTopics, negativeTopics}[]：
    topic、asinMetrics.numberOfMentions、reviewSnippets[]。
  · get_keywords_search_volume_history（2026-12-15 实调）→ data.points[]：date（周六）、search_volume
    （**截至那天的近 30 天搜索量**，不是周量）；start_date / end_date 要成对给、最远 3 年。
  · 每次成功调用扣一次 MCP 额度（官方说明），所以花费按「次」记。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple

from app.services.insight import common as C, fetch, metrics as M
from app.services.insight.keyword_source_mcp import McpSession, find_config, open_session

HOST = "mcp.helium10.com"
TERMS_LIMIT = 150        # 和 Sorftime 两页流量词的量级相当
# Cerebro 回的行**不按搜索量排**（2026-12-15 实调：前几行月搜索几十到几百，主词 silicone baking mat 不在前 150）。
# 一次多取（仍是 1 次额度，≤1000 行内联返回），再按搜索量留前 TERMS_LIMIT 个
TERMS_FETCH = 1000
EXTEND_LIMIT = 100
SERP_LIMIT = 20


def unwrap(payload: Any) -> Tuple[Any, Optional[str]]:
    if not isinstance(payload, dict):
        return None, f"返回的不是数据：{str(payload)[:120]}"
    err = payload.get("error")
    if err:
        msg = err.get("message") if isinstance(err, dict) else err
        return None, str(msg)[:200]
    return payload.get("data"), None


def _usd_bid(r: Dict[str, Any], site: str) -> Optional[float]:
    """建议出价只给了美元：非美元站点不拿来当本币出价（宁可空着，也不把美元当欧元写进批量表）。"""
    if C.currency(site) != "USD":
        return None
    v = fetch.val(r.get("suggested_bid_usd"))
    return v if v and v > 0 else None


def _pos(rank: Any, page: Any) -> Optional[Dict[str, Any]]:
    r, p = fetch.val(rank), fetch.val(page)
    if not r or not p:
        return None
    return {"page": int(p), "pos": int(r), "of": None}


def term_rows(data: Any, site: str) -> List[Dict[str, Any]]:
    """Cerebro 反查 → 和 metrics.traffic_rows 同一套字段。"""
    out = []
    for r in (data or {}).get("keywords") or []:
        kw = fetch.text(r.get("phrase")) if isinstance(r, dict) else ""
        if not kw:
            continue
        out.append({"keyword": kw, "kind": "", "search_volume": fetch.val(r.get("search_volume")),
                    "bid": _usd_bid(r, site), "bid_range": "",
                    "organic": _pos(r.get("organic_rank"), r.get("organic_page")),
                    "ad": _pos(r.get("sponsored_rank"), r.get("sponsored_page")),
                    "organic_time": "", "ad_time": "", "growth_12m": None, "growth_3m": None,
                    "click_conversion": None, "acos": None})
    return out


def top_terms(rows: List[Dict[str, Any]], n: int = TERMS_LIMIT) -> List[Dict[str, Any]]:
    """按月搜索量从大到小留前 n 个（没有搜索量的排最后）。"""
    return sorted(rows, key=lambda r: r.get("search_volume") or 0, reverse=True)[:n]


def extend_rows(data: Any, site: str) -> List[Dict[str, Any]]:
    """Magnet 拓展 → 和 metrics.extend_rows 同一套字段。"""
    out = []
    for r in (data or {}).get("keywords") or []:
        kw = fetch.text(r.get("phrase")) if isinstance(r, dict) else ""
        if not kw:
            continue
        out.append({"keyword": kw, "kind": "", "words": len(kw.split()),
                    "search_volume": fetch.val(r.get("search_volume")), "bid": _usd_bid(r, site),
                    "click_conversion": None, "acos": None, "growth_12m": None, "growth_3m": None, "peak": []})
    return out


def serp_rows(data: Any) -> List[Dict[str, Any]]:
    """细分市场里有自然排名的商品，按自然位排 → 和 metrics.search_rows 同一套字段。"""
    prods = [r for r in (data or {}).get("niche_products") or [] if isinstance(r, dict)
             and fetch.text(r.get("amazon_standard_identification_number")) and fetch.val(r.get("organic_rank"))]
    prods.sort(key=lambda r: fetch.val(r.get("organic_rank")) or 9999)
    prods = prods[:SERP_LIMIT]
    units = [fetch.val(r.get("child_monthly_sales")) if fetch.val(r.get("child_monthly_sales")) is not None
             else fetch.val(r.get("monthly_sales")) for r in prods]
    total = sum(u or 0 for u in units)
    out = []
    for i, (r, u) in enumerate(zip(prods, units)):
        cents = fetch.val(r.get("price"))
        out.append({"rank": i + 1, "asin": fetch.text(r.get("amazon_standard_identification_number")).upper(),
                    "title": fetch.text(r.get("title")), "brand": fetch.text(r.get("brand")),
                    "seller": fetch.text(r.get("buy_box_seller")),
                    "price": round(cents / 100, 2) if cents else None, "units": u,
                    "share": round((u or 0) / total * 100, 2) if total and u is not None else None,
                    "rating": fetch.val(r.get("reviews_rating")), "reviews": fetch.val(r.get("review_count"))})
    return out


def customers_say(data: Any) -> Dict[str, Any]:
    """评价主题 → product_profile.customer_themes 认的 {details: [{keyword, mention, positive, negative, content}]}。"""
    topics = (((data or {}).get("topics_mentions") or {}).get("topics") or {})
    details = []
    for side, key in (("positive", "positiveTopics"), ("negative", "negativeTopics")):
        for t in topics.get(key) or []:
            if not isinstance(t, dict) or not t.get("topic"):
                continue
            n = fetch.val(((t.get("asinMetrics") or {}).get("numberOfMentions")))
            n = int(n) if n is not None else None
            details.append({"keyword": str(t["topic"]), "mention": n,
                            "positive": n if side == "positive" else 0, "negative": n if side == "negative" else 0,
                            "content": "；".join(str(x) for x in (t.get("reviewSnippets") or [])[:3])})
    return {"details": details}


class Helium10Session:
    def __init__(self, s: McpSession) -> None:
        self._s = s

    @property
    def calls(self) -> List[Dict[str, Any]]:
        return self._s.calls

    def spent(self) -> int:
        return self._s.spent()

    def unreachable(self, *errors: Optional[str]) -> Optional[str]:
        return self._s.unreachable(*errors)

    async def product(self, asin: str, site: str) -> Dict[str, Any]:
        (det, e1), (lst, e2), (rev, e3) = await self._s.many([
            ("get_listing_details", {"main_asin": asin, "marketplace": site}),
            ("retrieve_listing_by_asin", {"asin": asin, "marketplace": site}),
            ("get_asin_review_analysis", {"asin": asin, "marketplace": site})])
        seed = (det or {}).get("seed_data") or {}
        detail = {"title": fetch.text(seed.get("title")), "brand": "", "price": fetch.val(seed.get("price")),
                  "review_count": fetch.val(seed.get("review_count")),
                  "star_rating": fetch.val(seed.get("reviews_rating"))} if seed else {}
        lst = lst or {}
        bullets = [str(b) for b in lst.get("bullet_points") or [] if str(b).strip()]
        if lst.get("item_highlight"):
            bullets.append(str(lst["item_highlight"]))
        content = {"title": fetch.text(lst.get("product_name")), "description": "\n".join(bullets)} if lst else {}
        if not detail and content.get("title"):          # 详情挂了但 Listing 原文在：至少有标题
            detail, e1 = {"title": content["title"]}, None
        return {"detail": detail, "content": content, "customers_say": customers_say(rev),
                "category": fetch.text(seed.get("category_title")),
                "errors": {"detail": e1, "content": e2, "customers_say": e3}}

    async def own_terms(self, asin: str, site: str) -> Dict[str, Any]:
        data, err = await self._s.call("get_keywords_by_asin", {"asin": asin, "marketplace": site, "limit": TERMS_FETCH})
        return {"terms": top_terms(term_rows(data, site)), "core": [], "error": err}

    async def keyword(self, kw: str, site: str) -> Dict[str, Any]:
        (det, e1), (ext, e2), (niche, e3) = await self._s.many([
            ("analyze_keywords", {"keywords": [kw], "marketplace": site}),
            ("get_keywords_by_keyword", {"seed_keyword": kw, "marketplace": site, "limit": EXTEND_LIMIT}),
            ("search_niche_by_keyword", {"phrase": kw, "marketplace": site})])
        row = next((r for r in (det or {}).get("keywords") or []
                    if isinstance(r, dict) and fetch.text(r.get("phrase")).lower() == kw.lower()), None)
        extends, serp = extend_rows(ext, site), serp_rows(niche)
        return {"metrics": {"search_volume": fetch.val(row.get("search_volume")), "bid": _usd_bid(row, site),
                            "click_conversion": None} if row else None,
                "extends": extends, "serp": serp, "errors": (e1, e2, e3),
                "empty": row is None and not extends and not serp}

    async def keyword_trend(self, kw: str, site: str) -> Dict[str, Any]:
        """月搜索量走势（深度分析 · 关键词竞争）：近 2 年多，够算「近 3 个月同比」。一个月里几个点取平均。"""
        end = date.today()
        data, err = await self._s.call("get_keywords_search_volume_history", {
            "marketplace": site, "keyword": kw, "start_date": (end - timedelta(days=800)).isoformat(), "end_date": end.isoformat()})
        pts = [(fetch.text(p.get("date")), fetch.val(p.get("search_volume")))
               for p in (data or {}).get("points") or [] if isinstance(p, dict)]
        return {"series": M.monthly_mean(pts), "error": err}

    async def rival_terms(self, asins: Sequence[str], site: str) -> Dict[str, List[Dict[str, Any]]]:
        got = await self._s.many([("get_keywords_by_asin", {"asin": a, "marketplace": site, "limit": TERMS_FETCH})
                                  for a in asins])
        return {a: top_terms(term_rows(data, site)) for a, (data, _err) in zip(asins, got)}

    async def extends(self, seeds: Sequence[str], site: str) -> List[Dict[str, Any]]:
        got = await self._s.many([("get_keywords_by_keyword", {"seed_keyword": sd, "marketplace": site,
                                                               "limit": EXTEND_LIMIT}) for sd in seeds])
        return [r for data, _err in got for r in extend_rows(data, site)]


class Helium10Source:
    id = "helium10"
    host = HOST
    label = "Helium 10"
    unit = "次额度"
    CALLS_PRODUCT = 3 + 1      # 详情 + Listing 原文 + 评价主题 + 反查本品
    CALLS_KEYWORD = 3          # 词指标 + 拓展词 + 首页商品
    CALLS_TREND = 1
    # 深度分析里除了 product / own_terms / keyword 还能做的（deep_inputs 按这个登记能跑哪几项）
    CAPS = frozenset({"keyword_trend"})

    def ready(self) -> Tuple[bool, str]:
        return (True, "") if find_config(HOST) else (False, "到「系统配置 → 数据源」添加 Helium 10（登录授权）")

    def estimate(self, mode: str, rivals: int, seeds: int) -> int:
        return self.CALLS_KEYWORD + rivals + seeds + (self.CALLS_PRODUCT if mode == "asin" else 0)

    def estimate_asin(self, products: int, terms: int) -> int:
        return 3 * products + terms             # product() 三次调用，own_terms() 一次

    def estimate_trend(self) -> int:
        return self.CALLS_TREND

    @asynccontextmanager
    async def open(self, on_spent: Optional[Callable[[int], None]] = None) -> AsyncIterator[Helium10Session]:
        async with open_session(HOST, self.label, lambda _tool, _payload: 1, unwrap, on_spent) as s:
            yield Helium10Session(s)
