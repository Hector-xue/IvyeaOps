"""选品数据源：Helium 10（Black Box 商品库 + Magnet / 搜索量历史 + 评价分析）。

Helium 10 没有「类目报告」这一个接口，但商品库能按类目节点（数字 browse node）按子体月销量
从高到低拉出前 100 个商品 —— 类目报告里的 Top3 集中度、品牌份额、评论分档、新品分层本来就是从
Top100 算的，这里交给 :mod:`topn` 照同一套口径算（2026-12-10 实调：传数字节点就能取）。

做不到的如实说：
- 类目销量的历史走势：Helium 10 只有当月数，没有按月历史（季节性改看关键词搜索量历史，引擎会自动退回）；
- 1688 货源、专利：没有这两项。

字段口径（实调）：价格 / 销售额 / FBA 费是**美分**；``monthly_sales`` 是父体销量（同一父体的变体各算一遍
会翻倍），销量一律取 ``child_monthly_sales``；``age`` 是上架时间的 Unix 秒。每调一次工具扣 1 次额度。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.services.insight import keyword_source_helium10 as kh
from app.services.insight import keyword_source_mcp as km
from app.services.selection import parse, topn

LABEL = "Helium 10"
HOST = kh.HOST
TOP_N = 100
DISCOVER_ROWS = 200          # 机会池每页拉多少个商品来归并成细分类目（一页一次调用）
CALLS = {"market": 1, "keywords": 3, "voc_each": 1, "discover_page": 1}

#: 商品级筛选（直接交给商品库）。价格是美分
_PRODUCT_FILTERS = {"price_min": ("price_from", 100), "price_max": ("price_to", 100)}
#: 类目级筛选（Sorftime 口径是「类目」的指标）：先拉商品、归并成类目，再按这几项过滤
_CATEGORY_FILTERS = {
    "units_min": ("top100_units", "min"), "units_max": ("top100_units", "max"),
    "top3_max": ("top3_product_share", "max"), "amazon_max": ("amazon_share", "max"),
    "new_min": ("new3m_share", "min"), "reviews_max": ("avg_reviews", "max"),
}
_FIELDS = ["amazon_standard_identification_number", "title", "brand", "image_url", "price", "child_monthly_sales",
           "monthly_sales", "child_monthly_revenue", "reviews_rating", "review_count", "age", "fulfilled_by_amazon_fee",
           "variation_count", "number_of_sellers", "number_of_videos", "buy_box_seller", "subcategories"]


def configured() -> bool:
    return km.find_config(HOST) is not None


def cost_rules() -> Dict[str, int]:
    return {"base": CALLS["market"] + CALLS["keywords"], "voc_each": CALLS["voc_each"], "patents": 0,
            "discover_page": CALLS["discover_page"]}


def _cents(v: Any) -> Optional[float]:
    n = parse.num(v)
    return round(n / 100, 2) if n else None


def _date(ts: Any) -> str:
    n = parse.num(ts)
    if not n:
        return ""
    try:
        return datetime.fromtimestamp(n, tz=timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _leaf(subs: Any) -> Dict[str, Any]:
    """一个商品挂在几个类目下时取最细的那个：同一个商品在越细的类目里排名越靠前
    （实调：同一个商品在大类里第 219、在它的细分类目里第 7）。按第一个取会把它归进大类。"""
    rows = [s for s in subs or [] if isinstance(s, dict) and parse.text(s.get("node_id"))]
    if not rows:
        return {}
    return min(rows, key=lambda s: parse.num(s.get("subcategory_best_sellers_rank")) or float("inf"))


def product_rows(data: Any) -> List[Dict[str, Any]]:
    """商品库的行 → ``parse.products`` 的形状（另带 seller / node_id / node_name）。"""
    out = []
    for r in (data or {}).get("products") or []:
        if not isinstance(r, dict):
            continue
        asin = parse.text(r.get("amazon_standard_identification_number")).upper()
        if not asin:
            continue
        sub = _leaf(r.get("subcategories"))
        units = parse.num(r.get("child_monthly_sales"))
        out.append({
            "rank": len(out) + 1, "asin": asin, "title": parse.text(r.get("title")), "brand": parse.text(r.get("brand")),
            "image": parse.text(r.get("image_url")), "price": _cents(r.get("price")),
            "units": units if units is not None else parse.num(r.get("monthly_sales")),
            "child_units": units,
            "revenue": _cents(r.get("child_monthly_revenue")),
            "rating": parse.num(r.get("reviews_rating")), "reviews": parse.num(r.get("review_count")),
            "online_date": _date(r.get("age")), "fba_fee": _cents(r.get("fulfilled_by_amazon_fee")),
            "delivery": "", "variations": parse.num(r.get("variation_count")),
            "sellers": parse.num(r.get("number_of_sellers")), "a_plus": False,
            "video": bool(parse.num(r.get("number_of_videos"))), "badges": [],
            "seller": parse.text(r.get("buy_box_seller")),
            "node_id": parse.text(sub.get("node_id")), "node_name": parse.text(sub.get("node_name")),
        })
    return out


def _keep(c: Dict[str, Any], filters: Dict[str, float]) -> bool:
    for key, value in filters.items():
        rule = _CATEGORY_FILTERS.get(key)
        if not rule:
            continue
        got = c.get(rule[0])
        if got is None:
            return False
        if (rule[1] == "min" and got < value) or (rule[1] == "max" and got > value):
            return False
    return True


class Helium10Selection:
    """一次会话共用一个 MCP 连接。方法签名、返回形状与 ``source_sorftime.SorftimeSelection`` 一致。"""

    source = "helium10"

    def __init__(self, s: km.McpSession) -> None:
        self._s = s
        self._top: Dict[Tuple[str, str], Tuple[List[Dict[str, Any]], Optional[str]]] = {}
        self._names: Dict[str, str] = {}

    @classmethod
    @asynccontextmanager
    async def session(cls, options: Tuple[str, ...] = ()) -> AsyncIterator["Helium10Selection"]:
        async with km.open_session(HOST, LABEL, lambda _t, _p: 1, kh.unwrap) as s:
            yield cls(s)

    @property
    def calls(self) -> List[Dict[str, Any]]:
        return self._s.calls

    def spent(self) -> int:
        return self._s.spent()

    async def credit_left(self) -> Optional[int]:
        data, err = await self._s.call("get_mcp_usage_info", {})
        v = parse.num((data or {}).get("remaining")) if not err else None
        return int(v) if v is not None else None

    async def _products(self, filters: Dict[str, Any], site: str, limit: int) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data, err = await self._s.call("search_products", {
            "marketplace": site, "filters": filters, "sort_by": "-child_monthly_sales", "limit": limit,
            "fields": _FIELDS, "context": "product selection: top sellers"})
        return (product_rows(data) if data else []), err

    async def _top100(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        key = (node, site)
        if key not in self._top:
            rows, err = await self._products({"category": [node]}, site, TOP_N)
            self._top[key] = (rows, err)
            name = next((r["node_name"] for r in rows if r["node_id"] == node and r["node_name"]), "")
            if name:
                self._names[node] = name
        return self._top[key]

    # ── 机会池 ──
    async def discover(self, mode: str, query: str, site: str, filters: Dict[str, float],
                       pages: int = 1) -> Tuple[List[Dict[str, Any]], List[str]]:
        cond: Dict[str, Any] = {}
        for key, value in filters.items():
            if key in _PRODUCT_FILTERS:
                param, scale = _PRODUCT_FILTERS[key]
                cond[param] = int(round(value * scale))
        if mode == "name":
            cond["title_include_keyword"] = query
        elif mode == "top":
            cond["category"] = [query]
        rows, err = await self._products(cond, site, min(500, DISCOVER_ROWS * max(1, min(pages, 2))))
        if err:
            return [], [err]
        found = topn.group_candidates(rows)
        for c in found:
            self._names[c["node_id"]] = c["name"]
        kept = [c for c in found if _keep(c, filters)]
        note = (f"Helium 10 没有「类目列表」接口：这些细分市场是把销量前 {len(rows)} 的商品按所属类目归并出来的，"
                "表里的月销 / 集中度只算了搜到的这些商品；勾选后的深度评估会按类目重新拉 Top100")
        return kept, [note] if kept else []

    async def top_node_id(self, query: str, site: str) -> Tuple[str, Optional[str]]:
        return query.strip(), None             # 商品库的 category 直接认大类名

    async def resolve_asin(self, asin: str, site: str) -> Tuple[str, str, Optional[str]]:
        rows, err = await self._products({"identifiers": [asin]}, site, 1)
        if err:
            return "", "", err
        row = next((r for r in rows if r["node_id"]), None)
        if not row:
            return "", "", "Helium 10 商品库里这个 ASIN 没有细分类目"
        self._names[row["node_id"]] = row["node_name"]
        return row["node_id"], row["node_name"], None

    async def candidate_for(self, node: str, name: str, site: str) -> Optional[Dict[str, Any]]:
        rows, err = await self._top100(node, site)
        if err or not rows:
            return None
        got = topn.group_candidates([{**r, "node_id": node, "node_name": name or self._names.get(node, node)}
                                     for r in rows])
        return got[0] if got else None

    # ── 深度评估 ──
    async def market(self, node: str, site: str) -> Tuple[Dict[str, Any], List[str]]:
        rows, err = await self._top100(node, site)
        errs = [err] if err else []
        errs.append("Helium 10 没有类目销量的按月历史（只有当月数），类目趋势 / 同比这一项空着；季节性改看关键词搜索量历史")
        return {"report": topn.report(rows), "trend": [], "extended": topn.tiers(rows)}, errs

    async def competitors(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        return await self._top100(node, site)

    async def category_keywords(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        seed = self._names.get(node) or ""
        if not seed:
            return [], "Helium 10 没有按类目给关键词的接口，也没拿到类目名来拓词"
        data, err = await self._s.call("get_keywords_by_keyword", {"seed_keyword": seed, "marketplace": site,
                                                                   "limit": kh.EXTEND_LIMIT})
        rows = [{"keyword": r["keyword"], "keyword_cn": "", "kind": "", "search_volume": r["search_volume"],
                 "cpc": r["bid"], "click_conversion": None, "acos": None, "words": float(r["words"]),
                 "product_count": None, "peak_season": ""} for r in kh.extend_rows(data, site)]
        rows.sort(key=lambda k: k["search_volume"] or 0, reverse=True)
        return rows, err

    async def keyword(self, keyword: str, site: str) -> Tuple[Dict[str, Any], List[Tuple[str, float]], List[str]]:
        start = (date.today() - timedelta(days=760)).isoformat()
        (det, e1), (hist, e2) = await self._s.many([
            ("analyze_keywords", {"keywords": [keyword], "marketplace": site}),
            ("get_keywords_search_volume_history", {"keyword": keyword, "marketplace": site, "start_date": start,
                                                    "end_date": date.today().isoformat()})])
        row = next((r for r in (det or {}).get("keywords") or []
                    if isinstance(r, dict) and parse.text(r.get("phrase")).lower() == keyword.lower()), None) or {}
        detail = {"keyword": keyword, "keyword_cn": "", "search_volume": parse.num(row.get("search_volume")),
                  "weekly_rank": None, "cpc": kh._usd_bid(row, site), "cpc_range": "", "cpo": None, "acos": None,
                  "click_conversion": None, "search_conversion": None, "top3_click_share": None,
                  "top3_conversion_share": None, "peak_season": "", "top3_brands": []} if row else {}
        # 每周一个点，每个点是「截至这周的近 30 天搜索量」：同月几个点取平均就是这个月的月搜索量
        points = [(parse.text(p.get("date")), parse.num(p.get("search_volume")))
                  for p in (hist or {}).get("points") or [] if isinstance(p, dict)]
        return detail, topn.monthly(points, "mean"), [e for e in (e1, e2) if e]

    async def voc(self, asins: List[str], site: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        got = await self._s.many([("get_asin_review_analysis", {"asin": a, "marketplace": site}) for a in asins])
        out, errs = [], []
        for asin, (data, err) in zip(asins, got):
            if err:
                errs.append(err)
            topics = [{"topic": str(t["keyword"]).lower(), "mention": float(t["mention"] or 0),
                       "positive": float(t["positive"] or 0), "negative": float(t["negative"] or 0),
                       "content": str(t["content"])[:240]}
                      for t in kh.customers_say(data)["details"]] if data else []
            out.append({"asin": asin, "summary": "", "topics": topics})
        return out, errs
