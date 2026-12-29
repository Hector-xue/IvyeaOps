"""选品 SOP 的规则：评分、红线、利润模型。全部是纯函数，数字只在这里算。

报告里展示的每个分数都带着它的规则文字（``rule``），用户能对着规则复核，不是黑箱。
阈值来源见 /root/IvyeaOps-选品分析SOP方案-2026-12-02.md（卖家精灵《20+ 条选品思路》、
Jungle Scout Niche Score、Helium 10 Black Box 的公开筛选习惯，取中位偏保守的值）。

约定：
- 百分比都是百分数（23.5 表示 23.5%）。
- 任何输入都可能是 None（这一步没取到）；None 不参与计分，**0 是真实值，照常计分**。
- 金额是站点本地币种。
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ── 选品画像（用户约束）默认值 ────────────────────────────────────────────────

DEFAULT_PROFILE: Dict[str, Any] = {
    "price": None,            # 计划售价；空 = 取主流价格带中位价
    "price_min": None,        # 能接受的售价区间（只做提示，不做红线）
    "price_max": None,
    "target_margin": 30.0,    # 目标毛利率 %：利润维度到这里满分
    "purchase_cny": None,     # 采购价（人民币/件）；空 = 1688 同款中位价
    "freight": None,          # 头程（站点币/件）；空 = FBA 配送费 × freight_ratio
    "freight_ratio": 0.4,     # 海运头程 ≈ FBA 配送费的 40%（两者都随体积重量走）
    "referral_rate": 15.0,    # 佣金率 %（多数类目 15%）
    "ad_share": 40.0,         # 广告单占比 %（稳定期）
    "stock_months": 2.0,      # 首批备货月数
    "voc_top": 8,             # 取多少个头部竞品的买家声音（每个 1 点）
    "patents": True,          # 查专利（60 点）
    "options": [],            # 勾上的附加项（数据源登记的、要额外花钱的那些，见 sources.Option）
    # 红线（命中即「不建议」）
    "red_amazon_share": 50.0,
    "red_top3_share": 70.0,
    "red_min_margin": 10.0,
    "red_return_rate": 15.0,
}

#: 用户能改的数值项和它们的合理范围（越界报 400，不悄悄截断）
PROFILE_LIMITS: Dict[str, Tuple[float, float]] = {
    "price": (0.01, 100000), "price_min": (0, 100000), "price_max": (0, 100000),
    "target_margin": (1, 90), "purchase_cny": (0.01, 1000000), "freight": (0, 100000),
    "freight_ratio": (0, 5), "referral_rate": (0, 50), "ad_share": (0, 100), "stock_months": (0.5, 12),
    "voc_top": (0, 20), "red_amazon_share": (0, 100), "red_top3_share": (0, 100),
    "red_min_margin": (-100, 90), "red_return_rate": (0, 100),
}


#: 条件海选的筛选项（与数据源无关的名字；各家适配层自己翻成接口参数）。百分比是百分数。
FILTER_FIELDS: Dict[str, Tuple[str, float, float]] = {
    "price_min": ("均价下限", 0, 100000), "price_max": ("均价上限", 0, 100000),
    "units_min": ("Top100 月销量下限", 0, 1e9), "units_max": ("Top100 月销量上限", 0, 1e9),
    "top3_max": ("头部 3 品销量占比上限 %", 0, 100), "amazon_max": ("自营占比上限 %", 0, 100),
    "new_min": ("近 3 个月新品销量占比下限 %", 0, 100), "reviews_max": ("平均评论数上限", 0, 1e7),
}

#: 海选预设。取自卖家精灵《20+ 条大数据选品思路》里的三类卖家打法，数值取中位偏保守。
PRESETS: Dict[str, Dict[str, Any]] = {
    "steady": {"label": "稳健入门", "desc": "价格适中、头部不垄断、自营少",
               "filters": {"price_min": 15, "price_max": 60, "top3_max": 50, "amazon_max": 20,
                           "reviews_max": 1500, "units_min": 3000}},
    "newcomer": {"label": "新品友好", "desc": "近 3 个月新品拿得到销量、评论门槛低",
                 "filters": {"new_min": 10, "reviews_max": 800, "top3_max": 60}},
    "bigmarket": {"label": "大盘资金型", "desc": "体量大、客单高，适合有资金和供应链的团队",
                  "filters": {"units_min": 50000, "price_min": 30}},
}


def clean_filters(raw: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """只留认识的筛选项；空值丢掉；越界报错。"""
    out: Dict[str, float] = {}
    for key, value in (raw or {}).items():
        if key not in FILTER_FIELDS or value in (None, ""):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{FILTER_FIELDS[key][0]} 不是数字：{value!r}") from None
        label, lo, hi = FILTER_FIELDS[key]
        if math.isnan(number) or not (lo <= number <= hi):
            raise ValueError(f"{label} 超出范围 {lo:g}~{hi:g}")
        out[key] = number
    for lo_key, hi_key in (("price_min", "price_max"), ("units_min", "units_max")):
        if lo_key in out and hi_key in out and out[lo_key] > out[hi_key]:
            raise ValueError(f"{FILTER_FIELDS[lo_key][0]}大于{FILTER_FIELDS[hi_key][0]}")
    return out


def merge_profile(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """用户给的画像 + 默认值。非法值抛 ValueError（带中文原因）。"""
    out = dict(DEFAULT_PROFILE)
    out["options"] = list(DEFAULT_PROFILE["options"])     # 列表别和默认值共用一份
    for key, value in (raw or {}).items():
        if key not in DEFAULT_PROFILE:
            continue
        if key == "patents":
            out[key] = bool(value)
            continue
        if key == "options":
            # 只收短字符串；是不是这家数据源真有的附加项由 sources.chosen_options 判断（别家的 key 忽略）
            items = value if isinstance(value, (list, tuple)) else []
            out[key] = list(dict.fromkeys(str(x)[:40] for x in items if isinstance(x, str) and x.strip()))[:8]
            continue
        if value in (None, ""):
            out[key] = DEFAULT_PROFILE[key]
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} 不是数字：{value!r}") from None
        lo, hi = PROFILE_LIMITS[key]
        if not (lo <= number <= hi) or math.isnan(number):
            raise ValueError(f"{key} 超出范围 {lo}~{hi}：{number}")
        out[key] = int(number) if key == "voc_top" else number
    if out["price_min"] is not None and out["price_max"] is not None and out["price_min"] > out["price_max"]:
        raise ValueError("售价区间下限大于上限")
    return out


# ── 打分工具 ─────────────────────────────────────────────────────────────────

def lin(value: Optional[float], good: float, bad: float) -> Optional[float]:
    """value 在 good 处 100 分、bad 处 0 分，线性，两端截断。good 可大于或小于 bad。"""
    if value is None:
        return None
    if good == bad:
        return 100.0 if value == good else 0.0
    score = (value - bad) / (good - bad) * 100.0
    return round(max(0.0, min(100.0, score)), 1)


def log_score(value: Optional[float], zero_at: float, full_at: float) -> Optional[float]:
    """对数映射：zero_at 处 0 分，full_at 处 100 分（规模类指标跨好几个数量级）。"""
    if value is None:
        return None
    if value <= 0:
        return 0.0
    lo, hi = math.log10(zero_at), math.log10(full_at)
    return round(max(0.0, min(100.0, (math.log10(value) - lo) / (hi - lo) * 100.0)), 1)


def median(values: Iterable[Optional[float]]) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return float(statistics.median(vals)) if vals else None


def fmt_num(value: Optional[float], digits: int = 0) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}"


def fmt_pct(value: Optional[float], digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}%"


# ── 衍生指标 ─────────────────────────────────────────────────────────────────

def low_review_share(ratings_bands: Sequence[Dict[str, Any]], limit: float = 300) -> Optional[float]:
    """Top100 里评论数 ≤ limit 的产品拿走了多少销量（%）：新品能不能靠少量评论卖动。"""
    if not ratings_bands:
        return None
    total = 0.0
    seen = False
    for band in ratings_bands:
        upper, share = band.get("upper"), band.get("share")
        if share is None:
            continue
        seen = True
        if upper is not None and upper <= limit:
            total += share
    return round(total, 2) if seen else None


def new_listing_stats(ext: Dict[str, Any], key: str = "new6m") -> Dict[str, Optional[float]]:
    """新品（近 N 个月上架）销量占比与平均月销。"""
    tier = (ext or {}).get(key) or {}
    units, products, total = tier.get("units"), tier.get("products"), (ext or {}).get("units")
    share = round(units / total * 100.0, 2) if units is not None and total else None
    avg = round(units / products, 1) if units is not None and products else None
    return {"share": share, "avg_units": avg, "products": products}


def yoy(series: Sequence[Tuple[str, float]], months: int = 3) -> Optional[float]:
    """最近 months 个月合计 vs 去年同期合计（%）。序列不够 12+months 个月返回 None。"""
    if len(series) < 12 + months:
        return None
    data = dict(series)
    recent = [m for m, _ in series[-months:]]
    last_year = [f"{int(m[:4]) - 1}-{m[5:]}" for m in recent]
    if not all(m in data for m in last_year):
        return None
    now, before = sum(data[m] for m in recent), sum(data[m] for m in last_year)
    return round((now - before) / before * 100.0, 1) if before > 0 else None


def _latest_run(series: Sequence[Tuple[str, float]]) -> List[Tuple[str, float]]:
    """序列末尾那一段**连续**的月份（中间断档的话，只要断档之后那一段）。"""
    rows = sorted(series)
    def idx(m: str) -> int:
        return int(m[:4]) * 12 + int(m[5:7])
    start = len(rows) - 1
    while start > 0 and idx(rows[start][0]) - idx(rows[start - 1][0]) == 1:
        start -= 1
    return rows[start:] if rows else []


def seasonality(series: Sequence[Tuple[str, float]], years: int = 3, min_months: int = 24) -> Dict[str, Any]:
    """按自然月取最近 years 年的平均，峰谷比 = 最旺月 ÷ 最淡月。≥3 判强季节。

    只用末尾连续的那一段，且至少 min_months 个月（两个周期才看得出是不是年年如此）。
    2026-12-03 实跑：日本站「ヨガマット」的搜索趋势 2022-12 直接跳到 2025-09，断了快三年，前后量级差十几倍；
    原来按「最后 36 个点」当连续月份平均，算出「峰谷比 10.2 倍、1~4 月和 8 月是旺季」，是假的。"""
    run = _latest_run(series)
    if len(run) < min_months:
        why = (f"数据源给的月度数据中间断档，断档后只有连续 {len(run)} 个月" if len(run) < len(list(series))
               else f"数据源只给了 {len(run)} 个月")
        return {"ratio": None, "peaks": [], "troughs": [], "strong": False, "by_month": {},
                "reason": f"{why}，不够 {min_months} 个月，不判季节"}
    recent = run[-12 * years:]
    buckets: Dict[int, List[float]] = {}
    for month, value in recent:
        buckets.setdefault(int(month[5:]), []).append(value)
    by_month = {m: sum(v) / len(v) for m, v in sorted(buckets.items())}
    if len(by_month) < 12:
        return {"ratio": None, "peaks": [], "troughs": [], "strong": False, "by_month": by_month}
    hi, lo = max(by_month.values()), min(by_month.values())
    mean = sum(by_month.values()) / len(by_month)
    ratio = round(hi / lo, 2) if lo > 0 else None
    peaks = [m for m, v in by_month.items() if v >= mean * 1.3]
    troughs = [m for m, v in by_month.items() if v <= mean * 0.75]
    return {"ratio": ratio, "peaks": peaks, "troughs": troughs,
            "strong": bool(ratio is not None and ratio >= 3), "by_month": {str(k): round(v) for k, v in by_month.items()}}


def price_bands(products: Sequence[Dict[str, Any]], buckets: int = 5) -> List[Dict[str, Any]]:
    """按价格把 Top100 分成等数量的几档，看每档拿走多少销量、单品效率多高。

    效率 = 销量占比 ÷ 商品数占比：>1 说明这一档的单品卖得比平均好（需求集中、供给不足）。
    """
    rows = [p for p in products if p.get("price") is not None and p["price"] > 0]
    if len(rows) < buckets:
        return []
    rows.sort(key=lambda p: p["price"])
    total_units = sum(p.get("units") or 0 for p in rows)
    size = len(rows) / buckets
    bands = []
    for b in range(buckets):
        chunk = rows[int(round(b * size)):int(round((b + 1) * size))]
        if not chunk:
            continue
        units = sum(p.get("units") or 0 for p in chunk)
        share_units = units / total_units * 100.0 if total_units else None
        share_count = len(chunk) / len(rows) * 100.0
        bands.append({
            "lo": chunk[0]["price"], "hi": chunk[-1]["price"], "count": len(chunk), "units": units,
            "share": round(share_units, 1) if share_units is not None else None,
            "efficiency": round(share_units / share_count, 2) if share_units is not None else None,
            "median_price": median(p["price"] for p in chunk),
            "median_fba": median(p.get("fba_fee") for p in chunk),
        })
    return bands


def main_band(bands: Sequence[Dict[str, Any]], profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """主攻价格带：在用户能接受的售价区间里，销量占比最高的那一档。区间外全被排除时退回全体。"""
    if not bands:
        return None
    lo, hi = profile.get("price_min"), profile.get("price_max")
    pool = [b for b in bands
            if (lo is None or b["hi"] >= lo) and (hi is None or b["lo"] <= hi)] or list(bands)
    return max(pool, key=lambda b: (b.get("share") or 0))


def flow_value(cpc: Optional[float], price: Optional[float]) -> Optional[float]:
    """货流值 = CPC ÷ 均价（%）：卖 100 块货要花多少钱买一次点击。越低引流越便宜。"""
    if cpc is None or not price:
        return None
    return round(cpc / price * 100.0, 1)


def long_tail_share(keywords: Sequence[Dict[str, Any]]) -> Optional[float]:
    """核心词表里 3 个词及以上的长尾词占了多少搜索量（%）。"""
    vols = [(k.get("words") or 0, k.get("search_volume")) for k in keywords if k.get("search_volume") is not None]
    total = sum(v for _, v in vols)
    if not total:
        return None
    return round(sum(v for w, v in vols if w >= 3) / total * 100.0, 1)


def voc_aggregate(says: Sequence[Dict[str, Any]], top: int = 10) -> Dict[str, Any]:
    """把多个竞品的 Customers Say 主题合并：痛点按负面提及数排，卖点按正面提及数排。"""
    merged: Dict[str, Dict[str, Any]] = {}
    covered = 0
    for item in says:
        topics = (item or {}).get("topics") or []
        if topics:
            covered += 1
        for t in topics:
            row = merged.setdefault(t["topic"], {"topic": t["topic"], "mention": 0.0, "positive": 0.0,
                                                 "negative": 0.0, "products": 0, "sample": ""})
            row["mention"] += t.get("mention") or 0
            row["positive"] += t.get("positive") or 0
            row["negative"] += t.get("negative") or 0
            row["products"] += 1
            if not row["sample"] and t.get("content"):
                row["sample"] = t["content"]
    rows = list(merged.values())
    for r in rows:
        r["neg_rate"] = round(r["negative"] / r["mention"] * 100.0, 1) if r["mention"] else None
    pains = sorted((r for r in rows if r["negative"] > 0), key=lambda r: (r["negative"], r["neg_rate"] or 0),
                   reverse=True)[:top]
    drivers = sorted((r for r in rows if r["positive"] > 0), key=lambda r: r["positive"], reverse=True)[:top]
    return {"pains": pains, "drivers": drivers, "products_covered": covered}


def trimmed_median(values: Sequence[float]) -> Optional[float]:
    """去掉四分位距 1.5 倍以外的离群值再取中位数（1688 搜索常混进配件和整箱价）。"""
    vals = sorted(v for v in values if v is not None and v > 0)
    if not vals:
        return None
    if len(vals) >= 4:
        q1, q3 = vals[len(vals) // 4], vals[(len(vals) * 3) // 4]
        iqr = q3 - q1
        kept = [v for v in vals if q1 - 1.5 * iqr <= v <= q3 + 1.5 * iqr]
        vals = kept or vals
    return float(statistics.median(vals))


# ── 利润模型 ─────────────────────────────────────────────────────────────────

def _line(key: str, label: str, value: Optional[float], basis: str, note: str = "") -> Dict[str, Any]:
    return {"key": key, "label": label, "value": None if value is None else round(value, 2),
            "basis": basis, "note": note}


def _rank_median(ranked: Sequence[Dict[str, Any]], start: int, end: int) -> Optional[float]:
    """按月销降序排好的竞品里，第 start~end 名（从 1 数）的月销中位数。"""
    return median(p["units"] for p in ranked[start - 1:end])


def _listed_within(online_date: Any, days: int, today: Optional[date] = None) -> bool:
    try:
        listed = datetime.strptime(str(online_date)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    return 0 <= ((today or date.today()) - listed).days <= days


def profit_model(*, profile: Dict[str, Any], band: Optional[Dict[str, Any]], all_products: Sequence[Dict[str, Any]],
                 purchase_cny_market: Optional[float], fx_cny_per_unit: Optional[float],
                 keyword: Dict[str, Any], return_rate: Optional[float],
                 new6m_avg_units: Optional[float], today: Optional[date] = None,
                 no_sourcing: str = "") -> Dict[str, Any]:
    """单件利润 = 售价 − 佣金 − FBA 配送费 − 采购 − 头程 − 广告 − 退货损失；再按三档月销算月利润和回本。

    每一行带 basis：实测（数据源原值）/ 估算（按规则推）/ 用户（画像里填的）。缺关键项时 ok=False 并说清缺什么。
    """
    missing: List[str] = []
    lines: List[Dict[str, Any]] = []

    # 售价
    if profile.get("price") is not None:
        price, price_basis, price_note = profile["price"], "用户", ""
    elif band and band.get("median_price") is not None:
        price, price_basis = band["median_price"], "实测"
        price_note = f"主流价格带 {fmt_num(band['lo'], 2)}–{fmt_num(band['hi'], 2)} 的中位价"
    else:
        price, price_basis, price_note = None, "", ""
        missing.append("售价（没取到竞品价格）")
    lines.append(_line("price", "售价", price, price_basis, price_note))

    referral = price * profile["referral_rate"] / 100.0 if price is not None else None
    lines.append(_line("referral", "佣金", referral, "估算", f"售价 × {profile['referral_rate']:g}%"))

    # FBA 配送费：同价格带竞品中位数，没有就全体中位数
    fba = band.get("median_fba") if band else None
    fba_note = "主流价格带竞品 FBA 费中位数"
    if fba is None:
        fba = median(p.get("fba_fee") for p in all_products)
        fba_note = "Top100 竞品 FBA 费中位数"
    if fba is None:
        missing.append("FBA 配送费")
    lines.append(_line("fba", "FBA 配送费", fba, "实测" if fba is not None else "", fba_note))

    # 采购
    if profile.get("purchase_cny") is not None:
        cny, cny_basis, cny_note = profile["purchase_cny"], "用户", "你填的采购价"
    else:
        cny, cny_basis, cny_note = purchase_cny_market, "估算", "1688 同款报价去离群后的中位数，规格需核实"
    purchase = cny / fx_cny_per_unit if (cny is not None and fx_cny_per_unit) else None
    if cny is None:
        # no_sourcing = 数据源压根没有货源价（不是「搜了没搜到」），照实说
        missing.append(f"采购价（{no_sourcing or '1688 没搜到同款'}，可在高级里填）")
    elif not fx_cny_per_unit:
        missing.append("汇率（实时汇率取不到）")
    lines.append(_line("purchase", "采购价", purchase, cny_basis if purchase is not None else "",
                       f"{cny_note}（¥{fmt_num(cny, 2)}）" if cny is not None else cny_note))

    # 头程
    if profile.get("freight") is not None:
        freight, fr_basis, fr_note = profile["freight"], "用户", "你填的头程"
    else:
        freight = fba * profile["freight_ratio"] if fba is not None else None
        fr_basis, fr_note = "估算", f"FBA 配送费 × {profile['freight_ratio']:g}（海运估算）"
    lines.append(_line("freight", "头程", freight, fr_basis if freight is not None else "", fr_note))

    # 广告：美国站有 Sorftime 的每单广告成本 CPO；没有就用 CPC ÷ 点击转化率；再没有就按理论 ACoS
    share = profile["ad_share"] / 100.0
    cpo, cpc, conv, acos = keyword.get("cpo"), keyword.get("cpc"), keyword.get("click_conversion"), keyword.get("acos")
    if cpo is not None:
        per_order, ad_note = cpo, f"主关键词每单广告成本 {fmt_num(cpo, 2)} × 广告单占比 {profile['ad_share']:g}%"
    elif cpc is not None and conv:
        per_order = cpc / (conv / 100.0)
        ad_note = f"CPC {fmt_num(cpc, 2)} ÷ 点击转化率 {fmt_pct(conv)} × 广告单占比 {profile['ad_share']:g}%"
    elif acos is not None and price is not None:
        per_order = price * acos / 100.0
        ad_note = f"售价 × 理论 ACoS {fmt_pct(acos)} × 广告单占比 {profile['ad_share']:g}%"
    elif cpc is not None:
        per_order = cpc / 0.10
        ad_note = f"CPC {fmt_num(cpc, 2)} ÷ 假设转化率 10% × 广告单占比 {profile['ad_share']:g}%（该站点没有转化率数据）"
    else:
        per_order, ad_note = None, "没取到 CPC"
    ads = per_order * share if per_order is not None else None
    lines.append(_line("ads", "广告", ads, "估算" if ads is not None else "", ad_note))

    # 退货：退回的件按丢一次配送费 + 一半货值估
    if return_rate is not None and fba is not None and purchase is not None:
        returns = return_rate / 100.0 * (fba + purchase * 0.5)
        ret_note = f"类目退货率 {fmt_pct(return_rate)} ×（FBA 费 + 采购价 × 50%）"
    else:
        returns, ret_note = None, "退货率或成本缺失，未计"
    lines.append(_line("returns", "退货损失", returns, "估算" if returns is not None else "", ret_note))

    costs = [referral, fba, purchase, freight, ads, returns]
    required = [referral, fba, purchase, freight]
    ok = price is not None and all(c is not None for c in required)
    # 独立从未舍入的必需行计算，避免从已舍入的含广告利润倒推。
    pre_ad = price - sum(required) if ok else None
    unit_profit = price - sum(c for c in costs if c is not None) if ok else None
    margin = round(unit_profit / price * 100.0, 1) if ok and price else None
    landed = purchase + freight if purchase is not None and freight is not None else None

    # 三档月销（单品）。全部用中位数：平均值会被一两个爆款拉高（实测新品平均 1.3 万件，而第 25–50 名才一千出头）。
    ranked = sorted((p for p in all_products if p.get("units") is not None), key=lambda p: p["units"], reverse=True)
    low_units = _rank_median(ranked, 75, 100) if len(ranked) >= 80 else _rank_median(ranked, 50, 100) if len(ranked) >= 60 else None
    high_units = _rank_median(ranked, 25, 50) if len(ranked) >= 50 else median(p["units"] for p in ranked)
    fresh = [p["units"] for p in ranked if _listed_within(p.get("online_date"), 365, today)]
    if len(fresh) >= 3:
        base_units, base_note = median(fresh), f"Top100 里近 12 个月上架的 {len(fresh)} 个新品月销中位数"
    else:
        base_units = _rank_median(ranked, 50, 100) if len(ranked) >= 60 else None
        base_note = "Top100 第 50–100 名月销中位数（近 12 个月上架的新品不足 3 个）"
    if base_units is not None and high_units is not None and base_units > high_units:
        base_units, base_note = high_units, base_note + "，高于乐观档，按乐观档封顶"
    if base_units is not None and low_units is not None and base_units < low_units:
        base_units, base_note = low_units, base_note + "，低于保守档，按保守档托底"
    if new6m_avg_units:
        base_note += f"；长尾分层里近 6 个月新品平均月销 {fmt_num(new6m_avg_units, 0)}（均值易被爆款拉高，仅参考）"
    scenarios = []
    for key, label, u, note in (
        ("low", "保守", low_units, "Top100 第 75–100 名月销中位数"),
        ("base", "基准", base_units, base_note),
        ("high", "乐观", high_units, "Top100 第 25–50 名月销中位数"),
    ):
        monthly = round(u * unit_profit, 0) if (u is not None and unit_profit is not None) else None
        scenarios.append({"key": key, "label": label, "units": None if u is None else round(u),
                          "revenue": round(u * price) if (u is not None and price is not None) else None,
                          "monthly_profit": monthly, "note": note})

    capital = payback = None
    if base_units and landed is not None:
        capital = round(base_units * profile["stock_months"] * landed)
        base_profit = scenarios[1]["monthly_profit"]
        if base_profit and base_profit > 0:
            payback = round(capital / base_profit, 1)

    return {
        "ok": ok, "missing": missing, "price": price, "lines": lines,
        "pre_ad_contribution": None if pre_ad is None else round(pre_ad, 2),
        "pre_ad_rate_pct": round(pre_ad / price * 100, 2) if ok and price else None,
        "unit_profit": None if unit_profit is None else round(unit_profit, 2),
        "margin": margin, "landed_cost": None if landed is None else round(landed, 2),
        "scenarios": scenarios, "first_batch_capital": capital, "payback_months": payback,
        "stock_months": profile["stock_months"],
    }


# ── 机会池打分（只用候选行自带的字段，海选时不额外扣点）──────────────────────

#: 机会分至少要有这么多权重的维度有数据（满分 100）
MIN_SCORE_WEIGHT = 50


def candidate_score(c: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    parts = {
        "demand": log_score(c.get("top100_units"), 1000, 100000),
        "concentration": lin(c.get("top3_product_share"), 20, 70),
        "amazon": lin(c.get("amazon_share"), 10, 50),
        "reviews": lin(c.get("avg_reviews"), 300, 5000),
        "newcomer": lin(c.get("new3m_share"), 10, 0),
    }
    weights = {"demand": 30, "concentration": 25, "amazon": 15, "reviews": 15, "newcomer": 15}
    got = {k: v for k, v in parts.items() if v is not None}
    total_w = sum(weights[k] for k in got)
    # 一半以上的权重没数据就不打分：西柚的类目搜索只有销量，只靠「需求」一项打出来个个 100 分（2026-12-10 实跑）
    score = round(sum(got[k] * weights[k] for k in got) / total_w) if total_w >= MIN_SCORE_WEIGHT else None
    flags = []
    if c.get("amazon_share") is not None and c["amazon_share"] > profile["red_amazon_share"]:
        flags.append(f"自营占比 {fmt_pct(c['amazon_share'])}")
    if c.get("top3_product_share") is not None and c["top3_product_share"] > profile["red_top3_share"]:
        flags.append(f"头部 3 品占 {fmt_pct(c['top3_product_share'])}")
    notes = []
    if c.get("peak_season"):
        notes.append(f"旺季 {c['peak_season']}")
    price = c.get("avg_price")
    lo, hi = profile.get("price_min"), profile.get("price_max")
    if price is not None and ((lo is not None and price < lo) or (hi is not None and price > hi)):
        notes.append("均价不在你的售价区间")
    if c.get("china_share") is not None and c["china_share"] >= 80:
        notes.append(f"中国卖家占 {fmt_pct(c['china_share'], 0)}，易打价格战")
    if score is None and got:
        notes.append("数据源只给了销量等少数几项，不打机会分；勾选后深度评估会从 Top100 算全")
    return {"score": score, "parts": parts, "flags": flags, "notes": notes}


# ── 深度评估：五维评分 + 红线 + 结论 ───────────────────────────────────────

DIM_WEIGHTS = {"demand": 25, "competition": 30, "trend": 15, "profit": 20, "risk": 10}
DIM_LABELS = {"demand": "需求", "competition": "竞争", "trend": "趋势", "profit": "利润", "risk": "风险"}
VERDICT_TEXT = {
    "go": "值得立项：进入打样和小批量测款",
    "caution": "谨慎：只有拿得出明确差异化时再做",
    "no": "不建议：换一个细分市场",
    "insufficient": "数据不足：关键数据没取到，先别下结论",
}


def _part(label: str, value_text: str, score: Optional[float], rule: str) -> Dict[str, Any]:
    return {"label": label, "value": value_text, "score": score, "rule": rule}


def score_report(m: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    """m 是 engine 汇总好的指标（键见下面各处 m.get）。返回五维分、总分、红线、结论。"""
    target = max(float(profile["target_margin"]), 11.0)
    dims: Dict[str, List[Dict[str, Any]]] = {
        "demand": [
            _part("Top100 月销量", fmt_num(m.get("top100_units")), log_score(m.get("top100_units"), 1000, 100000),
                  "1 千件 0 分 → 10 万件 100 分（对数）"),
            _part("主关键词月搜索量", fmt_num(m.get("search_volume")), log_score(m.get("search_volume"), 3000, 300000),
                  "3 千 0 分 → 30 万 100 分（对数）"),
        ],
        "competition": [
            _part("头部 3 品销量占比", fmt_pct(m.get("top3_product_share")), lin(m.get("top3_product_share"), 20, 70),
                  "≤20% 满分，≥70% 0 分"),
            _part("亚马逊自营占比", fmt_pct(m.get("amazon_share")), lin(m.get("amazon_share"), 10, 50),
                  "≤10% 满分，≥50% 0 分"),
            _part("Top100 平均评论数", fmt_num(m.get("avg_reviews")), lin(m.get("avg_reviews"), 300, 5000),
                  "≤300 满分，≥5000 0 分"),
            _part("评论 ≤300 的产品销量占比", fmt_pct(m.get("low_review_share")), lin(m.get("low_review_share"), 25, 2),
                  "≥25% 满分，≤2% 0 分（新品靠少量评论能不能卖动）"),
            _part("近 6 个月新品销量占比", fmt_pct(m.get("new6m_share")), lin(m.get("new6m_share"), 15, 1),
                  "≥15% 满分，≤1% 0 分"),
        ],
        "trend": [
            _part("类目近 3 个月同比", fmt_pct(m.get("category_yoy")), lin(m.get("category_yoy"), 20, -20),
                  "≥+20% 满分，≤−20% 0 分"),
            _part("主关键词近 3 个月同比", fmt_pct(m.get("keyword_yoy")), lin(m.get("keyword_yoy"), 30, -20),
                  "≥+30% 满分，≤−20% 0 分"),
            _part("季节性峰谷比", "—" if m.get("season_ratio") is None else f"{m['season_ratio']:.1f} 倍",
                  lin(m.get("season_ratio"), 1.5, 4), "≤1.5 倍满分，≥4 倍 0 分（强季节要压库存赌旺季）"),
        ],
        "profit": [
            _part("基准情景毛利率", fmt_pct(m.get("margin")), lin(m.get("margin"), target, 10),
                  f"≥目标 {target:g}% 满分，≤10% 0 分"),
        ],
        "risk": [
            _part("类目退货率", fmt_pct(m.get("return_rate")), lin(m.get("return_rate"), 3, 12), "≤3% 满分，≥12% 0 分"),
            _part("中国卖家销量占比", fmt_pct(m.get("china_share")), lin(m.get("china_share"), 50, 95),
                  "≤50% 满分，≥95% 0 分（同质化价格战风险）"),
            _part("近 5 年相关专利数", fmt_num(m.get("recent_patents")), lin(m.get("recent_patents"), 2, 20),
                  "≤2 件满分，≥20 件 0 分（命中不等于侵权，要人工核对）"),
        ],
    }
    out_dims = []
    for key, parts in dims.items():
        scored = [p["score"] for p in parts if p["score"] is not None]
        out_dims.append({"key": key, "label": DIM_LABELS[key], "weight": DIM_WEIGHTS[key],
                         "score": round(sum(scored) / len(scored)) if scored else None, "parts": parts})
    avail = [d for d in out_dims if d["score"] is not None]
    weight = sum(d["weight"] for d in avail)
    total = round(sum(d["score"] * d["weight"] for d in avail) / weight) if weight else None

    red = []
    checks = (
        ("amazon_share", "亚马逊自营占比", "red_amazon_share", ">", fmt_pct),
        ("top3_product_share", "头部 3 品销量占比", "red_top3_share", ">", fmt_pct),
        ("margin", "基准毛利率", "red_min_margin", "<", fmt_pct),
        ("return_rate", "类目退货率", "red_return_rate", ">", fmt_pct),
    )
    for key, label, limit_key, op, fmt in checks:
        value, limit = m.get(key), profile[limit_key]
        if value is None:
            continue
        if (op == ">" and value > limit) or (op == "<" and value < limit):
            red.append({"key": key, "label": label, "value": fmt(value), "threshold": f"{op} {fmt(limit)}"})

    by_key = {d["key"]: d for d in out_dims}
    if by_key["demand"]["score"] is None or by_key["competition"]["score"] is None:
        verdict = "insufficient"
    elif red:
        verdict = "no"
    elif total is not None and total >= 70:
        verdict = "go"
    elif total is not None and total >= 50:
        verdict = "caution"
    else:
        verdict = "no"
    return {"dims": out_dims, "total": total, "red_lines": red, "verdict": verdict,
            "verdict_text": VERDICT_TEXT[verdict], "coverage": weight}
