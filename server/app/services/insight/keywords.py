"""关键词策略（对标 Helium 10 的「一次对话出完整广告关键词策略」）。

输入一个 ASIN 或种子词（可选：竞品 ASIN、售价、目标 ACoS、自己的店铺）→
  1. 定位：主关键词、价格段、所处阶段（挑战者 / 追赶者 / 头部）—— 决定分组配额和打法；
  2. 多源取词：Sorftime 反查本品流量词 + 竞品流量词 + 竞品核心词 + 拓展词；配了卖家精灵 / 自定义源
     （如 Helium 10）的再各取一遍拓展词；连了领星的店铺再读近 7 天的 SP 搜索词报表；
  3. 程序打分分组：精准核心 / 词组 / 广泛长尾 / 品牌防守 / 竞品品牌词（慎投）/ 竞品 ASIN 定投，
     共最多 150 个关键词，外加否定词（真实数据的高点击 0 单 + 意图不符 + 和产品无关）；
  4. 出价：有售价和目标 ACoS 时按「售价 × 转化率 × 目标 ACoS」压线（与打法推荐同一套规则），
     否则用推荐出价；广泛组按推荐出价 × 0.8 起步；
  5. 广告批量表：活动 / 广告组 / 匹配方式 / 词 / 出价，导出 Excel 后可直接整理上传。

数字全部程序算，AI 只写解读（不改分组、不改出价）。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.services.insight import ai, common as C, doc as D, fetch, jobs, metrics as M
from app.services.insight.market import SOURCE, _insert_ai

MAX_KEYWORDS = 150
MAX_NEGATIVES = 40
MAX_ASIN_TARGETS = 15
AUTO_COMPETITORS = 3
EXTRA_SEEDS = 2                 # 主词之外再拓展几个种子词
BROAD_BID_FACTOR = 0.8          # 广泛组起步出价 = 推荐出价 × 0.8（发现词用，出价低于精准）
NEG_MIN_CLICKS = 15             # 与领星广告优化的否词门槛一致：≥15 点击 0 单
HARVEST_MIN_ORDERS = 3          # ≥3 单的真实搜索词 = 已验证出单
EXTRA_SOURCE_TIMEOUT_S = 60.0
SEARCH_TERM_DAYS = 7

# 分组配额：挑战者（评论不够、价格没优势）先打长尾和词组，精准大词少放
QUOTA = {
    "challenger": {"exact": 10, "phrase": 40},
    "chaser": {"exact": 15, "phrase": 45},
    "leader": {"exact": 25, "phrase": 45},
}
STAGE_ZH = {"challenger": "挑战者", "chaser": "追赶者", "leader": "头部"}

# 意图不符：买这类词的人不是来买新品的。命中就整词否定（词组否定）。
INTENT_NEGATIVE = {
    "free", "used", "refurbished", "second hand", "secondhand", "diy", "how to", "tutorial", "pattern", "patterns",
    "template", "repair", "replacement part", "replacement parts", "manual", "instructions", "coupon", "rental",
    "wholesale lot", "pdf", "svg", "printable", "kostenlos", "gebraucht", "anleitung", "gratuit", "occasion",
    "gratis", "usado", "usato", "中古", "無料",
}
# 「主词 + 这些词」通常是在找配件而不是本品（yoga mat towel / yoga mat bag / phone case cleaner）。
# 只认词组的**中心词**（最后一个成分）落在这里、且主词本身的中心词不是它的情况
ACCESSORY_HEADS = {
    "strap", "straps", "bag", "bags", "towel", "towels", "holder", "holders", "cleaner", "spray", "case", "cases",
    "cover", "covers", "rack", "racks", "hanger", "hangers", "carrier", "sling", "wipes", "wipe", "stand", "stands",
    "mount", "mounts", "charger", "cable", "cord", "refill", "refills", "filter", "filters", "battery", "batteries",
    "sticker", "stickers", "decal", "decals", "organizer", "storage", "pouch", "sleeve", "lid", "lids", "tray",
    "replacement", "parts", "accessories", "accessory", "kit", "insert", "inserts", "pad", "pads",
}
_STOP = {
    "for", "with", "and", "the", "a", "an", "of", "in", "to", "on", "by", "at", "or", "from", "&", "+", "-",
    "für", "mit", "und", "der", "die", "das", "pour", "avec", "et", "le", "la", "les", "de", "des", "du",
    "per", "con", "e", "il", "di", "da", "y", "el", "para", "con", "en", "の", "用",
}
_NOT_PLURAL = {"this", "plus", "less", "news", "lens", "gas", "bus", "yes", "glass", "series", "species", "chaos", "canvas", "atlas", "bias"}
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

GROUPS = [
    ("exact", "精准核心", "Exact", "主词和最贴近的变体：转化最稳、出价最高的一组"),
    ("phrase", "词组", "Phrase", "含主词核心成分的中等长度词：放量主力"),
    ("broad", "广泛长尾", "Broad", "3 个词以上的长尾：便宜、发现新词，跑出单的再收进精准"),
    ("brand", "品牌防守", "Exact", "自己的品牌词：守住搜你品牌的人，别被竞品截走"),
    ("rival_brand", "竞品品牌词（慎投）", "Exact", "含其他品牌名的词：转化通常差，只在价格或评分有明显优势时小预算试"),
]


# ── 参数 ────────────────────────────────────────────────────────────────────

def _validate(p: Dict[str, Any]) -> Dict[str, Any]:
    mode = "asin" if p.get("mode") == "asin" else "keyword"
    query = C.asin(p.get("query") or p.get("asin")) if mode == "asin" else C.keyword(p.get("query") or p.get("keyword"))
    comps_raw = p.get("competitors") or []
    if isinstance(comps_raw, str):
        comps_raw = re.split(r"[\s,，;；]+", comps_raw)
    comps: List[str] = []
    for c in comps_raw:
        if str(c).strip():
            a = C.asin(c)
            if a != query and a not in comps:
                comps.append(a)
    if len(comps) > AUTO_COMPETITORS:
        raise ValueError(f"竞品最多填 {AUTO_COMPETITORS} 个")
    sid = p.get("sid")
    try:
        sid = int(sid) if sid not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        raise ValueError("店铺编号不对") from None
    return {"mode": mode, "query": query, "site": C.site(p.get("site") or p.get("marketplace")),
            "competitors": comps, "brand": str(p.get("brand") or "").strip()[:40],
            "price": C.opt_number(p.get("price"), "售价", 0.01, 100000),
            "target_acos": C.opt_number(p.get("target_acos"), "目标 ACoS", 1, 100),
            "sid": sid, "cross_sources": [str(x) for x in (p.get("cross_sources") or []) if str(x).strip()][:4]}


CALLS_KEYWORD = ["keyword_detail", "keyword_extends", "keyword_search_results"] + ["keyword_extends"] * EXTRA_SEEDS
CALLS_ASIN = ["product_detail", "product_traffic_terms", "product_traffic_terms", "competitor_product_keywords"]


def _estimate(p: Dict[str, Any]) -> int:
    total = fetch.cost_of(CALLS_KEYWORD) + fetch.cost_of(["product_traffic_terms"] * AUTO_COMPETITORS)
    if p.get("mode") == "asin":
        total += fetch.cost_of(CALLS_ASIN)
    return total


# ── 文本小工具 ──────────────────────────────────────────────────────────────

def norm(kw: str) -> str:
    # 词首尾的标点去掉（数据源里有 "yoga mat'" 这种），词中间的 ' - & 保留（women's、non-slip）
    text = re.sub(r"\s+", " ", str(kw or "").strip().lower())
    return " ".join(w for w in (re.sub(r"^[^\w&]+|[^\w&]+$", "", t) for t in text.split(" ")) if w)


def _stem(t: str) -> str:
    # 英文复数粗归一：mats → mat、boxes → box；3 个字母以下不动（yes、bus），几个常见非复数词例外
    if len(t) >= 4 and t.isascii() and t not in _NOT_PLURAL:
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith(("ses", "xes", "zes", "ches", "shes")):
            return t[:-2]
        if t.endswith("s") and not t.endswith("ss"):
            return t[:-1]
    return t


def tokens(text: str) -> List[str]:
    return [_stem(t) for t in _TOKEN.findall(norm(text)) if t not in _STOP]


def _has_phrase(kw_norm: str, phrase: str) -> bool:
    return re.search(r"(?<![^\W_])" + re.escape(phrase) + r"(?![^\W_])", kw_norm) is not None


def _near(t: str, c: str) -> bool:
    """t 是不是 c 的一字之差（拼错 / 多一个字母：matt≈mat、yogo≈yoga）。短词（<3）不做模糊。"""
    if t == c:
        return True
    if min(len(t), len(c)) < 3 or abs(len(t) - len(c)) > 1:
        return False
    if len(t) == len(c):
        diff = [i for i in range(len(t)) if t[i] != c[i]]
        # 一个字母不同（长度≥4 才算，免得 mat≈map）或相邻两个字母对调
        return (len(diff) == 1 and len(t) >= 4) or (
            len(diff) == 2 and diff[1] == diff[0] + 1 and t[diff[0]] == c[diff[1]] and t[diff[1]] == c[diff[0]])
    a, b = (t, c) if len(t) > len(c) else (c, t)
    return any(a[:i] + a[i + 1:] == b for i in range(len(a)))


def _alien_script(kw: str, core: Set[str]) -> bool:
    """主词是拉丁字母、这个词却是别的文字（美国站里冒出来的「瑜伽垫」）：判断不了相关性，既不投也不否。"""
    return all(c.isascii() for c in core) and any(ord(ch) > 0x2E7F for ch in kw)


_PREP = {"for", "with", "of", "in", "on", "to", "by", "from", "für", "mit", "pour", "avec", "de", "para", "con", "per"}


def head_noun(kw: str) -> str:
    """主词的中心词：英文名词短语的最后一个成分，介词前截断（led desk lamp → lamp；phone case for iphone → case）。"""
    words = norm(kw).split()
    for i, w in enumerate(words):
        if w in _PREP and i > 0:
            words = words[:i]
            break
    words = [w for w in words if w not in _STOP]
    return _stem(words[-1]) if words else ""


def _junk(kw: str) -> bool:
    """数据源偶尔给出的垃圾词：纯数字、一个字母、没有任何字母的符号串。"""
    letters = sum(ch.isalpha() for ch in kw)
    return letters < 2


def _joined(core: Set[str]) -> Set[str]:
    """主词各成分连写的所有排列（集合丢了顺序；成分 ≤3 个才排，多了不做）。单成分不算连写。"""
    from itertools import permutations
    if not 2 <= len(core) <= 3:
        return set()
    return {"".join(x) for x in permutations(sorted(core))}


def relevance(kw: str, core: Set[str], context: Set[str]) -> Tuple[float, float]:
    """(相关度 0~1, 主词成分覆盖率)。相关度 = 0.7 × 主词成分覆盖 + 0.3 × 其余成分在产品语境里的比例。

    「覆盖」容忍一字之差（matt≈mat）和连写（yogamat = yoga mat）：买家常这么搜，不能当成无关词去否定。"""
    toks = set(tokens(kw))
    if not toks or not core:
        return 0.0, 0.0
    joined = _joined(core)
    glued = {t for t in toks if any(j in t for j in joined)}          # yogamat / yogamats
    hit = set(core) if glued else {c for c in core if any(_near(t, c) for t in toks)}
    cov = len(hit) / len(core)
    rest = {t for t in toks - glued if not any(_near(t, c) for c in core)}
    ctx = (len(rest & context) / len(rest)) if rest else 1.0
    return round(0.7 * cov + 0.3 * ctx, 3), round(cov, 3)


# ── 取词 ────────────────────────────────────────────────────────────────────

class Pool:
    """所有来源的词汇总：同一个词（大小写 / 空格归一后）只留一行，记下每个来源给的数。"""

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}

    def add(self, kw: str, source: str, *, volume: Optional[float] = None, bid: Optional[float] = None,
            conversion: Optional[float] = None, kind: str = "", organic_p1: bool = False,
            competitor: str = "", orders: Optional[float] = None) -> None:
        key = norm(kw)
        if not key or len(key) > 120:
            return
        r = self.rows.get(key)
        if r is None:
            r = self.rows[key] = {"keyword": key, "sources": [], "volume": None, "volume_src": "", "bid": None,
                                  "conversion": None, "kind": "", "rivals_p1": set(), "rivals": set(),
                                  "orders": None, "evidence_sales": None}
        if source not in r["sources"]:
            r["sources"].append(source)
        # 搜索量 / 出价优先 Sorftime（同一口径），其它源只补空缺
        if volume is not None and (r["volume"] is None or (source.startswith("Sorftime") and not r["volume_src"].startswith("Sorftime"))):
            r["volume"], r["volume_src"] = volume, source
        if bid is not None and r["bid"] is None:
            r["bid"] = bid
        if conversion is not None and r["conversion"] is None:
            r["conversion"] = conversion
        if kind and not r["kind"]:
            r["kind"] = kind
        if competitor:
            r["rivals"].add(competitor)
            if organic_p1:
                r["rivals_p1"].add(competitor)
        if orders is not None:
            r["orders"] = (r["orders"] or 0) + orders


async def _extra_extends(sources: Sequence[str], kw: str, site: str) -> List[Dict[str, Any]]:
    """卖家精灵 / 自定义源（如 Helium 10）的拓展词。一家挂了不影响别家，也不影响报告。"""
    from app.services import cross_source

    async def one(src: str) -> Dict[str, Any]:
        label = cross_source.label_of(src)
        try:
            prov = cross_source._provider(src)
            rows, err = await asyncio.wait_for(prov.home_keyword_extends(kw, site), EXTRA_SOURCE_TIMEOUT_S)
        except asyncio.TimeoutError:
            return {"source": src, "label": label, "rows": [], "error": f"{int(EXTRA_SOURCE_TIMEOUT_S)} 秒没回"}
        except Exception as exc:  # noqa: BLE001 — 附加来源，失败照实写进报告
            return {"source": src, "label": label, "rows": [], "error": str(exc)[:200]}
        return {"source": src, "label": label, "rows": rows or [], "error": err}

    return list(await asyncio.gather(*(one(s) for s in sources)))


def extra_sources(requested: Sequence[str]) -> List[str]:
    """要用哪些附加来源：指定了就用指定的（只认真能取拓展词的），没指定就用全部配好的。"""
    from app.core import hub_settings
    from app.services import custom_source_registry as reg
    avail: List[str] = []
    if str(hub_settings.get("sellersprite_key") or "").strip():
        avail.append("sellersprite")
    for item in reg.list_all(redact=True):
        if item.get("enabled", True) and "home_keyword_extends" in (item.get("capabilities") or {}):
            avail.append(reg.full_id(str(item.get("id"))))
    if requested:
        return [s for s in requested if s in avail]
    return avail


async def search_terms(sid: int, days: int = SEARCH_TERM_DAYS) -> Dict[str, Any]:
    """店铺近 N 天 SP 搜索词报表，按词汇总（跨活动合并）。连不上领星返回 error，不抛。"""
    from app.services import lingxing_data as data
    from app.services import lingxing_service as gw
    agg: Dict[str, Dict[str, float]] = {}
    today = datetime.now(timezone.utc).date()
    ok_days, err = 0, ""
    for d in range(2, 2 + days):      # 跳过最近 2 天：广告报表有归因延迟
        day = (today - timedelta(days=d)).isoformat()
        try:
            rep = await data.fetch_dataset("sp_search_term_report", {"sid": sid, "report_date": day, "length": 300},
                                           ttl=7 * 86400, caller="keyword_strategy")
        except gw.LingXingError as exc:
            err = str(exc)[:200]
            continue
        ok_days += 1
        for r in rep.get("rows") or []:
            q = norm(r.get("query") or "")
            if not q:
                continue
            b = agg.setdefault(q, {"clicks": 0.0, "orders": 0.0, "cost": 0.0, "sales": 0.0})
            for k in b:
                try:
                    b[k] += float(r.get(k) or 0)
                except (TypeError, ValueError):
                    pass
    return {"terms": agg, "days": ok_days, "error": err if not ok_days else ""}


# ── 跑 ──────────────────────────────────────────────────────────────────────

async def run(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    site = p["site"]
    cur = C.currency(site)
    pool = Pool()
    bench: Optional[Dict[str, Any]] = None
    extras = extra_sources(p.get("cross_sources") or [])
    extra_task = None
    async with fetch.Session.open(on_spent=ctx.spent) as s:
        # 1. 定位
        ctx.step("position", "running")
        kw = p["query"]
        if p["mode"] == "asin":
            a = {"asin": p["query"], "amz_site": site}
            (det, e1), (t1, _e2), (t2, _e3), (core_kw, _e4) = await s.many([
                ("product_detail", a), ("product_traffic_terms", a), ("product_traffic_terms", {**a, "page": 2}),
                ("competitor_product_keywords", {"asin": p["query"], "keyword_support_site": site})])
            if not det:
                raise RuntimeError(s.unreachable(e1) or f"Sorftime 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
            from app.services.insight.playbook import main_keyword
            terms = _dedupe(M.traffic_rows((t1 or []) + (t2 or [])))
            kw = main_keyword(terms)
            if not kw:
                raise RuntimeError("这个 ASIN 没有可用的流量词，没法定位主关键词；换成关键词模式，直接给一个种子词")
            bench = {"detail": fetch.rec(det), "terms": terms}
            for r in terms:
                pool.add(r["keyword"], "Sorftime 本品流量词", volume=r["search_volume"], bid=r["bid"],
                         conversion=r["click_conversion"], kind=r["kind"])
            for r in fetch.lst(core_kw):
                if fetch.text(r.get("keyword")):
                    pool.add(fetch.text(r.get("keyword")), "Sorftime 本品核心词",
                             volume=fetch.val(r.get("monthly_search_volume")), kind=fetch.text(r.get("keyword_category")))
        if extras:
            extra_task = asyncio.create_task(_extra_extends(extras, kw, site))

        k = {"keyword": kw, "keyword_support_site": site}
        (detail, e1), (ext, e2), (serp, e3) = await s.many([
            ("keyword_detail", k), ("keyword_extends", k), ("keyword_search_results", k)])
        if not detail and not serp and not ext:
            raise RuntimeError(s.unreachable(e1, e2, e3) or f"Sorftime 没有「{kw}」的数据（{(e1 or e3 or '未返回数据')[:160]}），换一个更常见的说法试试")
        serp_rows = M.search_rows(serp)
        d = fetch.rec(detail)
        pool.add(kw, "Sorftime 主词", volume=fetch.val(d.get("monthly_search_volume")), bid=fetch.val(d.get("cpc")),
                 conversion=M.click_conversion(d.get("sales_volume_90d"), d.get("click_90d")))
        for r in M.extend_rows(ext):
            pool.add(r["keyword"], "Sorftime 拓展词", volume=r["search_volume"], bid=r["bid"],
                     conversion=r["click_conversion"], kind=r["kind"])
        position = locate(p, kw, bench, serp_rows, cur)
        ctx.step("position", "ok", f"主词「{kw}」· {position['price_label']} · {STAGE_ZH[position['stage']]}")

        # 2. 多源取词：竞品流量词 + 再拓展几个种子
        ctx.step("collect", "running")
        own = p["query"] if p["mode"] == "asin" else ""
        rivals = list(p["competitors"]) or _auto_rivals(serp_rows, own)
        seeds = _next_seeds(pool, kw, EXTRA_SEEDS)
        jobs_: List[Tuple[str, Dict[str, Any]]] = [("product_traffic_terms", {"asin": r, "amz_site": site}) for r in rivals]
        jobs_ += [("keyword_extends", {"keyword": sd, "keyword_support_site": site}) for sd in seeds]
        got = await s.many(jobs_)
        for asin_, (data, _err) in zip(rivals, got[:len(rivals)]):
            for r in _dedupe(M.traffic_rows(data or [])):
                p1 = bool(r["organic"] and r["organic"]["page"] == 1)
                pool.add(r["keyword"], "Sorftime 竞品流量词", volume=r["search_volume"], bid=r["bid"],
                         conversion=r["click_conversion"], kind=r["kind"], organic_p1=p1, competitor=asin_)
        for (data, _err) in got[len(rivals):]:
            for r in M.extend_rows(data or []):
                pool.add(r["keyword"], "Sorftime 拓展词", volume=r["search_volume"], bid=r["bid"],
                         conversion=r["click_conversion"], kind=r["kind"])
        calls, spent = list(s.calls), s.spent()

    extra_results: List[Dict[str, Any]] = []
    if extra_task is not None:
        try:
            extra_results = await asyncio.wait_for(extra_task, EXTRA_SOURCE_TIMEOUT_S + 5)
        except asyncio.TimeoutError:
            extra_task.cancel()
            extra_results = [{"source": x, "label": x, "rows": [], "error": "没回"} for x in extras]
    for res in extra_results:
        for r in res["rows"]:
            pool.add(str(r.get("keyword") or ""), res["label"], volume=fetch.val(r.get("monthly_search")),
                     bid=fetch.val(r.get("cpc")), orders=None)
            if r.get("evidence_sales") is not None:
                pool.rows[norm(r["keyword"])]["evidence_sales"] = fetch.val(r.get("evidence_sales"))
    st: Dict[str, Any] = {"terms": {}, "days": 0, "error": ""}
    if p.get("sid"):
        st = await search_terms(int(p["sid"]))
        for q, b in st["terms"].items():
            if b["orders"] >= HARVEST_MIN_ORDERS:
                pool.add(q, "领星搜索词报表", orders=b["orders"])
    n_src = 1 + len([r for r in extra_results if r["rows"]]) + (1 if st["days"] else 0)
    ctx.step("collect", "ok", f"{len(pool.rows)} 个候选词，来自 {n_src} 个数据源；竞品 {len(rivals)} 个")

    # 3. 打分分组
    ctx.step("compute", "running")
    plan = build_plan(pool, kw, position, bench, serp_rows, rivals, own, st, p)
    ctx.step("compute", "ok", f"{plan['total']} 个关键词 · {len(plan['negatives'])} 个否定词 · {len(plan['asin_targets'])} 个 ASIN 定投")

    facts, doc = render(p, kw, site, cur, position, plan, extra_results, st, rivals)
    ctx.step("ai", "running")
    res = await ai.interpret(
        "你是亚马逊广告负责人，给执行同事讲这份关键词策略怎么上线。分组、出价、否定词都是程序定好的，你只解释为什么这么分、先开哪几组、怎么调。",
        "## 一句话策略\n（结合定位：阶段、价格段）\n## 上线顺序\n（编号列表：先开哪几个活动、日预算怎么分配）\n"
        "## 否定词怎么用\n## 两周后怎么调\n（哪些指标到了就把广泛组跑出单的词收进精准、哪些词降价或暂停）",
        facts, limit=1000)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    _insert_ai(doc, res)
    extra_lines = [f"附加数据源「{r['label']}」：" + (f"取到 {len(r['rows'])} 个拓展词" if r["rows"] else f"没取到（{r['error'] or '空'}）")
                   for r in extra_results]
    if p.get("sid"):
        extra_lines.append(f"领星 SP 搜索词报表：读到 {st['days']} 天（近 {SEARCH_TERM_DAYS} 天，跳过最近 2 天的归因延迟）"
                           + (f"，失败原因：{st['error']}" if st.get("error") else ""))
    doc["sections"].append(C.declaration(SOURCE, spent, calls, extra_lines + [
        "相关度 = 0.7 × 主词成分覆盖 + 0.3 × 其余成分在产品语境（标题和竞品流量词高频成分）里的比例；不含主词成分时：本品 / 竞品确实从它拿到流量的算相邻类目词（不否定），一个成分都不沾的才判无关；连写和一字之差算含主词；别的文字（美国站的中文词）不投也不否；中心词是配件（主词 + towel / bag / strap 等）或没有主词中心词（yoga mat 的 yoga blocks）的不进精准，本品没有这个流量的不投。",
        f"否定词：领星真实数据里 ≥{NEG_MIN_CLICKS} 点击 0 单的搜索词（否定精准）；含免费 / 二手 / DIY / 教程等意图不符的词（否定词组）。",
        "金额单位是站点币种 " + cur + "。"]))
    doc["meta"] = f"数据源 {SOURCE}" + "".join(f" + {r['label']}" for r in extra_results if r["rows"]) + \
                  (" + 领星" if st["days"] else "") + f" · 站点 {site} · 约扣 {spent} 点" + \
                  (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "calls": calls, "spent": spent}


def _dedupe(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[str] = set()
    out = []
    for r in rows:
        k = norm(r.get("keyword") or "")
        if k and k not in seen:
            seen.add(k)
            out.append(r)
    return out


def _auto_rivals(serp_rows: Sequence[Dict[str, Any]], own: str) -> List[str]:
    """没指定竞品：取首页自然位里月销最高的 3 个（不含自己）。"""
    cands = [r for r in serp_rows if r["asin"] and r["asin"] != own]
    cands.sort(key=lambda r: r.get("units") or 0, reverse=True)
    return [r["asin"] for r in cands[:AUTO_COMPETITORS]]


def _next_seeds(pool: Pool, main: str, n: int) -> List[str]:
    """再拓展的种子：含全部主词成分、2~4 个词、搜索量最大的几个（不含主词本身）。"""
    core = set(tokens(main))
    cands = [r for r in pool.rows.values()
             if r["keyword"] != norm(main) and core <= set(tokens(r["keyword"])) and 2 <= len(r["keyword"].split()) <= 4]
    cands.sort(key=lambda r: r["volume"] or 0, reverse=True)
    return [r["keyword"] for r in cands[:n]]


def locate(p: Dict[str, Any], kw: str, bench: Optional[Dict[str, Any]], serp_rows: Sequence[Dict[str, Any]],
           cur: str) -> Dict[str, Any]:
    """市场定位：价格段（对比首页中位价）+ 阶段（评论数对比首页前 10 的门槛）。"""
    serp_median = M.median(r.get("price") for r in serp_rows)
    thr = M.review_threshold(list(serp_rows))
    own_price = p.get("price") or (fetch.val(bench["detail"].get("price")) if bench else None)
    own_reviews = fetch.val(bench["detail"].get("review_count")) if bench else None
    own_rating = fetch.val(bench["detail"].get("star_rating")) if bench else None
    brand = p.get("brand") or (fetch.text(bench["detail"].get("brand")) if bench else "")
    ratio = (own_price / serp_median) if own_price and serp_median else None
    if ratio is None:
        price_band, price_label = "unknown", "价格段未知"
    elif ratio < 0.8:
        price_band, price_label = "low", f"低价位（{C.money(own_price, cur)}，首页中位价的 {ratio:.0%}）"
    elif ratio > 1.2:
        price_band, price_label = "high", f"高价位（{C.money(own_price, cur)}，首页中位价的 {ratio:.0%}）"
    else:
        price_band, price_label = "mid", f"主流价位（{C.money(own_price, cur)}，首页中位价的 {ratio:.0%}）"
    if own_reviews is None:
        stage, why = "challenger", "没有自己的评论数据（关键词模式按新品算）"
    elif thr["min_top"] is not None and own_reviews < thr["min_top"]:
        stage, why = "challenger", f"评论 {C.n0(own_reviews)} 条，低于首页前 10 最少的 {C.n0(thr['min_top'])} 条"
    elif thr["median_top"] is not None and own_reviews < thr["median_top"]:
        stage, why = "chaser", f"评论 {C.n0(own_reviews)} 条，够进首页、低于前 10 中位数 {C.n0(thr['median_top'])} 条"
    else:
        stage, why = "leader", f"评论 {C.n0(own_reviews)} 条，不低于首页前 10 中位数 {C.n0(thr['median_top'])} 条"
    return {"main": kw, "price": own_price, "serp_median_price": serp_median, "price_band": price_band,
            "price_label": price_label, "stage": stage, "stage_why": why, "reviews": own_reviews,
            "rating": own_rating, "brand": brand, "threshold": thr}


def _brand_tokens(serp_rows: Sequence[Dict[str, Any]], own_brand: str, core: Set[str]) -> Dict[str, str]:
    """首页出现的其他品牌 → {小写品牌名: 原名}。和主词成分重名的品牌（比如品牌就叫 Yoga）不算，免得误伤。"""
    out: Dict[str, str] = {}
    own = norm(own_brand)
    for r in serp_rows:
        b = norm(r.get("brand") or "")
        if not b or b == own or len(b) < 3 or b in ("generic", "unbranded", "amazon basics", "amazonbasics"):
            continue
        if set(tokens(b)) & core:
            continue
        out[b] = r.get("brand") or b
    return out


def _bid_for(row: Dict[str, Any], group: str, price: Optional[float], target_acos: Optional[float],
             main_conv: Optional[float]) -> Tuple[Optional[float], str]:
    """出价：有售价 + 目标 ACoS 时按可承受线压（同打法推荐）；否则推荐出价；广泛组再 × 0.8。"""
    from app.services.insight.playbook import bids
    rec = row.get("bid")
    if price and target_acos:
        b = bids([{"keyword": row["keyword"], "bid": rec, "click_conversion": row.get("conversion")}],
                 price, target_acos, main_conv)[0]
        sug, why = b["suggest"], b["status"]
        row["cap"] = b["cap"]
        if b["status"] == "太贵，先不投":
            # 推荐出价超过可承受线 1.5 倍：按推荐出价投一定亏。批量表里给可承受线（位置会靠后），这里把账写明白
            why = f"太贵：推荐 {rec:.2f} > 可承受 {b['cap']:.2f} 的 1.5 倍"
            row["over_cap"] = True
    else:
        sug, why = rec, "推荐出价" if rec is not None else "数据源没给出价"
    if sug is not None and group == "broad":
        sug, why = round(sug * BROAD_BID_FACTOR, 2), why + f" × {BROAD_BID_FACTOR:g}（广泛）"
    return sug, why


def build_plan(pool: Pool, kw: str, position: Dict[str, Any], bench: Optional[Dict[str, Any]],
               serp_rows: Sequence[Dict[str, Any]], rivals: Sequence[str], own_asin: str,
               st: Dict[str, Any], p: Dict[str, Any]) -> Dict[str, Any]:
    core = set(tokens(kw))
    title = fetch.text(bench["detail"].get("title")) if bench else ""
    # 产品语境：标题成分 + 竞品流量词里出现 ≥3 次的成分
    freq: Dict[str, int] = {}
    for r in pool.rows.values():
        for t in set(tokens(r["keyword"])):
            freq[t] = freq.get(t, 0) + 1
    context = set(tokens(title)) | {t for t, n in freq.items() if n >= 3}
    own_brand = position.get("brand") or ""
    own_brand_n = norm(own_brand)
    rival_brands = _brand_tokens(serp_rows, own_brand, core)

    negatives: List[Dict[str, Any]] = []
    neg_keys: Set[str] = set()

    def add_neg(term: str, match: str, reason: str, evidence: str = "") -> None:
        key = (norm(term), match)
        if key[0] and key not in neg_keys and len(negatives) < MAX_NEGATIVES:
            neg_keys.add(key)
            negatives.append({"keyword": key[0], "match": match, "reason": reason, "evidence": evidence})

    # 真实数据：≥15 点击 0 单
    for q, b in sorted(st.get("terms", {}).items(), key=lambda x: -x[1]["clicks"]):
        if b["clicks"] >= NEG_MIN_CLICKS and b["orders"] == 0:
            rel, _cov = relevance(q, core, context)
            add_neg(q, "否定精准", "店铺真实数据：高点击 0 单",
                    f"近 {st['days']} 天 {int(b['clicks'])} 点击 0 单，花费 {b['cost']:.2f}" + ("（和本品相关度低）" if rel < 0.4 else ""))

    kw_words = set(norm(kw).split())
    head = head_noun(kw)
    scored = []
    adjacent: List[Dict[str, Any]] = []
    skipped = {"alien": 0}
    for r in pool.rows.values():
        k = r["keyword"]
        if _junk(k):
            continue
        rel, cov = relevance(k, core, context)
        intent = next((w for w in sorted(INTENT_NEGATIVE, key=len, reverse=True) if _has_phrase(k, w)), "")
        if intent:
            add_neg(intent, "否定词组", "意图不符", f"例：{k}")
            continue
        last = (k.split() or [""])[-1]
        own_traffic = any(src in r["sources"] for src in ("Sorftime 本品流量词", "Sorftime 本品核心词", "领星搜索词报表"))
        sold = bool(r.get("orders") or 0)
        toks_k = set(tokens(k))
        has_head = not head or any(_near(t, head) for t in toks_k) or any(j in t for t in toks_k for j in _joined(core))
        if cov > 0 and not has_head and not sold and not own_traffic:
            # 有主词的修饰成分、却没有中心词：yoga mat 的 yoga blocks / yoga towel —— 多半是别的产品
            adjacent.append({"keyword": k, "volume": r["volume"],
                             "why": f"没有中心词「{head}」，多半是别的产品；没投也没否，自动广告跑出单再收"})
            continue
        if (cov > 0 and last in ACCESSORY_HEADS and last not in kw_words and _stem(last) not in core and not sold):
            if not own_traffic:
                adjacent.append({"keyword": k, "volume": r["volume"],
                                 "why": f"中心词是「{last}」，多半在找配件；没投也没否，自动广告跑出单再收"})
                continue
            accessory = True     # 本品确实从它拿到流量：可以投，但只进词组、不进精准
        else:
            accessory = not has_head   # 本品有流量 / 出过单但缺中心词：同样只进词组
        if own_brand_n and _has_phrase(k, own_brand_n):
            group = "brand"
        elif any(_has_phrase(k, b) for b in rival_brands):
            group = "rival_brand"
        elif _alien_script(k, core):
            skipped["alien"] += 1
            continue
        elif cov == 0:
            # 不含主词成分。本品 / 竞品首页确实从它拿到流量、或店里出过单的，是相邻类目词，不能否；
            # 只有和主词、产品语境（标题 + 高频成分）一个成分都不沾的，才判无关
            evidence = (r["orders"] or 0) > 0 or r["rivals"] or any(
                src in r["sources"] for src in ("Sorftime 本品流量词", "Sorftime 本品核心词", "领星搜索词报表"))
            if evidence or rel > 0:
                adjacent.append({"keyword": k, "volume": r["volume"], "why": (
                    "本品流量词" if "Sorftime 本品流量词" in r["sources"] or "Sorftime 本品核心词" in r["sources"]
                    else f"{len(r['rivals_p1'])} 个竞品自然位在首页" if r["rivals_p1"]
                    else f"{len(r['rivals'])} 个竞品的流量词" if r["rivals"]
                    else "店里出过单" if (r["orders"] or 0) > 0 else "成分在产品语境里")})
            elif r["volume"] and "Sorftime 主词" not in r["sources"]:
                add_neg(k, "否定精准", "和产品无关", f"不含主词「{kw}」的成分，也不沾标题和竞品流量词的高频成分")
            continue
        else:
            group = ""
        verified = (r.get("orders") or 0) >= HARVEST_MIN_ORDERS
        vol = r["volume"] or 0
        cover = len(r["rivals_p1"])
        # 排序分：搜索量 × 相关度 ×（1 + 0.3 × 竞品首页覆盖数）；已在店里出过单的直接置顶
        score = (vol or 1) * max(rel, 0.05) * (1 + 0.3 * cover) * (100 if verified else 1)
        scored.append({**r, "rel": rel, "cov": cov, "group": group, "verified": verified, "score": score,
                       "accessory": accessory,
                       "words": len(k.split()), "rivals_p1": sorted(r["rivals_p1"]), "rivals": sorted(r["rivals"])})
    scored.sort(key=lambda x: x["score"], reverse=True)

    quota = QUOTA[position["stage"]]
    groups: Dict[str, List[Dict[str, Any]]] = {g[0]: [] for g in GROUPS}
    total = 0

    def put(row: Dict[str, Any], g: str) -> bool:
        nonlocal total
        if total >= MAX_KEYWORDS:
            return False
        groups[g].append(row)
        total += 1
        return True

    if own_brand_n:
        # 品牌词本身一定要有（就算数据源没收录）
        if not any(r["keyword"] == own_brand_n for r in scored):
            scored.insert(0, {"keyword": own_brand_n, "sources": ["品牌名"], "volume": None, "bid": None, "conversion": None,
                              "kind": "", "rel": 1.0, "cov": 0.0, "group": "brand", "verified": False, "score": 0,
                              "words": len(own_brand_n.split()), "rivals_p1": [], "rivals": [], "orders": None,
                              "evidence_sales": None, "volume_src": ""})
    for r in scored:
        if r["group"] in ("brand", "rival_brand"):
            if r["group"] == "rival_brand" and len(groups["rival_brand"]) >= 15:
                continue
            put(r, r["group"])
    rest = [r for r in scored if not r["group"]]
    for r in rest:
        if len(groups["exact"]) >= quota["exact"]:
            break
        if r["verified"] or (r["cov"] == 1 and r["words"] <= 4 and r["rel"] >= 0.6 and not r.get("accessory")):
            r["group"] = "exact"
            put(r, "exact")
    for r in rest:
        if r["group"] or len(groups["phrase"]) >= quota["phrase"]:
            continue
        if r["cov"] >= 0.5 and 2 <= r["words"] <= 5 and r["rel"] >= 0.45:
            r["group"] = "phrase"
            put(r, "phrase")
    for r in rest:
        if r["group"]:
            continue
        if r["rel"] >= 0.4 and r["words"] >= 3:
            r["group"] = "broad"
            if not put(r, "broad"):
                break

    main_conv = next((r["conversion"] for r in scored if r["keyword"] == norm(kw)), None)
    for g, rows in groups.items():
        for r in rows:
            r["suggest"], r["bid_rule"] = _bid_for(r, g, p.get("price") or position.get("price"),
                                                   p.get("target_acos"), main_conv)

    # ASIN 定投：首页自然位（不含自己）里，价格或评分比你差的 = 能抢；其余列出来观察
    targets = []
    own_price, own_rating = position.get("price"), position.get("rating")
    for r in sorted([x for x in serp_rows if x["asin"] and x["asin"] != own_asin],
                    key=lambda x: x.get("units") or 0, reverse=True):
        why = []
        if own_price and r.get("price") and r["price"] > own_price * 1.05:
            why.append(f"它贵 {M.pct(r['price'] - own_price, own_price):.0f}%")
        if own_rating and r.get("rating") and r["rating"] < own_rating - 0.05:
            why.append(f"它评分低 {own_rating - r['rating']:.1f}")
        targets.append({**r, "why": "；".join(why), "attack": bool(why)})
    targets.sort(key=lambda x: (not x["attack"], -(x.get("units") or 0)))
    targets = targets[:MAX_ASIN_TARGETS]

    return {"groups": groups, "total": total, "negatives": negatives, "asin_targets": targets,
            "quota": quota, "core": sorted(core), "pool_size": len(pool.rows),
            "dropped": max(0, len(scored) - total), "rival_brands": sorted(rival_brands.values()),
            "adjacent": sorted(adjacent, key=lambda x: -(x["volume"] or 0))[:20], "skipped_alien": skipped["alien"]}


# ── 报告 ────────────────────────────────────────────────────────────────────

def _src_short(sources: Sequence[str]) -> str:
    """表里的「来源」列：去掉重复的「Sorftime 」前缀，一行放得下（Excel 里也一样）。"""
    return " · ".join(x.replace("Sorftime ", "") for x in sources[:4])


def _campaign(kw: str, group_zh: str) -> str:
    return f"SP-{kw[:40]}-{group_zh}"


def render(p: Dict[str, Any], kw: str, site: str, cur: str, pos: Dict[str, Any], plan: Dict[str, Any],
           extra_results: List[Dict[str, Any]], st: Dict[str, Any], rivals: Sequence[str]) -> tuple:
    G = plan["groups"]
    stage_zh = STAGE_ZH[pos["stage"]]
    secs: List[Dict[str, Any]] = []
    counts = {g: len(G[g]) for g, *_ in GROUPS}
    over = sum(1 for g, *_ in GROUPS for r in G[g] if r.get("over_cap"))
    verdict = {"label": f"{stage_zh} · {plan['total']} 个词", "tone": "brand"}
    strategy = {
        "challenger": "评论和排名还拼不过首页：精准大词少放、出价压线，预算主要给词组和长尾，先拿便宜的单攒评论和权重。",
        "chaser": "已经够得上首页：精准词正常投，词组放量，长尾继续找新词，重点盯住首页覆盖的竞品词。",
        "leader": "已经是头部：精准核心和品牌词守住位置，词组和长尾只保留出过单的，预算向利润高的词集中。",
    }[pos["stage"]]
    secs.append(D.section("结论", [
        D.stats([
            D.stat("主关键词", kw, "ASIN 模式取它自然位在首页、搜索量最大的词" if p["mode"] == "asin" else "你给的种子词"),
            D.stat("阶段", stage_zh, pos["stage_why"]),
            D.stat("价格段", pos["price_label"].split("（")[0], pos["price_label"][len(pos["price_label"].split("（")[0]):].strip("（）") or "没有售价"),
            D.stat("关键词", f"{plan['total']} 个", f"从 {plan['pool_size']} 个候选里选出；否定 {len(plan['negatives'])} 个"),
        ]),
        D.note(f"打法：{strategy}", "brand"),
        D.note(f"按售价 {C.amt(p.get('price') or pos.get('price'), cur)}、目标 ACoS {p.get('target_acos'):g}% 算，{over} 个词的推荐出价超过可承受线 1.5 倍"
               f"（主要是大词）。批量表里它们按可承受线出价，位置会靠后；想冲排名就短期放宽 ACoS，或先把售价 / 转化率做上去。", "warn")
        if over else None,
        D.table(["分组", "匹配方式", "词数", "用途"],
                [[zh, match, D.cell(str(counts[g]), counts[g]), D.cell(use, tone="muted")] for g, zh, match, use in GROUPS if counts[g]]
                + [["竞品 ASIN 定投", "商品定投", D.cell(str(len(plan["asin_targets"])), len(plan["asin_targets"])),
                    D.cell("首页竞品详情页里截流，优先打价格或评分不如你的", tone="muted")],
                   ["否定词", "否定精准 / 词组", D.cell(str(len(plan["negatives"])), len(plan["negatives"])),
                    D.cell("开广告当天就加上，挡掉无效点击", tone="muted")]],
                num=[2], sheet="分组概览"),
    ], key="verdict"))

    def kw_table(rows: List[Dict[str, Any]], sheet: str) -> Dict[str, Any]:
        return D.table(["关键词", "月搜索", "相关度", "竞品首页覆盖", "推荐出价", "建议出价", "出价依据", "来源"],
                       [[D.cell(r["keyword"] + (" ✓" if r.get("verified") else ""), strong=bool(r.get("verified"))),
                         C.c_num(r["volume"]), D.cell(f"{r['rel']:.2f}", r["rel"]),
                         D.cell(f"{len(r['rivals_p1'])}/{len(rivals)}" if rivals else "—", len(r["rivals_p1"])),
                         C.c_amt(r["bid"], cur), C.c_amt(r["suggest"], cur, tone="good" if r["suggest"] is not None else None),
                         D.cell(r["bid_rule"], tone="muted"), D.cell(_src_short(r["sources"]), tone="muted")]
                        for r in rows], num=[1, 2, 3, 4, 5], nowrap=[0, 6], sheet=sheet)

    for g, zh, match, use in GROUPS:
        if G[g]:
            secs.append(D.section(f"{zh}（{match}）", [
                D.note("✓ = 店铺真实数据里已经出过 ≥3 单的词，排在最前。", "good") if any(r.get("verified") for r in G[g]) else None,
                kw_table(G[g], zh)], desc=use, key=f"g_{g}"))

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
            D.table(["否定词", "匹配", "原因", "依据"],
                    [[n["keyword"], n["match"], D.cell(n["reason"], tone="bad" if "真实" in n["reason"] else "warn"),
                      D.cell(n["evidence"], tone="muted")] for n in plan["negatives"]], sheet="否定词"),
        ], key="neg"))

    if plan.get("adjacent"):
        secs.append(D.section("没放进分组、也不否定的词", [
            D.note("两类：不含主词但本品或竞品确实从它拿到流量的相邻类目词；中心词是配件的词（主词 + towel / bag / strap 这类）。"
                   "自动广告会覆盖到它们，跑出单再收进手动组；现在否掉会误伤。"),
            D.table(["关键词", "月搜索", "为什么不否定"],
                    [[r["keyword"], C.c_num(r["volume"]), D.cell(r["why"], tone="muted")] for r in plan["adjacent"]],
                    num=[1], sheet="相邻类目词"),
        ], key="adjacent"))

    bulk = []
    for g, zh, match, _use in GROUPS:
        for r in G[g]:
            if r.get("over_cap") and r.get("cap"):
                bid = r["cap"] * (BROAD_BID_FACTOR if g == "broad" else 1)
                bulk.append([_campaign(kw, zh), zh, match, r["keyword"], C.c_amt(round(bid, 2), cur),
                             D.cell("按可承受线出价，低于推荐出价，位置会靠后", tone="warn")])
            else:
                bulk.append([_campaign(kw, zh), zh, match, r["keyword"], C.c_amt(r["suggest"], cur),
                             D.cell("" if r["suggest"] is not None else "数据源没给出价：用后台建议竞价起步", tone="muted")])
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
           "verdict": verdict, "verdict_text": strategy, "sections": secs}
    facts = {
        "主关键词": kw, "站点": site, "阶段": stage_zh, "阶段依据": pos["stage_why"], "价格段": pos["price_label"],
        "打法": strategy, "候选词数": plan["pool_size"], "入选词数": plan["total"],
        "分组": {zh: [f"{r['keyword']}（月搜索 {C.n0(r['volume'])}，建议出价 {C.amt(r['suggest'], cur)}）" for r in G[g][:12]]
               for g, zh, *_ in GROUPS if G[g]},
        "分组词数": {zh: counts[g] for g, zh, *_ in GROUPS},
        "ASIN定投": [f"{t['asin']}（{t['why'] or '观察'}）" for t in plan["asin_targets"][:8]],
        "否定词": [f"{n['keyword']}（{n['match']}：{n['reason']}）" for n in plan["negatives"][:15]],
        "没放进分组也不否定": [r["keyword"] for r in (plan.get("adjacent") or [])[:10]],
        "领星真实数据天数": st.get("days") or 0,
        "附加数据源": {r["label"]: len(r["rows"]) for r in extra_results},
        "出价规则": ("按售价 × 转化率 × 目标 ACoS 压线" if p.get("price") and p.get("target_acos") else "数据源推荐出价") +
                f"；广泛组 × {BROAD_BID_FACTOR:g}",
        "推荐出价超过可承受线的词数": over,
    }
    return facts, doc


jobs.register(jobs.Kind(
    key="keyword_strategy", label="关键词策略", group="keywords",
    steps=[("position", "市场定位"), ("collect", "多源取词"), ("compute", "打分分组"), ("ai", "AI 写上线说明")],
    run=run, estimate=_estimate, validate=_validate,
    title=lambda p: f"{p['query']} · {p['site']}" + (f" · 竞品 {len(p['competitors'])}" if p.get("competitors") else ""),
))
