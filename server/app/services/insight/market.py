"""市场调研（Sorftime）：关键词模式、ASIN 模式。数字全部由程序算，AI 只写解读。

老的市场调研把原始数据整包丢给模型，表格和数字由模型自己算，出过价格区间占比合计 104%、
把「没数据」(-1) 当 0 写成「淡季搜索量归零」这类错。这里每个数都有出处和规则。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from app.services.insight import ai, common as C, doc as D, fetch, jobs, metrics as M
from app.services.selection import parse as SP
from app.services.selection import sop

SOURCE = "Sorftime"

# ── 关键词模式 ───────────────────────────────────────────────────────────────

KW_CALLS = ["keyword_detail", "keyword_trend", "keyword_extends", "keyword_search_results",
            "category_search_from_product_name", "similar_product_feature", "potential_product",
            "category_report", "category_products"]


def _validate_kw(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {"keyword": C.keyword(p.get("keyword") or p.get("query")), "site": C.site(p.get("site") or p.get("marketplace"))}
    out["cross_sources"] = [str(x) for x in (p.get("cross_sources") or []) if str(x).strip()][:4]
    return out


async def _cross(ctx: jobs.Ctx, mode: str, query: str, site: str, extra: List[str]) -> Optional[Dict[str, Any]]:
    """交叉验证：和老的市场调研同一套（cross_source），主数据源固定 Sorftime。"""
    if not extra:
        return None
    from app.services import cross_source
    from app.services.report_sources import cross_list
    ids = cross_list("sorftime", extra, mode, surface="market")
    if not ids:
        ctx.warn("交叉验证：能比对的数据源不足两家，这次没做")
        return None
    try:
        snaps = await cross_source.collect(ids, mode, query, site)
        return cross_source.compare(snaps, mode)
    except Exception as exc:  # noqa: BLE001 — 交叉验证失败不影响主报告
        ctx.warn(f"交叉验证没做成：{str(exc)[:160]}")
        return None


async def run_keyword(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    kw, site = p["keyword"], p["site"]
    cur = C.currency(site)
    ksite = {"keyword": kw, "keyword_support_site": site}
    # 交叉验证和主取数并行（各家各取各的，互不等）
    cross_task = asyncio.create_task(_cross(ctx, "keyword", kw, site, p.get("cross_sources") or []))
    try:
        fetched = await _fetch_keyword(ctx, kw, site, ksite)
    except BaseException:
        cross_task.cancel()
        raise
    *data, calls, spent = fetched
    cross = await cross_task
    return await _finish_keyword(ctx, kw, site, cur, tuple(data), calls, spent, cross)


async def _fetch_keyword(ctx: jobs.Ctx, kw: str, site: str, ksite: Dict[str, Any]) -> tuple:
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("keyword", "running")
        (detail, e1), (trend, e2), (ext, e3), (serp, e4) = await s.many([
            ("keyword_detail", ksite), ("keyword_trend", ksite), ("keyword_extends", ksite),
            ("keyword_search_results", ksite)])
        ctx.step("keyword", "ok" if not (e1 or e2) else "partial" if detail or trend else "error",
                 "；".join(x for x in (e1, e2, e3, e4) if x)[:300])
        if not detail and not serp:
            raise RuntimeError(s.unreachable(e1, e4) or f"Sorftime 没有这个词的数据（{(e1 or e4 or '未返回数据')[:160]}）。"
                               "关键词详情只支持 ABA 词，换一个更常见的说法试试。")

        ctx.step("category", "running")
        (cats, e5), (feat, e6), (pot, e7) = await s.many([
            ("category_search_from_product_name", {"product_name": kw, "amz_site": site}),
            ("similar_product_feature", {"product_name": kw, "amz_site": site}),
            ("potential_product", {"search_name": kw, "amz_site": site})])
        cat_rows = fetch.lst(cats)
        node = fetch.text(cat_rows[0].get("node_id")) if cat_rows else ""
        cat_name = fetch.text(cat_rows[0].get("category_name")) if cat_rows else ""
        report = prods = None
        e8 = e9 = None
        if node:
            (report, e8), (prods, e9) = await s.many([
                ("category_report", {"node_id": node, "amz_site": site}),
                ("category_products", {"node_id": node, "amz_site": site})])
        ctx.step("category", "ok" if report and prods else "partial" if node else "nodata",
                 "；".join(x for x in (e5, e6, e7, e8, e9) if x)[:300] or (f"类目 {cat_name}（{node}）" if node else "没找到对应类目"))
        return (detail, trend, ext, serp, cat_rows, report, prods, feat, pot, node, cat_name,
                list(s.calls), s.spent())


async def _finish_keyword(ctx: jobs.Ctx, kw: str, site: str, cur: str, data: tuple,
                          calls: List[Dict[str, Any]], spent: int, cross: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ctx.step("compute", "running")
    facts, doc = _build_keyword(kw, site, cur, *data)
    if cross:
        facts["交叉验证"] = [f"{r['label']}：{r['level']}" for r in cross.get("rows") or [] if r["level"] != "none"]
    ctx.step("compute", "ok")

    ctx.step("ai", "running")
    res = await ai.interpret(
        "你是亚马逊市场分析师，给运营负责人写一份关键词市场调研的解读。",
        "## 一句话结论\n（必须与程序结论一致）\n## 机会在哪\n（2~4 条：价格带空档、增长的长尾词、卖点溢价、评论门槛低的位置，每条带依据数字）\n"
        "## 主要风险\n## 下一步\n（编号列表：要补哪些数据、先测什么）",
        facts)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    _insert_ai(doc, res)
    if cross:
        from app.services import cross_source
        doc["sections"].insert(len(doc["sections"]), _cross_section(cross_source, cross))
    doc["sections"].append(C.declaration(SOURCE, spent, calls))
    doc["meta"] = f"数据源 {SOURCE} · 站点 {site} · 约扣 {spent} 点" + (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "cross": cross, "calls": calls, "spent": spent}


def _cross_section(cross_source: Any, cross: Dict[str, Any]) -> Dict[str, Any]:
    """交叉验证表（同一套比对逻辑）放进文档结构。"""
    tone = {"agree": "good", "differ": "warn", "diverge": "bad"}
    rows = []
    for row in cross.get("rows") or []:
        if row["level"] == "none":
            continue
        verdict = cross_source.LEVEL_ZH[row["level"]]
        gap = cross_source._gap_text(row)
        rows.append([row["label"]] + [cross_source._fmt(row["values"].get(x["id"]), row["key"]) for x in cross["sources"]]
                    + [D.cell(verdict + (f"（{gap}）" if gap else ""), tone=tone.get(row["level"]))])
    fails = [f"{x['label']} 没取到：{str(x['error'])[:120]}" for x in cross["sources"] if x.get("error")]
    return D.section("交叉验证", [
        D.table(["指标"] + [x["label"] for x in cross["sources"]] + ["一致性"], rows,
                num=list(range(1, len(cross["sources"]) + 1)), sheet="交叉验证"),
        D.items(fails + ["各家统计口径和更新时间不同，10% 以内的出入属正常。"]),
    ], desc=f"同一组核心指标，{len(cross['sources'])} 家数据源各取一遍，程序直接比对（不经过 AI）", key="cross")


def _insert_ai(doc: Dict[str, Any], res: Dict[str, Any], after_key: str = "verdict") -> None:
    sec = D.section("AI 解读", [D.md(res["text"])] if res.get("text") else
                    [D.note(f"这次没写成：{res.get('error') or '未知原因'}。下面的数据和结论不受影响。")],
                    desc="只引用本报告里程序算好的数" if res.get("text") else "", key="ai")
    idx = next((i + 1 for i, s in enumerate(doc["sections"]) if s.get("key") == after_key), 0)
    doc["sections"].insert(idx, sec)


def _build_keyword(kw: str, site: str, cur: str, detail: Any, trend: Any, ext: Any, serp: Any,
                   cat_rows: List[Dict[str, Any]], report: Any, prods: Any, feat: Any, pot: Any,
                   node: str, cat_name: str) -> tuple:
    d = fetch.rec(detail)
    sv = fetch.val(d.get("monthly_search_volume"))
    stats_ = d.get("search_result_product_stats") if isinstance(d.get("search_result_product_stats"), dict) else {}
    st = {k: fetch.val(v) for k, v in stats_.items()}
    series = fetch.series(fetch.rec(trend).get("search_volume_trend"))
    last24 = M.last_n(series, 24)
    season = sop.seasonality(series)
    src_peak = fetch.text(d.get("peak_season"))
    # 旺季以程序按 3 年同月平均算的为准；序列不够 12 个月时才退回数据源的标注
    peaks = season.get("peaks") if season.get("ratio") is not None else M.month_list(src_peak)
    yoy3 = M.yoy_months(series, 3)
    g3, g6, g12 = (fetch.val(d.get(f"search_volume_growth_rate_{k}")) for k in ("3m", "6m", "12m"))
    cpc, acos = fetch.val(d.get("cpc")), fetch.val(d.get("theoretical_acos_90d"))
    conv = M.click_conversion(d.get("sales_volume_90d"), d.get("click_90d"))
    cpo = fetch.val(d.get("cpo"))
    serp_rows = M.search_rows(serp)
    thr = M.review_threshold(serp_rows)
    ext_rows = M.extend_rows(ext)
    cr = SP.category_report(report) if report else {}
    products = SP.products(prods) if prods else []
    bands = sop.price_bands(products)
    main = max(bands, key=lambda b: b.get("share") or 0) if bands else None
    fresh = M.new_listings(products)
    feats = M.feature_rows(feat)
    pots = SP.products(pot) if pot else []
    top3 = M.top3_asins(d.get("top3_asin"))
    avg_price = st.get("avg_price") if st.get("avg_price") is not None else cr.get("avg_price")

    signals = [
        M.demand_signal(sv),
        M.trend_signal(yoy3),
        M.competition_signal(st.get("top3_listing_sales_volume_share"), st.get("amazon_sales_volume_share"),
                             st.get("top3_brand_sales_volume_share")),
        M.threshold_signal(st.get("avg_ratings"), thr["min_top"]),
        M.ad_cost_signal(acos, cpc, avg_price),
    ]
    v = M.verdict(signals)

    secs: List[Dict[str, Any]] = []
    secs.append(D.section("结论", [
        D.stats([D.stat(s["label"], s["value"], s["rule"], s["tone"]) for s in signals], cols=5),
        D.note(f"程序结论：{v['label']}（{v['text']}）。规则：{v['rule']}。", v["tone"]),
    ], desc="五个信号灯，每个都写了规则；结论按红绿灯个数机械判定", key="verdict"))

    years = M.year_pairs(d.get("search_volume_yearly"))
    secs.append(D.section("关键词核心指标", [
        D.stats([
            D.stat("月搜索量", C.n0(sv), f"周排名 {C.n0(fetch.val(d.get('weekly_search_rank')))}"),
            D.stat("点击转化率（90 天）", C.p1(conv), "90 天成交 ÷ 90 天点击；仅美国站有"),
            D.stat("CPC", C.money(cpc, cur), f"区间 {fetch.text(d.get('cpc_range')) or '—'}"),
            D.stat("每单广告成本", C.money(cpo, cur), f"理论 ACoS {C.p1(acos)}；仅美国站有"),
        ]),
        D.stats([
            D.stat("最新月比 2 个月前", C.p1(g3, True), "数据源叫「3 / 6 / 12 个月复合增长率」，实测是最新一个月和 2 / 5 / 11 个月前那一个月相比（单月对单月，受季节影响大）；看趋势请看「近 3 个月同比」", C.tone_signed(g3)),
            D.stat("最新月比 5 个月前", C.p1(g6, True), tone=C.tone_signed(g6)),
            D.stat("最新月比 11 个月前", C.p1(g12, True), tone=C.tone_signed(g12)),
            D.stat("Top3 商品点击 / 转化份额", f"{C.p1(fetch.num(d.get('share_click_rate')))} / {C.p1(fetch.num(d.get('share_conversion_rate')))}",
                   "点击和成交集中在前 3 个商品的程度"),
        ]),
        D.table(["ASIN", "点击份额", "转化份额"], [[D.cell(t["asin"], href=f"https://www.{C.DOMAIN.get(site, 'amazon.com')}/dp/{t['asin']}"),
                                                C.c_pct(t["click_share"]), C.c_pct(t["conversion_share"])] for t in top3],
                title="点击最多的 3 个商品", num=[1, 2], nowrap=[0]) if top3 else None,
        D.table(["年份", "年搜索量"], [[y, C.c_num(n)] for y, n in years], title="年度搜索量",
                muted="当年为截至目前的累计", num=[1]) if years else None,
    ], desc=f"「{kw}」" + (f"（{fetch.text(d.get('keyword_cn_name'))}）" if d.get("keyword_cn_name") else "")
       + (f" · 词类型 {fetch.text(d.get('keyword_category'))}" if d.get("keyword_category") else ""), key="kw"))

    secs.append(D.section("搜索趋势", [
        D.stats([
            D.stat("近 3 个月同比", C.p1(yoy3, True), "最近 3 个月合计 vs 去年同期", C.tone_signed(yoy3)),
            D.stat("季节性峰谷比", "—" if season.get("ratio") is None else f"{season['ratio']:.1f} 倍",
                   season.get("reason") or "≥3 倍算强季节"),
            D.stat("旺季", "、".join(C.MONTH[m] for m in peaks) or ("—" if season.get("ratio") is None else "无明显旺季"),
                   ("近 3 年同月平均 ≥ 全年均值 1.3 倍" + (f"；数据源标注 {src_peak}" if src_peak else ""))
                   if season.get("ratio") is not None else
                   ("程序没判（见左）；这是数据源的标注" if peaks else "程序没判（见左）")),
            D.stat("淡季", "、".join(C.MONTH[m] for m in season.get("troughs") or []) or "—"),
        ]),
        D.columns(last24, title="月搜索量（近 24 个月）", highlight=peaks) if len(last24) > 1 else
        D.note("趋势数据不够，画不出走势。"),
    ], desc="缺的月份是数据源没给（-1），不当 0 画", key="trend"))

    serp_table = D.table(
        ["#", "商品", "品牌", "价格", "月销", "占这 20 个的销量", "评分", "评论"],
        [[r["rank"], C.c_product(r["title"], r["asin"], site), r["brand"], C.c_amt(r["price"], cur), C.c_num(r["units"]),
          C.c_pct(r["share"]), C.c_num(r["rating"], 1), C.c_num(r["reviews"])] for r in serp_rows],
        title="自然位搜索结果（第 1 页前 20）", num=[0, 3, 4, 5, 6, 7], sheet="搜索结果")
    brands = M.brand_shares(serp_rows)
    secs.append(D.section("首页格局", [
        D.stats([
            D.stat("首页月销量", C.n0(st.get("sales_volume_of_month")), f"月销售额 {C.money(st.get('sales_of_month'), cur, 0)}"),
            D.stat("品牌数 / 卖家数", f"{C.n0(st.get('brand_count'))} / {C.n0(st.get('seller_count'))}"),
            D.stat("均价", C.money(st.get("avg_price"), cur), f"均分 {C.n1(st.get('avg_rating'))}"),
            D.stat("平均评论数", C.n0(st.get("avg_ratings")), f"无评论商品 {C.n0(st.get('no_rating_product_count'))} 个"),
        ]),
        D.table(["指标", "商品数占比", "销量占比"], [
            ["新品", C.c_pct(st.get("new_product_quantity_share")), C.c_pct(st.get("new_product_sales_volume_share"))],
            ["亚马逊自营", C.c_pct(st.get("amazon_product_quantity_share")),
             C.c_pct(st.get("amazon_sales_volume_share"), tone="bad" if (st.get("amazon_sales_volume_share") or 0) >= 50 else None)],
            ["FBM（自发货）", C.c_pct(st.get("fbm_product_quantity_share")), C.c_pct(st.get("fbm_sales_volume_share"))],
            ["Top3 商品", "—", C.c_pct(st.get("top3_listing_sales_volume_share"))],
            ["Top3 品牌", "—", C.c_pct(st.get("top3_brand_sales_volume_share"))],
            ["Top3 卖家", "—", C.c_pct(st.get("top3_seller_sales_volume_share"))],
        ], title="首页构成", num=[1, 2], sheet="首页构成") if st else D.note("数据源没给首页统计。"),
        D.two([D.bars([{"label": b["name"], "value": b["share"] or 0, "text": C.p1(b["share"])} for b in brands],
                      title="前 20 名里各品牌的销量占比")] if brands else [],
              [D.stats([
                  D.stat("前 10 名评论最少", C.n0(thr["min_top"]), "进首页前 10 至少要多少评论"),
                  D.stat("前 10 名评论中位数", C.n0(thr["median_top"])),
                  D.stat("评论 <300 的商品", f"{thr['low_count']} 个", f"拿走前 20 名销量的 {C.p1(thr['low_share'])}"),
              ], cols=1)]) if serp_rows else None,
        serp_table if serp_rows else D.note("没取到搜索结果。"),
    ], desc="数据源统计的第一页（自然位 + 广告位）", key="serp"))

    if cr or products:
        brand_rows = (cr.get("brands") or [])[:8]
        secs.append(D.section(f"所在类目：{cat_name or node}", [
            D.note(f"「{kw}」按销量最相关的细分类目是 {cat_name}（节点 {node}）。下面是这个类目 BestSeller Top100 的统计，"
                   "和搜索结果不是同一批商品。"),
            D.stats([
                D.stat("Top100 月销量", C.n0(cr.get("top100_units")), f"月销售额 {C.money(cr.get('top100_revenue'), cur, 0)}"),
                D.stat("Top100 均价", C.money(cr.get("avg_price"), cur)),
                D.stat("近 12 个月上架的新品", f"{fresh['count']} 个", f"拿走 {C.p1(fresh['share'])} 销量，月销中位数 {C.n0(fresh['median_units'])}"),
                D.stat("类目退货率", C.p1(cr.get("return_rate"))),
            ]),
            D.two(
                [D.bars([{"label": f"{C.amt(b['lo'], cur)}–{C.amt(b['hi'], cur)}", "value": b["share"] or 0, "text": C.p1(b["share"]),
                          "sub": f"{b['count']} 个商品 · 效率 {C.n2(b['efficiency'])} · FBA 费中位 {C.amt(b['median_fba'], cur)}",
                          "on": main is not None and b is main} for b in bands],
                        title="价格带", muted="Top100 按价格等分五档；效率 = 销量占比 ÷ 商品数占比，>1 说明单品卖得好")] if bands
                else [D.note("没取到 Top100 商品，价格带算不出来。")],
                [D.bars([{"label": b.get("name") or "—", "value": b.get("share") or 0, "text": C.p1(b.get("share"))}
                         for b in brand_rows], title="品牌销量占比")] if brand_rows else []),
            D.table(["#", "商品", "品牌", "价格", "月销", "评分", "评论", "FBA 费", "上架"],
                    [[x["rank"], C.c_product(x["title"], x["asin"], site), x["brand"], C.c_amt(x["price"], cur),
                      C.c_num(x["units"]), C.c_num(x["rating"], 1), C.c_num(x["reviews"]), C.c_amt(x["fba_fee"], cur),
                      x["online_date"] or "—"] for x in products[:20]],
                    title="类目 Top20", num=[0, 3, 4, 5, 6, 7], nowrap=[8], sheet="类目Top100") if products else None,
        ], desc="蛋糕多大、价格带怎么分、新品还有没有活路", key="category"))

    pages = M.page_pairs(d.get("page_estimate_daily_sales"))
    budget = dict(M.page_pairs(d.get("page_estimate_ad_budget")))
    pits = M.pit_competition(d.get("pit_competition_of_fp"))
    fpc = d.get("first_page_competition_stats") if isinstance(d.get("first_page_competition_stats"), dict) else {}
    if pages or pits or fpc:
        secs.append(D.section("排名门槛与坑位", [
            D.table(["页", "排进这一页需要的日销量", f"预估日广告预算（{cur}）"],
                    [[pg, C.c_num(n), C.c_num(budget.get(pg), 2)] for pg, n in pages], num=[1, 2],
                    title="分页门槛", muted="数据源估算，只作量级参考", sheet="分页门槛") if pages else None,
            D.table(["坑位类型", "出现过的商品数", "坑位数", "每个坑位的商品数"],
                    [[x["type"], C.c_num(x["asins"]), C.c_num(x["slots"]), C.c_num(x["ratio"], 2)] for x in pits],
                    title="首页坑位竞争", muted="商品数 ÷ 坑位数越高，首页的商品换得越勤", num=[1, 2, 3], sheet="首页坑位") if pits else None,
            D.table(["指标", "数值"], [[k_, C.c_num(fetch.val(fpc.get(f)), 1)] for k_, f in (
                ("首页商品数", "product_count"), ("自然位商品数", "organic_count"), ("广告位商品数", "ad_count"),
                ("自然位里 Top100 以外商品占比 %", "organic_non_top100_share"),
                ("自然位评论 <100 的占比 %", "organic_low_review_100_share"),
                ("自然位评论 <300 的占比 %", "organic_low_review_300_share"),
                ("广告位评论 <300 的占比 %", "ad_low_review_300_share"),
                ("有优惠券的商品占比 %", "coupon_product_share"),
                ("被跟卖的商品占比 %", "hijacked_product_share")) if fpc.get(f) is not None],
                    title="首页竞争统计", num=[1], sheet="首页竞争统计") if fpc else None,
        ], key="pages"))

    if ext_rows:
        mix = M.kind_mix(ext_rows)
        lt = M.long_tail_share(ext_rows)
        secs.append(D.section("长尾词", [
            D.stats([D.stat("长尾词搜索量占比", C.p1(lt), "3 个词及以上的词占这批词搜索量的比例"),
                     D.stat("词数", f"{len(ext_rows)} 个"),
                     D.stat("推荐出价中位数", C.money(M.median(r["bid"] for r in ext_rows), cur)),
                     D.stat("最新月高于 11 个月前的词", f"{sum(1 for r in ext_rows if (r['growth_12m'] or 0) > 0)} 个",
                            "单月对单月，受季节影响大")]),
            D.bars([{"label": m["kind"], "value": m["share"] or 0, "text": C.p1(m["share"]), "sub": f"{m['count']} 个词"}
                    for m in mix], title="词类型分布（按搜索量）"),
            D.note("点击转化 = 90 天成交 ÷ 90 天点击；数据源没公布点击的词显示「—」（不是 0%）。"),
            D.table(["关键词", "类型", "月搜索", "推荐出价", "点击转化", "理论 ACoS", "最新月比 11 个月前"],
                    [[r["keyword"], r["kind"] or "—", C.c_num(r["search_volume"]), C.c_amt(r["bid"], cur),
                      C.c_pct(r["click_conversion"]), C.c_pct(r["acos"]), C.c_pct(r["growth_12m"], True)] for r in ext_rows],
                    num=[2, 3, 4, 5, 6], sheet="长尾词"),
        ], desc="数据源给的关联词（前 20）", key="longtail"))

    if feats:
        secs.append(D.section("卖点特征", [
            D.table(["特征", "商品占比", "销量占比", "溢价", "说明"],
                    [[f["feature"], C.c_pct(f["count_share"]), C.c_pct(f["sales_share"]),
                      C.c_pct(f["premium"], True), D.cell(f["desc"][:140], tone="muted")] for f in feats],
                    num=[1, 2, 3], sheet="卖点特征"),
            D.note("溢价 = 销量占比 − 商品占比：为正说明带这个特征的商品卖得比它们的数量占比更好，是买家愿意买单的点。"),
        ], desc="数据源对类目销量前 20 商品的特征归纳", key="features"))

    if pots:
        secs.append(D.section("潜力商品", [D.table(
            ["商品", "品牌", "价格", "月销", "评分", "评论", "上架"],
            [[C.c_product(x["title"], x["asin"], site), x["brand"], C.c_amt(x["price"], cur), C.c_num(x["units"]),
              C.c_num(x["rating"], 1), C.c_num(x["reviews"]), x["online_date"] or "—"] for x in pots[:12]],
            num=[2, 3, 4, 5], nowrap=[6], sheet="潜力商品")], desc="数据源「隐赚指数」选出来的同类潜力商品", key="potential"))

    doc = {
        "title": f"市场调研：{kw}", "kicker": f"关键词 · {site}",
        "verdict": {"label": v["label"], "tone": v["tone"]}, "verdict_text": v["text"],
        "sections": secs,
    }
    facts = {
        "关键词": kw, "站点": site, "币种": cur, "程序结论": v["label"], "信号灯": {s["label"]: s["value"] + f"（{s['tone']}）" for s in signals},
        "月搜索量": sv, "近3月同比%": yoy3, "最新月比N个月前%（单月对单月，不是趋势）": {"2个月前": g3, "5个月前": g6, "11个月前": g12},
        "旺季（程序按3年同月平均算）": peaks, "数据源标注的旺季": src_peak, "季节峰谷比": season.get("ratio"),
        "排进各页需要的日销量": dict(pages), "首页坑位竞争": [f"{x['type']} 每坑 {x['ratio']} 个商品" for x in pits], "CPC": cpc, "每单广告成本": cpo, "理论ACoS%": acos, "点击转化率%": conv,
        "首页统计": {k: v_ for k, v_ in st.items() if v_ is not None},
        "首页前10评论最少": thr["min_top"], "评论<300商品拿走销量%": thr["low_share"],
        "首页品牌销量占比": [{"品牌": b["name"], "占比%": b["share"]} for b in brands[:6]],
        "类目": {"名称": cat_name, "Top100月销量": cr.get("top100_units"), "均价": cr.get("avg_price"),
               "退货率%": cr.get("return_rate"), "近12月新品数": fresh["count"], "新品销量占比%": fresh["share"]},
        "价格带": [{"区间": f"{b['lo']}-{b['hi']}", "销量占比%": b["share"], "效率": b["efficiency"]} for b in bands],
        "长尾词": [{"词": r["keyword"], "类型": r["kind"], "月搜索": r["search_volume"], "出价": r["bid"],
                 "最新月比11个月前%": r["growth_12m"]} for r in ext_rows[:12]],
        "卖点特征": [{"特征": f["feature"], "销量占比%": f["sales_share"], "溢价": f["premium"]} for f in feats[:8]],
    }
    return facts, doc


def _est_kw(_p: Dict[str, Any]) -> int:
    return fetch.cost_of(KW_CALLS)


jobs.register(jobs.Kind(
    key="market_keyword", label="市场调研 · 关键词", group="market",
    steps=[("keyword", "关键词数据"), ("category", "类目与竞品"), ("compute", "程序计算"), ("ai", "AI 解读")],
    run=run_keyword, estimate=_est_kw, validate=_validate_kw,
    title=lambda p: f"{p['keyword']} · {p['site']}",
))


# ── ASIN 模式 ────────────────────────────────────────────────────────────────

#: product_customers_say 的站点枚举里没有这三个（tools/list 2026-12-02）
NO_CUSTOMERS_SAY = {"IN", "BR", "SA"}

ASIN_CALLS = ["product_detail", "product_trend", "product_trend", "product_traffic_terms", "product_traffic_terms",
              "competitor_product_keywords", "product_reviews", "product_customers_say", "product_variations",
              "category_report"]


def _validate_asin(p: Dict[str, Any]) -> Dict[str, Any]:
    return {"asin": C.asin(p.get("asin") or p.get("query")), "site": C.site(p.get("site") or p.get("marketplace")),
            "cross_sources": [str(x) for x in (p.get("cross_sources") or []) if str(x).strip()][:4]}


async def run_asin(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asin, site = p["asin"], p["site"]
    cur = C.currency(site)
    cross_task = asyncio.create_task(_cross(ctx, "asin", asin, site, p.get("cross_sources") or []))
    try:
        got = await _fetch_asin(ctx, asin, site)
    except BaseException:
        cross_task.cancel()
        raise
    cross = await cross_task
    ctx.step("compute", "running")
    facts, doc = _build_asin(asin, site, cur, got)
    if cross:
        facts["交叉验证"] = [f"{r['label']}：{r['level']}" for r in cross.get("rows") or [] if r["level"] != "none"]
    ctx.step("compute", "ok")
    ctx.step("ai", "running")
    res = await ai.interpret(
        "你是亚马逊运营顾问，给运营负责人写一份单个商品（ASIN）的市场与竞争解读。",
        "## 一句话结论\n（这个商品现在处在什么状态：增长 / 平稳 / 下滑，靠什么拿流量）\n"
        "## 流量结构\n（自然位和广告各撑起哪些词，哪些大词自然位不在首页）\n## 买家怎么说\n（差评集中在哪，依据星级分布和摘要）\n"
        "## 可以学或可以打的点\n## 下一步\n（编号列表）",
        facts)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    _insert_ai(doc, res, after_key="overview")
    if cross:
        from app.services import cross_source
        doc["sections"].append(_cross_section(cross_source, cross))
    doc["sections"].append(C.declaration(SOURCE, got["spent"], got["calls"]))
    doc["meta"] = f"数据源 {SOURCE} · 站点 {site} · 约扣 {got['spent']} 点" + (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "cross": cross, "calls": got["calls"], "spent": got["spent"]}


async def _fetch_asin(ctx: jobs.Ctx, asin: str, site: str) -> Dict[str, Any]:
    a = {"asin": asin, "amz_site": site}
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("product", "running")
        (detail, e1), (units, e2), (price, e3), (var, e4) = await s.many([
            ("product_detail", a), ("product_trend", {**a, "type": "SalesVolume"}),
            ("product_trend", {**a, "type": "Price"}), ("product_variations", a)])
        if not detail:
            raise RuntimeError(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
        ctx.step("product", "ok" if not (e2 or e3) else "partial", "；".join(x for x in (e2, e3, e4) if x)[:300])
        ctx.step("traffic", "running")
        (t1, e5), (t2, e6), (org, e7) = await s.many([
            ("product_traffic_terms", a), ("product_traffic_terms", {**a, "page": 2}),
            ("competitor_product_keywords", {"asin": asin, "keyword_support_site": site})])
        ctx.step("traffic", "ok" if t1 else "nodata", "；".join(x for x in (e5, e6, e7) if x)[:300])
        ctx.step("voice", "running")
        node, cat_name = SP.node_of_product_detail(detail)
        calls = [("product_reviews", {**a, "page": 1})]
        if site not in NO_CUSTOMERS_SAY:
            calls.append(("product_customers_say", {"asin": asin, "site": site}))
        if node:
            calls.append(("category_report", {"node_id": node, "amz_site": site}))
        res = await s.many(calls)
        reviews, e8 = res[0]
        says, e9 = res[1] if site not in NO_CUSTOMERS_SAY else (None, None)
        report, e10 = res[-1] if node else (None, None)
        ctx.step("voice", "ok" if reviews else "nodata", "；".join(x for x in (e8, e9, e10) if x)[:300])
        return {"detail": detail, "units": units, "price": price, "var": var, "terms": (t1 or []) + (t2 or []),
                "organic": org, "reviews": reviews, "says": says, "report": report, "node": node,
                "cat_name": cat_name, "calls": list(s.calls), "spent": s.spent()}


def _build_asin(asin: str, site: str, cur: str, g: Dict[str, Any]) -> tuple:
    d = fetch.rec(g["detail"])
    price, list_price = fetch.val(d.get("price")), fetch.val(d.get("list_price"))
    units_m = fetch.val(d.get("monthly_sales_volume"))
    rev = fetch.val(d.get("review_count"))
    sales = M.complete_months(fetch.series(fetch.rec(g["units"]).get("data")))
    prices = M.complete_months(fetch.series(fetch.rec(g["price"]).get("data")))
    yoy3 = M.yoy_months(sales, 3)
    chg3 = M.change(sum(v for _, v in sales[-3:]) if len(sales) >= 6 else None,
                    sum(v for _, v in sales[-6:-3]) if len(sales) >= 6 else None)
    terms = M.traffic_rows(g["terms"])
    ts = M.traffic_summary(terms)
    organic = [{"keyword": fetch.text(r.get("keyword")), "kind": fetch.text(r.get("keyword_category")),
                "search_volume": fetch.val(r.get("monthly_search_volume")), "pos": M.position(r.get("exposure_position"))}
               for r in fetch.lst(g["organic"]) if fetch.text(r.get("keyword"))]
    reviews = M.review_rows(g["reviews"])
    stars = M.star_mix(reviews)
    span = M.review_span(reviews)
    say = SP.customers_say(g["says"]) if g["says"] else {"summary": "", "topics": []}
    cr = SP.category_report(g["report"]) if g["report"] else {}
    # 实测返回 Asin / Property / SalesAmount，文档写的是 asin / property / sales_volume：两种都认。
    # 这个数是亚马逊页面上「近一个月 x+ 人购买」的取值，-1 = 15 天没更新（不是 0）。
    variations = [{"asin": fetch.text(r.get("Asin") or r.get("asin")),
                   "prop": fetch.text(r.get("Property") or r.get("property")),
                   "sales": fetch.val(r.get("SalesAmount") if "SalesAmount" in r else r.get("sales_volume"))}
                  for r in fetch.lst(g["var"])]
    var_total = sum(v["sales"] or 0 for v in variations)
    ranks = [(fetch.text(x[0]), fetch.val(x[2])) for x in (d.get("sub_category") or []) if isinstance(x, list) and len(x) >= 3]
    days = fetch.val(d.get("days_on_shelf"))
    avg_units_top100 = cr["top100_units"] / 100 if cr.get("top100_units") else None

    # 状态判定：近 3 个完整月 vs 前 3 个月
    state_rule = "最近 3 个完整月的月销合计 vs 再往前 3 个月：≥+15% 在涨，−15%~+15% 平稳，<−15% 在跌（当月没过完不算）"
    if chg3 is None:
        state = {"label": "走势不明", "tone": "muted"}
    elif chg3 >= 15:
        state = {"label": "在涨", "tone": "good"}
    elif chg3 >= -15:
        state = {"label": "平稳", "tone": "warn"}
    else:
        state = {"label": "在跌", "tone": "bad"}

    secs: List[Dict[str, Any]] = []
    secs.append(D.section("商品概况", [
        D.stats([
            D.stat("价格", C.money(price, cur), f"划线价 {C.money(list_price, cur)}" if list_price else ""),
            D.stat("月销量", C.n0(units_m), f"月销售额 {C.money(fetch.val(d.get('monthly_sales_amount')), cur, 0)}"),
            D.stat("评分 / 评论", f"{C.n1(fetch.val(d.get('star_rating')))} / {C.n0(rev)}"),
            D.stat("上架", f"{C.n0(days)} 天" if days is not None else "—", fetch.text(d.get("online_date"))),
        ]),
        D.stats([
            D.stat("FBA 费", C.money(fetch.val(d.get("fba_fee")), cur), "是 FBA" if d.get("is_fba") else "非 FBA"),
            D.stat("平台佣金", C.money(fetch.val(d.get("platform_fee")), cur)),
            D.stat("数据源估算利润率", C.p1(fetch.val(d.get("profit_rate"))), "售价扣佣金、FBA 后（不含采购和广告）"),
            D.stat("变体 / 卖家", f"{C.n0(fetch.val(d.get('variation_count')))} / {C.n0(fetch.val(d.get('seller_count')))}"),
        ]),
        D.table(["类目", "排名"], [[n_, C.c_num(r_)] for n_, r_ in ranks], title="类目排名", num=[1]) if ranks else None,
        D.note(f"近期走势：{state['label']}（近 3 个完整月 vs 前 3 个月 {C.p1(chg3, True)}；同比 {C.p1(yoy3, True)}）。规则：{state_rule}。",
               state["tone"]),
    ], desc=f"{fetch.text(d.get('title'))[:120]}", key="overview"))

    secs.append(D.section("销量与价格走势", [
        D.columns(M.last_n(sales, 24), title="月销量（完整月）", muted="当月还没过完，不画；近 30 天销量见上面「月销量」", unit=" 件")
        if len(sales) > 1 else D.note("没取到销量走势。"),
        D.table(["月份", "价格"], [[m_, C.c_amt(v_, cur)] for m_, v_ in M.last_n(prices, 12)],
                title="价格（近 12 个月）", num=[1], sheet="价格走势") if prices else None,
    ], key="trend"))

    if cr:
        pos_rows = [
            ["价格", C.money(price, cur), C.money(cr.get("avg_price"), cur), C.c_pct(M.change(price, cr.get("avg_price")), True, tone=None)],
            ["月销量", C.n0(units_m), C.n0(avg_units_top100), C.c_pct(M.change(units_m, avg_units_top100), True)],
        ]
        secs.append(D.section(f"所在类目：{g['cat_name'] or g['node']}", [
            D.table(["指标", "这个商品", "类目 Top100 平均", "差多少"], pos_rows, num=[1, 2, 3], title="竞争定位"),
            D.stats([D.stat("Top100 月销量", C.n0(cr.get("top100_units"))), D.stat("Top3 商品销量占比", C.p1(cr.get("top3_product_share"))),
                     D.stat("亚马逊自营占比", C.p1(cr.get("amazon_share"))), D.stat("退货率", C.p1(cr.get("return_rate")))]),
            D.bars([{"label": b.get("name") or "—", "value": b.get("share") or 0, "text": C.p1(b.get("share"))}
                    for b in (cr.get("brands") or [])[:8]], title="品牌销量占比") if cr.get("brands") else None,
        ], key="category"))

    if terms:
        secs.append(D.section("流量词", [
            D.stats([D.stat("近期出现过的词", f"{ts['n']} 个", "最近出现在搜索前 3 页的词"),
                     D.stat("自然位在首页", f"{ts['organic_p1']} 个", f"占这些词搜索量的 {C.p1(ts['organic_p1_volume_share'])}"),
                     D.stat("只有广告位", f"{ts['ad_only']} 个", "没有自然位，靠广告买来的"),
                     D.stat("大词自然位不在首页", f"{ts['gap_count']} 个", "月搜索 ≥1 万", "warn" if ts["gap_count"] else None)]),
            D.table(["关键词", "类型", "月搜索", "推荐出价", "自然位", "广告位", "最新月比 11 个月前"],
                    [[r["keyword"], r["kind"] or "—", C.c_num(r["search_volume"]), C.c_amt(r["bid"], cur),
                      D.cell(M.position_text(r["organic"]), tone="good" if r["organic"] and r["organic"]["page"] == 1 else None),
                      M.position_text(r["ad"]), C.c_pct(r["growth_12m"], True)] for r in terms],
                    num=[2, 3, 6], nowrap=[4, 5], sheet="流量词"),
            D.table(["关键词", "类型", "月搜索", "自然位"],
                    [[o["keyword"], o["kind"] or "—", C.c_num(o["search_volume"]), M.position_text(o["pos"])] for o in organic],
                    title="核心词下的自然排名", muted="数据源只算自然位，不含广告", num=[2], nowrap=[3], sheet="核心词自然排名") if organic else None,
        ], key="traffic"))

    if reviews or say["topics"]:
        neg = [r for r in reviews if r["star"] is not None and r["star"] <= 3][:8]
        topics = sorted(say["topics"], key=lambda t: t["negative"], reverse=True)[:8]
        secs.append(D.section("买家声音", [
            D.two([D.bars([{"label": f"{x['star']} 星", "value": x["count"], "text": f"{x['count']} 条",
                            "sub": C.p1(x["share"]), "tone": "bad" if x["star"] <= 2 else "warn" if x["star"] == 3 else "good"}
                           for x in stars], title=f"{len(reviews)} 条评论的星级", muted=f"{span['first']} ~ {span['last']}")] if reviews else [],
                  [D.bars([{"label": t["topic"], "value": t["negative"], "text": f"负面 {C.n0(t['negative'])}",
                            "sub": f"正面 {C.n0(t['positive'])}", "tone": "bad"} for t in topics],
                          title="买家提及的主题（Amazon 汇总）")] if topics else []),
            D.note(f"数据源给的评论最晚到 {span['last']}，距今 {span['age_days']} 天：近期口碑不在其中，星级分布只代表那段时间。",
                   "warn") if span["stale"] else None,
            D.note("Amazon 摘要：" + say["summary"]) if say.get("summary") else None,
            D.table(["日期", "星级", "标题", "内容"], [[r["date"], C.c_num(r["star"], 0), r["title"][:80], D.cell(r["content"][:220], tone="muted")]
                                               for r in neg], title="中差评（按日期倒序）", nowrap=[0], sheet="中差评") if neg else None,
        ], desc="评论是数据源按日期倒序给的第 1 页（最多 100 条），不是全部评论", key="voice"))

    if variations:
        secs.append(D.section("变体", [D.table(
            ["ASIN", "属性", "近一个月购买（页面标的 x+）", "占比"],
            [[v["asin"], v["prop"], C.c_num(v["sales"]), C.c_pct(M.pct(v["sales"], var_total))] for v in variations],
            num=[2, 3], nowrap=[0], sheet="变体"),
            D.note("取自亚马逊页面上「过去一个月 x+ 人购买」的标注（15 天内抓到的最新值），是下限不是精确销量；「—」= 15 天没抓到。")],
            key="variations"))

    doc = {"title": f"市场调研：{asin}", "kicker": f"ASIN · {site} · {fetch.text(d.get('brand'))}",
           "verdict": {"label": state["label"], "tone": state["tone"]},
           "verdict_text": f"近 3 个完整月 vs 前 3 个月 {C.p1(chg3, True)}", "sections": secs}
    facts = {
        "ASIN": asin, "站点": site, "币种": cur, "标题": fetch.text(d.get("title"))[:160], "品牌": fetch.text(d.get("brand")),
        "程序判定走势": state["label"], "近3月vs前3月%": chg3, "同比%": yoy3,
        "价格": price, "月销量": units_m, "评分": fetch.val(d.get("star_rating")), "评论数": rev, "上架天数": days,
        "FBA费": fetch.val(d.get("fba_fee")), "类目排名": dict(ranks),
        "类目Top100": {"均价": cr.get("avg_price"), "平均月销": avg_units_top100, "Top3商品占比%": cr.get("top3_product_share")},
        "流量词": {"总数": ts["n"], "自然位首页": ts["organic_p1"], "只有广告": ts["ad_only"],
                "大词自然位不在首页个数": ts["gap_count"], "大词自然位不在首页（前6）": [f"{r['keyword']}（{C.n0(r['search_volume'])}，自然位 {M.position_text(r['organic'])}）" for r in ts["gaps"][:6]]},
        "星级分布": {f"{x['star']}星": x["count"] for x in stars},
        "评论日期范围": f"{span['first']} ~ {span['last']}" + (f"（距今 {span['age_days']} 天，偏旧）" if span["stale"] else ""),
        "负面主题": [f"{t['topic']} 负面 {t['negative']} / 正面 {t['positive']}" for t in sorted(say["topics"], key=lambda t: t["negative"], reverse=True)[:6]],
        "中差评摘录": [f"{r['star']}星：{r['title']}" for r in reviews if r["star"] is not None and r["star"] <= 3][:6],
    }
    return facts, doc


jobs.register(jobs.Kind(
    key="market_asin", label="市场调研 · ASIN", group="market",
    steps=[("product", "商品与走势"), ("traffic", "流量词"), ("voice", "评论与类目"), ("compute", "程序计算"), ("ai", "AI 解读")],
    run=run_asin, estimate=lambda _p: fetch.cost_of(ASIN_CALLS), validate=_validate_asin,
    title=lambda p: f"{p['asin']} · {p['site']}",
))
