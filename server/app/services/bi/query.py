"""BI 查询：总览、按天趋势、按店铺 / ASIN / 父 ASIN 的明细、涨跌贡献、导出。

口径（写死在这里，别在前端再算一遍）
------------------------------------
* **比率一律「总和 ÷ 总和」重新算**，绝不对每天 / 每个 ASIN 的比率求平均：
  ACOS = 广告花费 ÷ 广告销售额；TACoS = 广告花费 ÷ 销售额；转化率 = 订单 ÷ Sessions；
  客单价 = 销售额 ÷ 订单；毛利率 = 订单毛利 ÷ 销售额；退款率 = 退款量 ÷ 销量。
* **毛利默认用「订单毛利」**（``predict_gross_profit``，按下单时估算）：按天看趋势时
  结算毛利要等结算才有，最近几天总是偏低。结算毛利（``gross_profit``）在利润页并列给出。
* **Buybox 按 Sessions 加权**；评分 / 评论数 / 排名 / 库存 / 可售天数这类时点指标取
  区间内**最后一天**的值，不求和。
* **金额都是同一个折算币种**（数据仓 ``currency`` 列），所以跨店铺可以直接相加。
  换了折算币种后，旧币种的天要等后台一天天重拉（每轮有调用上限）；在那之前**只统计
  当前币种的行**，没重拉到的天在趋势里显示为未同步，绝不把人民币和美元加在一起。
* 某天某店还没同步到，和那天真的 0 销售是两回事：趋势里每天带 ``complete`` 标记。
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import csv
import io
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.services.bi import warehouse
from app.services.bi.warehouse import SUM_METRICS

_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: 明细表允许排序的列（防注入：排序列名只能从这里取）。
SORTABLE = {
    "amount", "net_amount", "order_items", "volume", "sessions_total", "page_views_total",
    "spend", "ad_sales_amount", "predict_gross_profit", "gross_profit", "return_count",
    "acos", "tacos", "cvr", "margin", "refund_rate", "aov", "roas", "amount_delta",
}

DIMS = {"asin", "parent", "store"}


def parse_range(start: str, end: str) -> Tuple[str, str]:
    """校验日期；缺省 = 截至昨天的近 30 天（今天的数据还在跑，放进来会把趋势尾巴拉低）。"""
    y = date.today() - timedelta(days=1)
    if not start or not _DAY_RE.match(start):
        start = (y - timedelta(days=29)).isoformat()
    if not end or not _DAY_RE.match(end):
        end = y.isoformat()
    if start > end:
        start, end = end, start
    # 上限一年：再长的区间在本地库里也跑得动，但趋势图会挤成一条线
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if (e - s).days > 365:
        start = (e - timedelta(days=365)).isoformat()
    return start, end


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


def _can_compare(start, end):
    local = _view.get()
    if local is None:
        return True
    previous, _ = prev_range(start, end)
    return local.complete(previous, end)


def _current_currency() -> str:
    if _view.get() is not None:
        return _view.get().currency
    from app.services.bi import sync   # 延迟导入：sync 会拉起领星客户端
    return sync.currency()


def _where(start: str, end: str, sids: Optional[List[int]], alias: str = "") -> Tuple[str, List[Any]]:
    """bi_asin_daily 和 bi_sync_days 共用：两张表都有 day / sid / currency 列。"""
    a = f"{alias}." if alias else ""
    sql = f"{a}day >= ? AND {a}day <= ? AND {a}currency = ?"
    params: List[Any] = [start, end, _current_currency()]
    if sids:
        sql += f" AND {a}sid IN ({','.join('?' * len(sids))})"
        params += list(sids)
    return sql, params


def _div(a: Any, b: Any) -> Optional[float]:
    try:
        return round(float(a) / float(b), 6) if b else None
    except (TypeError, ValueError):
        return None


def derive(m: Dict[str, Any]) -> Dict[str, Any]:
    """网页没有提供的列留空。保留早期 API 数据仓的零值约定。"""
    local = _view.get() is not None

    def g(k):
        return None if local and m.get(k) is None else float(m.get(k) or 0)

    out = dict(m)
    for k in SUM_METRICS:
        if out.get(k) is None:
            out[k] = None if local else 0.0
    out.update(
        aov=_div(g("amount"), g("order_items")),
        cvr=_div(g("order_items"), g("sessions_total")),
        ctr=_div(g("clicks"), g("impressions")),
        cpc=_div(g("spend"), g("clicks")),
        acos=_div(g("spend"), g("ad_sales_amount")),
        tacos=_div(g("spend"), g("amount")),
        roas=_div(g("ad_sales_amount"), g("spend")),
        ad_order_share=_div(g("ad_order_quantity"), g("order_items")),
        margin=_div(g("predict_gross_profit"), g("amount")),
        settled_margin=_div(g("gross_profit"), g("amount")),
        refund_rate=_div(g("return_count"), g("volume")),
        buy_box=_div(m.get("_bb_weighted"), m.get("_bb_sessions")),
    )
    out.pop("_bb_weighted", None)
    out.pop("_bb_sessions", None)
    for k in SUM_METRICS:
        if k in out and out[k] is not None:
            out[k] = round(float(out[k]), 4)
    return out


def _sums(alias: str = "") -> str:
    """求和列 + Buybox 加权所需的两列。alias 给 JOIN / 别名场景用。"""
    a = f"{alias}." if alias else ""
    return ", ".join(f"SUM({a}{m}) AS {m}" for m in SUM_METRICS) + (
        f", SUM(CASE WHEN {a}buy_box_percentage IS NOT NULL THEN {a}buy_box_percentage * {a}sessions_total END)"
        f" AS _bb_weighted"
        f", SUM(CASE WHEN {a}buy_box_percentage IS NOT NULL THEN {a}sessions_total END) AS _bb_sessions")


_SUMS = _sums()


def totals(start: str, end: str, sids: Optional[List[int]]) -> Dict[str, Any]:
    w, p = _where(start, end, sids)
    rows = _reader().query(f"SELECT {_SUMS} FROM bi_asin_daily WHERE {w}", p)
    m = dict(rows[0]) if rows else {}
    # Buybox 入库时已统一成 0~1 的小数（见 source.normalize_row），这里按 Sessions 加权
    return derive(m)


def _expected_sids(sids: Optional[List[int]]) -> List[int]:
    return list(sids) if sids else list(_reader().stores().keys())


def series(start: str, end: str, sids: Optional[List[int]]) -> List[Dict[str, Any]]:
    w, p = _where(start, end, sids)
    rows = {r["day"]: dict(r) for r in _reader().query(
        f"SELECT day, {_SUMS} FROM bi_asin_daily WHERE {w} GROUP BY day", p)}
    exp = _expected_sids(sids)
    ok = {}
    if exp:
        sw, sp = _where(start, end, exp)
        for r in _reader().query(
                f"SELECT day, COUNT(*) AS n FROM bi_sync_days WHERE status='ok' AND {sw} GROUP BY day", sp):
            ok[r["day"]] = r["n"]
    out = []
    d, e = date.fromisoformat(start), date.fromisoformat(end)
    while d <= e:
        k = d.isoformat()
        m = derive(rows.get(k, {"day": k}))
        m["day"] = k
        m["complete"] = bool(exp) and ok.get(k, 0) >= len(exp)
        m["synced_stores"] = ok.get(k, 0)
        out.append(m)
        d += timedelta(days=1)
    return out


def _latest_points(start: str, end: str, sids: Optional[List[int]], key_sql: str) -> Dict[tuple, Dict[str, Any]]:
    """每个 (店, 键) 在区间内最后一天的时点指标。"""
    w, p = _where(start, end, sids, "d")
    sql = f"""
        SELECT d.sid, {key_sql} AS k, d.avg_star, d.reviews_count, d.cate_rank,
               d.afn_fulfillable_quantity, d.available_days, d.day
        FROM bi_asin_daily d
        JOIN (SELECT sid, {key_sql.replace('d.', '')} AS k, MAX(day) AS md FROM bi_asin_daily
              WHERE {w.replace('d.', '')} GROUP BY sid, k) last
          ON last.sid = d.sid AND last.k = {key_sql} AND last.md = d.day
        WHERE {w}"""
    out: Dict[tuple, Dict[str, Any]] = {}
    for r in _reader().query(sql, p + p):
        cur = out.get((r["sid"], r["k"]))
        # 父 ASIN 维度下同一天有多个子 ASIN：库存类求和，评分取第一个非空
        if cur is None:
            out[(r["sid"], r["k"])] = dict(r)
        else:
            for f in ("afn_fulfillable_quantity",):
                cur[f] = (cur.get(f) or 0) + (r[f] or 0)
            for f in ("avg_star", "reviews_count", "cate_rank", "available_days"):
                if cur.get(f) is None and r[f] is not None:
                    cur[f] = r[f]
    return out


def _table_rows(dim: str, start: str, end: str, sids: Optional[List[int]], *,
                sort: str = "amount", desc: bool = True, q: str = "",
                compare: bool = True) -> List[Dict[str, Any]]:
    """明细的**全部**行（已排序）。分页在 table() 里切；涨跌榜和导出直接用全量，
    不能先截断再找 —— 截掉的恰好可能是跌得最多的那批。"""
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    key = {"asin": "d.asin", "parent": "CASE WHEN d.parent_asin != '' THEN d.parent_asin ELSE d.asin END",
           "store": "''"}[dim]
    w, p = _where(start, end, sids, "d")
    if q.strip():
        w += " AND (d.asin LIKE ? OR d.parent_asin LIKE ? OR d.item_name LIKE ?)"
        like = f"%{q.strip()}%"
        p += [like, like, like]
    sums = _sums("d")
    rows = _reader().query(
        f"SELECT d.sid AS sid, {key} AS k, MAX(d.item_name) AS item_name, MAX(d.image) AS image,"
        f" MAX(d.parent_asin) AS parent_asin, {sums}"
        f" FROM bi_asin_daily d WHERE {w} GROUP BY d.sid, k", p)
    stores = _reader().stores()
    compare = compare and _can_compare(start, end)
    prev: Dict[tuple, float] = {}
    if compare:
        ps, pe = prev_range(start, end)
        pw, pp = _where(ps, pe, sids, "d")
        for r in _reader().query(
                f"SELECT d.sid AS sid, {key} AS k, SUM(d.amount) AS amount FROM bi_asin_daily d"
                f" WHERE {pw} GROUP BY d.sid, k", pp):
            prev[(r["sid"], r["k"])] = float(r["amount"] or 0)
    points = _latest_points(start, end, sids, key) if dim != "store" else {}
    out = []
    for r in rows:
        m = derive(dict(r))
        st = stores.get(r["sid"], {})
        m["store"] = st.get("name") or str(r["sid"])
        m["country"] = st.get("country") or ""
        if dim == "asin":
            m["asin"] = r["k"]
        elif dim == "parent":
            m["parent_asin"] = r["k"]
        pt = points.get((r["sid"], r["k"]), {})
        for f in ("avg_star", "reviews_count", "cate_rank", "afn_fulfillable_quantity", "available_days"):
            m[f] = pt.get(f)
        if compare:
            before = prev.get((r["sid"], r["k"]), 0.0)
            m["amount_prev"] = round(before, 2)
            m["amount_delta"] = round(float(m.get("amount") or 0) - before, 2)
            m["amount_change"] = _div(float(m.get("amount") or 0) - before, before)
        m.pop("k", None)
        out.append(m)
    # 没有值的（比如没广告的 ACOS）不管升降序都排最后
    has = [x for x in out if x.get(sort) is not None]
    has.sort(key=lambda x: x[sort], reverse=desc)
    return has + [x for x in out if x.get(sort) is None]


def table(dim: str, start: str, end: str, sids: Optional[List[int]], *,
          sort: str = "amount", desc: bool = True, limit: int = 200, offset: int = 0,
          q: str = "", compare: bool = True) -> Dict[str, Any]:
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    limit = max(1, min(int(limit or 200), 5000))
    offset = max(0, int(offset or 0))
    out = _table_rows(dim, start, end, sids, sort=sort, desc=desc, q=q, compare=compare)
    return {"dim": dim, "total": len(out), "rows": out[offset:offset + limit],
            "currency": _currency(), "start": start, "end": end}


def movers(start: str, end: str, sids: Optional[List[int]], n: int = 5) -> Dict[str, List[Dict[str, Any]]]:
    """销售额变化最大的 ASIN：拉动最多的、拖累最多的（按绝对额，不按百分比 ——
    小基数的 +500% 没有意义）。"""
    t = _table_rows("asin", start, end, sids, sort="amount_delta", desc=True)
    up = [r for r in t if (r.get("amount_delta") or 0) > 0][:n]
    down = [r for r in reversed(t) if (r.get("amount_delta") or 0) < 0][:n]
    return {"up": up, "down": down}


def _currency() -> str:
    # 查询只统计当前设置的币种（见 _where），标签也跟着它，不再取数据仓里随便一行
    return _current_currency()


def overview(start: str, end: str, sids: Optional[List[int]], compare: bool = True) -> Dict[str, Any]:
    cur = totals(start, end, sids)
    res: Dict[str, Any] = {"start": start, "end": end, "currency": _currency(), "totals": cur,
                           "series": series(start, end, sids),
                           "stores": table("store", start, end, sids, compare=compare, limit=500)["rows"]}
    if compare and _can_compare(start, end):
        ps, pe = prev_range(start, end)
        prev = totals(ps, pe, sids)
        res["prev"] = {"start": ps, "end": pe, "totals": prev, "series": series(ps, pe, sids)}
        res["movers"] = movers(start, end, sids)
    days = res["series"]
    res["complete_days"] = sum(1 for d in days if d["complete"])
    res["days"] = len(days)
    return res


_EXPORT_COLS = [
    ("store", "店铺"), ("asin", "ASIN"), ("parent_asin", "父ASIN"), ("item_name", "标题"),
    ("amount", "销售额"), ("order_items", "订单"), ("volume", "销量"), ("aov", "客单价"),
    ("sessions_total", "Sessions"), ("page_views_total", "PV"), ("cvr", "转化率"), ("buy_box", "Buybox"),
    ("spend", "广告花费"), ("ad_sales_amount", "广告销售额"), ("acos", "ACOS"), ("tacos", "TACoS"),
    ("roas", "ROAS"), ("predict_gross_profit", "订单毛利"), ("margin", "毛利率"),
    ("gross_profit", "结算毛利"), ("return_count", "退款量"), ("refund_rate", "退款率"),
    ("amount_prev", "上期销售额"), ("amount_change", "销售额环比"),
    ("avg_star", "评分"), ("reviews_count", "评论数"), ("afn_fulfillable_quantity", "FBA可售"),
    ("available_days", "可售天数"),
]


def export_csv(dim: str, start: str, end: str, sids: Optional[List[int]], sort: str = "amount",
               q: str = "", compare: bool = True) -> str:
    dim = dim if dim in DIMS else "asin"
    sort = sort if sort in SORTABLE else "amount"
    # 导出全部匹配的行，不受页面分页 / 5000 行上限影响
    t = {"currency": _currency(), "rows": _table_rows(dim, start, end, sids, sort=sort, q=q, compare=compare)}
    cols = [c for c in _EXPORT_COLS if dim == "asin" or c[0] not in ("asin",)]
    if dim == "store":
        cols = [c for c in cols if c[0] not in ("asin", "parent_asin", "item_name", "avg_star",
                                                "reviews_count", "afn_fulfillable_quantity", "available_days")]
    buf = io.StringIO()
    # 带 BOM：Excel 直接双击打开不乱码
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow([f"{label}" + (f"（{t['currency']}）" if k in ("amount", "spend", "ad_sales_amount",
                                                              "predict_gross_profit", "gross_profit",
                                                              "aov", "amount_prev") and t["currency"] else "")
                for k, label in cols])
    for r in t["rows"]:
        w.writerow(["" if r.get(k) is None else r.get(k) for k, _ in cols])
    return buf.getvalue()
