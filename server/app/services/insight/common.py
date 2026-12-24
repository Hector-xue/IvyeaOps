"""报告共用的小件：站点、币种、数字格式、参数清洗。"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.services.insight import doc as D

SITES = ["US", "UK", "DE", "FR", "IT", "ES", "CA", "JP", "MX", "AU", "AE", "BR", "SA", "IN"]
_ASIN = re.compile(r"^[A-Z0-9]{10}$")
MONTH = {m: f"{m} 月" for m in range(1, 13)}


def site(value: Any) -> str:
    s = str(value or "US").strip().upper()
    if s == "GB":
        s = "UK"
    if s not in SITES:
        raise ValueError(f"不支持的站点：{s}")
    return s


def currency(s: str) -> str:
    from app.services.selection import fx
    return fx.currency_of(s)


def asin(value: Any) -> str:
    a = str(value or "").strip().upper()
    if not _ASIN.match(a):
        raise ValueError(f"ASIN 格式不对：{value!r}（应为 10 位字母数字）")
    return a


def keyword(value: Any) -> str:
    k = re.sub(r"\s+", " ", str(value or "")).strip()
    if not k:
        raise ValueError("关键词不能为空")
    if len(k) > 120:
        raise ValueError("关键词太长（最多 120 个字符）")
    return k


def opt_number(value: Any, name: str, lo: float = 0, hi: float = 1e7) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 不是数字：{value!r}") from None
    if not (lo <= x <= hi) or x != x:
        raise ValueError(f"{name} 超出范围 {lo:g}~{hi:g}")
    return x


# ── 数字格式（None 一律显示 —）──────────────────────────────────────────────

def n0(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:,.0f}"


def n1(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:,.1f}"


def n2(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:,.2f}"


def p1(v: Optional[float], signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


#: 没有辅币的币种：金额不带小数（日元 2,980 而不是 2,980.00）。亚马逊各站点里只有日元。
ZERO_DECIMAL = {"JPY"}


def dp(cur: str) -> int:
    """这个币种的金额显示几位小数。"""
    return 0 if (cur or "").upper() in ZERO_DECIMAL else 2


def amt(v: Optional[float], cur: str) -> str:
    """金额，不带币种后缀（表格里、括号里用）。"""
    return "—" if v is None else f"{v:,.{dp(cur)}f}"


def money(v: Optional[float], cur: str, digits: Optional[int] = None) -> str:
    """金额带币种。digits 不给就按币种（日元 0 位，其余 2 位）。"""
    return "—" if v is None else f"{v:,.{dp(cur) if digits is None else digits}f} {cur}"


def short(v: Optional[float]) -> str:
    if v is None:
        return "—"
    a = abs(v)
    if a >= 1e6:
        return f"{v / 1e6:.1f}M"
    if a >= 1e4:
        return f"{v / 1e3:.1f}k"
    return f"{v:,.0f}"


def tone_signed(v: Optional[float], good_when_up: bool = True) -> Optional[str]:
    if v is None or v == 0:
        return None
    return ("good" if v > 0 else "bad") if good_when_up else ("bad" if v > 0 else "good")


# ── 常用格子 ─────────────────────────────────────────────────────────────────

def c_num(v: Optional[float], digits: int = 0, tone: Optional[str] = None) -> Dict[str, Any]:
    text = "—" if v is None else f"{v:,.{digits}f}"
    return D.cell(text, v, tone=tone)


def c_amt(v: Optional[float], cur: str, tone: Optional[str] = None) -> Dict[str, Any]:
    """金额格子：小数位按币种。"""
    return c_num(v, dp(cur), tone)


def c_pct(v: Optional[float], signed: bool = False, tone: Optional[str] = None) -> Dict[str, Any]:
    return D.cell(p1(v, signed), v, tone=tone if tone is not None else (tone_signed(v) if signed else None))


DOMAIN = {
    "US": "amazon.com", "UK": "amazon.co.uk", "DE": "amazon.de", "FR": "amazon.fr", "IT": "amazon.it",
    "ES": "amazon.es", "CA": "amazon.ca", "JP": "amazon.co.jp", "MX": "amazon.com.mx", "AU": "amazon.com.au",
    "AE": "amazon.ae", "BR": "amazon.com.br", "SA": "amazon.sa", "IN": "amazon.in",
}


def c_product(title: str, asin_: str, site_: str) -> Dict[str, Any]:
    dom = DOMAIN.get(site_)
    return D.cell((title or asin_)[:90], href=f"https://www.{dom}/dp/{asin_}" if dom else None, sub=asin_)


def declaration(source: str, spent: int, calls: List[Dict[str, Any]], extra: Optional[List[str]] = None,
                *, unit: str = "点") -> Dict[str, Any]:
    from app.services import warehouse
    fails = [f"{c['tool']} 没取到：{c['error']}" for c in calls if not c.get("ok")]
    reuse = warehouse.summary(calls)
    lines = [f"数据来自 {source}，本次调用 {len(calls)} 次、约扣 {spent} {unit}（按实测单价计）。" + reuse,
             "表格和指标全部由程序从数据源原值计算；AI 解读只引用这些数，不改判。",
             "「—」表示数据源没给（「没数据」的占位值如 -1 一律按没数据处理，不当 0 算）。"]
    if source=="本机数据仓 · 卖家精灵":
        lines[0]=f"卖家精灵网页读取 {spent} 次，复用本机记录 {sum(bool(c.get('cached')) for c in calls)} 次，未调用 MCP。"
        lines.extend(f"{c['tool']}读取 {c['rows']} 行，页面总数 {c.get('total') or '未显示'}" for c in calls if "rows" in c)
    return D.section("数据声明", [D.items(lines + (extra or []) + fails)], key="decl")
