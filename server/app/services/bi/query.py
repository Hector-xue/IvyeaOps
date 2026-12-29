"""BI 查询：总览、按天趋势、按店铺 / ASIN / 父 ASIN 的明细、涨跌贡献、导出。

口径（写死在这里，别在前端再算一遍）
------------------------------------
* **比率一律「总和 ÷ 总和」重新算**，绝不对每天 / 每个 ASIN 的比率求平均：
  ACOS = 广告花费 ÷ 广告销售额；TACoS = 广告花费 ÷ 销售额；转化率 = 订单项 ÷ Sessions；
  订单项均额 = 销售额 ÷ 订单项；毛利率 = 订单毛利 ÷ 销售额；退款率 = 退款量 ÷ 销量。
* **毛利默认用「订单毛利」**（``predict_gross_profit``，按下单时估算）：按天看趋势时
  结算毛利要等结算才有，最近几天总是偏低。结算毛利（``gross_profit``）在利润页并列给出。
* **Buybox 按 Sessions 加权**；评分 / 评论数 / 排名 / 库存 / 可售天数这类时点指标取
  每店每组内**最后有匹配记录的一天**的值。父体可售仅加当天匹配的子体。
* **只汇总同币种金额**（统一显示时按日折算后求和，原报表模式按数据仓 ``currency`` 列），所以跨店铺可以直接相加。
  原币查询不跨单位求和，缺报价时相关金额保留空值。
* 某天某店还没同步到，和那天真的 0 销售是两回事：趋势里每天带 ``complete`` 标记。
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections import Counter
import csv
import io
from decimal import Decimal
from fractions import Fraction
import math
import re
import sqlite3
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.core.errors import ServiceError
from app.services.bi import business_time, fx, values, warehouse
from app.services.bi.warehouse import SUM_METRICS
from app.services.bi.ownership import parse_sids as parse_sids

_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: 明细表允许排序的列（防注入：排序列名只能从这里取）。
SORTABLE = {
    "amount", "net_amount", "order_items", "volume", "sessions_total", "page_views_total",
    "spend", "ad_sales_amount", "predict_gross_profit", "gross_profit", "return_count",
    "acos", "tacos", "cvr", "margin", "refund_rate", "aov", "roas", "buy_box", "amount_delta", "amount_change",
}

DIMS = {"asin", "parent", "store"}


def parse_range(start: str, end: str, *, business_end: str = "") -> Tuple[str, str]:
    """校验日期；缺省 = 截至昨天的近 30 天（今天的数据还在跑，放进来会把趋势尾巴拉低）。"""
    y = date.fromisoformat(business_end) if business_end else date.today() - timedelta(days=1)
    for raw in (start, end):
        if raw:
            try:
                if not _DAY_RE.fullmatch(raw) or not 2 <= date.fromisoformat(raw).year <= 9998:
                    raise ValueError
            except ValueError:
                raise ServiceError(422, "请选择有效的经营日期（年-月-日）") from None
    if not start:
        start = (y - timedelta(days=29)).isoformat()
    if not end:
        end = y.isoformat()
    if start > end:
        start, end = end, start
    # 上限一年：再长的区间在本地库里也跑得动，但趋势图会挤成一条线
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if (e - s).days > 365:
        start = (e - timedelta(days=365)).isoformat()
    try:
        prev_range(start, end)
    except OverflowError:
        raise ServiceError(422, "所选日期无法计算上期") from None
    return start, end


def business_range(start, end, stores):
    today = business_time.today(stores)
    yesterday = (today - timedelta(days=1)).isoformat()
    if end and not start:
        _, latest = parse_range(end, end)
        start = (date.fromisoformat(latest) - timedelta(days=29)).isoformat()
    first, last = parse_range(start, end, business_end=yesterday)
    if start and start != first or end and end != last or last > today.isoformat():
        raise ServiceError(422, "请选择截至站点今日、起止顺序正确且不超过 366 天的经营日期")
    return first, last


def prev_range(start: str, end: str) -> Tuple[str, str]:
    """紧挨着的上一段，等长。"""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    n = (e - s).days + 1
    return (s - timedelta(days=n)).isoformat(), (s - timedelta(days=1)).isoformat()


_view = ContextVar("bi_view", default=None)


@contextmanager
def use_view(view):
    """只在当前请求内使用指定的仓内快照，退出时恢复原读取器。"""
    token = _view.set(view)
    try:
        yield
    finally:
        _view.reset(token)


def _reader():
    return _view.get() or warehouse


def _can_compare(start, end, sids=None):
    # 与概览及明细共用本次快照中相同范围的日序列。本期有缺口时不再扫描上期。
    def ready(first, last):
        return all(d["complete"] and d["amount"] is not None for d in series(first, last, sids))

    return ready(start, end) and ready(*prev_range(start, end))


def _current_currency() -> str:
    display = fx.current.get()
    if display and (display.target or display.original):
        return display.target or display.original
    if _view.get() is not None:
        return _view.get().currency
    from app.services.bi import sync   # 延迟导入：sync 会拉起领星客户端
    return sync.currency()


def _where(start: str, end: str, sids: Optional[List[int]], alias: str = "", *, metadata=False) -> Tuple[str, List[Any]]:
    """bi_asin_daily 和 bi_sync_days 共用：两张表都有 day / sid / currency 列。"""
    a = f"{alias}." if alias else ""
    sql = f"{a}day >= ? AND {a}day <= ? AND {a}currency = ?"
    params: List[Any] = [start, end, _current_currency()]
    display = fx.current.get()
    if display and display.target:
        sql = f"{a}day >= ? AND {a}day <= ? AND {a}currency IN ({','.join('?' * len(values.CURRENCIES))})"
        params = [start, end, *values.CURRENCIES]
    if sids is not None and not sids:
        raise ServiceError(422, "请重新选择店铺")
    sids = _expected_sids(sids)
    if not metadata:
        # 兼容早期入库的无业务占位行。有数值的异常记录仍须参与核对。
        nonzero = " OR ".join(f"{a}{key} != 0" for key in SUM_METRICS)
        sql += f" AND ({a}asin NOT IN ('-', '--', '—', '') OR {nonzero})"
    if sids:
        sql += f" AND {a}sid IN ({','.join('?' * len(sids))})"
        params += list(sids)
    if _reader() is warehouse:
        clause, owners = warehouse.owner_filter(a, metadata=metadata)
        if not sids:
            # 早期离线账本可能只有日表。仅当从未存储店铺清单时供管理员核对，不能标 complete。
            sql += " AND NOT EXISTS (SELECT 1 FROM bi_stores)" if "offline" in owners else " AND 0"
        sql += " AND " + clause
        params.extend(owners)
    return sql, params


def _div(a: Any, b: Any) -> Optional[float]:
    if a is None or not b:
        return None
    value = float(a) / float(b)
    return value if math.isfinite(value) else None


def _coverage(m):
    missing = [k for k in SUM_METRICS if m.get(k) is None]
    if m.get("buy_box") is None and m.get("sessions_total"):
        missing.append("buy_box_percentage")
    m["missing_fields"] = missing
    m["metric_quality"] = "missing" if m.get("amount") is None else "partial" if missing else "complete"
    return m


def derive(m: Dict[str, Any]) -> Dict[str, Any]:
    """仅在两端字段覆盖同一范围且分母不为零时给出比率。"""
    out = dict.fromkeys(SUM_METRICS)
    out.update(m)
    g = out.get
    out.update(
        aov=_div(g("amount"), g("order_items")),
        cvr=_div(g("order_items"), g("sessions_total")),
        ad_cvr=_div(g("ad_order_quantity"), g("clicks")),
        ctr=_div(g("clicks"), g("impressions")),
        cpc=_div(g("spend"), g("clicks")),
        acos=_div(g("spend"), g("ad_sales_amount")),
        tacos=_div(g("spend"), g("amount")),
        roas=_div(g("ad_sales_amount"), g("spend")),
        ad_order_share=_div(g("ad_order_quantity"), g("order_items")),
        ad_sales_share=_div(g("ad_sales_amount"), g("amount")),
        margin=_div(g("predict_gross_profit"), g("amount")),
        settled_margin=_div(g("gross_profit"), g("amount")),
        refund_rate=_div(g("return_count"), g("volume")),
        return_rate=_div(g("return_goods_count"), g("volume")),
        buy_box=_div(m.get("_bb_weighted"), m.get("_bb_sessions")),
    )
    out.pop("_bb_weighted", None)
    out.pop("_bb_sessions", None)
    return _coverage(out)


_COUNTS = {"volume", "order_items", "sessions_total", "page_views_total", "impressions",
           "clicks", "ad_order_quantity", "return_count", "return_goods_count"}


def _sums() -> str:
    # COUNT 的范围必须与每个分母完全相同。不能只按已知商品求和。
    sums = []
    display = fx.current.get()
    for field in SUM_METRICS:
        aggregate = "SUM" if field in _COUNTS else "money_sum"
        expr = f"fx_amount(day,currency,{field})" if aggregate == "money_sum" and display and display.target else field
        if aggregate == "SUM" or sqlite3.sqlite_version_info < (3, 30, 0):
            sums.append(f"CASE WHEN COUNT({expr})=COUNT(*) THEN {aggregate}({expr}) END AS {field}")
            continue
        # 只有非零金额进入 Python 十进制累加器。先核全表字段与报价，空表、缺值、
        # 缺报价仍为空。所有金额列共用相同的报价检查，零销售日也须有报价。
        rates = " AND COUNT(fx_amount(day,currency,0))=COUNT(*)" if display and display.target else ""
        sums.append(f"CASE WHEN COUNT(*)>0 AND COUNT({field})=COUNT(*){rates} THEN "
                    f"COALESCE(money_sum({expr}) FILTER (WHERE {field}!=0),0.0) END AS {field}")
    # 对权重明确为零的行，缺 Buy Box 不影响结果。
    sums.append("CASE WHEN COUNT(sessions_total)=COUNT(*) AND "
                "COUNT(CASE WHEN sessions_total > 0 AND buy_box_percentage IS NULL THEN 1 END)=0 "
                "THEN SUM(buy_box_percentage * sessions_total) END AS _bb_weighted")
    sums.append("SUM(sessions_total) AS _bb_sessions")
    sums.append("COUNT(*) AS matched_rows")
    return ", ".join(sums)


def _evidence(start, end, sids, compare):
    display = fx.current.get()
    if not display or not display.target:
        return {}
    first = prev_range(start, end)[0] if compare else start
    where, params = _where(first, end, sids)
    rows = _reader().query("SELECT DISTINCT day,currency FROM bi_asin_daily WHERE " + where +
                           " ORDER BY day,currency", params)
    return display.evidence(rows)



def totals(start: str, end: str, sids: Optional[List[int]]) -> Dict[str, Any]:
    w, p = _where(start, end, sids)
    rows = _reader().query(f"SELECT {_sums()} FROM bi_asin_daily WHERE {w}", p)
    m = dict(rows[0]) if rows else {}
    # Buybox 入库时已统一成 0~1 的小数（见 source.normalize_row），这里按 Sessions 加权
    return derive(m)


def _expected_sids(sids: Optional[List[int]]) -> List[int]:
    stores = _reader().stores()
    if sids and not set(sids).issubset(stores):
        raise ServiceError(422, "店铺不属于当前来源或尚未同步，请重新选择")
    return list(dict.fromkeys(sids)) if sids else list(stores)


def series(start: str, end: str, sids: Optional[List[int]]) -> List[Dict[str, Any]]:
    # 同一事务内汇总、明细和对比会反复核对覆盖。缓存限本次查询，不跨授权。
    view = fx.current.get()
    if view is None:
        return _series(start, end, sids)
    key = start, end, tuple(sids or ())
    if key not in view.series:
        view.series[key] = _series(start, end, sids)
    return view.series[key]


def _series(start, end, sids):
    w, p = _where(start, end, sids)
    rows = {r["day"]: dict(r) for r in _reader().query(
        f"SELECT day, {_sums()} FROM bi_asin_daily WHERE {w} GROUP BY day", p)}
    exp = _expected_sids(sids)
    stores = _reader().stores()
    ok, seen, failed, recent, pending = {}, {}, {}, {}, {}
    if exp:
        sw, sp = _where(start, end, exp, metadata=True)
        for r in _reader().query(
                f"SELECT day, sid, status, synced_at, error FROM bi_sync_days WHERE {sw}", sp):
            day = r["day"]
            if r["status"] == "ok":
                seen[day] = seen.get(day, 0) + 1
                recent[day] = max(recent.get(day, 0), r["synced_at"] or 0)
                quality = business_time.quality(day, r["synced_at"], [stores[r["sid"]]])
                if quality != "complete":
                    pending[day] = quality
                elif not r["error"]:
                    ok[day] = ok.get(day, 0) + 1
            if r["error"] or r["status"] == "error":
                failed[day] = True
    out = []
    d, e = date.fromisoformat(start), date.fromisoformat(end)
    while d <= e:
        k = d.isoformat()
        m = derive(rows.get(k, {"day": k}))
        m["day"] = k
        m["complete"] = bool(exp) and ok.get(k, 0) >= len(exp)
        m["synced_stores"] = seen.get(k, 0)
        m["fetched"] = recent.get(k)
        m["quality"] = ("complete" if m["complete"] else "stale" if k in failed and k in seen
                        else "failed" if k in failed else "partial" if k in seen or k in rows else "missing")
        if k in pending and k not in failed:
            m["quality"] = pending[k]
        if k not in seen and k not in rows:
            m.update(dict.fromkeys(SUM_METRICS))
        elif k not in rows and m["complete"]:
            m.update(amount=0, volume=0, order_items=0)
        out.append(_coverage(m))
        d += timedelta(days=1)
    return out


_POINTS = ("avg_star", "reviews_count", "cate_rank", "available_days")
_STOCK = "afn_fulfillable_quantity"


def _with_points(group_sql, matches, params):
    """同一 SQLite 快照、同一批匹配记录产生期间合计与时点值。只在同店同组的最后匹配日合并。"""
    sql = f"""
        WITH matched AS ({matches}), period AS ({group_sql})
        SELECT p.*, m.item_name, m.image, m.avg_star, m.reviews_count, m.cate_rank, m.available_days, m.afn_fulfillable_quantity
        FROM matched m JOIN period p ON m.sid=p.sid AND m.k=p.k AND m.day=p.point_day
        ORDER BY p.sid, p.k, m.asin"""
    out = {}
    for r in _reader().query(sql, params):
        pair = (r["sid"], r["k"])
        if pair not in out:
            # 标题和图取同一条最近匹配记录，避免跨日拼接。
            out[pair] = dict(r)
            continue
        cur = out[pair]
        # 子体缺少可售时，父体总数未知。真实的 0 仍参与相加。
        cur[_STOCK] = None if cur[_STOCK] is None or r[_STOCK] is None else cur[_STOCK] + r[_STOCK]
        for f in _POINTS:
            if cur[f] is None:
                cur[f] = r[f]
    return list(out.values())


def _table_rows(dim: str, start: str, end: str, sids: Optional[List[int]], *,
                sort: str = "amount", desc: bool = True, q: str = "",
                compare: bool = True) -> List[Dict[str, Any]]:
    """明细的**全部**行（已排序）。分页在 table() 里切；涨跌榜和导出直接用全量，
    不能先截断再找 —— 截掉的恰好可能是跌得最多的那批。"""
    _expected_sids(sids)
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    key = {"asin": "d.asin", "parent": "CASE WHEN d.parent_asin != '' THEN d.parent_asin ELSE d.asin END",
           "store": "''"}[dim]

    def grouped(a, b, *, order=False):
        w, params = _where(a, b, sids, "d")
        if q.strip():
            needle = q.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            w += " AND (d.asin LIKE ? ESCAPE '!' OR d.parent_asin LIKE ? ESCAPE '!' OR d.item_name LIKE ? ESCAPE '!')"
            params += [f"%{needle}%"] * 3
        matches = f"SELECT d.*, {key} AS k FROM bi_asin_daily d WHERE {w}"
        extra = ", buy_box_order(buy_box_percentage, sessions_total) AS _bb_order" if order else ""
        group_sql = ("SELECT sid, k,"
                     " CASE WHEN MIN(parent_asin)=MAX(parent_asin) THEN MAX(parent_asin) ELSE '' END AS parent_asin,"
                     f" MIN(parent_asin)<>MAX(parent_asin) AS parent_changed, MAX(day) AS point_day, {_sums()}{extra}"
                     " FROM matched GROUP BY sid, k")
        if dim != "store":
            return _with_points(group_sql, matches, params)
        return _reader().query(f"WITH matched AS ({matches}) {group_sql}", params)

    rows = list(grouped(start, end, order=sort == "buy_box"))
    stores = _reader().stores()
    names = Counter(s.get("name") for s in stores.values())
    compare = compare and _can_compare(start, end, sids)
    prev = {}
    if compare:
        present = {(r["sid"], r["k"]) for r in rows}
        for r in grouped(*prev_range(start, end)):
            pair = (r["sid"], r["k"])
            metrics = derive(dict(r))
            prev[pair] = {k: metrics[k] for k in (
                "amount", "volume", "predict_gross_profit", "gross_profit", "spend", "ad_sales_amount",
                "acos", "tacos", "roas", "ad_sales_share", "ad_cvr", "margin", "refund_rate", "return_rate",
                "clicks", "ad_order_quantity", "return_count", "return_goods_count", "metric_quality", "missing_fields")}
            if pair not in present:
                # 仅沿用身份，上期的库存、比率和评分不能进入本期。
                item = {k: r[k] for k in ("sid", "k", "parent_asin", "parent_changed")}
                if dim != "store":
                    item.update(item_name=r["item_name"], image=r["image"])
                item.update({k: 0 for k in ("amount", "volume") if r[k] is not None})
                rows.append({**item, "previous_only": True})
    out = []
    for r in rows:
        m = derive(dict(r))
        st = stores.get(r["sid"], {})
        m["store"] = st.get("name") or str(r["sid"])
        m["country"] = st.get("country") or ""
        if names[m["store"]] > 1:
            m["store"] = " · ".join(filter(None, [m["store"], m["country"], str(r["sid"])]))
        if dim == "asin":
            m["asin"] = r["k"]
            m["parent_changed"] = bool(r["parent_changed"])
            m["parent_status"] = ("期间不一致" if m["parent_changed"] else
                                  "已提供" if m.get("parent_asin") else "未提供")
        elif dim == "parent":
            m["parent_asin"] = r["k"]
        if dim == "store":
            for field in ("point_day", "item_name", "image", "parent_asin"):
                m.pop(field, None)
        if dim != "asin":
            m.pop("parent_changed", None)
        for f in (*_POINTS, _STOCK):
            m.setdefault(f, None)
        if compare:
            prior = prev.get((r["sid"], r["k"]), {})
            for field in ("amount", "volume", "predict_gross_profit", "gross_profit"):
                # 仅日表完整且上期整组不存在时记零，已有行中的未知值不能补零。
                m[field + "_prev"] = prior.get(field, 0.0 if field in ("amount", "volume") else None)
            for field in ("spend", "ad_sales_amount", "acos", "tacos", "roas", "ad_sales_share",
                          "ad_cvr", "margin", "refund_rate", "return_rate", "clicks", "ad_order_quantity",
                          "return_count", "return_goods_count", "metric_quality", "missing_fields"):
                m[field + "_prev"] = prior.get(field)
            before = m["amount_prev"]
            delta = (float(Decimal(str(m["amount"])) - Decimal(str(before)))
                     if before is not None and m["amount"] is not None else None)
            m["amount_delta"] = delta
            m["amount_change"] = _div(delta, before)
        if dim != "store":
            m["stock_quality"] = ("missing" if m[_STOCK] is None else
                                  "historical" if m.get("point_day") != end else "snapshot")
        m.pop("k", None)
        out.append(m)
    # 只反转数值。缺值始终末置，并列时按分组身份正序，不能依赖数据库返回顺序。
    def ordering(row):
        value = row.get(sort)
        if sort == "buy_box":
            exact = row.pop("_bb_order", None)
            value = Fraction(exact) if exact is not None and value is not None else None
        key = row["asin"] if dim == "asin" else row["parent_asin"] if dim == "parent" else ""
        return value is None, (-value if desc and value is not None else value), row["sid"], key

    out.sort(key=ordering)
    return out


def table(dim: str, start: str, end: str, sids: Optional[List[int]], *,
          sort: str = "amount", desc: bool = True, limit: int = 200, offset: int = 0,
          q: str = "", compare: bool = True) -> Dict[str, Any]:
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    limit = max(1, min(int(limit or 200), 5000))
    offset = max(0, int(offset or 0))
    out = _table_rows(dim, start, end, sids, sort=sort, desc=desc, q=q, compare=compare)
    missing = sorted({field for r in out for field in r["missing_fields"]})
    status = _period(series(start, end, sids))
    page = out[offset:offset + limit]
    more = offset + len(page) < len(out)
    paging = {"offset": offset, "next_offset": offset + len(page) if more else None}
    if more or offset:
        paging["detail_note"] = "仅返回本页，不能据此计算全量。按相同筛选条件和 next_offset 继续读取。"
    return {**_origin(), **_evidence(start, end, sids, compare), **status, **paging, "missing_fields": missing, "metric_quality": (
                "missing" if not out else "partial" if missing else "complete"), "dim": dim, "q": q.strip(), "total": len(out), "rows": page,
            "currency": _currency(), "start": start, "end": end}


def movers(start: str, end: str, sids: Optional[List[int]], n: int = 5) -> Dict[str, List[Dict[str, Any]]]:
    """销售额变化最大的 ASIN：拉动最多的、拖累最多的（按绝对额，不按百分比 ——
    小基数的 +500% 没有意义）。"""
    # 两期逐行均无非零金额时无需构建全量商品明细。不能用净额判断，正负会抵消。
    w, p = _where(prev_range(start, end)[0], end, sids)
    if not _reader().query(f"SELECT 1 FROM bi_asin_daily WHERE {w} AND amount!=0 LIMIT 1", p):
        return {"up": [], "down": []}
    t = _table_rows("asin", start, end, sids, sort="amount_delta", desc=True)
    up = [r for r in t if (r.get("amount_delta") or 0) > 0][:n]
    down = [r for r in reversed(t) if (r.get("amount_delta") or 0) < 0][:n]
    return {"up": up, "down": down}


def _currency() -> str:
    # 查询只统计当前设置的币种（见 _where），标签也跟着它，不再取数据仓里随便一行
    return _current_currency()


def overview(start: str, end: str, sids: Optional[List[int]], compare: bool = True) -> Dict[str, Any]:
    cur = totals(start, end, sids)
    res: Dict[str, Any] = {**_origin(), "start": start, "end": end, "currency": _currency(), "totals": cur,
                           "series": series(start, end, sids),
                           "stores": _table_rows("store", start, end, sids, compare=compare)[:500]}
    if compare and _can_compare(start, end, sids):
        ps, pe = prev_range(start, end)
        prev = totals(ps, pe, sids)
        res["prev"] = {"start": ps, "end": pe, "totals": prev, "series": series(ps, pe, sids)}
        res["movers"] = movers(start, end, sids)
    res.update(_period(res["series"]))
    res.update(_evidence(start, end, sids, compare))
    if res["quality"] in ("missing", "failed"):
        cur.update(dict.fromkeys(SUM_METRICS))
    elif res["quality"] == "complete" and cur.get("matched_rows") == 0:
        cur.update(amount=0, volume=0, order_items=0)
    _coverage(cur)
    if (res["source"] == "api" and cur["matched_rows"] > 0
            and cur.get("amount") == 0 and cur.get("volume") == 0):
        res["source_warning"] = "领星 API 本期销售额和销量合计均为零。请核对接口覆盖范围，不能据此认定全店无销售。"
    res.update(missing_fields=cur["missing_fields"], metric_quality=cur["metric_quality"])
    return res


def _origin():
    # 网页日表和 API 仓共用计算代码，但授权范围、原件及缓存相互独立。
    return ({"source": "web", "origin": "daily-xlsx"} if _view.get() is not None
            else {"source": "api", "origin": "bi_asin_daily"})


def _period(days):
    res = {}
    res["complete_days"] = sum(1 for d in days if d["complete"])
    res["days"] = len(days)
    res["missing_dates"] = [d["day"] for d in days if not d["complete"]]
    res["quality"] = ("complete" if not res["missing_dates"] else
                      "stale" if any(d["quality"] == "stale" for d in days) else
                      "partial" if any(d["synced_stores"] or d["quality"] == "partial" for d in days) else
                      "failed" if any(d["quality"] == "failed" for d in days) else "missing")
    return res


_EXPORT_COLS = [
    ("store", "店铺"), ("asin", "ASIN"), ("parent_asin", "父ASIN"), ("item_name", "标题"),
    ("amount", "销售额"), ("order_items", "订单项"), ("volume", "销量"), ("aov", "订单项均额"),
    ("sessions_total", "Sessions"), ("page_views_total", "PV"), ("cvr", "转化率"), ("buy_box", "Buybox"),
    ("spend", "广告花费"), ("ad_sales_amount", "广告销售额"), ("acos", "ACOS"), ("tacos", "TACoS"),
    ("roas", "ROAS"), ("predict_gross_profit", "订单毛利"), ("margin", "毛利率"),
    ("gross_profit", "结算毛利"), ("return_count", "退款量"), ("refund_rate", "退款率"),
    ("amount_prev", "上期销售额"), ("amount_delta", "销售额增量"), ("amount_change", "销售额环比"),
    ("avg_star", "评分"), ("reviews_count", "评论数"), ("afn_fulfillable_quantity", "FBA可售"),
    ("available_days", "可售天数"), ("point_day", "库存日期"),
    ("settled_margin", "结算毛利率"), ("return_goods_count", "退货量"), ("return_rate", "退货率"),
    ("country", "站点"), ("impressions", "曝光量"), ("clicks", "点击量"),
    ("ad_order_quantity", "广告订单"), ("ctr", "CTR"), ("cpc", "CPC"), ("ad_cvr", "广告转化率"),
    ("volume_prev", "上期销量"), ("predict_gross_profit_prev", "上期订单毛利"),
    ("gross_profit_prev", "上期结算毛利"), ("refund_rate_prev", "上期退款率"),
    ("parent_status", "父体归属"),
]


def export_csv(dim: str, start: str, end: str, sids: Optional[List[int]], sort: str = "amount",
               q: str = "", compare: bool = True, *, desc: bool = True) -> str:
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    # 导出全部匹配的行，不受页面分页 / 5000 行上限影响
    t = {"currency": _currency(),
         "rows": _table_rows(dim, start, end, sids, sort=sort, desc=desc, q=q, compare=compare)}
    cols = [c for c in _EXPORT_COLS if dim == "asin" or c[0] not in ("asin", "parent_status")]
    if dim == "store":
        cols = [c for c in cols if c[0] not in ("asin", "parent_asin", "item_name", "avg_star",
                                                "reviews_count", "afn_fulfillable_quantity", "available_days", "point_day")]
    buf = io.StringIO()
    # 带 BOM：Excel 直接双击打开不乱码
    buf.write("﻿")
    w = csv.writer(buf)
    status = _period(series(start, end, sids))
    evidence = _evidence(start, end, sids, compare).get("fx")
    if evidence:
        # 同一份导出的行共享期间报价，摘要可对应到报价文件。
        quotes = " ".join(f"{r['day']} {r['original']}/{t['currency']} {r['rate_day'] or '-'} {r['rate'] or '缺失'}"
                          for r in evidence["quotes"])
        metadata = ["ECB", evidence["sha256"] or "", quotes]
    else:
        metadata = []
    labels = dict(_EXPORT_COLS)
    w.writerow([f"{label}" + (f"（{t['currency']}）" if k in ("amount", "spend", "ad_sales_amount",
                                                              "predict_gross_profit", "gross_profit",
                                                              "aov", "amount_prev", "amount_delta", "cpc",
                                                              "predict_gross_profit_prev", "gross_profit_prev") and t["currency"] else "")
                for k, label in cols] + ["日期完整性", "未完整日期", "缺失字段", "库存口径",
                    "记录类型", "报表币种", "指标质量", "开始日期", "结束日期", "数据来源"] + (["汇率源", "报价文件摘要", "业务日 币对 报价日 汇率"] if metadata else []))
    if not any(not r.get("previous_only") for r in t["rows"]):
        state = ("数据未齐" if status["quality"] != "complete" else
                 "筛选无匹配" if q.strip() else "已核实空表")
        w.writerow([""] * len(cols) + [status["quality"], " ".join(status["missing_dates"]), "", "",
                                       state, t["currency"], "missing" if state == "数据未齐" else "n/a", start, end, _origin()["source"]] + metadata)
        metadata = [""] * len(metadata)
    for r in t["rows"]:
        stock = {"snapshot": "截止日快照", "historical": "历史快照", "missing": "未提供"}
        w.writerow(["" if r.get(k) is None else r.get(k) for k, _ in cols] + [
            status["quality"], " ".join(status["missing_dates"]),
            "、".join(labels.get(k, k) for k in r["missing_fields"]), stock.get(r.get("stock_quality"), ""),
            "仅上期" if r.get("previous_only") else "明细", t["currency"], r["metric_quality"], start, end, _origin()["source"]] + metadata)
        metadata = [""] * len(metadata)
    return buf.getvalue()
