"""把 Sorftime 的原始返回拆成选品用的统一字段。

只认 2026-12-02 实测过的字段（样本见 tests/fixtures/selection/）。规则：

- 百分比一律保留为**百分数**（"23.69%" → 23.69），不转成 0~1，和 Sorftime 的筛选参数同一口径。
- 文档里写了「Value -1: no data」的字段，-1 视为没数据（``val``）；增长率这类负数是真实值，用 ``num``。
- 0 是真实值（自营占比 0%、新品 0 个），绝不能当成「没填」。
- 金额是**站点本地币种**：文档里写的 USD 只对美国站成立，英国站实测 FBA 费 1.71 是英镑。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from datetime import date

from app.services.sorftime_service import rows as _rows, record as _record, unwrap as _unwrap


def num(value: Any) -> Optional[float]:
    """数字或百分比文本 → float；拿不出来是 None。0 照样返回 0.0。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "").replace("$", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def val(value: Any) -> Optional[float]:
    """同 ``num``，但 -1 视为「这一期没数据」（Sorftime 的约定）。"""
    out = num(value)
    return None if out is not None and out == -1 else out


def sale_price(value: Any) -> Optional[float]:
    """售价：-1 和 0 都是「没有价格」（缺货 / 下架时数据源给 0），不能当真实的 0 去算均价、画价格带。"""
    out = val(value)
    return out if out is not None and out > 0 else None


def text(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


# ── 机会池（三种入口返回同一种行）─────────────────────────────────────────────

def candidate(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """category_search_from_product_name / _from_top_node / search_categories_broadly 的一行。"""
    node = text(row.get("node_id"))
    if not node:
        return None
    peak = text(row.get("peak_season"))
    return {
        "node_id": node,
        "name": text(row.get("category_name")) or node,
        "top100_units": val(row.get("top100_monthly_sales_volume")),
        "top100_revenue": val(row.get("top100_monthly_sales_amount")),
        "avg_price": val(row.get("average_price")),
        "avg_rating": val(row.get("average_star_rating")),
        "avg_reviews": val(row.get("average_review_count")),
        "peak_season": "" if peak in ("均衡", "") else peak,
        "top3_product_share": num(row.get("top3_product_sales_share")),
        "top3_brand_share": num(row.get("top3_brand_sales_share")),
        "top3_seller_share": num(row.get("top3_seller_sales_share")),
        "new3m_share": num(row.get("new_product_3m_sales_share")),
        "china_share": num(row.get("china_seller_share")),
        "amazon_share": num(row.get("amazon_owned_sales_share")),
    }


def candidates(payload: Any) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for row in _rows(payload):
        c = candidate(row)
        if c and c["node_id"] not in seen:
            seen.add(c["node_id"])
            out.append(c)
    return out


# ── 市场体检 ─────────────────────────────────────────────────────────────────

def _share_list(items: Any, label_key: str) -> List[Dict[str, Any]]:
    out = []
    for it in items or []:
        if isinstance(it, dict):
            out.append({
                "name": text(it.get(label_key)),
                "products": num(it.get("product_count")),
                "units": val(it.get("monthly_sales_volume")),
                "share": num(it.get("monthly_sales_share")),
                "new6m_products": num(it.get("new_product_count_6m")),
            })
    # 数据源给的顺序不按份额（实测 11.1% 排在 6.7% 后面），截前 N 之前必须先排
    out.sort(key=lambda r: (r["share"] is None, -(r["share"] or 0)))
    return out


def _range_upper(label: str) -> Optional[float]:
    """"201-250" → 250；"5000+" → None（开区间）。"""
    m = re.match(r"^\s*([\d.]+)\s*-\s*([\d.]+)\s*$", label or "")
    return float(m.group(2)) if m else None


def category_report(payload: Any) -> Dict[str, Any]:
    d = _record(payload)
    if not d:
        return {}
    price = d.get("category_products_price") or []
    price = list(price) + [None] * (6 - len(price)) if isinstance(price, list) else [None] * 6
    ratings = [
        {"range": text(it.get("star_range")), "upper": _range_upper(text(it.get("star_range"))),
         "products": num(it.get("product_count")), "share": num(it.get("monthly_sales_share"))}
        for it in (d.get("ratings_list") or []) if isinstance(it, dict)
    ]
    stars = [
        {"range": text(it.get("star_range")), "products": num(it.get("product_count")),
         "share": num(it.get("monthly_sales_share"))}
        for it in (d.get("stars_list") or []) if isinstance(it, dict)
    ]
    forecast = d.get("sales_volume_change_rate_forecast") or []
    fc = []
    if isinstance(forecast, list):
        for i in range(0, len(forecast) - 1, 2):
            fc.append({"month": text(forecast[i]), "change": num(forecast[i + 1])})
    top_n = []
    for it in d.get("top_n_sales_volume_share") or []:
        if isinstance(it, dict):
            top_n.append({"n": num(it.get("sample_count")), "product": num(it.get("product_sales_volume_share")),
                          "brand": num(it.get("brand_sales_volume_share")),
                          "seller": num(it.get("seller_sales_volume_share"))})
    return {
        "top100_units": val(d.get("top100_monthly_sales_volume")),
        "top100_revenue": val(d.get("top100_monthly_sales_amount")),
        "top3_product_share": num(d.get("top3_product_sales_volume_share")),
        "top3_brand_share": num(d.get("top3_brand_sales_volume_share")),
        "top3_seller_share": num(d.get("top3_seller_sales_volume_share")),
        "amazon_share": num(d.get("amazon_owned_sales_volume_share")),
        "avg_price": val(price[0]), "min_price": val(price[1]), "max_price": val(price[2]),
        "return_rate": num(d.get("return_rate")),
        "product_total": num(d.get("category_product_number")),
        "avg_listing_days": num(d.get("avg_listing_days")),
        "brands": _share_list(d.get("brands_list"), "brand"),
        "sellers": _share_list(d.get("sellers_list"), "seller"),
        "ratings_bands": ratings,
        "stars_bands": stars,
        "forecast": fc,
        "top_n": top_n,
    }


def extended_report(payload: Any) -> Dict[str, Any]:
    """category_products_extended_report：Top100 + 月销>10 的长尾，按周快照。"""
    d = _record(payload)
    if not d:
        return {}

    def tier(key: str) -> Dict[str, Optional[float]]:
        t = d.get(key) if isinstance(d.get(key), dict) else {}
        return {"products": num(t.get("product_count")), "units": val(t.get("monthly_sales_volume")),
                "revenue": val(t.get("monthly_sales_amount"))}

    delivery = d.get("delivery") if isinstance(d.get("delivery"), dict) else {}
    return {
        "products": num(d.get("product_count")),
        "units": val(d.get("monthly_sales_volume")),
        "revenue": val(d.get("monthly_sales_amount")),
        "avg_price": val(d.get("avg_price")),
        "avg_rating": val(d.get("avg_rating")),
        "avg_reviews": val(d.get("avg_rating_count")),
        "new3m": tier("new_listings_3m"),
        "new6m": tier("new_listings_6m"),
        "new12m": tier("new_listings_12m"),
        "old12m": tier("old_listings_12m_plus"),
        "amazon": tier("amazon_owned"),
        "fba": {"units": val((delivery.get("fba") or {}).get("monthly_sales_volume")),
                "products": num((delivery.get("fba") or {}).get("product_count"))},
        "fbm": {"units": val((delivery.get("fbm") or {}).get("monthly_sales_volume")),
                "products": num((delivery.get("fbm") or {}).get("product_count"))},
    }


def category_trend(payload: Any, today: Optional[date] = None) -> List[Tuple[str, float]]:
    """类目 Top100 月销走势 → [("2024-12", 306590.0), …]，按月份排序，**去掉还没过完的当月**。

    Sorftime 返回过两种形状（2026-12 发现它悄悄换了，自己的 doc 还写着旧的「yyyyMM=N」）：
      · 旧：["2024-12=306590", …]（也认 "202412=306590"）
      · 新：扁平数组 [202412, 113552, 202501, 46626, …]（数字或字符串，月份和值交替）
    当月只有半个月的量（12/16 取到的 12 月是去年同月的四成），留着会把「最近 3 个月同比」算低一大截。
    """
    data = _unwrap(payload)
    if not isinstance(data, list):
        return []
    out: List[Tuple[str, float]] = []
    if any("=" in str(x) for x in data):
        for item in data:
            m = re.match(r"^\s*(\d{4})-?(\d{2})\s*=\s*(-?[\d.]+)\s*$", str(item))
            if m:
                v = float(m.group(3))
                if v >= 0:
                    out.append((f"{m.group(1)}-{m.group(2)}", v))
    else:
        out = flat_month_series(data)
    cur = (today or date.today()).strftime("%Y-%m")
    return sorted(x for x in out if x[0] < cur)


def flat_month_series(flat: Any) -> List[Tuple[str, float]]:
    """keyword_trend / category_keywords 的扁平数组 ["202103", "29857", …] → [("2021-03", 29857.0), …]。"""
    out: List[Tuple[str, float]] = []
    if not isinstance(flat, list):
        return out
    for i in range(0, len(flat) - 1, 2):
        key, value = str(flat[i]).strip(), num(flat[i + 1])
        if re.fullmatch(r"\d{6}", key) and value is not None and value >= 0:
            out.append((f"{key[:4]}-{key[4:]}", value))
    return sorted(out)


# ── 关键词 ───────────────────────────────────────────────────────────────────

def keyword_detail(payload: Any) -> Dict[str, Any]:
    d = _record(payload)
    if not d:
        return {}
    return {
        "keyword": text(d.get("keyword")),
        "keyword_cn": text(d.get("keyword_cn_name")),
        "search_volume": val(d.get("monthly_search_volume")),
        "weekly_rank": val(d.get("weekly_search_rank")),
        "cpc": val(d.get("cpc")),
        "cpc_range": text(d.get("cpc_range")),
        "cpo": val(d.get("cpo")),                                  # 每单广告成本，仅美国站
        "acos": val(d.get("theoretical_acos_90d")),                # 理论 ACoS（%），仅美国站
        "click_conversion": val(d.get("click_conversion_rate_90d")),
        "search_conversion": val(d.get("search_conversion_rate_90d")),
        "top3_click_share": num(d.get("share_click_rate")),
        "top3_conversion_share": num(d.get("share_conversion_rate")),
        "peak_season": text(d.get("peak_season")),
        "top3_brands": [text(x) for x in (d.get("top3_brand") or []) if text(x)],
    }


def keyword_trend(payload: Any) -> List[Tuple[str, float]]:
    return flat_month_series(_record(payload).get("search_volume_trend"))


def category_keywords(payload: Any) -> List[Dict[str, Any]]:
    out = []
    for r in _rows(payload):
        kw = text(r.get("keyword"))
        if not kw:
            continue
        out.append({
            "keyword": kw,
            "keyword_cn": text(r.get("keyword_cn")),
            "kind": text(r.get("keyword_category")),
            "search_volume": val(r.get("search_volume")),
            "cpc": val(r.get("cpc_exact_bid")),
            "click_conversion": val(r.get("click_conversion_rate_90d")),
            "acos": val(r.get("theoretical_acos_90d")),
            "words": num(r.get("word_count")) or float(len(kw.split())),
            "product_count": val(r.get("product_count")),
            "peak_season": text(r.get("search_volume_peak_season")),
        })
    out.sort(key=lambda k: k["search_volume"] or 0, reverse=True)
    return out


# ── 竞品 ─────────────────────────────────────────────────────────────────────

def _first_image(value: Any) -> str:
    if isinstance(value, list):
        return text(value[0]) if value else ""
    return text(value)


def products(payload: Any) -> List[Dict[str, Any]]:
    """category_products（BestSeller Top100，带 FBA 费）/ potential_product 的商品行。"""
    out = []
    data = _unwrap(payload)
    items = data.get("products") if isinstance(data, dict) and isinstance(data.get("products"), list) else _rows(payload)
    for i, r in enumerate(items):
        if not isinstance(r, dict):
            continue
        asin = text(r.get("asin")).upper()
        if not asin:
            continue
        fba = val(r.get("fba_fee"))
        out.append({
            "rank": i + 1,
            "asin": asin,
            "title": text(r.get("title")),
            "brand": text(r.get("brand")),
            "image": _first_image(r.get("main_image")),
            "price": sale_price(r.get("price")),
            "units": val(r.get("monthly_sales_volume")),
            "revenue": val(r.get("monthly_sales_amount")),
            "rating": val(r.get("ratings")),
            "reviews": num(r.get("rating_count")),
            "online_date": text(r.get("online_date")),
            # 0 = 不走 FBA，不是「FBA 费为 0」
            "fba_fee": fba if fba else None,
            "delivery": text(r.get("delivery_type")),
            "variations": num(r.get("variation_count")),
            "sellers": num(r.get("seller_count")),
            "a_plus": bool(r.get("a_plus")),
            "video": bool(r.get("has_video")),
            "badges": [text(b) for b in (r.get("badges") or []) if text(b)],
        })
    return out


def node_of_product_detail(payload: Any) -> Tuple[str, str]:
    """product_detail → (细分类目 node_id, 类目名)。sub_category 是 [[名称, 节点, 排名, 日期], …]，
    从大类排到细类（实测：[["Sports & Outdoors", …, 3120], ["Yoga Mats", …, 8]] 这种多层的，最后一层最细），取最后一项 ——
    之前取第一项，拿到的是上级大类，选品「从 ASIN 开始」和报告都按大类去查了。"""
    d = _record(payload)
    sub = d.get("sub_category") or d.get("subcategory")
    if isinstance(sub, list) and sub:
        rows = [x for x in sub if isinstance(x, list) and len(x) >= 2] if isinstance(sub[0], list) else [sub]
        if rows:
            last = rows[-1]
            return text(last[1]), text(last[0])
    return "", ""


# ── 买家声音 ─────────────────────────────────────────────────────────────────

def customers_say(payload: Any) -> Dict[str, Any]:
    d = _record(payload)
    topics = []
    for t in d.get("details") or []:
        if not isinstance(t, dict):
            continue
        kw = text(t.get("keyword")).lower()
        if not kw:
            continue
        topics.append({"topic": kw, "mention": num(t.get("mention")) or 0.0,
                       "positive": num(t.get("positive")) or 0.0, "negative": num(t.get("negative")) or 0.0,
                       "content": text(t.get("content"))[:240]})
    return {"summary": text(d.get("customer_say"))[:800], "topics": topics}


# ── 货源 / 专利 ──────────────────────────────────────────────────────────────

def sourcing(payload: Any) -> List[Dict[str, Any]]:
    out = []
    for r in _rows(payload):
        price = num(r.get("price"))
        if price is None or price <= 0:
            continue
        out.append({
            "title": text(r.get("title"))[:120],
            "price_cny": price,
            "sales_30d": num(r.get("sales_of_30d")),
            "moq": num(r.get("min_order_quantity")),
            "repurchase": num(r.get("repurchase_rate")),
            "store": text(r.get("store_name")),
            "url": text(r.get("url")),
            "photo": text(r.get("photo")),
            "origin": text(r.get("shipping_origin")),
        })
    return out


def patents(payload: Any) -> List[Dict[str, Any]]:
    """专利列表。不存图：Sorftime 给的是一小时就过期的签名地址。"""
    out = []
    for r in _rows(payload):
        no = text(r.get("publication_no"))
        if not no:
            continue
        out.append({
            "title": text(r.get("title"))[:160],
            "publication_no": no,
            "applicant": text(r.get("applicant"))[:120],
            "application_date": text(r.get("application_date")),
            "publication_date": text(r.get("publication_date")),
        })
    return out
