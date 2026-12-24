"""本机广告建议。数值和可操作对象由已授权报表确定。AI 只做复核和优先级排序。"""

from __future__ import annotations

import hashlib
import json
import math
import time

from app.core import hub_settings
from app.core.errors import ServiceError
from app.services import lingxing_ai
from . import ad_detail_grid, ads_grid, shop_reports, state, store_fields

WINDOWS = {**ad_detail_grid.WINDOWS, **ads_grid.WINDOWS, "settlement": 0}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def suggest(scope, r, goal, cfg):
    spend = r.get("ads_cost", 0)
    if spend <= 0 or r.get("state") in ("已暂停", "已归档"):
        return
    clicks = r.get("clicks", 0)
    orders = r.get("ads_orders")
    acos = r.get("acos")
    days = WINDOWS[scope]
    terms = scope.startswith("terms_")
    keyword = scope.startswith("keywords_")
    threshold = int(cfg.get("lingxing_neg_min_clicks" if terms else "lingxing_bid_min_clicks") or 15)
    scale = int(cfg.get("lingxing_harvest_min_orders" if terms else "lingxing_scale_min_orders") or 3)
    zero = orders == 0 or (orders is None and r.get("ads_sales") == 0)
    high = acos is not None and acos > goal / 100
    good = acos is not None and acos <= 0.8 * goal / 100 and (orders or 0) >= scale
    loss = scope == "settlement" and r.get("profit", 0) < 0
    if not (high or zero or good or loss):
        return
    action = "检查投放"
    basis = "核对归因期、搜索词相关性和落地页转化。"
    plan = {}
    if scope == "settlement" and good and not loss:
        return
    if loss:
        action, basis = "检查结算亏损", "拆分折扣、退货、平台费用及广告花费，再核算保本 ACOS。"
    elif days == 1 or (days and clicks < threshold and not good):
        action, basis = "等待归因", f"观察期仅一天或未满 {threshold} 次点击。延长时段复查订单，暂缓调价。"
    elif terms:
        if good:
            action, basis = "评估精准投放", "核对已有精准词、来源广告组及相互竞争情况，再考虑单独投放。"
        elif zero:
            action, basis = "核查否词", "先查关联投放和搜索意图，确认无转化且不相关时再精准否定。"
        else:
            action, basis = "排查匹配浪费", "对照来源关键词与匹配方式，优先排查宽泛匹配带来的高成本。"
    elif days:
        step = min(0.15, max(0, float(cfg.get("lingxing_bid_step_pct") or 15) / 100))
        current = r.get("bid" if keyword else "budget")
        enabled = r.get("state") == "已启用" and r.get("ad_type") == "SP"
        action = "核查低效流量" if high or zero else "评估放量"
        basis = (
            "按搜索词检查点击与订单归因，优先处理无关词。"
            if high or zero
            else "核对库存、毛利和广告位，再决定是否扩大投放。"
        )
        if current and current > 0 and enabled and days >= 7 and clicks >= threshold and (orders is not None or high):
            factor = 1 + step if good else 1 - step
            proposed = current * factor
            if keyword:
                ideal = r.get("ads_sales", 0) * goal / 100 / clicks
                proposed = (
                    min(proposed, ideal) if good else max(ideal, proposed, float(cfg.get("lingxing_bid_floor") or 0.02))
                )
            places = 1 if r.get("currency") == "JPY" else 100
            value = (math.floor(proposed * places + 1e-9) if good else math.ceil(proposed * places - 1e-9)) / places
            if (
                (keyword or spend / days >= 0.85 * current)
                and value > 0
                and (value > current if good else value < current)
            ):
                action = ("提高" if good else "降低") + ("关键词竞价" if keyword else "日预算")
                basis = (
                    "结合每次点击销售额与目标 ACOS 估算竞价。"
                    if keyword
                    else f"日均花费相当于日预算的 {spend / days / current:.1%}。"
                ) + "复核归因、毛利和库存后再调整。"
                plan = {"op": "keyword_bid" if keyword else "campaign_budget", "before": current, "after": value}
    reason = (
        "结算亏损"
        if loss
        else "已花费且零单"
        if orders == 0
        else "已花费且销售额为零"
        if zero
        else f"ACOS {acos:.1%}，目标 {goal:g}%"
    )
    return {
        "action": action,
        "reason": reason,
        "basis": basis,
        "plan": plan,
        "row": r,
        "goal": goal,
        "name": r.get("word") or r.get("campaign") or r.get("msku") or r.get("asin"),
    }


def review_results(rev, scope, fp, goal):
    with state.db() as c:
        row = c.execute(
            "SELECT results FROM web_ad_reviews WHERE rev=? AND report=? AND fingerprint=? AND goal=?",
            (rev, scope, fp, goal),
        ).fetchone()
    return json.loads(row[0]) if row else {}


def build(rev, scope, goal):
    if scope not in WINDOWS or not (0 < goal <= 1000):
        raise ServiceError(422, "请选择报表和有效的目标 ACOS")
    snap = shop_reports.snapshot(rev, scope)
    cfg = hub_settings.load()
    records = []
    waiting = 0
    for idx, row in enumerate(snap["rows"]):
        item = suggest(scope, row, goal, cfg)
        if item and item["action"] == "等待归因":
            waiting += 1
            continue
        if item:
            item["id"] = digest([idx, item])
            records.append(item)
    records.sort(key=lambda x: (x["row"].get("currency", ""), -x["row"]["ads_cost"]))
    fp = digest([rev, scope, snap["fetched"], goal, [r["id"] for r in records]])
    reviews = review_results(rev, scope, fp, goal)
    for r in records:
        if r["id"] in reviews:
            r["ai"] = reviews[r["id"]]
    shop_reports.check_grant(rev)
    return {
        "scope": scope,
        "fingerprint": fp,
        "period": snap.get("period"),
        "fetched": snap["fetched"],
        "stale": bool(snap.get("stale")),
        "count": len(snap["rows"]),
        "waiting": waiting,
        "items": records,
    }


async def analyze(rev, scope, goal, fp, shop=""):
    data = build(rev, scope, goal)
    if shop:
        data["items"] = [c for c in data["items"] if c["row"].get("shop") == shop]
    if data["fingerprint"] != fp or data["stale"] or not data["items"]:
        raise ServiceError(409, "报表已变化、过期或没有可分析的建议，请刷新后核对")
    keys = (
        "ads_cost",
        "ads_sales",
        "ads_orders",
        "acos",
        "clicks",
        "impressions",
        "conversion",
        "cpc",
        "profit",
        "currency",
    )
    provider = hub_settings.get("lingxing_analysis_provider") or "global"
    result = {}
    # 每批限制上下文大小，保留全部候选。模型从不接触搜索词、名称、ID 或待提交的操作参数。
    for pos in range(0, len(data["items"]), 25):
        shop_reports.check_grant(rev)
        batch = data["items"][pos : pos + 25]
        evidence = [
            {
                "index": i,
                "action": r["action"],
                "reason": r["reason"],
                **{k: r["row"][k] for k in keys if k in r["row"]},
            }
            for i, r in enumerate(batch)
        ]
        prompt = (
            f"作为亚马逊广告分析师，按{scope}报表逐项复核，目标 ACOS {goal:g}%，输入的 acos 是小数。"
            '只返回 JSON 数组，每条格式为 {"index":0,"priority":"高","advice":"复核依据与下一步"}。'
            "优先级只用高、中、低。每项给出具体成因假设、风险和验证方法，限 120 字。没有的数据不推测。"
            "不要给出执行指令、调整金额或声称已执行。\n" + json.dumps(evidence, ensure_ascii=False)
        )
        try:
            raw = await lingxing_ai._review_generate(provider, prompt)
            answers = json.loads(raw[raw.index("[") : raw.rindex("]") + 1])
            if len(answers) != len(batch):
                raise ValueError
            for x in answers:
                i = x["index"]
                if type(i) is not int or not 0 <= i < len(batch) or x["priority"] not in ("高", "中", "低"):
                    raise ValueError
                key = batch[i]["id"]
                text = store_fields.text_value(x["advice"], "advice") if isinstance(x["advice"], str) else None
                if key in result or not text:
                    raise ValueError
                result[key] = {"priority": x["priority"], "advice": text}
        except Exception:
            raise ServiceError(502, "AI 分析未完成或返回结果无法核对，请检查领星分析模型后重试。原建议已保留") from None
    if build(rev, scope, goal)["fingerprint"] != fp:
        raise ServiceError(409, "分析期间报表已变化，请重新分析")
    with state.db(True) as c:
        verify(c, rev)
        c.execute("DELETE FROM web_ad_reviews WHERE rev=? AND created<?", (rev, time.time() - 86400))
        existing = c.execute(
            "SELECT results FROM web_ad_reviews WHERE rev=? AND report=? AND fingerprint=? AND goal=?",
            (rev, scope, fp, goal),
        ).fetchone()
        if existing:
            result = {**json.loads(existing[0]), **result}
        c.execute(
            "INSERT OR REPLACE INTO web_ad_reviews VALUES(?,?,?,?,?,?)",
            (rev, scope, fp, goal, json.dumps(result), time.time()),
        )
    return build(rev, scope, goal)


def verify(c, rev):
    if not c.execute(
        "SELECT 1 FROM permissions WHERE source=? AND rev=? AND enabled=1", (shop_reports.LX, rev)
    ).fetchone():
        raise ServiceError(409, "领星授权已变化")
