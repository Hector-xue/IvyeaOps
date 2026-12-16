"""评论聚类：单个 ASIN / 多个 ASIN 对比 / 类目 TOP 商品的痛点地图（2026-12-16 起三种模式）。

分工和其余深度分析一样：程序取数、数条数和比例，AI 只做它擅长的那一步 —— 给每条评论打主题标签，最后解读。

- 单个 ASIN：差评、好评各一页（各约 100 条），一次就能标完。
- 多个 ASIN（2~5 个，自己的 + 竞品）：所有评论用**同一套主题**标，才能横向比「谁的哪个问题更突出」。
- 类目：品类词 / 类目 nodeId / 一个 ASIN 反查到类目，取 BestSeller 前 N 个商品的差评，
  数每个痛点「波及几个商品」—— 多数商品都有的是品类通病，新品必须先解决。

条数一多（几百条）一次标不完：先从按商品均匀抽的样本里归纳出主题，再按固定主题分批并行标，
主题名不会每批各叫各的。AI 编的主题名 / 不存在的编号程序都丢掉。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.insight import ai, common as C, doc as D, fetch, jobs, metrics as M
from app.services.insight.deep_shared import finish, interpret
from app.services.selection import parse as SP

MODES = {"single": "单个 ASIN", "multi": "多个 ASIN 对比", "category": "类目痛点"}
MAX_ASINS = 5
TOPS = (5, 8, 10)
DEFAULT_TOP = 8
BATCH = 100          # 一次让 AI 标多少条
SAMPLE = 120         # 超过一批时，先从这么多条（按商品均匀抽）里归纳主题
MAX_TOPICS = 8
WIDE = 2             # 「波及」：一个主题在某个商品的差评里至少这么多条，才算这个商品有这个问题
MIN_REVIEWS = 10     # 类目模式跳过评论太少的商品（一页差评凑不出几条）
_SPLIT = re.compile(r"[\s,，;；、]+")

TAG_SCHEMA = ('{"topics": ["主题名（中文，2~8 个字）", …], "tags": {"评论编号": ["主题名", …], …}}\n'
              "主题 3~8 个，概括这批评论在说什么问题（或优点）；每条评论标 0~2 个主题，主题名必须来自 topics。")
TOPIC_SCHEMA = ('{"topics": ["主题名（中文，2~8 个字）", …]}\n'
                "3~8 个，概括这批评论在说什么问题（或优点）；几个商品都有的问题用同一个名字。")
FIXED_SCHEMA = ('{"tags": {"评论编号": ["主题名", …], …}}\n'
                "每条评论标 0~2 个主题，主题名只能从输入的 topics 里选，一个字都不要改；哪个都不沾的不用写。")


# ── 参数 ─────────────────────────────────────────────────────────────────────

def _asin_like(tok: str) -> bool:
    """像 ASIN：10 位字母数字且带数字（B0… / ISBN 都带）。纯字母的 10 个字符多半是英文词。"""
    t = tok.strip().upper()
    return bool(C._ASIN.match(t)) and any(ch.isdigit() for ch in t)


def _asins(raw: Any) -> List[str]:
    items = raw if isinstance(raw, list) else _SPLIT.split(str(raw or ""))
    out: List[str] = []
    for x in items:
        x = str(x).strip()
        if x:
            a = C.asin(x)
            if a not in out:
                out.append(a)
    return out


def _infer(p: Dict[str, Any]) -> str:
    """老参数 / 智能体工具只给一个 asin 或 query：一个 ASIN = 单个，几个 ASIN = 对比，别的文字 = 类目。"""
    if isinstance(p.get("asins"), list) and len(p["asins"]) > 1:
        return "multi"
    text = str(p.get("asin") or p.get("query") or "").strip()
    toks = [t for t in _SPLIT.split(text) if t]
    if toks and all(_asin_like(t) for t in toks):
        return "single" if len(toks) == 1 else "multi"
    return "category" if text and not re.fullmatch(r"[A-Za-z0-9]{10}", text) else "single"


def validate(p: Dict[str, Any]) -> Dict[str, Any]:
    site = C.site(p.get("site") or p.get("country") or p.get("marketplace"))
    mode = p.get("mode") if p.get("mode") in MODES else _infer(p)
    if mode == "single":
        return {"mode": "single", "asin": C.asin(p.get("asin") or p.get("query")), "site": site}
    if mode == "multi":
        asins = _asins(p.get("asins") or p.get("asin") or p.get("query"))
        if len(asins) < 2:
            raise ValueError("多个 ASIN 对比至少填 2 个")
        if len(asins) > MAX_ASINS:
            raise ValueError(f"一次最多对比 {MAX_ASINS} 个 ASIN")
        return {"mode": "multi", "asins": asins, "site": site}
    query = re.sub(r"\s+", " ", str(p.get("query") or p.get("category") or p.get("asin") or "")).strip()
    if not query:
        raise ValueError("填一个品类词、类目 nodeId，或一个 ASIN（用它所在的类目）")
    if len(query) > 120:
        raise ValueError("品类词太长（最多 120 个字符）")
    try:
        top = int(p.get("top") or DEFAULT_TOP)
    except (TypeError, ValueError):
        top = DEFAULT_TOP
    return {"mode": "category", "query": query, "top": top if top in TOPS else DEFAULT_TOP, "site": site}


def title(p: Dict[str, Any]) -> str:
    m = p.get("mode") or "single"
    if m == "multi":
        a = p["asins"]
        return f"对比 {'、'.join(a[:3])}{' 等' if len(a) > 3 else ''} · {p['site']}"
    if m == "category":
        return f"类目 {p['query']} · TOP{p['top']} · {p['site']}"
    return f"{p['asin']} · {p['site']}"


def _says(site: str) -> bool:
    from app.services.insight.market import NO_CUSTOMERS_SAY
    return site not in NO_CUSTOMERS_SAY


def estimate(p: Dict[str, Any]) -> int:
    try:
        v = validate(p)
    except ValueError:
        v = {"mode": "single", "site": "US"}
    say = ["product_customers_say"] if _says(v["site"]) else []
    one = fetch.cost_of(["product_detail", "product_reviews", "product_reviews", *say])
    if v["mode"] == "multi":
        return one * len(v["asins"])
    if v["mode"] == "category":
        find = 0 if re.fullmatch(r"\d{4,}", v["query"]) else 1
        return find + fetch.cost_of(["category_products"]) + v["top"] * fetch.cost_of(["product_reviews", *say])
    return one


# ── 打标签 ───────────────────────────────────────────────────────────────────

def _tag_input(rows: List[Dict[str, Any]], prefix: str) -> List[Dict[str, Any]]:
    return [{"id": f"{prefix}{i}", "star": r["star"], "title": r["title"][:120], "text": r["content"][:280]} for i, r in enumerate(rows)]


def spread(owners: Sequence[str], n: int) -> List[int]:
    """按商品轮流抽 n 条的下标（每个商品先各抽一条，再各抽第二条…），样本里每个商品都有份。"""
    queues: Dict[str, List[int]] = {}
    for i, o in enumerate(owners):
        queues.setdefault(o, []).append(i)
    out: List[int] = []
    while len(out) < n and any(queues.values()):
        for q in queues.values():
            if q and len(out) < n:
                out.append(q.pop(0))
    return sorted(out)


def _topics(data: Any) -> List[str]:
    if not isinstance(data, dict):
        return []
    out: List[str] = []
    for t in data.get("topics") or []:
        t = str(t).strip()
        if t and t not in out:
            out.append(t)
    return out[:MAX_TOPICS]


async def tag(rows: List[Dict[str, Any]], prefix: str, what: str, owners: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """返回 {data: {topics, tags}, error, provider}。一批标得完就一次；标不完先归纳主题再分批。"""
    if not rows:
        return {"data": None, "error": f"没有{what}"}
    inputs = _tag_input(rows, prefix)
    if len(rows) <= BATCH:
        return await ai.structured(f"你是亚马逊评论分析师。给下面每条{what}打主题标签。", TAG_SCHEMA, {"reviews": inputs})
    pick = spread(owners or ["-"] * len(rows), SAMPLE)
    first = await ai.structured(f"你是亚马逊评论分析师。下面是几个同类商品的{what}抽样，归纳它们在说的主题。",
                                TOPIC_SCHEMA, {"reviews": [inputs[i] for i in pick]})
    topics = _topics(first.get("data"))
    if not topics:
        return {"data": None, "error": first.get("error") or "没归纳出主题", "provider": first.get("provider")}
    gate = asyncio.Semaphore(3)

    async def one(chunk: List[Dict[str, Any]]) -> Dict[str, Any]:
        async with gate:
            return await ai.structured(f"你是亚马逊评论分析师。用给定的主题给下面每条{what}打标签。",
                                       FIXED_SCHEMA, {"topics": topics, "reviews": chunk})
    chunks = [inputs[i:i + BATCH] for i in range(0, len(inputs), BATCH)]
    got = await asyncio.gather(*(one(c) for c in chunks))
    tags: Dict[str, Any] = {}
    failed = []
    for r in got:
        d = r.get("data")
        if isinstance(d, dict) and isinstance(d.get("tags"), dict):
            tags.update(d["tags"])
        else:
            failed.append(r.get("error") or "没回标签")
    if not failed:
        err = None
    elif len(failed) == len(chunks):
        err = failed[0]
    else:
        err = f"{len(failed)}/{len(chunks)} 批没标上（{failed[0][:80]}），比例按标上的算"
    return {"data": {"topics": topics, "tags": tags}, "error": err, "provider": first.get("provider")}


def assign(rows: Sequence[Dict[str, Any]], prefix: str, data: Any) -> Tuple[List[str], Dict[str, List[int]]]:
    """AI 的标签 → (主题, {主题: [评论下标]})。编的主题名、不存在的编号丢掉，每条最多两个主题。"""
    if not isinstance(data, dict):
        return [], {}
    topics = _topics(data)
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
    return topics, hits


def tally(rows: List[Dict[str, Any]], prefix: str, data: Any) -> List[Dict[str, Any]]:
    """每个主题几条、占比、平均星级、一条代表评论，按条数排。"""
    _, hits = assign(rows, prefix, data)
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


def matrix(rows: Sequence[Dict[str, Any]], owners: Sequence[str], prefix: str, data: Any,
           order: Sequence[str]) -> List[Dict[str, Any]]:
    """主题 × 商品：每个商品这一主题几条、占它这类评论的比例、波及几个商品（≥WIDE 条才算）。"""
    _, hits = assign(rows, prefix, data)
    size = {o: sum(1 for x in owners if x == o) for o in order}
    out = []
    for t, idx in hits.items():
        if not idx:
            continue
        per = dict.fromkeys(order, 0)
        for i in idx:
            if owners[i] in per:
                per[owners[i]] += 1
        out.append({"topic": t, "count": len(idx), "share": M.pct(len(idx), len(rows)),
                    "per": {o: {"count": per[o], "share": M.pct(per[o], size[o])} for o in order},
                    "wide": sum(1 for o in order if per[o] >= WIDE)})
    out.sort(key=lambda x: (x["wide"], x["count"]), reverse=True)
    return out


# ── 报告块 ───────────────────────────────────────────────────────────────────

def _topic_table(ts: List[Dict[str, Any]], total: int, sheet: str) -> Dict[str, Any]:
    return D.table(["主题", "条数", f"占这 {total} 条的比例", "平均星级", "代表评论"],
                   [[D.cell(t["topic"], strong=True), C.c_num(t["count"]), C.c_pct(t["share"]), C.c_num(t["avg_star"], 1),
                     D.cell(t["sample"], tone="muted")] for t in ts], num=[1, 2, 3], sheet=sheet)


def _matrix_table(mx: List[Dict[str, Any]], order: Sequence[str], heads: Sequence[str], *, tone: str, sheet: str,
                  title: str = "", wide_col: bool = False) -> Dict[str, Any]:
    """每行一个主题，每列一个商品：占这个商品这类评论的比例（条数写在下面），行内最突出的那格标色。"""
    rows = []
    for t in mx:
        top = max((t["per"][o]["share"] or 0) for o in order)
        cells = []
        for o in order:
            c = t["per"][o]
            cells.append(D.cell(C.p1(c["share"]) if c["count"] else "—", c["share"], sub=f"{c['count']} 条" if c["count"] else None,
                                bar=(c["share"] or 0) / 100, tone=tone if c["count"] and (c["share"] or 0) == top and top > 0 else None))
        lead = [D.cell(t["topic"], strong=True)]
        if wide_col:
            lead.append(D.cell(f"{t['wide']}/{len(order)}", t["wide"], tone=tone if t["wide"] * 2 > len(order) else None))
        rows.append(lead + cells + [C.c_pct(t["share"])])
    head = ["主题"] + (["波及商品"] if wide_col else []) + list(heads) + ["合计占比"]
    return D.table(head, rows, num=list(range(1, len(head))), sheet=sheet, title=title)


def _say_rows(says: Dict[str, Dict[str, Any]], order: Sequence[str]) -> List[Dict[str, Any]]:
    """Amazon 归纳的买家声音，跨商品合计：负面 / 正面提及、几个商品提到。"""
    agg: Dict[str, Dict[str, Any]] = {}
    for o in order:
        for t in (says.get(o) or {}).get("topics") or []:
            a = agg.setdefault(t["topic"], {"topic": t["topic"], "negative": 0.0, "positive": 0.0, "products": 0})
            a["negative"] += t["negative"] or 0
            a["positive"] += t["positive"] or 0
            a["products"] += 1
    return sorted(agg.values(), key=lambda a: a["negative"], reverse=True)


def _say_section(says: Dict[str, Dict[str, Any]], order: Sequence[str]) -> Optional[Dict[str, Any]]:
    rows = _say_rows(says, order)
    if not rows:
        return None
    return D.section("Amazon 汇总的买家声音", [
        D.table(["主题", "几个商品提到", "负面提及", "正面提及", "负面占比"],
                [[a["topic"], D.cell(f"{a['products']}/{len(order)}", a["products"]), C.c_num(a["negative"]), C.c_num(a["positive"]),
                  C.c_pct(M.pct(a["negative"], a["negative"] + a["positive"]))] for a in rows[:15]],
                num=[1, 2, 3, 4], sheet="Amazon汇总"),
    ], desc="Amazon 基于每个商品全部评论归纳的，跨商品加总；和上面按一页评论数的主题对照看", key="say")


# ── 取数 ─────────────────────────────────────────────────────────────────────

def _rv(asin: str, site: str, kind: str) -> Tuple[str, Dict[str, Any]]:
    return ("product_reviews", {"asin": asin, "amz_site": site, "page": 1, "review_type": kind})


async def _resolve(s: fetch.Session, query: str, site: str) -> Tuple[str, str, Optional[str]]:
    """品类词 / nodeId / ASIN → (node_id, 类目名, 错误)。"""
    if re.fullmatch(r"\d{4,}", query):
        return query, "", None
    if _asin_like(query):
        data, err = await s.call("product_detail", {"asin": query.upper(), "amz_site": site})
        node, name = SP.node_of_product_detail(data) if data else ("", "")
        return node, name, None if node else (err or f"{query.upper()} 读不出所在类目")
    data, err = await s.call("category_search_from_product_name", {"product_name": query, "amz_site": site})
    rows = fetch.lst(data)
    node = fetch.text(rows[0].get("node_id")) if rows else ""
    return node, fetch.text(rows[0].get("category_name")) if rows else "", None if node else (err or f"「{query}」找不到对应类目")


# ── 1. 单个 ASIN ─────────────────────────────────────────────────────────────

async def run_single(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asin, site = p["asin"], p["site"]
    a = {"asin": asin, "amz_site": site}
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("fetch", "running")
        jobs_ = [("product_detail", a), _rv(asin, site, "Negative"), _rv(asin, site, "Positive")]
        if _says(site):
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
    tagged_neg, tagged_pos = await asyncio.gather(tag(neg, "n", "差评（1~3 星）"), tag(pos, "p", "好评（4~5 星）"))
    neg_t, pos_t = tally(neg, "n", tagged_neg.get("data")), tally(pos, "p", tagged_pos.get("data"))
    tag_err = [f"{lbl}打标签没成：{r.get('error')}" for lbl, r, t in (("差评", tagged_neg, neg_t), ("好评", tagged_pos, pos_t)) if not t and r.get("error")]
    ctx.step("tag", "ok" if neg_t or pos_t else "error", "；".join(tag_err)[:300])

    ctx.step("compute", "running")
    say = SP.customers_say(says) if says else {"summary": "", "topics": []}
    span_n, span_p = M.review_span(neg), M.review_span(pos)
    top_neg = neg_t[0] if neg_t else None
    v = ({"label": f"头号差评：{top_neg['topic']}", "tone": "bad"} if top_neg else {"label": "差评主题没分出来", "tone": "muted"})
    months = M.by_month(neg)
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
        secs.append(D.section("差评主题", [_topic_table(neg_t, len(neg), "差评主题"),
                                         D.columns(months, title="差评按月条数", unit=" 条") if len(months) > 1 else None], key="neg"))
    if pos_t:
        secs.append(D.section("好评主题", [_topic_table(pos_t, len(pos), "好评主题")], desc="买家买单的点：Listing 和广告要放大的卖点", key="pos"))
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
    res = await interpret(ctx, "你是亚马逊产品经理，看评论主题写改进方案。",
                          "## 差评成因与改法\n（逐个差评主题：成因判断 + 产品改进 / Listing 预期管理 / 售后话术，分别写）\n"
                          "## 要放大的卖点\n（依据好评主题）\n## 优先级\n（编号列表，先改影响最大的）", facts, limit=1100)
    return finish(ctx, doc, facts, res, site, calls, spent)


# ── 2. 多个 ASIN 对比 ────────────────────────────────────────────────────────

def _pool(items: Dict[str, Dict[str, Any]], order: Sequence[str], key: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    rows: List[Dict[str, Any]] = []
    owners: List[str] = []
    for o in order:
        for r in items[o][key]:
            rows.append(r)
            owners.append(o)
    return rows, owners


async def run_multi(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    asins, site = p["asins"], p["site"]
    say_on = _says(site)
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("fetch", "running")
        jobs_: List[Tuple[str, Dict[str, Any]]] = []
        for a in asins:
            jobs_ += [("product_detail", {"asin": a, "amz_site": site}), _rv(a, site, "Negative"), _rv(a, site, "Positive")]
            if say_on:
                jobs_.append(("product_customers_say", {"asin": a, "site": site}))
        res_ = await s.many(jobs_)
        k = 4 if say_on else 3
        items: Dict[str, Dict[str, Any]] = {}
        for i, a in enumerate(asins):
            part = res_[i * k:(i + 1) * k]
            (det, e1), (neg, e2), (pos, e3) = part[:3]
            items[a] = {"detail": fetch.rec(det), "neg": M.review_rows(neg), "pos": M.review_rows(pos),
                        "say": SP.customers_say(part[3][0]) if say_on and part[3][0] else {"summary": "", "topics": []},
                        "error": "；".join(x for x in (e1, e2, e3) if x)}
        ok = [a for a in asins if items[a]["neg"] or items[a]["pos"]]
        errs = [f"{a}：{items[a]['error'][:80]}" for a in asins if items[a]["error"]]
        if len(ok) < 2:
            raise RuntimeError(s.unreachable(*(items[a]["error"] for a in asins))
                               or "取到评论的 ASIN 不到 2 个，没法对比：" + ("；".join(errs) or "Sorftime 没返回评论"))
        ctx.step("fetch", "ok" if len(ok) == len(asins) else "partial", "；".join(errs)[:300])
        calls, spent = list(s.calls), s.spent()

    neg, neg_own = _pool(items, ok, "neg")
    pos, pos_own = _pool(items, ok, "pos")
    ctx.step("tag", "running")
    tn, tp = await asyncio.gather(tag(neg, "n", "差评（1~3 星）", neg_own), tag(pos, "p", "好评（4~5 星）", pos_own))
    mx_n, mx_p = matrix(neg, neg_own, "n", tn.get("data"), ok), matrix(pos, pos_own, "p", tp.get("data"), ok)
    tag_err = [f"{lbl}：{r.get('error')}" for lbl, r in (("差评", tn), ("好评", tp)) if r.get("error")]
    ctx.step("tag", "ok" if mx_n or mx_p else "error", "；".join(tag_err)[:300])

    ctx.step("compute", "running")
    common = [t for t in mx_n if t["wide"] * 2 > len(ok)]          # 过半 ASIN 都有：品类通病
    lead = common[0] if common else (max(mx_n, key=lambda t: t["count"]) if mx_n else None)
    v = ({"label": f"共性差评：{lead['topic']}", "tone": "bad"} if common else
         {"label": f"最多的差评：{lead['topic']}", "tone": "warn"} if lead else {"label": "差评主题没分出来", "tone": "muted"})

    def worst(a: str) -> str:
        best = max(mx_n, key=lambda t: t["per"][a]["share"] or 0, default=None)
        return f"{best['topic']} {C.p1(best['per'][a]['share'])}" if best and best["per"][a]["count"] else "—"

    def loved(a: str) -> str:
        best = max(mx_p, key=lambda t: t["per"][a]["share"] or 0, default=None)
        return f"{best['topic']} {C.p1(best['per'][a]['share'])}" if best and best["per"][a]["count"] else "—"

    overview = D.table(["ASIN", "品牌", "评分 / 评论数", "分析的差评", "分析的好评", "最突出的差评", "最突出的好评"],
                       [[D.cell(a, strong=True, sub=fetch.text(items[a]["detail"].get("title"))[:60]),
                         fetch.text(items[a]["detail"].get("brand")) or "—",
                         f"{C.n1(fetch.val(items[a]['detail'].get('star_rating')))} / {C.n0(fetch.val(items[a]['detail'].get('review_count')))}",
                         C.c_num(len(items[a]["neg"])), C.c_num(len(items[a]["pos"])),
                         D.cell(worst(a), tone="bad" if worst(a) != "—" else None), D.cell(loved(a), tone="good" if loved(a) != "—" else None)]
                        for a in ok], num=[3, 4], nowrap=[0], sheet="各ASIN概况")
    spans = [M.review_span(items[a]["neg"] + items[a]["pos"]) for a in ok]
    stale = [x for x in spans if x["stale"]]
    secs = [
        D.section("结论", [
            D.stats([D.stat("对比的 ASIN", f"{len(ok)} 个", "" if len(ok) == len(asins) else f"另有 {len(asins) - len(ok)} 个没取到评论"),
                     D.stat("分析的差评", f"{len(neg)} 条"), D.stat("分析的好评", f"{len(pos)} 条"),
                     D.stat("共性差评", f"{len(common)} 个", "过半 ASIN 都有（≥2 条）", "bad" if common else None)]),
            overview,
            D.note(f"有 {len(stale)} 个 ASIN 的评论最晚停在 90 天以前，近期口碑不在其中。", "warn") if stale else None,
            D.note("；".join(tag_err), "warn") if tag_err else None,
        ], desc="所有 ASIN 的评论用同一套主题标（AI 打标签），每格是「占这个 ASIN 差评 / 好评的比例」，由程序数", key="verdict"),
    ]
    heads = list(ok)
    if mx_n:
        secs.append(D.section("差评主题 × ASIN", [_matrix_table(mx_n, ok, heads, tone="bad", sheet="差评对比", wide_col=True)],
                              desc=f"「波及」= 这个主题在几个 ASIN 的差评里各有 ≥{WIDE} 条；过半都有的是品类通病，只有一家突出的是那一家的短板", key="neg"))
    if mx_p:
        secs.append(D.section("好评主题 × ASIN", [_matrix_table(mx_p, ok, heads, tone="good", sheet="好评对比", wide_col=True)],
                              desc="谁的哪个优点被买家说得最多：别人有、你没有的，是要补的卖点", key="pos"))
    say_sec = _say_section({a: items[a]["say"] for a in ok}, ok)
    if say_sec:
        secs.append(say_sec)

    doc = {"title": f"评论对比：{'、'.join(ok[:3])}{' 等' if len(ok) > 3 else ''}", "kicker": f"深度分析 · {site} · {len(ok)} 个 ASIN",
           "verdict": v, "verdict_text": f"波及 {lead['wide']}/{len(ok)} 个 ASIN" if lead else "", "sections": secs}

    def per_line(t: Dict[str, Any]) -> str:
        return f"{t['topic']}（波及 {t['wide']}/{len(ok)}）：" + "，".join(
            f"{a} {t['per'][a]['count']} 条 {C.p1(t['per'][a]['share'])}" for a in ok)
    facts = {"站点": site, "ASIN": {a: {"品牌": fetch.text(items[a]["detail"].get("brand")), "标题": fetch.text(items[a]["detail"].get("title"))[:90],
                                         "评分": fetch.val(items[a]["detail"].get("star_rating"))} for a in ok},
             "差评主题对比": [per_line(t) for t in mx_n], "好评主题对比": [per_line(t) for t in mx_p]}
    ctx.step("compute", "ok")
    res = await interpret(ctx, "你是亚马逊产品经理，对比这几个 ASIN 的评论主题。条数和比例是程序数的，你只解读，不新增数字。",
                          "## 共性问题\n（几个 ASIN 都有的差评主题：品类通病，谁先解决谁占优）\n## 各自的短板\n（逐个 ASIN：它比别家突出的差评主题）\n"
                          "## 别家做得好的\n（好评主题里谁独有）\n## 差异化机会\n（编号列表，先做影响最大的）", facts, limit=1300)
    return finish(ctx, doc, facts, res, site, calls, spent)


# ── 3. 类目痛点 ──────────────────────────────────────────────────────────────

async def run_category(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    query, site, top = p["query"], p["site"], p["top"]
    say_on = _says(site)
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        ctx.step("fetch", "running")
        node, cname, err = await _resolve(s, query, site)
        if not node:
            raise RuntimeError(s.unreachable(err) or f"{err}。可以直接填类目 nodeId，或填一个这个类目里的 ASIN")
        data, err = await s.call("category_products", {"node_id": node, "amz_site": site})
        prods = SP.products(data) if data else []
        if not prods:
            raise RuntimeError(s.unreachable(err) or f"类目 {node} 取不到 BestSeller 商品（{(err or '未返回数据')[:120]}）")
        picked = [x for x in prods if (x.get("reviews") or 0) >= MIN_REVIEWS][:top] or prods[:top]
        order = [x["asin"] for x in picked]
        jobs_: List[Tuple[str, Dict[str, Any]]] = []
        for a in order:
            jobs_.append(_rv(a, site, "Negative"))
            if say_on:
                jobs_.append(("product_customers_say", {"asin": a, "site": site}))
        res_ = await s.many(jobs_)
        k = 2 if say_on else 1
        items: Dict[str, Dict[str, Any]] = {}
        for i, a in enumerate(order):
            part = res_[i * k:(i + 1) * k]
            items[a] = {"neg": M.review_rows(part[0][0]), "error": part[0][1] or "",
                        "say": SP.customers_say(part[1][0]) if say_on and part[1][0] else {"summary": "", "topics": []}}
        ok = [a for a in order if items[a]["neg"]]
        if len(ok) < 2:
            raise RuntimeError(s.unreachable(*(items[a]["error"] for a in order))
                               or f"这个类目的头部商品取到差评的不到 2 个，没法做痛点地图（{'；'.join(items[a]['error'][:60] for a in order if items[a]['error'])[:200]}）")
        ctx.step("fetch", "ok" if len(ok) == len(order) else "partial",
                 "；".join(f"{a} 没取到差评" for a in order if a not in ok)[:300])
        calls, spent = list(s.calls), s.spent()

    by = {x["asin"]: x for x in picked}
    neg, owners = _pool(items, ok, "neg")
    ctx.step("tag", "running")
    tn = await tag(neg, "n", "差评（1~3 星）", owners)
    mx = matrix(neg, owners, "n", tn.get("data"), ok)
    ts = tally(neg, "n", tn.get("data"))
    sample = {t["topic"]: t for t in ts}
    ctx.step("tag", "ok" if mx else "error", (tn.get("error") or "")[:300])

    ctx.step("compute", "running")
    n = len(ok)
    common = [t for t in mx if t["wide"] * 2 > n]
    lead = mx[0] if mx else None
    v = ({"label": f"类目通病：{lead['topic']}", "tone": "bad"} if common else
         {"label": f"最集中的痛点：{lead['topic']}", "tone": "warn"} if lead else {"label": "差评主题没分出来", "tone": "muted"})
    cat_label = cname or node
    heads = [f"#{ok.index(a) + 1}" for a in ok]
    pain = D.table(["痛点", "波及商品", "差评条数", f"占这 {len(neg)} 条的比例", "平均星级", "代表评论"],
                   [[D.cell(t["topic"], strong=True), D.cell(f"{t['wide']}/{n}", t["wide"], tone="bad" if t["wide"] * 2 > n else None),
                     C.c_num(t["count"]), C.c_pct(t["share"]), C.c_num((sample.get(t["topic"]) or {}).get("avg_star"), 1),
                     D.cell((sample.get(t["topic"]) or {}).get("sample") or "", tone="muted")] for t in mx],
                   num=[1, 2, 3, 4], nowrap=[0], sheet="痛点地图", hide=[5])
    # 代表评论是长英文：放进表里手机上每行几屏高，页面上改成表下的列表（Excel 里仍是一列）
    quotes = D.md("\n".join(f"- **{t['topic']}**：{(sample.get(t['topic']) or {}).get('sample', '')[:200]}"
                            for t in mx if (sample.get(t["topic"]) or {}).get("sample")))
    goods = D.table(["#", "ASIN", "品牌", "价格", "月销", "评分 / 评论数", "分析的差评", "差评日期"],
                    [[str(i + 1), D.cell(a, strong=True, sub=by[a]["title"][:60]), by[a]["brand"] or "—",
                      C.c_num(by[a]["price"], 2), C.c_num(by[a]["units"]),
                      f"{C.n1(by[a]['rating'])} / {C.n0(by[a]['reviews'])}", C.c_num(len(items[a]["neg"])),
                      (lambda sp: f"{sp['first']} ~ {sp['last']}" if sp["first"] else "—")(M.review_span(items[a]["neg"]))]
                     for i, a in enumerate(ok)], num=[3, 4, 6], nowrap=[0, 1], sheet="分析的商品")
    secs = [
        D.section("结论", [
            D.stats([D.stat("类目", cat_label, f"node {node}" if cname else ""),
                     D.stat("分析的商品", f"{n} 个", f"BestSeller 前 {top} 里评论 ≥{MIN_REVIEWS} 的"),
                     D.stat("分析的差评", f"{len(neg)} 条"),
                     D.stat("类目通病", f"{len(common)} 个", "过半商品都有（≥2 条）", "bad" if common else None)]),
            D.note(tn["error"], "warn") if tn.get("error") else None,
        ], desc="头部商品的差评用同一套主题标（AI 打标签），条数、比例、波及几个商品由程序数", key="verdict"),
    ]
    if mx:
        secs.append(D.section("痛点地图", [pain, quotes], desc=f"「波及」= 这个痛点在几个商品的差评里各有 ≥{WIDE} 条。过半都有的是品类通病：新品不解决就会被同样差评", key="pain"))
        secs.append(D.section("痛点 × 商品", [_matrix_table(mx, ok, heads, tone="bad", sheet="痛点x商品")],
                              desc="每格是「占这个商品差评的比例」；# 对应下面的商品表", key="matrix"))
    secs.append(D.section("分析的商品", [goods], key="goods"))
    say_sec = _say_section({a: items[a]["say"] for a in ok}, ok)
    if say_sec:
        secs.append(say_sec)

    doc = {"title": f"类目痛点：{cat_label}", "kicker": f"深度分析 · {site} · BestSeller 前 {top} · {n} 个商品",
           "verdict": v, "verdict_text": f"波及 {lead['wide']}/{n} 个商品" if lead else "", "sections": secs}
    facts = {"站点": site, "类目": cat_label, "分析的商品": [f"#{i + 1} {a} {by[a]['brand']} 价 {by[a]['price']} 月销 {by[a]['units']}" for i, a in enumerate(ok)],
             "痛点": [f"{t['topic']}：波及 {t['wide']}/{n} 个商品，{t['count']} 条（占 {t['share']}%）；例：{((sample.get(t['topic']) or {}).get('sample') or '')[:120]}"
                    for t in mx],
             "Amazon汇总负面": [f"{a['topic']} 负面 {C.n0(a['negative'])}，{a['products']}/{n} 个商品提到" for a in _say_rows({a: items[a]["say"] for a in ok}, ok)[:8]]}
    ctx.step("compute", "ok")
    res = await interpret(ctx, "你是亚马逊选品和产品经理，看一个类目头部商品的差评痛点。条数、比例、波及几个商品是程序数的，你只解读，不新增数字。",
                          "## 类目通病\n（波及多数商品的痛点：新品必须先解决的，怎么解决）\n## 机会点\n（差评集中、头部商品都没解决好的地方）\n"
                          "## 产品定义建议\n（编号列表：规格 / 材质 / 配件 / Listing 预期管理）\n## 要补查的", facts, limit=1300)
    return finish(ctx, doc, facts, res, site, calls, spent)


async def run(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    mode = p.get("mode") or "single"
    if mode == "multi":
        return await run_multi(ctx, p)
    if mode == "category":
        return await run_category(ctx, p)
    return await run_single(ctx, p)
