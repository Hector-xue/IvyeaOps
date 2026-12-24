"""参数 × 市场的交叉计算（纯函数，可单测、可手算复核）。

输入：
- products：类目 Top 商品行（``selection.parse.products`` 的形状：asin / price / units / rating / reviews / online_date）；
- rows：``extract.fill`` 的结果 {asin: {"values": {参数: 值}, "features": [...]}}；
- schema：``extract.define`` 的口径。

口径（报告里原样写出来）：
- **供给占比** = 这一段的商品数 / 有这个参数值的商品数；**销量占比** = 这一段的月销合计 / 有这个参数值的商品月销合计。
- **机会指数** = 销量占比 / 供给占比：> 1 说明这一段卖得比它的商品数该有的多。
- **空白段**：机会指数 ≥ ``GAP_INDEX`` 且供给占比 ≤ ``GAP_SUPPLY``% 且至少 ``MIN_SEGMENT`` 个商品（一两个商品的段是个别爆款，不算）。
- **集中段**：销量占比最高的那一段。
- **新品**：上架不满 ``NEW_MONTHS`` 个月；**卖起来的新品**：新品里月销 ≥ 全体中位数的。
- **覆盖不足**：读得到这个参数的商品 < ``MIN_COVERAGE``%（原文多半不写，比如壶嘴类型）。分段照列，但标「只供参考」、
  不判空白段、排到最后，定义书也不许拿它定规格（definition.clean_definition 拦）。
"""
from __future__ import annotations

import math
import statistics
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.selection.topn import months_listed

GAP_INDEX = 1.3
GAP_SUPPLY = 25.0
MIN_COVERAGE = 60.0        # 读得到这个参数的商品不到六成：分段只供参考，不判空白段、不拿来定规格
MIN_SEGMENT = 3
MAX_BINS = 5
NEW_MONTHS = 12


def _median(xs: Sequence[Optional[float]]) -> Optional[float]:
    v = [float(x) for x in xs if x is not None]
    return round(statistics.median(v), 2) if v else None


def _pct(part: float, whole: float) -> Optional[float]:
    return round(part / whole * 100.0, 1) if whole else None


def nice(x: float) -> float:
    """取两位有效数字，分段边界好读（1.73 → 1.7，1480 → 1500）。"""
    if x == 0:
        return 0.0
    mag = 10 ** (math.floor(math.log10(abs(x))) - 1)
    return round(round(x / mag) * mag, 6)


def fmt(x: float) -> str:
    return f"{x:g}"


def numeric_bins(values: Sequence[float], max_bins: int = MAX_BINS) -> List[Tuple[Optional[float], Optional[float], str]]:
    """数值参数分段：不同取值 ≤ max_bins 个就一值一段；否则按分位数切，边界取两位有效数字。

    返回 [(下界(不含), 上界(含), 标签)]，第一段下界 None、最后一段上界 None。"""
    distinct = sorted({round(v, 4) for v in values})
    if not distinct:
        return []
    if len(distinct) <= max_bins:
        return [(None if i == 0 else distinct[i - 1], None if i == len(distinct) - 1 else v, fmt(v))
                for i, v in enumerate(distinct)]
    s = sorted(values)
    edges: List[float] = []
    for k in range(1, max_bins):
        q = s[min(len(s) - 1, int(round(k * len(s) / max_bins)) - 1)]
        e = nice(q)
        if (not edges or e > edges[-1]) and e < s[-1]:
            edges.append(e)
    out: List[Tuple[Optional[float], Optional[float], str]] = []
    lo: Optional[float] = None
    for e in edges:
        out.append((lo, e, f"≤{fmt(e)}" if lo is None else f"{fmt(lo)}–{fmt(e)}"))
        lo = e
    out.append((lo, None, f">{fmt(lo)}" if lo is not None else "全部"))
    return out


def _bin_of(v: float, bins: Sequence[Tuple[Optional[float], Optional[float], str]]) -> str:
    for lo, hi, label in bins:
        if (lo is None or v > lo) and (hi is None or v <= hi):
            return label
    return bins[-1][2]


def labels_for(param: Dict[str, Any], rows: Dict[str, Dict[str, Any]]) -> Tuple[Dict[str, str], List[str]]:
    """每个商品落在哪一段 → ({asin: 段名}, 段名按顺序)。没值的商品不在里面。"""
    key = param["key"]
    vals = {a: r["values"][key] for a, r in rows.items() if key in (r.get("values") or {})}
    if param["type"] == "number":
        bins = numeric_bins([float(v) for v in vals.values()])
        return {a: _bin_of(float(v), bins) for a, v in vals.items()}, [b[2] for b in bins]
    order = [o for o in param.get("options") or [] if o in vals.values()]
    return {a: str(v) for a, v in vals.items()}, order


def segments(param: Dict[str, Any], products: Sequence[Dict[str, Any]], rows: Dict[str, Dict[str, Any]],
             today: Optional[date] = None) -> Dict[str, Any]:
    """一个参数的分段表 + 集中段 + 空白段 + 覆盖率。"""
    label_of, order = labels_for(param, rows)
    have = [p for p in products if p["asin"] in label_of]
    units_all = sum(p.get("units") or 0 for p in have)
    med_all = _median([p.get("units") for p in products])
    segs = []
    for lab in order:
        ps = [p for p in have if label_of[p["asin"]] == lab]
        if not ps:
            continue
        units = sum(p.get("units") or 0 for p in ps)
        new = [p for p in ps if _is_new(p, today)]
        segs.append({
            "label": lab, "products": len(ps), "supply_share": _pct(len(ps), len(have)),
            "units": round(units), "unit_share": _pct(units, units_all),
            "median_units": _median([p.get("units") for p in ps]), "median_price": _median([p.get("price") for p in ps]),
            "avg_rating": round(statistics.mean([p["rating"] for p in ps if p.get("rating") is not None]), 2)
            if any(p.get("rating") is not None for p in ps) else None,
            "new": len(new), "new_winners": sum(1 for p in new if med_all is not None and (p.get("units") or 0) >= med_all),
        })
    for s in segs:
        s["index"] = round(s["unit_share"] / s["supply_share"], 2) if s["unit_share"] is not None and s["supply_share"] else None
    lead = max(segs, key=lambda s: s["unit_share"] or 0) if segs else None
    coverage = _pct(len(have), len(products))
    reliable = (coverage or 0) >= MIN_COVERAGE
    gaps = [s for s in segs if reliable and s["index"] is not None and s["index"] >= GAP_INDEX
            and (s["supply_share"] or 0) <= GAP_SUPPLY and s["products"] >= MIN_SEGMENT]
    return {"key": param["key"], "name": param["name"], "unit": param.get("unit") or "", "type": param["type"],
            "coverage": coverage, "covered": len(have), "reliable": reliable,
            "segments": segs, "lead": lead["label"] if lead else None,
            "gaps": [g["label"] for g in sorted(gaps, key=lambda g: -(g["index"] or 0))],
            "spread": _spread(segs)}


def _spread(segs: Sequence[Dict[str, Any]]) -> float:
    """这个参数「分不分得开销量」：各段机会指数离 1 的平均距离。越大越值得在定义书里拍板。"""
    idx = [abs((s["index"] or 1) - 1) * (s["supply_share"] or 0) / 100 for s in segs]
    return round(sum(idx), 3)


def _is_new(p: Dict[str, Any], today: Optional[date] = None) -> bool:
    m = months_listed(p.get("online_date") or "", today)
    return m is not None and m < NEW_MONTHS


def price_bands(products: Sequence[Dict[str, Any]], n: int = 4) -> List[Tuple[Optional[float], Optional[float], str]]:
    """价格按分位数切 n 段，边界取两位有效数字。返回 [(下界(不含), 上界(含), 标签)]，首段下界、末段上界为 None。"""
    prices = sorted(float(p["price"]) for p in products if p.get("price"))
    if not prices:
        return []
    edges: List[float] = []
    for k in range(1, n):
        e = nice(prices[min(len(prices) - 1, int(len(prices) * k / n))])
        if (not edges or e > edges[-1]) and e < prices[-1]:
            edges.append(e)
    out: List[Tuple[Optional[float], Optional[float], str]] = []
    lo: Optional[float] = None
    for e in edges:
        out.append((lo, e, f"≤{fmt(e)}" if lo is None else f"{fmt(lo)}–{fmt(e)}"))
        lo = e
    out.append((lo, None, f">{fmt(lo)}" if lo is not None else "全部"))
    return out


def price_matrix(param: Dict[str, Any], products: Sequence[Dict[str, Any]], rows: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """价格带 × 参数段：每格的月销占全体（有参数值、有价格的商品）月销的比例。"""
    label_of, order = labels_for(param, rows)
    have = [p for p in products if p["asin"] in label_of and p.get("price")]
    bands = price_bands(have)
    total = sum(p.get("units") or 0 for p in have)
    out_rows: List[Dict[str, Any]] = []
    for band in bands:
        row: Dict[str, Any] = {"band": band[2], "cells": {}}
        for lab in order:
            ps = [p for p in have if label_of[p["asin"]] == lab and _bin_of(float(p["price"]), bands) == band[2]]
            row["cells"][lab] = {"products": len(ps), "unit_share": _pct(sum(p.get("units") or 0 for p in ps), total)}
        out_rows.append(row)
    return {"key": param["key"], "name": param["name"], "segments": order, "rows": out_rows}


def new_vs_old(schema: Dict[str, Any], products: Sequence[Dict[str, Any]], rows: Dict[str, Dict[str, Any]],
               today: Optional[date] = None) -> List[Dict[str, Any]]:
    """每个参数：新品和老品（数值看中位数、类别看最多的那个选项及占比），新品往哪边走。"""
    out = []
    new = [p for p in products if _is_new(p, today)]
    old = [p for p in products if not _is_new(p, today)]
    for param in schema["params"]:
        key = param["key"]

        def vals(ps: Sequence[Dict[str, Any]]) -> List[Any]:
            return [rows[p["asin"]]["values"][key] for p in ps if key in (rows.get(p["asin"]) or {}).get("values", {})]
        nv, ov = vals(new), vals(old)
        if param["type"] == "number":
            out.append({"key": key, "name": param["name"], "unit": param.get("unit") or "", "type": "number",
                        "new": _median(nv), "old": _median(ov), "n_new": len(nv), "n_old": len(ov)})
        else:
            def top(vs: List[Any]) -> Tuple[Optional[str], Optional[float]]:
                if not vs:
                    return None, None
                best = max(set(vs), key=vs.count)
                return best, _pct(vs.count(best), len(vs))
            (tn, sn), (to, so) = top(nv), top(ov)
            out.append({"key": key, "name": param["name"], "type": "category", "new": tn, "new_share": sn,
                        "old": to, "old_share": so, "n_new": len(nv), "n_old": len(ov)})
    return out


def feature_coverage(features: Sequence[str], products: Sequence[Dict[str, Any]], rows: Dict[str, Dict[str, Any]],
                     today: Optional[date] = None) -> List[Dict[str, Any]]:
    """每个功能点：几成商品有、有它的商品占几成销量、卖起来的新品里几成有。按商品覆盖率排。"""
    med_all = _median([p.get("units") for p in products])
    total_units = sum(p.get("units") or 0 for p in products)
    winners = [p for p in products if _is_new(p, today) and med_all is not None and (p.get("units") or 0) >= med_all]
    out = []
    for f in features:
        has = [p for p in products if f in (rows.get(p["asin"]) or {}).get("features", [])]
        out.append({"feature": f, "products": len(has), "share": _pct(len(has), len(products)),
                    "unit_share": _pct(sum(p.get("units") or 0 for p in has), total_units),
                    "winners": sum(1 for p in winners if p in has), "winners_total": len(winners)})
    out.sort(key=lambda x: -(x["share"] or 0))
    return out


def tier(share: Optional[float]) -> str:
    """功能点分层（报告和定义书共用一个口径）：≥70% 必备、30~70% 常见、<30% 少见。"""
    if share is None:
        return "少见"
    return "必备" if share >= 70 else ("常见" if share >= 30 else "少见")
