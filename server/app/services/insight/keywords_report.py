"""关键词策略的报告：把 keywords.build_plan 的结果 + 产品画像渲染成统一文档（网页 / Excel / Markdown 同一份）。

只负责「怎么写出来」，不做任何判断 —— 分组、否定、出价都在 keywords / keyword_fit 里定好了。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app.services.insight import common as C, doc as D
from app.services.insight.keyword_fit import VERDICT_ZH
from app.services.insight.keyword_spec import BROAD_BID_FACTOR, GROUPS, ROLE_SUFFIX, STAGE_ZH, role_of


def _src_short(sources: Sequence[str]) -> str:
    """来源一栏：主数据源的几步只写是哪一步（「本品流量词」），附加来源写全名；一行放得下（Excel 里也一样）。"""
    return " · ".join(ROLE_SUFFIX.get(role_of(x), x) for x in sources[:4])


def _sqrt_share(v: Optional[float], top: float) -> Optional[float]:
    """搜索量条长：按平方根缩放 —— 主词 30 万、长尾几百，线性画长尾全是 0 长度。"""
    if not v or not top:
        return None
    return (v / top) ** 0.5


def _campaign(kw: str, group_zh: str) -> str:
    return f"SP-{kw[:40]}-{group_zh}"


def bid_shown(r: Dict[str, Any], group: str) -> Optional[float]:
    """表里和批量表里**同一个**出价：超可承受线的词按可承受线出（广泛 × 0.8），不再一边写「—」一边给数。"""
    if r.get("over_cap") and r.get("cap"):
        return round(r["cap"] * (BROAD_BID_FACTOR if group == "broad" else 1), 2)
    return r.get("suggest")


def _needed_acos(plan: Dict[str, Any], kw: str, price: Optional[float]) -> Optional[float]:
    """按推荐出价投主词、要让 ACoS 不超标，目标 ACoS 得放到多少：推荐出价 ÷（售价 × 主词转化率）。"""
    main = next((r for rows in plan["groups"].values() for r in rows if r["keyword"] == kw), None)
    if not main or not price or not main.get("bid") or not main.get("conversion"):
        return None
    return round(main["bid"] / (price * main["conversion"] / 100) * 100, 1)


def _profile_section(prof: Dict[str, Any], themes: Sequence[Dict[str, Any]], listing: Dict[str, Any],
                     bench: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    profile = prof.get("profile")
    if profile is None:
        return D.section("产品画像", [D.note(
            "没有产品信息：种子词模式下没有 Listing 可读，这份策略**没有按产品属性筛过词**（有 wifi / cellular 这类功能差异的品类尤其要小心）。"
            "在「产品规格」里贴上标题和五点再生成一次，会按产品属性挡掉不该投的词。", "warn")], key="profile")
    blocks: List[Optional[Dict[str, Any]]] = []
    if not prof.get("ai"):
        blocks.append(D.note(f"AI 没读成产品（{(prof.get('error') or '')[:160]}）：下面只有原文里明说没有的功能，"
                             "同类常见但 Listing 没提的功能（比如没写 cellular）没判出来，上线前请人工过一遍关键词。", "bad"))
    if bench is not None and not bench.get("content_ok"):
        blocks.append(D.note(f"没拿到五点和描述（{(bench.get('content_error') or '数据源没回')[:120]}），只读了标题。", "warn"))
    lacks = profile.get("lacks") or []
    if lacks:
        blocks.append(D.table(["没有的功能", "依据", "买家搜它时的说法", "为什么要否"],
                              [[D.cell(x["feature"], strong=True),
                                D.cell(("Listing 明说没有：" if x["basis"] == "explicit" else "") + x["evidence"],
                                       tone="bad" if x["basis"] == "explicit" else "warn"),
                                " / ".join(x["terms"][:6]), D.cell(x.get("why") or "", tone="muted")] for x in lacks],
                              title="没有的功能（投这些词 = 白花钱）", sheet="没有的功能"))
    if profile.get("specs") or profile.get("has"):
        rows = [[s["name"], s["value"], D.cell(s["evidence"][:140], tone="muted")] for s in profile.get("specs") or []]
        rows += [[h["feature"], "有", D.cell((h.get("evidence") or "")[:140], tone="muted")] for h in profile.get("has") or []]
        blocks.append(D.table(["规格 / 功能", "值", "原文出处"], rows, title="规格和功能", sheet="产品规格"))
    who = [f"{a['who']}" + ("（推断）" if a.get("source") == "inferred" else "") for a in profile.get("audiences") or []]
    scene = [f"{s['scene']}" + ("（推断）" if s.get("source") == "inferred" else "") for s in profile.get("scenarios") or []]
    if who or scene:
        blocks.append(D.stats([D.stat("卖给谁", "、".join(who[:5]) or "—"), D.stat("用在哪", "、".join(scene[:6]) or "—")], cols=2))
    others = profile.get("other_products") or []
    if others:
        blocks.append(D.table(["容易混的别的产品", "搜索说法", "处理"],
                              [[o["type"], " / ".join(o["terms"][:5]),
                                D.cell("Listing 也写了这个用途：只观察、不否" if o.get("listing_mentions") else "进否定", tone="muted")]
                               for o in others], sheet="混搜产品"))
    if themes:
        blocks.append(D.table(["买家评价主题", "提及", "好评", "差评"],
                              [[t["theme"], C.c_num(t["mention"]), C.c_num(t["positive"]), C.c_num(t["negative"], tone="bad" if (t["negative"] or 0) > (t["positive"] or 0) else None)]
                               for t in themes[:10]], num=[1, 2, 3], title="买家评价（亚马逊 Customers say）", sheet="买家评价"))
    if prof.get("problems"):
        blocks.append(D.note("AI 的这些说法在原文里找不到出处或和原文矛盾，已丢弃：" + "；".join(prof["problems"][:6]), "muted"))
    return D.section("产品画像", blocks, desc="先读懂产品再挑词：每条都核对过 Listing 原文", key="profile")


def _fit_section(plan: Dict[str, Any], fit_info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rej, disputed = plan.get("rejected") or [], plan.get("disputed") or []
    if not rej and not disputed and not fit_info.get("total"):
        return None
    blocks: List[Optional[Dict[str, Any]]] = []
    if fit_info.get("errors"):
        blocks.append(D.note(f"有 {len(fit_info['errors'])} 批词 AI 没回（{fit_info['errors'][0][:120]}）：这些词只过了程序那道关。", "warn"))
    if rej:
        blocks.append(D.table(["不该投的词", "月搜索", "判定", "理由", "谁判的"],
                              [[r["keyword"], C.c_num(r.get("volume")), D.cell(VERDICT_ZH.get(r["verdict"], r["verdict"]), tone="bad"),
                                D.cell(r.get("reason") or "", tone="muted"), D.cell(r.get("by") or "", tone="muted")] for r in rej[:80]],
                              num=[1], sheet="不该投的词"))
    if disputed:
        blocks.append(D.note("下面这些词判成不该投，但它是主词 / 产品叫法 / 店里出过单的词，**没有否定**，请人工看一眼：" +
                             "；".join(f"{d['keyword']}（{d['reason']}；{d['keep']}）" for d in disputed[:8]), "warn"))
    return D.section("逐词核对", blocks,
                     desc=f"候选词逐个对照产品画像：程序挡属性冲突，AI 复核 {fit_info.get('reviewed', 0)} 个词", key="fit")


def render(p: Dict[str, Any], kw: str, site: str, cur: str, pos: Dict[str, Any], plan: Dict[str, Any],
           extra_results: List[Dict[str, Any]], st: Dict[str, Any], rivals: Sequence[str], *,
           prof: Optional[Dict[str, Any]] = None, fit_info: Optional[Dict[str, Any]] = None,
           themes: Sequence[Dict[str, Any]] = (), listing: Optional[Dict[str, Any]] = None,
           bench: Optional[Dict[str, Any]] = None) -> tuple:
    prof = prof or {"profile": None, "ai": False}
    fit_info = fit_info or {}
    G = plan["groups"]
    stage_zh = STAGE_ZH[pos["stage"]]
    secs: List[Dict[str, Any]] = []
    counts = {g: len(G[g]) for g, *_ in GROUPS}
    over = sum(1 for g, *_ in GROUPS for r in G[g] if r.get("over_cap"))
    price = p.get("price") or pos.get("price")
    need = _needed_acos(plan, kw, price) if p.get("target_acos") else None
    profile = prof.get("profile")
    checked = profile is not None and prof.get("ai")
    verdict = {"label": f"{stage_zh} · {plan['total']} 个词", "tone": "brand" if checked else "warn"}
    strategy = {
        "challenger": "评论和排名还拼不过首页：精准大词少放、出价压线，预算主要给词组和长尾，先拿便宜的单攒评论和权重。",
        "chaser": "已经够得上首页：精准词正常投，词组放量，长尾继续找新词，重点盯住首页覆盖的竞品词。",
        "leader": "已经是头部：精准核心和品牌词守住位置，词组和长尾只保留出过单的，预算向利润高的词集中。",
    }[pos["stage"]]
    lacks = [x["feature"] for x in (profile or {}).get("lacks") or []]
    n_conflict = sum(1 for r in plan.get("rejected") or [] if r["verdict"] == "conflict")
    secs.append(D.section("结论", [
        D.stats([
            D.stat("主关键词", kw, "ASIN 模式取它自然位在首页、搜索量最大的词" if p["mode"] == "asin" else "你给的种子词"),
            D.stat("阶段", stage_zh, pos["stage_why"]),
            D.stat("价格段", pos["price_label"].split("（")[0], pos["price_label"][len(pos["price_label"].split("（")[0]):].strip("（）") or "没有售价"),
            D.stat("关键词", f"{plan['total']} 个", f"从 {plan['pool_size']} 个候选里选出；否定 {len(plan['negatives'])} 个"),
        ]),
        D.note(f"产品没有 {'、'.join(lacks[:5])}：含这些功能的 {n_conflict} 个词已挡掉并进了否定词。", "brand") if lacks and n_conflict else None,
        D.note("这份策略没有按产品属性逐词核对过（见「产品画像」），上线前请人工过一遍关键词。", "bad") if not checked else None,
        D.stats([D.stat("领星店铺搜索词", "未使用" if st.get("error") else "仅供复核", st["notice"], "warn")],
                cols=1) if st.get("notice") else None,
        D.note(f"打法：{strategy}", "brand"),
        D.note(f"按售价 {C.amt(price, cur)}、目标 ACoS {p.get('target_acos'):g}% 算，{over} 个词的推荐出价超过可承受线 1.5 倍。"
               f"表里和批量表里这些词都按可承受线出价，位置会靠后"
               + (f"；主词「{kw}」按推荐出价投，目标 ACoS 要放到约 {need:g}% 才付得起" if need else "")
               + "。想冲排名就短期放宽 ACoS，或先把售价 / 转化率做上去。", "warn")
        if over else None,
        D.table(["分组", "匹配方式", "词数", "用途"],
                [[zh, match, D.cell(str(counts[g]), counts[g]), D.cell(use, tone="muted")] for g, zh, match, use in GROUPS if counts[g]]
                + [["竞品 ASIN 定投", "商品定投", D.cell(str(len(plan["asin_targets"])), len(plan["asin_targets"])),
                    D.cell("首页竞品详情页里截流，优先打价格或评分不如你的", tone="muted")],
                   ["否定词", "否定精准 / 词组", D.cell(str(len(plan["negatives"])), len(plan["negatives"])),
                    D.cell("开广告当天就加上，挡掉无效点击", tone="muted")]],
                num=[2], sheet="分组概览"),
    ], key="verdict"))

    if st.get("review"):
        secs.append(D.section("领星店铺搜索词复核", [
            D.table(["搜索词", "点击", "归因订单", "花费", "归因销售额", "币种"],
                    [[r["query"], r["clicks"], r["orders"], r["cost"], r["sales"], st["currency"]]
                     for r in st["review"]], num=[1, 2, 3, 4], sheet="店铺搜索词复核")
        ], key="store_terms", desc=st["notice"]))

    if listing is not None or profile is not None:
        secs.append(_profile_section(prof, themes, listing or {}, bench))
    fs = _fit_section(plan, fit_info)
    if fs:
        secs.append(fs)

    def kw_table(rows: List[Dict[str, Any]], sheet: str, group: str) -> Dict[str, Any]:
        """页面上 5 列：词（下一行是主题和来源）/ 月搜索 / 相关度 / 竞品首页 / 出价（下一行是推荐价）。
        推荐出价、出价依据、主题、来源单独成列只进 Excel 和 Markdown（hide），方便筛选和再算。"""
        top = max((r["volume"] or 0 for r in rows), default=0)
        out = []
        for r in rows:
            shown = bid_shown(r, group)
            rule = ("压到可承受线，位置会靠后（" + r["bid_rule"] + "）") if r.get("over_cap") else r["bid_rule"]
            src = _src_short(r["sources"])
            sub = " · ".join(x for x in (r.get("theme") or "", src) if x)
            differs = r["bid"] is not None and shown is not None and round(r["bid"], 2) != round(shown, 2)
            n_cover = len(r["rivals_p1"])
            out.append([
                D.cell(r["keyword"] + (" ✓" if r.get("verified") else ""), strong=bool(r.get("verified")), sub=sub),
                D.cell(C.c_num(r["volume"])["v"], r["volume"], bar=_sqrt_share(r["volume"], top)),
                D.cell(f"{r['rel']:.2f}", r["rel"], bar=r["rel"]),
                D.cell(f"{n_cover}/{len(rivals)}", n_cover, bar=n_cover / len(rivals)) if rivals else D.cell("—"),
                D.cell(C.c_amt(shown, cur)["v"], shown, tone="warn" if r.get("over_cap") else None,
                       strong=shown is not None,
                       sub=(f"推荐 {C.c_amt(r['bid'], cur)['v']}" if differs else ""), tip=rule),
                C.c_amt(r["bid"], cur),
                D.cell(rule, tone="muted"),
                D.cell(r.get("theme") or "", tone="muted"),
                D.cell(src, tone="muted")])
        return D.table(["关键词", "月搜索", "相关度", "竞品首页", "出价", "推荐出价", "出价依据", "主题", "来源"],
                       out, num=[1, 2, 3, 4, 5], nowrap=[6], hide=[5, 6, 7, 8], sheet=sheet)

    for g, zh, match, use in GROUPS:
        if G[g]:
            secs.append(D.section(f"{zh}（{match}）", [
                D.note("✓ = 店铺真实数据里已经出过 ≥3 单的词，排在最前。", "good") if any(r.get("verified") for r in G[g]) else None,
                kw_table(G[g], zh, g)], desc=use, key=f"g_{g}"))

    if plan["asin_targets"]:
        secs.append(D.section("竞品 ASIN 定投", [
            D.table(["商品", "价格", "月销", "评分", "评论", "为什么打它"],
                    [[C.c_product(r["title"], r["asin"], site), C.c_amt(r["price"], cur), C.c_num(r["units"]),
                      C.c_num(r["rating"], 1), C.c_num(r["reviews"]),
                      D.cell(r["why"] or "体量大，先观察", tone="good" if r["attack"] else "muted")] for r in plan["asin_targets"]],
                    num=[1, 2, 3, 4], sheet="ASIN定投"),
        ], desc="首页自然位里的竞品（不含你自己）；价格比你贵或评分比你低的排前面", key="asins"))

    if plan["negatives"]:
        secs.append(D.section("否定词", [
            D.note("「否定词组」会挡掉所有含它的搜索；会误伤要投的词时（比如要投 non cellular trail camera，就不能否定词组 cellular），"
                   "改成把冲突的词逐个否定精准。"),
            D.table(["否定词", "匹配", "原因", "依据"],
                    [[n["keyword"], n["match"], D.cell(n["reason"], tone="bad" if ("真实" in n["reason"] or "冲突" in n["reason"]) else "warn"),
                      D.cell(n["evidence"], tone="muted")] for n in plan["negatives"]], sheet="否定词"),
        ], key="neg"))

    if plan.get("adjacent"):
        secs.append(D.section("没放进分组、也不否定的词", [
            D.note("三类：不含主词但本品或竞品确实从它拿到流量的相邻类目词；在找配件的词；AI 拿不准的词。"
                   "自动广告会覆盖到它们，跑出单再收进手动组；现在否掉会误伤。"),
            D.table(["关键词", "月搜索", "为什么不否定"],
                    [[r["keyword"], C.c_num(r["volume"]), D.cell(r["why"], tone="muted")] for r in plan["adjacent"]],
                    num=[1], sheet="相邻类目词"),
        ], key="adjacent"))

    bulk = []
    for g, zh, match, _use in GROUPS:
        for r in G[g]:
            shown = bid_shown(r, g)
            note = ("按可承受线出价，低于推荐出价，位置会靠后" if r.get("over_cap") and r.get("cap")
                    else "" if shown is not None else "数据源没给出价：用后台建议竞价起步")
            if shown is None and r.get("bid") is not None and r.get("bid_rule") == "缺转化率":
                note = f"参考 PPC {C.money(r['bid'], cur)}。缺少点击转化率，无法按目标 ACOS 核算，请手动定价。"
            bulk.append([_campaign(kw, zh), zh, match, r["keyword"], C.c_amt(shown, cur),
                         D.cell(note, tone="warn" if r.get("over_cap") else "muted")])
    for t in plan["asin_targets"]:
        bulk.append([_campaign(kw, "ASIN定投"), "ASIN定投", "商品定投", f'asin="{t["asin"]}"', "", ""])
    for n in plan["negatives"]:
        bulk.append([_campaign(kw, "全部活动"), "全部广告组", n["match"], n["keyword"], "", ""])
    secs.append(D.section("广告批量表", [
        D.note("导出 Excel 后这一页就是批量上传要的几列。按「售价 × 转化率 × 目标 ACoS」算过的词，出价不会超过可承受线。"),
        D.table(["广告活动", "广告组", "匹配方式", "关键词 / 定投", f"出价（{cur}）", "备注"], bulk, num=[4], sheet="广告批量表"),
    ], key="bulk"))

    if extra_results:
        secs.append(D.section("数据来源", [
            D.table(["来源", "取到的词", "说明"],
                    [[r["label"], D.cell(str(len(r["rows"])), len(r["rows"])), D.cell(r["error"] or "", tone="muted")] for r in extra_results],
                    num=[1], sheet="数据来源"),
        ], key="sources"))

    doc = {"title": f"关键词策略：{kw}",
           "kicker": f"{'ASIN ' + p['query'] + ' · ' if p['mode'] == 'asin' else ''}{site} · {stage_zh} · {pos['price_label'].split('（')[0]}",
           "verdict": verdict, "verdict_text": strategy, "sections": [s for s in secs if s]}
    facts = {
        "主关键词": kw, "站点": site, "阶段": stage_zh, "阶段依据": pos["stage_why"], "价格段": pos["price_label"],
        "打法": strategy, "候选词数": plan["pool_size"], "入选词数": plan["total"],
        "产品画像": None if profile is None else {
            "品类": profile.get("product_type"),
            "规格": [f"{s['name']}: {s['value']}" for s in profile.get("specs") or []][:12],
            "有的功能": [h["feature"] for h in profile.get("has") or []][:12],
            "没有的功能": [f"{x['feature']}（{'明说没有' if x['basis'] == 'explicit' else 'Listing 没提'}）" for x in profile.get("lacks") or []],
            "人群": [a["who"] for a in profile.get("audiences") or []], "场景": [s["scene"] for s in profile.get("scenarios") or []],
            "经过 AI 核对": bool(prof.get("ai"))},
        "分组": {zh: [f"{r['keyword']}（月搜索 {C.n0(r['volume'])}，建议出价 {C.amt(bid_shown(r, g), cur)}"
                      + (f"，主题 {r['theme']}" if r.get("theme") else "") + "）" for r in G[g][:12]]
               for g, zh, *_ in GROUPS if G[g]},
        "分组词数": {zh: counts[g] for g, zh, *_ in GROUPS},
        "判为不该投的词": [f"{r['keyword']}（{VERDICT_ZH.get(r['verdict'], r['verdict'])}：{r.get('reason') or ''}）"
                     for r in (plan.get("rejected") or [])[:15]],
        "ASIN定投": [f"{t['asin']}（{t['why'] or '观察'}）" for t in plan["asin_targets"][:8]],
        "否定词": [f"{n['keyword']}（{n['match']}：{n['reason']}）" for n in plan["negatives"][:20]],
        "没放进分组也不否定": [r["keyword"] for r in (plan.get("adjacent") or [])[:10]],
        "领星真实数据天数": st.get("days") or 0,
        **({"领星搜索词核对": st["notice"]} if st.get("notice") else {}),
        "附加数据源": {r["label"]: len(r["rows"]) for r in extra_results},
        "出价规则": ("按售价 × 转化率 × 目标 ACoS 压线" if p.get("price") and p.get("target_acos") else "数据源推荐出价") +
                f"；广泛组 × {BROAD_BID_FACTOR:g}",
        "推荐出价超过可承受线的词数": over,
        "按推荐出价投主词需要的目标ACoS": need,
    }
    return facts, doc
