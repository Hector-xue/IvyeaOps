"""分析工具 → 深度分析的五个工具。取数换数据源在 deep_inputs（评论聚类只有 Sorftime 有评论原文）。程序取数和计算，AI 只解读或只做它擅长的那一步
（评论打主题标签、写 Listing 文案），比例和校验都由程序做。

老版本：关键词竞争 / 竞品反查 / 流量异动把原始返回铺成键值表，三列读的是不存在的字段永远是「-」；
评论聚类和 Listing 改写把提示词丢给智能体自己去调工具、自己数比例。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from app.services.insight import ai, common as C, deep_inputs as DI, doc as D, fetch, jobs, keyword_sources, metrics as M
from app.services.insight.market import _build_keyword, _insert_ai
from app.services.selection import parse as SP

MODULE = "tools"   # 深度分析属于「分析工具」板块，按这个权限放行


def _finish(ctx: jobs.Ctx, doc: Dict[str, Any], facts: Dict[str, Any], res: Dict[str, Any], site: str,
            calls: List[Dict[str, Any]], spent: int, after_key: str = "verdict", extra: Optional[List[str]] = None,
            source: str = "sorftime") -> Dict[str, Any]:
    src = keyword_sources.get(source)
    _insert_ai(doc, res, after_key=after_key)
    doc["sections"].append(C.declaration(src.label, spent, calls, extra, unit=src.unit))
    doc["meta"] = f"数据源 {src.label} · 站点 {site} · 约扣 {spent} {src.unit}" + (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "calls": calls, "spent": spent}


async def _interpret(ctx: jobs.Ctx, task: str, structure: str, facts: Dict[str, Any], limit: int = 700) -> Dict[str, Any]:
    ctx.step("ai", "running")
    res = await ai.interpret(task, structure, facts, limit=limit)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    return res


def _asin_site(p: Dict[str, Any]) -> Dict[str, Any]:
    return {"asin": C.asin(p.get("asin") or p.get("query")), "site": C.site(p.get("site") or p.get("country") or p.get("marketplace"))}


# ── 1. 关键词竞争 ────────────────────────────────────────────────────────────

def _validate_keyword(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {"keyword": C.keyword(p.get("keyword") or p.get("query")),
           "site": C.site(p.get("site") or p.get("country") or p.get("marketplace"))}
    a = str(p.get("asin") or "").strip()
    out["asin"] = C.asin(a) if a else ""
    return out


async def run_keyword(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    kw, site, mine, source = p["keyword"], p["site"], p.get("asin") or "", p.get("source") or "sorftime"
    cur = C.currency(site)
    ctx.step("keyword", "running")
    try:
        got = await DI.keyword_market(source, kw, site, mine, on_spent=ctx.spent)
    except DI.Unreachable as exc:
        raise RuntimeError(str(exc)) from None
    ctx.step("keyword", "ok" if got["complete"] else "partial", "；".join(got["errors"])[:300])
    calls, spent, norm = got["calls"], got["spent"], got["norm"]

    ctx.step("compute", "running")
    facts, doc = _build_keyword(kw, site, cur, got["detail"], got["trend"], got["ext"], got["serp"],
                                [], None, None, None, None, "", "", norm=norm)
    # 只留竞争相关的几节（趋势节留着：它是趋势信号的依据）；类目、卖点、潜力商品属于市场调研
    doc["sections"] = [x for x in doc["sections"] if x.get("key") in ("verdict", "kw", "trend", "serp", "pages", "longtail")]
    for x in doc["sections"]:
        if x.get("key") == "verdict":
            x["desc"] = "五个信号灯，每个都写了规则；结论按红绿灯个数机械判定"
    doc["title"], doc["kicker"] = f"关键词竞争：{kw}", f"深度分析 · {site}"
    for key in ("类目", "价格带", "卖点特征", "旺季（程序按3年同月平均算）", "季节峰谷比"):
        facts.pop(key, None)
    if mine:
        rows = got["terms"]
        serp_rows = norm["serp"] if norm else M.search_rows(got["serp"])
        hit = next((r for r in rows if r["keyword"].lower() == kw.lower()), None)
        serp_hit = next((r for r in serp_rows if r["asin"] == mine), None)
        # 流量词表里没有这个词、首页商品里却有它（流量词表只取了一部分）：自然位按首页名次写，不写成「—」
        organic = (M.position_text(hit["organic"]) if hit and hit["organic"] else
                   f"第 1 页（首页商品第 {serp_hit['rank']} 个）" if serp_hit else "—")
        pos = [["自然位", organic], ["广告位", M.position_text(hit["ad"]) if hit else "—"],
               [f"首页前 {len(serp_rows) or 20} 名次", f"第 {serp_hit['rank']} 名" if serp_hit else f"不在前 {len(serp_rows) or 20}"]]
        doc["sections"].insert(1, D.section(f"你的商品 {mine} 在这个词下", [
            D.table(["位置", "现在"], pos),
            D.note("这个词不在它最近出现过的流量词里，首页前 20 也没有它。", "warn") if not hit and not serp_hit else None,
        ], key="mine"))
        facts["你的商品在这个词下"] = dict(pos)
    ctx.step("compute", "ok")
    res = await _interpret(ctx, "你是亚马逊运营顾问，给运营写一段关键词竞争判断。",
                           "## 结论\n（能不能打、怎么打，必须与程序结论一致）\n## 依据\n（3 条，每条带数字）\n## 切入建议\n（编号列表）", facts)
    return _finish(ctx, doc, facts, res, site, calls, spent, source=source)


# ── 2. 竞品反查 ──────────────────────────────────────────────────────────────

async def run_competitor(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asin, site, source = p["asin"], p["site"], p.get("source") or "sorftime"
    cur = C.currency(site)
    ctx.step("fetch", "running")
    try:
        got = await DI.competitor(source, asin, site, on_spent=ctx.spent)
    except DI.Unreachable as exc:
        raise RuntimeError(str(exc)) from None
    ctx.step("fetch", "ok" if got["rows"] else "nodata", "；".join(got["errors"])[:300])
    calls, spent = got["calls"], got["spent"]

    ctx.step("compute", "running")
    d = got["detail"]
    rows = got["rows"]
    seen, uniq = set(), []
    for r in rows:                                  # 翻页偶尔有重复词
        if r["keyword"].lower() not in seen:
            seen.add(r["keyword"].lower())
            uniq.append(r)
    rows = uniq
    ts = M.traffic_summary(rows)
    mix = M.kind_mix(rows)
    strong = sorted([r for r in rows if r["organic"] and r["organic"]["page"] == 1],
                    key=lambda r: r.get("search_volume") or 0, reverse=True)
    ad_only = [r for r in rows if r["ad"] and not r["organic"]]
    total_sv = sum(r.get("search_volume") or 0 for r in rows)
    ad_only_share = M.pct(sum(r.get("search_volume") or 0 for r in ad_only), total_sv)
    organic = got["organic"]
    share = ts["organic_p1_volume_share"]
    rule = "自然位在首页的词占这批词搜索量 ≥50% 算「自然流量为主」；只有广告位的词占 ≥30% 算「靠广告撑」；其余算「自然 + 广告混合」"
    if share is not None and share >= 50:
        v = {"label": "自然流量为主", "tone": "good"}
    elif ad_only_share is not None and ad_only_share >= 30:
        v = {"label": "靠广告撑", "tone": "warn"}
    else:
        v = {"label": "自然 + 广告混合", "tone": "brand"}

    def term_table(rs: List[Dict[str, Any]], title: str, muted: str = "", sheet: str = "") -> Dict[str, Any]:
        return D.table(["关键词", "类型", "月搜索", "推荐出价", "自然位", "广告位", "最新月比 11 个月前"],
                       [[r["keyword"], r["kind"] or "—", C.c_num(r["search_volume"]), C.c_amt(r["bid"], cur),
                         D.cell(M.position_text(r["organic"]), tone="good" if r["organic"] and r["organic"]["page"] == 1 else None),
                         M.position_text(r["ad"]), C.c_pct(r["growth_12m"], True)] for r in rs],
                       title=title, muted=muted, num=[2, 3, 6], nowrap=[4, 5], sheet=sheet)

    secs = [
        D.section("结论", [
            D.stats([D.stat("流量词", f"{ts['n']} 个", "反查结果按最近曝光取前 60 个"),
                     D.stat("自然位在首页", f"{ts['organic_p1']} 个", f"占搜索量 {C.p1(share)}"),
                     D.stat("只有广告位", f"{len(ad_only)} 个", f"占搜索量 {C.p1(ad_only_share)}", "warn" if ad_only else None),
                     D.stat("大词自然位不在首页", f"{ts['gap_count']} 个", "月搜索 ≥1 万：它的短板、你的机会")]),
            D.note(f"程序结论：{v['label']}。规则：{rule}。", v["tone"]),
        ], key="verdict"),
        D.section("商品概况", [
            D.stats([D.stat("价格", C.money(fetch.val(d.get("price")), cur)), D.stat("月销量", C.n0(fetch.val(d.get("monthly_sales_volume")))),
                     D.stat("评分 / 评论", f"{C.n1(fetch.val(d.get('star_rating')))} / {C.n0(fetch.val(d.get('review_count')))}"),
                     D.stat("上架", f"{C.n0(fetch.val(d.get('days_on_shelf')))} 天", fetch.text(d.get("online_date")))]),
        ], desc=fetch.text(d.get("title"))[:140], key="overview"),
        D.section("流量结构", [
            D.bars([{"label": m["kind"], "value": m["share"] or 0, "text": C.p1(m["share"]), "sub": f"{m['count']} 个词"} for m in mix],
                   title="词类型分布（按搜索量）"),
        ], key="mix"),
    ]
    if strong:
        secs.append(D.section("它的强势词", [term_table(strong[:15], "", "自然位在首页、搜索量最大的词：正面硬碰的成本最高", "强势词")], key="strong"))
    if ts["gaps"]:
        secs.append(D.section("机会词", [term_table(ts["gaps"], "", "搜索量 ≥1 万、它的自然位不在首页：它在这些词上弱", "机会词")], key="gaps"))
    if ad_only:
        secs.append(D.section("它在买的词", [term_table(ad_only[:15], "", "只有广告位、没有自然位：它在花钱买的词", "广告词")], key="ads"))
    if organic:
        secs.append(D.section("核心词自然排名", [D.table(
            ["关键词", "类型", "月搜索", "自然位"],
            [[o["keyword"], o["kind"] or "—", C.c_num(o["search_volume"]), M.position_text(o["pos"])] for o in organic],
            num=[2], nowrap=[3], sheet="核心词自然排名")], desc="数据源只算自然位，不含广告", key="core"))
    secs.append(D.section("全部流量词", [term_table(rows, "", "", "全部流量词")], key="all"))

    doc = {"title": f"竞品反查：{asin}", "kicker": f"深度分析 · {site} · {fetch.text(d.get('brand'))}",
           "verdict": v, "verdict_text": f"自然位首页词占搜索量 {C.p1(share)}", "sections": secs}
    facts = {"ASIN": asin, "站点": site, "程序结论": v["label"], "流量词数": ts["n"], "自然位首页词数": ts["organic_p1"],
             "自然位首页占搜索量%": share, "只有广告的词占搜索量%": ad_only_share,
             "词类型分布": {m["kind"]: m["share"] for m in mix},
             "强势词": [f"{r['keyword']}（{C.n0(r['search_volume'])}，{M.position_text(r['organic'])}）" for r in strong[:8]],
             "机会词个数": ts["gap_count"],
             "机会词（前8）": [f"{r['keyword']}（{C.n0(r['search_volume'])}，自然位 {M.position_text(r['organic'])}）" for r in ts["gaps"][:8]],
             "它在买的词": [f"{r['keyword']}（{C.n0(r['search_volume'])}，广告 {M.position_text(r['ad'])}）" for r in ad_only[:8]]}
    ctx.step("compute", "ok")
    res = await _interpret(ctx, "你是亚马逊运营顾问，给运营写一段竞品流量结构的解读。",
                           "## 结论\n（它靠什么拿流量，与程序结论一致）\n## 可以打的点\n（依据机会词、它在买的词）\n## 下一步\n（编号列表）", facts)
    return _finish(ctx, doc, facts, res, site, calls, spent, source=source)


# ── 3. 流量异动 ──────────────────────────────────────────────────────────────

async def run_traffic(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asin, site, source = p["asin"], p["site"], p.get("source") or "sorftime"
    cur = C.currency(site)
    ctx.step("fetch", "running")
    try:
        got = await DI.daily(source, asin, site, on_spent=ctx.spent)
    except DI.Unreachable as exc:
        raise RuntimeError(str(exc)) from None
    ctx.step("fetch", "ok" if got["series"] else "partial", "；".join(got["errors"])[:300])
    calls, spent = got["calls"], got["spent"]

    ctx.step("compute", "running")
    d = got["detail"]
    met = got["metric"]                                # 主序列：Sorftime 是日销量，西柚是日流量（自然 + 广告）
    lb, unit = met["label"], met["unit"]
    sales = got["series"]
    end = sales[-1][0] if sales else None              # 价格 / 排名截到主序列最后一个有效日（见 M.clip_to）
    prices = M.clip_to(got["prices"], end)
    bsrs = [{**g, "series": M.clip_to(g["series"], end)} for g in got["bsr"]]
    bsrs = [g for g in bsrs if g["series"]]
    main_bsr = bsrs[-1] if bsrs else None              # 最后一组是最细的子类
    rows = got["terms"]
    split = bool(got["organic"]) and bool(got["ad"])   # 能拆自然 / 广告的数据源（西柚）多两条原因
    if len(sales) < 14:
        raise RuntimeError(f"数据源只给了 {len(sales)} 天的日{lb}，不够做 7 天对比（至少 14 天）")
    w_s = M.windows(sales)
    w_p = M.windows(prices)
    w_b = M.windows(main_bsr["series"]) if main_bsr else {}
    drop = M.biggest_drop(sales)
    zeros = M.zero_days(sales)
    market = M.weighted_growth(rows, "growth_3m") if got.get("terms_growth") else None
    w_o = M.windows(M.clip_to(got["organic"], end)) if split else {}
    w_a = M.windows(M.clip_to(got["ad"], end)) if split else {}
    top = sorted(rows, key=lambda r: r.get("search_volume") or 0, reverse=True)[:10]
    off_p1 = [r for r in top if not (r["organic"] and r["organic"]["page"] == 1)]

    # 判定：哪个窗口在跌，跌多少
    chg = min((c for c in (w_s["chg7"], w_s["chg30"]) if c is not None), default=None)
    win = "7" if w_s["chg7"] is not None and chg == w_s["chg7"] else "30"
    base = M.median(x for _, x in sales)               # 数据源给的这段日数据的中位数 = 常态
    span = f"近 {len(sales)} 天"
    prev_w, recent_w = w_s["prev" + win], w_s["recent" + win]
    rebound = (chg is not None and chg <= -10 and base and prev_w is not None and recent_w is not None
               and prev_w >= base * 1.3 and recent_w >= base * 0.9)
    rule = (f"近 7 天 vs 前 7 天、近 30 天 vs 前 30 天的日均{lb}，取跌得多的那个：≤−20% 明显下跌，−20%~−10% 轻微下跌，否则没有明显下跌；"
            f"前一段 ≥ {span}日{lb}中位数 × 1.3 且现在仍 ≥ 中位数 × 0.9 的，算冲高后回落")
    if chg is None:
        v = {"label": "数据不足", "tone": "muted"}
    elif rebound:
        v = {"label": "冲高后回落", "tone": "warn"}
    elif chg <= -20:
        v = {"label": "明显下跌", "tone": "bad"}
    elif chg <= -10:
        v = {"label": "轻微下跌", "tone": "warn"}
    else:
        v = {"label": "没有明显下跌", "tone": "good"}

    # 可能原因：同一窗口里看价格、排名、大盘、自然位、断货；每条都带证据，按规则给出，不猜
    causes: List[Dict[str, Any]] = []
    if rebound:
        causes.append({"cause": "对比基数偏高（前一段冲高）", "tone": "warn",
                       "evidence": f"前 {win} 天日均 {C.n0(prev_w)}，是{span}日{lb}中位数 {C.n0(base)} 的 {prev_w / base:.1f} 倍（大促 / 促销 / 秒杀）；"
                                   f"现在 {C.n0(recent_w)} 仍是中位数的 {recent_w / base:.1f} 倍：是回落，不是掉量"})
    pc = w_p.get("chg" + win)
    if pc is not None and pc >= 5:
        causes.append({"cause": "涨价", "evidence": f"同期日均价格 {C.p1(pc, True)}（{C.amt(w_p['prev' + win], cur)} → {C.amt(w_p['recent' + win], cur)} {cur}）", "tone": "bad"})
    elif pc is not None and pc <= -5 and (chg or 0) <= -10:
        causes.append({"cause": "降价也没拉住", "evidence": f"同期日均价格 {C.p1(pc, True)}，{lb}仍在跌：多半是竞品或流量出了问题", "tone": "warn"})
    if zeros >= 3:
        causes.append({"cause": "疑似断货", "evidence": f"最近 30 天有 {zeros} 天日{lb}为 0", "tone": "bad"})
    oc, ac = w_o.get("chg" + win), w_a.get("chg" + win)
    if oc is not None and oc <= -15:
        causes.append({"cause": "自然流量在掉", "tone": "bad",
                       "evidence": f"同期日均自然流量 {C.n0(w_o['prev' + win])} → {C.n0(w_o['recent' + win])}（{C.p1(oc, True)}）：排名 / 转化 / Listing 的问题，广告补不回来"})
    if ac is not None and ac <= -30 and (w_a.get("prev" + win) or 0) >= 0.1 * (prev_w or 0):
        causes.append({"cause": "广告流量减少", "tone": "warn",
                       "evidence": f"同期日均广告流量 {C.n0(w_a['prev' + win])} → {C.n0(w_a['recent' + win])}（{C.p1(ac, True)}）：预算花完 / 竞价被抢 / 广告停了"})
    if market is not None and market <= -10:
        causes.append({"cause": "大盘在缩", "evidence": f"搜索量最大的 10 个流量词，最新月比 2 个月前（按搜索量加权）{C.p1(market, True)}", "tone": "warn"})
    if off_p1:
        causes.append({"cause": "大词自然位不在首页（现状）", "evidence": f"搜索量最大的 10 个流量词里有 {len(off_p1)} 个自然位不在第 1 页："
                       + "、".join(r["keyword"] for r in off_p1[:5]) + "。数据源没有历史排名，判断不了是不是最近掉的", "tone": "muted"})
    bc = w_b.get("chg" + win) if w_b else None
    if bc is not None and bc >= 20 and (w_b["recent" + win] - w_b["prev" + win]) >= 1:
        causes.append({"cause": "子类排名同步下滑（结果，不是原因）", "tone": "muted",
                       "evidence": f"{main_bsr['name']} 日均排名 {C.n1(w_b['prev' + win])} → {C.n1(w_b['recent' + win])}"})
    if v["tone"] in ("bad", "warn") and not [c for c in causes if c["tone"] in ("bad", "warn")]:
        causes.append({"cause": "数据里没找到直接原因", "evidence": "价格、断货、大盘、大词自然位都正常：查广告（预算 / 竞价被抢）、新竞品、差评、Listing 变动", "tone": "muted"})
    cause_rules = (f"基数偏高：前一段 ≥ {span}日{lb}中位数 × 1.3；涨价：同窗口日均价 ≥+5%；疑似断货：近 30 天 ≥3 天日{lb}为 0；"
                   + ("自然流量在掉：同窗口日均自然流量 ≤−15%；广告流量减少：同窗口日均广告流量 ≤−30% 且原来占总流量 ≥10%；" if split else "")
                   + "大盘在缩：前 10 大流量词最新月比 2 个月前（加权）≤−10%；大词自然位：前 10 大流量词自然位不在第 1 页；"
                   "排名下滑：子类日均排名变差 ≥20% 且 ≥1 名")

    def wrow(label: str, w: Dict[str, Any], digits: int, worse_when_up: bool = False, toned: bool = True) -> List[Any]:
        def c(x: Optional[float]) -> Dict[str, Any]:
            if not toned:      # c_pct 的 tone=None 会退回默认着色，这里直接造格子
                return D.cell(C.p1(x, True), x)
            return C.c_pct(x, True, tone=C.tone_signed(x, not worse_when_up))
        return [label, C.c_num(w.get("prev7"), digits), C.c_num(w.get("recent7"), digits), c(w.get("chg7")),
                C.c_num(w.get("prev30"), digits), C.c_num(w.get("recent30"), digits), c(w.get("chg30"))]

    # 价格涨跌本身不分好坏（涨价可能是掉量的原因，也可能是该涨），不着色；判断在「可能原因」里按规则给
    win_rows = [wrow(f"日{lb}", w_s, 0)]
    if split:
        win_rows += [wrow("　其中自然流量", w_o, 0), wrow("　其中广告流量", w_a, 0)]
    win_rows.append(wrow(f"价格（{cur}）", w_p, 2, toned=False))
    if main_bsr:
        win_rows.append(wrow(f"子类排名（{main_bsr['name']}）", w_b, 1, worse_when_up=True))
    secs = [
        D.section("结论", [
            D.stats([D.stat(f"近 7 天日均{lb}", C.n0(w_s["recent7"]), f"前 7 天 {C.n0(w_s['prev7'])}"),
                     D.stat("7 天变化", C.p1(w_s["chg7"], True), tone=C.tone_signed(w_s["chg7"])),
                     D.stat(f"近 30 天日均{lb}", C.n0(w_s["recent30"]), f"前 30 天 {C.n0(w_s['prev30'])}"),
                     D.stat("30 天变化", C.p1(w_s["chg30"], True), tone=C.tone_signed(w_s["chg30"]))]),
            D.note(f"程序结论：{v['label']}。规则：{rule}。", v["tone"]),
        ], key="verdict"),
        D.section("可能原因", [
            D.table(["原因", "证据"], [[D.cell(c_["cause"], tone=c_["tone"]), c_["evidence"]] for c_ in causes],
                    empty="没有触发任何规则", sheet="可能原因"),
            D.note("规则：" + cause_rules + "。程序只列出数据里有证据的项，不猜。"),
        ], desc=f"按{'近 7 天' if win == '7' else '近 30 天'}这个窗口对照价格、断货、{'自然 / 广告流量、' if split else ''}大盘、自然位、排名", key="causes"),
        D.section("窗口对比", [
            D.table(["指标", "前 7 天", "近 7 天", "变化", "前 30 天", "近 30 天", "变化"], win_rows, num=[1, 2, 3, 4, 5, 6], sheet="窗口对比"),
            D.note(f"跌得最多的一段：{drop['from']} → {drop['to']}，7 天日均 {C.n0(drop['before'])} → {C.n0(drop['after'])}（{C.p1(drop['change'], True)}）。"
                   if drop and drop["change"] < 0 else f"{span}没有出现 7 天均值下跌的区间。"),
        ], key="windows"),
        D.section(f"日{lb}走势", [
            D.columns(M.last_n(sales, 60), title=f"日{lb}（近 60 天）", unit=f" {unit}"),
            D.columns(M.last_n(got["organic"], 60), title="其中自然流量（近 60 天）", unit=f" {unit}") if split else None,
            D.columns(M.last_n(prices, 60), title=f"价格（近 60 天，{cur}）", line=True) if prices else None,
        ], desc=met["what"], key="series"),
    ]
    if rows:
        secs.append(D.section("流量词现状", [D.table(
            ["关键词", "月搜索", "自然位", "广告位", "最新月比 2 个月前"],
            [[r["keyword"], C.c_num(r["search_volume"]),
              D.cell(M.position_text(r["organic"]), tone="good" if r["organic"] and r["organic"]["page"] == 1 else "warn"),
              M.position_text(r["ad"]), C.c_pct(r["growth_3m"], True)] for r in top],
            num=[1, 4], nowrap=[2, 3], sheet="流量词")], desc="搜索量最大的 10 个流量词。数据源只给当前位置，没有历史排名", key="terms"))

    doc = {"title": f"流量异动：{asin}", "kicker": f"深度分析 · {site}" + (f" · {d['brand']}" if d.get("brand") else ""),
           "verdict": v, "verdict_text": f"近 {win} 天 vs 前 {win} 天 {C.p1(chg, True)}", "sections": secs}
    facts = {"ASIN": asin, "站点": site, "程序结论": v["label"], "7天变化%": w_s["chg7"], "30天变化%": w_s["chg30"],
             "看的指标": f"日{lb}（{met['what']}）",
             f"日均{lb}": {"前7天": w_s["prev7"], "近7天": w_s["recent7"], "前30天": w_s["prev30"], "近30天": w_s["recent30"]},
             **({"自然流量变化%": {"7天": w_o.get("chg7"), "30天": w_o.get("chg30")},
                 "广告流量变化%": {"7天": w_a.get("chg7"), "30天": w_a.get("chg30")}} if split else {}),
             "价格变化%": {"7天": w_p.get("chg7"), "30天": w_p.get("chg30")},
             "子类排名": {"类目": main_bsr["name"] if main_bsr else None, "7天变化%": w_b.get("chg7"), "30天变化%": w_b.get("chg30")},
             "跌得最多的一段": drop, f"近30天日{lb}为0的天数": zeros, "大盘：前10大流量词最新月比2个月前%（按搜索量加权，单月对单月）": market,
             f"{span}日{lb}中位数": base, "冲高后回落": bool(rebound),
             "程序找到的可能原因": [f"{c_['cause']}：{c_['evidence']}" for c_ in causes]}
    ctx.step("compute", "ok")
    res = await _interpret(ctx, "你是亚马逊运营顾问，给运营写一段流量异动诊断。可能原因是程序按规则找出来的，你只解释和给处理办法，不新增没证据的原因。",
                           "## 结论\n## 原因解读\n（逐条对应程序列出的原因）\n## 处理办法\n（编号列表，先做什么后做什么）\n## 要补查的\n（数据源看不到的：广告报表、库存、竞品动作）", facts)
    return _finish(ctx, doc, facts, res, site, calls, spent, source=source)


# ── 4. 评论聚类 ──────────────────────────────────────────────────────────────

TAG_SCHEMA = ('{"topics": ["主题名（中文，2~8 个字）", …], "tags": {"评论编号": ["主题名", …], …}}\n'
              "主题 3~8 个，概括这批评论在说什么问题（或优点）；每条评论标 0~2 个主题，主题名必须来自 topics。")


def _tag_input(rows: List[Dict[str, Any]], prefix: str) -> List[Dict[str, Any]]:
    return [{"id": f"{prefix}{i}", "star": r["star"], "title": r["title"][:120], "text": r["content"][:280]} for i, r in enumerate(rows)]


def tally(rows: List[Dict[str, Any]], prefix: str, data: Any) -> List[Dict[str, Any]]:
    """AI 只打标签，这里数：每个主题几条、占比、平均星级、一条代表评论。AI 编的主题名 / 不存在的编号都丢掉。"""
    if not isinstance(data, dict):
        return []
    topics = [str(t).strip() for t in data.get("topics") or [] if str(t).strip()][:8]
    tags = data.get("tags") if isinstance(data.get("tags"), dict) else {}
    hits: Dict[str, List[int]] = {t: [] for t in topics}
    for key, names in tags.items():
        m = re.fullmatch(rf"{prefix}(\d+)", str(key).strip())
        if not m or int(m.group(1)) >= len(rows):
            continue
        for n in (names if isinstance(names, list) else [names])[:2]:
            n = str(n).strip()
            if n in hits and int(m.group(1)) not in hits[n]:
                hits[n].append(int(m.group(1)))
    out = []
    for t, idx in hits.items():
        if not idx:
            continue
        stars = [rows[i]["star"] for i in idx if rows[i]["star"] is not None]
        sample = min((rows[i] for i in idx), key=lambda r: abs(len(r["content"]) - 160))
        out.append({"topic": t, "count": len(idx), "share": M.pct(len(idx), len(rows)),
                    "avg_star": round(sum(stars) / len(stars), 1) if stars else None,
                    "sample": f"{sample['title']}：{sample['content'][:200]}"})
    out.sort(key=lambda x: x["count"], reverse=True)
    return out


async def run_reviews(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asin, site = p["asin"], p["site"]
    a = {"asin": asin, "amz_site": site}
    from app.services.insight.market import NO_CUSTOMERS_SAY
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("fetch", "running")
        jobs_ = [("product_detail", a), ("product_reviews", {**a, "page": 1, "review_type": "Negative"}),
                 ("product_reviews", {**a, "page": 1, "review_type": "Positive"})]
        if site not in NO_CUSTOMERS_SAY:
            jobs_.append(("product_customers_say", {"asin": asin, "site": site}))
        res_ = await s.many(jobs_)
        (det, e1), (neg_raw, e2), (pos_raw, e3) = res_[:3]
        says = res_[3][0] if len(res_) > 3 else None
        if not det:
            raise RuntimeError(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        if not neg_raw and not pos_raw:
            raise RuntimeError(s.unreachable(e2, e3) or f"Sorftime 没有这个 ASIN 的评论（{(e2 or e3 or '未返回数据')[:160]}）")
        ctx.step("fetch", "ok", "；".join(x for x in (e2, e3) if x)[:300])
        calls, spent = list(s.calls), s.spent()

    d = fetch.rec(det)
    neg, pos = M.review_rows(neg_raw), M.review_rows(pos_raw)
    ctx.step("tag", "running")
    tagged_neg = await ai.structured("你是亚马逊评论分析师。给下面每条差评（1~3 星）打主题标签。", TAG_SCHEMA, {"reviews": _tag_input(neg, "n")}) if neg else {"data": None, "error": "没有差评"}
    tagged_pos = await ai.structured("你是亚马逊评论分析师。给下面每条好评（4~5 星）打主题标签。", TAG_SCHEMA, {"reviews": _tag_input(pos, "p")}) if pos else {"data": None, "error": "没有好评"}
    neg_t, pos_t = tally(neg, "n", tagged_neg.get("data")), tally(pos, "p", tagged_pos.get("data"))
    tag_err = [f"{lbl}打标签没成：{r.get('error')}" for lbl, r, t in (("差评", tagged_neg, neg_t), ("好评", tagged_pos, pos_t)) if not t and r.get("error")]
    ctx.step("tag", "ok" if neg_t or pos_t else "error", "；".join(tag_err)[:300])

    ctx.step("compute", "running")
    say = SP.customers_say(says) if says else {"summary": "", "topics": []}
    span_n, span_p = M.review_span(neg), M.review_span(pos)
    top_neg = neg_t[0] if neg_t else None
    v = ({"label": f"头号差评：{top_neg['topic']}", "tone": "bad"} if top_neg else {"label": "差评主题没分出来", "tone": "muted"})
    months = M.by_month(neg)

    def topic_table(ts: List[Dict[str, Any]], total: int, sheet: str) -> Dict[str, Any]:
        return D.table(["主题", "条数", f"占这 {total} 条的比例", "平均星级", "代表评论"],
                       [[D.cell(t["topic"], strong=True), C.c_num(t["count"]), C.c_pct(t["share"]), C.c_num(t["avg_star"], 1),
                         D.cell(t["sample"], tone="muted")] for t in ts], num=[1, 2, 3], sheet=sheet)

    stale = [x for x in (span_n, span_p) if x["stale"]]
    secs = [
        D.section("结论", [
            D.stats([D.stat("评分 / 评论数", f"{C.n1(fetch.val(d.get('star_rating')))} / {C.n0(fetch.val(d.get('review_count')))}"),
                     D.stat("分析的差评", f"{len(neg)} 条", f"{span_n['first']} ~ {span_n['last']}" if neg else ""),
                     D.stat("分析的好评", f"{len(pos)} 条", f"{span_p['first']} ~ {span_p['last']}" if pos else ""),
                     D.stat("头号差评占比", C.p1(top_neg["share"]) if top_neg else "—", top_neg["topic"] if top_neg else "", "bad" if top_neg else None)]),
            D.note(f"评论最晚到 {max(x['last'] for x in stale)}，距今 {min(x['age_days'] for x in stale)} 天：近期口碑不在其中。", "warn") if stale else None,
            D.note("；".join(tag_err) + "。下面的星级和 Amazon 汇总不受影响。", "warn") if tag_err else None,
        ], desc="主题由 AI 给每条评论打标签，条数和比例由程序数；一条评论最多算两个主题，所以比例相加可能超过 100%", key="verdict"),
    ]
    if neg_t:
        secs.append(D.section("差评主题", [topic_table(neg_t, len(neg), "差评主题"),
                                         D.columns(months, title="差评按月条数", unit=" 条") if len(months) > 1 else None], key="neg"))
    if pos_t:
        secs.append(D.section("好评主题", [topic_table(pos_t, len(pos), "好评主题")], desc="买家买单的点：Listing 和广告要放大的卖点", key="pos"))
    if say["topics"] or say.get("summary"):
        secs.append(D.section("Amazon 汇总的买家声音", [
            D.note(say["summary"]) if say.get("summary") else None,
            D.table(["主题", "提及", "正面", "负面", "负面占比"],
                    [[t["topic"], C.c_num(t["mention"]), C.c_num(t["positive"]), C.c_num(t["negative"]),
                      C.c_pct(M.pct(t["negative"], (t["positive"] or 0) + (t["negative"] or 0)))]
                     for t in sorted(say["topics"], key=lambda t: t["negative"], reverse=True)], num=[1, 2, 3, 4], sheet="Amazon汇总"),
        ], desc="Amazon 基于全部评论归纳的（不是上面那 200 条），两者对照看", key="say"))

    doc = {"title": f"评论聚类：{asin}", "kicker": f"深度分析 · {site} · {fetch.text(d.get('brand'))}",
           "verdict": v, "verdict_text": f"占 {len(neg)} 条差评的 {C.p1(top_neg['share'])}" if top_neg else "", "sections": secs}
    facts = {"ASIN": asin, "标题": fetch.text(d.get("title"))[:120], "评分": fetch.val(d.get("star_rating")),
             "差评主题": [f"{t['topic']} {t['count']} 条（{t['share']}%），平均 {t['avg_star']} 星；例：{t['sample'][:120]}" for t in neg_t],
             "好评主题": [f"{t['topic']} {t['count']} 条（{t['share']}%）" for t in pos_t],
             "Amazon汇总负面": [f"{t['topic']} 负面 {t['negative']} / 正面 {t['positive']}" for t in sorted(say["topics"], key=lambda t: t["negative"], reverse=True)[:6]],
             "评论日期范围": {"差评": f"{span_n['first']}~{span_n['last']}", "好评": f"{span_p['first']}~{span_p['last']}"}}
    ctx.step("compute", "ok")
    res = await _interpret(ctx, "你是亚马逊产品经理，看评论主题写改进方案。",
                           "## 差评成因与改法\n（逐个差评主题：成因判断 + 产品改进 / Listing 预期管理 / 售后话术，分别写）\n"
                           "## 要放大的卖点\n（依据好评主题）\n## 优先级\n（编号列表，先改影响最大的）", facts, limit=1100)
    return _finish(ctx, doc, facts, res, site, calls, spent)


# ── 5. Listing 改写 ──────────────────────────────────────────────────────────

FIELDS = ("title", "bullets", "description")
FIELD_ZH = {"title": "标题", "bullets": "五点", "description": "描述"}
STYLES = {"professional": "专业可信", "friendly": "亲切口语", "premium": "高端质感", "concise": "简洁直接"}
MAX_ASINS = 5


def _validate_listing(p: Dict[str, Any]) -> Dict[str, Any]:
    raw = p.get("asins") or p.get("query") or []
    if isinstance(raw, str):
        raw = re.split(r"[\s,，;；]+", raw)
    asins = []
    for x in raw:
        x = str(x).strip()
        if x:
            a = C.asin(x)
            if a not in asins:
                asins.append(a)
    if not asins:
        raise ValueError("至少填一个 ASIN")
    if len(asins) > MAX_ASINS:
        raise ValueError(f"一次最多 {MAX_ASINS} 个 ASIN")
    fields = [f for f in (p.get("fields") or ["title", "bullets"]) if f in FIELDS] or ["title", "bullets"]
    style = p.get("style") if p.get("style") in STYLES else "professional"
    return {"asins": asins, "site": C.site(p.get("site") or p.get("marketplace") or p.get("country")), "fields": fields, "style": style}


async def run_listing(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    site, asins, fields, data_source = p["site"], p["asins"], p["fields"], p.get("source") or "sorftime"
    ctx.step("fetch", "running")
    pulled = await DI.listing(data_source, asins, site, on_spent=ctx.spent)
    got: Dict[str, Dict[str, Any]] = pulled["items"]
    ok = [a for a in asins if not got[a]["error"]]
    if not ok:
        raise RuntimeError(pulled["unreachable"] or "这些 ASIN 都取不到 Listing：" + "；".join(f"{a} {got[a]['error'][:80]}" for a in asins))
    ctx.step("fetch", "ok" if len(ok) == len(asins) else "partial", "；".join(DI.errors_of(got)))
    calls, spent = pulled["calls"], pulled["spent"]

    ctx.step("rewrite", "running")
    secs: List[Dict[str, Any]] = []
    summary_rows = []
    facts: Dict[str, Any] = {"站点": site, "字段": fields, "风格": STYLES[p["style"]], "商品": {}}
    rewrite_err: List[str] = []
    for asin in ok:
        g = got[asin]
        d, c = g["detail"], g["content"]
        title = fetch.text(d.get("title"))
        bullets = M.bullets_of(c.get("description"))
        top = sorted(g["terms"], key=lambda r: r.get("search_volume") or 0, reverse=True)
        kws = [r["keyword"] for r in top[:12]]
        before = M.listing_check(title, bullets, kws)
        want = set(fields)
        schema = ("{" + ", ".join(
            {"title": '"title": "新标题（≤75 字符含空格，核心词放前 60 字符；次要词挪到五点）"',
             "bullets": '"bullets": ["五条，每条以大写短语开头再冒号，≤250 字符", …]',
             "description": '"description": "描述（纯文本，≤1500 字符）"'}[f] for f in fields) + ', "notes": "中文，一两句说明改了什么、为什么"}')
        r = await ai.structured(
            f"你是亚马逊 Listing 文案专家。用英文改写下面这个商品的 {'、'.join(FIELD_ZH[f] for f in fields)}，风格：{STYLES[p['style']]}。"
            "必须尽量覆盖给出的高搜索量关键词（自然融入，不要堆砌），不得编造商品没有的参数、认证或功能，不得写竞品品牌名。",
            schema, {"brand": fetch.text(d.get("brand")), "current_title": title, "current_bullets": bullets,
                     "current_description": str(c.get("description") or "")[:1500] if "description" in want else "",
                     "attributes": fetch.text(c.get("property"))[:800],
                     "keywords_by_search_volume": [f"{x['keyword']} ({C.n0(x['search_volume'])})" for x in top[:12]]})
        new = r.get("data") if isinstance(r.get("data"), dict) else {}
        if not new:
            rewrite_err.append(f"{asin}：{r.get('error')}")
        n_title = str(new.get("title") or "").strip() if "title" in want else title
        n_bullets = [str(b).strip() for b in (new.get("bullets") or []) if str(b).strip()] if "bullets" in want else bullets
        if "bullets" in want and not n_bullets:
            n_bullets = bullets
        n_desc = str(new.get("description") or "").strip() if "description" in want else None
        after = M.listing_check(n_title or title, n_bullets, kws, n_desc)
        # 改写里冒出来、原始资料里没有的数字：待人工核对（尺寸、重量、认证这些写错是合规问题）
        changed = " ".join(([n_title] if "title" in want else []) + (n_bullets if "bullets" in want else []) + ([n_desc or ""]))
        source = " ".join([title, " ".join(bullets), str(c.get("description") or ""), str(c.get("property") or ""),
                           json.dumps(d, ensure_ascii=False, default=str)])
        after["check_numbers"] = M.new_numbers(changed, source)
        lost = [k_ for k_ in before["coverage"]["hit"] if k_ not in after["coverage"]["hit"]]
        if lost:      # 改写把原来覆盖到的高搜索量词弄丢了：算问题，不能报「通过」
            after["problems"].append("丢了原来覆盖的词：" + "、".join(lost[:4]) + (" 等" if len(lost) > 4 else ""))
        summary_rows.append([D.cell(asin), C.c_pct(before["coverage"]["rate"]),
                             C.c_pct(after["coverage"]["rate"], tone="good" if (after["coverage"]["rate"] or 0) > (before["coverage"]["rate"] or 0) else None),
                             C.c_num(before["title_len"]), C.c_num(after["title_len"], tone="bad" if after["title_len"] > M.TITLE_MAX else None),
                             D.cell("；".join(after["problems"] + ([f"待核对数字 {'、'.join(after['check_numbers'][:6])}"]
                                                                  if after["check_numbers"] else [])) or "通过",
                                    tone="bad" if after["problems"] else "warn" if after["check_numbers"] else "good")])
        blocks: List[Optional[Dict[str, Any]]] = [
            D.note(f"这个 ASIN 没改写成：{r.get('error')}", "warn") if not new else None,
            D.note("改写说明：" + str(new.get("notes"))) if new.get("notes") else None,
            D.note("改写里出现了原始资料里没有的数字：" + "、".join(after["check_numbers"])
                   + "。可能是换算（比如 2/5 英寸写成 0.4 英寸），也可能是 AI 编的 —— 上架前逐个核对。", "warn")
            if new and after["check_numbers"] else None,
        ]
        if "title" in want:
            blocks.append(D.table(["", "标题", "字符数"], [["现在", title, C.c_num(before["title_len"])],
                                                       [D.cell("改写", strong=True), n_title or "—",
                                                        C.c_num(len(n_title), tone="bad" if len(n_title) > M.TITLE_MAX else None)]],
                                  title="标题", num=[2], nowrap=[0]))
        if "bullets" in want:
            rows = []
            for i in range(max(len(bullets), len(n_bullets))):
                o = bullets[i] if i < len(bullets) else ""
                nb = n_bullets[i] if i < len(n_bullets) else ""
                rows.append([str(i + 1), D.cell(o, tone="muted"), nb, C.c_num(len(nb), tone="bad" if len(nb) > M.BULLET_MAX else None)])
            blocks.append(D.table(["#", "现在", "改写", "字符数"], rows, title="五点", num=[0, 3], sheet=f"{asin}五点"))
        if "description" in want and new.get("description"):
            blocks.append(D.md("**描述（改写）**\n\n" + str(new.get("description"))[:2000]))
        cov = after["coverage"]
        blocks.append(D.table(["关键词", "月搜索", "现在", "改写后"],
                              [[x["keyword"], C.c_num(x["search_volume"]),
                                D.cell("✓" if x["keyword"] in before["coverage"]["hit"] else "—", tone="good" if x["keyword"] in before["coverage"]["hit"] else None),
                                D.cell("✓" if x["keyword"] in cov["hit"] else "缺", tone="good" if x["keyword"] in cov["hit"] else "warn")]
                               for x in top[:12]],
                              title="高搜索量词覆盖", muted="词里每个单词都出现在标题 + 五点里算覆盖（不要求连在一起）", num=[1], sheet=f"{asin}覆盖"))
        secs.append(D.section(f"{asin}", blocks, desc=title[:120], key=f"asin-{asin}"))
        facts["商品"][asin] = {"覆盖率": [before["coverage"]["rate"], after["coverage"]["rate"]], "问题": after["problems"],
                              "原始资料里没有的数字": after["check_numbers"]}
    ctx.step("rewrite", "ok" if not rewrite_err else ("partial" if len(rewrite_err) < len(ok) else "error"), "；".join(rewrite_err)[:300])

    ctx.step("compute", "running")
    bad = sum(1 for r_ in summary_rows if r_[-1]["v"] != "通过")
    v = ({"label": "改写都过了校验", "tone": "good"} if not bad and not rewrite_err else
         {"label": f"{bad + len(rewrite_err)} 个要人工看", "tone": "warn"})
    secs.insert(0, D.section("结论", [
        D.table(["ASIN", "关键词覆盖（现在）", "改写后", "标题字符（现在）", "改写后", "校验"], summary_rows, num=[1, 2, 3, 4], nowrap=[0], sheet="汇总"),
        D.note(f"校验规则：标题 ≤{M.TITLE_MAX} 字符、每条五点 ≤{M.BULLET_MAX} 字符、五点满 5 条、描述 ≤{M.DESCRIPTION_MAX} 字符、原来覆盖到的词不能丢；"
               "改写里出现原始资料没有的数字，列为待核对；覆盖率按每个 ASIN 搜索量最大的 12 个流量词算。"
               "文案是 AI 写的，上架前人工核对参数和合规。"),
    ], key="verdict"))
    ctx.step("compute", "ok")
    doc = {"title": "Listing 改写", "kicker": f"深度分析 · {site} · {len(ok)} 个 ASIN · {STYLES[p['style']]}",
           "verdict": v, "verdict_text": "、".join(FIELD_ZH[f] for f in fields), "sections": secs}
    res = {"text": "", "provider": None, "error": None}
    src = keyword_sources.get(data_source)
    doc["sections"].append(C.declaration(src.label, spent, calls, ["改写文案由 AI 生成（JSON 输出），长度和关键词覆盖由程序校验。"],
                                         unit=src.unit))
    doc["meta"] = f"数据源 {src.label} · 站点 {site} · 约扣 {spent} {src.unit}"
    return {"doc": doc, "facts": facts, "ai": res, "calls": calls, "spent": spent}


# ── 注册 ─────────────────────────────────────────────────────────────────────

def _steps_fetch() -> List[tuple]:
    return [("fetch", "取数"), ("compute", "程序计算"), ("ai", "AI 解读")]


jobs.register(jobs.Kind(
    key="deep_keyword", label="关键词竞争", group="deep", steps=[("keyword", "取数"), ("compute", "程序计算"), ("ai", "AI 解读")],
    run=run_keyword, validate=_validate_keyword, sources=DI.KEYWORD_SOURCES,
    estimate=lambda p: DI.estimate_keyword(p.get("source") or "sorftime", bool(p.get("asin"))),
    title=lambda p: f"{p['keyword']} · {p['site']}", extra={"module": MODULE}))

jobs.register(jobs.Kind(
    key="deep_competitor", label="竞品反查", group="deep", steps=_steps_fetch(), run=run_competitor, validate=_asin_site,
    sources=DI.SOURCES, estimate=lambda p: DI.estimate_competitor(p.get("source") or "sorftime"),
    title=lambda p: f"{p['asin']} · {p['site']}", extra={"module": MODULE}))

jobs.register(jobs.Kind(
    key="deep_traffic", label="流量异动", group="deep", steps=_steps_fetch(), run=run_traffic, validate=_asin_site,
    sources=DI.DAILY_SOURCES, source_notes=DI.NO_CAP["deep_traffic"],
    estimate=lambda p: DI.estimate_daily(p.get("source") or "sorftime"),
    title=lambda p: f"{p['asin']} · {p['site']}", extra={"module": MODULE}))

jobs.register(jobs.Kind(
    key="deep_reviews", label="评论聚类", group="deep",
    steps=[("fetch", "取评论"), ("tag", "AI 打主题标签"), ("compute", "程序计数"), ("ai", "AI 写改法")],
    run=run_reviews, validate=_asin_site,
    source_note="要评论原文，只有 Sorftime 给（Helium 10 只有评价主题汇总、西柚没有评论，数不出差评主题占比）",
    estimate=lambda _p: fetch.cost_of(["product_detail", "product_reviews", "product_reviews", "product_customers_say"]),
    title=lambda p: f"{p['asin']} · {p['site']}", extra={"module": MODULE}))

jobs.register(jobs.Kind(
    key="deep_listing", label="Listing 改写", group="deep",
    steps=[("fetch", "取 Listing 和流量词"), ("rewrite", "AI 改写"), ("compute", "程序校验")],
    run=run_listing, validate=_validate_listing, sources=DI.SOURCES,
    estimate=lambda p: DI.estimate_listing(p.get("source") or "sorftime", len(p.get("asins") or [])),
    title=lambda p: f"{'、'.join(p['asins'][:3])}{' 等' if len(p['asins']) > 3 else ''} · {p['site']}", extra={"module": MODULE}))
