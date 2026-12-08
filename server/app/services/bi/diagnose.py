"""毛利率为什么变了（给 Agent 工具 bi_margin_diagnosis 和经营分析用）。全部程序算，不调 AI。

拆法（严格可加，逐 ASIN 加起来正好等于总毛利率的变化）::

    总毛利率 M = Σ 订单毛利 ÷ Σ 销售额 = Σ w_i · m_i      （w_i = 该 ASIN 销售额占比，m_i = 它的毛利率）
    ΔM = Σ_i (w1_i·m1_i − w0_i·m0_i)                      （每个 ASIN 的贡献 c_i）
       = Σ_i w0_i·(m1_i − m0_i)          ← 单品毛利率效应：同一个品自己赚得少了 / 多了
       + Σ_i [c_i − w0_i·(m1_i − m0_i)]   ← 结构效应：卖得多的换成了毛利低 / 高的品（含新品、停售）

「订单毛利」是领星产品表现的 ``predict_gross_profit``。领星文档只写了「订单毛利润」，没说明扣了
哪些费用（是否含广告费），所以广告 / 退款 / 促销 / 客单价只作为**同期变化**并列给出，不折算成
毛利率点数 —— 折算要先知道口径，凭猜写出来的「广告吃掉了 2.1 个点」会误导人。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.bi import query as Q


def _pct_pts(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v * 100, 2)


def _ratio(a: float, b: float) -> Optional[float]:
    return a / b if b else None


def _rows(start: str, end: str, sids: Optional[List[int]], dim: str) -> Dict[tuple, Dict[str, Any]]:
    out = {}
    for r in Q._table_rows(dim, start, end, sids, compare=False):
        key = (r.get("sid"), r.get("asin") if dim == "asin" else "")
        out[key] = r
    return out


def _decompose(cur: Dict[tuple, Dict[str, Any]], prev: Dict[tuple, Dict[str, Any]]) -> Dict[str, Any]:
    a1 = sum(float(r.get("amount") or 0) for r in cur.values())
    a0 = sum(float(r.get("amount") or 0) for r in prev.values())
    p1 = sum(float(r.get("predict_gross_profit") or 0) for r in cur.values())
    p0 = sum(float(r.get("predict_gross_profit") or 0) for r in prev.values())
    items = []
    for key in set(cur) | set(prev):
        r1, r0 = cur.get(key) or {}, prev.get(key) or {}
        A1, A0 = float(r1.get("amount") or 0), float(r0.get("amount") or 0)
        P1, P0 = float(r1.get("predict_gross_profit") or 0), float(r0.get("predict_gross_profit") or 0)
        w1, w0 = (A1 / a1 if a1 else 0.0), (A0 / a0 if a0 else 0.0)
        m1, m0 = _ratio(P1, A1), _ratio(P0, A0)
        c = (P1 / a1 if a1 else 0.0) - (P0 / a0 if a0 else 0.0)      # = w1·m1 − w0·m0
        rate = w0 * (m1 - m0) if (m1 is not None and m0 is not None) else 0.0
        items.append({"sid": key[0], "asin": key[1], "store": (r1 or r0).get("store"),
                      "item_name": (r1 or r0).get("item_name") or "",
                      "amount": round(A1, 2), "amount_prev": round(A0, 2),
                      "share": _pct_pts(w1), "share_prev": _pct_pts(w0),
                      "margin": _pct_pts(m1), "margin_prev": _pct_pts(m0),
                      "contribution_pts": round(c * 100, 3), "rate_pts": round(rate * 100, 3),
                      "mix_pts": round((c - rate) * 100, 3),
                      "status": "新增" if not A0 and A1 else "停售" if A0 and not A1 else ""})
    m1_tot, m0_tot = _ratio(p1, a1), _ratio(p0, a0)
    return {"margin": _pct_pts(m1_tot), "margin_prev": _pct_pts(m0_tot),
            "delta_pts": round((m1_tot - m0_tot) * 100, 2) if m1_tot is not None and m0_tot is not None else None,
            "rate_pts": round(sum(i["rate_pts"] for i in items), 2),
            "mix_pts": round(sum(i["mix_pts"] for i in items), 2),
            "amount": round(a1, 2), "amount_prev": round(a0, 2), "profit": round(p1, 2), "profit_prev": round(p0, 2),
            "items": items}


def _side(t: Dict[str, Any]) -> Dict[str, Optional[float]]:
    amt = float(t.get("amount") or 0)
    return {"tacos": _pct_pts(t.get("tacos")), "acos": _pct_pts(t.get("acos")),
            "refund_rate": _pct_pts(t.get("refund_rate")), "aov": t.get("aov"),
            "promo_share": _pct_pts(_ratio(float(t.get("promotion_discount") or 0), amt)),
            "ad_order_share": _pct_pts(t.get("ad_order_share")), "cvr": _pct_pts(t.get("cvr")),
            "spend": t.get("spend"), "amount": t.get("amount")}


def margin_diagnosis(start: str, end: str, sids: Optional[List[int]] = None, top: int = 8) -> Dict[str, Any]:
    start, end = Q.parse_range(start, end)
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
                     ("aov", "客单价"), ("ad_order_share", "广告订单占比"), ("cvr", "转化率")):
        a, b = s1.get(k), s0.get(k)
        co.append({"metric": label, "now": a, "before": b,
                   "change": round(a - b, 2) if a is not None and b is not None else None})
    stores = _decompose(_rows(start, end, sids, "store"), _rows(ps, pe, sids, "store"))["items"]
    series = Q.series(start, end, sids)
    complete = sum(1 for d in series if d["complete"])
    d = dec["delta_pts"]
    if d is None:
        summary = "两个区间里至少有一个没有销售额，算不出毛利率变化"
    else:
        main = "单品毛利率变化" if abs(dec["rate_pts"]) >= abs(dec["mix_pts"]) else "销售结构变化"
        summary = (f"毛利率 {dec['margin_prev']}% → {dec['margin']}%（{d:+.2f} 个点）；其中单品毛利率效应 "
                   f"{dec['rate_pts']:+.2f} 个点、结构效应 {dec['mix_pts']:+.2f} 个点，主要来自{main}")
    return {"start": start, "end": end, "prev_start": ps, "prev_end": pe, "currency": Q._currency(),
            "summary": summary, **dec,
            "drags": drags, "lifts": lifts, "co_movements": co,
            "stores": sorted(stores, key=lambda i: i["contribution_pts"])[:10],
            "complete_days": complete, "days": len(series),
            "method": "毛利率 = 订单毛利 ÷ 销售额（总和÷总和）。逐 ASIN 拆成「单品毛利率效应 = 上期占比 × 毛利率变化」和"
                      "「结构效应 = 其余部分（占比变化、新增、停售）」，两者相加正好等于总变化。广告 / 退款 / 促销 / 客单价"
                      "是同期变化，领星没公开订单毛利的扣费口径，不折算成点数。",
            "caveat": (f"本期只有 {complete}/{len(series)} 天数据完整，最近几天的订单毛利可能还没算齐"
                       if complete < len(series) else "")}
