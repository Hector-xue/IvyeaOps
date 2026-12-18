"""产品定义书：模型只依据程序算好的事实包写建议，程序逐项校验，单件利润由程序算。

模型回 JSON（DEF_HINT），程序过 ``clean_definition``：
- 规格建议的参数必须是口径里有的；类别型的建议值必须是选项之一，数值型必须是数；
- 每条建议必须带依据（引用的是事实包里的段名 / 数字，不许空着）；
- 目标售价必须是正数，否则用主流价格带中位价并注明；
- 功能分「必备 / 差异化 / 不做」，功能名必须来自口径里的功能清单或差评主题。

利润（``unit_economics``）：售价 − 佣金 − FBA 配送费 − 采购 − 头程 − 广告分摊。采购价没填就不算利润，照实说缺什么，
不拿 1688 猜一个（规格级选品的规格是新定义的，没有现成同款）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app.services.insight import ai

DEF_HINT = (
    '{"positioning": "一句话定位：给谁、解决什么、和头部比赢在哪",'
    ' "specs": [{"param": "参数 key", "value": "建议值（数值型写数字，类别型写选项原文）", "why": "理由", "evidence": ["引用事实包里的段名和数字"]}],'
    ' "features": {"must": ["功能点"], "differentiate": ["功能点"], "skip": ["功能点"]},'
    ' "looks": {"direction": "外观方向（颜色 / 风格 / 形态）", "why": "理由"},'
    ' "price": {"target": 目标售价数字, "why": "理由"},'
    ' "selling_points": ["卖点，英文短语，可直接放进 Listing，3~5 条"],'
    ' "risks": ["风险：认证、专利、退货、竞争"],'
    ' "inferences": ["哪些判断是推断（比如改了某参数会减少某类差评），明说"]}'
)

TASK = ("你是亚马逊产品经理。下面是程序从一个类目头部商品里算出的事实：参数分段的供给和销量、空白段、价格带交叉、"
        "新老品对比、功能覆盖率、差评按参数归因、外观聚类。据此写一份产品定义书：做什么规格、什么功能、什么外观、卖多少钱。"
        "每条建议都要引用事实里的数字作为依据；事实里没有的不要编；推断要放进 inferences 明说。"
        "标了「覆盖不足」的参数不要给规格建议；差评归因标了「单个商品」的不能当参数规律用；"
        "参数分段里「不算机会指数」的段只有一两个商品，是个别商品的成绩，不能当机会或主要理由。"
        "features 里只写功能名（理由写进 positioning 或 risks）。")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _strs(v: Any, n: int, chars: int = 120) -> List[str]:
    out: List[str] = []
    for x in v if isinstance(v, list) else []:
        s = str(x).strip()[:chars]
        if s and s not in out:
            out.append(s)
    return out[:n]


def clean_definition(data: Any, schema: Dict[str, Any], known_features: Sequence[str],
                     fallback_price: Optional[float], weak: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """校验模型写的定义书。返回 {…清洗后的字段…, "dropped": [被丢掉的项和原因]}。

    weak：{参数 key: 覆盖说明}，读得到的商品太少的参数，不许拿来定规格。"""
    weak = weak or {}
    d = data if isinstance(data, dict) else {}
    params = {p["key"]: p for p in schema["params"]}
    dropped: List[str] = []
    specs = []
    for s in d.get("specs") or []:
        if not isinstance(s, dict):
            continue
        p = params.get(str(s.get("param") or ""))
        if not p:
            dropped.append(f"规格「{s.get('param')}」不是这次定的参数")
            continue
        if p["key"] in weak:
            dropped.append(f"「{p['name']}」只有 {weak[p['key']]} 个商品读得到，不足以定规格")
            continue
        ev = _strs(s.get("evidence"), 4, 160)
        if not ev:
            dropped.append(f"「{p['name']}」的建议没给依据")
            continue
        if p["type"] == "number":
            v = _num(s.get("value"))
            if v is None or v <= 0:
                dropped.append(f"「{p['name']}」的建议值不是数")
                continue
            value: Any = v
        else:
            value = str(s.get("value") or "").strip()
            if value not in p.get("options", []):
                dropped.append(f"「{p['name']}」的建议值「{value}」不在选项里")
                continue
        specs.append({"param": p["key"], "name": p["name"], "unit": p.get("unit") or "", "value": value,
                      "why": str(s.get("why") or "").strip()[:300], "evidence": ev})
    feats = d.get("features") if isinstance(d.get("features"), dict) else {}
    known = set(known_features)
    clean_feats: Dict[str, List[str]] = {}
    for tier in ("must", "differentiate", "skip"):
        vals = _strs(feats.get(tier), 10, 24 if tier != "differentiate" else 80)
        clean_feats[tier] = [f for f in vals if f in known or tier == "differentiate"]
    price = d.get("price") if isinstance(d.get("price"), dict) else {}
    target = _num(price.get("target"))
    price_why = str(price.get("why") or "").strip()[:300]
    if target is None or target <= 0:
        target, price_why = fallback_price, "模型没给出可用的目标价，用主流价格带中位价"
    looks = d.get("looks") if isinstance(d.get("looks"), dict) else {}
    return {
        "positioning": str(d.get("positioning") or "").strip()[:300],
        "specs": specs, "features": clean_feats,
        "looks": {"direction": str(looks.get("direction") or "").strip()[:200], "why": str(looks.get("why") or "").strip()[:300]},
        "price": {"target": target, "why": price_why},
        "selling_points": _strs(d.get("selling_points"), 5, 160),
        "risks": _strs(d.get("risks"), 6, 200),
        "inferences": _strs(d.get("inferences"), 6, 200),
        "dropped": dropped,
    }


def unit_economics(*, price: Optional[float], fba: Optional[float], referral_rate: float = 15.0,
                   purchase: Optional[float] = None, freight: Optional[float] = None, ad_share: float = 15.0) -> Dict[str, Any]:
    """单件利润（站点本币）。purchase / freight 没给就不算净利，返回 missing 说清缺什么。

    ad_share：广告费占售价的百分比（稳定期的经验值，用户可改）。"""
    lines: List[Dict[str, Any]] = []
    missing: List[str] = []
    if price is None:
        return {"ok": False, "lines": [], "missing": ["售价"], "profit": None, "margin": None}
    referral = round(price * referral_rate / 100, 2)
    ad = round(price * ad_share / 100, 2)
    lines += [{"label": "售价", "value": price}, {"label": f"佣金（{referral_rate:g}%）", "value": -referral},
              {"label": "FBA 配送费（同价位竞品中位数）", "value": -fba if fba is not None else None},
              {"label": f"广告分摊（售价 {ad_share:g}%）", "value": -ad},
              {"label": "采购", "value": -purchase if purchase is not None else None},
              {"label": "头程", "value": -freight if freight is not None else None}]
    if fba is None:
        missing.append("FBA 配送费（同价位竞品没有数据）")
    if purchase is None:
        missing.append("采购价（在高级里填，按定义的规格去询价）")
    if freight is None:
        missing.append("头程（在高级里填）")
    if missing:
        return {"ok": False, "lines": lines, "missing": missing, "profit": None, "margin": None}
    profit = round(price - referral - fba - ad - purchase - freight, 2)  # type: ignore[operator]
    return {"ok": True, "lines": lines, "missing": [], "profit": profit, "margin": round(profit / price * 100, 1)}


async def write(facts: Dict[str, Any], schema: Dict[str, Any], known_features: Sequence[str],
                fallback_price: Optional[float], weak: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """返回 {definition, provider, error}。"""
    res = await ai.structured(TASK, DEF_HINT, facts)
    if res.get("data") is None:
        return {"definition": None, "provider": res.get("provider"), "error": res.get("error") or "模型没写出定义书"}
    return {"definition": clean_definition(res["data"], schema, known_features, fallback_price, weak),
            "provider": res.get("provider"), "error": None}
