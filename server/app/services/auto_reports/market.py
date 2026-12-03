"""市场类：类目机会扫描、市场周报、自有 Listing 变动。"""
from __future__ import annotations

import asyncio
import json
import math
import statistics
import time
from typing import Any, Dict, List, Optional, Tuple

from app.services.auto_reports import model as m


def _cur(mk: str) -> str:
    """站点币种。Sorftime 的金额都是站点本币（2026-12-02 用日本站实测），不能一律写 $。"""
    from app.services.selection import fx
    return fx.currency_of(mk or "US")


MAX_SEEDS = 8          # 每次最多看几个监控关键词
MAX_DEEP = 8           # 给几个候选词拉前排商品
MIN_VOLUME = 1500      # 低于这个月搜索量的词不值得单独看
LOW_REVIEWS = 100      # 评论少于它算「新面孔」


def _keywords() -> List[Dict[str, Any]]:
    from app.routers import home
    rows = home.list_keywords(data_source="sorftime", _user="automation")
    return [{"kw": r["keyword"], "mk": r["marketplace"], "data": r.get("data")} for r in rows]


def _watch() -> List[Dict[str, Any]]:
    from app.routers import home
    return home.list_watch(data_source="sorftime", _user="automation")


def _need_key() -> None:
    from app.core import hub_settings
    if not str(hub_settings.get("sorftime_key") or "").strip():
        raise m.EngineError("没有连 Sorftime，取不到市场数据", fix="到系统配置连上市场数据", link="settings:conn:market")


async def _call(client: Any, tool: str, args: Dict[str, Any], errors: List[str]) -> Any:
    from app.services.sorftime_service import _safe_call
    _, res, err = await _safe_call(client, tool, args, 1)
    if err:
        errors.append(str(err))
        return None
    return res


def candidate(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """keyword_extends 的一行 → 统一字段。"""
    kw = str(row.get("keyword") or "").strip()
    vol = m.num(row.get("monthly_search_volume"))
    if not kw or vol is None:
        return None
    return {
        "kw": kw, "vol": vol, "cpc": m.num(row.get("recommended_cpc_bid")),
        "g3": m.num(row.get("search_volume_growth_rate_3m")), "g6": m.num(row.get("search_volume_growth_rate_6m")),
        "g12": m.num(row.get("search_volume_growth_rate_12m")), "acos": m.num(row.get("theoretical_acos_90d")),
        "top3": m.num(row.get("share_click_rate")), "top3_conv": m.num(row.get("share_conversion_rate")),
        "season": str(row.get("seasonality") or ""),
    }


def serp_stats(rows: List[Dict[str, Any]], keyword: str = "") -> Dict[str, Any]:
    """前排商品 → 进入门槛。"""
    top = rows[:20]
    reviews = [x for x in (m.num(r.get("rating_count")) for r in top) if x is not None]
    share = [m.num(r.get("monthly_sales_volume_share_in_top100")) or 0 for r in top]
    prices = [x for x in (m.num(r.get("price")) for r in top) if x]
    def _few_reviews(r: Dict[str, Any]) -> bool:
        rc = m.num(r.get("rating_count"))                  # 0 条评论是真的 0，不是没数据
        return rc is not None and rc < LOW_REVIEWS
    fresh = [r for r in top if _few_reviews(r) and (m.num(r.get("monthly_sales_volume")) or 0) > 0]
    words = {w for w in keyword.lower().split() if len(w) > 2}
    # 前排里有多少和这个词不是一回事（相机词下混进内存卡、安防灯），标题一个词都对不上就算
    off = sum(1 for r in top if words and not any(w.rstrip("s") in str(r.get("title") or "").lower() for w in words))
    return {
        "n": len(top), "median_reviews": statistics.median(reviews) if reviews else None,
        "fresh": len(fresh), "top3_sales": sum(sorted(share, reverse=True)[:3]),
        "price": statistics.median(prices) if prices else None, "off_topic": off / len(top) if top else 0.0,
        "fresh_rows": sorted(fresh, key=lambda r: -(m.num(r.get("monthly_sales_volume")) or 0))[:5],
    }


def score(c: Dict[str, Any]) -> float:
    """0~100。需求 35 · 增长 25 · 门槛 25 · 单位经济 15。每一项都能在依据里看到，不是黑箱。"""
    s = c.get("serp") or {}
    demand = min(1.0, math.log10(max(c["vol"], 1)) / 5.3) * 35
    grow = max(-1.0, min(1.0, (c["g3"] or 0) / 60)) * 0.5 + max(-1.0, min(1.0, (c["g12"] or 0) / 60)) * 0.5
    growth = (grow + 1) / 2 * 25
    gate = 12.5
    if s.get("n"):
        med = s["median_reviews"]
        # 前排拿不到评论数时按中性算，不当成「0 条评论、门槛最低」
        easy = 0.5 if med is None else 1 - min(1.0, math.log10(med + 1) / 3.7)
        gate = (easy * 0.5 + min(1.0, s["fresh"] / 6) * 0.35 + (1 - min(1.0, s["top3_sales"] / 60)) * 0.15) * 25
        gate *= 1 - min(0.8, s["off_topic"])          # 前排一半不相干，「门槛低」是假的
    acos = c["acos"]
    economy = 7.5 if acos is None else max(0.0, 1 - acos / 70) * 15
    return round(demand + growth + gate + economy, 1)


_JUDGE = """你是亚马逊选品运营。下面是从监控关键词拓展出来的候选词，数字都已经算好，不要改、不要补。
我的监控关键词：{seeds}
我自己的产品：{own}

候选（JSON）：
{cands}

字段：mk 站点；vol 月搜索量；g3/g6/g12 = 最新一个月比 2/5/11 个月前那一个月的变化%（数据源叫「复合增长率」，其实是单月对单月，受季节影响大，不是趋势）；top3 前三名点击占比%；acos 理论 ACOS%；cpc 竞价（各站点本币，不是美元）；
median_reviews 前 20 名评论中位数；fresh 前 20 名里评论不到 100 且有销量的商品数；off_topic 前 20 名里和这个词不相干的比例。

写理由时用中文名称（比2个月前、比11个月前、前三点击占比、新面孔……），不要出现 g3、top3、fresh 这些字段名。
判断每个候选值不值得现在动手，只挑真正值得的，**最多 5 个，没有就一个不挑**。
注意：比 2 个月前涨很多但比 11 个月前是负的 = 季节回升不是增长；这两个都是单月比较，别说成「持续增长 / 持续下滑」；off_topic 高 = 门槛低是假象；
和我的产品毫无关系、我做不了的词不要挑。

只输出 JSON：
{{"headline": "一句话结论，35 字以内，直接说今天有没有值得动手的、是哪个",
 "picks": [{{"kw": "候选里的原词", "mk": "这个候选的站点，照抄", "level": "high|mid", "why": "为什么值得，60 字以内，引用具体数字", "risk": "最大的风险，30 字以内", "do": "下一步做什么，30 字以内"}}]}}"""


async def _judge(prompt: str) -> Optional[Dict[str, Any]]:
    """让主脑判断。失败返回 None —— 按规则排序照样给结论，但要说明。"""
    from app.services import ai_synthesis_service as ai
    try:
        text = await asyncio.wait_for(ai.generate_text(prompt, inject_retrieval=False), timeout=180)
        i, j = text.find("{"), text.rfind("}")
        d = json.loads(text[i:j + 1]) if i >= 0 and j > i else None
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


async def category_scan(ctx) -> Dict[str, Any]:
    """监控关键词 → 拓展词 → 前排商品 → 判断。"""
    from app.services.sorftime_service import _make_client, rows
    _need_key()
    seeds = _keywords()
    if not seeds:
        return m.report("nodata", "还没有监控关键词，没有可扫描的范围",
                        fix="到市场看板加几个你在做或想做的关键词", fix_link="/dashboard?tab=keyword")
    own = [w for w in _watch() if w.get("kind") == "own"]
    errors: List[str] = []
    cands: Dict[Tuple[str, str], Dict[str, Any]] = {}
    used = seeds[:MAX_SEEDS]
    async with _make_client() as client:
        for n, s in enumerate(used, 1):
            ctx.progress(f"拓展关键词 {n}/{len(used)}：{s['kw']}")
            res = await _call(client, "keyword_extends", {"keyword": s["kw"], "keyword_support_site": s["mk"]}, errors)
            for r in rows(res) if res else []:
                c = candidate(r)
                if not c or c["vol"] < MIN_VOLUME:
                    continue
                k = (s["mk"], c["kw"].lower())
                if k not in cands:
                    cands[k] = {**c, "mk": s["mk"], "seed": s["kw"]}
        if not cands and errors:
            raise m.EngineError(f"Sorftime 取数失败：{errors[0]}", fix="到系统配置检查市场数据", link="settings:conn:market")
        pool = list(cands.values())
        pool.sort(key=lambda c: -score(c))
        deep = pool[:MAX_DEEP]
        for n, c in enumerate(deep, 1):
            ctx.progress(f"看前排商品 {n}/{len(deep)}：{c['kw']}")
            res = await _call(client, "keyword_search_results", {"keyword": c["kw"], "keyword_support_site": c["mk"]}, errors)
            c["serp"] = serp_stats(rows(res), c["kw"]) if res else {}
    deep.sort(key=lambda c: -score(c))
    monitored = {(s["mk"], s["kw"].lower()) for s in seeds}

    ctx.progress("判断哪些值得动手")
    slim = [{"kw": c["kw"], "mk": c["mk"], "vol": int(c["vol"]), **{k: c[k] for k in ("g3", "g6", "g12", "top3", "acos", "cpc")},
             **{k: (c.get("serp") or {}).get(k) for k in ("median_reviews", "fresh")},
             "off_topic": round((c.get("serp") or {}).get("off_topic", 0), 2), "monitored": (c["mk"], c["kw"].lower()) in monitored,
             "score": score(c)} for c in deep]
    own_desc = "；".join(f"{w['asin']} {w.get('label') or ''}".strip() for w in own) or "（没有标自有 ASIN）"
    titles = _own_titles(own)
    verdict = await _judge(_JUDGE.format(seeds="、".join(s["kw"] for s in used), own=titles or own_desc,
                                         cands=json.dumps(slim, ensure_ascii=False)))
    # 同一个词可能出现在两个站点：按（站点, 词）找；AI 没写站点时，只有这个词在候选里唯一才认。
    by_key = {(c["mk"], c["kw"].lower()): c for c in deep}
    by_kw: Dict[str, List[Dict[str, Any]]] = {}
    for c in deep:
        by_kw.setdefault(c["kw"].lower(), []).append(c)

    def _match(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        kw = str(p.get("kw") or "").lower()
        mk = str(p.get("mk") or "").strip()
        if mk:
            hit = by_key.get((mk, kw)) or next((c for (k_mk, k_kw), c in by_key.items() if k_kw == kw and k_mk.lower() == mk.lower()), None)
            if hit:
                return hit
        same = by_kw.get(kw) or []
        return same[0] if len(same) == 1 else None

    notes: List[str] = []
    if verdict is None:
        picks = [{"kw": c["kw"], "mk": c["mk"], "level": "mid", "why": "", "risk": "", "do": ""} for c in deep if score(c) >= 55][:5]
        headline = f"按规则挑出 {len(picks)} 个候选词" if picks else "没有明显的机会"
        notes.append("AI 这次没能给出判断，以下按规则评分排序")
    else:
        picks = []
        for p in verdict.get("picks") or []:
            c = _match(p) if isinstance(p, dict) else None
            if c and all(x["_c"] is not c for x in picks):
                picks.append({**p, "_c": c})
        picks = picks[:5]
        headline = str(verdict.get("headline") or "") or (f"{len(picks)} 个词值得看" if picks else "今天没有值得动手的新机会")

    items: List[Dict[str, Any]] = []
    for p in picks:
        c = p.get("_c") or by_key[(p["mk"], str(p["kw"]).lower())]
        s = c.get("serp") or {}
        acts = [m.link("看这个词", f"/market?mode=keyword&q={c['kw']}&marketplace={c['mk']}")]
        if (c["mk"], c["kw"].lower()) not in monitored:
            acts.insert(0, m.call("加入关键词监控", "home.add_keyword", keyword=c["kw"], marketplace=c["mk"]))
        why = str(p.get("why") or "")
        if p.get("risk"):
            why += f"　风险：{p['risk']}"
        if p.get("do"):
            why += f"　下一步：{p['do']}"
        items.append(m.item(m.key_of("kw", c["mk"], c["kw"]), c["kw"], level=str(p.get("level") or "mid"), why=why.strip(),
                            group="机会词", actions=acts, sort=score(c), facts=[
                                ("月搜索", m.big(c["vol"])), ("比2个月前", m.pct(c["g3"], sign=True)), ("比11个月前", m.pct(c["g12"], sign=True)),
                                ("前三点击占比", m.pct(c["top3"])), ("前20评论中位", m.big(s.get("median_reviews"))),
                                ("新面孔", f"{s['fresh']} 个" if s.get("n") else ""), ("CPC", f"{c['cpc']:.2f} {_cur(c['mk'])}" if c["cpc"] else ""),
                                ("理论ACOS", m.pct(c["acos"]))]))
    # 新面孔：评论很少却已经有销量的商品，值得盯着看它怎么起来的
    watched = {w["asin"] for w in _watch()}
    fresh: Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]] = {}
    for c in deep:
        for r in (c.get("serp") or {}).get("fresh_rows") or []:
            a = str(r.get("asin") or "")
            if a and a not in watched and a not in fresh and (c.get("serp") or {}).get("off_topic", 0) < 0.5:
                fresh[a] = (r, c)
    for a, (r, c) in sorted(fresh.items(), key=lambda kv: -(m.num(kv[1][0].get("monthly_sales_volume")) or 0))[:5]:
        items.append(m.item(m.key_of("asin", c["mk"], a), str(r.get("title") or a)[:90], level="low", group="新面孔商品",
                            why=f"评论才 {m.big(r.get('rating_count'))} 条，月销已经 {m.big(r.get('monthly_sales_volume'))}",
                            sort=m.num(r.get("monthly_sales_volume")) or 0,
                            facts=[("ASIN", a), ("品牌", r.get("brand")), ("价格", f"${m.num(r.get('price')):.2f}" if m.num(r.get("price")) else ""),
                                   ("评分", r.get("rating")), ("出现在", c["kw"])],
                            actions=[m.call("加入竞品监控", "home.add_watch", asin=a, marketplace=c["mk"], kind="competitor"),
                                     m.link("看商品", f"/asin/{a}?marketplace={c['mk']}")]))
    if errors:
        notes.append(f"有 {len(errors)} 次取数没成功，结果不完整：{errors[0][:120]}")
    if len(seeds) > MAX_SEEDS:
        notes.append(f"监控了 {len(seeds)} 个词，每次只看前 {MAX_SEEDS} 个")
    table = {"title": "看过的候选词", "columns": ["关键词", "月搜索", "比2个月前", "比11个月前", "前三点击", "前20评论中位", "新面孔", "不相干", "评分"],
             "rows": [[c["kw"], m.big(c["vol"]), m.pct(c["g3"], sign=True), m.pct(c["g12"], sign=True), m.pct(c["top3"]),
                       m.big((c.get("serp") or {}).get("median_reviews")), str((c.get("serp") or {}).get("fresh", "—")),
                       m.pct((c.get("serp") or {}).get("off_topic", 0), frac=True), f"{score(c):.0f}"] for c in deep]}
    return m.report("act" if items else "ok", headline, items=items, notes=notes, tables=[table], stats=[
        ("监控关键词", len(used)), ("候选词", len(pool)), ("细看", len(deep)), ("值得动手", len(picks))])


def _own_titles(own: List[Dict[str, Any]]) -> str:
    from app.routers import home
    out = []
    for w in own[:5]:
        snap = _latest(home, w["asin"], w["marketplace"])
        if snap and snap.get("title"):
            out.append(f"{w['asin']} {snap['title'][:80]}")
    return "；".join(out)


# ── 快照：市场看板每天自己记的，不花额度 ─────────────────────────────────────

def _snaps(home: Any, asin: str, mk: str, since_ms: float) -> List[Dict[str, Any]]:
    with home._connect() as conn:
        rows = conn.execute("SELECT ts, metrics FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source='sorftime' "
                            "AND ts>=? ORDER BY ts", (asin, mk, since_ms)).fetchall()
    out = []
    for r in rows:
        try:
            out.append({**json.loads(r["metrics"]), "ts": r["ts"]})
        except (ValueError, TypeError):
            continue
    return out


def _latest(home: Any, asin: str, mk: str) -> Optional[Dict[str, Any]]:
    s = _snaps(home, asin, mk, 0)
    return s[-1] if s else None


def diff_listing(old: Dict[str, Any], new: Dict[str, Any]) -> List[Dict[str, Any]]:
    """两次快照之间值得说的变化。阈值写死在这里：低于它的是噪声。"""
    out: List[Dict[str, Any]] = []

    def add(field: str, level: str, a: Any, b: Any) -> None:
        out.append({"field": field, "level": level, "from": a, "to": b})
    if old.get("title") and new.get("title") and old["title"].strip() != new["title"].strip():
        add("标题", "high", old["title"], new["title"])
    img = lambda u: str(u or "").split("/")[-1].split("._")[0]      # noqa: E731 —— 尺寸后缀不同不算换图
    if img(old.get("image")) and img(new.get("image")) and img(old["image"]) != img(new["image"]):
        add("主图", "high", old["image"], new["image"])
    po, pn = m.num(old.get("price")), m.num(new.get("price"))
    if po and pn and abs(pn - po) / po >= 0.03:
        add("价格", "high" if abs(pn - po) / po >= 0.1 else "mid", f"${po:.2f}", f"${pn:.2f}")
    elif po and not pn:
        add("价格", "high", f"${po:.2f}", "没有价格了（可能断货或丢了 Buy Box）")
    ro, rn = m.num(old.get("rating")), m.num(new.get("rating"))
    if ro and rn and abs(rn - ro) >= 0.1:
        add("评分", "high" if rn < ro else "low", ro, rn)
    co, cn = m.num(old.get("review_count")), m.num(new.get("review_count"))
    if co and cn and cn < co - 2:
        add("评论数", "mid", int(co), int(cn))
    bo, bn = m.num(old.get("bsr")), m.num(new.get("bsr"))
    if bo and bn and old.get("bsr_category") == new.get("bsr_category") and (bn >= bo * 1.5 or bn <= bo / 1.5):
        add("类目排名", "mid" if bn > bo else "low", f"#{int(bo)}", f"#{int(bn)}")
    vo, vn = m.num(old.get("variations")), m.num(new.get("variations"))
    if vo and vn and vo != vn:
        add("变体数", "mid", int(vo), int(vn))
    return out


async def listing_watch(ctx) -> Dict[str, Any]:
    """自有 ASIN：今天的样子和上次检查时比。"""
    from app.routers import home
    own = [w for w in _watch() if w.get("kind") == "own"]
    if not own:
        return m.report("nodata", "没有标成「自有」的 ASIN，没有可盯的 Listing",
                        fix="到市场看板把自己的 ASIN 标为自有", fix_link="/dashboard?tab=own")
    _need_key()
    items, fails, table = [], [], []
    for n, w in enumerate(own, 1):
        a, mk = w["asin"], w["marketplace"]
        ctx.progress(f"检查 {n}/{len(own)}：{a}")
        prev = _latest(home, a, mk)
        try:
            ok = await home._record_asin_one(a, mk, "sorftime")
        except Exception as exc:  # noqa: BLE001
            ok = False
            fails.append(f"{a}：{exc}")
        snaps = _snaps(home, a, mk, 0)
        cur = snaps[-1] if snaps else None
        if not ok or not cur:
            if not any(f.startswith(a) for f in fails):
                fails.append(f"{a}：这次没取到")
            continue
        # 参照点 = 上次这个环节跑的时候（不是上一条快照）：中间看板自己刷新过几次不影响结论
        base_ts = float((ctx.prev or {}).get("at") or 0) * 1000
        base = next((s for s in reversed(snaps[:-1]) if base_ts and s["ts"] <= base_ts + 60_000), prev) or prev
        name = w.get("label") or str(cur.get("title") or a)[:50]
        table.append([a, name, f"${cur['price']:.2f}" if m.num(cur.get("price")) else "—", f"#{int(cur['bsr'])}" if m.num(cur.get("bsr")) else "—",
                      str(cur.get("rating") or "—"), m.big(cur.get("review_count")), m.big(cur.get("est_sales"))])
        if not base or base["ts"] == cur["ts"]:
            continue
        for d in diff_listing(base, cur):
            long = len(str(d["from"])) + len(str(d["to"])) > 80
            items.append(m.item(m.key_of("lw", a, mk, d["field"], d["to"]), f"{name} · {d['field']}变了", level=d["level"],
                                why="" if long else f"{d['from']} → {d['to']}", group=a, image=str(cur.get("image") or ""),
                                facts=[("原来", d["from"]), ("现在", d["to"])] if long else [],
                                actions=[m.link("看这个 ASIN", f"/asin/{a}?marketplace={mk}")]))
    if len(fails) == len(own):
        raise m.EngineError(f"{len(own)} 个 ASIN 一个都没取到：{fails[0]}", fix="到系统配置检查市场数据", link="settings:conn:market")
    urgent = [i for i in items if i["level"] == "high"]
    head = (f"{len(items)} 处变化" + (f"，{len(urgent)} 处要尽快看" if urgent else "")) if items else f"{len(own) - len(fails)} 个自有 Listing 没有变化"
    return m.report("act" if items else "ok", head, items=items, stats=[("自有 ASIN", len(own)), ("有变化", len({i['group'] for i in items}))],
                    notes=([f"没取到：{'；'.join(fails)}"[:300]] if fails else [])
                    + ["数据源是 Sorftime，看不到 Buy Box 归属和跟卖；价格消失会单独提醒。"],
                    tables=[{"title": "现在的样子", "columns": ["ASIN", "名称", "价格", "排名", "评分", "评论", "预估月销"], "rows": table}])


# ── 市场周报 ─────────────────────────────────────────────────────────────────

def month_series(trend: Any) -> List[Tuple[str, float]]:
    """keyword_trend 的扁平数组 [期, 值, 期, 值…]；老格式是「2024年05月搜索量123」的字符串。"""
    d = (trend or {}).get("data") if isinstance(trend, dict) else None
    arr = (d or {}).get("search_volume_trend") if isinstance(d, dict) else None
    out: List[Tuple[str, float]] = []
    if isinstance(arr, list) and arr and str(arr[0]).strip().isdigit():
        for i in range(0, len(arr) - 1, 2):
            v = m.num(arr[i + 1])
            if v is not None:
                out.append((str(arr[i]), v))
    elif trend:
        from app.services.market_traffic_service import parse_keyword_trend
        out = [(d0[:4] + d0[5:7], v) for d0, v in parse_keyword_trend(trend)]
    return out


_WEEKLY = """你是亚马逊运营。下面是本周监控范围里的变化，数字都已算好，不要改。
{facts}

写出这周值得注意的事，**最多 3 件，没有就 0 件，平稳就说平稳，不要凑**。只说和上周、上月、去年比真的变了的；
搜索量是整个市场的，不是我的商品；环比 ±10% 以内的算平稳。只输出 JSON：
{{"headline": "一句话总结本周，35 字以内", "points": [{{"title": "20 字以内", "why": "60 字以内，引用数字", "do": "30 字以内"}}]}}"""


async def category_weekly(ctx) -> Dict[str, Any]:
    """关键词走势 + 竞品变化。竞品部分读看板每天自己记的快照，不花额度。"""
    from app.routers import home
    from app.services.sorftime_service import _make_client, record
    kws, watch = _keywords(), _watch()
    if not kws and not watch:
        return m.report("nodata", "市场看板里还没有监控关键词和 ASIN", fix="先到市场看板加几个", fix_link="/dashboard")
    errors: List[str] = []
    kw_rows, facts, items = [], [], []
    if kws:
        _need_key()
        async with _make_client() as client:
            for n, k in enumerate(kws[:15], 1):
                ctx.progress(f"关键词 {n}/{min(len(kws), 15)}：{k['kw']}")
                args = {"keyword": k["kw"], "keyword_support_site": k["mk"]}
                d = record(await _call(client, "keyword_detail", args, errors) or {})
                tr = month_series(await _call(client, "keyword_trend", args, errors))
                vol = m.num(d.get("monthly_search_volume")) or (tr[-1][1] if tr else None)
                if vol is None:
                    continue
                last = tr[-1][1] if tr else None
                prev_m = tr[-2][1] if len(tr) > 1 else None
                yoy_row = next((v for p, v in tr if tr and p == str(int(tr[-1][0][:4]) - 1) + tr[-1][0][4:]), None)
                mom = (last - prev_m) / prev_m * 100 if last and prev_m else None
                yoy = (last - yoy_row) / yoy_row * 100 if last and yoy_row else None
                rank_chg = m.num(d.get("rank_change_of_weekly"))
                top3 = m.num(d.get("share_click_rate"))
                kw_rows.append([k["kw"], m.big(vol), m.pct(mom, sign=True), m.pct(yoy, sign=True), m.pct(top3),
                                f"${m.num(d.get('cpc')):.2f}" if m.num(d.get("cpc")) else "—", f"{rank_chg:+.0f}" if rank_chg is not None else "—"])
                facts.append(f"关键词 {k['kw']}：月搜索 {m.big(vol)}，环比 {m.pct(mom, sign=True)}，同比 {m.pct(yoy, sign=True)}，"
                             f"前三点击占比 {m.pct(top3)}，旺季 {d.get('peak_season') or '无'}")
    ctx.progress("竞品和自有 ASIN 的一周变化")
    since = (time.time() - 8 * 86400) * 1000
    for w in watch:
        s = _snaps(home, w["asin"], w["marketplace"], since)
        if len(s) < 2 or s[-1]["ts"] - s[0]["ts"] < 2 * 86400_000:
            continue
        name = w.get("label") or str(s[-1].get("title") or w["asin"])[:40]
        for d in diff_listing(s[0], s[-1]):
            if d["field"] in ("标题", "主图") and len(str(d["to"])) > 60:
                txt = f"{d['field']}改了"
            else:
                txt = f"{d['field']} {d['from']} → {d['to']}"
            own = w.get("kind") == "own"
            items.append(m.item(m.key_of("wk", w["asin"], d["field"], d["to"]), f"{'自有' if own else '竞品'} {name}：{txt}",
                                level="mid" if own and d["level"] == "high" else "low", group="ASIN 变化",
                                actions=[m.link("看这个 ASIN", f"/asin/{w['asin']}?marketplace={w['marketplace']}")]))
            facts.append(f"{'自有' if own else '竞品'} {w['asin']} {name}：{txt}")
        dr = (m.num(s[-1].get("review_count")) or 0) - (m.num(s[0].get("review_count")) or 0)
        if dr >= 20:
            facts.append(f"{'自有' if w.get('kind') == 'own' else '竞品'} {w['asin']} {name}：一周新增 {int(dr)} 条评论")
    if not facts:
        if errors:
            raise m.EngineError(f"Sorftime 取数失败：{errors[0]}", fix="到系统配置检查市场数据", link="settings:conn:market")
        return m.report("ok", "这周没有值得说的变化")
    ctx.progress("归纳本周要点")
    v = await _judge(_WEEKLY.format(facts="\n".join(facts[:60])))
    points = [p for p in (v or {}).get("points") or [] if isinstance(p, dict) and p.get("title")][:3]
    for n, p in enumerate(points):
        items.append(m.item(m.key_of("pt", p["title"]), str(p["title"]), level="high" if n == 0 else "mid", group="本周要点",
                            why=str(p.get("why") or "") + (f"　建议：{p['do']}" if p.get("do") else ""), sort=100 - n))
    head = str((v or {}).get("headline") or "") or (f"{len(items)} 处变化" if items else "各项平稳")
    return m.report("act" if points else "ok", head, items=items,
                    notes=(["AI 这次没能归纳，下面是原始变化"] if v is None else [])
                    + ([f"有 {len(errors)} 次取数没成功：{errors[0][:120]}"] if errors else []),
                    stats=[("关键词", len(kw_rows)), ("ASIN", len(watch)), ("变化", len([i for i in items if i["group"] == "ASIN 变化"]))],
                    tables=[{"title": "关键词", "columns": ["关键词", "月搜索", "环比", "同比", "前三点击", "CPC", "周排名变化"], "rows": kw_rows}] if kw_rows else [])


async def asin_alert(ctx) -> Dict[str, Any]:
    """看板记录的异动（近 7 天）。只读库，随时可看。"""
    from app.services import inbox_service
    rows = inbox_service._alerts()      # noqa: SLF001 —— 与收件箱同一份口径
    items = [m.item(m.key_of(r["id"]), r["title"], level="mid" if r["level"] == "warn" else "low", why=r["body"],
                    actions=[m.link("看这个 ASIN", r["link"])], sort=r["ts"], group="自有" if r["level"] == "warn" else "竞品") for r in rows]
    n = len(_watch())
    if not n:
        return m.report("nodata", "还没有监控任何 ASIN", fix="到市场看板加几个 ASIN", fix_link="/dashboard")
    own = sum(1 for r in rows if r["level"] == "warn")
    return m.report("act" if own else "ok", f"近 7 天 {len(rows)} 处异动" + (f"，{own} 处是自有" if own else "") if rows else "近 7 天没有异动",
                    items=items, stats=[("监控 ASIN", n), ("异动", len(rows))])
