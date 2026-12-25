"""我的店铺 · 利润与库存。

OpenAPI 路径使用领星**已经接好、已经实签核实过**的两个数据集：

* ``asin_profit`` —— ``/bd/profit/statistics/open/asin/list``。领星限制单次跨度
  ≤ 7 天。字段只用 ivyea-ops 与 ivyea-agent 两边都按同一契约解析过的四个：
  ``totalSalesAmount`` / ``totalAdsCost`` / ``grossProfit`` / ``grossRate``。
  毛利是领星按它那边配置的成本、佣金、FBA 费算好的，这里不自己重算 —— 同一个数
  在两个系统里两套算法，迟早对不上。
* ``fba_stock`` —— ``/erp/sc/routing/fba/fbaStock/fbaList``。字段从 2026-09 的真实
  缓存里逐个核对过（50+ 个），这里只用其中意义明确的那些。

两条必须守住的事
----------------
1. **不跨币种求和。** 一个账号下有 UK/JP/US 店，GBP 和 JPY 直接相加没有意义。
   汇总一律按店铺（= 币种）分组，界面上逐店显示。
2. **连不上领星时退回最近一次缓存，并且照实说。** 返回里的 ``stale`` 写明失败原因，
   ``synced_at`` 写明数据是哪天的 —— 旧数据不能冒充新数据。

补货建议是**估算**：日均销量 = 可售 ÷ 亚马逊给的历史可售天数（``historical_days_of_supply``），
建议量 = 日均 × 目标覆盖天数 − (可售 + 在途)。没有可售天数的 SKU 不给建议，宁缺毋滥。
"""
from __future__ import annotations

import json as _json
import logging
import math
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import marketplaces as _mkt
from app.services import lingxing_data as _data
from app.services import lingxing_openapi as _openapi
from app.services import lingxing_service as _gw

logger = logging.getLogger("ivyea.services.store_insights")

#: 库存 / 利润都不是秒级变化的数据；30 分钟缓存足够，也护住领星的限流（~340ms/次）。
_TTL_S = 1800
#: 每页条数。fbaList 的真实调用一直用 50，没验证过更大的页，不冒这个险。
_INV_PAGE = 50
#: 每店最多翻这么多页（50 × 40 = 2000 个 SKU），防止一个异常的 total 把限流打满。
_INV_MAX_PAGES = 40
_PROFIT_PAGE = 200
_PROFIT_MAX_PAGES = 10


def _f(v: Any) -> Optional[float]:
    """领星的数字常以字符串出现（"0.00"）；空串 / None / 非数字 → None。"""
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _i(v: Any) -> int:
    x = _f(v)
    return int(x) if x is not None else 0


# ── 店铺 ─────────────────────────────────────────────────────────────────────

async def _stores(sids: Optional[List[int]], *, force: bool,
                  stale: List[str]) -> Dict[int, Dict[str, Any]]:
    """sid → 店铺元数据（名称、币种、站点）。连不上时退回缓存。"""
    try:
        res = await _data.fetch_dataset("sellers", {}, force=force, caller="store_insights")
        rows = res.get("rows") or []
    except (_gw.LingXingError, ValueError) as exc:
        hit = _data.latest_cached("sellers")
        if not hit:
            raise
        stale.append(str(exc))
        rows = hit["rows"] or []
    out: Dict[int, Dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        meta = _mkt.store_meta(row)
        sid = meta["sid"]
        if not isinstance(sid, int):
            continue
        if sids and sid not in sids:
            continue
        out[sid] = meta
    return out


async def _pages(dataset: str, base: Dict[str, Any], *, page: int, max_pages: int,
                 force: bool, match: Callable[[Dict[str, Any]], bool],
                 stale: List[str]) -> Tuple[List[Dict[str, Any]], str]:
    """翻页拉完一个店的数据。返回 (rows, 最早的 synced_at)。

    第一页就失败：退回这个店最近一次的缓存（只有第一页，所以只是部分数据 —— 由
    调用方在 stale 里说明）。中途某页失败：保留已经拿到的，记一笔，不整店作废。
    """
    out: List[Dict[str, Any]] = []
    synced = ""
    # 刚确认过连不上（1 分钟内）就别再挨个店去撞令牌接口了：11 个店就是 11 次
    # 注定失败的调用，还会占掉领星的限流配额。直接走缓存。
    if not force and _recently_failed():
        hit = _data.latest_cached(dataset, match)
        if hit:
            stale.append(_openapi.connection_state().get("error") or "领星连接失败")
            rows = hit["rows"] if isinstance(hit["rows"], list) else []
            return [r for r in rows if isinstance(r, dict)], hit["synced_at"]
    for i in range(max_pages):
        params = {**base, "length": page, "offset": i * page}
        try:
            res = await _data.fetch_dataset(dataset, params, ttl=_TTL_S, force=force,
                                            caller="store_insights")
        except (_gw.LingXingError, ValueError) as exc:
            if i == 0:
                hit = _data.latest_cached(dataset, match)
                if not hit:
                    raise
                stale.append(str(exc))
                rows = hit["rows"] if isinstance(hit["rows"], list) else []
                return [r for r in rows if isinstance(r, dict)], hit["synced_at"]
            stale.append(f"第 {i + 1} 页起读取失败：{exc}")
            break
        rows = res.get("rows")
        rows = rows if isinstance(rows, list) else []
        out.extend(r for r in rows if isinstance(r, dict))
        if not synced or (res.get("synced_at") or "") < synced:
            synced = res.get("synced_at") or synced
        if len(rows) < page:
            break
    return out, synced


def _recently_failed(window_s: float = 60.0) -> bool:
    st = _openapi.connection_state()
    return st.get("ok") is False and (time.time() - float(st.get("checked_at") or 0)) < window_s


# ── 库存 ─────────────────────────────────────────────────────────────────────

def _inventory_row(r: Dict[str, Any], store: Dict[str, Any], *,
                   target_days: int, warn_days: int) -> Dict[str, Any]:
    fulfillable = _i(r.get("afn_fulfillable_quantity"))
    inbound = (_i(r.get("afn_inbound_shipped_quantity"))
               + _i(r.get("afn_inbound_receiving_quantity"))
               + _i(r.get("afn_inbound_working_quantity")))
    reserved = _i(r.get("afn_reserved_quantity"))
    unsellable = _i(r.get("afn_unsellable_quantity"))
    days_supply = _f(r.get("historical_days_of_supply"))
    # 日均销量只能从「可售 ÷ 可售天数」反推；两者任一为 0 就推不出来。
    velocity = (fulfillable / days_supply) if (days_supply and days_supply > 0 and fulfillable > 0) else None
    cover_days = ((fulfillable + inbound) / velocity) if velocity else None
    restock = None
    if velocity:
        need = velocity * target_days - (fulfillable + inbound)
        restock = int(math.ceil(need)) if need > 0 else 0
    excess = _f(r.get("estimated_excess_quantity")) or 0.0
    age_365 = _i(r.get("inv_age_365_plus_days"))
    age_181 = (_i(r.get("inv_age_181_to_270_days")) + _i(r.get("inv_age_271_to_365_days")))

    if fulfillable == 0 and inbound == 0 and reserved == 0:
        status = "out"          # 断货
    elif cover_days is not None and cover_days < warn_days:
        status = "low"          # 快断货
    elif excess > 0 or age_365 > 0:
        status = "excess"       # 冗余 / 长库龄
    else:
        status = "ok"

    return {
        "sid": store["sid"],
        "store": store["name"],
        "currency": store["currency"],
        "msku": str(r.get("msku") or r.get("sku") or ""),
        "asin": str(r.get("asin") or ""),
        "name": str(r.get("product_name") or r.get("name") or ""),
        "image": str(r.get("product_image") or ""),
        "fulfillable": fulfillable,
        "inbound": inbound,
        "reserved": reserved,
        "unsellable": unsellable,
        "days_of_supply": days_supply,
        "daily_sales": round(velocity, 2) if velocity else None,
        "cover_days": round(cover_days, 1) if cover_days is not None else None,
        "restock": restock,
        "excess": int(excess),
        "age_181_365": age_181,
        "age_365_plus": age_365,
        "storage_next_month": _f(r.get("estimated_storage_cost_next_month")),
        "health": str(r.get("fba_inventory_level_health_status") or ""),
        "recommended_action": str(r.get("recommended_action") or ""),
        "sell_through": _f(r.get("sell_through")),
        "status": status,
        # 全零行：没库存、没在途、推不出销量 —— 通常是早就下架的老 SKU。
        "dormant": fulfillable == 0 and inbound == 0 and reserved == 0 and unsellable == 0 and not velocity,
    }


async def inventory(sids: Optional[List[int]] = None, *, target_days: int = 60,
                    warn_days: int = 21, force: bool = False) -> Dict[str, Any]:
    target_days = max(7, min(int(target_days or 60), 365))
    warn_days = max(1, min(int(warn_days or 21), 180))
    stale: List[str] = []
    stores = await _stores(sids, force=force, stale=stale)
    rows: List[Dict[str, Any]] = []
    per_store: List[Dict[str, Any]] = []
    oldest = ""
    for sid, meta in stores.items():
        def match(p: Dict[str, Any], _sid: int = sid) -> bool:
            return str(p.get("sid")) == str(_sid) and int(p.get("offset") or 0) == 0
        try:
            raw, synced = await _pages("fba_stock", {"sid": str(sid)}, page=_INV_PAGE,
                                       max_pages=_INV_MAX_PAGES, force=force,
                                       match=match, stale=stale)
        except (_gw.LingXingError, ValueError) as exc:
            per_store.append({"sid": sid, "store": meta["name"], "error": str(exc)})
            continue
        store_rows = [_inventory_row(r, meta, target_days=target_days, warn_days=warn_days) for r in raw]
        rows.extend(store_rows)
        per_store.append(inventory_store({**meta, 'sid': sid}, store_rows, synced))
        if synced and (not oldest or synced < oldest):
            oldest = synced

    return inventory_result(rows, per_store, oldest, target_days, warn_days, stale)


# 本机数据仓和 OpenAPI 共用相同的计算口径和返回结构。
def inventory_store(meta, store_rows, synced):
    live = [x for x in store_rows if not x["dormant"]]
    storage = [x["storage_next_month"] for x in live if x["storage_next_month"] is not None]
    return {
        "sid": meta["sid"], "store": meta["name"], "currency": meta["currency"],
        "skus": len(live), "dormant": len(store_rows) - len(live),
        "out": sum(1 for x in live if x["status"] == "out"),
        "low": sum(1 for x in live if x["status"] == "low"),
        "excess": sum(1 for x in live if x["status"] == "excess"),
        "storage_next_month": round(sum(storage), 2) if storage else None,
        "synced_at": synced,
    }


def inventory_result(rows, per_store, oldest, target_days, warn_days, stale):
    order = {"out": 0, "low": 1, "excess": 2, "ok": 3}
    rows.sort(key=lambda x: (x["dormant"], order.get(x["status"], 9),
                             x["cover_days"] if x["cover_days"] is not None else 1e9))
    live = [x for x in rows if not x["dormant"]]
    return {
        "rows": rows,
        "stores": per_store,
        "summary": {
            "skus": len(live),
            "out": sum(1 for x in live if x["status"] == "out"),
            "low": sum(1 for x in live if x["status"] == "low"),
            "excess": sum(1 for x in live if x["status"] == "excess"),
            "restock_skus": sum(1 for x in live if x["restock"]),
            "dormant": len(rows) - len(live),
        },
        "params": {"target_days": target_days, "warn_days": warn_days},
        "synced_at": oldest,
        "stale": "；".join(dict.fromkeys(stale)) if stale else "",
    }


# ── 利润 ─────────────────────────────────────────────────────────────────────

def _profit_row(r: Dict[str, Any], store: Dict[str, Any]) -> Dict[str, Any]:
    sales = _f(r.get("totalSalesAmount"))
    ads = _f(r.get("totalAdsCost"))
    profit = _f(r.get("grossProfit"))
    rate = _f(r.get("grossRate"))
    # grossRate 领星给的是百分数还是小数没有文档写清；按值域判断：> 1.5 视为百分数。
    if rate is not None and abs(rate) > 1.5:
        rate = rate / 100
    if rate is None and profit is not None and sales:
        rate = profit / sales
    return {
        "sid": store["sid"],
        "store": store["name"],
        "currency": store["currency"],
        "asin": str(r.get("asin") or ""),
        "sales": round(sales, 2) if sales is not None else None,
        "ads_cost": round(ads, 2) if ads is not None else None,
        "profit": round(profit, 2) if profit is not None else None,
        "margin": round(rate, 4) if rate is not None else None,
        # TACoS：广告花费占总销售额。比 ACOS 更能说明广告在吃掉多少利润。
        "tacos": round(ads / sales, 4) if (ads is not None and sales) else None,
    }


async def profit(sids: Optional[List[int]] = None, *, days: int = 7,
                 force: bool = False) -> Dict[str, Any]:
    days = max(1, min(int(days or 7), 7))     # 领星限制单次跨度 ≤ 7 天
    stale: List[str] = []
    stores = await _stores(sids, force=force, stale=stale)
    rows: List[Dict[str, Any]] = []
    per_store: List[Dict[str, Any]] = []
    window = ""
    for sid, meta in stores.items():
        base = {"sids": [sid], "startDate": f"-{days}d", "endDate": "-1d"}

        def match(p: Dict[str, Any], _sid: int = sid) -> bool:
            got = p.get("sids")
            return isinstance(got, list) and [str(x) for x in got] == [str(_sid)] \
                and int(p.get("offset") or 0) == 0
        try:
            raw, synced = await _pages("asin_profit", base, page=_PROFIT_PAGE,
                                       max_pages=_PROFIT_MAX_PAGES, force=force,
                                       match=match, stale=stale)
        except (_gw.LingXingError, ValueError) as exc:
            per_store.append({"sid": sid, "store": meta["name"], "error": str(exc)})
            continue
        store_rows = [_profit_row(r, meta) for r in raw]
        store_rows = [x for x in store_rows if x["asin"]]
        rows.extend(store_rows)
        per_store.append(profit_store({**meta, 'sid': sid}, store_rows, synced))
    if stores:
        window = f"近 {days} 天（不含今天）"
    return profit_result(rows, per_store, window, days, stale)


def profit_store(meta, store_rows, synced):
    sales = sum(x["sales"] or 0 for x in store_rows)
    ads = sum(x["ads_cost"] or 0 for x in store_rows)
    prof = sum(x["profit"] or 0 for x in store_rows)
    return {
        "sid": meta["sid"], "store": meta["name"], "currency": meta["currency"],
        "asins": len(store_rows),
        "sales": round(sales, 2), "ads_cost": round(ads, 2), "profit": round(prof, 2),
        "margin": round(prof / sales, 4) if sales else None,
        "tacos": round(ads / sales, 4) if sales else None,
        "losing": sum(1 for x in store_rows if (x["profit"] or 0) < 0),
        "synced_at": synced,
    }


def profit_result(rows, per_store, window, days, stale):
    rows.sort(key=lambda x: (x["profit"] if x["profit"] is not None else 0))
    return {
        "rows": rows,
        "stores": per_store,
        "summary": {
            "asins": len(rows),
            "losing": sum(1 for x in rows if (x["profit"] or 0) < 0),
            "stores": len([s for s in per_store if "error" not in s]),
        },
        "window": window,
        "days": days,
        "stale": "；".join(dict.fromkeys(stale)) if stale else "",
    }


# ── 单个 ASIN（给 ASIN 详情页用：只读缓存，不发起新的领星调用）────────────────

def cached_for_asin(asin: str) -> Dict[str, Any]:
    """在已有缓存里找这个 ASIN 的库存与利润。详情页打开时不该替用户烧领星配额。"""
    asin = (asin or "").strip().upper()
    out: Dict[str, Any] = {"inventory": [], "profit": [], "inventory_synced_at": "", "profit_synced_at": ""}
    for dataset, key in (("fba_stock", "inventory"), ("asin_profit", "profit")):
        try:
            conn = _gw.connect()
            try:
                cur = conn.execute(
                    "SELECT payload_json, synced_at FROM lingxing_cache WHERE dataset=? "
                    "AND payload_json LIKE ? ORDER BY synced_at DESC LIMIT 20",
                    (dataset, f"%{asin}%"))
                hits = cur.fetchall()
            finally:
                conn.close()
        except Exception:
            logger.debug("cached_for_asin(%s) 读缓存失败", dataset, exc_info=True)
            continue
        seen = set()
        for payload_json, synced_at in hits:
            try:
                rows = _data._extract_rows(_json.loads(payload_json))
            except Exception:
                continue
            for r in rows if isinstance(rows, list) else []:
                if not isinstance(r, dict) or str(r.get("asin") or "").upper() != asin:
                    continue
                ident = (r.get("msku") or r.get("sid") or r.get("storeName"), dataset)
                if ident in seen:
                    continue
                seen.add(ident)
                store = {"sid": r.get("sid"), "name": str(r.get("storeName") or r.get("wname") or ""),
                         "currency": ""}
                if dataset == "fba_stock":
                    out[key].append(_inventory_row(r, store, target_days=60, warn_days=21))
                else:
                    out[key].append(_profit_row(r, store))
                if not out[f"{key}_synced_at"]:
                    out[f"{key}_synced_at"] = synced_at
    return out
