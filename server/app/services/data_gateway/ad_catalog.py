"""按店铺、站点、活动、组关联广告商品，整组数据从不重复分摊。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from app.core.errors import ServiceError
from app.services.warehouse import policy
from . import cache, member, products, routing, shop_reports


def same_period(first, second):
    if not first or not second or not isinstance(first, (list, tuple)) or not isinstance(second, (list, tuple)):
        return False
    if len(first) != 2 or tuple(first) != tuple(second):
        return False
    try:
        return date.fromisoformat(first[0]) <= date.fromisoformat(first[1])
    except (TypeError, ValueError):
        return False


def store_key(row):
    site = row.get("site")
    return (row.get("shop") or "").removesuffix("-" + (site or "")), site


def sku_key(row):
    return *store_key(row), row.get("asin"), row.get("msku")


def group_key(row):
    return *store_key(row), row.get("profile_id"), row.get("campaign_id"), row.get("group_id")


def unique(rows, key):
    found = {}
    for row in rows:
        k = key(row)
        found[k] = None if k in found else row
    return found


class Catalog:
    def __init__(self, rev, window, period, *, mapped=None):
        self.rev = rev
        self.ads = mapped if mapped is not None else shop_reports.snapshot(rev, "products_" + window)
        self.groups = defaultdict(dict)
        self.period = period
        self.market = {}
        self.skus = {}
        self.profits = {}
        self.finance = shop_reports.snapshot(rev, "settlement")
        if self.ads["fetched"] and not self.ads.get("stale") and same_period(self.ads.get("period"), period):
            for ad in self.ads["rows"]:
                self.groups[group_key(ad)][sku_key(ad)] = ad
        self.skus = unique(products.snapshot()["rows"], sku_key)
        if not self.finance.get("stale"):
            self.profits = unique(self.finance["rows"], sku_key)
        try:
            self.sprite = member.permission(member.SPRITE)["rev"]
        except ServiceError:
            self.sprite = None

    def extra(self, asin, site):
        if (asin, site) in self.market:
            return self.market[asin, site]
        result = {}
        if self.sprite:
            for name in (routing.ASIN, "web_reverse"):
                addr = cache.address(
                    member.SPRITE, self.sprite, name, asin if name == routing.ASIN else asin.casefold(), site
                )
                hit = cache.get(addr, cache.schedule()[routing.ASIN] * policy.DAY)
                if hit:
                    value = hit[0]["data"]
                    if name == routing.ASIN:
                        result.update(
                            {
                                k: value[k]
                                for k in ("title", "brand", "rating", "est_sales", "review_count")
                                if k in value
                            }
                        )
                        result["market_at"] = hit[1]
                    else:
                        result["ranks"] = {r["keyword"].casefold(): r for r in value["rows"]}
                        result["ranks_at"] = hit[1]
        self.market[asin, site] = result
        return result

    def enrich(self, row):
        if not row.get("profile_id") or not row.get("group_id") or row.get("ad_type") != "SP":
            return row
        related = list(self.groups.get(group_key(row), {}).values())
        if not related:
            return row
        refs = sorted({(x["asin"], x["msku"]) for x in related})
        data = {
            **row,
            "linked": " · ".join(f"{a} / {s}" for a, s in refs),
            "sku_count": len(refs),
            "profile_id": related[0]["profile_id"],
        }
        if len(refs) != 1:
            return data
        ad = related[0]
        product = self.skus.get(sku_key(ad)) or {}
        profit = self.profits.get(sku_key(ad)) or {}
        # 档案可分开展示结算与广告。加价和恢复投放建议只能引用同一期间的利润。
        if (not row.get("currency") or row["currency"] != profit.get("currency")
                or not same_period(self.finance.get("period"), self.period)
                or self.finance.get("skipped") or self.finance.get("incomplete")):
            profit = {}
        for source, fields in (
            (ad, ("asin", "msku")),
            (product, ("fba_available", "price", "units_30d")),
            (profit, ("margin", "profit")),
        ):
            data.update({k: source[k] for k in fields if k in source})
        if profit:
            data["profit_window"] = " 至 ".join(self.finance.get("period") or [])
        market = self.extra(ad["asin"], ad["site"])
        if market.get("title"):
            data["product"] = market["title"]
        rank = market.get("ranks", {}).get(row.get("word", "").casefold())
        if rank:
            for field in ("organic", "ad"):
                if rank.get(field):
                    data[field + "_rank"] = f"第 {rank[field]['page']} 页 · 第 {rank[field]['pos']} 位"
            data["search_volume"] = rank.get("search_volume")
        return data

    def check(self):
        shop_reports.check_grant(self.rev)
        if self.sprite and self.market and member.permission(member.SPRITE)["rev"] != self.sprite:
            raise ServiceError(409, "市场账号已更换，请重新读取")


def profile(rev, shop, site, asin, msku, days):
    if days not in (1, 7, 14, 30):
        raise ServiceError(422, "请选择广告时段")
    window = f"{days}d"
    keywords = shop_reports.snapshot(rev, "keywords_" + window)
    mapped = shop_reports.snapshot(rev, "products_" + window)
    cat = Catalog(rev, window, mapped.get("period"), mapped=mapped)
    sel = {"asin": asin, "msku": msku, "shop": shop, "site": site}
    item = cat.skus.get(sku_key(sel))
    if not item or item["shop"] != shop:
        raise ServiceError(409, "当前商品档案无法唯一匹配，请刷新领星商品列表")
    ads = [r for r in mapped["rows"] if sku_key(r) == sku_key(item)]
    groups = {group_key(r) for r in ads if r.get("profile_id")}
    market = cat.extra(asin, site)
    notes = {}
    if not mapped["fetched"]:
        notes["products"] = "尚未读取广告商品。"
    elif mapped.get("stale"):
        notes["products"] = "广告商品报表已过期，未关联明细。"
    elif not same_period(mapped.get("period"), mapped.get("period")):
        notes["products"] = "广告商品日期未核实，未关联明细。"
    result = {
        "ad_notes": notes,
        "listing": item,
        "products": ads,
        "settlement": cat.profits.get(sku_key(item)),
        "market": {k: v for k, v in market.items() if k != "ranks"},
        "period": mapped.get("period"),
        "finance_period": cat.finance.get("period"),
        "fetched": {"products": mapped["fetched"], "settlement": cat.finance["fetched"]},
    }
    for name, snap in (
        ("keywords", keywords),
        ("queries", shop_reports.snapshot(rev, "queries_" + window)),
        ("targets", shop_reports.snapshot(rev, "targets_" + window)),
    ):
        result["fetched"][name] = snap["fetched"]
        if "products" in notes:
            notes[name] = notes["products"]
        elif not ads:
            notes[name] = "未找到对应的广告商品，无法核对明细。"
        elif not snap["fetched"]:
            notes[name] = "尚未读取此报表。"
        elif snap.get("stale"):
            notes[name] = "明细报表已过期，未关联。"
        elif not snap.get("period"):
            notes[name] = "明细日期未核实，未关联。"
        elif not same_period(snap.get("period"), mapped.get("period")):
            notes[name] = "明细与广告商品日期不同，未关联。"
        result[name] = (
            [
                cat.enrich(r)
                for r in snap["rows"]
                if group_key(r) in groups
            ]
            if name not in notes
            else []
        )
        if name not in notes and snap.get("note"):
            notes[name] = snap["note"]
    if "products" not in notes and mapped.get("note"):
        notes["products"] = mapped["note"]
    cat.check()
    return result
