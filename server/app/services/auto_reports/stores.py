"""店铺类：广告巡检、库存预警、补货建议、否词候选。全部是规则，不用模型。"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from app.services.auto_reports import model as m
from app.services.report_currency import ad_fact, verify_ad_page

_FIX_STORE = "到领星检查这个应用授权了哪些店铺；主力店不在里面，这里就永远是空的"
WASTE_CLICKS = 8



def _param(ctx, key: str, default: int) -> int:
    """页面上的阈值。0 是有效值（比如安全库存 0 天），不能用 `or 默认值`。"""
    v = (ctx.params or {}).get(key)
    try:
        return int(v) if v is not None and v != "" else default
    except (TypeError, ValueError):
        return default

def _need_lingxing() -> None:
    from app.services import lingxing_openapi as lo
    from app.services import lingxing_service as gw
    if not lo.is_configured():
        raise m.EngineError("还没有连领星", fix="到系统配置连上领星", link="settings:conn:lingxing")
    if not gw.is_master_enabled():
        raise m.EngineError("领星数据开关没开", fix="到系统配置打开领星", link="settings:conn:lingxing")


def _names(rows: List[Dict[str, Any]]) -> str:
    names = [str(r.get("store") or r.get("name") or "") for r in rows]
    return "、".join(n for n in names[:4] if n) + (f" 等 {len(names)} 家" if len(names) > 4 else "")


async def _waste_terms(sids: Dict[int, Dict[str, Any]], days: int, ctx, errors: List[str]) -> List[Dict[str, Any]]:
    """近 N 天点击够多却 0 单的搜索词。按店 × 活动 × 词汇总，历史日期走缓存。"""
    from app.services import lingxing_data as data
    from app.services import lingxing_service as gw
    out = []
    for n, (sid, st) in enumerate(sids.items(), 1):
        ctx.progress(f"搜索词 {n}/{len(sids)}：{st['store']}")
        agg: Dict[tuple, Dict[str, Any]] = {}
        for d in range(1, days + 1):
            day = (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%d")
            try:
                rep = await data.fetch_dataset("sp_search_term_report", {"sid": sid, "report_date": day, "length": 300},
                                               ttl=6 * 3600 if d <= 3 else 7 * 86400, caller="automation")
                verify_ad_page(rep, sid, 0, 300, day)
                if len(rep["rows"]) >= 300 or int(rep.get("total") or 0) > len(rep["rows"]):
                    raise ValueError("搜索词报表分页未核对")
                normalized = []
                for r in rep["rows"]:
                    fact = ad_fact(r)
                    if fact["currency"] != st.get("currency"):
                        raise ValueError("搜索词报表与活动币种冲突")
                    normalized.append({**r, **fact})
            except (gw.LingXingError, ValueError) as exc:
                errors.append(f"{st['store']} 搜索词：{exc}")
                agg.clear()
                break
            for r in normalized:
                q = str(r.get("query") or "").strip()
                if not q:
                    continue
                b = agg.setdefault((str(r.get("campaign_id")), q), {"clicks": 0.0, "cost": 0.0, "orders": 0.0})
                b["clicks"] += r["clicks"]
                b["cost"] += r["cost"]
                b["orders"] += r["orders"]
        for (cid, q), b in agg.items():
            if b["orders"] == 0 and b["clicks"] >= WASTE_CLICKS and b["cost"] > 0:
                out.append({"sid": sid, "store": st["store"], "currency": st["currency"], "campaign_id": cid, "query": q, **b})
    return out


async def ad_patrol(ctx) -> Dict[str, Any]:
    from app.services import ads_board_service as ads
    _need_lingxing()
    days = _param(ctx, "days", 7)
    ctx.progress(f"取各店近 {days} 天的广告报表")
    b = await ads.board(days=days, top=500, caller="automation")
    stores, errs = b.get("by_store") or [], b.get("errors") or []
    skipped = (b.get("scope") or {}).get("skipped") or []
    if not stores and skipped:
        return m.report("nodata", f"领星里的 {len(skipped)} 家店都没开广告", notes=[f"没开广告：{_names(skipped)}"], fix=_FIX_STORE)
    if errs and len(errs) == len(stores) and not (b.get("totals") or {}).get("impressions"):
        raise m.EngineError(f"{len(errs)} 家店的广告报表都没取到：{errs[0]['error']}", fix="到系统配置检查领星", link="settings:conn:lingxing")
    tot = b.get("totals") or {}
    if b.get("quality", "complete") != "complete" or errs:
        return m.report("nodata", "广告报表不完整，暂停诊断与工单", notes=[b.get("note") or "核对金额、币种、授权和日期。"])
    if not b.get("mixed_currency") and not tot.get("impressions") and not tot.get("spend"):
        n = b.get("configured_campaigns") or 0
        return m.report("nodata", f"{len(stores)} 家店近 {days} 天没有任何广告曝光",
                        stats=[("店铺", len(stores)), ("广告活动", n), ("曝光", 0)], fix=_FIX_STORE,
                        notes=[f"有广告的店：{_names(stores)}"] + ([f"没开广告：{_names(skipped)}"] if skipped else [])
                        + ([f"{len(errs)} 家店有取数失败：{errs[0]['error']}"] if errs else []))
    items: List[Dict[str, Any]] = []
    camp = {(c["sid"], c["campaign_id"]): c for c in b.get("by_campaign") or []}
    level = {"crit": "high", "warn": "mid", "info": "low"}
    for a in b.get("anomalies") or []:
        c = camp.get((a["sid"], a["campaign_id"])) or {}
        cur = c.get("currency") or ""
        acts = []
        if a.get("intent"):
            it = a["intent"]
            acts.append(m.ticket(f"建工单：日预算 {it['cur_value']:g} → {it['new_value']:g}", it))
        acts.append(m.link("看这个活动", "/store?tab=ads"))
        items.append(m.item(m.key_of("ad", a["code"], a["sid"], a["campaign_id"]), f"{a['name']} · {a['label']}",
                            level=level.get(a["severity"], "mid"), why=a.get("detail") or "", group=a.get("store") or "", actions=acts,
                            sort=c.get("spend") or 0, facts=[("花费", m.money(c.get("spend"), cur)), ("销售额", m.money(c.get("sales"), cur)),
                                                             ("ACOS", m.pct(c.get("acos"), frac=True)), ("目标", m.pct(c.get("target_acos"), frac=True)),
                                                             ("日预算", m.money(c.get("daily_budget"), cur))]))
    errors: List[str] = [f"{e['store']}：{e['error']}" for e in errs]
    active = {s["sid"]: s for s in stores if s.get("clicks")}
    terms = await _waste_terms(active, days, ctx, errors)
    terms.sort(key=lambda t: -t["cost"])
    for t in terms[:20]:
        items.append(m.item(m.key_of("term", t["sid"], t["campaign_id"], t["query"]), f"搜索词「{t['query']}」{int(t['clicks'])} 次点击 0 单",
                            level="high" if t["clicks"] >= 20 else "mid", group=t["store"], sort=t["cost"],
                            why=f"近 {days} 天花了 {m.money(t['cost'], t['currency'])}，没有成交",
                            actions=[m.ticket("建否词工单", {"op_type": "negate_keyword", "sid": t["sid"], "campaign_id": t["campaign_id"],
                                                        "keyword_text": t["query"], "match_type": "negativeExact",
                                                        "rationale": f"近 {days} 天 {int(t['clicks'])} 次点击 0 单，花费 {t['cost']:.2f}"})]))
    # 花费分币种说，不相加
    spend: Dict[str, float] = {}
    for s in stores:
        if s.get("spend"):
            spend[s.get("currency") or ""] = spend.get(s.get("currency") or "", 0) + s["spend"]
    waste: Dict[str, float] = {}
    for t in terms:
        waste[t["currency"]] = waste.get(t["currency"], 0) + t["cost"]
    hi = sum(1 for i in items if i["level"] == "high")
    head = (f"{len(items)} 处要处理，{hi} 处紧急" if hi else f"{len(items)} 处可以优化") if items else "各活动都在正常范围"
    if errors and not items:
        return m.report("nodata", "搜索词报表不完整，暂停判断", notes=errors)
    if waste:
        head += "；0 单搜索词烧掉 " + "、".join(m.money(v, c) for c, v in waste.items())
    return m.report("act" if items else "ok", head, items=items, stats=[
        ("店铺", len(stores)), (f"近 {days} 天花费", "、".join(m.money(v, c) for c, v in spend.items()) or "0"),
        ("ACOS", m.pct(tot.get("acos"), frac=True) if len(spend) == 1 else "看各店"), ("0 单词", len(terms))],
        notes=([f"有取数失败，结论不完整：{errors[0]}"] if errors else []) + ([f"没开广告：{_names(skipped)}"] if skipped else []),
        tables=[{"title": "各店", "columns": ["店铺", "花费", "销售额", "ACOS", "目标 ACOS", "订单"], "rows": [
            [s["store"], m.money(s.get("spend"), s.get("currency")), m.money(s.get("sales"), s.get("currency")), m.pct(s.get("acos"), frac=True),
             m.pct((s.get("target") or {}).get("target_acos"), frac=True), m.big(s.get("orders"))] for s in stores]}])


async def _inventory(ctx, target: int, warn: int) -> Dict[str, Any]:
    from app.services import store_insights_service as si
    _need_lingxing()
    ctx.progress("取各店 FBA 库存")
    d = await si.inventory(target_days=target, warn_days=warn, force=True)
    bad = [s for s in d["stores"] if s.get("error")]
    if d["stores"] and len(bad) == len(d["stores"]):
        raise m.EngineError(f"{len(bad)} 家店的库存都没取到：{bad[0]['error']}", fix="到系统配置检查领星", link="settings:conn:lingxing")
    d["_bad"] = bad
    return d


def _stock_notes(d: Dict[str, Any]) -> List[str]:
    out = []
    if d.get("stale"):
        out.append(f"领星这次没连上，用的是 {str(d.get('synced_at') or '')[:10] or '之前'} 的缓存：{d['stale']}"[:240])
    if d["_bad"]:
        out.append(f"没取到：{_names(d['_bad'])}")
    if d["summary"].get("dormant"):
        out.append(f"{d['summary']['dormant']} 个 SKU 没有库存也没有销量（多半已下架），没算进来")
    return out


def _empty_stock(d: Dict[str, Any]) -> Dict[str, Any]:
    ok = [s for s in d["stores"] if not s.get("error")]
    return m.report("nodata", f"{len(ok)} 家店没有一个在售的 FBA 库存", stats=[("店铺", len(ok)), ("下架 SKU", d["summary"].get("dormant", 0))],
                    notes=_stock_notes(d), fix=_FIX_STORE)


async def stock_alert(ctx) -> Dict[str, Any]:
    warn = _param(ctx, "warn_days", 21)
    d = await _inventory(ctx, 60, warn)
    live = [r for r in d["rows"] if not r["dormant"]]
    if not live:
        return _empty_stock(d)
    if d.get("stale") or d.get("_bad"):
        return m.report("ok", "库存缓存过期或范围不完整，暂停预警", notes=_stock_notes(d))
    unknown = sum(r["status"] == "unknown" for r in live)
    if unknown == len(live):
        return m.report("nodata", "可售或在途数量不完整，无法判断库存", notes=_stock_notes(d))
    items = []
    for r in live:
        if r["status"] == "unknown":
            continue
        name = r["name"] or r["msku"]
        base = [("可售", r["fulfillable"]), ("在途", r["inbound"]), ("日均", r["daily_sales"] or "—"), ("ASIN", r["asin"])]
        to = m.link("看库存", f"/store?tab=inventory&q={r['msku']}")
        if r["status"] == "out":
            # 断货但没有任何销量依据的，不确定还卖不卖，降一级
            items.append(m.item(m.key_of("out", r["sid"], r["msku"]), f"{r['msku']} 断货", level="mid", why=f"{name}　可售 0，也没有在途",
                                group=r["store"], facts=base, actions=[to], image=r["image"], sort=1e6))
        elif r["status"] == "low":
            cd = r["cover_days"] or 0
            items.append(m.item(m.key_of("low", r["sid"], r["msku"]), f"{r['msku']} 还能卖 {cd:.0f} 天", level="high" if cd <= warn / 2 else "mid",
                                why=name + (f"　补到 60 天要 {r['restock']} 件" if r["restock"] else ""), group=r["store"], facts=base,
                                actions=[to], image=r["image"], sort=1e5 - cd))
        elif r["age_365_plus"] or r["age_181_365"] or r["excess"]:
            old = r["age_365_plus"] + r["age_181_365"]
            items.append(m.item(m.key_of("old", r["sid"], r["msku"]), f"{r['msku']} " + (f"{old} 件库龄超过 180 天" if old else f"冗余 {r['excess']} 件"),
                                level="mid" if r["age_365_plus"] else "low", group=r["store"], image=r["image"], actions=[to],
                                why=name + (f"　下月仓储费 {m.money(r['storage_next_month'], r['currency'])}" if r["storage_next_month"] else "")
                                + (f"　亚马逊建议：{r['recommended_action']}" if r["recommended_action"] else ""),
                                facts=[*base, ("365 天以上", r["age_365_plus"] or "")], sort=r["storage_next_month"] or 0))
    n = {k: sum(1 for r in live if r["status"] == k) for k in ("out", "low", "excess")}
    parts = [f"{n['low']} 个快断货" if n["low"] else "", f"{n['out']} 个已断货" if n["out"] else "", f"{n['excess']} 个压货" if n["excess"] else ""]
    if unknown:
        parts.append(f"{unknown} 个 SKU 库存未知")
    head = "，".join(p for p in parts if p) or f"{len(live)} 个 SKU 库存都健康"
    return m.report("act" if items else "ok", head, items=items, notes=_stock_notes(d),
                    stats=[("在售 SKU", len(live)), (f"不足 {warn} 天", n["low"]), ("断货", n["out"]), ("压货", n["excess"])])


async def restock(ctx) -> Dict[str, Any]:
    """该补多少、最晚哪天发。日均来自可售 ÷ 可售天数；推不出日均的不给建议，宁缺毋滥。"""
    target, lead = _param(ctx, "target_days", 60), _param(ctx, "lead_days", 30)
    safety = _param(ctx, "safety_days", 7)
    d = await _inventory(ctx, target, 21)
    live = [r for r in d["rows"] if not r["dormant"]]
    if not live:
        return _empty_stock(d)
    if d.get("stale") or d.get("_bad"):
        return m.report("nodata", "库存缓存过期或范围不完整，暂停补货建议", notes=_stock_notes(d))
    items, table, unknown = [], [], 0
    for r in live:
        v = r["daily_sales"]
        if not v or r["status"] == "unknown" or r["restock"] is None:
            unknown += 1
            continue
        cover = (r["fulfillable"] + r["inbound"]) / v
        # 货在路上的 lead 天里还在卖，所以目标是「到货时还有 target 天」
        need = math.ceil(v * (target + lead) - r["fulfillable"] - r["inbound"])
        slack = cover - lead - safety
        if need <= 0 or cover >= target + lead:
            continue
        by = (datetime.now() + timedelta(days=max(0, slack))).strftime("%m-%d")
        late = slack < 0
        lv = "high" if slack <= 0 else "mid" if slack <= 14 else "low"
        items.append(m.item(m.key_of("rs", r["sid"], r["msku"]), f"{r['msku']} 补 {need} 件" + ("，今天就该发" if late else f"，最晚 {by} 发"), level=lv,
                            why=(r["name"] or "") + (f"　现在发也会断货约 {abs(slack) - safety:.0f} 天" if slack < -safety else ""),
                            group=r["store"], image=r["image"], sort=1e4 - slack,
                            facts=[("日均", v), ("可售", r["fulfillable"]), ("在途", r["inbound"]), ("还能卖", f"{cover:.0f} 天")],
                            actions=[m.link("看库存", f"/store?tab=inventory&q={r['msku']}")]))
        table.append((slack, [r["store"], r["msku"], r["name"][:30], str(v), str(r["fulfillable"]), str(r["inbound"]), f"{cover:.0f} 天", str(need), "今天" if late else by]))
    if unknown == len(live):
        return m.report("nodata", "库存或日均销量不完整，无法判断补货量", notes=_stock_notes(d))
    table.sort(key=lambda x: x[0])
    urgent = sum(1 for i in items if i["level"] == "high")
    head = (f"{len(items)} 个 SKU 要补" + (f"，{urgent} 个今天就该发" if urgent else "")) if items else "没有需要补货的 SKU"
    return m.report("act" if items else "ok", head, items=items, stats=[("要补", len(items)), ("今天该发", urgent), ("看过", len(live) - unknown)],
                    notes=_stock_notes(d) + ([f"{unknown} 个 SKU 库存信息不全或推不出日均销量，没给建议"] if unknown else [])
                    + [f"算法：日均 ×（{target} 天 + 头程 {lead} 天）− 可售 − 在途；最晚发货日再留 {safety} 天安全库存。日均是亚马逊按近期销量推的。"],
                    tables=[{"title": "补货表", "columns": ["店铺", "SKU", "名称", "日均", "可售", "在途", "还能卖", "补", "最晚发"], "rows": [r for _, r in table]}] if table else [])


async def neg_candidates(ctx, sids: List[int]) -> Dict[str, Any]:
    """规则引擎跑指定店铺，返回 {negs, errors, harvest}。"""
    from app.services import lingxing_optimizer as opt
    negs, harvest, errors = [], [], []
    for n, sid in enumerate(sids, 1):
        ctx.progress(f"分析店铺 {n}/{len(sids)}")
        t0 = time.time()

        def prog(phase: str, a: int, b: int, n: int = n) -> None:
            ctx.progress(f"店铺 {n}/{len(sids)}：{phase} {a}/{b}")
        try:
            res = await opt.run_store(int(sid), progress=prog)
        except Exception as exc:  # noqa: BLE001 —— 一家店失败不影响别家
            errors.append(f"店铺 {sid}：{exc}")
            continue
        for c in res.get("candidates") or []:
            (negs if c.get("lever") == "否词" and c.get("payload") else harvest if c.get("lever") == "收割" else []).append(c)
        ctx.progress(f"店铺 {n}/{len(sids)} 用时 {time.time() - t0:.0f} 秒")
    return {"negs": negs, "harvest": harvest, "errors": errors}


async def ad_sids() -> Dict[int, str]:
    """开了广告的店：sid → 店名。"""
    from app.services import ads_board_service as ads
    usable, _ = await ads._stores(None)
    return {sid: str(v.get("name") or sid) for sid, v in usable.items()}
