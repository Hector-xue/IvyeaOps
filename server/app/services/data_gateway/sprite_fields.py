"""卖家精灵表格的列口径。只接受已知列，页面原文不会随结果入仓。"""
from __future__ import annotations

from datetime import date
import re


PRODUCT = (
    "大类BSR", "销量(父)/增长率", "销量（父）/增长率", "销量(父)", "销售额", "变体数", "价格/Q&A",
    "评分数/月新增", "评分/留评率", "FBA/毛利率", "上架时间", "配送/买家运费",
)
KEYWORD = ("标题/密度", "广告/竞品数", "PPC竞价/精准", "月购买量", "SPR", "标题密度", "广告竞品数", "展示量/点击量", "需供比/商品数", "ABA月排名周排名",
           "ABA月排名/周排名", "PPC竞价精准词组精准广泛")
EXTRA = {
    "asin": {"parent_asin", "parent_units_30d", "parent_revenue_30d", "parent_growth_pct", "variations",
             "questions", "new_ratings", "review_rate_pct", "fba_fee", "gross_margin_pct", "listed_on",
             "fulfillment", "shipping", "child_revenue_min", "child_revenue_30d"},
    "keyword": {"purchases", "spr", "title_density", "ad_products", "impressions", "clicks", "product_count",
                "demand_supply_ratio", "aba_rank", "search_growth_pct", "ppc_bid"},
}
PERCENT = {"parent_growth_pct", "review_rate_pct", "gross_margin_pct", "search_growth_pct"}
DECIMAL = PERCENT | {"price", "rating", "fba_fee", "parent_revenue_30d", "shipping", "child_revenue_min",
                     "child_revenue_30d", "demand_supply_ratio", "ppc_bid"}
TEXT = {"parent_asin", "listed_on", "fulfillment", "brand", "title"}


def valid_text(key, s):
    if not isinstance(s, str) or not s or len(s) > 500 or not s.isprintable() or re.search(r"@|https?://|bearer\s", s, re.I):
        return False
    if key == "parent_asin":
        return bool(re.fullmatch(r"[A-Z0-9]{10}", s))
    if key == "listed_on":
        try:
            return date.fromisoformat(s).isoformat() == s
        except ValueError:
            return False
    if key == "fulfillment":
        return s in {"FBA", "FBM", "AMZ", "Amazon", "MFN"}
    return True


def _num(s, key):
    s = s.strip().replace("−", "-")
    if key in PERCENT:
        if not s.endswith("%"):
            return None
        s = s[:-1].strip()
    elif key in DECIMAL - {"rating", "demand_supply_ratio"}:
        s = re.sub(r"^(?:[A-Z]{0,3}[$£€¥￥₹])\s*", "", s)
    if len(s) > 23 or not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", s):
        return None
    n = float(s.replace(",", ""))
    if not (-10**12 if key in PERCENT else 0) <= n < 10**12 or key == "rating" and n > 5:
        return None
    return n if key in DECIMAL else int(n) if n.is_integer() else None


def _lines(row, name):
    return [s.strip() for s in row.get(name, "").splitlines() if s.strip()]


def fields(row, kind, recent):
    out = {}

    def put(key, value):
        if key in TEXT:
            if valid_text(key, value):
                out[key] = value
        elif (n := _num(value, key)) is not None:
            out[key] = n

    def column(label, first, second=None):
        lines = _lines(row, label)
        if lines:
            put(first, lines[0])
        if second and len(lines) == 2:
            put(second, lines[1])

    if kind == "keyword":
        for name, key in (("月购买量", "purchases"), ("SPR", "spr"), ("标题密度", "title_density"),
                          ("广告竞品数", "ad_products"), ("ABA月排名周排名", "aba_rank"), ("ABA月排名/周排名", "aba_rank"),
                          ("标题/密度","title_density"), ("广告/竞品数","ad_products"), ("PPC竞价/精准","ppc_bid"),
                          ("PPC竞价精准词组精准广泛", "ppc_bid")):
            column(name, key)
        column("展示量/点击量", "impressions", "clicks")
        column("需供比/商品数", "demand_supply_ratio", "product_count")
        for key in ("月搜索量增长率", "月搜索量/增长率"):
            if len(lines := _lines(row, key)) == 2:
                put("search_growth_pct", lines[1])
        return out
    for name in ("商品信息", "产品信息"):
        parts = _lines(row, name)
        for i, s in enumerate(parts):
            if re.match(r"^品牌\s*[:：]", s):
                put("brand", re.split("[:：]", s, maxsplit=1)[1].strip() or (parts[i+1] if i+1 < len(parts) else ""))
            if i == 1 and re.match(r"^(?:子体?)?ASIN\s*[:：]", s, re.I) and not re.search(r"ASIN[:：]", parts[0], re.I):
                put("title", parts[0])
    column("价格/Q&A", "price", "questions")
    column("变体数", "variations")
    column("评分/留评率", "rating", "review_rate_pct")
    column("评分数/月新增", "review_count", "new_ratings" if recent else None)
    column("FBA/毛利率", "fba_fee", "gross_margin_pct")
    column("配送/买家运费", "fulfillment", "shipping")
    column("上架时间", "listed_on")
    column("大类BSR", "bsr")
    if recent:
        for name in ("销量(父)/增长率", "销量（父）/增长率", "销量(父)"):
            column(name, "parent_units_30d", "parent_growth_pct")
        if "parent_units_30d" in out:
            column("销售额", "parent_revenue_30d")
        for name in ("子体销量/子体销售额", "子体销量子体销售额"):
            lines = _lines(row, name)
            if len(lines) == 2 and not lines[1].endswith("+"):
                put("child_revenue_30d", lines[1])
    return out
