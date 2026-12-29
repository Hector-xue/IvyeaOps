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
   汇总一律按店铺和有证据的币种分组，界面上逐店显示。
2. **连不上领星时退回最近一次缓存，并且照实说。** 返回里的 ``stale`` 写明失败原因，
   ``synced_at`` 写明数据是哪天的 —— 旧数据不能冒充新数据。

补货建议是**估算**：日均销量 = 可售 ÷ 亚马逊给的历史可售天数（``historical_days_of_supply``），
建议量 = 日均 × 目标覆盖天数 − (可售 + 在途)。没有可售天数的 SKU 不给建议，宁缺毋滥。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
import math
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import marketplaces as _mkt
from app.core.errors import ServiceError
from app.services import lingxing_data as _data
from app.services import lingxing_openapi as _openapi
from app.services import lingxing_service as _gw
from app.services.bi import ownership
from app.services.report_currency import declared, strict_sum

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
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) and abs(x) <= 10**13 else None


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
        if res.get("errors") or res.get("partial"):
            stale.append("数据不完整，账号授权范围未能全部确认")
    except (_gw.LingXingError, ValueError) as exc:
        hit = _data.latest_cached("sellers")
        if not hit:
            raise
        stale.append(str(exc))
        rows = hit["rows"] or []
    out: Dict[int, Dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        meta = _mkt.store_meta(row)
        meta["currency"] = ""  # 站点币种不能证明报表原币
        sid = meta["sid"]
        if not isinstance(sid, int):
            continue
        if sids and sid not in sids:
            continue
        if sid in out:
            raise ServiceError(409, "授权清单包含重复的店铺编号")
        out[sid] = meta
    if sids is not None and (not sids or set(sids) != set(out)):
        raise ServiceError(422, "部分店铺不在当前账号授权范围，请重新选择")
    return out


class _PageSeries:
    """看板和详情均从第 0 页开始校验，按已接收行数推进。"""

    def __init__(self):
        self.rows = []
        self.expected = None
        self.seen = set()

    def add(self, rows, total, length):
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("页面格式异常")
        if total is not None:
            if self.expected is not None and total != self.expected:
                raise ValueError("翻页时记录总数变化")
            self.expected = total
        # 同商品可能分布在多个仓，只有跨页完全相同的记录才判定为重复回放。
        keys = {ownership.digest(r) for r in rows}
        if self.seen.intersection(keys):
            raise ValueError("与先前页面有重复记录")
        count = len(self.rows) + len(rows)
        if self.expected is not None and (count > self.expected or (not rows and count < self.expected)):
            raise ValueError("页数和总行数不符")
        self.seen.update(keys)
        self.rows.extend(rows)
        return count == self.expected or (self.expected is None and len(rows) < length)


async def _pages(dataset: str, base: Dict[str, Any], *, page: int, max_pages: int,
                 force: bool, match: Callable[[Dict[str, Any]], bool],
                 stale: List[str]) -> Tuple[List[Dict[str, Any]], str]:
    """离线从相同参数、相同窗口的第一页连续回放，不能拼接不同日期。"""
    series = _PageSeries()
    first, anchor = "", None
    offline = not force and _recently_failed()
    for i in range(max_pages):
        offset = len(series.rows)
        params = {**base, "length": page, "offset": offset}
        if not offline:
            try:
                res = await _data.fetch_dataset(dataset, params, ttl=_TTL_S, force=force,
                                                caller="store_insights", page_anchor=first)
            except (_gw.LingXingError, ValueError) as exc:
                if i:
                    stale.append(f"数据不完整，第 {i + 1} 页读取失败 · {exc}")
                    break
                stale.append(str(exc))
                offline = True
        if offline:
            if not i:
                stale.append(_openapi.connection_state().get("error") or "领星连接失败，展示缓存")
                res = _data.latest_cached(dataset, match)
                if not res:
                    raise ValueError("领星连接失败，未找到可用缓存")
                anchor = res.get("params") or {}
                page = int(anchor.get("length") or page)
            else:
                res = _data.latest_cached(dataset, lambda p: p == {**anchor, "offset": offset}, page_anchor=first)
                if not res or res.get("params") != {**anchor, "offset": offset}:
                    stale.append(f"缓存不完整，缺少第 {i + 1} 页")
                    break
        if res.get("errors") or res.get("partial"):
            stale.append("数据不完整，账号授权范围未能全部确认")
            break
        if not i:
            first = res.get("synced_at") or ""
        try:
            if series.add(res.get("rows"), res.get("total"), page):
                break
        except ValueError as exc:
            stale.append(f"数据不完整，第 {i + 1} 页{exc}")
            break
    else:
        stale.append("数据不完整，已达翻页上限")
    return series.rows, first


def _recently_failed(window_s: float = 60.0) -> bool:
    st = _openapi.connection_state()
    return st.get("ok") is False and (time.time() - float(st.get("checked_at") or 0)) < window_s


# ── 库存 ─────────────────────────────────────────────────────────────────────

def _inventory_row(r: Dict[str, Any], store: Dict[str, Any], *,
                   target_days: int, warn_days: int) -> Dict[str, Any]:
    def count(field):
        value = _f(r.get(field))
        return int(value) if value is not None and value >= 0 and value.is_integer() else None

    fulfillable = count("afn_fulfillable_quantity")
    # 网页提供在途合计。API 三个独立阶段必须齐全，不能把缺少的阶段当零。
    parts = [count("afn_inbound_" + stage + "_quantity") for stage in ("shipped", "receiving", "working")]
    inbound = (count("web_inbound_total") if "web_inbound_total" in r else
               sum(parts) if None not in parts else None)
    reserved = count("afn_reserved_quantity")
    unsellable = count("afn_unsellable_quantity")
    try:
        unit = declared(r)
    except ValueError:
        unit = ""
    days_supply = _f(r.get("historical_days_of_supply"))
    # 日均销量只能从「可售 ÷ 可售天数」反推；两者任一为 0 就推不出来。
    velocity = (fulfillable / days_supply) if (days_supply and days_supply > 0 and fulfillable and fulfillable > 0) else None
    cover_days = ((fulfillable + inbound) / velocity) if velocity and inbound is not None else None
    restock = None
    if velocity and inbound is not None:
        need = velocity * target_days - (fulfillable + inbound)
        restock = int(math.ceil(need)) if need > 0 else 0
    excess = _f(r.get("estimated_excess_quantity")) or 0.0
    age_365 = _i(r.get("inv_age_365_plus_days"))
    age_181 = (_i(r.get("inv_age_181_to_270_days")) + _i(r.get("inv_age_271_to_365_days")))

    transfer = _i(r.get("pending_transfer"))
    other = any(_i(r.get(key)) for key in ("total_stock", "usable", "awd_stock", "awd_total", "merchant"))
    dormant = not any((fulfillable, inbound, reserved, unsellable, transfer, other, velocity, excess,
                       age_365, age_181, days_supply, _f(r.get("sell_through"))))
    if fulfillable is None or inbound is None:
        status, dormant = "unknown", False
    elif not fulfillable:
        status = ("inbound" if inbound else "transfer" if transfer else "reserved" if reserved else
                  "unsellable" if unsellable else "dormant" if dormant else "out")
    elif cover_days is not None and cover_days < warn_days:
        status = "low"          # 快断货
    elif excess > 0 or age_365 > 0:
        status = "excess"       # 冗余 / 长库龄
    else:
        status = "ok"

    return {
        "sid": store["sid"],
        "store": store["name"],
        "currency": unit,
        "msku": str(r.get("msku") or r.get("sku") or ""),
        "asin": str(r.get("asin") or ""),
        "name": str(r.get("product_name") or r.get("name") or ""),
        "image": str(r.get("product_image") or ""),
        "fulfillable": fulfillable,
        "inbound": inbound,
        "reserved": reserved,
        "unsellable": unsellable,
        "days_of_supply": days_supply,
        "daily_sales": velocity,
        "cover_days": cover_days,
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
        "dormant": dormant, "pending_transfer": transfer,
    }


async def inventory(sids: Optional[List[int]] = None, *, target_days: int = 60,
                    warn_days: int = 21, force: bool = False) -> Dict[str, Any]:
    target_days = max(7, min(int(target_days or 60), 365))
    warn_days = max(1, min(int(warn_days or 21), 180))
    stale: List[str] = []
    stores = await _stores(sids, force=force, stale=stale)
    scope = _data._cache_scope("fba_stock")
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

    if scope != _data._cache_scope("fba_stock"):
        raise ServiceError(409, "领星账号已变化，请刷新页面")
    return inventory_result(rows, per_store, oldest, target_days, warn_days, stale)


# 本机数据仓和 OpenAPI 共用相同的计算口径和返回结构。
def inventory_store(meta, store_rows, synced):
    live = [x for x in store_rows if not x["dormant"]]
    units = {x.get("currency") for x in live}
    currency = next(iter(units)) if len(units) == 1 else ""
    storage = strict_sum(live, "storage_next_month") if currency else None
    return {
        "sid": meta["sid"], "store": meta["name"], "currency": currency,
        "skus": len(live), "dormant": len(store_rows) - len(live),
        "out": sum(1 for x in live if x["status"] == "out"),
        "low": sum(1 for x in live if x["status"] == "low"),
        "excess": sum(1 for x in live if x["status"] == "excess"),
        "storage_next_month": storage,
        "synced_at": synced,
    }


def inventory_result(rows, per_store, oldest, target_days, warn_days, stale):
    order = {"out": 0, "low": 1, "transfer": 2, "inbound": 3, "reserved": 4, "unsellable": 5, "excess": 6, "ok": 7}
    if stale or any(s.get("error") for s in per_store):
        for row in rows:
            row["restock"] = None
    rows.sort(key=lambda x: (x["dormant"], order.get(x["status"], 9),
                             x["cover_days"] if x["cover_days"] is not None else 1e9))
    live = [x for x in rows if not x["dormant"]]
    gaps = sum(x["status"] == "unknown" for x in live)
    return {
        "incomplete": gaps,
        "note": f"{gaps} 行可售或在途未齐，已暂停对应补货建议" if gaps else "",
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
        "quality": "partial" if any(s.get("error") for s in per_store) or any("不完整" in s for s in stale)
                   else "stale" if stale else "partial" if gaps else "complete" if per_store else "missing",
        "stale": "；".join(dict.fromkeys(stale)) if stale else "",
    }


# ── 利润 ─────────────────────────────────────────────────────────────────────

def _profit_row(r: Dict[str, Any], store: Dict[str, Any]) -> Dict[str, Any]:
    sales = _f(r.get("totalSalesAmount"))
    ads = _f(r.get("totalAdsCost"))
    profit = _f(r.get("grossProfit"))
    try:
        currency = declared(r) if any(k in r for k in ("currency", "currency_code", "currencyCode")) else store["currency"]
    except ValueError:
        currency = ""
    rate = profit / sales if currency and sales and profit is not None else None
    return {
        "sid": store["sid"],
        "store": store["name"],
        "currency": currency,
        "asin": str(r.get("asin") or ""),
        "sales": sales,
        "ads_cost": ads,
        "profit": profit,
        "margin": rate,
        # TACoS：广告花费占总销售额。比 ACOS 更能说明广告在吃掉多少利润。
        "tacos": ads / sales if (currency and ads is not None and sales) else None,
    }


async def profit(sids: Optional[List[int]] = None, *, days: int = 7,
                 force: bool = False) -> Dict[str, Any]:
    days = max(1, min(int(days or 7), 7))     # 领星限制单次跨度 ≤ 7 天
    stale: List[str] = []
    stores = await _stores(sids, force=force, stale=stale)
    scope = _data._cache_scope("fba_stock")
    rows: List[Dict[str, Any]] = []
    per_store: List[Dict[str, Any]] = []
    window = ""
    for sid, meta in stores.items():
        from app.services.bi.business_time import zone
        today = datetime.now(zone(meta)).date()
        base = {"sids": [sid], "startDate": (today - timedelta(days=days)).isoformat(),
                "endDate": (today - timedelta(days=1)).isoformat()}

        def match(p: Dict[str, Any], _sid: int = sid) -> bool:
            got = p.get("sids")
            return isinstance(got, list) and [str(x) for x in got] == [str(_sid)] and p.get("startDate") == base["startDate"] and p.get("endDate") == base["endDate"] \
                and int(p.get("offset") or 0) == 0
        try:
            raw, synced = await _pages("asin_profit", base, page=_PROFIT_PAGE,
                                       max_pages=_PROFIT_MAX_PAGES, force=force,
                                       match=match, stale=stale)
        except (_gw.LingXingError, ValueError) as exc:
            per_store.append({"sid": sid, "store": meta["name"], "error": str(exc)})
            continue
        store_rows = [_profit_row(r, meta) for r in raw]
        rows.extend(x for x in store_rows if x["asin"])
        groups = {}
        for entry in store_rows:
            groups.setdefault(entry["currency"], []).append(entry)
        for code, group in (groups or {"": []}).items():
            per_store.append(profit_store({**meta, "sid": sid, "currency": code}, group, synced))
    if stores:
        window = f"近 {days} 天（不含今天）"
    if scope != _data._cache_scope("fba_stock"):
        raise ServiceError(409, "领星账号已变化，请刷新页面")
    return profit_result(rows, per_store, window, days, stale)


def profit_store(meta, store_rows, synced):
    sales = strict_sum(store_rows, "sales")
    ads = strict_sum(store_rows, "ads_cost")
    prof = strict_sum(store_rows, "profit")
    identified = [x for x in store_rows if x.get("asin")]
    return {
        "sid": meta["sid"], "store": meta["name"], "currency": meta["currency"],
        "asins": len(identified), "without_asin": len(store_rows) - len(identified),
        "sales": sales, "ads_cost": ads, "profit": prof,
        "margin": round(prof / sales, 4) if meta["currency"] and sales and prof is not None else None,
        "tacos": round(ads / sales, 4) if meta["currency"] and sales and ads is not None else None,
        "losing": sum(1 for x in identified if x["profit"] is not None and x["profit"] < 0),
        "synced_at": synced,
    }


def profit_result(rows, per_store, window, days, stale):
    rows.sort(key=lambda x: (x["currency"], x["profit"] is None, x["profit"]))
    incomplete = sum(not r.get("currency") or any(r.get(k) is None for k in ("sales", "ads_cost", "profit"))
                     for r in rows)
    incomplete_store = any(not r.get("currency") or r.get("without_asin")
                           or any(r.get(k) is None for k in ("sales", "ads_cost", "profit")) for r in per_store)
    return {
        "rows": rows,
        "stores": per_store,
        "summary": {
            "asins": len(rows),
            "losing": sum(1 for x in rows if (x["profit"] or 0) < 0),
            "stores": len({s["sid"] for s in per_store if "error" not in s}),
        },
        "window": window,
        "days": days, "incomplete": incomplete,
        "without_asin": sum(s.get("without_asin", 0) for s in per_store),
        "note": "币种、金额或商品归属不完整，请核对原表，暂停相关行动建议。" if incomplete or incomplete_store else "",
        "quality": "partial" if incomplete or incomplete_store or any("不完整" in s for s in stale)
                   else "stale" if stale else "complete" if per_store else "missing",
        "stale": "；".join(dict.fromkeys(stale)) if stale else "",
    }


# ── 单个 ASIN（给 ASIN 详情页用：只读缓存，不发起新的领星调用）────────────────

def _cached_series(conn, dataset, params, first, payload, scope):
    """仅沿同一店铺、日期、分页参数及首屏时间的连续页读取，保留可信前缀。"""
    series = _PageSeries()
    limit = _INV_MAX_PAGES if dataset == "fba_stock" else _PROFIT_MAX_PAGES
    for _ in range(limit):
        try:
            _data._check_store_rows(dataset, params, payload)
            if series.add(_data._report_rows(dataset, payload), _data._reported_total(payload), params["length"]):
                return series.rows, ""
        except ValueError as exc:
            return series.rows, f"缓存不完整，{exc}"
        next_key = _data._params_hash(dataset, {**params, "offset": len(series.rows)})
        hit = conn.execute("SELECT payload_json FROM lingxing_cache WHERE dataset=? AND params_hash=?",
                           (dataset, next_key)).fetchone()
        payload = _data._cached_payload(hit[0], scope, first) if hit else None
        if payload is None:
            return series.rows, "缓存不完整，缺少本次同步的后续页"
    return series.rows, "缓存不完整，已达翻页上限"


def _asin_pages(dataset, valid, scope):
    # 即使新首屏完全没有目标 ASIN，也必须用它决定是否继续找后续页。
    pending = set(valid)
    if not pending:
        return
    try:
        conn = _gw.connect()
        try:
            conn.execute("BEGIN")
            for raw, key, first in conn.execute(
                    "SELECT params_json, params_hash, synced_at FROM lingxing_cache "
                    "WHERE dataset=? ORDER BY synced_at DESC", (dataset,)):
                params = json.loads(raw)
                if params.get("offset") != 0:
                    continue
                ids = (str(params["sid"]).split(",") if dataset == "fba_stock"
                       else params.get("sids") or pending)
                matched = pending.intersection(str(s).strip() for s in ids)
                if not matched:
                    continue
                hit = conn.execute("SELECT payload_json FROM lingxing_cache WHERE dataset=? AND params_hash=?",
                                   (dataset, key)).fetchone()
                payload = _data._cached_payload(hit[0], scope)
                if payload is None:
                    continue
                pending.difference_update(matched)
                rows, reason = _cached_series(conn, dataset, params, first, payload, scope)
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(first)).total_seconds()
                if age > _TTL_S or age < 0:
                    reason = reason or "店铺缓存已过期"
                yield matched, rows, first, reason
                if not pending:
                    break
        finally:
            conn.close()
    except Exception:
        logger.debug("cached_for_asin(%s) 读缓存失败", dataset, exc_info=True)
        raise ServiceError(503, "店铺报表缓存读取失败") from None


def cached_for_asin(asin: str, marketplace: str = "") -> Dict[str, Any]:
    """在已有缓存里找这个 ASIN 的库存与利润。详情页打开时不该替用户烧领星配额。"""
    asin = (asin or "").strip().upper()
    out: Dict[str, Any] = {"inventory": [], "profit": [], "inventory_synced_at": "", "profit_synced_at": ""}
    scope = _data._cache_scope("fba_stock")
    roster = _data.latest_cached("sellers") or {}
    valid = {}
    for row in roster.get("rows") or []:
        if not isinstance(row, dict) or "sid" not in row:
            continue
        sid = str(row["sid"])
        if sid in valid:
            raise ServiceError(409, "授权清单包含重复的店铺编号")
        valid[sid] = {**_mkt.store_meta(row), "code": ownership.site(row)}
    selected = {sid for sid, meta in valid.items() if not marketplace or meta["code"] == marketplace}
    warnings = []
    for dataset, key in (("fba_stock", "inventory"), ("asin_profit", "profit")):
        seen = set()
        for matched, rows, synced_at, reason in _asin_pages(dataset, selected, scope):
            if reason:
                warnings.append(reason)
            for r in rows:
                if not isinstance(r, dict) or str(r.get("asin") or "").upper() != asin:
                    continue
                meta = valid.get(str(r.get("sid")))
                if dataset == "asin_profit" and not r.get("sid") and r.get("storeName"):
                    matches = [s for s in valid.values() if s["name"] == r["storeName"]]
                    meta = matches[0] if len(matches) == 1 else None
                if not meta or str(meta["sid"]) not in matched:
                    continue
                # 同店同 SKU 可分属多个 FBA 仓库。重复旧缓存只保留同仓最新一条。
                depot = ""
                if dataset == "fba_stock":
                    depot = str(r.get("warehouse_id") or r.get("wid") or r.get("wname") or r.get("warehouse") or "")
                ident = (meta["sid"], r.get("msku") or r.get("sku"), depot,
                         _profit_row(r, {**meta, "currency": ""})["currency"] if dataset == "asin_profit" else "")
                if ident in seen:
                    continue
                seen.add(ident)
                label = " · ".join(filter(None, (meta["erp_account_name"], meta["name"] or str(meta["sid"]),
                                                  meta["code"], depot)))
                store = {**meta, "name": label, "currency": ""}
                if dataset == "fba_stock":
                    out[key].append(_inventory_row(r, store, target_days=60, warn_days=21))
                else:
                    entry = _profit_row(r, store)
                    if not entry["currency"]:
                        warnings.append("毛利币种无法核对，仅供查看单行原值")
                    out[key].append(entry)
                out[f"{key}_synced_at"] = synced_at  # 降序中最后命中的是所用数据的最早同步时间
    if scope != _data._cache_scope("fba_stock"):
        raise ServiceError(409, "领星账号已变化，请刷新页面")
    if warnings:
        out["stale"] = "；".join(dict.fromkeys(warnings)) + "，已暂停补货建议"
        for row in out["inventory"]:
            row["restock"] = None
    return out
