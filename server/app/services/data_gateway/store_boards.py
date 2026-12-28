"""将当前授权的仓内报表投影到经营看板。这里只读本机，补齐工作由 refresh 串行执行。"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import zlib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.errors import ServiceError
from app.services.report_currency import strict_sum
from app.services import promotions_service, store_insights_service as insights
from . import ads_grid, member, promotion_grid, routing, shop_reports


def _stamp(snap):
    return datetime.fromtimestamp(snap["fetched"], timezone.utc).isoformat() if snap["fetched"] else ""


def _groups(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row.get(field)].append(row)
    return groups


def _stores(snap):
    groups = defaultdict(list)
    for row in snap["rows"]:
        # FBA 页常只有仓库名，不把它与同名店铺或 API sid 关联。
        key = (row.get("shop", ""), row.get("warehouse", ""), row.get("site", ""), row.get("currency", ""))
        groups[key].append(row)
    for key, rows in groups.items():
        shop, warehouse, site, currency = key
        name = " · ".join(filter(None, (shop, warehouse, site))) or "店铺未标注"
        yield {"sid": -1 - zlib.crc32("\0".join(key).encode()), "name": name, "currency": currency, "code": site}, rows


def _sum(rows, key):
    monetary = key not in {"ads_orders", "clicks", "impressions", "returns", "refunds"}
    # 单行分组同样属于看板汇总，不能把缺少币种的原值当成可比较金额。
    if monetary and any(not row.get("currency") for row in rows):
        return None
    return strict_sum(rows, key, monetary=monetary)


def _ratio(x, y):
    return round(x / y, 4) if x is not None and y else None


def _window(snap):
    return " 至 ".join(snap.get("period") or []) or ("报表未标日期" if snap["fetched"] else "等待报表")


def _provisional(snap):
    from app.services.bi import business_time
    dates = snap.get("period")
    if not dates or not snap.get("fetched"):
        return False
    shops = [meta for meta, _ in _stores(snap)]
    return dates[-1] >= business_time.today(shops, snap["fetched"]).isoformat()


def _inventory(snap, target, warn):
    rows, stores = [], []
    synced = _stamp(snap)
    for meta, group in _stores(snap):
        batch = []
        for r in group:
            item = {
                "msku": r["msku"],
                "asin": r.get("asin"),
                "name": r.get("name") or r["msku"],
                **{k: r.get(k) for k in ("pending_transfer", "total_stock", "usable", "awd_stock", "awd_total", "merchant")},
                "afn_fulfillable_quantity": r["available"],
                "web_inbound_total": r.get("inbound"),
                "afn_reserved_quantity": r.get("reserved"),
                "afn_unsellable_quantity": r.get("unsellable"),
                "historical_days_of_supply": r.get("days"),
                "inv_age_181_to_270_days": r.get("age_181"),
                "inv_age_271_to_365_days": r.get("age_271", 0) + r.get("age_331", 0),
                "inv_age_365_plus_days": r.get("age_365"),
            }
            entry = insights._inventory_row(item, meta, target_days=target, warn_days=warn)
            entry["detail"] = r
            entry["daily_sales_basis"] = "inventory_estimate" if entry.get("daily_sales") is not None else None
            for key in ("inbound", "reserved", "unsellable"):
                entry[key] = r.get(key)
            if "inbound" not in r:
                entry.update(cover_days=None, restock=None)
            if "age_365" not in r:
                entry["age_365_plus"] = None
            if not any(k in r for k in ("age_181", "age_271", "age_331")):
                entry["age_181_365"] = None
            batch.append(entry)
        stores.append(insights.inventory_store(meta, batch, synced))
        rows.extend(batch)
    warnings = ["库存快照已过期"] if snap.get("stale") else []
    if snap.get("skipped"):
        warnings.append("库存记录不完整，已暂停补货建议")
    return insights.inventory_result(rows, stores, synced, target, warn, warnings)


def _settlement_fields(rows):
    # 结算单退款、费用保留原符号。无法识别原符号或缺少明细时不自行补零。
    fields = ("returns", "refunds", "refund", "purchase", "platform_fee", "fba_fee", "storage_fee", "first_fee")
    signed = [{**r, "signed_ads_cost": r.get("signed_ads_cost", r.get("ads_cost"))} for r in rows]
    return {**{k: _sum(rows, k) for k in fields}, "signed_ads_cost": _sum(signed, "signed_ads_cost")}


def _profit(snap):
    rows, stores = [], []
    for meta, group in _stores(snap):
        batch = []
        for asin, entries in _groups(group, "asin").items():
            if asin:
                batch.append(
                    insights._profit_row(
                        {
                            "asin": asin,
                            "totalSalesAmount": _sum(entries, "sales"),
                            "totalAdsCost": _sum(entries, "ads_cost"),
                            "grossProfit": _sum(entries, "profit"),
                        },
                        meta,
                    )
                )
                batch[-1].update(_settlement_fields(entries))
        # 店铺费用可能只挂在 MSKU 下。金额直接按同一店铺、站点、币种的
        # 结算行计算一次，ASIN 数和亏损商品数仍只统计可归属的商品。
        row = insights.profit_store(meta, batch, _stamp(snap))
        unassigned = [r for r in group if not r.get("asin")]
        row.update(_settlement_fields(group))
        row["without_asin"] = len(unassigned)
        if unassigned:
            row["unassigned"] = {k: _sum(unassigned, k) for k in ("sales", "ads_cost", "profit")}
        for key in ("sales", "ads_cost", "profit"):
            row[key] = _sum(group, key)
        row["margin"] = _ratio(row["profit"], row["sales"]) if meta["currency"] else None
        row["tacos"] = _ratio(row["ads_cost"], row["sales"]) if meta["currency"] else None
        stores.append(row)
        rows.extend(batch)
    period = snap.get("period")
    days = (datetime.fromisoformat(period[1]) - datetime.fromisoformat(period[0])).days + 1 if period else 0
    warnings = ["结算快照已过期"] if snap.get("stale") else []
    if snap.get("skipped"):
        warnings.append("结算记录不完整")
    result = insights.profit_result(rows, stores, _window(snap), days, warnings)
    result.update(shop_reports.amount_quality("settlement", snap["rows"]))
    result["provisional"] = _provisional(snap)
    if snap.get("stale"):
        result["quality"] = "stale"
    result["without_asin"] = sum(store["without_asin"] for store in stores)
    return result


def _metrics(rows):
    def total(key):
        return _sum(rows, key)

    mixed = len({r.get("currency") for r in rows}) > 1 or any(not r.get("currency") for r in rows)
    spend = None if mixed else total("ads_cost")
    sales = None if mixed else total("ads_sales")
    orders, clicks, impr = (total(k) for k in ("ads_orders", "clicks", "impressions"))
    return {
        "spend": spend,
        "sales": sales,
        "orders": orders,
        "clicks": clicks,
        "impressions": impr,
        "acos": _ratio(spend, sales),
        "roas": _ratio(sales, spend),
        "cpc": _ratio(spend, clicks),
        "ctr": _ratio(clicks, impr),
        "cvr": _ratio(orders, clicks),
    }


def _ads(snap, sid):
    stores, campaigns, all_rows = [], [], []
    days = ads_grid.WINDOWS.get(snap["kind"], 0)
    web = bool(days)
    for meta, group in _stores(snap):
        if sid is not None and sid != meta["sid"]:
            continue
        rows = group
        if not rows:
            continue
        base = {"sid": meta["sid"], "store": meta["name"], "marketplace": meta["code"], "currency": meta["currency"]}
        stores.append(
            dict(
                **base,
                **_metrics(rows),
                target={"margin": None, "target_acos": None, "breakeven_acos": None, "note": ""},
            )
        )
        all_rows.extend(rows)
        for n, row in enumerate(rows):
            campaigns.append(
                dict(
                    **base,
                    **_metrics([row]),
                    campaign_id=f"local-{meta['sid']}-{row['campaign_id'] if web else n}",
                    name=row.get("campaign") or " · ".join(filter(None, (row.get("msku"), row.get("asin")))),
                    state=row.get("state", ""),
                    serving_status=row.get("serving", ""),
                    ad_type=row.get("ad_type"),
                    portfolio=row.get("portfolio"),
                    direct_sales=row.get("direct_sales") if meta["currency"] else None,
                    direct_orders=row.get("direct_orders"),
                    ad_units=row.get("ad_units"),
                    cpa=row.get("cpa") if meta["currency"] else None,
                    avg_order=row.get("avg_order") if meta["currency"] else None,
                    out_hours=row.get("out_hours"),
                    daily_budget=row.get("budget") if meta["currency"] else None,
                    targeting_type=row.get("targeting", ""),
                    target_acos=None,
                    breakeven_acos=None,
                    today_spend=None,
                    budget_used_pct=None,
                    acos_vs_target=None,
                    health="unknown",
                    prev=None,
                    spend_change_pct=None,
                    anomalies=[],
                )
            )
    campaigns.sort(key=lambda r: (r["currency"], -(r["spend"] or 0)))
    groups = _groups(all_rows, "currency")
    mixed = len(groups) > 1
    totals = _metrics(all_rows)
    quality = shop_reports.amount_quality(snap["kind"] if web else "campaign", all_rows)
    provisional = _provisional(snap)
    state = ("missing" if not snap["fetched"] or not all_rows else "stale" if snap.get("stale") else
             "partial" if quality or snap.get("skipped") else "provisional" if provisional else "complete")
    return {
        "generated_at": _stamp(snap),
        "source": "warehouse",
        "report": "campaign" if web else snap["kind"],
        "attribution_window": shop_reports.attribution_window(all_rows),
        "provisional": provisional, "stale": bool(snap.get("stale")),
        "origin": snap.get("origin"), "incomplete": 0, **quality, "quality": state,
        "window": _window(snap),
        "scope": {"sids": [s["sid"] for s in stores], "days": days, "store_count": len(stores), "skipped": []},
        "mixed_currency": mixed,
        "by_currency": {k: _metrics(v) for k, v in groups.items() if k},
        "totals": totals,
        "prev_totals": None,
        "delta": {"spend_pct": None, "sales_pct": None, "orders_pct": None, "acos_delta": None},
        "by_store": stores,
        "by_campaign": campaigns,
        "campaign_count": len(campaigns),
        "trend": [],
        "anomalies": [],
        "errors": [],
    }


def _promo(snap, include_ended):
    now = datetime.now(timezone.utc)
    items, stores = [], []
    for meta, group in _stores(snap):
        stores.append(meta)
        for i, row in enumerate(group):
            state = row.get("state", "")
            phase = {
                "已结束": "ended",
                "已关闭": "closed",
                "已取消": "closed",
                "进行中": "running",
                "未开始": "upcoming",
                "即将开始": "upcoming",
            }.get(state, "unknown")
            if not include_ended and phase in ("ended", "closed"):
                continue
            label = row.get("promo_type", "促销")
            kind = (
                "coupon"
                if "券" in label
                else "seckill"
                if "秒杀" in label
                else "price_discount"
                if "价格折扣" in label
                else "vip_discount"
                if "会员" in label
                else "manage"
            )
            asins = (
                [
                    {
                        "asin": row["asin"],
                        "msku": row.get("msku", ""),
                        "image": "",
                        "url": "",
                        "title": "",
                        "sales_price": None,
                        "stock": None,
                    }
                ]
                if row.get("asin")
                else []
            )
            discount = (
                f"{row['discount_rate'] * 100:g}%"
                if "discount_rate" in row
                else f"{row['discount']} {meta['currency']}"
                if "discount" in row
                else ""
            )
            items.append(
                {
                    "id": f"local-{meta['sid']}-{i}",
                    "promotion_id": row.get("promotion_id", ""),
                    "kind": kind,
                    "kind_label": label,
                    "name": row["promotion"],
                    "sid": meta["sid"],
                    "store": meta["name"],
                    "marketplace": meta["code"],
                    "country": "",
                    "tz": "",
                    "currency_icon": meta["currency"],
                    "status_raw": state,
                    "status_label": state or "未标状态",
                    "start_at": None,
                    "end_at": None,
                    "start_local": row.get("start", ""),
                    "end_local": row["end"],
                    "seconds_to_start": None,
                    "seconds_to_end": None,
                    "phase": phase,
                    "budget": row.get("budget"),
                    "cost": row.get("promo_cost"),
                    "budget_used_pct": round(row["promo_cost"] * 100 / row["budget"], 1)
                    if row.get("budget", 0) > 0 and "promo_cost" in row
                    else None,
                    "sales_amount": row.get("sales"),
                    "sales_volume": row.get("units"),
                    "discount": discount,
                    "last_sync_time": _stamp(snap),
                    "sync_age_hours": None,
                    "asins": asins,
                    "asin_count": len(asins),
                }
            )
    items.sort(key=lambda x: x["end_local"])
    return {
        "generated_at": _stamp(snap),
        "source": "warehouse",
        "items": items,
        "stores": stores,
        "scope": {
            "sids": [s["sid"] for s in stores],
            "store_count": len(stores),
            "horizon_days": 0,
            "include_ended": include_ended,
        },
        "summary": promotions_service._summary(items, now),
        "errors": [],
        "freshness": {
            # 已核对的空列表也有明确的读取结果，界面应显示零条活动。
            "known": bool(stores) or snap.get("origin") == "activities",
            "stale": bool(snap.get("stale")),
            "age_hours": None,
            "hint": (
                "活动状态及日期来自领星促销活动列表。"
                if snap.get("origin") == "activities" else
                "活动状态及日期来自上次导入的明细。" if stores else "暂未取得活动排期。"
            ),
        },
    }


def cached_for_asin(asin, marketplace=""):
    """沿用经营页的仓内快照和计算口径。详情只读取当前授权，绝不启动网页任务。"""
    revision = member.permission(routing.LX)["rev"]
    result = {}
    for name, kind in (("inventory", "fba"), ("profit", "settlement")):
        snap = shop_reports.snapshot(revision, kind)
        # 仓库名不能推断站点。指定站点时只展示明确匹配的行。
        filtered = {**snap, "rows": [r for r in snap["rows"] if r.get("asin") == asin
                                      and (not marketplace or r.get("site") == marketplace)]}
        board = _inventory(filtered, 60, 21) if name == "inventory" else _profit(filtered)
        result[name] = board["rows"]
        result[name + "_synced_at"] = _stamp(snap)
        if board.get("quality") not in ("complete", "missing"):
            result["stale"] = board.get("note") or board.get("stale") or "报表不完整，暂停相关建议"
    shop_reports.check_grant(revision)
    return result


def read(revision, kind, target_days=60, warn_days=21, sid=None, include_ended=False, report="auto", days=7, *, zone=""):
    source = {"inventory": "fba", "profit": "settlement", "ads": "settlement", "promo": "promotion"}[kind]
    if kind == "ads" and report != "settlement":
        if report != "import":
            live = shop_reports.snapshot(revision, f"campaign_{days}d")
            if live["fetched"] or report == "campaign":
                return _ads(live, sid)
        campaigns = shop_reports.snapshot(revision, "campaign")
        if campaigns["fetched"] or report == "import":
            return _ads(campaigns, sid)
    snap = shop_reports.snapshot(revision, source)
    if kind == "inventory":
        return _inventory(snap, max(7, min(target_days, 365)), max(1, min(warn_days, 180)))
    if kind == "profit":
        return _profit(snap)
    if kind == "ads":
        return _ads(snap, sid)
    calendar = shop_reports.snapshot(revision, promotion_grid.SCOPE)
    # 只用真实排期生成活动卡。订单编码无需活动查看权，不能给它补一个结束日期。
    scheduled = calendar.get("origin") == "activities"
    return {
        **_promo(calendar if scheduled else snap, include_ended),
        "performance": _promotion_sales(revision, zone),
        "calendar": {
            "origin": calendar.get("origin"),
            "period": calendar.get("period"),
            "fetched": calendar["fetched"],
            "stale": bool(calendar.get("stale")),
            "codes": calendar["rows"] if calendar.get("origin") == "order-codes" else [],
        },
    }


def _promotion_sales(revision, zone=""):
    """按产品表现的日期和币种返回逐日数值。保留空列，不能拿全部销量代替促销销量。"""
    from . import performance

    # 与经营分析的浏览器日历一致。旧客户端不传时区时保留原本的服务器日期。
    try:
        tz = ZoneInfo(zone) if zone else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ServiceError(422, "无法识别促销报表的时区") from None
    currency = performance.bi_sync.currency()
    saved = performance.snapshot(revision, currency)
    sites = list(performance.stores_for(saved, currency).values())
    current = performance.business_time.today(sites) if sites else datetime.now(tz).date()
    end = current - timedelta(days=1)
    dates = list(performance.days((end - timedelta(days=29)).isoformat(), end.isoformat()))
    covered = [d for d in dates if d in saved]
    keys = (
        "shop",
        "day",
        "asin",
        "item_name",
        "amount",
        "promotion_amount",
        "promotion_discount",
        "promotion_volume",
        "promotion_orders",
    )
    rows = [{k: r[k] for k in keys if k in r} for d in covered for r in saved[d][0]]
    return {
        "dates": dates,
        "currency": currency,
        "rows": rows,
        "covered": covered,
        "pending": [d for d in covered if performance.business_time.quality(d, saved[d][1], sites) != "complete"],
        "fetched": max((saved[d][1] for d in covered), default=0),
    }
