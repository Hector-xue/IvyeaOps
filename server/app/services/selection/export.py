"""选品报告导出：Markdown（历史和下载用同一份）、Excel（每一步一张表，数字原样可再算）。"""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

from app.services.selection.sop import fmt_num, fmt_pct

STATUS_ZH = {"ok": "完成", "partial": "部分取到", "nodata": "没取到", "error": "出错", "skipped": "跳过",
             "pending": "等待", "running": "进行中"}
MONTH_ZH = {str(i): f"{i} 月" for i in range(1, 13)}


def _money(value: Optional[float], cur: str) -> str:
    # 小数位按币种：日元没有辅币（2,980 JPY 而不是 2,980.00 JPY）
    from app.services.insight.common import money
    return money(value, cur)


def _table(head: List[str], rows: List[List[Any]]) -> str:
    if not rows:
        return "_没有数据_\n"
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in r) + " |")
    return "\n".join(out) + "\n"


def _scope(r):
    return "样本父体" if r.get("source") == "web:sellersprite" else "Top100"


def _usage(r):
    if r.get("source") == "web:sellersprite":
        return f"本次网页访问 {r.get('spent', 0)} 次"
    return f"本次约扣 {r.get('spent', 0)} {r.get('unit') or '点'}"


def _disclosure(r, cur):
    base = f"数据来自 {r.get('source_label')}，金额为站点币种 {cur}。"
    if r.get("source") == "web:sellersprite":
        return base + "按当前页父体去重统计，价格和费用取展示子体。样本不能代表整个市场。"
    return base + "类目数据基于 Top100，长尾分层是每周快照。"


def to_markdown(r: Dict[str, Any]) -> str:
    inp, score = r["input"], r["score"]
    cur = inp["currency"]
    mk, comp, kw = r.get("market") or {}, r.get("competition") or {}, r.get("keywords") or {}
    voc, profit, risk = r.get("voc") or {}, r.get("profit") or {}, r.get("risk") or {}
    lines: List[str] = [
        f"# 选品评估：{inp.get('name') or inp['node_id']}（{inp['site']}）", "",
        f"**结论：{score['verdict_text']}** · 总分 {score['total'] if score['total'] is not None else '—'}", "",
        f"数据源 {r.get('source_label')} · 主关键词「{kw.get('main') or '—'}」· 类目节点 {inp['node_id']} · "
        f"生成于 {r.get('generated_at') or ''} · {_usage(r)}", "",
    ]
    if score["red_lines"]:
        lines += ["## 红线", ""] + [f"- {x['label']} {x['value']}（红线 {x['threshold']}）" for x in score["red_lines"]] + [""]

    lines += ["## 五维评分", ""]
    rows = []
    for d in score["dims"]:
        for p in d["parts"]:
            rows.append([f"{d['label']}（{d['weight']}%）· {d['score'] if d['score'] is not None else '—'}",
                         p["label"], p["value"], "—" if p["score"] is None else f"{p['score']:.0f}", p["rule"]])
    lines += [_table(["维度", "指标", "数值", "得分", "规则"], rows)]

    if (r.get("ai") or {}).get("text"):
        lines += ["## AI 解读", "", r["ai"]["text"], ""]
    elif (r.get("ai") or {}).get("error"):
        lines += ["## AI 解读", "", f"> 没写成：{r['ai']['error']}", ""]

    lines += ["## ① 市场体检", "", _table(["指标", "数值"], [
        [f"{_scope(r)} 月销量", fmt_num(mk.get("top100_units"))],
        [f"{_scope(r)} 月销售额", _money(mk.get("top100_revenue"), cur)],
        [("样本子体均价" if r.get("source") == "web:sellersprite" else "Top100 均价"), _money(mk.get("avg_price"), cur)],
        ["类目近 3 个月同比", fmt_pct(mk.get("category_yoy"))],
        ["近 6 个月新品销量占比", fmt_pct((mk.get("new6m") or {}).get("share"))],
        ["近 6 个月新品平均月销", fmt_num((mk.get("new6m") or {}).get("avg_units"))],
        ["类目退货率", fmt_pct(mk.get("return_rate"))],
        ["类目在售商品数", fmt_num(mk.get("product_total"))],
    ])]
    if mk.get("trend"):
        lines += ["月销量走势（Top100）：" + "，".join(f"{t['month']} {fmt_num(t['units'])}" for t in mk["trend"][-12:]), ""]

    lines += ["## ② 竞争格局", "", _table(["指标", "数值"], [
        ["头部 3 品销量占比", fmt_pct(comp.get("top3_product_share"))],
        ["头部 3 品牌销量占比", fmt_pct(comp.get("top3_brand_share"))],
        ["头部 3 卖家销量占比", fmt_pct(comp.get("top3_seller_share"))],
        ["亚马逊自营占比", fmt_pct(comp.get("amazon_share"))],
        ["中国卖家销量占比", fmt_pct(comp.get("china_share"))],
        [f"{_scope(r)} 平均评论数", fmt_num(comp.get("avg_reviews"))],
        ["评论 ≤300 的产品销量占比", fmt_pct(comp.get("low_review_share"))],
        ["有 A+ 的比例", fmt_pct(comp.get("a_plus_share"))],
        ["有视频的比例", fmt_pct(comp.get("video_share"))],
    ])]
    lines += [f"价格带（{_scope(r)} 按价格等分五档）", "", _table(
        ["价格区间", "商品数", "销量占比", "效率", "FBA 费中位数"],
        [[f"{fmt_num(b['lo'], 2)}–{fmt_num(b['hi'], 2)}", b["count"], fmt_pct(b["share"]),
          fmt_num(b["efficiency"], 2), _money(b["median_fba"], cur)] for b in comp.get("price_bands") or []])]
    lines += ["头部竞品", "", _table(
        ["#", "ASIN", "品牌", "价格", "月销", "评分", "评论", "上架"],
        [[p["rank"], p["asin"], p["brand"], fmt_num(p["price"], 2), fmt_num(p["units"]), fmt_num(p["rating"], 1),
          fmt_num(p["reviews"]), p["online_date"]] for p in (r.get("competitors") or [])[:15]])]

    ins = r.get("category_insight") or {}
    if ins.get("rows"):
        lines += [f"## 整个类目洞察（{ins.get('month') or '最近一个完结月'}，整个类目口径，不进打分）", "",
                  _table(["方面", "指标", "数值", "说明"], [[x["group"], x["label"], x["value"], x["note"]] for x in ins["rows"]]), ""]
    season = kw.get("season") or {}
    detail = kw.get("detail") or {}
    lines += ["## ③ 需求与流量", "", _table(["指标", "数值"], [
        ["主关键词", kw.get("main") or "—"],
        ["月搜索量", fmt_num(detail.get("search_volume"))],
        ["CPC", _money(detail.get("cpc"), cur)],
        ["点击转化率（90 天）", fmt_pct(detail.get("click_conversion"))],
        ["关键词近 3 个月同比", fmt_pct(kw.get("keyword_yoy"))],
        ["季节性峰谷比", "—" if season.get("ratio") is None else f"{season['ratio']:.1f} 倍"],
        ["旺季", "、".join(MONTH_ZH.get(str(m), str(m)) for m in season.get("peaks") or [])
         or ("无明显旺季" if season.get("ratio") is not None else season.get("reason") or "—")],
        ["货流值（CPC ÷ 均价）", fmt_pct(kw.get("flow_value"))],
        ["长尾词搜索量占比", fmt_pct(kw.get("long_tail_share"))],
    ])]
    lines += ["类目核心词", "", _table(["关键词", "中文", "月搜索", "CPC", "点击转化", "理论 ACoS"],
                                 [[k["keyword"], k.get("keyword_cn", ""), fmt_num(k.get("search_volume")),
                                   fmt_num(k.get("cpc"), 2), fmt_pct(k.get("click_conversion")), fmt_pct(k.get("acos"))]
                                  for k in (kw.get("category_keywords") or [])[:15]])]

    lines += ["## ④ 差异化机会（买家声音）", "",
              f"取了 {voc.get('asked', 0)} 个头部竞品，{voc.get('products_covered', 0)} 个有买家声音。", "",
              "痛点（负面提及最多）", "", _table(["主题", "负面提及", "负面率", "覆盖竞品", "买家原话摘要"],
                                        [[x["topic"], fmt_num(x["negative"]), fmt_pct(x["neg_rate"]), x["products"],
                                          x["sample"][:100]] for x in voc.get("pains") or []]),
              "卖点（正面提及最多）", "", _table(["主题", "正面提及", "覆盖竞品"],
                                        [[x["topic"], fmt_num(x["positive"]), x["products"]] for x in voc.get("drivers") or []])]

    fxi = (r.get("sourcing") or {}).get("fx") or {}
    lines += ["## ⑤ 利润测算", "", _table(["项目", f"金额（{cur}）", "来源", "说明"],
                                       [[l["label"], fmt_num(l["value"], 2), l["basis"] or "—", l["note"]]
                                        for l in profit.get("lines") or []])]
    lines += [f"单件利润 **{_money(profit.get('unit_profit'), cur)}**，毛利率 **{fmt_pct(profit.get('margin'))}**；"
              f"首批备货 {fmt_num(profit.get('stock_months'), 1)} 个月约需 {_money(profit.get('first_batch_capital'), cur)}，"
              f"回本约 {fmt_num(profit.get('payback_months'), 1)} 个月。", ""]
    if profit.get("missing"):
        lines += ["缺项：" + "；".join(profit["missing"]), ""]
    lines += [_table(["情景", "月销", f"月销售额（{cur}）", f"月利润（{cur}）", "依据"],
                     [[s["label"], fmt_num(s["units"]), fmt_num(s["revenue"]), fmt_num(s["monthly_profit"]), s["note"]]
                      for s in profit.get("scenarios") or []])]
    if fxi.get("rate"):
        lines += [f"汇率：1 {fxi['currency']} = {fxi['rate']:.4f} CNY（{fxi.get('updated') or ''}"
                  f"{'，旧汇率' if fxi.get('stale') else ''}）", ""]

    lines += ["## ⑥ 风险排查", ""]
    if risk.get("patents_checked"):
        lines += [f"相关专利 {len(risk.get('patents') or [])} 件，其中近 5 年 {risk.get('recent_patents')} 件。"
                  "命中不等于侵权，立项前请把外观和结构跟下面的专利逐一比对。", "",
                  _table(["公开号", "标题", "申请人", "公开日"],
                         [[p["publication_no"], p["title"], p["applicant"], p["publication_date"]]
                          for p in (risk.get("patents") or [])[:15]])]
    else:
        lines += ["这次没查专利。", ""]

    cross = r.get("cross")
    if cross:
        from app.services import cross_source
        lines += [cross_source.to_markdown(cross).replace("## 多源交叉验证", "## ⑦ 交叉验证")]

    lines += ["## 数据声明", "",
              "- " + _disclosure(r, cur),
              "- 标「估算」的项目按规则推算，标「用户」的是你在画像里填的，标「实测」的是数据源原值。",
              "- 评分规则和阈值写在每一行里，可以对照复核。"]
    for w in r.get("warnings") or []:
        lines.append(f"- 取数提示：{w}")
    return "\n".join(lines) + "\n"


def to_xlsx(r: Dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    bold = Font(bold=True)

    def sheet(title: str, head: List[str], rows: List[List[Any]], first: bool = False) -> None:
        ws = wb.active if first else wb.create_sheet()
        ws.title = title[:31]
        ws.append(head)
        for cell in ws[1]:
            cell.font = bold
        for row in rows:
            ws.append([("" if v is None else v) for v in row])
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(60, max(8, width * 1.2))

    score = r["score"]
    sheet("评分", ["维度", "权重%", "维度分", "指标", "数值", "得分", "规则"],
          [[d["label"], d["weight"], d["score"], p["label"], p["value"], p["score"], p["rule"]]
           for d in score["dims"] for p in d["parts"]]
          + [["总分", "", score["total"], "结论", score["verdict_text"], "", ""]]
          + [["红线", "", "", x["label"], x["value"], "", x["threshold"]] for x in score["red_lines"]], first=True)
    sheet(f"竞品{_scope(r)}", ["排名", "ASIN", "品牌", "标题", "价格", "月销", "月销售额", "评分", "评论数", "上架日期",
                       "FBA费", "变体数", "A+", "视频"],
          [[p["rank"], p["asin"], p["brand"], p["title"], p["price"], p["units"], p["revenue"], p["rating"],
            p["reviews"], p["online_date"], p["fba_fee"], p["variations"], "是" if p["a_plus"] else "",
            "是" if p["video"] else ""] for p in r.get("competitors") or []])
    sheet("价格带", ["下限", "上限", "商品数", "销量", "销量占比%", "效率", "中位价", "FBA费中位数"],
          [[b["lo"], b["hi"], b["count"], b["units"], b["share"], b["efficiency"], b["median_price"], b["median_fba"]]
           for b in (r.get("competition") or {}).get("price_bands") or []])
    kw = r.get("keywords") or {}
    sheet("关键词", ["关键词", "中文", "类型", "月搜索", "CPC", "点击转化%", "理论ACoS%", "词数"],
          [[k["keyword"], k.get("keyword_cn"), k.get("kind"), k.get("search_volume"), k.get("cpc"),
            k.get("click_conversion"), k.get("acos"), k.get("words")] for k in kw.get("category_keywords") or []])
    ins = r.get("category_insight") or {}
    if ins.get("rows"):
        sheet("类目洞察", ["方面", "指标", "数值", "说明"], [[x["group"], x["label"], x["value"], x["note"]] for x in ins["rows"]]
              + [["评分数分档", f"{fmt_num(b['lo'])}~{fmt_num(b['hi']) if b['hi'] is not None else '以上'}",
                  f"销量 {fmt_pct(b['sales_share'])}", f"商品 {fmt_pct(b['count_share'])}"] for b in ins.get("ratings") or []])
    sheet("关键词趋势", ["月份", "搜索量"], [[t["month"], t["volume"]] for t in kw.get("trend") or []])
    sheet("类目趋势", ["月份", f"{_scope(r)}月销量"], [[t["month"], t["units"]] for t in (r.get("market") or {}).get("trend") or []])
    voc = r.get("voc") or {}
    sheet("买家声音", ["类型", "主题", "提及", "正面", "负面", "负面率%", "覆盖竞品", "摘要"],
          [["痛点", x["topic"], x["mention"], x["positive"], x["negative"], x["neg_rate"], x["products"], x["sample"]]
           for x in voc.get("pains") or []]
          + [["卖点", x["topic"], x["mention"], x["positive"], x["negative"], x["neg_rate"], x["products"], x["sample"]]
             for x in voc.get("drivers") or []])
    profit = r.get("profit") or {}
    sheet("利润测算", ["项目", "金额", "来源", "说明"],
          [[l["label"], l["value"], l["basis"], l["note"]] for l in profit.get("lines") or []]
          + [["单件利润", profit.get("unit_profit"), "", ""], ["毛利率%", profit.get("margin"), "", ""],
             ["首批资金", profit.get("first_batch_capital"), "", f"{profit.get('stock_months')} 个月备货"],
             ["回本月数", profit.get("payback_months"), "", ""]]
          + [[f"情景·{s['label']}", s["monthly_profit"], f"{s['units']} 件/月", s["note"]] for s in profit.get("scenarios") or []])
    sheet("1688货源", ["标题", "价格(CNY)", "30天销量", "起订量", "复购率%", "店铺", "发货地", "链接"],
          [[i["title"], i["price_cny"], i["sales_30d"], i["moq"], i["repurchase"], i["store"], i["origin"], i["url"]]
           for i in (r.get("sourcing") or {}).get("items") or []])
    sheet("专利", ["公开号", "标题", "申请人", "申请日", "公开日"],
          [[p["publication_no"], p["title"], p["applicant"], p["application_date"], p["publication_date"]]
           for p in (r.get("risk") or {}).get("patents") or []])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── HTML（离线打开就是和页面上同一份报告） ──────────────────────────────────

_VERDICT = {"go": ("值得立项", "good"), "caution": ("谨慎", "warn"), "no": ("不建议", "bad"),
            "insufficient": ("数据不足", None)}
_BASIS_TONE = {"实测": "good", "估算": "warn", "用户": "brand"}


def _score_tone(s: Optional[float]) -> Optional[str]:
    if s is None:
        return None
    return "good" if s >= 70 else "warn" if s >= 50 else "bad"


def to_html(r: Dict[str, Any]) -> str:
    """选品报告的离线 HTML：结论 → 红线 → 五维评分 → AI 解读 → ①~⑦ → 数据声明，顺序和页面一致。"""
    from app.services.insight import html_kit as kit   # 别叫 k：本文件的列表推导里 k 是循环变量

    inp, score = r["input"], r["score"]
    cur = inp["currency"]
    mk, comp, kw = r.get("market") or {}, r.get("competition") or {}, r.get("keywords") or {}
    voc, profit, risk = r.get("voc") or {}, r.get("profit") or {}, r.get("risk") or {}
    sourcing = r.get("sourcing") or {}
    body: List[str] = []

    if score.get("red_lines"):
        body.append(kit.note("踩到红线：" + "；".join(f"{x['label']} {x['value']}（红线 {x['threshold']}）"
                                                for x in score["red_lines"]), "bad"))

    dim_bars = kit.bars([{"label": f"{d['label']}（权重 {d['weight']}%）", "value": d["score"] or 0,
                        "text": "—" if d["score"] is None else f"{d['score']:.0f}", "tone": _score_tone(d["score"])}
                       for d in score["dims"]], max_value=100)
    rule_rows = [[d["label"], p["label"], p["value"],
                  kit.Cell("—" if p["score"] is None else f"{p['score']:.0f}", _score_tone(p["score"]), num=True),
                  kit.Cell(p["rule"], "muted")]
                 for d in score["dims"] for p in d["parts"]]
    body.append(kit.section("五维评分", dim_bars,
                          kit.details("每个指标的数值、得分和规则", kit.table(["维度", "指标", "数值", "得分", "规则"], rule_rows)),
                          desc="满分 100；≥70 绿、50~69 橙、<50 红。"))

    ai = r.get("ai") or {}
    if ai.get("text"):
        body.append(kit.section("AI 解读", kit.md(ai["text"]), desc="只引用上面程序算好的数"))
    else:
        body.append(kit.section("AI 解读", kit.note(f"这次没写成：{ai.get('error') or '未知原因'}。评分、红线和下面的数据不受影响。")))

    new6 = mk.get("new6m") or {}
    body.append(kit.section(
        "市场体检",
        kit.stats([(f"{_scope(r)} 月销量", fmt_num(mk.get("top100_units"))),
                 (f"{_scope(r)} 月销售额", _money(mk.get("top100_revenue"), cur)),
                 ("近 3 个月同比", fmt_pct(mk.get("category_yoy"))),
                 ("近 6 个月新品销量占比", fmt_pct(new6.get("share")), f"新品平均月销 {fmt_num(new6.get('avg_units'))}")]),
        kit.block(f"{_scope(r)} 月销量走势", kit.columns([(t["month"], t["units"]) for t in mk.get("trend") or []], unit=" 件"))
        if len(mk.get("trend") or []) > 1 else "",
        kit.kv_table([(("样本子体均价" if r.get("source") == "web:sellersprite" else "Top100 均价"), _money(mk.get("avg_price"), cur)), ("类目退货率", fmt_pct(mk.get("return_rate"))),
                    ("类目在售商品数", fmt_num(mk.get("product_total")))]),
        n="①", desc="蛋糕多大、在长还是在缩"))

    main_band = comp.get("main_band") or {}
    band_rows = [{"label": f"{fmt_num(b['lo'], 2)}–{fmt_num(b['hi'], 2)}", "value": b.get("share") or 0,
                  "text": fmt_pct(b.get("share")), "sub": f"{b['count']} 个商品 · 效率 {fmt_num(b.get('efficiency'), 2)}",
                  "on": bool(main_band) and main_band.get("lo") == b["lo"] and main_band.get("hi") == b["hi"]}
                 for b in comp.get("price_bands") or []]
    brands = (comp.get("brands") or [])[:6]
    brand_rows = [{"label": b.get("name") or "—", "value": b.get("share") or 0, "text": fmt_pct(b.get("share"))} for b in brands]
    comps = r.get("competitors") or []
    body.append(kit.section(
        "竞争格局",
        kit.stats([("头部 3 品销量占比", fmt_pct(comp.get("top3_product_share"))),
                 ("亚马逊自营占比", fmt_pct(comp.get("amazon_share"))),
                 ("评论 ≤300 的产品销量占比", fmt_pct(comp.get("low_review_share"))),
                 ("中国卖家销量占比", fmt_pct(comp.get("china_share")))]),
        kit.two(kit.block("价格带", kit.bars(band_rows),
                      kit.para(f"主攻价格带 {fmt_num(main_band.get('lo'), 2)}–{fmt_num(main_band.get('hi'), 2)} {cur}，"
                             f"FBA 费中位数 {_money(main_band.get('median_fba'), cur)}") if main_band else "",
                      muted=f"{_scope(r)} 按价格等分五档。效率 = 销量占比 ÷ 商品数占比"),
              kit.block("头部品牌", kit.bars(brand_rows, max_value=max([10.0] + [float(b.get("share") or 0) for b in brands])))),
        kit.kv_table([("头部 3 品牌销量占比", fmt_pct(comp.get("top3_brand_share"))),
                    ("头部 3 卖家销量占比", fmt_pct(comp.get("top3_seller_share"))),
                    (f"{_scope(r)} 平均评论数", fmt_num(comp.get("avg_reviews"))),
                    ("有 A+ 的比例", fmt_pct(comp.get("a_plus_share"))), ("有视频的比例", fmt_pct(comp.get("video_share")))]),
        kit.block("头部竞品", kit.table(
            ["#", "商品", "品牌", "价格", "月销", "评分", "评论", "FBA 费", "上架"],
            [[p["rank"], kit.raw(f'{kit.esc((p.get("title") or "")[:80])}<br><span class="muted small">{kit.esc(p["asin"])}</span>'),
              p.get("brand"), fmt_num(p.get("price"), 2), fmt_num(p.get("units")), fmt_num(p.get("rating"), 1),
              fmt_num(p.get("reviews")), fmt_num(p.get("fba_fee"), 2), p.get("online_date")] for p in comps[:15]],
            num_cols=(0, 3, 4, 5, 6, 7, 8))),
        n="②", desc="头部垄断多重、新品还有没有活路"))

    season = kw.get("season") or {}
    detail = kw.get("detail") or {}
    peaks = season.get("peaks") or []
    peak_text = "、".join(MONTH_ZH.get(str(m), str(m)) for m in peaks) or (
        "无明显旺季" if season.get("ratio") is not None else season.get("reason") or "没判")
    ins = r.get("category_insight") or {}
    if ins.get("rows"):
        body.append(kit.section(
            "整个类目洞察",
            kit.table(["方面", "指标", "数值", "说明"],
                      [[x["group"], x["label"], x["value"], kit.Cell(x["note"], "muted")] for x in ins["rows"]], num_cols=(2,)),
            desc=f"{ins.get('month') or '最近一个完结月'} · 整个类目（不只 Top100），口径和上面的 Top100 不同，不进打分"))
    body.append(kit.section(
        "需求与流量",
        kit.stats([("主关键词月搜索量", fmt_num(detail.get("search_volume")), kw.get("main") or ""),
                 ("CPC", _money(detail.get("cpc"), cur)),
                 ("货流值（CPC ÷ 均价）", fmt_pct(kw.get("flow_value")), "卖 100 块的货买一次点击要花多少，越低越好"),
                 ("季节性峰谷比", "—" if season.get("ratio") is None else f"{season['ratio']:.1f} 倍",
                  ("旺季 " + peak_text) if season.get("ratio") is not None else peak_text)]),
        kit.block("搜索量走势（近 36 个月）", kit.columns([(t["month"], t["volume"]) for t in kw.get("trend") or []],
                                                highlight_months=peaks))
        if len(kw.get("trend") or []) > 1 else "",
        kit.kv_table([("点击转化率（90 天）", fmt_pct(detail.get("click_conversion"))),
                    ("关键词近 3 个月同比", fmt_pct(kw.get("keyword_yoy"))),
                    ("长尾词搜索量占比", fmt_pct(kw.get("long_tail_share")))]),
        kit.block("类目核心词", kit.table(
            ["关键词", "中文", "月搜索", "CPC", "点击转化", "理论 ACoS"],
            [[x["keyword"], kit.Cell(x.get("keyword_cn") or "", "muted"), fmt_num(x.get("search_volume")),
              fmt_num(x.get("cpc"), 2), fmt_pct(x.get("click_conversion")), fmt_pct(x.get("acos"))]
             for x in (kw.get("category_keywords") or [])[:15]], num_cols=(2, 3, 4, 5)))
        if kw.get("category_keywords") else "",
        n="③", desc="买家怎么搜、广告贵不贵、季节性多强"))

    pains, drivers = voc.get("pains") or [], voc.get("drivers") or []
    if pains or drivers:
        voc_body = kit.two(
            kit.block("痛点（负面提及最多）", kit.bars([{"label": x["topic"], "value": x.get("negative") or 0, "tone": "bad",
                                              "text": fmt_num(x.get("negative")), "sub": f"负面率 {fmt_pct(x.get('neg_rate'), 0)}"}
                                             for x in pains])),
            kit.block("卖点（正面提及最多）", kit.bars([{"label": x["topic"], "value": x.get("positive") or 0, "tone": "good",
                                              "text": fmt_num(x.get("positive"))} for x in drivers])))
        quotes = kit.table(["主题", "Amazon 摘要"], [[x["topic"], x["sample"]] for x in pains[:6] if x.get("sample")])
        voc_body += kit.details("痛点主题的 Amazon 摘要（摘要综合正反两面，不全是差评）", quotes) if any(x.get("sample") for x in pains) else ""
    else:
        voc_body = kit.note("这次没取到买家声音。")
    body.append(kit.section("差异化机会", voc_body, n="④",
                          desc=f"取了 {voc.get('asked', 0)} 个头部竞品，{voc.get('products_covered', 0)} 个有买家声音；骂得最多的就是改良方向"))

    lines_rows = [[l["label"], kit.Cell(("" if l.get("key") == "price" else "−") + fmt_num(l.get("value"), 2), num=True),
                   kit.pill(l["basis"], _BASIS_TONE.get(l["basis"])) if l.get("basis") else "", kit.Cell(l.get("note") or "", "muted")]
                  for l in profit.get("lines") or []]
    lines_rows.append([kit.Cell("单件利润", strong=True),
                       kit.Cell(fmt_num(profit.get("unit_profit"), 2), "bad" if (profit.get("unit_profit") or 0) < 0 else None,
                              num=True, strong=True),
                       "", f"毛利率 {fmt_pct(profit.get('margin'))}"])
    scen = profit.get("scenarios") or []
    fxi = sourcing.get("fx") or {}
    src_items = sourcing.get("items") or []
    payback = "—" if profit.get("payback_months") is None else f"{fmt_num(profit.get('payback_months'), 1)} 个月"
    body.append(kit.section(
        "利润测算",
        kit.note("缺项：" + "；".join(profit["missing"]), "warn") if profit.get("missing") else "",
        kit.table(["项目", f"金额（{cur}）", "来源", "说明"], lines_rows),
        kit.block("三档月销（单品）", kit.table(
            ["情景", "月销", f"月销售额（{cur}）", f"月利润（{cur}）", "依据"],
            [[s["label"], fmt_num(s.get("units")), fmt_num(s.get("revenue")),
              kit.Cell(fmt_num(s.get("monthly_profit")), "bad" if (s.get("monthly_profit") or 0) < 0 else None),
              kit.Cell(s.get("note") or "", "muted")] for s in scen], num_cols=(1, 2, 3))),
        kit.note(kit.raw(
            f"首批备货 {kit.esc(fmt_num(profit.get('stock_months'), 1))} 个月约需 "
            f"<b>{kit.esc(_money(profit.get('first_batch_capital'), cur))}</b>，回本约 <b>{kit.esc(payback)}</b>")),
        kit.para(f"汇率：1 {fxi['currency']} = {fxi['rate']:.4f} CNY（{fxi.get('updated') or ''}{'，旧汇率' if fxi.get('stale') else ''}）")
        if fxi.get("rate") else "",
        kit.details(f"1688「{sourcing.get('term') or ''}」同款 {len(src_items)} 个，中位价 ¥{fmt_num(sourcing.get('median_cny'), 2)}",
                  kit.table(["标题", "价格（CNY）", "起订量", "店铺"],
                          [[kit.raw(f'<a href="{kit.esc(i["url"])}" target="_blank" rel="noreferrer">{kit.esc(i.get("title"))}</a>')
                            if str(i.get("url") or "").startswith(("http://", "https://")) else i.get("title"),
                            fmt_num(i.get("price_cny"), 2), fmt_num(i.get("moq")), i.get("store")] for i in src_items[:12]],
                          num_cols=(1, 2))) if src_items else "",
        n="⑤", desc="单件利润 = 售价 − 佣金 − FBA − 采购 − 头程 − 广告 − 退货"))

    if risk.get("patents_checked"):
        patents = risk.get("patents") or []
        risk_body = kit.table(["公开号", "标题", "申请人", "公开日"],
                            [[p["publication_no"], p["title"], kit.Cell(p.get("applicant"), "muted"), p.get("publication_date")]
                             for p in patents[:15]], num_cols=(3,), nowrap_cols=(0,), empty="没查到相关专利")
        risk_desc = f"相关专利 {len(patents)} 件，近 5 年 {risk.get('recent_patents') or 0} 件；命中不等于侵权，立项前逐一比对外观和结构"
    else:
        risk_body, risk_desc = kit.note("这次没查专利。"), ""
    body.append(kit.section("风险排查", risk_body, n="⑥", desc=risk_desc))

    if r.get("cross"):
        from app.services import cross_source
        body.append(cross_source.to_html(r["cross"], title="交叉验证", n="⑦"))

    body.append(kit.section("数据声明", kit.bullets(
        [_disclosure(r, cur) + _usage(r) + "。",
         "「实测」是数据源原值，「估算」按写明的规则推算，「用户」是你在画像里填的。评分规则写在每一行。"]
        + [f"取数提示：{w}" for w in r.get("warnings") or []])))

    verdict = _VERDICT.get(score.get("verdict") or "", (score.get("verdict_text") or "—", None))
    vt = (score.get("verdict_text") or "")
    vt = vt.split("：", 1)[1] if "：" in vt else ""
    return kit.page(
        f"选品评估：{inp.get('name') or inp['node_id']}",
        body,
        kicker=f"{inp['site']} · 主关键词 {kw.get('main') or '—'} · 类目节点 {inp['node_id']}",
        verdict=verdict, verdict_text=vt,
        score=score.get("total") if score.get("total") is not None else "—",
        score_tone=_score_tone(score.get("total")),
        meta=f"数据源 {r.get('source_label')} · 生成于 {kit.fmt_time(r.get('generated_at'))} · {_usage(r)}",
    )
