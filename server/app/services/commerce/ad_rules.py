"""广告档位、复盘和金额的纯计算。规则详见 docs/AD-RULES.md。"""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_DOWN

RULES = {
    "keyword_down": ("关键词降价", "keyword_bid", "bid", False),
    "keyword_up": ("关键词提价", "keyword_bid", "bid", True),
    "budget_down": ("活动降预算", "campaign_budget", "daily_budget", False),
    "budget_up": ("活动提预算", "campaign_budget", "daily_budget", True),
}
MIN_DAYS = 14


def rule_of(intent):
    change, before = intent.get("change") or {}, intent.get("before") or {}
    for key, (_, kind, field, scaling) in RULES.items():
        if kind != intent.get("op_type") or set(change) != {field}:
            continue
        try:
            old, new = Decimal(str(before[field])), Decimal(str(change[field]))
        except (KeyError, ArithmeticError, ValueError):
            return ""
        if not old.is_finite() or not new.is_finite() or min(old, new) <= 0 or old == new:
            return ""
        if (new > old) == scaling:
            return key
    return ""


def evaluate(key, before, after, *, min_clicks=15, min_orders=3, target=0):
    """只用可比的两个完整七天窗口。在没有销售额时不把 ACOS 算作 0。"""
    if not before or not after or min(before["clicks"], after["clicks"]) < max(15, min_clicks):
        return None
    spend = Decimal(str(after["cost"])) - Decimal(str(before["cost"]))
    orders = after["orders"] - before["orders"]
    if RULES[key][3]:
        if before["orders"] < max(3, min_orders) or not target:
            return None
        won = orders > 0 and after["sales"] > 0 and after["cost"] / after["sales"] <= target
    else:
        improved = (after["sales"] > 0 and (not before["sales"] or
                    after["cost"] * before["sales"] < before["cost"] * after["sales"]))
        won = (improved or (before["orders"] == after["orders"] == 0 and spend < 0)) and (
            after["orders"] >= before["orders"] * .9)
    return {"won": bool(won), "saved": float(-spend), "orders_delta": int(orders)}


def impact(intent, clicks7):
    key = rule_of(intent)
    if not key:
        return None
    field = RULES[key][2]
    old, new = (Decimal(str(intent[k][field])) for k in ("before", "change"))
    if field == "bid" and (not clicks7 or abs(new-old) > old * Decimal(".15")):
        return None
    # 以七天全部点击数估算影响，上取整至分。预算只算差额。
    amount = abs(new-old) * (int(clicks7) if field == "bid" else 1)
    return int((amount * 100).to_integral_value(rounding=ROUND_CEILING))


def allowance(spend14, scores):
    """额度单位为当地货币的 1/100。无正花费样本时禁止自动执行。"""
    good = sum(1 for s in scores if s["won"])
    pct = 5
    if len(scores) >= 30:
        pct = next((cap for rate, cap in ((.95, 20), (.9, 15), (.8, 10)) if good >= rate * len(scores)), 5)
    average = sum(Decimal(str(v)) for v in spend14) / 14 if len(spend14) == 14 else Decimal(0)
    return {"pct": pct, "daily_average": float(average) if len(spend14) == 14 else None,
            "cap": max(0, int((average * pct).to_integral_value(rounding=ROUND_DOWN)))}


def grade(key, scores, *, days=0, locked=False, promo=True, permitted=False, significant=False, current=False):
    """只产生资格。实际执行仍须通过工单复核、写开关、白名单、额度、原值和实时促销检查。"""
    title, _, _, scaling = RULES[key]
    sample, required = (30, 90) if scaling else (15, 80)
    n = len(scores)
    wins = sum(1 for s in scores if s["won"])
    reasons = []
    if locked:
        reasons.append("已手动锁定")
    if days < MIN_DAYS:
        reasons.append(f"只建议对账 {days}/{MIN_DAYS} 天")
    if not current:
        reasons.append("缺少最新完整报表")
    if not significant:
        reasons.append("店铺花费、点击或订单不足")
    if promo:
        reasons.append("促销期间或日历不完整")
    if n < sample:
        reasons.append(f"成熟样本 {n}/{sample}")
    elif wins * 100 < required * n:
        reasons.append(f"有效率低于 {required}%")
    if not permitted:
        reasons.append("未授权按战绩执行")
    return {"rule": key, "label": title, "locked": locked, "samples": n, "wins": wins,
            "rate": round(wins/n, 4) if n else None, "tier": "recommend" if reasons else "auto",
            "reasons": reasons, "required_rate": required, "required_samples": sample}
