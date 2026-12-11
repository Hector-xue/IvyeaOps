"""整个类目的洞察：中立形状 → 报告里的一张表 + 给 AI 的事实（纯函数，不认识任何一家数据源）。

适配器的 ``category_insight(node, site)`` 返回下面这个形状（拿不到的项给 None / 空，不补 0）::

    {
      "month": "2026-11",                       # 概况是哪个月的
      "brand":   {"count", "count_yoy", "cr5", "cr5_yoy_pp", "k80"},
      "product": {"count", "count_yoy", "cr10", "cr10_yoy_pp", "k80", "k80_share"},
      "new_release": {"count", "count_share", "sales_share", "sales_share_mom_pp", "basis"},
      "ratings": [{"lo", "hi", "count_share", "sales_share"}, ...],   # 评分数分档，hi=None 表示以上
      "stars":   {"ge45_sales_share", "lt40_sales_share"},
      "season":  {"seasonal", "peak_months", "off_months", "peak_off_ratio"},
    }

百分比一律是 0~100 的数；``*_pp`` 是百分点变化；``count_yoy`` 是百分比变化。

**为什么不进打分**：打分用的是 Top100 口径（头部 3 品、评论 ≤300 的销量占比、近 6 个月新品），三家数据源
都能算、分数才可比。这里是整个类目、口径不同（CR5 / CR10、评分数分档没有 300 这条线、新品按对方定义），
硬换进去分数就不可比了 —— 所以单独成一节、照实标口径，AI 解读时一并参考。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.selection.sop import fmt_num, fmt_pct


def _pp(v: Optional[float]) -> str:
    if v is None:
        return ""
    return f"{'+' if v >= 0 else ''}{v:.1f} 个百分点"


def _chg(v: Optional[float]) -> str:
    if v is None:
        return ""
    return f"{'+' if v >= 0 else ''}{v:.1f}%"


def _months(ms: Any) -> str:
    return "、".join(f"{int(m)} 月" for m in ms or [] if isinstance(m, (int, float))) or "—"


def low_rating_sales_share(ratings: List[Dict[str, Any]], limit: float = 100) -> Optional[float]:
    """评分数不到 ``limit`` 的商品拿走了多少销量（分档上沿 ≤ limit 的加总）。分档里没有这条线就返回 None。"""
    rows = [r for r in ratings or [] if isinstance(r, dict) and r.get("sales_share") is not None]
    if not rows or not any(r.get("hi") == limit for r in rows):
        return None
    return round(sum(r["sales_share"] for r in rows if r.get("hi") is not None and r["hi"] <= limit), 1)


def _row(group: str, label: str, value: str, note: str = "") -> Dict[str, str]:
    return {"group": group, "label": label, "value": value, "note": note}


def view(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """报告里那一节：按「品牌 / 商品 / 新品 / 评分门槛 / 季节」分组的行 + 评分数分档（画条用）。"""
    d = data or {}
    b, p, n = d.get("brand") or {}, d.get("product") or {}, d.get("new_release") or {}
    s, st = d.get("season") or {}, d.get("stars") or {}
    ratings = [r for r in d.get("ratings") or [] if isinstance(r, dict)]
    rows: List[Dict[str, str]] = []
    if b:
        rows += [
            _row("品牌", "活跃品牌数", fmt_num(b.get("count")), f"同比 {_chg(b.get('count_yoy'))}" if b.get("count_yoy") is not None else ""),
            _row("品牌", "前 5 品牌销量占比（CR5）", fmt_pct(b.get("cr5")),
                 f"同比 {_pp(b.get('cr5_yoy_pp'))}；越高越被少数品牌占住" if b.get("cr5_yoy_pp") is not None else "越高越被少数品牌占住"),
            _row("品牌", "占满 80% 销量要几个品牌（K80）", fmt_num(b.get("k80")), "数字越小，头部越集中"),
        ]
    if p:
        rows += [
            _row("商品", "活跃商品数（父体）", fmt_num(p.get("count")), f"同比 {_chg(p.get('count_yoy'))}" if p.get("count_yoy") is not None else ""),
            _row("商品", "前 10 商品销量占比（CR10）", fmt_pct(p.get("cr10")),
                 f"同比 {_pp(p.get('cr10_yoy_pp'))}" if p.get("cr10_yoy_pp") is not None else ""),
            _row("商品", "占满 80% 销量要几个商品（K80）", fmt_num(p.get("k80")),
                 f"占活跃商品的 {fmt_pct(p.get('k80_share'))}" if p.get("k80_share") is not None else ""),
        ]
    if n:
        basis = n.get("basis") or ""
        rows += [
            _row("新品", "新品销量占比", fmt_pct(n.get("sales_share")),
                 "；".join(x for x in (f"环比 {_pp(n.get('sales_share_mom_pp'))}" if n.get("sales_share_mom_pp") is not None else "",
                                       basis) if x)),
            _row("新品", "新品数量占比", fmt_pct(n.get("count_share")),
                 f"{fmt_num(n.get('count'))} 个" if n.get("count") is not None else ""),
        ]
    low = low_rating_sales_share(ratings)
    if low is not None:
        rows.append(_row("评分门槛", "评分数不到 100 的商品销量占比", fmt_pct(low), "越高说明评论少的新链接也卖得动"))
    if st:
        rows += [_row("评分门槛", "星级 ≥4.5 的商品销量占比", fmt_pct(st.get("ge45_sales_share"))),
                 _row("评分门槛", "星级 <4.0 的商品销量占比", fmt_pct(st.get("lt40_sales_share")),
                      "低分商品也有销量 = 买家对体验容忍度高，或者有改进空间")]
    if s:
        if s.get("seasonal"):
            rows += [_row("季节", "旺季", _months(s.get("peak_months"))),
                     _row("季节", "淡季", _months(s.get("off_months"))),
                     _row("季节", "旺季 / 淡季月均销量", "—" if s.get("peak_off_ratio") is None else f"{s['peak_off_ratio']:.1f} 倍")]
        elif s.get("seasonal") is False:
            rows.append(_row("季节", "季节性", "没判出明显季节性", "也可能是历史不够长、判断不了，不等于全年需求平稳"))
    return {"month": d.get("month") or "", "rows": rows,
            "ratings": [{"lo": r.get("lo"), "hi": r.get("hi"), "count_share": r.get("count_share"),
                         "sales_share": r.get("sales_share")} for r in ratings]}


def facts(shown: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """给 AI 的事实包：拿 :func:`view` 的结果（报告里存的就是它），一行一个 ``标签: 值（备注）``，和那张表同一份。"""
    out: Dict[str, str] = {}
    if shown and shown.get("month"):
        out["统计月份"] = shown["month"]
    for r in (shown or {}).get("rows") or []:
        out[f"{r['group']}·{r['label']}"] = r["value"] + (f"（{r['note']}）" if r["note"] else "")
    return out
