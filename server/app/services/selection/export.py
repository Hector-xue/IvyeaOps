"""选品报告导出：Markdown（历史和下载用同一份）、Excel（每一步一张表，数字原样可再算）。"""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

from app.services.selection.sop import fmt_num, fmt_pct

STATUS_ZH = {"ok": "完成", "partial": "部分取到", "nodata": "没取到", "error": "出错", "skipped": "跳过",
             "pending": "等待", "running": "进行中"}
MONTH_ZH = {str(i): f"{i} 月" for i in range(1, 13)}


def _money(value: Optional[float], cur: str) -> str:
    return "—" if value is None else f"{value:,.2f} {cur}"


def _table(head: List[str], rows: List[List[Any]]) -> str:
    if not rows:
        return "_没有数据_\n"
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in r) + " |")
    return "\n".join(out) + "\n"


def to_markdown(r: Dict[str, Any]) -> str:
    inp, score = r["input"], r["score"]
    cur = inp["currency"]
    mk, comp, kw = r.get("market") or {}, r.get("competition") or {}, r.get("keywords") or {}
    voc, profit, risk = r.get("voc") or {}, r.get("profit") or {}, r.get("risk") or {}
    lines: List[str] = [
        f"# 选品评估：{inp.get('name') or inp['node_id']}（{inp['site']}）", "",
        f"**结论：{score['verdict_text']}** · 总分 {score['total'] if score['total'] is not None else '—'}", "",
        f"数据源 {r.get('source_label')} · 主关键词「{kw.get('main') or '—'}」· 类目节点 {inp['node_id']} · "
        f"生成于 {r.get('generated_at') or ''} · 本次约扣 {r.get('spent', 0)} 点", "",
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
        ["Top100 月销量", fmt_num(mk.get("top100_units"))],
        ["Top100 月销售额", _money(mk.get("top100_revenue"), cur)],
        ["Top100 均价", _money(mk.get("avg_price"), cur)],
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
        ["Top100 平均评论数", fmt_num(comp.get("avg_reviews"))],
        ["评论 ≤300 的产品销量占比", fmt_pct(comp.get("low_review_share"))],
        ["有 A+ 的比例", fmt_pct(comp.get("a_plus_share"))],
        ["有视频的比例", fmt_pct(comp.get("video_share"))],
    ])]
    lines += ["价格带（Top100 按价格等分五档）", "", _table(
        ["价格区间", "商品数", "销量占比", "效率", "FBA 费中位数"],
        [[f"{fmt_num(b['lo'], 2)}–{fmt_num(b['hi'], 2)}", b["count"], fmt_pct(b["share"]),
          fmt_num(b["efficiency"], 2), _money(b["median_fba"], cur)] for b in comp.get("price_bands") or []])]
    lines += ["头部竞品", "", _table(
        ["#", "ASIN", "品牌", "价格", "月销", "评分", "评论", "上架"],
        [[p["rank"], p["asin"], p["brand"], fmt_num(p["price"], 2), fmt_num(p["units"]), fmt_num(p["rating"], 1),
          fmt_num(p["reviews"]), p["online_date"]] for p in (r.get("competitors") or [])[:15]])]

    season = kw.get("season") or {}
    detail = kw.get("detail") or {}
    lines += ["## ③ 需求与流量", "", _table(["指标", "数值"], [
        ["主关键词", kw.get("main") or "—"],
        ["月搜索量", fmt_num(detail.get("search_volume"))],
        ["CPC", _money(detail.get("cpc"), cur)],
        ["点击转化率（90 天）", fmt_pct(detail.get("click_conversion"))],
        ["关键词近 3 个月同比", fmt_pct(kw.get("keyword_yoy"))],
        ["季节性峰谷比", "—" if season.get("ratio") is None else f"{season['ratio']:.1f} 倍"],
        ["旺季", "、".join(MONTH_ZH.get(str(m), str(m)) for m in season.get("peaks") or []) or "无明显旺季"],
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
              f"- 数据来自 {r.get('source_label')}，金额为站点币种 {cur}；Sorftime 的类目数据基于 Top100，长尾分层为周快照。",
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
    sheet("竞品Top100", ["排名", "ASIN", "品牌", "标题", "价格", "月销", "月销售额", "评分", "评论数", "上架日期",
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
    sheet("关键词趋势", ["月份", "搜索量"], [[t["month"], t["volume"]] for t in kw.get("trend") or []])
    sheet("类目趋势", ["月份", "Top100月销量"], [[t["month"], t["units"]] for t in (r.get("market") or {}).get("trend") or []])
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
