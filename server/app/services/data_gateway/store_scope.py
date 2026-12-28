"""在操作人范围内选择领星数据集。切换失败或账号过期时绝不借用另一套店铺。"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from app.core.errors import ServiceError
from app.services.bi import business_time, query, warehouse
from . import member, performance, shop_reports, state, store_boards


def owner(principal):
    return str(principal.get("id") or principal.get("email") or "admin")


def preferred(principal):
    with state.db() as conn:
        row = conn.execute("SELECT mode FROM store_preferences WHERE owner=?", (owner(principal),)).fetchone()
    if row:
        return row[0]
    # 兼容从未设置来源的旧部署。网页授权曾存在，失效时继续提示续登。
    if member.shop_status().get("node") == member.BUILTIN:
        return "web"
    from app.services import lingxing_openapi, lingxing_service
    path = warehouse.db_path()
    if (lingxing_service.is_master_enabled() and lingxing_openapi.is_configured()
            or path.exists() and (path.name == "bi.sqlite3" or warehouse.stores())):
        return "api"
    return "web"


def select(principal, mode):
    if mode not in ("api", "web"):
        raise ServiceError(422, "请指定领星来源")
    with state.db(True) as conn:
        conn.execute("INSERT OR REPLACE INTO store_preferences VALUES(?,?)", (owner(principal), mode))
    return {"source": mode}


def resolve(args):
    mode = args.get("source") or "api"
    if mode not in ("api", "web"):
        raise ServiceError(422, "请使用 web 或 api 作为领星数据来源")
    ids = query.parse_sids(args.get("sids"))
    if ids and any((sid < 0) != (mode == "web") for sid in ids):
        raise ServiceError(422, "所选店铺与领星来源不匹配，未扩大查询范围")
    rev = member.permission(performance.LX).get("rev") if mode == "web" else ""
    if mode == "web":
        shop_reports.check_grant(rev)
    return mode, rev, ids


def _compare_sales_profit(row):
    """仅比较相同分组的销量和订单毛利金额，不把毛利率降幅与件数相比。"""
    if "volume_prev" not in row:
        return
    for field in ("volume", "predict_gross_profit"):
        now, before = row.get(field), row.get(field + "_prev")
        row[field + "_delta"] = (float(Decimal(str(now)) - Decimal(str(before)))
                                 if now is not None and before is not None else None)
    units, profit = row["volume_delta"], row["predict_gross_profit_delta"]
    row["volume_up_profit_down"] = (units > 0 and profit < 0 if units is not None and profit is not None else None)


def _other_currency_coverage(result):
    """同一 API 读事务内只核对缺日的同步记录，不取其他币种的金额或商品。"""
    from app.services.bi.values import CURRENCIES

    current = set(result["missing_dates"])
    previous = set(result["prev_missing_dates"])
    if not current and not previous:
        return []
    stores = warehouse.stores()
    selected = set(result["sids"]) & stores.keys() if result["sids"] else stores.keys()
    counts = {}
    for (sid, day), record in warehouse.sync_states(selected, current | previous).items():
        code = record["currency"]
        if ((day not in current and day not in previous) or code == result["currency"] or code not in CURRENCIES
                or not record["verified"] or record["status"] != "ok" or record["error"] or record["rows"] <= 0
                or business_time.quality(day, record["synced_at"], [stores[sid]]) != "complete"):
            continue
        item = counts.setdefault((sid, code), {"sid": sid, "currency": code, "days": 0, "prev_days": 0})
        item["days" if day in current else "prev_days"] += 1
    return [counts[k] for k in sorted(counts)]


def bi(args, *, diagnosis=False):
    from app.services.bi import diagnose
    mode, rev, ids = resolve(args)
    stores = performance.status(rev)["stores"] if rev else list(warehouse.stores().values())
    current = [s for s in stores if not ids or s["sid"] in ids]
    yesterday = business_time.today(current) - timedelta(days=1)
    start, end = query.parse_range(str(args.get("start") or yesterday - timedelta(days=29)),
                                   str(args.get("end") or yesterday))
    if (args.get("start") and str(args["start"]) != start) or (args.get("end") and str(args["end"]) != end):
        raise ServiceError(422, "经营日期倒置或跨度过长，请按起止顺序选择至多 366 个自然日")
    with performance.source(mode, rev, start, end):
        if diagnosis:
            return {"source": mode, "sids": ids,
                    **diagnose.margin_diagnosis(start, end, ids, top=int(args.get("top") or 8))}
        view = str(args.get("view") or "overview")
        if view == "overview":
            if str(args.get("q") or "").strip():
                raise ServiceError(422, "总览不支持商品搜索，请使用 asin、parent 或 store 明细查询")
            result = query.overview(start, end, ids)
        else:
            if (view not in query.DIMS or (args.get("sort") or "amount") not in query.SORTABLE
                    or (args.get("order") or "desc") not in ("asc", "desc")):
                raise ServiceError(422, "请核对经营明细的维度、排序字段与方向")
            offset = args.get("offset", 0)
            if not str(offset).isascii() or not str(offset).isdigit() or len(str(offset)) > 10:
                raise ServiceError(422, "请核对经营明细的分页位置")
            result = query.table(view, start, end, ids, offset=int(offset), sort=str(args.get("sort") or "amount"),
                                 desc=str(args.get("order") or "desc") != "asc", limit=int(args.get("limit") or 50),
                                 q=str(args.get("q") or ""))
            for row in result["rows"]:
                _compare_sales_profit(row)
        result["sids"] = ids
        ps, pe = query.prev_range(start, end)
        coverage = query._period(query.series(ps, pe, ids))
        result.update(prev_start=ps, prev_end=pe, prev_quality=coverage["quality"],
                      prev_complete_days=coverage["complete_days"], prev_missing_dates=coverage["missing_dates"])
        if coverage["missing_dates"]:
            result["comparison_note"] = "上期缺日，未作环比，请按 prev_missing_dates 补齐。"
        elif "prev" in result:
            result["prev_missing_fields"] = result["prev"]["totals"]["missing_fields"]
        elif "rows" in result:
            result["prev_missing_fields"] = sorted({f for r in result["rows"] for f in r.get("missing_fields_prev") or []})
        if result.get("prev_missing_fields"):
            result["comparison_note"] = "上期存在未知字段，相关指标不可比较。明细缺失字段限本页。"
        result["basis"] = ("先核对本期起止日和店铺，sids 为空表示未指定店铺。"
                           "predict_gross_profit 为预计订单毛利金额，volume_up_profit_down 表示销量增且该金额降。"
                           "order_items 为来源订单项，aov 为每项均额，"
                           "margin 为订单毛利率，settled_margin 为结算毛利率，均非贡献利润率。"
                           "退款量 return_count、退货量 return_goods_count 各自除销量，不能据此追溯原订单。"
                           "cvr 是订单项÷Sessions，ad_cvr 是广告订单÷点击。_prev 表示紧邻上一个等长期间。"
                           "两期日表不齐时不做环比。parent_changed 为真表示父体归属不一致。"
                           "ad_sales_share 为广告归因销售额÷销售额，归因窗口可能跨期，差额非已证实自然销售，不能推断增量。"
                           "比率为小数。库存按各组 point_day 快照，非实时。仅凭快照或毛利变化不能决定补货或下架。无可核对汇率，不再换算。")
        if result["quality"] != "complete":
            result.update(note="所选来源缺少完整日表，请在经营分析补齐。暂停推断销量、环比与行动建议。",
                          empty=result["quality"] in ("missing", "failed"))
        elif result["metric_quality"] != "complete":
            result["note"] = "缺失字段见 missing_fields，空值不等于零。请勿根据缺失指标给出诊断、行动建议或工单。"
        if mode == "api" and (other := _other_currency_coverage(result)):
            result["other_currency_coverage"] = other
            warning = ("缺日仅针对当前报表币种。所选店铺另有其他币种的日表，days 和 prev_days 分别为本期、"
                       "上期有记录的天数。仅反映店铺覆盖，不证明商品命中。未经换算不得跨币汇总。")
            if result["quality"] != "complete":
                result["note"] = warning + "暂停推断销量、环比与行动建议。"
            else:
                result["note"] = warning + result.get("note", "")
            if any(item["prev_days"] for item in other):
                result["comparison_note"] = "当前报表币种上期覆盖不足，其他币种日表不计入环比。"
        return {"source": mode, **result}


async def board(args, kind):
    from app.services import ads_board_service, store_insights_service as insights
    mode, rev, ids = resolve(args)
    days = int(args.get("days") or 7)
    target, warn = int(args.get("target_days") or 60), int(args.get("warn_days") or 21)
    if rev:
        report = {"inventory": "fba", "profit": "settlement", "ads": f"campaign_{days}d"}[kind]
        snap = shop_reports.snapshot(rev, report)
        if ids:
            # BI 的三方店铺名通常包含站点。只接受完全相符的名称或明确的“店名-站点”；
            # FBA 只有仓名时沿用独立的仓库编号。
            lookup = performance.stores_for(performance.snapshot(rev, performance.bi_sync.currency()),
                                            performance.bi_sync.currency())
            selected = {k: v["sid"] for k, v in lookup.items() if v["sid"] in ids}
            matched = []
            aliases = {}
            for meta, group in store_boards._stores(snap):
                row = group[0]
                shop, site = row.get("shop"), row.get("site")
                candidates = {meta["sid"]} & set(ids)
                if shop and not row.get("warehouse"):
                    # Exact shop labels may already have a suffix that is also part of another
                    # store's name. Never let a name match overrule a conflicting marketplace.
                    candidates.update(selected[n] for n in (shop, f"{shop}-{site}")
                                      if n in selected and (not site or lookup[n]["country"] == site))
                if len(candidates) == 1:
                    aliases[meta["sid"]] = candidates.pop()
                    matched.append((meta, group))
            if len(matched) != len(ids):
                raise ServiceError(422, "未在所选网页报表中找到这些店铺或仓库，请核对范围")
            snap = {**snap, "rows": [r for _, group in matched for r in group]}
        if kind == "ads":
            result = store_boards._ads(snap, None)
        elif kind == "profit":
            result = store_boards._profit(snap)
        else:
            result = store_boards._inventory(snap, target, warn)
        if ids:
            for attr in ("rows", "stores", "by_campaign", "by_store"):
                for entry in result.get(attr, []):
                    entry["sid"] = aliases.get(entry["sid"], entry["sid"])
            if "scope" in result:
                result["scope"]["sids"] = ids
        result.update(fetched=snap.get("fetched"), window=store_boards._window(snap),
                      basis=report, requested_days=None if kind == "inventory" else days)
        partial = (snap.get("skipped") or result.get("incomplete") or result.get("without_asin")
                   or result.get("quality") == "partial")
        result["quality"] = ("missing" if not snap["fetched"] or not snap["rows"] else
                             "stale" if snap.get("stale")
                             else "partial" if partial else "complete")
        if result.get("provisional") and result["quality"] == "complete":
            result["quality"] = "provisional"
            result["note"] = "报表包含读取时尚未结束的业务日，不能当作最终业绩"
        if kind == "profit" and result["days"] != days:
            result["note"] = result.get("note", "") + "结算报表只覆盖所示实际区间，不能当作所请求天数的利润"
            if result["quality"] == "complete":
                result["quality"] = "partial"
        shop_reports.check_grant(rev)
    elif kind == "ads":
        result = await ads_board_service.board(ids, days=days, caller="tool")
    elif kind == "profit":
        result = await insights.profit(ids, days=days)
    else:
        result = await insights.inventory(ids, target_days=target, warn_days=warn)
    scope = result.get("stores", result.get("by_store", []))
    if ids and set(ids) != {s["sid"] for s in scope}:
        raise ServiceError(422, "所选店铺不在此报表授权范围内")
    if result.get("quality") != "complete":
        result["note"] = result.get("note") or "该来源报表缺失、过期或不完整，请先刷新。已暂停行动建议。"
    if kind == "ads":
        result.setdefault("attribution_window", None)
        result["metric_note"] = "广告报表日期不代表归因窗口或结清日期。活动、投放和搜索词包含重叠业绩，不可叠加。"
        if not result["attribution_window"]:
            result["metric_note"] += "归因尚未核实，暂停调价、否词和停投建议。"
            result["metric_quality"] = "unverified_attribution"
            if not result.get("note"):
                result["note"] = "归因未核实，当前数据只供复盘。"
    if kind == "profit":
        result["metric_note"] = ("利润按领星结算报表实际期间，店铺含未归属 ASIN 的费用。不得以商品行代替店铺合计，"
                                 "也不得把结算毛利视为订单毛利或贡献利润。")
    if kind == "inventory":
        result["metric_note"] = "日均为库存与历史可售天数推算值，不能作为实际订单量。"
        result["rows"] = [r for r in result["rows"] if not r.get("dormant")]
    return {**result, "source": mode}
