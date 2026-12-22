"""产品定义（规格级选品）：一个品类的头部商品 → 参数口径 → 逐个读参数 → 分段算供给 / 销量 / 差评 / 外观 → 产品定义书。

数字全部由程序算（analyze / voc / looks 的纯函数），模型只做三件程序做不了的事：定口径、从原文读参数、写定义书；
每一步的输出都被程序校验（extract.clean_* / voc.clean_map / definition.clean_definition）。

扣点（Sorftime）：找类目 1（填 nodeId 时 0）+ 类目 Top100 10 + 每个样本商品原文 1 + 每个看差评的商品 5。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from app.services.insight import ai, common as C, doc as D, fetch, jobs, keyword_sources, metrics as M
from app.services.insight import reviews as RV
from app.services.insight.spec import analyze as AN, attrs as A, definition as DF, extract as EX, looks as LK, voc as VC
from app.services.selection import parse as SP

MODULE = "tools"
SAMPLE_DEFAULT, SAMPLE_MIN, SAMPLE_MAX = 40, 10, 100
REVIEW_DEFAULT, REVIEW_MAX = 10, 20
MIN_RECORDS = 8
MATRIX_PARAMS = 2

STEPS = [("fetch", "取头部商品和原文"), ("schema", "AI 定参数口径"), ("fill", "逐个商品读参数"),
         ("voc", "差评按参数归因"), ("looks", "主图看外观"), ("compute", "程序分段计算"), ("ai", "AI 写产品定义书")]


# ── 参数 ────────────────────────────────────────────────────────────────────

def _int(value: Any, name: str, lo: int, hi: int, default: int) -> int:
    x = C.opt_number(value, name, lo, hi)
    return default if x is None else int(x)


def validate(p: Dict[str, Any]) -> Dict[str, Any]:
    query = re.sub(r"\s+", " ", str(p.get("query") or p.get("category") or p.get("keyword") or p.get("asin") or "")).strip()
    if not query:
        raise ValueError("填一个品类词、类目 nodeId，或一个 ASIN（用它所在的类目）")
    if len(query) > 120:
        raise ValueError("品类词太长（最多 120 个字符）")
    return {
        "query": query, "site": C.site(p.get("site") or p.get("marketplace") or p.get("country")),
        "sample": _int(p.get("sample"), "样本商品数", SAMPLE_MIN, SAMPLE_MAX, SAMPLE_DEFAULT),
        "review_top": _int(p.get("review_top"), "看差评的商品数", 0, REVIEW_MAX, REVIEW_DEFAULT),
        "vision": p.get("vision") is not False and str(p.get("vision")).lower() not in ("false", "0", "off"),
        "purchase_cny": C.opt_number(p.get("purchase_cny"), "采购价", 0, 1e6),
        "freight_cny": C.opt_number(p.get("freight_cny"), "头程", 0, 1e6),
        "ad_share": C.opt_number(p.get("ad_share"), "广告占比", 0, 80) if p.get("ad_share") not in (None, "") else 15.0,
        "referral_rate": C.opt_number(p.get("referral_rate"), "佣金比例", 0, 50) if p.get("referral_rate") not in (None, "") else 15.0,
    }


def estimate(p: Dict[str, Any]) -> int:
    try:
        v = validate(p)
    except ValueError:
        v = {"query": "x", "sample": SAMPLE_DEFAULT, "review_top": REVIEW_DEFAULT}
    find = 0 if re.fullmatch(r"\d{4,}", v["query"]) else 1
    return (find + fetch.cost_of(["category_products"]) + v["sample"] * fetch.cost_of(["product_content"])
            + v["review_top"] * fetch.cost_of(["product_reviews"]))


def title(p: Dict[str, Any]) -> str:
    return f"{p['query']} · 样本 {p['sample']} · {p['site']}"


# ── 取数 ────────────────────────────────────────────────────────────────────

async def _fetch(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    site = p["site"]
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("fetch", "running")
        node, cname, err = await RV._resolve(s, p["query"], site)
        if not node:
            raise RuntimeError(s.unreachable(err) or f"{err}。可以直接填类目 nodeId，或填一个这个类目里的 ASIN")
        data, err = await s.call("category_products", {"node_id": node, "amz_site": site})
        prods = SP.products(data) if data else []
        if not prods:
            raise RuntimeError(s.unreachable(err) or f"类目 {node} 取不到 BestSeller 商品（{(err or '未返回数据')[:120]}）")
        # 同一 ASIN 只计一次销量，也只查一次原文。
        unique = {}
        for product in sorted(prods, key=lambda x: -(x.get("units") or 0)):
            unique.setdefault(product["asin"], product)
        if len(unique) != len(prods):
            ctx.warn(f"类目中有 {len(prods) - len(unique)} 行重复 ASIN，按月销从高到低保留每个商品的第一行")
        picked = list(unique.values())[:p["sample"]]
        contents = await s.many([("product_content", {"asin": x["asin"], "amz_site": site}) for x in picked])
        records, missed = [], []
        for x, (c, e) in zip(picked, contents):
            if isinstance(c, dict) and c.get("asin") and str(c["asin"]).strip().upper() != x["asin"]:
                missed.append(f"{x['asin']} 原文 ASIN 不匹配")
                ctx.warn(f"{x['asin']} 原文 ASIN 不匹配，已排除该商品")
            elif isinstance(c, dict) and (c.get("property") or c.get("product_info") or c.get("description")):
                records.append(A.record(c, base=x))
            else:
                missed.append(f"{x['asin']} {(e or '没有原文')[:40]}")
        if len(records) < MIN_RECORDS:
            raise RuntimeError(s.unreachable(*(e for _, e in contents)) or
                               f"取到原文的商品只有 {len(records)} 个（至少要 {MIN_RECORDS} 个才分得了段）：{'；'.join(missed[:4])}")
        ctx.step("fetch", "ok" if not missed else "partial", f"{len(missed)} 个商品没取到原文" if missed else "")
        # 差评：月销最高、评论够多的前 K 个
        voc_asins = [r["asin"] for r in records if (r.get("reviews") or 0) >= RV.MIN_REVIEWS][:p["review_top"]]
        neg: Dict[str, List[Dict[str, Any]]] = {}
        if voc_asins:
            got = await s.many([RV._rv(a, site, "Negative") for a in voc_asins])
            neg = {a: M.review_rows(d) for a, (d, _e) in zip(voc_asins, got) if d}
        return {"node": node, "category": cname or node, "all": list(unique.values()), "records": records, "missed": missed,
                "neg": neg, "calls": list(s.calls), "spent": s.spent()}


# ── 主流程 ──────────────────────────────────────────────────────────────────

async def run(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    site, cur = p["site"], C.currency(p["site"])
    # 这份报告离了 AI 不成立（口径、读参数、定义书都靠它）：先确认 AI 答得上来，再去扣数据源的点
    ctx.step("fetch", "running", "先确认 AI 能用…")
    why = await ai.preflight()
    if why:
        ctx.step("fetch", "error", "AI 用不了，没有取数")
        raise RuntimeError(f"AI 现在用不了，还没扣数据源的点：{why[:200]}。换一个智能体（表单里「谁来分析」）再试")
    got = await _fetch(ctx, p)
    records: List[Dict[str, Any]] = got["records"]
    by = {r["asin"]: r for r in records}

    ctx.step("schema", "running")
    schema, err = await EX.define(records, got["category"])
    if not schema["params"]:
        ctx.step("schema", "error", err or "")
        raise RuntimeError(f"AI 没定出这个品类的参数口径（{err}），换个智能体或稍后重试")
    ctx.step("schema", "ok", "、".join(x["name"] for x in schema["params"]))

    ctx.step("fill", "running")
    rows, fill_errors = await EX.fill(records, schema)
    for e in fill_errors:
        ctx.warn(e)
    ctx.step("fill", "partial" if fill_errors else "ok", "；".join(fill_errors)[:300])

    labels = {x["key"]: AN.labels_for(x, rows) for x in schema["params"]}

    # 差评归因
    voc_rows: List[Dict[str, Any]] = []
    topic_counts: List[Dict[str, Any]] = []
    voc_note = ""
    if got["neg"]:
        ctx.step("voc", "running")
        order = [a for a in got["neg"] if got["neg"][a]]
        pool, owners = RV._pool({a: {"neg": got["neg"][a]} for a in order}, order, "neg")
        tn = await RV.tag(pool, "n", "差评（1~3 星）", owners)
        topics, hits = RV.assign(pool, "n", tn.get("data"))
        topic_counts = RV.tally(pool, "n", tn.get("data"))
        tmap, merr = await VC.map_topics([t for t in topics if hits.get(t)], schema)
        voc_rows = VC.by_segment(hits, owners, tmap, labels)
        voc_note = f"{len(order)} 个商品的 {len(pool)} 条差评"
        bad = tn.get("error") or merr
        ctx.step("voc", "ok" if topic_counts and not bad else ("partial" if topic_counts else "error"), (bad or "")[:300])
        if bad:
            ctx.warn(f"差评归因：{bad}"[:300])
    else:
        ctx.step("voc", "skipped", "没选看差评" if not p["review_top"] else "头部商品没取到差评")

    # 外观
    looks: Dict[str, Dict[str, str]] = {}
    looks_note = ""
    if p["vision"]:
        ctx.step("looks", "running")
        looks, looks_note = await LK.see(records)
        ctx.step("looks", "ok" if looks and not looks_note else ("partial" if looks else "skipped"), looks_note or "")
    else:
        looks_note = "没开看主图"
        ctx.step("looks", "skipped", looks_note)

    ctx.step("compute", "running")
    today = M.beijing_today()
    # 覆盖够的在前、按「分得开销量」排；覆盖不足的排最后（只供参考）
    segs = sorted((AN.segments(x, records, rows, today) for x in schema["params"]), key=lambda s: (not s["reliable"], -s["spread"]))
    seg_by = {s["key"]: s for s in segs}
    params_by = {x["key"]: x for x in schema["params"]}
    matrices = [AN.price_matrix(params_by[s["key"]], records, rows) for s in segs if s["segments"] and s["reliable"]][:MATRIX_PARAMS]
    trend = AN.new_vs_old(schema, records, rows, today)
    feats = AN.feature_coverage(schema["features"], records, rows, today)
    colors = LK.clusters(looks, records, "color") if looks else []
    styles = LK.clusters(looks, records, "style") if looks else []
    shapes = LK.clusters(looks, records, "shape") if looks else []
    med_price = AN._median([r.get("price") for r in records])
    ctx.step("compute", "ok")

    # 定义书
    facts = _facts(got, records, schema, segs, matrices, trend, feats, voc_rows, topic_counts, colors, styles, cur)
    ctx.step("ai", "running")
    weak = {s["key"]: f"{s['covered']}/{len(records)}" for s in segs if not s["reliable"]}
    written = await DF.write(facts, schema, schema["features"] + [t["topic"] for t in topic_counts], med_price, weak)
    definition = written.get("definition")
    ctx.step("ai", "ok" if definition else "error", (written.get("error") or "")[:300])
    econ = None
    if definition:
        econ = await _economics(definition["price"]["target"], records, p, cur)

    doc = _doc(p, got, records, schema, segs, matrices, trend, feats, voc_rows, voc_note, topic_counts,
               looks_note, colors, styles, shapes, definition, written, econ, rows, by, cur)
    src = keyword_sources.get("sorftime")
    extra = ["参数优先从商品属性表换算，再用 AI 读数。两者都缺时可按标题中的明确单位补容量或功率。样本表标出来源。"]
    doc["sections"].append(C.declaration(src.label, got["spent"], got["calls"], extra, unit=src.unit))
    doc["meta"] = (f"数据源 {src.label} · 站点 {site} · 约扣 {got['spent']} {src.unit}"
                   + (f" · AI {written['provider']}" if written.get("provider") else ""))
    return {"doc": doc, "facts": facts, "ai": {"text": "", "provider": written.get("provider"), "error": written.get("error")},
            "calls": got["calls"], "spent": got["spent"], "definition": definition, "schema": schema,
            "warnings": list(ctx.warnings), "listing_handoff": _handoff(definition, segs, records, site)}


async def _economics(price: Optional[float], records: Sequence[Dict[str, Any]], p: Dict[str, Any], cur: str) -> Dict[str, Any]:
    """同价位（目标价 ±20%）竞品 FBA 费中位数；采购 / 头程按人民币填、按汇率折成站点币种。"""
    from app.services.selection import fx
    near = [r.get("fba_fee") for r in records if price and r.get("price") and abs(r["price"] - price) <= price * 0.2]
    fba = AN._median(near) or AN._median([r.get("fba_fee") for r in records])
    rate = None
    if p.get("purchase_cny") is not None or p.get("freight_cny") is not None:
        rate = (await fx.cny_per(cur)).get("rate")
    conv = (lambda v: round(v / rate, 2) if (v is not None and rate) else None)
    out = DF.unit_economics(price=price, fba=fba, referral_rate=p["referral_rate"], purchase=conv(p.get("purchase_cny")),
                            freight=conv(p.get("freight_cny")), ad_share=p["ad_share"])
    if (p.get("purchase_cny") is not None or p.get("freight_cny") is not None) and not rate:
        out["missing"].append("汇率没取到，人民币折不成站点币种")
    out["rate"] = rate
    return out


def _handoff(definition: Optional[Dict[str, Any]], segs: Sequence[Dict[str, Any]], records: Sequence[Dict[str, Any]],
             site: str) -> Optional[Dict[str, Any]]:
    """交给 Listing 工作台：参照商品 = 定义书第一条规格所在段里月销最高的那个（做主图 / 文案的参照），没有就用样本第一名。"""
    if not definition:
        return None
    ref = records[0]["asin"] if records else ""
    lines = [f"- {s['name']}：{s['value']}{s.get('unit') or ''}（{s['why']}）" for s in definition["specs"]]
    feats = definition["features"]
    desc = "\n".join(filter(None, [
        definition.get("positioning"), "规格：", *lines,
        ("必备功能：" + "、".join(feats.get("must") or [])) if feats.get("must") else "",
        ("差异化：" + "、".join(feats.get("differentiate") or [])) if feats.get("differentiate") else "",
        ("外观：" + definition["looks"]["direction"]) if definition["looks"].get("direction") else "",
        (f"目标售价：{definition['price']['target']}") if definition["price"].get("target") else "",
    ]))
    return {"asin": ref, "marketplace": site, "product_name": (definition.get("positioning") or "")[:120],
            "description": desc[:3000], "selling_points": "\n".join(definition.get("selling_points") or []),
            "target_audience": ""}


# ── 给模型的事实包 ──────────────────────────────────────────────────────────

def _facts(got, records, schema, segs, matrices, trend, feats, voc_rows, topic_counts, colors, styles, cur) -> Dict[str, Any]:
    def seg_line(s: Dict[str, Any], unit: str) -> str:
        # 一两个商品的段：占比是那一两个商品自己的成绩，算出来的机会指数（常常很高）会被模型当成机会 —— 不给数
        index = (f"机会指数 {s['index']}" if s["products"] >= AN.MIN_SEGMENT
                 else f"只有 {s['products']} 个商品，是个别商品的成绩，不算机会指数")
        return (f"{s['label']}{unit}：{s['products']} 个商品（供给 {s['supply_share']}%），销量占 {s['unit_share']}%，"
                f"{index}，价格中位 {s['median_price']} {cur}，评分 {s['avg_rating']}，新品 {s['new']} 个（卖起来的 {s['new_winners']}）")
    return {
        "类目": got["category"], "样本": f"类目 Top 里月销最高的 {len(records)} 个商品",
        "样本价格中位": AN._median([r.get("price") for r in records]), "币种": cur,
        "参数口径": [{"key": x["key"], "name": x["name"], "type": x["type"], "unit": x.get("unit") or "", "options": x.get("options")}
                 for x in schema["params"]],
        "参数分段": {s["name"] + ("（覆盖不足，只供参考，不要据此定规格）" if not s["reliable"] else ""):
                     {"覆盖": f"{s['covered']}/{len(records)}", "销量最集中": s["lead"], "空白段": s["gaps"],
                      "各段": [seg_line(x, s["unit"]) for x in s["segments"]]} for s in segs},
        "价格带×参数（格内为销量占比%）": [{"参数": m["name"], "行": [{"价格带": r["band"], **{k: v["unit_share"] for k, v in r["cells"].items()}}
                                                     for r in m["rows"]]} for m in matrices],
        "新品vs老品": [(f"{t['name']}：新品中位 {t['new']}、老品中位 {t['old']}{t.get('unit') or ''}" if t["type"] == "number" else
                     f"{t['name']}：新品最多是 {t['new']}（{t['new_share']}%），老品最多是 {t['old']}（{t['old_share']}%）")
                    + f"（新品 {t['n_new']} 个 / 老品 {t['n_old']} 个）" for t in trend],
        "功能覆盖": [f"{f['feature']}（{AN.tier(f['share'])}）：{f['share']}% 商品有，占 {f['unit_share']}% 销量，"
                 f"卖起来的新品 {f['winners']}/{f['winners_total']} 有" for f in feats],
        "差评主题": [f"{t['topic']}：{t['count']} 条（{t['share']}%）" for t in topic_counts[:10]],
        "差评按参数段": [f"{v['topic']} → {v['param']}" + ("" if v["reliable"] else "（各段多是单个商品，看不出参数规律）") + "："
                    + "；".join(f"{r['segment']} 段 {r['rate']}%（{r['topic']}/{r['reviews']} 条，{r['products']} 个商品）"
                               for r in v["segments"]) for v in voc_rows[:8]],
        "外观-颜色": [f"{c['name']}：{c['products']} 个，销量占 {c['unit_share']}%，评分 {c['avg_rating']}" for c in colors],
        "外观-风格": [f"{c['name']}：{c['products']} 个，销量占 {c['unit_share']}%，评分 {c['avg_rating']}" for c in styles],
    }


# ── 报告文档 ────────────────────────────────────────────────────────────────

def _v(value: Any, unit: str = "") -> str:
    """数值按大小留位数（1.0433 kg → 1.04 kg，22.225 cm → 22.2 cm，1500 W → 1500 W）。"""
    if value is None or value == "":
        return "—"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    a = abs(value)
    digits = 2 if a < 10 else (1 if a < 100 else 0)
    return f"{round(value, digits):g}{unit}"


def _doc(p, got, records, schema, segs, matrices, trend, feats, voc_rows, voc_note, topic_counts,
         looks_note, colors, styles, shapes, definition, written, econ, rows, by, cur) -> Dict[str, Any]:
    gaps = [(s, g) for s in segs for g in s["gaps"]]
    if gaps:
        s, g = gaps[0]
        verdict = {"label": f"有空白段：{s['name']} {g}{s['unit']}", "tone": "good"}
        vtext = f"共 {len(gaps)} 个空白段（销量占比明显高于商品数占比、商品还不多）"
    else:
        verdict = {"label": "没有明显的空白段", "tone": "warn"}
        vtext = "各参数段的销量和商品数大体相称：要靠功能、外观或差评痛点做出差异"
    secs: List[Dict[str, Any]] = [D.section("结论", [
        D.stats([D.stat("类目", got["category"], f"node {got['node']}"),
                 D.stat("样本商品", f"{len(records)} 个", "类目 Top 里月销最高的（取到原文的）"),
                 D.stat("参数", f"{len(schema['params'])} 个", "、".join(x["name"] for x in schema["params"])[:40]),
                 D.stat("空白段", f"{len(gaps)} 个", "", "good" if gaps else None)]),
    ], desc="参数由 AI 按这个类目的属性表定口径；分段、占比、机会指数全是程序算", key="verdict")]

    secs.append(_definition_section(definition, written, econ, cur))

    # 参数分段
    blocks: List[Dict[str, Any]] = []
    for s in segs:
        if not s["segments"]:
            continue
        gap_set = set(s["gaps"])
        blocks.append(D.table(
            [f"{s['name']}{('（' + s['unit'] + '）') if s['unit'] else ''}", "商品数", "供给占比", "销量占比", "机会指数",
             "月销中位", "价格中位", "平均评分", "新品 / 卖起来的"],
            [[D.cell(x["label"], strong=x["label"] == s["lead"], tone="good" if x["label"] in gap_set else None),
              C.c_num(x["products"]), C.c_pct(x["supply_share"]),
              D.cell(C.p1(x["unit_share"]), x["unit_share"], bar=(x["unit_share"] or 0) / 100),
              (D.cell(C.n2(x["index"]), x["index"], tone="good" if (x["index"] or 0) >= AN.GAP_INDEX else ("bad" if (x["index"] or 1) < 0.7 else None))
               if x["products"] >= AN.MIN_SEGMENT else D.cell("不算", None, tip=f"只有 {x['products']} 个商品，是个别商品的成绩，不算机会指数")),
              C.c_num(x["median_units"]), C.c_num(x["median_price"], 2), C.c_num(x["avg_rating"], 1),
              f"{x['new']} / {x['new_winners']}"] for x in s["segments"]],
            title=f"{s['name']} · 覆盖 {s['covered']}/{len(records)} 个商品" + ("" if s["reliable"] else " · 覆盖不足，只供参考"),
            num=[1, 2, 3, 4, 5, 6, 7], nowrap=[0], sheet=f"参数-{s['name']}"[:28]))
    secs.append(D.section("参数分段", blocks, key="params", desc=(
        f"机会指数 = 销量占比 ÷ 供给占比，>1 说明这一段单品卖得比平均好。绿色 = 空白段（指数 ≥{AN.GAP_INDEX}、供给 ≤{AN.GAP_SUPPLY:g}%、"
        f"至少 {AN.MIN_SEGMENT} 个商品）；不到 {AN.MIN_SEGMENT} 个商品的段是个别商品的成绩，不算机会指数（表里写「不算」，「—」仍只表示数据源没给）；加粗 = 销量最集中的段。新品 = 上架不满 {AN.NEW_MONTHS} 个月；卖起来的 = 月销 ≥ 样本中位数。"
        f"参数按「分得开销量」的程度排序；读得到的商品不到 {AN.MIN_COVERAGE:g}% 的参数排最后、只供参考")))

    if matrices:
        mblocks = []
        for m in matrices:
            mblocks.append(D.table(["价格带 \\ " + m["name"], *m["segments"]],
                                   [[r["band"], *[D.cell(f"{C.p1(r['cells'][k]['unit_share'])}" + (f" · {r['cells'][k]['products']}" if r['cells'][k]['products'] else ""),
                                                         r["cells"][k]["unit_share"], bar=(r["cells"][k]["unit_share"] or 0) / 100)
                                                  for k in m["segments"]]] for r in m["rows"]],
                                   title=f"价格带 × {m['name']}", num=list(range(1, len(m["segments"]) + 1)),
                                   nowrap=[0], sheet=f"价格x{m['name']}"[:28]))
        secs.append(D.section("价格带 × 参数", mblocks, key="matrix",
                              desc=f"每格 = 这个价格带、这一段的月销占全部样本月销的比例 · 商品数。价格带按样本价格四分位切（{cur}）"))

    secs.append(D.section("新品往哪走", [D.table(
        ["参数", "新品", "老品", "新品 / 老品个数"],
        [[D.cell(t["name"], strong=True),
          _v(t["new"], t.get("unit") or "") + (f"（{C.p1(t['new_share'])}）" if t["type"] == "category" and t.get("new_share") is not None else ""),
          _v(t["old"], t.get("unit") or "") + (f"（{C.p1(t['old_share'])}）" if t["type"] == "category" and t.get("old_share") is not None else ""),
          f"{t['n_new']} / {t['n_old']}"] for t in trend],
        num=[], nowrap=[0], sheet="新品vs老品")], key="trend",
        desc=f"数值型看中位数，类别型看最多的那个选项及占比。新品 = 上架不满 {AN.NEW_MONTHS} 个月；新品少于 3 个时参考意义有限"))

    if feats:
        secs.append(D.section("功能点", [D.table(
            ["功能", "层级", "商品占比", "销量占比", "卖起来的新品里有"],
            [[D.cell(f["feature"], strong=True), D.cell(AN.tier(f["share"]), tone="brand" if AN.tier(f["share"]) == "必备" else None),
              D.cell(C.p1(f["share"]), f["share"], bar=(f["share"] or 0) / 100), C.c_pct(f["unit_share"]),
              f"{f['winners']}/{f['winners_total']}"] for f in feats],
            num=[2, 3], nowrap=[0, 1], sheet="功能点")], key="features",
            desc="必备 = ≥70% 商品都有（没有就吃亏）；常见 30~70%；少见 <30%（可能是差异化，也可能是没人要——看销量占比）"))

    if topic_counts:
        vb: List[Dict[str, Any]] = []
        if voc_rows:
            vb.append(D.table(["差评问题", "对应参数", "差评条数", "最严重的段", "最轻的段"],
                              [[D.cell(v["topic"], strong=True, sub=None if v["reliable"] else "各段多是单个商品，看不出参数规律",
                                       tone=None if v["reliable"] else "muted"), seg_name(v["param"], segs),
                                C.c_num(v["count"]), _rate_cell(v, v["worst"], "bad" if v["reliable"] else None),
                                _rate_cell(v, v["best"], "good" if v["reliable"] else None)]
                               for v in voc_rows], num=[2], nowrap=[0, 1], sheet="差评x参数"))
        else:
            vb.append(D.note("差评主题都没对上参数（多是物流、做工偶发这类），按参数段看不出差别。", "muted"))
        vb.append(D.table(["差评主题", "条数", "占比", "平均星级", "代表评论"],
                          [[D.cell(t["topic"], strong=True), C.c_num(t["count"]), C.c_pct(t["share"]),
                            C.c_num(t["avg_star"], 1), D.cell(t["sample"], tone="muted")] for t in topic_counts],
                          num=[1, 2, 3], nowrap=[0], sheet="差评主题", hide=[4]))
        secs.append(D.section("差评按参数", vb, key="voc",
                              desc=f"{voc_note}。「最严重的段」= 这个问题在那一段的差评里占比最高（只拿至少 {VC.MIN_PRODUCTS} 个商品的段比）；"
                                   "只说明相关，不等于改了参数就能消掉这类差评。看差评的商品越多，这里越可信"))

    look_blocks: List[Dict[str, Any]] = []
    if colors or styles:
        def bars_of(rows_: List[Dict[str, Any]], title_: str) -> Dict[str, Any]:
            return D.bars([{"label": c["name"], "value": c["unit_share"] or 0, "text": C.p1(c["unit_share"]),
                            "sub": f"{c['products']} 个 · 评分 {C.n1(c['avg_rating'])}"} for c in rows_],
                          title=title_, muted="销量占比；sub 是商品数和平均评分")
        look_blocks.append(D.two([bars_of(colors, "颜色")], [bars_of(styles, "风格")]))
        if shapes:
            look_blocks.append(D.table(["形态", "商品数", "供给占比", "销量占比", "机会指数", "平均评分"],
                                       [[c["name"], C.c_num(c["products"]), C.c_pct(c["supply_share"]), C.c_pct(c["unit_share"]),
                                         C.c_num(c["index"], 2), C.c_num(c["avg_rating"], 1)] for c in shapes[:8]],
                                       num=[1, 2, 3, 4, 5], sheet="外观形态"))
    if looks_note:
        look_blocks.append(D.note(looks_note, "warn" if colors or styles else "muted"))
    secs.append(D.section("外观", look_blocks, key="looks", desc="主图交给看图模型按固定选项归类，销量占比由程序数"))

    sample_head = ["#", "ASIN", "价格", "月销", "评分", "上架", *[x["name"] for x in schema["params"]], "功能点"]
    sample_rows = []
    for i, r in enumerate(records):
        vals = (rows.get(r["asin"]) or {}).get("values", {})
        src = (rows.get(r["asin"]) or {}).get("src", {})
        sample_rows.append([str(i + 1), C.c_product((r.get("title") or "")[:60], r["asin"], p["site"]),
                            C.c_num(r.get("price"), 2), C.c_num(r.get("units")), C.c_num(r.get("rating"), 1),
                            str(r.get("online_date") or "—")[:10],
                            *[D.cell(_v(vals.get(x["key"]), x.get("unit") or ""), tip=src.get(x["key"]),
                                     sub="标题" if src.get(x["key"]) == "标题" else None) for x in schema["params"]],
                            D.cell("、".join((rows.get(r["asin"]) or {}).get("features", [])), tone="muted")])
    secs.append(D.section("样本商品", [D.table(sample_head, sample_rows, num=[2, 3, 4], nowrap=[0, 1], sheet="样本商品",
                                            hide=[len(sample_head) - 1])],
                          key="sample", desc="悬停可看参数来源。属性表和标题由程序按单位换算，模型表示 AI 从商品原文中读取。"))

    return {"title": f"产品定义：{got['category']}", "kicker": f"深度分析 · {p['site']} · 样本 {len(records)} 个商品",
            "verdict": verdict, "verdict_text": vtext, "sections": secs}


def seg_name(key: str, segs: Sequence[Dict[str, Any]]) -> str:
    return next((s["name"] for s in segs if s["key"] == key), key)


def _rate_cell(v: Dict[str, Any], seg: Optional[str], tone: Optional[str]) -> Dict[str, Any]:
    r = next((x for x in v["segments"] if x["segment"] == seg), None) if seg else None
    if not r:
        return D.cell("—")
    return D.cell(f"{seg} · {C.p1(r['rate'])}", r["rate"], tone=tone, sub=f"{r['topic']}/{r['reviews']} 条 · {r.get('products', '?')} 个商品")


def _definition_section(definition, written, econ, cur) -> Dict[str, Any]:
    if not definition:
        return D.section("产品定义书", [D.note(f"这次没写成：{written.get('error') or '未知原因'}。下面的数据不受影响，可以换个智能体重跑。", "warn")],
                         key="definition")
    blocks: List[Dict[str, Any]] = []
    if definition["positioning"]:
        blocks.append(D.md(f"**定位**：{definition['positioning']}"))
    if definition["specs"]:
        blocks.append(D.table(["参数", "建议", "理由", "依据"],
                              [[D.cell(s["name"], strong=True), D.cell(_v(s["value"], s.get("unit") or ""), tone="brand", strong=True),
                                s["why"], D.cell("；".join(s["evidence"]), tone="muted")] for s in definition["specs"]],
                              nowrap=[0, 1], sheet="定义-规格", title="规格"))
    f = definition["features"]
    lines = []
    for label, key in (("必备", "must"), ("差异化", "differentiate"), ("不做", "skip")):
        if f.get(key):
            lines.append(f"- **{label}**：{'、'.join(f[key])}")
    if definition["looks"].get("direction"):
        lines.append(f"- **外观**：{definition['looks']['direction']}" + (f"（{definition['looks']['why']}）" if definition["looks"].get("why") else ""))
    if definition["price"].get("target"):
        lines.append(f"- **目标售价**：{C.money(definition['price']['target'], cur)}" + (f"（{definition['price']['why']}）" if definition["price"].get("why") else ""))
    if definition["selling_points"]:
        lines.append("- **卖点**：" + "；".join(definition["selling_points"]))
    if lines:
        blocks.append(D.md("\n".join(lines)))
    if econ:
        if econ.get("lines"):
            blocks.append(D.table(["单件利润", cur], [[x["label"], C.c_num(x["value"], 2) if x["value"] is not None else "—"] for x in econ["lines"]]
                                  + ([[D.cell("净利", strong=True), D.cell(f"{C.n2(econ['profit'])}（{C.p1(econ['margin'])}）", econ["profit"],
                                                                           tone="good" if (econ["profit"] or 0) > 0 else "bad", strong=True)]] if econ["ok"] else []),
                                  num=[1], sheet="定义-利润", title="单件利润（站点币种）"))
        if econ.get("missing"):
            blocks.append(D.note("净利还算不了，缺：" + "；".join(econ["missing"]), "muted"))
    if definition["risks"]:
        blocks.append(D.md("**风险**\n" + "\n".join(f"- {r}" for r in definition["risks"])))
    if definition["inferences"]:
        blocks.append(D.note("以下是推断，没有数据直接证明：" + "；".join(definition["inferences"]), "warn"))
    if definition["dropped"]:
        blocks.append(D.note("AI 写的这些建议被程序拦下了：" + "；".join(definition["dropped"]), "muted"))
    return D.section("产品定义书", blocks, key="definition",
                     desc="AI 只依据下面程序算好的数写建议，每条规格都要带依据；推断单独标出")


jobs.register(jobs.Kind(
    key="deep_spec", label="产品定义（规格级选品）", group="deep", steps=STEPS,
    run=run, validate=validate, estimate=estimate, title=title,
    source_note="要商品属性表原文和评论原文，目前只有 Sorftime 给（product_content / product_reviews）",
    extra={"module": MODULE}))
