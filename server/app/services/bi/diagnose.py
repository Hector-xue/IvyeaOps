"""毛利率为什么变了（给 Agent 工具 bi_margin_diagnosis 和经营分析用）。全部程序算，不调 AI。

拆法（严格可加，逐 ASIN 加起来正好等于总毛利率的变化）::

    总毛利率 M = Σ 订单毛利 ÷ Σ 销售额 = Σ w_i · m_i      （w_i = 该 ASIN 销售额占比，m_i = 它的毛利率）
    ΔM = Σ_i (w1_i·m1_i − w0_i·m0_i)                      （每个 ASIN 的贡献 c_i）
       = Σ_i w0_i·(m1_i − m0_i)          ← 单品毛利率效应：同一个品自己赚得少了 / 多了
       + Σ_i [c_i − w0_i·(m1_i − m0_i)]   ← 结构效应：卖得多的换成了毛利低 / 高的品（含新品、停售）

「订单毛利」是领星产品表现的 ``predict_gross_profit``。领星文档只写了「订单毛利润」，没说明扣了
哪些费用（是否含广告费），所以广告 / 退款 / 促销 / 订单项均额只作为**同期变化**并列给出，不折算成
毛利率点数 —— 折算要先知道口径，凭猜写出来的「广告吃掉了 2.1 个点」会误导人。
"""
from __future__ import annotations

from decimal import Decimal
from app.core.errors import ServiceError
from typing import Any, Dict, List, Optional

from app.services.bi import query as Q


def _pct_pts(v: Optional[float]) -> Optional[float]:
    return None if v is None else float(v * 100)


def _ratio(a: float, b: float) -> Optional[float]:
    return a / b if a is not None and b else None


def _rows(start: str, end: str, sids: Optional[List[int]], dim: str) -> Dict[tuple, Dict[str, Any]]:
    out = {}
    for r in Q._table_rows(dim, start, end, sids, compare=False):
        key = (r.get("sid"), r.get("asin") if dim == "asin" else "")
        out[key] = r
    return out


def _decompose(cur: Dict[tuple, Dict[str, Any]], prev: Dict[tuple, Dict[str, Any]]) -> Dict[str, Any]:
    def checked(rows, label):
        for field, title in (("amount", "销售额"), ("predict_gross_profit", "订单毛利")):
            missing = sum(r.get(field) is None for r in rows.values())
            if missing:
                raise ServiceError(409, f"{label}有 {missing}/{len(rows)} 个分组缺少{title}，暂停毛利率归因")
        values = {k: (Decimal(str(v["amount"])), Decimal(str(v["predict_gross_profit"])))
                  for k, v in rows.items()}
        amount = sum(x[0] for x in values.values())
        if not amount:
            raise ServiceError(409, f"{label}销售额为零或无记录，无法计算毛利率变化")
        return values, amount, sum(x[1] for x in values.values())

    current, a1, p1 = checked(cur, "本期")
    previous, a0, p0 = checked(prev, "上期")
    zero = Decimal(0)
    items = []
    rate_total = mix_total = zero
    # 仅在完整期间整组不存在时按无业务处理，已有行中的缺字段已在上面阻断。
    for key in sorted(current.keys() | previous.keys()):
        row = (cur.get(key) or prev[key])
        A1, P1 = current.get(key, (zero, zero))
        A0, P0 = previous.get(key, (zero, zero))
        w1, w0 = A1 / a1, A0 / a0
        m1, m0 = _ratio(P1, A1), _ratio(P0, A0)
        # 用公共分母求差，避免同份额时两个极近比值相减带来伪结构效应。
        c = (P1 * a0 - P0 * a1) / (a1 * a0)
        rate = (P1 * A0 - P0 * A1) / (A1 * a0) if A0 and A1 else zero
        mix = c - rate
        rate_total += rate
        mix_total += mix
        items.append({"sid": key[0], "asin": key[1], "store": row.get("store"),
                      "item_name": row.get("item_name") or "",
                      "amount": float(A1), "amount_prev": float(A0),
                      "profit": float(P1), "profit_prev": float(P0),
                      "share": _pct_pts(w1), "share_prev": _pct_pts(w0),
                      "margin": _pct_pts(m1), "margin_prev": _pct_pts(m0),
                      "contribution_pts": _pct_pts(c), "rate_pts": _pct_pts(rate), "mix_pts": _pct_pts(mix),
                      "status": ("本期新增记录" if key not in prev else "本期无记录" if key not in cur
                                 else "单期销售额为零，计入剩余项" if not A0 or not A1 else "")})
    return {"margin": _pct_pts(p1 / a1), "margin_prev": _pct_pts(p0 / a0),
            "delta_pts": _pct_pts((p1 * a0 - p0 * a1) / (a0 * a1)),
            "rate_pts": _pct_pts(rate_total), "mix_pts": _pct_pts(mix_total),
            "amount": float(a1), "amount_prev": float(a0), "profit": float(p1), "profit_prev": float(p0),
            "items": items}


def _side(t: Dict[str, Any]) -> Dict[str, Optional[float]]:
    amt = t.get("amount")
    return {"tacos": _pct_pts(t.get("tacos")), "acos": _pct_pts(t.get("acos")),
            "refund_rate": _pct_pts(t.get("refund_rate")), "aov": t.get("aov"),
            "promo_share": _pct_pts(_ratio(t.get("promotion_discount"), amt)),
            "ad_order_share": _pct_pts(t.get("ad_order_share")), "cvr": _pct_pts(t.get("cvr")),
            "spend": t.get("spend"), "amount": t.get("amount")}


def margin_diagnosis(start: str, end: str, sids: Optional[List[int]] = None, top: int = 8) -> Dict[str, Any]:
    start, end = Q.parse_range(start, end)
    if not Q._can_compare(start, end, sids):
        raise ServiceError(409, "本期或上期经营数据不完整，已暂停毛利率归因")
    ps, pe = Q.prev_range(start, end)
    dec = _decompose(_rows(start, end, sids, "asin"), _rows(ps, pe, sids, "asin"))
    items = dec.pop("items")
    drags = sorted([i for i in items if i["contribution_pts"] < 0], key=lambda i: i["contribution_pts"])[:top]
    lifts = sorted([i for i in items if i["contribution_pts"] > 0], key=lambda i: -i["contribution_pts"])[:top]
    for i in drags + lifts:
        if i["status"]:
            i["why"] = f"{i['status']}（占比 {i['share_prev']}% → {i['share']}%）"
        elif abs(i["rate_pts"]) >= abs(i["mix_pts"]):
            i["why"] = f"自身毛利率 {i['margin_prev']}% → {i['margin']}%"
        else:
            i["why"] = f"销售额占比 {i['share_prev']}% → {i['share']}%（它的毛利率 {i['margin']}%）"
    t1, t0 = Q.totals(start, end, sids), Q.totals(ps, pe, sids)
    s1, s0 = _side(t1), _side(t0)
    co = []
    for k, label in (("tacos", "TACoS（广告花费 ÷ 销售额）"), ("refund_rate", "退款率"), ("promo_share", "促销折扣占销售额"),
                     ("aov", "订单项均额"), ("ad_order_share", "广告订单占比"), ("cvr", "转化率")):
        a, b = s1.get(k), s0.get(k)
        co.append({"metric": label, "now": a, "before": b,
                   "unit": Q._currency() if k == "aov" else "百分点",
                   "change": a - b if a is not None and b is not None else None})
    stores = _decompose(_rows(start, end, sids, "store"), _rows(ps, pe, sids, "store"))["items"]
    series = Q.series(start, end, sids)
    complete = sum(1 for d in series if d["complete"])
    d = dec["delta_pts"]
    def fmt(x):
        return f"{x:+.2f}" if abs(x) >= 0.005 or not x else f"{x:+.4g}"

    summary = (f"订单毛利率 {dec['margin_prev']:.8g}% → {dec['margin']:.8g}%（{fmt(d)} 个百分点），"
               f"单品毛利率效应 {fmt(dec['rate_pts'])} 个百分点，结构效应 {fmt(dec['mix_pts'])} 个百分点")
    missing = [x["metric"] for x in co if x["change"] is None]
    return {"start": start, "end": end, "prev_start": ps, "prev_end": pe, "currency": Q._currency(),
            "summary": summary, **dec, "quality": "complete",
            "metric_quality": "partial" if missing else "complete",
            "note": "以下同期指标缺数或分母为零，请勿据此建议行动：" + "、".join(missing) if missing else "",
            "units": "profit 为预计订单毛利金额，按报表币种。margin 毛利率及 share 销售额份额为百分数，贡献和变化为百分点",
            "drags": drags, "lifts": lifts, "co_movements": co,
            "stores": sorted(stores, key=lambda i: i["contribution_pts"])[:10],
            "complete_days": complete, "days": len(series),
            "method": "毛利率 = 订单毛利 ÷ 销售额（总和÷总和）。逐 ASIN 拆成「单品毛利率效应 = 上期占比 × 毛利率变化」和"
                      "「结构效应 = 其余部分（占比变化、进出组、零销售调整）」，两者相加正好等于总变化。广告 / 退款 / 促销 / 订单项均额"
                      "是同期变化，当前数据未证明订单毛利的扣费范围，不折算成点数。",
            "caveat": (f"本期只有 {complete}/{len(series)} 天数据完整，最近几天的订单毛利可能还没算齐"
                       if complete < len(series) else "")}
