"""报告里的计算：纯函数，不碰网络，全部可以单测。

约定：None = 没数据（含 Sorftime 的 -1）；0 是真实的 0，任何判断都用 ``is None``，不用 ``or 默认值``。
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.insight.fetch import num, text, val
from app.services.listing.copy_rules import TITLE_MAX
from app.services.selection.parse import sale_price as _price


def median(values: Iterable[Optional[float]]) -> Optional[float]:
    xs = [float(v) for v in values if v is not None]
    return statistics.median(xs) if xs else None


def pct(part: Optional[float], whole: Optional[float], digits: int = 1) -> Optional[float]:
    if part is None or not whole:
        return None
    return round(part / whole * 100.0, digits)


def change(now: Optional[float], before: Optional[float], digits: int = 1) -> Optional[float]:
    """变化率（%）。before 为 0 或缺失时没法算。"""
    if now is None or before is None or before == 0:
        return None
    return round((now - before) / before * 100.0, digits)


def click_conversion(sales_90d: Any, clicks_90d: Any) -> Optional[float]:
    """点击转化率 = 90 天成交 ÷ 90 天点击（%）。点击没有或为 0 时没有定义，返回 None。

    不直接用数据源的 click_conversion_rate_90d：keyword_detail 里这个字段（2.57）与它自己的
    成交 ÷ 点击（80407 ÷ 968500 = 8.30%）对不上，而同一个词在 keyword_extends 里的同名字段是 8.3，
    理论 ACoS 反推出来的也是 8.3%（2026-12-02 核对）。自己算，口径唯一。"""
    sales, clicks = val(sales_90d), val(clicks_90d)
    if sales is None or not clicks:
        return None
    return round(sales / clicks * 100.0, 2)


def pit_competition(items: Any) -> List[Dict[str, Any]]:
    """keyword_detail.pit_competition_of_fp：["总坑位,1384,266,5.20", …]。
    数据源说明：类型, 出现过的商品数, 坑位数, 比值（商品数 ÷ 坑位数）。"""
    out = []
    for raw in items or []:
        parts = [p.strip() for p in str(raw).split(",")]
        if len(parts) < 4:
            continue
        out.append({"type": parts[0], "asins": val(parts[1]), "slots": val(parts[2]), "ratio": val(parts[3])})
    return out


# ── Sorftime 的几种「一串字符串」字段 ─────────────────────────────────────────

def top3_asins(items: Any) -> List[Dict[str, Any]]:
    """keyword_detail.top3_asin：["B01LP0U5X0,16.28%,12.78%", …] → 点击份额、转化份额。
    （三行的两个百分比分别加起来正好等于 share_click_rate / share_conversion_rate，口径已核对。）"""
    out = []
    for raw in items or []:
        parts = [p.strip() for p in str(raw).split(",")]
        if not parts or not re.fullmatch(r"[A-Z0-9]{10}", parts[0].upper()):
            continue
        out.append({"asin": parts[0].upper(),
                    "click_share": num(parts[1]) if len(parts) > 1 else None,
                    "conversion_share": num(parts[2]) if len(parts) > 2 else None})
    return out


def page_pairs(items: Any) -> List[Tuple[str, Optional[float]]]:
    """["第1页", "511", "第2页", "140"] → [("第1页", 511.0), …]。"""
    out = []
    if isinstance(items, list):
        for i in range(0, len(items) - 1, 2):
            out.append((text(items[i]), val(items[i + 1])))
    return out


def year_pairs(items: Any) -> List[Tuple[str, Optional[float]]]:
    out = []
    if isinstance(items, list):
        for i in range(0, len(items) - 1, 2):
            out.append((text(items[i]), val(items[i + 1])))
    return out


_POS = re.compile(r"page\s*(\d+)\s*,\s*pos\s*(\d+)\s*/\s*(\d+)", re.I)


def position(raw: Any) -> Optional[Dict[str, int]]:
    """"Page 3, Pos 23/48" → {"page": 3, "pos": 23, "of": 48}；没有曝光返回 None。"""
    m = _POS.search(str(raw or ""))
    if not m:
        return None
    return {"page": int(m.group(1)), "pos": int(m.group(2)), "of": int(m.group(3))}


def position_text(p: Optional[Dict[str, int]]) -> str:
    return "—" if not p else f"第 {p['page']} 页第 {p['pos']} 位"


def month_list(raw: Any) -> List[int]:
    """"5月" / "11月,12月" / "均衡" → [5] / [11, 12] / []。"""
    return [int(m) for m in re.findall(r"(\d{1,2})\s*月", str(raw or "")) if 1 <= int(m) <= 12]


# ── 时间序列 ─────────────────────────────────────────────────────────────────

def beijing_today() -> date:
    """生产机系统时区是美西，日期一律按北京时间算。"""
    return (datetime.utcnow() + timedelta(hours=8)).date()


def complete_months(series: Sequence[Tuple[str, float]], today: Optional[date] = None) -> List[Tuple[str, float]]:
    """去掉还没结束的当月。product_trend 的当月点其实是「截至今天的近 30 天」（12 月 2 日拿到的 2026-12
    = 36,973，和 11 月的 36,963 基本是同一段时间），当成独立月份算环比 / 同比会把上月重复计入。"""
    cur = (today or beijing_today()).strftime("%Y-%m")
    return [(k, v) for k, v in series if k[:7] < cur or len(k) != 7]


def _period(key: str) -> int:
    """'YYYY-MM' → 月序号；'YYYY-MM-DD' → 日序号。"""
    if len(key) >= 10:
        return date.fromisoformat(key[:10]).toordinal()
    return int(key[:4]) * 12 + int(key[5:7])


def last_n(series: Sequence[Tuple[str, float]], n: int) -> List[Tuple[str, float]]:
    """最近 n 个**日历**周期（月度按月、按天按日）里有数的点。

    不是「最后 n 个点」：数据源的序列可能中间断档（日本站某词 2022-12 直接跳到 2025-09），
    取最后 n 个点会把断档前后拼成看似连续的一段。"""
    rows = list(series)
    if not rows:
        return []
    try:
        end = _period(rows[-1][0])
        return [r for r in rows if _period(r[0]) > end - n]
    except (ValueError, IndexError):
        return rows[-n:]


def yoy_months(series: Sequence[Tuple[str, float]], months: int = 3) -> Optional[float]:
    """最近 months 个月合计 vs 去年同期（%），月度序列 YYYY-MM。"""
    data = dict(series)
    recent = [m for m, _ in list(series)[-months:]]
    if len(recent) < months:
        return None
    before_keys = [f"{int(m[:4]) - 1}-{m[5:7]}" for m in recent]
    if not all(k in data for k in before_keys):
        return None
    return change(sum(data[m] for m in recent), sum(data[k] for k in before_keys))


def seasonality(series: Sequence[Tuple[str, float]]) -> Dict[str, Any]:
    from app.services.selection import sop
    return sop.seasonality([(m[:7], v) for m, v in series])


# ── 结论信号灯 ───────────────────────────────────────────────────────────────

def signal(label: str, value_text: str, tone: str, rule: str) -> Dict[str, str]:
    return {"label": label, "value": value_text, "tone": tone, "rule": rule}


def demand_signal(search_volume: Optional[float]) -> Dict[str, str]:
    rule = "月搜索 ≥3 万 充足、5 千~3 万 中等、<5 千 偏小"
    if search_volume is None:
        return signal("需求", "没取到", "muted", rule)
    tone = "good" if search_volume >= 30000 else "warn" if search_volume >= 5000 else "bad"
    return signal("需求", f"月搜索 {search_volume:,.0f}", tone, rule)


def trend_signal(yoy3: Optional[float]) -> Dict[str, str]:
    """只看近 3 个月同比。不拿数据源的「12 个月复合增长率」兜底：2026-12-03 实测它是最新一个月比
    11 个月前那一个月（单月对单月），yoga mat 年搜索量逐年在涨，它却是 −24.3%。"""
    rule = "近 3 个月搜索量同比 ≥+10% 在长、−10%~+10% 平稳、<−10% 在缩（没有去年同期数据时不判）"
    if yoy3 is None:
        return signal("趋势", "没有去年同期数据", "muted", rule)
    tone = "good" if yoy3 >= 10 else "warn" if yoy3 >= -10 else "bad"
    return signal("趋势", f"近 3 个月同比 {yoy3:+.1f}%", tone, rule)


def competition_signal(top3_share: Optional[float], amazon_share: Optional[float],
                       top3_brand: Optional[float] = None) -> Dict[str, str]:
    rule = "首页 Top3 商品销量占比、亚马逊自营销量占比，任一 ≥50% 判高，≥30% 判中，否则低"
    vals = [v for v in (top3_share, amazon_share) if v is not None]
    if not vals:
        return signal("竞争", "没取到", "muted", rule)
    worst = max(vals)
    tone = "bad" if worst >= 50 else "warn" if worst >= 30 else "good"
    parts = []
    if top3_share is not None:
        parts.append(f"Top3 商品 {top3_share:.0f}%")
    if amazon_share is not None:
        parts.append(f"自营 {amazon_share:.0f}%")
    if top3_brand is not None:
        parts.append(f"Top3 品牌 {top3_brand:.0f}%")
    return signal("竞争", "、".join(parts), tone, rule)


def threshold_signal(avg_reviews: Optional[float], min_top10_reviews: Optional[float]) -> Dict[str, str]:
    rule = "首页平均评论数 <800 门槛低、800~3000 中、≥3000 高"
    if avg_reviews is None:
        return signal("门槛", "没取到", "muted", rule)
    tone = "good" if avg_reviews < 800 else "warn" if avg_reviews < 3000 else "bad"
    extra = f"，前 10 名最少 {min_top10_reviews:,.0f}" if min_top10_reviews is not None else ""
    return signal("门槛", f"首页平均 {avg_reviews:,.0f} 条评论{extra}", tone, rule)


def ad_cost_signal(acos: Optional[float], cpc: Optional[float], avg_price: Optional[float]) -> Dict[str, str]:
    rule = "数据源理论 ACoS（按 CPC、转化率和前三页平均售价算）<25% 便宜、25%~40% 一般、≥40% 贵（没有 ACoS 时看 CPC ÷ 均价：<3% / 3%~6% / ≥6%）"
    if acos is not None:
        tone = "good" if acos < 25 else "warn" if acos < 40 else "bad"
        return signal("广告成本", f"理论 ACoS {acos:.1f}%", tone, rule)
    flow = pct(cpc, avg_price)
    if flow is None:
        return signal("广告成本", "没取到", "muted", rule)
    tone = "good" if flow < 3 else "warn" if flow < 6 else "bad"
    return signal("广告成本", f"CPC ÷ 均价 {flow:.1f}%", tone, rule)


def verdict(signals: Sequence[Dict[str, str]]) -> Dict[str, str]:
    """信号灯 → 结论。规则写在 rule 里，页面上原样展示。"""
    rule = "≥2 个红灯：进入难度高；没有红灯且 ≥3 个绿灯：值得深入；其余：可做，要找切口"
    tones = [s["tone"] for s in signals if s["tone"] != "muted"]
    if len(tones) < 3:
        return {"label": "数据不足", "tone": "muted", "text": "取到的信号不到 3 个，没法下结论", "rule": rule}
    bad, good = tones.count("bad"), tones.count("good")
    if bad >= 2:
        return {"label": "进入难度高", "tone": "bad", "text": f"{bad} 个红灯", "rule": rule}
    if bad == 0 and good >= 3:
        return {"label": "值得深入", "tone": "good", "text": f"{good} 个绿灯、没有红灯", "rule": rule}
    return {"label": "可做，要找切口", "tone": "warn", "text": f"{good} 绿 / {tones.count('warn')} 黄 / {bad} 红", "rule": rule}


# ── 搜索结果 / 商品列表 ──────────────────────────────────────────────────────

def search_rows(data: Any) -> List[Dict[str, Any]]:
    """keyword_search_results（自然位）→ 统一字段。"""
    out = []
    for i, r in enumerate(data or []):
        if not isinstance(r, dict) or not text(r.get("asin")):
            continue
        out.append({"rank": i + 1, "asin": text(r.get("asin")).upper(), "title": text(r.get("title")),
                    "brand": text(r.get("brand")), "seller": text(r.get("seller")),
                    "price": _price(r.get("price")), "units": val(r.get("monthly_sales_volume")),
                    # 字段名叫 in_top100，实测是「占返回的这 20 个商品月销合计」（20 行加起来正好 100%）
                    "share": num(r.get("monthly_sales_volume_share_in_top100")),
                    "rating": val(r.get("rating")), "reviews": val(r.get("rating_count"))})
    return out


def brand_shares(rows: Sequence[Dict[str, Any]], key: str = "brand", top: int = 8) -> List[Dict[str, Any]]:
    """按品牌汇总月销，算各品牌占这批商品销量的比例。"""
    total = sum(r.get("units") or 0 for r in rows)
    agg: Dict[str, float] = {}
    for r in rows:
        name = r.get(key) or "（未知）"
        agg[name] = agg.get(name, 0.0) + (r.get("units") or 0)
    out = [{"name": k, "units": v, "share": pct(v, total)} for k, v in agg.items()]
    out.sort(key=lambda x: x["units"], reverse=True)
    return out[:top]


def review_threshold(rows: Sequence[Dict[str, Any]], top: int = 10, low: float = 300) -> Dict[str, Any]:
    """前 top 名的评论门槛，以及评论 <low 的商品拿走多少销量。"""
    head = [r for r in rows[:top] if r.get("reviews") is not None]
    with_rev = [r for r in rows if r.get("reviews") is not None]
    total = sum(r.get("units") or 0 for r in with_rev)
    low_units = sum(r.get("units") or 0 for r in with_rev if r["reviews"] < low)
    return {
        "min_top": min((r["reviews"] for r in head), default=None),
        "median_top": median(r["reviews"] for r in head),
        "low_count": sum(1 for r in with_rev if r["reviews"] < low),
        "low_share": pct(low_units, total),
        "n": len(with_rev),
    }


def listed_within(online_date: Any, days: int, today: Optional[date] = None) -> bool:
    try:
        d = datetime.strptime(str(online_date)[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    return ((today or date.today()) - d).days <= days


def new_listings(products: Sequence[Dict[str, Any]], days: int = 365, today: Optional[date] = None) -> Dict[str, Any]:
    total = sum(p.get("units") or 0 for p in products)
    fresh = [p for p in products if listed_within(p.get("online_date"), days, today)]
    return {"count": len(fresh), "units": sum(p.get("units") or 0 for p in fresh),
            "share": pct(sum(p.get("units") or 0 for p in fresh), total),
            "median_units": median(p.get("units") for p in fresh)}


# ── 关键词 ───────────────────────────────────────────────────────────────────

def extend_rows(data: Any) -> List[Dict[str, Any]]:
    """keyword_extends → 统一字段。"""
    out = []
    for r in data or []:
        if not isinstance(r, dict) or not text(r.get("keyword")):
            continue
        kw = text(r.get("keyword"))
        out.append({"keyword": kw, "kind": text(r.get("keyword_category")), "words": len(kw.split()),
                    "search_volume": val(r.get("monthly_search_volume")),
                    "bid": val(r.get("recommended_cpc_bid")),
                    "click_conversion": click_conversion(r.get("sales_volume_90d"), r.get("click_90d")),
                    "acos": val(r.get("theoretical_acos_90d")),
                    "growth_12m": val(r.get("search_volume_growth_rate_12m")),
                    "growth_3m": val(r.get("search_volume_growth_rate_3m")),
                    "peak": month_list(r.get("seasonality"))})
    return out


def kind_mix(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按词类型（核心词 / 场景词 / 属性词…）汇总个数和搜索量占比。"""
    total = sum(r.get("search_volume") or 0 for r in rows)
    agg: Dict[str, List[float]] = {}
    for r in rows:
        k = r.get("kind") or "未分类"
        agg.setdefault(k, []).append(r.get("search_volume") or 0)
    out = [{"kind": k, "count": len(v), "volume": sum(v), "share": pct(sum(v), total)} for k, v in agg.items()]
    out.sort(key=lambda x: x["volume"], reverse=True)
    return out


def long_tail_share(rows: Sequence[Dict[str, Any]], min_words: int = 3) -> Optional[float]:
    total = sum(r.get("search_volume") or 0 for r in rows if r.get("search_volume") is not None)
    if not total:
        return None
    return pct(sum(r["search_volume"] for r in rows if r.get("search_volume") is not None and r["words"] >= min_words), total)


def feature_rows(data: Any) -> List[Dict[str, Any]]:
    """similar_product_feature.analysis_results → 特征、商品占比、销量占比、溢价（销量占比 − 商品占比）。"""
    node = data.get("analysis_results") if isinstance(data, dict) else data
    out = []
    for r in node or []:
        if not isinstance(r, dict) or not text(r.get("product_feature")):
            continue
        count, sales = num(r.get("product_count_share")), num(r.get("monthly_sales_share"))
        out.append({"feature": text(r.get("product_feature")), "count_share": count, "sales_share": sales,
                    "premium": round(sales - count, 1) if count is not None and sales is not None else None,
                    "desc": text(r.get("feature_description"))})
    out.sort(key=lambda x: x["sales_share"] or 0, reverse=True)
    return out


# ── 流量词（product_traffic_terms）──────────────────────────────────────────

def traffic_rows(data: Any) -> List[Dict[str, Any]]:
    out = []
    for r in data or []:
        if not isinstance(r, dict) or not text(r.get("keyword")):
            continue
        exp = text(r.get("exposure_position"))
        out.append({"keyword": text(r.get("keyword")), "kind": text(r.get("keyword_category")),
                    "search_volume": val(r.get("monthly_search_volume")), "bid": val(r.get("recommended_bid")),
                    "bid_range": text(r.get("recommended_bid_range")),
                    "organic": position(r.get("latest_organic_position")) if "Organic" in exp else None,
                    "ad": position(r.get("latest_ad_position")) if "Ad" in exp else None,
                    "organic_time": text(r.get("latest_organic_exposure_time")),
                    "ad_time": text(r.get("latest_ad_exposure_time")),
                    "growth_12m": val(r.get("search_volume_growth_rate_12m")),
                    "growth_3m": val(r.get("search_volume_growth_rate_3m")),
                    "click_conversion": click_conversion(r.get("sales_volume_of_90d"), r.get("click_of_90d")),
                    "acos": val(r.get("theoretical_acos_90d"))})
    return out


def traffic_summary(rows: Sequence[Dict[str, Any]], big: float = 10000) -> Dict[str, Any]:
    """流量词的结构：自然位在首页的、只有广告的、大词自然位不在首页（机会 / 短板）。"""
    organic_p1 = [r for r in rows if r["organic"] and r["organic"]["page"] == 1]
    ad_only = [r for r in rows if r["ad"] and not r["organic"]]
    gaps = [r for r in rows if (r.get("search_volume") or 0) >= big and not (r["organic"] and r["organic"]["page"] == 1)]
    gaps.sort(key=lambda r: r.get("search_volume") or 0, reverse=True)
    total = sum(r.get("search_volume") or 0 for r in rows)
    # 计数用全量，列表才截前 10（之前把截断后的长度当成个数显示，20 个只报 10 个）
    return {"n": len(rows), "organic_p1": len(organic_p1), "ad_only": len(ad_only), "gap_count": len(gaps),
            "organic_p1_volume_share": pct(sum(r.get("search_volume") or 0 for r in organic_p1), total),
            "gaps": gaps[:10], "ad_only_rows": ad_only[:10]}


# ── 评论 ─────────────────────────────────────────────────────────────────────

def ymd(raw: Any) -> str:
    """评论日期 20260424 / "2026-04-24" → "2026-04-24"；认不出返回空串。"""
    s = re.sub(r"\D", "", str(raw or ""))
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 else ""


def review_span(reviews: Sequence[Dict[str, Any]], today: Optional[date] = None, stale_after: int = 90) -> Dict[str, Any]:
    """评论的日期范围。数据源的评论可能很旧（2026-12-02 实测 B07H9PZGSP 第 1 页最晚 2025-10-11），
    报告必须写明范围，超过 stale_after 天就提示「近期口碑不在其中」。"""
    days = sorted(r["date"] for r in reviews if r.get("date"))
    if not days:
        return {"first": "", "last": "", "age_days": None, "stale": False}
    last = datetime.strptime(days[-1], "%Y-%m-%d").date()
    age = ((today or beijing_today()) - last).days
    return {"first": days[0], "last": days[-1], "age_days": age, "stale": age > stale_after}


def review_rows(data: Any) -> List[Dict[str, Any]]:
    out = []
    for r in data or []:
        if not isinstance(r, dict):
            continue
        out.append({"date": ymd(r.get("review_date")), "star": num(r.get("star_rating")),
                    "title": text(r.get("title")), "content": text(r.get("content")),
                    "variant": text(r.get("variant_attribute")), "vp": bool(r.get("IsVP")),
                    "helpful": num(r.get("Helpful")) or 0})
    return out


def star_mix(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    c = Counter(int(r["star"]) for r in rows if r.get("star") is not None)
    total = sum(c.values())
    return [{"star": s, "count": c.get(s, 0), "share": pct(c.get(s, 0), total)} for s in (5, 4, 3, 2, 1)]


def by_month(rows: Sequence[Dict[str, Any]]) -> List[Tuple[str, int]]:
    c = Counter(r["date"][:7] for r in rows if re.fullmatch(r"\d{4}-\d{2}", (r.get("date") or "")[:7]))
    return sorted(c.items())


# ── 流量异动（按天序列）────────────────────────────────────────────────────

def window_mean(series: Sequence[Tuple[str, float]], start: int, end: int) -> Optional[float]:
    """series 末尾往前数的区间 [start, end)（0 = 最后一天）的均值。"""
    vals = [v for _, v in list(series)[::-1][start:end]]
    return round(sum(vals) / len(vals), 2) if vals else None


def windows(series: Sequence[Tuple[str, float]]) -> Dict[str, Optional[float]]:
    """近 7 天 vs 前 7 天、近 30 天 vs 前 30 天。"""
    r7, p7 = window_mean(series, 0, 7), window_mean(series, 7, 14)
    r30, p30 = window_mean(series, 0, 30), window_mean(series, 30, 60)
    return {"recent7": r7, "prev7": p7, "chg7": change(r7, p7),
            "recent30": r30, "prev30": p30, "chg30": change(r30, p30)}


def biggest_drop(series: Sequence[Tuple[str, float]], span: int = 7) -> Optional[Dict[str, Any]]:
    """滑动 span 天均值，找跌得最多的那一段（起点 → 终点），给出起始日期。"""
    pts = list(series)
    if len(pts) < span * 2 + 1:
        return None
    means = []
    for i in range(span, len(pts) + 1):
        means.append((pts[i - 1][0], sum(v for _, v in pts[i - span:i]) / span))
    best = None
    for i in range(span, len(means)):
        before, after = means[i - span][1], means[i][1]
        if before > 0:
            c = (after - before) / before * 100.0
            if best is None or c < best["change"]:
                best = {"from": means[i - span][0], "to": means[i][0], "before": round(before, 1),
                        "after": round(after, 1), "change": round(c, 1)}
    return best


def value_on(series: Sequence[Tuple[str, float]], day: str) -> Optional[float]:
    """某天（或之前最近一天）的值。"""
    best = None
    for d, v in series:
        if d <= day:
            best = v
    return best


# ── 时间线 ───────────────────────────────────────────────────────────────────

def season_starts(peaks: Sequence[int]) -> List[int]:
    """旺季窗口的起始月：1~4 月连着是一个窗口，只算 1 月；跨年的（11、12、1 月）从 11 月算。"""
    ps = set(peaks)
    if len(ps) == 12:
        return []
    return sorted(m for m in ps if (12 if m == 1 else m - 1) not in ps)


#: 从下单到旺季开始要提前多少天：生产 30 + 海运 45 + 入仓 14 + 旺季前开卖 45
LEAD_DAYS = 30 + 45 + 14 + 45


def catchable_peak(peaks: Sequence[int], today: Optional[date] = None,
                   lead_days: int = LEAD_DAYS) -> Tuple[Optional[date], Optional[date]]:
    """(赶得上的最近一个旺季开始日, 赶不上而跳过的那个)。

    按窗口起始月算；最近的窗口如果今天下单已经来不及（开始日 − lead_days < 今天），往后找下一个。"""
    t = today or beijing_today()
    starts = season_starts(peaks)
    if not starts:
        return None, None
    cands = sorted(date(y, m, 1) for m in starts for y in (t.year, t.year + 1, t.year + 2) if date(y, m, 1) > t)
    missed = None
    for c in cands:
        if c - timedelta(days=lead_days) >= t:
            return c, missed
        missed = missed or c
    return None, missed


def launch_timeline(peak: Optional[date], today: Optional[date] = None, *, production_days: int = 30,
                    shipping_days: int = 45, inbound_days: int = 14, ramp_days: int = 45,
                    from_today: bool = False) -> List[Dict[str, Any]]:
    """倒推：旺季前 ramp_days 天要已经在卖、开广告；再往前是入仓、海运、生产。
    没有旺季、或 from_today（最近的旺季已经赶不上）就从今天往后排，旺季（有的话）放在最后作参照。
    返回每个节点的日期和说明；已经过了的节点标 late。"""
    t = today or beijing_today()
    if peak and not from_today:
        sell = peak - timedelta(days=ramp_days)
        arrive = sell
        ship = arrive - timedelta(days=shipping_days + inbound_days)
        order = ship - timedelta(days=production_days)
    else:
        order = t
        ship = order + timedelta(days=production_days)
        arrive = ship + timedelta(days=shipping_days + inbound_days)
        sell = arrive
    nodes = [
        ("order", "下单生产", order, f"生产按 {production_days} 天"),
        ("ship", "发货（海运）", ship, f"海运 {shipping_days} 天 + 入仓 {inbound_days} 天"),
        ("live", "到仓、上架、开广告", sell, "先开自动 + 精准长尾，攒评论和转化"
         + (f"，比旺季早 {(peak - sell).days} 天" if peak and peak > sell else "")),
    ]
    if peak:
        nodes.append(("peak", "旺季开始", peak, "此前把主力词推到首页，旺季前 2 周加预算"))
    out = []
    for key, label, d, why in nodes:
        out.append({"key": key, "label": label, "date": d.isoformat(), "note": why, "late": d < t})
    return out


# ── Listing 校验 ─────────────────────────────────────────────────────────────

# 标题上限 TITLE_MAX 跟 Listing 生成用同一个数（亚马逊 2026-07-27 新规：所有品类 75 字符含空格），
# 从 listing.copy_rules 导入，见文件头
BULLET_MAX = 500
DESCRIPTION_MAX = 2000

_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def new_numbers(rewrite: str, source: str) -> List[str]:
    """改写里出现、原始资料（标题 / 五点 / 描述 / 规格属性 / 详情）里没有的数字。

    AI 被要求不编参数，但做不到百分之百；尺寸、重量、认证编号写错是上架合规问题。
    换算出来的数（2/5 英寸 → 0.4 英寸）也会被列出来 —— 这是「待人工核对」，不算不通过。"""
    norm = lambda x: x.replace(",", "")                                     # noqa: E731
    have = {norm(n) for n in _NUM.findall(source or "")}
    have |= {n.rstrip("0").rstrip(".") for n in have if "." in n}
    out: List[str] = []
    for n in _NUM.findall(rewrite or ""):
        k = norm(n)
        if k not in have and k.rstrip("0").rstrip(".") not in have and k not in out:
            out.append(k)
    return out


def keyword_coverage(text_block: str, keywords: Sequence[str]) -> Dict[str, Any]:
    """关键词覆盖：每个词的所有单词都出现在文本里（不要求连续、不分大小写）算覆盖。"""
    low = re.sub(r"[^a-z0-9 ]", " ", (text_block or "").lower())
    words = set(low.split())
    hit, miss = [], []
    for kw in keywords:
        toks = [w for w in re.sub(r"[^a-z0-9 ]", " ", kw.lower()).split() if w]
        (hit if toks and all(w in words or w.rstrip("s") in words or w + "s" in words for w in toks) else miss).append(kw)
    return {"hit": hit, "miss": miss, "rate": pct(len(hit), len(hit) + len(miss))}


def listing_check(title: str, bullets: Sequence[str], keywords: Sequence[str],
                  description: Optional[str] = None) -> Dict[str, Any]:
    t_len = len(title or "")
    lens = [len(b or "") for b in bullets]
    cov = keyword_coverage(" ".join([title or ""] + list(bullets)), keywords)
    problems = []
    if t_len > TITLE_MAX:
        problems.append(f"标题 {t_len} 字符，超过 {TITLE_MAX}")
    over = [i + 1 for i, n in enumerate(lens) if n > BULLET_MAX]
    if over:
        problems.append("第 " + "、".join(map(str, over)) + f" 条五点超过 {BULLET_MAX} 字符")
    if len(bullets) < 5:
        problems.append(f"五点只有 {len(bullets)} 条")
    if description is not None and len(description) > DESCRIPTION_MAX:
        problems.append(f"描述 {len(description)} 字符，超过 {DESCRIPTION_MAX}")
    return {"title_len": t_len, "bullet_lens": lens, "coverage": cov, "problems": problems}


# ── 深度工具用 ───────────────────────────────────────────────────────────────

def bsr_daily(data: Any) -> List[Dict[str, Any]]:
    """product_trend type=BsrRank period=Daily：按类目分组 [{node_id, name, rank:[{date, value}]}]（和别的趋势
    的平铺数组不一样，2026-12-02 实测）。-1 = 那天没排名，丢掉。返回 [{node, name, series:[(日期, 排名)]}]。"""
    out = []
    for g in data or []:
        if not isinstance(g, dict):
            continue
        pts = []
        for p in g.get("rank") or []:
            if isinstance(p, dict):
                v = val(p.get("value"))
                d = text(p.get("date"))[:10]
                if v is not None and v > 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    pts.append((d, v))
        if pts:
            out.append({"node": text(g.get("node_id")), "name": text(g.get("name")), "series": sorted(pts)})
    return out


def clip_to(series: Sequence[Tuple[str, float]], end: Optional[str]) -> List[Tuple[str, float]]:
    """只留 end（含）之前的点。

    Sorftime 按天的趋势都多给一个「明天」（2026-12-02 实测：北京时间 12-02 取数，三条序列都到 12-03）：
    销量那天是 -1（已丢掉），价格和子类排名却把当天的值顺延过去。不对齐的话「近 7 天」的价格 / 排名
    窗口比销量晚一天，比的不是同一段日子。以销量最后一个有效日为准截齐。"""
    if not end:
        return list(series)
    return [(d, v) for d, v in series if d <= end]


def bullets_of(raw: Any) -> List[str]:
    """product_content.description：五点原文，<br> 分隔，可能带别的 HTML 标签。"""
    s = str(raw or "")
    parts = re.split(r"<br\s*/?>|\n", s, flags=re.I)
    out = []
    for p in parts:
        p = re.sub(r"<[^>]+>", "", p).strip()
        if p:
            out.append(p)
    return out


def zero_days(series: Sequence[Tuple[str, float]], recent: int = 30) -> int:
    """最近 recent 天里日销量为 0 的天数（连续 0 往往是断货；-1 已经在取数时丢掉，不算 0）。"""
    return sum(1 for _, v in list(series)[-recent:] if v == 0)


def weighted_growth(rows: Sequence[Dict[str, Any]], key: str = "growth_3m", top: int = 10) -> Optional[float]:
    """搜索量最大的 top 个词的增长率，按搜索量加权：判断大盘是不是在缩。"""
    pool = sorted((r for r in rows if r.get(key) is not None and r.get("search_volume")),
                  key=lambda r: r["search_volume"], reverse=True)[:top]
    total = sum(r["search_volume"] for r in pool)
    if not total:
        return None
    return round(sum(r[key] * r["search_volume"] for r in pool) / total, 1)


# ── 非 Sorftime 数据源的序列 / 首页统计（深度分析换数据源用，2026-12-15）─────────────

def monthly_mean(points: Iterable[Tuple[str, Optional[float]]], scale: float = 1.0) -> List[Tuple[str, float]]:
    """按天 / 按周的点 → 按月：同一个月的点取平均再乘 scale（周搜索量 × 52/12 = 月搜索量；
    「截至这天的近 30 天搜索量」scale 1）。缺值不算进平均；一个点都没有的月份不出现（不当 0 画）。"""
    agg: Dict[str, List[float]] = {}
    for day, v in points:
        d = str(day or "")[:7]
        if v is None or not re.fullmatch(r"\d{4}-\d{2}", d):
            continue
        agg.setdefault(d, []).append(float(v))
    return [(m, round(sum(vs) / len(vs) * scale)) for m, vs in sorted(agg.items())]


def serp_stats(rows: Sequence[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """首页前 N 个自然位商品（search_rows 那套字段）→ 关键词报告「首页统计」里能从商品本身算出来的几项。
    数据源自己没给整页统计（Helium 10 / 西柚）时用；只算得出这些，其余（亚马逊自营、FBM、新品占比）留空。"""
    if not rows:
        return {}
    units = [r.get("units") or 0 for r in rows]
    total = sum(units)
    top3 = sum(sorted(units, reverse=True)[:3])
    brands = [r for r in rows if r.get("brand")]
    out: Dict[str, Optional[float]] = {
        "sales_volume_of_month": total or None,
        "avg_price": round(statistics.mean(p), 2) if (p := [r["price"] for r in rows if r.get("price")]) else None,
        "avg_rating": round(statistics.mean(s), 2) if (s := [r["rating"] for r in rows if r.get("rating")]) else None,
        "avg_ratings": round(statistics.mean(c)) if (c := [r["reviews"] for r in rows if r.get("reviews") is not None]) else None,
        "top3_listing_sales_volume_share": pct(top3, total) if total else None,
    }
    if len(brands) == len(rows):           # 品牌全有才算品牌集中度（缺一半的话算出来的比例没意义）
        shares = brand_shares(rows, top=3)
        out["top3_brand_sales_volume_share"] = round(sum(b["share"] or 0 for b in shares), 1)
        out["brand_count"] = len({r["brand"] for r in rows})
    return out
