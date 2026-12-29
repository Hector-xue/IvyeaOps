"""打法推荐（Sorftime）：在关键词市场事实上，程序算出单件经济、盈亏平衡 ACoS、可出价、预算、时间线；
AI 只在这些数上写打法正文。

老版本：售价写死美元、利润和出价全靠模型心算。
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from app.services.insight import ai, common as C, doc as D, fetch, jobs, metrics as M
from app.services.insight import cross as X
from app.services.insight.market import SOURCE, _cross, _insert_ai
from app.services.selection import parse as SP
from app.services.selection import sop

REFERRAL_RATE = 15.0      # 佣金率 %（多数类目）
FREIGHT_RATIO = 0.4       # 头程 ≈ FBA 配送费 × 0.4（海运，两者都随体积重量走）
TARGET_OF_BREAKEVEN = 0.7  # 目标 ACoS = 盈亏平衡 ACoS × 0.7（与领星广告优化的约定一致）
LAUNCH_AD_SHARE = 0.5     # 新品期一半订单靠广告
ASSUMED_CONVERSION = 10.0  # 站点没有转化率数据时的假设（会在报告里标出来）

CALLS = ["keyword_detail", "keyword_trend", "keyword_extends", "keyword_search_results",
         "category_search_from_product_name", "category_report", "category_products"]


def _validate(p: Dict[str, Any]) -> Dict[str, Any]:
    mode = "asin" if p.get("mode") == "asin" else "keyword"
    query = C.asin(p.get("query") or p.get("asin")) if mode == "asin" else C.keyword(p.get("query") or p.get("keyword"))
    return {"mode": mode, "query": query, "site": C.site(p.get("site") or p.get("marketplace")),
            "price": C.opt_number(p.get("price"), "目标售价", 0.01, 100000),
            "cost": C.opt_number(p.get("cost"), "单件采购 + 头程", 0, 100000),
            # 交叉验证（数据源选「全部已接的」时页面展开成这几家，ADR-0072）
            "cross_sources": [str(x) for x in (p.get("cross_sources") or []) if str(x).strip()][:4]}


def _estimate(p: Dict[str, Any]) -> int:
    total = fetch.cost_of(CALLS)
    if p.get("mode") == "asin":
        total += fetch.cost_of(["product_detail", "product_traffic_terms"])
    if p.get("cost") is None:
        total += fetch.cost_of(["ali1688_similar_product"])
    return total


async def run(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    """交叉验证和主取数并行（各家各取各的）；主流程出错 / 被停止就把它一起收掉。"""
    task = asyncio.create_task(_cross(ctx, p["mode"], p["query"], p["site"], p.get("cross_sources") or []))
    try:
        return await _run(ctx, p, task)
    finally:
        if not task.done():
            task.cancel()


async def _run(ctx: jobs.Ctx, p: Dict[str, Any], cross_task: "asyncio.Task") -> Dict[str, Any]:
    site = p["site"]
    cur = C.currency(site)
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        bench = None
        kw = p["query"]
        if p["mode"] == "asin":
            ctx.step("bench", "running")
            a = {"asin": p["query"], "amz_site": site}
            (det, e1), (terms, e2) = await s.many([("product_detail", a), ("product_traffic_terms", a)])
            if not det:
                raise RuntimeError(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}）")
            rows = M.traffic_rows(terms)
            kw = main_keyword(rows)
            if not kw:
                raise RuntimeError("这个 ASIN 没有可用的流量词，没法定位主关键词；换成关键词模式试试")
            bench = {"detail": fetch.rec(det), "terms": rows, "keyword": kw}
            ctx.step("bench", "ok", f"主关键词「{kw}」：它自然位在首页的词里搜索量最大的")
        else:
            ctx.step("bench", "skipped", "关键词模式不需要")

        ctx.step("market", "running")
        k = {"keyword": kw, "keyword_support_site": site}
        (detail, e1), (trend, e2), (ext, e3), (serp, e4), (cats, e5) = await s.many([
            ("keyword_detail", k), ("keyword_trend", k), ("keyword_extends", k), ("keyword_search_results", k),
            ("category_search_from_product_name", {"product_name": kw, "amz_site": site})])
        if not detail and not serp:
            raise RuntimeError(s.unreachable(e1, e4) or f"Sorftime 没有「{kw}」的数据（{(e1 or e4 or '未返回数据')[:160]}），换一个更常见的说法试试")
        cat_rows = fetch.lst(cats)
        node = fetch.text(cat_rows[0].get("node_id")) if cat_rows else ""
        report = prods = None
        if node:
            (report, e6), (prods, e7) = await s.many([("category_report", {"node_id": node, "amz_site": site}),
                                                       ("category_products", {"node_id": node, "amz_site": site})])
        ctx.step("market", "ok" if detail and prods else "partial", "；".join(x for x in (e1, e2, e3, e4, e5) if x)[:300])

        ctx.step("cost", "running")
        sourcing: Dict[str, Any] = {}
        if p["cost"] is None:
            term = fetch.text(fetch.rec(detail).get("keyword_cn_name")) or kw
            data, err = await s.call("ali1688_similar_product", {"search_name": term})
            items = SP.sourcing(data) if data else []
            from app.services.selection import fx
            sourcing = {"term": term, "items": items[:12], "median_cny": sop.trimmed_median([i["price_cny"] for i in items]),
                        "fx": await fx.cny_per(cur), "error": err}
        ctx.step("cost", "ok" if p["cost"] is not None or sourcing.get("median_cny") else "partial",
                 "用你填的成本" if p["cost"] is not None else (sourcing.get("error") or ""))
        calls, spent = list(s.calls), s.spent()

    ctx.step("compute", "running")
    facts, doc = build(p, kw, site, cur, detail, trend, ext, serp, report, prods, sourcing, bench,
                       fetch.text(cat_rows[0].get("category_name")) if cat_rows else "")
    ctx.step("compute", "ok")
    cross = await cross_task
    if cross:
        facts["交叉验证"] = X.facts(cross)
    ctx.step("ai", "running")
    res = await ai.interpret(
        "你是亚马逊运营总监，给执行团队写一份纯白帽的新品打法。上面的利润、ACoS、出价、预算、时间线都是程序算好的，你负责把它们串成能执行的打法。",
        "## 一句话判断\n（与程序结论一致：利润撑不撑得起广告）\n## 定位与差异化\n## Listing 要点\n（标题和五点该覆盖哪些词，依据长尾词表）\n"
        "## 广告分阶段\n（新品期 / 成长期 / 稳定期：开哪些词、用表里的建议出价和预算，什么指标到了就调）\n"
        "## 价格与促销节奏\n## 风险与止损线\n（用盈亏平衡 ACoS 当止损线）",
        facts, limit=1200)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    _insert_ai(doc, res)
    if cross:
        doc["sections"].append(X.section(cross))
    doc["sections"].append(C.declaration(SOURCE, spent, calls, [
        f"佣金按 {REFERRAL_RATE:g}% 估（竞品模式用竞品的实际比例）；头程没填时按 FBA 费 × {FREIGHT_RATIO:g} 估；"
        f"目标 ACoS = 盈亏平衡 × {TARGET_OF_BREAKEVEN:g}。",
        "金额单位是站点币种 " + cur + "。"]))
    doc["meta"] = f"数据源 {SOURCE} · 站点 {site} · 约扣 {spent} 点" + (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "cross": cross, "calls": calls, "spent": spent}


def main_keyword(rows: List[Dict[str, Any]]) -> str:
    """竞品的主关键词：自然位在首页的词里搜索量最大的（排得上说明相关）；一个都没有才退到全部词里最大的。
    之前取「核心词」里最大的，瑜伽垫竞品拿到的是 mat 这种泛词。"""
    p1 = [r for r in rows if r.get("organic") and r["organic"]["page"] == 1]
    pool = p1 or rows
    pool = sorted(pool, key=lambda r: r.get("search_volume") or 0, reverse=True)
    return pool[0]["keyword"] if pool else ""


def _band_for(products: List[Dict[str, Any]], price: float) -> List[Dict[str, Any]]:
    """售价 ±20% 内的竞品（算 FBA 费用）；不足 5 个就放宽到 ±40%。"""
    for width in (0.2, 0.4):
        rows = [x for x in products if x.get("price") and abs(x["price"] - price) <= price * width]
        if len(rows) >= 5:
            return rows
    return []


def economics(*, price: Optional[float], price_basis: str, price_note: str, products: List[Dict[str, Any]],
              cost: Optional[float], sourcing: Dict[str, Any], return_rate: Optional[float],
              conversion: Optional[float], bench_fba: Optional[float] = None,
              bench_referral_rate: Optional[float] = None) -> Dict[str, Any]:
    """单件经济与广告可承受线。每一行带来源（用户 / 实测 / 估算）和算法说明。"""
    lines: List[Dict[str, Any]] = []
    missing: List[str] = []
    lines.append({"key": "price", "label": "售价", "value": price, "basis": price_basis, "note": price_note})
    if price is None:
        missing.append("售价")
    if bench_referral_rate:
        rate, r_basis, r_note = bench_referral_rate, "实测", f"售价 × {bench_referral_rate:.1f}%（对标竞品的实际佣金比例）"
    else:
        rate, r_basis, r_note = REFERRAL_RATE, "估算", f"售价 × {REFERRAL_RATE:g}%（多数类目）"
    referral = price * rate / 100 if price is not None else None
    lines.append({"key": "referral", "label": "佣金", "value": referral, "basis": r_basis, "note": r_note})
    near = _band_for(products, price) if price is not None else []
    if bench_fba:
        fba, fba_note = bench_fba, "对标竞品自己的 FBA 费（同款尺寸重量）"
    else:
        fba = M.median(x.get("fba_fee") for x in near)
        fba_note = f"售价附近 {len(near)} 个竞品 FBA 费中位数"
    if fba is None:
        fba = M.median(x.get("fba_fee") for x in products)
        fba_note = "类目 Top100 FBA 费中位数（售价附近竞品不足）"
    if fba is None:
        missing.append("FBA 配送费")
    lines.append({"key": "fba", "label": "FBA 配送费", "value": fba, "basis": "实测" if fba is not None else "", "note": fba_note})
    purchase = None
    if cost is not None:
        landed, basis, note = cost, "用户", "你填的采购 + 头程"
    else:
        cny, rate = sourcing.get("median_cny"), (sourcing.get("fx") or {}).get("rate")
        purchase = cny / rate if cny is not None and rate else None
        freight = fba * FREIGHT_RATIO if fba is not None else None
        landed = purchase + freight if purchase is not None and freight is not None else None
        basis = "估算"
        note = (f"1688「{sourcing.get('term')}」同款中位价 ¥{cny:.2f} ÷ 汇率 {rate:.4f} + 头程（FBA 费 × {FREIGHT_RATIO:g}）"
                if landed is not None else "没填成本，1688 也没搜到同款")
        if landed is None:
            missing.append("采购 + 头程（在「单件采购 + 头程」里填）")
    lines.append({"key": "landed", "label": "采购 + 头程", "value": landed, "basis": basis if landed is not None else "", "note": note})
    if return_rate is not None and fba is not None and landed is not None:
        returns = return_rate / 100 * (fba + landed * 0.5)
        r_note = f"类目退货率 {return_rate:g}% ×（FBA 费 + 到岸成本 × 50%）"   # 原值照写：四舍五入成 6.0% 用户手算会差一分
    else:
        returns, r_note = None, "缺退货率或成本，未计"
    lines.append({"key": "returns", "label": "退货损失", "value": returns, "basis": "估算" if returns is not None else "", "note": r_note})

    ok = all(v is not None for v in (price, referral, fba, landed))
    pre_ad = price - referral - fba - landed - (returns or 0) if ok else None
    breakeven = round(pre_ad / price * 100, 1) if ok and price else None
    target = round(breakeven * TARGET_OF_BREAKEVEN, 1) if breakeven is not None and breakeven > 0 else None
    conv, conv_assumed = (conversion, False) if conversion else (ASSUMED_CONVERSION, True)
    max_cpc = round(price * conv / 100 * target / 100, 2) if target is not None and price is not None else None
    return {"ok": ok, "missing": missing, "lines": lines, "pre_ad_profit": None if pre_ad is None else round(pre_ad, 2),
            "margin_pre_ad": breakeven, "breakeven_acos": breakeven, "target_acos": target,
            "conversion": conv, "conversion_assumed": conv_assumed, "max_cpc": max_cpc, "fba": fba, "landed": landed,
            "purchase": purchase}


def bids(rows: List[Dict[str, Any]], price: Optional[float], target_acos: Optional[float],
         main_conversion: Optional[float]) -> List[Dict[str, Any]]:
    """逐词：可承受 CPC = 售价 × 该词点击转化率（没有就用主词的）× 目标 ACoS；建议出价 = min(推荐出价, 可承受)。"""
    out = []
    for r in rows:
        own = r.get("click_conversion")
        conv = own if own is not None else main_conversion        # 0% 是真实的「有点击没成交」，不能借主词的
        cap = round(price * conv / 100 * target_acos / 100, 2) if (price and conv is not None and target_acos) else None
        bid = r.get("bid")
        if cap is None or bid is None:
            suggest, status = None, ("缺转化率" if conv is None else "缺出价")
        elif bid <= cap:
            suggest, status = bid, "按推荐出价"
        elif bid <= cap * 1.5:
            suggest, status = cap, "压到可承受线"
        else:
            suggest, status = None, "太贵，先不投"
        out.append({**r, "cap": cap, "suggest": suggest, "status": status, "conv_used": conv,
                    "conv_from_main": own is None and conv is not None})
    return out


def build(p: Dict[str, Any], kw: str, site: str, cur: str, detail: Any, trend: Any, ext: Any, serp: Any,
          report: Any, prods: Any, sourcing: Dict[str, Any], bench: Optional[Dict[str, Any]], cat_name: str) -> tuple:
    d = fetch.rec(detail)
    serp_rows = M.search_rows(serp)
    products = SP.products(prods) if prods else []
    cr = SP.category_report(report) if report else {}
    bands = sop.price_bands(products)
    main = max(bands, key=lambda b: b.get("share") or 0) if bands else None
    bench_price = fetch.val(bench["detail"].get("price")) if bench else None
    if p.get("price") is not None:
        price, pb, pn = p["price"], "用户", "你填的目标售价"
    elif bench_price:
        price, pb, pn = bench_price, "实测", "对标竞品现价（没填目标售价）"
    elif main and main.get("median_price") is not None:
        price, pb, pn = main["median_price"], "实测", f"主流价格带 {C.amt(main['lo'], cur)}–{C.amt(main['hi'], cur)} 的中位价（没填目标售价）"
    else:
        price = M.median(r.get("price") for r in serp_rows)
        pb, pn = ("实测", "首页前 20 名的中位价（没填目标售价）") if price is not None else ("", "")
    conv = M.click_conversion(d.get("sales_volume_90d"), d.get("click_90d"))
    acos_src = fetch.val(d.get("theoretical_acos_90d"))   # 数据源按「前三页平均售价」算的，不是你的售价
    cpc = fetch.val(d.get("cpc"))
    econ = economics(price=price, price_basis=pb, price_note=pn, products=products, cost=p.get("cost"),
                     sourcing=sourcing, return_rate=cr.get("return_rate"), conversion=conv,
                     bench_fba=fetch.val(bench["detail"].get("fba_fee")) if bench else None,
                     bench_referral_rate=M.pct(fetch.val(bench["detail"].get("platform_fee")), bench_price) if bench else None)
    # 主词 ACoS 按你的售价重算：CPC ÷（售价 × 点击转化率）。数据源的理论 ACoS 用前三页均价，
    # 售价比均价低时会严重低估（yoga mat：数据源 35%，按 29.99 美元算是 60.7%）。
    assumed = bool(econ["conversion_assumed"])
    conv_txt = C.p1(econ["conversion"]) + ("（假设）" if assumed else "")
    if cpc and price and econ["conversion"]:
        acos_kw = round(cpc / (price * econ["conversion"] / 100) * 100, 1)
        acos_how = f"CPC {C.amt(cpc, cur)} ÷（售价 × 转化率 {conv_txt}）"
    else:
        acos_kw, acos_how = acos_src, "数据源理论值（按前三页均价算）"
    ext_rows = M.extend_rows(ext)
    # 站点没有转化率（美国站以外都没有）时，结论和预算已经按假设值算了；出价表要用同一个数，不然
    # 同一份报告里结论说「撑得起」、出价表却整张「缺转化率」、日预算「—」（2026-12-03 日本站实跑）
    bid_rows = bids(ext_rows, price, econ["target_acos"], econ["conversion"])
    usable = [b for b in bid_rows if b["suggest"] is not None]

    # 预算：目标日单量 = 近 12 个月上架新品的月销中位数 ÷ 30；一半靠广告；点击 = 广告单 ÷ 转化率；预算 = 点击 × 加权出价
    fresh = M.new_listings(products)
    base_units = fresh["median_units"] if fresh["count"] >= 3 else M.median(r.get("units") for r in serp_rows[10:20])
    daily_orders = round(base_units / 30, 1) if base_units else None
    ad_orders = round(daily_orders * LAUNCH_AD_SHARE, 1) if daily_orders else None
    clicks = round(ad_orders / (econ["conversion"] / 100)) if ad_orders and econ["conversion"] else None
    vol = sum(b.get("search_volume") or 0 for b in usable)
    avg_bid = (sum((b["suggest"] or 0) * (b.get("search_volume") or 0) for b in usable) / vol) if vol else None
    budget = round(clicks * avg_bid, 2) if clicks and avg_bid else None
    pages = dict(M.page_pairs(d.get("page_estimate_daily_sales")))

    series = fetch.series(fetch.rec(trend).get("search_volume_trend"))
    season = sop.seasonality(series)
    peaks = season.get("peaks") if season.get("ratio") is not None else M.month_list(d.get("peak_season"))
    seasonal = bool(peaks) and (season.get("strong") or (season.get("ratio") or 0) >= 1.5)
    target_peak, missed_peak = M.catchable_peak(peaks) if seasonal else (None, None)
    # 最近的旺季赶不上时，按「今天下单」往后排、把下一个旺季放最后作参照 —— 不让人干等到明年再下单
    timeline = M.launch_timeline(target_peak, from_today=bool(missed_peak))
    thr = M.review_threshold(serp_rows)

    # 结论：目标 ACoS 能不能盖过主词的理论 ACoS
    rule = "目标 ACoS ≥ 主词 ACoS：利润撑得起广告；盈亏平衡 ≥ 主词 ACoS > 目标：利润偏薄、主词少投多打长尾；盈亏平衡 < 主词 ACoS：主词广告打不平"
    if not econ["ok"]:
        verdict = {"label": "缺成本数据", "tone": "muted", "text": "、".join(econ["missing"])}
    elif econ["breakeven_acos"] is not None and econ["breakeven_acos"] <= 0:
        verdict = {"label": "不投广告也亏", "tone": "bad", "text": f"广告前利润 {C.money(econ['pre_ad_profit'], cur)}"}
    elif acos_kw is None:
        verdict = {"label": "利润可算、广告成本未知", "tone": "warn", "text": "该站点没有 CPC 或转化率数据"}
    elif econ["target_acos"] is not None and econ["target_acos"] >= acos_kw:
        verdict = {"label": "利润撑得起广告", "tone": "good", "text": f"目标 ACoS {econ['target_acos']}% ≥ 主词 ACoS {acos_kw}%"}
    elif econ["breakeven_acos"] >= acos_kw:
        verdict = {"label": "利润偏薄，主词少投、多打长尾", "tone": "warn",
                   "text": f"盈亏平衡 {econ['breakeven_acos']}% ≥ 主词 ACoS {acos_kw}% > 目标 {econ['target_acos']}%"}
    else:
        verdict = {"label": "主词广告打不平", "tone": "bad", "text": f"盈亏平衡 {econ['breakeven_acos']}% < 主词 ACoS {acos_kw}%"}

    if assumed and econ["ok"] and acos_kw is not None and verdict["tone"] != "bad" and verdict["label"] != "不投广告也亏":
        verdict = {"label": verdict["label"] + "（估）", "tone": "warn",
                   "text": f"转化率按 {ASSUMED_CONVERSION:g}% 假设：" + verdict["text"]}

    secs: List[Dict[str, Any]] = []
    secs.append(D.section("结论", [
        D.note(f"类目商品样本 {len(products)} 条。对标范围限所取样本，定价与出价按下列成本、转化率假设计算。"),
        D.stats([
            D.stat("广告前利润", C.money(econ["pre_ad_profit"], cur), f"占售价 {C.p1(econ['margin_pre_ad'])}"),
            D.stat("盈亏平衡 ACoS", C.p1(econ["breakeven_acos"]), "广告花到这条线就白干"),
            D.stat("目标 ACoS", C.p1(econ["target_acos"]), f"盈亏平衡 × {TARGET_OF_BREAKEVEN:g}"),
            D.stat("主词 ACoS（按你的售价）", C.p1(acos_kw), acos_how),
        ]),
        D.note(f"程序结论：{verdict['label']}（{verdict['text']}）。规则：{rule}。", verdict["tone"]),
    ], key="verdict"))

    lines = [[l["label"], D.cell(("" if l["key"] == "price" else "−") + C.amt(l["value"], cur), l["value"]),
              D.cell(l["basis"] or "—", tone={"用户": "brand", "实测": "good", "估算": "warn"}.get(l["basis"])),
              D.cell(l["note"], tone="muted")] for l in econ["lines"]]
    lines.append([D.cell("广告前利润", strong=True), D.cell(C.amt(econ["pre_ad_profit"], cur), econ["pre_ad_profit"], strong=True,
                                                     tone="bad" if (econ["pre_ad_profit"] or 0) < 0 else None), "", ""])
    secs.append(D.section("单件经济", [
        D.note("缺：" + "；".join(econ["missing"]), "warn") if econ["missing"] else None,
        D.table(["项目", f"金额（{cur}）", "来源", "算法"], lines, num=[1], sheet="单件经济"),
        D.stats([
            D.stat("点击转化率", C.p1(econ["conversion"]) + ("（假设）" if econ["conversion_assumed"] else ""),
                   "主词 90 天成交 ÷ 点击" if not econ["conversion_assumed"] else "该站点没有转化率数据，按 10% 假设", "warn" if econ["conversion_assumed"] else None),
            D.stat("主词最高可出 CPC", C.money(econ["max_cpc"], cur), "售价 × 点击转化率 × 目标 ACoS"),
            D.stat("主词 CPC", C.money(fetch.val(d.get("cpc")), cur), f"区间 {fetch.text(d.get('cpc_range')) or '—'}"),
            D.stat("数据源理论 ACoS", C.p1(acos_src), "按前三页平均售价算，只作参考"),
        ]),
    ], desc="广告前利润 = 售价 − 佣金 − FBA − 采购头程 − 退货；盈亏平衡 ACoS = 广告前利润 ÷ 售价", key="econ"))

    if bid_rows:
        secs.append(D.section("关键词出价", [
            D.note(f"该站点没有转化率数据，所有词按假设转化率 {ASSUMED_CONVERSION:g}% 算：建议出价只作开广告时的起步参考，"
                   "跑 1~2 周后用广告报表里的真实转化率重算。", "warn") if assumed else None,
            D.note(f"可承受 CPC = 售价 × 该词点击转化率 × 目标 ACoS {C.p1(econ['target_acos'])}。没有转化率的词用主词的转化率（标 *）。"
                   "推荐出价不超过可承受线的按推荐出价；超出 50% 以内的压到可承受线；再贵的先不投。"),
            D.table(["关键词", "类型", "月搜索", "推荐出价", "转化率", "可承受 CPC", "建议出价", "处理"],
                    [[b["keyword"], b["kind"] or "—", C.c_num(b["search_volume"]), C.c_amt(b["bid"], cur),
                      D.cell(C.p1(b["conv_used"]) + ((" 假设" if assumed else " *") if b["conv_from_main"] else ""), b["conv_used"],
                             tone="warn" if assumed and b["conv_from_main"] else None),
                      C.c_amt(b["cap"], cur), C.c_amt(b["suggest"], cur, tone="good" if b["suggest"] is not None else None),
                      D.cell(b["status"], tone={"按推荐出价": "good", "压到可承受线": "warn", "太贵，先不投": "bad"}.get(b["status"]))]
                     for b in bid_rows], num=[2, 3, 4, 5, 6], sheet="关键词出价"),
        ], key="bids"))

    budget_rows = [
        ["目标日单量", D.cell(C.n1(daily_orders), daily_orders),
         f"近 12 个月上架的 {fresh['count']} 个新品月销中位数 {C.n0(base_units)} ÷ 30" if fresh["count"] >= 3
         else f"首页第 11–20 名月销中位数 {C.n0(base_units)} ÷ 30（类目近 12 个月新品不足 3 个）"],
        ["其中靠广告", D.cell(C.n1(ad_orders), ad_orders), f"新品期按 {LAUNCH_AD_SHARE:.0%} 订单来自广告"],
        ["需要的日点击", D.cell(C.n0(clicks), clicks), f"广告单 ÷ 点击转化率 {conv_txt}"],
        ["加权建议出价", D.cell(C.amt(avg_bid, cur), avg_bid), "能投的词按搜索量加权"],
        [D.cell("新品期日预算", strong=True), D.cell(C.money(budget, cur), budget, strong=True), "日点击 × 加权建议出价"],
    ]
    if pages.get("第1页") is not None:
        budget_rows.append(["排进第 1 页需要的日销", D.cell(C.n0(pages["第1页"]), pages["第1页"]), "数据源估算，对照目标日单量看差距"])
    secs.append(D.section("新品期预算", [D.table(["项目", "数值", "怎么算的"], budget_rows, num=[1], sheet="预算")], key="budget"))

    secs.append(D.section("上架时间线", [
        D.table(["节点", "日期", "说明"], [[t["label"], D.cell(t["date"] + ("（已过）" if t["late"] else ""),
                                                           tone="bad" if t["late"] else None), t["note"]] for t in timeline],
                nowrap=[1], sheet="时间线"),
        D.note(f"赶不上 {missed_peak.year} 年 {missed_peak.month} 月开始的旺季（最晚要在 "
               f"{(missed_peak - timedelta(days=M.LEAD_DAYS)).isoformat()} 下单）。上面按今天下单排"
               + (f"，开卖时离下一个旺季（{target_peak.year} 年 {target_peak.month} 月）还有 "
                  f"{(target_peak - date.fromisoformat(timeline[2]['date'])).days} 天，用来攒评论和转化。" if target_peak else "。"),
               "warn") if missed_peak else None,
        D.note(("季节：" + season["reason"] + (f"（数据源标注的旺季：{'、'.join(C.MONTH[m] for m in peaks)}，没拿来排期）" if peaks else "")
                if season.get("reason") else
                "旺季：" + ("、".join(C.MONTH[m] for m in peaks) if peaks else "没有明显旺季")
                + (f"，峰谷比 {season['ratio']:.1f} 倍" if season.get("ratio") else ""))
               + ("。节点按生产 30 天、海运 45 天、入仓 14 天、旺季前 45 天开卖倒推。" if target_peak and not missed_peak
                  else "。节点按生产 30 天、海运 45 天、入仓 14 天往后排。" if target_peak
                  else "。按今天下单往后排。" if not seasonal or season.get("reason")
                  else "。往后两年都没有赶得上的旺季，按今天下单往后排。")),
    ], key="timeline"))

    secs.append(D.section("首页对标", [
        D.stats([D.stat("首页前 10 评论最少", C.n0(thr["min_top"])), D.stat("前 10 评论中位数", C.n0(thr["median_top"])),
                 D.stat("首页均价", C.money(M.median(r.get("price") for r in serp_rows), cur)),
                 D.stat("评论 <300 的商品", f"{thr['low_count']} 个", f"拿走前 20 名销量的 {C.p1(thr['low_share'])}")]),
        D.table(["#", "商品", "品牌", "价格", "月销", "评分", "评论"],
                [[r["rank"], C.c_product(r["title"], r["asin"], site), r["brand"], C.c_amt(r["price"], cur), C.c_num(r["units"]),
                  C.c_num(r["rating"], 1), C.c_num(r["reviews"])] for r in serp_rows[:10]], num=[0, 3, 4, 5, 6], sheet="首页对标"),
    ], desc=f"「{kw}」自然位前 10" + (f" · 类目 {cat_name}" if cat_name else ""), key="bench"))

    if bench:
        bd = bench["detail"]
        ts = M.traffic_summary(bench["terms"])
        secs.append(D.section("对标竞品", [
            D.stats([D.stat("价格", C.money(fetch.val(bd.get("price")), cur)), D.stat("月销量", C.n0(fetch.val(bd.get("monthly_sales_volume")))),
                     D.stat("评论", C.n0(fetch.val(bd.get("review_count")))), D.stat("上架", f"{C.n0(fetch.val(bd.get('days_on_shelf')))} 天")]),
            D.table(["关键词", "月搜索", "自然位", "广告位"],
                    [[r["keyword"], C.c_num(r["search_volume"]), M.position_text(r["organic"]), M.position_text(r["ad"])]
                     for r in bench["terms"][:15]], title=f"它的流量词（自然位在首页 {ts['organic_p1']} 个，只有广告 {ts['ad_only']} 个）",
                    num=[1], nowrap=[2, 3], sheet="对标流量词"),
        ], desc=f"{p['query']} · {fetch.text(bd.get('title'))[:100]}", key="rival"))

    doc = {"title": f"打法推荐：{kw}", "kicker": f"{'竞品 ' + p['query'] + ' · ' if bench else ''}{site} · 售价 {C.money(price, cur)}",
           "verdict": {"label": verdict["label"], "tone": verdict["tone"]}, "verdict_text": verdict["text"], "sections": secs}
    facts = {
        "主关键词": kw, "站点": site, "币种": cur, "程序结论": verdict["label"],
        "单件经济": {l["label"]: f"{C.amt(l['value'], cur)}（{l['basis'] or '缺'}：{l['note']}）" for l in econ["lines"]},
        "广告前利润": econ["pre_ad_profit"], "盈亏平衡ACoS%": econ["breakeven_acos"], "目标ACoS%": econ["target_acos"],
        "主词ACoS%（按用户售价）": acos_kw, "数据源理论ACoS%（按前三页均价）": acos_src, "点击转化率%": econ["conversion"], "转化率是假设值": econ["conversion_assumed"],
        "主词最高可出CPC": econ["max_cpc"],
        "关键词出价": [f"{b['keyword']}（{b['kind']}，月搜索 {C.n0(b['search_volume'])}）建议 {C.amt(b['suggest'], cur)}：{b['status']}" for b in bid_rows[:15]],
        "新品期": {"目标日单量": daily_orders, "广告日单": ad_orders, "日点击": clicks, "日预算": budget,
                "排进第1页需要日销": pages.get("第1页")},
        "时间线": [f"{t['label']} {t['date']}{'（已过）' if t['late'] else ''}" for t in timeline],
        "赶不上的旺季": missed_peak.isoformat() if missed_peak else None,
        "旺季": peaks, "首页前10评论最少": thr["min_top"], "首页前10评论中位数": thr["median_top"],
        "价格带": [{"区间": f"{b['lo']}-{b['hi']}", "销量占比%": b["share"]} for b in bands],
    }
    return facts, doc


jobs.register(jobs.Kind(
    key="playbook", label="打法推荐", group="playbook",
    steps=[("bench", "对标竞品"), ("market", "关键词与类目"), ("cost", "成本"), ("compute", "程序计算"), ("ai", "AI 写打法")],
    run=run, estimate=_estimate, validate=_validate,
    title=lambda p: f"{p['query']} · {p['site']}" + (f" · {p['price']:g}" if p.get("price") is not None else ""),
))
