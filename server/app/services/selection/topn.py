"""由一份「类目销量前 N 的商品」算出类目报告（纯函数，可单测）。

Sorftime 有现成的类目报告接口（Top3 集中度、品牌 / 卖家份额、评论分档、新品分层都算好了）；
Helium 10、西柚没有这一个接口，但都能按类目把销量前 100 的商品拉出来 —— 那几项本来就是
从 Top100 算的，这里照同一套口径自己算，交给引擎的形状和 ``parse.category_report`` /
``parse.extended_report`` 一样，SOP 打分不用分家。

商品行的形状 = ``parse.products`` 的输出，另可带 ``seller``（卖家名，算卖家份额 / 亚马逊自营占比用）。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: 评论数分档（上限含）。``sop.low_review_share`` 取上限 ≤300 的几档相加，所以 300 必须是一个分界
REVIEW_BANDS: Tuple[Tuple[str, Optional[float]], ...] = (
    ("0-50", 50), ("51-100", 100), ("101-300", 300), ("301-1000", 1000), ("1001-5000", 5000), ("5000+", None),
)

#: 新品分层：上架不满 N 个月
AGE_TIERS: Tuple[Tuple[str, int, Optional[int]], ...] = (
    ("new3m", 0, 3), ("new6m", 0, 6), ("new12m", 0, 12), ("old12m", 12, None),
)

#: 「亚马逊自营」的卖家名（各家写法不同，比对时不分大小写）
AMAZON_SELLERS = ("amazon", "amazon.com", "amazon.co.uk", "amazon.de", "amazon.ca")


def _units(p: Dict[str, Any]) -> float:
    return float(p.get("units") or 0)


def _revenue(p: Dict[str, Any]) -> Optional[float]:
    if p.get("revenue") is not None:
        return float(p["revenue"])
    if p.get("price") is not None and p.get("units") is not None:
        return float(p["price"]) * float(p["units"])
    return None


def _share(part: float, total: float) -> Optional[float]:
    return round(part / total * 100.0, 2) if total else None


def months_listed(online_date: str, today: Optional[date] = None) -> Optional[int]:
    """上架日期（YYYY-MM-DD 开头）→ 上架满几个月；读不出返回 None。"""
    try:
        d = datetime.strptime(str(online_date)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    t = today or date.today()
    return max(0, (t.year - d.year) * 12 + t.month - d.month - (1 if t.day < d.day else 0))


def _groups(products: Sequence[Dict[str, Any]], key: str, total: float) -> List[Dict[str, Any]]:
    """按品牌 / 卖家归并，按销量份额从大到小。"""
    acc: Dict[str, Dict[str, Any]] = {}
    for p in products:
        name = str(p.get(key) or "").strip()
        if not name:
            continue
        row = acc.setdefault(name.lower(), {"name": name, "products": 0.0, "units": 0.0, "new6m_products": 0.0})
        row["products"] += 1
        row["units"] += _units(p)
        age = months_listed(p.get("online_date") or "")
        if age is not None and age < 6:
            row["new6m_products"] += 1
    rows = [{**r, "share": _share(r["units"], total)} for r in acc.values()]
    rows.sort(key=lambda r: (r["share"] is None, -(r["share"] or 0)))
    return rows


def _top_share(rows: Sequence[Dict[str, Any]], n: int = 3) -> Optional[float]:
    shares = [r["share"] for r in rows[:n] if r.get("share") is not None]
    return round(sum(shares), 2) if shares else None


def _is_amazon(seller: Any) -> bool:
    return str(seller or "").strip().lower() in AMAZON_SELLERS


def report(products: Sequence[Dict[str, Any]], product_total: Optional[float] = None) -> Dict[str, Any]:
    """Top-N 商品 → 和 ``parse.category_report`` 同形状的报告。没有商品返回 {}。

    ``product_total`` = 类目里一共多少个商品（数据源给得出才填）。卖家份额 / 自营占比只在商品带了卖家名时算。
    """
    rows = [p for p in products if p.get("units") is not None]
    if not rows:
        return {}
    ranked = sorted(rows, key=_units, reverse=True)
    total = sum(_units(p) for p in ranked)
    revenues = [r for r in (_revenue(p) for p in ranked) if r is not None]
    prices = [float(p["price"]) for p in ranked if p.get("price")]
    has_seller = any(p.get("seller") for p in ranked)
    brands = _groups(ranked, "brand", total)
    sellers = _groups(ranked, "seller", total) if has_seller else []

    bands = []
    for label, upper in REVIEW_BANDS:
        lower = 0 if not bands else (REVIEW_BANDS[len(bands) - 1][1] or 0) + 1
        hit = [p for p in ranked if p.get("reviews") is not None
               and lower <= float(p["reviews"]) and (upper is None or float(p["reviews"]) <= upper)]
        bands.append({"range": label, "upper": float(upper) if upper is not None else None,
                      "products": float(len(hit)), "share": _share(sum(_units(p) for p in hit), total)})
    if not any(p.get("reviews") is not None for p in ranked):
        bands = []

    top_n = []
    for n in (3, 5, 10, 20, 50):
        if len(ranked) >= n:
            top_n.append({"n": float(n), "product": _share(sum(_units(p) for p in ranked[:n]), total),
                          "brand": _top_share(brands, n), "seller": _top_share(sellers, n) if sellers else None})

    return {
        "top100_units": round(total, 1),
        "top100_revenue": round(sum(revenues), 2) if revenues else None,
        "top3_product_share": _share(sum(_units(p) for p in ranked[:3]), total),
        "top3_brand_share": _top_share(brands),
        "top3_seller_share": _top_share(sellers) if sellers else None,
        "amazon_share": _share(sum(_units(p) for p in ranked if _is_amazon(p.get("seller"))), total)
        if has_seller else None,
        "avg_price": round(sum(prices) / len(prices), 2) if prices else None,
        "min_price": min(prices) if prices else None,
        "max_price": max(prices) if prices else None,
        "return_rate": None,
        "product_total": product_total,
        "avg_listing_days": _avg_days(ranked),
        "brands": brands,
        "sellers": sellers,
        "ratings_bands": bands,
        "stars_bands": [],
        "forecast": [],
        "top_n": top_n,
    }


def _avg_days(products: Iterable[Dict[str, Any]], today: Optional[date] = None) -> Optional[float]:
    t = today or date.today()
    days = []
    for p in products:
        try:
            days.append((t - datetime.strptime(str(p.get("online_date") or "")[:10], "%Y-%m-%d").date()).days)
        except ValueError:
            continue
    return round(sum(days) / len(days)) if days else None


def tiers(products: Sequence[Dict[str, Any]], today: Optional[date] = None) -> Dict[str, Any]:
    """Top-N 商品 → 和 ``parse.extended_report`` 同形状的新品分层（只覆盖这 N 个商品，不含长尾）。"""
    rows = [p for p in products if p.get("units") is not None]
    if not rows:
        return {}

    def tier(lo: int, hi: Optional[int]) -> Dict[str, Optional[float]]:
        hit = []
        for p in rows:
            age = months_listed(p.get("online_date") or "", today)
            if age is not None and age >= lo and (hi is None or age < hi):
                hit.append(p)
        revs = [r for r in (_revenue(p) for p in hit) if r is not None]
        return {"products": float(len(hit)), "units": sum(_units(p) for p in hit),
                "revenue": round(sum(revs), 2) if revs else None}

    ratings = [float(p["rating"]) for p in rows if p.get("rating") is not None]
    reviews = [float(p["reviews"]) for p in rows if p.get("reviews") is not None]
    prices = [float(p["price"]) for p in rows if p.get("price")]
    revs = [r for r in (_revenue(p) for p in rows) if r is not None]
    fba = [p for p in rows if str(p.get("delivery") or "").upper() == "FBA"]
    fbm = [p for p in rows if str(p.get("delivery") or "").upper() == "FBM"]
    out: Dict[str, Any] = {
        "products": float(len(rows)), "units": sum(_units(p) for p in rows),
        "revenue": round(sum(revs), 2) if revs else None,
        "avg_price": round(sum(prices) / len(prices), 2) if prices else None,
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "avg_reviews": round(sum(reviews) / len(reviews)) if reviews else None,
        "amazon": {"products": None, "units": None, "revenue": None},
        "fba": {"units": sum(_units(p) for p in fba) if fba else None, "products": float(len(fba)) if fba else None},
        "fbm": {"units": sum(_units(p) for p in fbm) if fbm else None, "products": float(len(fbm)) if fbm else None},
    }
    for key, lo, hi in AGE_TIERS:
        out[key] = tier(lo, hi)
    return out


def monthly(points: Iterable[Tuple[str, Optional[float]]], how: str = "mean",
            scale: float = 1.0) -> List[Tuple[str, float]]:
    """按日 / 周的点 → 按月（YYYY-MM）。how = mean（每周的「近 30 天量」取平均）/ last（取当月最后一个点）。

    当月还没过完的那个月也保留：引擎的同比 / 季节性自己会看点数够不够。"""
    buckets: Dict[str, List[float]] = {}
    for day, value in points:
        if value is None or not str(day)[:7].replace("-", "").isdigit() or len(str(day)) < 7:
            continue
        buckets.setdefault(str(day)[:7], []).append(float(value))
    out = []
    for month in sorted(buckets):
        vals = buckets[month]
        v = vals[-1] if how == "last" else sum(vals) / len(vals)
        out.append((month, round(v * scale, 1)))
    return out


def group_candidates(products: Sequence[Dict[str, Any]], node_key: str = "node_id",
                     name_key: str = "node_name") -> List[Dict[str, Any]]:
    """搜到的一批商品按所属细分类目归并成机会池的候选（指标只覆盖搜到的这些商品，不是整个类目）。"""
    acc: Dict[str, List[Dict[str, Any]]] = {}
    names: Dict[str, str] = {}
    for p in products:
        node = str(p.get(node_key) or "").strip()
        if not node:
            continue
        acc.setdefault(node, []).append(p)
        names.setdefault(node, str(p.get(name_key) or node))
    out = []
    for node, rows in acc.items():
        rep = report(rows)
        if not rep:
            continue
        reviews = [float(p["reviews"]) for p in rows if p.get("reviews") is not None]
        ratings = [float(p["rating"]) for p in rows if p.get("rating") is not None]
        ages = [months_listed(p.get("online_date") or "") for p in rows]
        fresh = [p for p, age in zip(rows, ages) if age is not None and age < 3]
        out.append({
            "node_id": node, "name": names[node], "sample": len(rows),
            "top100_units": rep["top100_units"], "top100_revenue": rep["top100_revenue"],
            "avg_price": rep["avg_price"],
            "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "avg_reviews": round(sum(reviews) / len(reviews)) if reviews else None,
            "peak_season": "",
            "top3_product_share": rep["top3_product_share"] if len(rows) > 3 else None,
            "top3_brand_share": rep["top3_brand_share"] if len(rows) > 3 else None,
            "top3_seller_share": rep["top3_seller_share"] if len(rows) > 3 else None,
            "new3m_share": _share(sum(_units(p) for p in fresh), rep["top100_units"]),
            "china_share": None,
            "amazon_share": rep["amazon_share"],
        })
    out.sort(key=lambda c: -(c["top100_units"] or 0))
    return out
