"""关键词策略（对标 Helium 10 的「一次对话出完整广告关键词策略」）。

输入一个 ASIN 或种子词（可选：竞品 ASIN、售价、目标 ACoS、自己的店铺、产品规格、数据源、分析用的智能体）→
  0. 读懂产品（product_profile）：Listing 原文 + 买家评价 → 规格 / 有什么 / **没有什么** / 人群 / 场景，
     AI 抽取、程序逐条核实出处（2026-12-09 加：之前只看标题做字面匹配，不带 Wi-Fi 的相机照样推 wifi 词）；
  1. 定位：主关键词、价格段、所处阶段（挑战者 / 追赶者 / 头部）—— 决定分组配额和打法；
  2. 多源取词：主数据源反查本品流量词 + 竞品流量词 + 竞品核心词 + 拓展词；配了卖家精灵 / 自定义源
     （如 Helium 10）的再各取一遍拓展词；连了领星的店铺再读近 7 天的 SP 搜索词报表；
  2.5 逐词核对产品（keyword_fit）：程序按核实过的「没有」挡属性冲突，AI 分批判每个词该投 / 该否 / 观察；
     冲突的、别的产品的进否定词（能否定词组就否定词组，会误伤要投的词时改否定精准）；
  3. 程序打分分组：精准核心 / 词组 / 广泛长尾 / 品牌防守 / 竞品品牌词（慎投）/ 竞品 ASIN 定投，
     共最多 150 个关键词，外加属性或意图冲突的否定词。店铺级高点击零单只列为复核候选；
  4. 出价：有售价和目标 ACoS 时按「售价 × 转化率 × 目标 ACoS」压线（与打法推荐同一套规则），
     否则用推荐出价；广泛组按推荐出价 × 0.8 起步；
  5. 广告批量表：活动 / 广告组 / 匹配方式 / 词 / 出价，导出 Excel 后可直接整理上传。

数字全部程序算；AI 读产品、判词（结论经程序核实）、写上线说明，不改出价。
主数据源走 keyword_sources 的协议（Sorftime / Helium 10 / 西柚，可选），报告渲染在 keywords_report。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.services.insight import ai, common as C, fetch, jobs, keyword_fit as KF, keyword_sources, product_profile as PP
from app.services.insight import metrics as M
from app.services.insight.keyword_spec import BROAD_BID_FACTOR, GROUPS, HARVEST, OWN_ROLES, QUOTA, STAGE_ZH, label, role_of
from app.services.insight.keyword_text import (
    ACCESSORY_HEADS, INTENT_NEGATIVE, alien_script, has_phrase, head_noun, is_junk, joined_forms, near, norm, relevance, stem, tokens,
)

MAX_KEYWORDS = 150
MAX_NEGATIVES = 80
PRODUCT_TEXT_MAX = 4000
MAX_ASIN_TARGETS = 15
AUTO_COMPETITORS = 3
EXTRA_SEEDS = 2                 # 主词之外再拓展几个种子词
NEG_MIN_CLICKS = 15             # 与领星广告优化的否词门槛一致：≥15 点击 0 单
HARVEST_MIN_ORDERS = 3          # ≥3 单的真实搜索词 = 已验证出单
EXTRA_SOURCE_TIMEOUT_S = 60.0
SEARCH_TERM_DAYS = 7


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
    if type(sid) not in (str, int, type(None)):
        raise ValueError("店铺编号不对")
    if sid in (None, "", 0, "0"):
        sid = None
    else:
        if not re.fullmatch(r"[1-9][0-9]{0,17}", str(sid).strip()):
            raise ValueError("店铺编号不对")
        # 表单的店铺来源 /api/lingxing/read/sellers 仅向管理员开放。
        from app.core.security import is_admin
        if not is_admin():
            raise ValueError("仅管理员可引用领星 API 店铺搜索词")
        sid = int(sid)
    from app.services import cross_source
    source = str(p.get("source") or keyword_sources.DEFAULT).strip()
    # 「全部已接的」：默认那家出报告，其余已接的按统一口径核对核心指标（ADR-0072）
    cross_all = cross_source.is_all(source)
    if cross_all:
        source = keyword_sources.default_ready()
    if getattr(keyword_sources.get(source), "explicit_only", False) and (sid or p.get("cross_sources")):
        raise ValueError("选择本机网页时不混用额外词源或领星 API，请取消额外来源")
    local_item=p.get("local_item")
    if local_item is not None:
        if (not getattr(keyword_sources.get(source),"explicit_only",False) or mode!="asin" or
                not isinstance(local_item,dict) or set(local_item)!={"shop","msku","revision"} or
                not all(isinstance(v,str) and v and len(v)<=100 for v in local_item.values())):
            raise ValueError("请从已授权的领星商品档案中选择一个 MSKU")
    keyword_sources.get(source)                        # 不认识的数据源直接拒，不悄悄换成别家
    agent = jobs.clean_agent(p.get("agent"))
    return {"mode": mode, "query": query, "site": C.site(p.get("site") or p.get("marketplace")),
            "competitors": comps, "brand": str(p.get("brand") or "").strip()[:40],
            "price": C.opt_number(p.get("price"), "售价", 0.01, 100000),
            "target_acos": C.opt_number(p.get("target_acos"), "目标 ACoS", 1, 100),
            **({"local_item":local_item} if local_item else {}),
            "sid": sid, "cross_sources": [str(x) for x in (p.get("cross_sources") or []) if str(x).strip()][:4],
            "source": source, "cross_all": cross_all, "agent": agent,
            "product_text": str(p.get("product_text") or "").strip()[:PRODUCT_TEXT_MAX]}


def _estimate(p: Dict[str, Any]) -> int:
    return keyword_sources.get(p.get("source") or keyword_sources.DEFAULT).estimate(
        p.get("mode") or "keyword", AUTO_COMPETITORS, EXTRA_SEEDS)


# ── 取词 ────────────────────────────────────────────────────────────────────

class Pool:
    """所有来源的词汇总：同一个词（大小写 / 空格归一后）只留一行，记下每个来源给的数。

    primary 是主数据源的名字：搜索量 / 出价优先用它的（同一口径），其它源只补空缺。"""

    def __init__(self, primary: str = "Sorftime") -> None:
        self.primary = primary
        self.rows: Dict[str, Dict[str, Any]] = {}

    def add(self, kw: str, source: str, *, volume: Optional[float] = None, bid: Optional[float] = None,
            conversion: Optional[float] = None, kind: str = "", organic_p1: bool = False,
            competitor: str = "", orders: Optional[float] = None) -> None:
        key = norm(kw)
        if not key or len(key) > 120:
            return
        r = self.rows.get(key)
        if r is None:
            r = self.rows[key] = {"keyword": key, "sources": [], "roles": set(), "volume": None, "volume_src": "",
                                  "bid": None, "conversion": None, "kind": "", "rivals_p1": set(), "rivals": set(),
                                  "orders": None, "evidence_sales": None}
        if source not in r["sources"]:
            r["sources"].append(source)
        r["roles"].add(role_of(source))
        mine = source.startswith(self.primary + " ")
        if volume is not None and (r["volume"] is None or (mine and not r["volume_src"].startswith(self.primary + " "))):
            r["volume"], r["volume_src"] = volume, source
        if bid is not None and bid > 0 and r["bid"] is None:      # 0 = 数据源没有这个词的出价，不是「出价 0」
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


def extra_sources(requested: Sequence[str], primary_host: str = "") -> List[str]:
    """要用哪些附加来源：指定了就用指定的（只认真能取拓展词的），没指定就用全部配好的。
    primary_host：主数据源本身就是某个已接入的 MCP（如 Helium 10）时，它不再重复当附加来源。"""
    from urllib.parse import urlparse

    from app.core import hub_settings
    from app.services import custom_source_registry as reg
    avail: List[str] = []
    if str(hub_settings.get("sellersprite_key") or "").strip():
        avail.append("sellersprite")
    for item in reg.list_all(redact=True):
        host = (urlparse(str(item.get("url") or "")).hostname or "").lower()
        if primary_host and (host == primary_host or host.endswith("." + primary_host)):
            continue
        if item.get("enabled", True) and "home_keyword_extends" in (item.get("capabilities") or {}):
            avail.append(reg.full_id(str(item.get("id"))))
    if requested:
        return [s for s in requested if s in avail]
    return avail


def extra_source_options() -> List[Dict[str, Any]]:
    """页面上「补充词源」的选项：配好的能勾，没配好的照样列出来、写明缺什么（和 extra_sources 同一个口径）。"""
    from app.core import hub_settings
    from app.services import custom_source_registry as reg
    out = [{"id": "sellersprite", "label": "卖家精灵",
            "ready": bool(str(hub_settings.get("sellersprite_key") or "").strip()),
            "note": "" if str(hub_settings.get("sellersprite_key") or "").strip() else "到「系统配置 → 市场数据」填卖家精灵 Key"}]
    for item in reg.list_all(redact=True):
        caps = item.get("capabilities") or {}
        ok = item.get("enabled", True) and "home_keyword_extends" in caps
        out.append({"id": reg.full_id(str(item.get("id"))), "label": str(item.get("name") or item.get("id")), "ready": bool(ok),
                    "note": "" if ok else ("已停用" if not item.get("enabled", True) else "这个数据源没配「拓展词」能力")})
    return out


def _web_ordered_terms(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    """网页近 7 日含归因延迟，仅保护已成交词。只合并计数，不混算币种未确认的金额。"""
    terms: Dict[str, Dict[str, int]] = {}
    for row in rows:
        q = norm(row["word"])
        if row.get("sku_count") != 1 or not q or re.fullmatch(r"b0[a-z0-9]{8}", q) or row.get("ads_orders") is None:
            continue
        item = terms.setdefault(q, {"clicks": 0, "orders": 0})
        item["clicks"] += row.get("clicks") or 0
        item["orders"] += row["ads_orders"]
    return {q: counts for q, counts in terms.items() if counts["orders"] > 0}


async def search_terms(sid: int, days: int = SEARCH_TERM_DAYS, *, site: str = "") -> Dict[str, Any]:
    """按店铺、日期和分页核对 SP 搜索词。整段核对通过也不能证明具体商品归属。"""
    from app.services import lingxing_data as data
    from app.services import lingxing_service as gw
    from app.services.bi import ownership
    from app.services.report_currency import ad_fact, verify_ad_page

    if type(days) is not int or days < 1:
        raise ValueError("请核对搜索词报表天数")
    dataset = "sp_search_term_report"
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=d)).isoformat() for d in range(2, 2 + days)]
    window = f"{dates[-1]} 至 {dates[0]}（按 UTC 选取报表日期）"
    agg: Dict[str, Dict[str, Any]] = {}
    count, currency, day = 0, "", ""

    def unavailable(reason):
        error = window + (f" 中 {day} " if day else " ") + reason
        return {"terms": {}, "days": 0, "error": error, "scope": "store",
                "notice": f"领星 SP 搜索词未使用。{error}。请核对整个窗口后再评估。"}

    try:
        ownership.owner(sid, ownership.identities())
        scope = data._cache_scope(dataset)
        roster = data.latest_cached("sellers") or {}
        members = roster.get("rows") or []
        matches = [r for r in members if isinstance(r, dict) and str(r.get("sid")) == str(sid)]
        if (not scope or len(matches) != 1 or roster.get("total") not in (None, len(members))
                or (site and ownership.site(matches[0]) != site)):
            return unavailable("店铺或站点与授权清单无法核对")

        for day in dates:
            seen = set()
            anchor, expected = "", None
            for offset in range(0, 30000, 300):
                params = {"sid": sid, "report_date": day, "length": 300, "offset": offset}
                rep = await data.fetch_dataset(dataset, params, ttl=6 * 3600,
                                               caller="keyword_strategy", page_anchor=anchor)
                rows = verify_ad_page(rep, sid, offset, 300, day, expected)
                if (rep.get("metric_quality", "complete") != "complete" or rep.get("total") is None
                        or rep.get("params") != params or rep.get("count") != len(rows)):
                    return unavailable("报表分页、总行数或指标不完整")
                if data._cache_scope(dataset) != scope:
                    return unavailable("报表读取期间领星授权或店铺发生变化")
                expected = int(rep["total"])
                if expected > 30000:
                    return unavailable("单日报表超过核对上限")
                for r in rows:
                    q = norm(r["query"]) if isinstance(r.get("query"), str) else ""
                    # 同词允许来自不同投放对象。对象无法区分时不猜测是否为重复页。
                    key = (q, *(str(r.get(k, "")).strip() for k in (
                        "campaign_id", "ad_group_id", "keyword_id", "target_id", "target_text", "match_type")))
                    if not q or key in seen:
                        return unavailable("搜索词缺失或同一投放对象出现重复行")
                    seen.add(key)
                    fact = ad_fact(r)
                    if currency and currency != fact["currency"]:
                        return unavailable("报表跨页或跨日币种冲突")
                    currency = fact["currency"]
                    b = agg.setdefault(q, {"clicks": 0, "orders": 0, "cost": Decimal(0), "sales": Decimal(0)})
                    for field in ("clicks", "orders"):
                        b[field] += fact[field]
                    for field in ("cost", "sales"):
                        b[field] += Decimal(str(fact[field]))
                count += len(rows)
                if offset + len(rows) == expected:
                    break
                if not offset:
                    anchor = rep.get("synced_at")
                    if not anchor:
                        return unavailable("无法核对后续页的同步批次")
    except gw.LingXingError:
        return unavailable("读取失败，请检查领星连接及授权")
    except ValueError:
        return unavailable("店铺、日期、分页、币种或归因指标未通过核对")

    for b in agg.values():
        b["cost"], b["sales"] = float(b["cost"]), float(b["sales"])
    candidates = [{"query": q, **b} for q, b in agg.items()
                  if b["orders"] >= HARVEST_MIN_ORDERS or (b["orders"] == 0 and b["clicks"] >= NEG_MIN_CLICKS)]
    candidates.sort(key=lambda r: (-r["cost"], r["query"]))
    notice = (f"领星 SP 搜索词按店铺汇总，{window} 共 {days} 天、{count} 行。"
              f"有 {len(candidates)} 个待复核词（点击至少 {NEG_MIN_CLICKS} 次且零单，或至少 {HARVEST_MIN_ORDERS} 单），按花费最多展示 20 个。"
              "未核实本品归属，广告归因仍可能回补。店铺数据仅供复核，不用于本品成交认定或否词。")
    return {"terms": agg, "scope": "store", "days": days, "rows": count, "currency": currency,
            "review": candidates[:20], "error": "", "notice": notice}


# ── 跑 ──────────────────────────────────────────────────────────────────────

def _verified_web_queries(p):
    from app.services.data_gateway import ad_catalog

    choice = p["local_item"]
    linked = ad_catalog.profile(choice["revision"], choice["shop"], p["site"], p["query"], choice["msku"], 7)
    # 商品映射与词表任一存在金额缺项、统计口径或归因问题时，不将成交词用于投放策略。
    for tab in ("products", "queries"):
        if note := linked.get("ad_notes", {}).get(tab):
            raise ValueError(f"本机广告记录仅供复盘，无法生成搜索词投放策略。{note}")
    if not linked["queries"]:
        raise ValueError("没有匹配的搜索词，请核对近 7 天广告商品与搜索词明细，或取消店铺选择")
    return linked["queries"]


async def run(ctx: jobs.Ctx, p: Dict[str, Any]) -> Dict[str, Any]:
    """选了「全部已接的」时，交叉验证和主流程并行跑（各家各取各的）；主流程出错 / 被停止就把它一起收掉。"""
    from app.services import cross_source
    from app.services.insight import cross as X
    # 调词源前先核实，异步取数后用最新快照再次核实，防止期间换账号或报告。
    if p.get("local_item"):
        _verified_web_queries(p)
    task: Optional[asyncio.Task] = None
    if p.get("cross_all"):
        src = keyword_sources.get(p.get("source") or keyword_sources.DEFAULT)
        ctx.step("cross", "running")
        task = asyncio.create_task(X.run(ctx, p["mode"], p["query"], p["site"], cross_source.all_ids(p["mode"], first_label=src.label)))
    else:
        ctx.step("cross", "skipped", "只用一家数据源（数据源选「全部已接的」才做交叉验证）")
    try:
        return await _run(ctx, p, task)
    finally:
        if task and not task.done():
            task.cancel()


async def _run(ctx: jobs.Ctx, p: Dict[str, Any], cross_task: Optional[asyncio.Task]) -> Dict[str, Any]:
    from app.services.insight import cross as X
    from app.services.insight.keywords_report import render
    from app.services.insight.market import _insert_ai
    site = p["site"]
    cur = C.currency(site)
    agent = p.get("agent") or ""
    src = keyword_sources.get(p.get("source") or keyword_sources.DEFAULT)
    pool = Pool(src.label)
    L = lambda role: label(src.label, role)   # noqa: E731 — 「Helium 10 拓展词」
    bench: Optional[Dict[str, Any]] = None
    extras = [] if getattr(src, "explicit_only", False) else extra_sources(p.get("cross_sources") or [], getattr(src, "host", ""))
    extra_task = None
    profile_task: Optional[asyncio.Task] = None
    listing = PP.listing_text({}, {}, p.get("product_text") or "")
    themes: List[Dict[str, Any]] = []
    async with src.open(on_spent=ctx.spent) as s:
        # 0. 读懂产品（取 Listing 原文 + 买家评价；AI 画像和后面的取数并行跑）
        ctx.step("product", "running")
        kw = p["query"]
        category = ""
        if p["mode"] == "asin":
            prod = await s.product(p["query"], site)
            det = prod["detail"]
            if not det:
                e1 = prod["errors"]["detail"]
                raise RuntimeError(s.unreachable(e1) or f"{src.label} 查不到这个 ASIN（{(e1 or '未返回数据')[:160]}），确认 ASIN 和站点对得上")
            listing = PP.listing_text(det, prod["content"], p.get("product_text") or "")
            themes = PP.customer_themes(prod["customers_say"])
            category = prod.get("category") or ""
            own = await s.own_terms(p["query"], site)
            from app.services.insight.playbook import main_keyword
            terms = _dedupe(own["terms"])
            kw = main_keyword(terms)
            if not kw:
                raise RuntimeError("这个 ASIN 没有可用的流量词，没法定位主关键词；换成关键词模式，直接给一个种子词")
            bench = {"detail": det, "terms": terms, "content_ok": bool(prod["content"]),
                     "content_error": prod["errors"]["content"]}
            for r in terms:
                pool.add(r["keyword"], L("own"), volume=r["search_volume"], bid=r["bid"],
                         conversion=r["click_conversion"], kind=r["kind"])
            for r in own["core"]:
                pool.add(r["keyword"], L("core"), volume=r["search_volume"], kind=r["kind"])
        if listing["full"]:
            profile_task = asyncio.create_task(PP.build(listing, themes, kw, category, agent=agent))
        if extras:
            extra_task = asyncio.create_task(_extra_extends(extras, kw, site))

        # 1. 定位
        ctx.step("position", "running")
        kd = await s.keyword(kw, site)
        if kd["empty"]:
            e1, _e2, e3 = kd["errors"]
            raise RuntimeError(s.unreachable(*kd["errors"]) or f"{src.label} 没有「{kw}」的数据（{(e1 or e3 or '未返回数据')[:160]}），换一个更常见的说法试试")
        serp_rows = kd["serp"]
        m = kd["metrics"] or {}
        pool.add(kw, L("main"), volume=m.get("search_volume"), bid=m.get("bid"), conversion=m.get("click_conversion"))
        for r in kd["extends"]:
            pool.add(r["keyword"], L("extend"), volume=r["search_volume"], bid=r["bid"],
                     conversion=r["click_conversion"], kind=r["kind"])
        position = locate(p, kw, bench, serp_rows, cur)
        ctx.step("position", "ok", f"主词「{kw}」· {position['price_label']} · {STAGE_ZH[position['stage']]}")

        # 2. 多源取词：竞品流量词 + 再拓展几个种子
        ctx.step("collect", "running")
        own_asin = p["query"] if p["mode"] == "asin" else ""
        rivals = list(p["competitors"]) or _auto_rivals(serp_rows, own_asin)
        seeds = _next_seeds(pool, kw, EXTRA_SEEDS)
        rival_rows = await s.rival_terms(rivals, site)
        for asin_, rows in rival_rows.items():
            for r in _dedupe(rows):
                p1 = bool(r["organic"] and r["organic"]["page"] == 1)
                pool.add(r["keyword"], L("rival"), volume=r["search_volume"], bid=r["bid"],
                         conversion=r["click_conversion"], kind=r["kind"], organic_p1=p1, competitor=asin_)
        for r in await s.extends(seeds, site):
            pool.add(r["keyword"], L("extend"), volume=r["search_volume"], bid=r["bid"],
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
    if p.get("local_item"):
        st["days"] = 7
        st["terms"] = _web_ordered_terms(_verified_web_queries(p))
    if p.get("sid"):
        st = await search_terms(int(p["sid"]), site=site)
    if p.get("local_item"):
        for q, b in st["terms"].items():
            if b["orders"] >= HARVEST_MIN_ORDERS:
                pool.add(q, HARVEST, orders=b["orders"])
    n_src = 1 + len([r for r in extra_results if r["rows"]]) + (1 if p.get("local_item") and st["terms"] else 0)
    ctx.step("collect", "partial" if st.get("error") else "ok",
             f"{len(pool.rows)} 个候选词，来自 {n_src} 个数据源；竞品 {len(rivals)} 个"
             + (f"。{st['notice']}" if st.get("notice") else ""))

    # 0 收尾：等画像
    prof: Dict[str, Any] = {"profile": None, "problems": [], "provider": None, "error": None, "ai": False}
    if profile_task is not None:
        prof = await profile_task
    profile = prof["profile"]
    if profile is None:
        ctx.step("product", "skipped", "没有产品信息（种子词模式没填产品规格）：没法按产品属性筛词")
    elif prof["ai"]:
        lacks = "、".join(x["feature"] for x in profile["lacks"][:4])
        ctx.step("product", "ok", f"{len(profile['specs'])} 项规格 · 没有：{lacks or '无'}"
                 + (f" · 丢掉 {len(prof['problems'])} 条出处不实的说法" if prof["problems"] else ""))
    else:
        ctx.step("product", "error", f"AI 没读成产品（{(prof['error'] or '')[:120]}），只按原文里明说没有的功能筛词")

    # 2.5 逐词核对产品
    fit: Dict[str, Dict[str, Any]] = {}
    fit_info: Dict[str, Any] = {"reviewed": 0, "total": 0, "errors": [], "provider": "", "ai": False}
    if profile is not None:
        ctx.step("fit", "running")
        cands = [r for r in pool.rows.values() if not is_junk(r["keyword"])]
        rules = {r["keyword"]: KF.rule_check(r["keyword"], profile) for r in cands}
        ai_verdicts: Dict[str, Dict[str, Any]] = {}
        if prof["ai"]:
            rv = await KF.review(cands, profile, agent=agent, brand=position.get("brand") or "")
            ai_verdicts = rv["verdicts"]
            fit_info = {**rv, "ai": True}
        fit = {k: KF.merge(rules.get(k) or {}, ai_verdicts.get(k)) for k in rules}
        n_bad = sum(1 for v in fit.values() if v["verdict"] in KF.NEGATIVE_VERDICTS)
        ctx.step("fit", "error" if fit_info["errors"] else "ok",
                 f"AI 复核 {fit_info['reviewed']}/{len(cands)} 个词 · 判不该投 {n_bad} 个"
                 + (f" · {len(fit_info['errors'])} 批没回：{fit_info['errors'][0][:80]}" if fit_info["errors"] else ""))
    else:
        ctx.step("fit", "skipped", "没有产品画像")

    # 3. 打分分组
    ctx.step("compute", "running")
    plan = build_plan(pool, kw, position, bench, serp_rows, rivals, own_asin, st, p, fit=fit, profile=profile)
    ctx.step("compute", "ok", f"{plan['total']} 个关键词 · {len(plan['negatives'])} 个否定词 · {len(plan['asin_targets'])} 个 ASIN 定投")

    facts, doc = render(p, kw, site, cur, position, plan, extra_results, st, rivals, prof=prof, fit_info=fit_info,
                        themes=themes, listing=listing, bench=bench)
    cross = await cross_task if cross_task else None
    if cross_task:
        ok = cross["ok_sources"] if cross else 0
        ctx.step("cross", "ok" if ok >= 2 else ("partial" if cross else "error"),
                 f"{ok}/{len(cross['sources'])} 家取到数据" if cross else "没做成（原因见提醒）")
    if cross:
        facts["交叉验证"] = X.facts(cross)
    ctx.step("ai", "running")
    res = await ai.interpret(
        "你是亚马逊广告负责人，给执行同事讲这份关键词策略怎么上线。产品画像、分组、出价、否定词都是程序定好、核实过的，"
        "你只解释为什么这么分、先开哪几组、怎么调。要结合产品画像说：哪些卖点 / 场景的词值得重点投，没有的功能为什么必须否掉。",
        "## 一句话策略\n（结合产品画像、阶段、价格段）\n## 上线顺序\n（编号列表：先开哪几个活动、日预算怎么分配）\n"
        "## 否定词怎么用\n（属性冲突的词为什么第一天就要加上）\n## 两周后怎么调\n（哪些指标到了就把广泛组跑出单的词收进精准、哪些词降价或暂停）",
        facts, limit=1200, agent=agent)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    _insert_ai(doc, res)
    if cross:
        doc["sections"].append(X.section(cross))
    extra_lines = [f"附加数据源「{r['label']}」：" + (f"取到 {len(r['rows'])} 个拓展词" if r["rows"] else f"没取到（{r['error'] or '空'}）")
                   for r in extra_results]
    if p.get("sid"):
        extra_lines.append(st["notice"])
    if p.get("local_item"):
        extra_lines.append("领星网页近 7 天搜索词仅纳入可唯一归属本 MSKU 的成交词。为避免归因延迟，本次未将近期零单作为否定依据。")
    providers = sorted({x for x in (prof.get("provider"), fit_info.get("provider"), res.get("provider")) if x})
    doc["sections"].append(C.declaration(src.label, spent, calls, unit=src.unit, extra=extra_lines + [
        "产品画像：AI 从 Listing 原文和买家评价里抽取；规格、功能、明说没有的功能都要能在原文里找到出处，找不到的丢掉；"
        "「同类常见、Listing 没提」的功能要求 Listing 里一个字都没正面提到，提到了就判 AI 错、丢掉。",
        "逐词核对：词里有核实过「没有」的功能 → 属性冲突（程序判，AI 说能投也不算）；词本身就说「没有」（non cellular）→ 匹配；"
        "其余由 AI 按画像判。属性冲突的说法没出现在任何要投的词里才否定词组，否则逐个否定精准。",
        "相关度 = 0.7 × 主词成分覆盖 + 0.3 × 其余成分在产品语境（标题和竞品流量词高频成分）里的比例；连写和一字之差算含主词；别的文字（美国站的中文词）不投也不否。",
        "否定词依据包括属性冲突、别的产品、人群不符，以及免费、二手、DIY、教程等不符意图。",
        "建议出价使用站点币种 " + cur + "。搜索词报表金额按报表声明的币种展示。"]))
    doc["meta"] = f"数据源 {src.label}" + "".join(f" + {r['label']}" for r in extra_results if r["rows"]) + \
                  (" + 领星" if st["days"] else "") + (f" · 交叉验证 {len(cross['sources'])} 家" if cross else "") + f" · 站点 {site} · {'' if getattr(src, 'explicit_only', False) else '约扣 '}{spent} {src.unit}" + \
                  (f" · AI {' / '.join(providers)}" if providers else "")
    return {"doc": doc, "facts": facts, "ai": res, "cross": cross, "calls": calls, "spent": spent}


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


def _protected(k: str, kw: str, profile: Optional[Dict[str, Any]], orders: float) -> str:
    """不许因为「逐词核对」被否掉的词：主词本身、产品的几种叫法、店里出过 ≥3 单的。返回原因（空 = 不保护）。"""
    if norm(k) == norm(kw):
        return "主词本身"
    if profile and PP.canon(k) in set(profile.get("core_terms") or []):
        return "产品的叫法"
    if orders >= HARVEST_MIN_ORDERS:
        return f"店里出过 {int(orders)} 单"
    return ""


def build_plan(pool: Pool, kw: str, position: Dict[str, Any], bench: Optional[Dict[str, Any]],
               serp_rows: Sequence[Dict[str, Any]], rivals: Sequence[str], own_asin: str,
               st: Dict[str, Any], p: Dict[str, Any], *, fit: Optional[Dict[str, Dict[str, Any]]] = None,
               profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """fit = 逐词核对的结论（keyword_fit.merge 的输出），profile = 核实过的产品画像；都没有就按老规则（只看字面）。"""
    fit = fit or {}
    rejected: Dict[str, Dict[str, Any]] = {}      # 判不该投、进否定的词
    disputed: List[Dict[str, Any]] = []           # 判不该投、但受保护没否的词（报告里照实写出来）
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

    # 店铺跨活动汇总不能作为本品的否定依据。
    product_terms = {} if st.get("scope") == "store" else st.get("terms", {})
    for q, b in sorted(product_terms.items(), key=lambda x: -x[1]["clicks"]):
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
        if is_junk(k):
            continue
        v = fit.get(k) or {}
        verdict = v.get("verdict")
        if verdict in KF.NEGATIVE_VERDICTS:
            why_keep = _protected(k, kw, profile, r.get("orders") or 0)
            if not why_keep:
                rejected[k] = v
                continue
            disputed.append({"keyword": k, "volume": r["volume"], "verdict": verdict, "reason": v.get("reason") or "",
                             "keep": why_keep})
        if verdict == "accessory":
            adjacent.append({"keyword": k, "volume": r["volume"], "why": f"找配件：{v.get('reason') or ''}；没投也没否"})
            continue
        rel, cov = relevance(k, core, context)
        intent = next((w for w in sorted(INTENT_NEGATIVE, key=len, reverse=True) if has_phrase(k, w)), "")
        if intent:
            add_neg(intent, "否定词组", "意图不符", f"例：{k}")
            continue
        last = (k.split() or [""])[-1]
        own_traffic = bool(r["roles"] & OWN_ROLES)
        sold = bool(r.get("orders") or 0)
        toks_k = set(tokens(k))
        has_head = not head or any(near(t, head) for t in toks_k) or any(j in t for t in toks_k for j in joined_forms(core))
        if cov > 0 and not has_head and not sold and not own_traffic:
            # 有主词的修饰成分、却没有中心词：yoga mat 的 yoga blocks / yoga towel —— 多半是别的产品
            adjacent.append({"keyword": k, "volume": r["volume"],
                             "why": f"没有中心词「{head}」，多半是别的产品；没投也没否，自动广告跑出单再收"})
            continue
        if (cov > 0 and last in ACCESSORY_HEADS and last not in kw_words and stem(last) not in core and not sold):
            if not own_traffic:
                adjacent.append({"keyword": k, "volume": r["volume"],
                                 "why": f"中心词是「{last}」，多半在找配件；没投也没否，自动广告跑出单再收"})
                continue
            accessory = True     # 本品确实从它拿到流量：可以投，但只进词组、不进精准
        else:
            accessory = not has_head   # 本品有流量 / 出过单但缺中心词：同样只进词组
        if own_brand_n and has_phrase(k, own_brand_n):
            group = "brand"
        elif any(has_phrase(k, b) for b in rival_brands) or verdict == "rival_brand":
            group = "rival_brand"
        elif alien_script(k, core):
            skipped["alien"] += 1
            continue
        elif cov == 0:
            # 不含主词成分。本品 / 竞品首页确实从它拿到流量、或店里出过单的，是相邻类目词，不能否；
            # 只有和主词、产品语境（标题 + 高频成分）一个成分都不沾的，才判无关
            evidence = (r["orders"] or 0) > 0 or r["rivals"] or bool(r["roles"] & OWN_ROLES)
            if evidence or rel > 0:
                adjacent.append({"keyword": k, "volume": r["volume"], "why": (
                    "本品流量词" if r["roles"] & {"own", "core"}
                    else f"{len(r['rivals_p1'])} 个竞品自然位在首页" if r["rivals_p1"]
                    else f"{len(r['rivals'])} 个竞品的流量词" if r["rivals"]
                    else "店里出过单" if (r["orders"] or 0) > 0 else "成分在产品语境里")})
            elif r["volume"] and "main" not in r["roles"]:
                add_neg(k, "否定精准", "和产品无关", f"不含主词「{kw}」的成分，也不沾标题和竞品流量词的高频成分")
            continue
        else:
            group = ""
        verified = (r.get("orders") or 0) >= HARVEST_MIN_ORDERS
        vol = r["volume"] or 0
        cover = len(r["rivals_p1"])
        # 排序分：搜索量 × 相关度 ×（1 + 0.3 × 竞品首页覆盖数）；已在店里出过单的直接置顶；
        # 词本身说「没有」本品没有的功能（non cellular）= 精准对上本品，再 × 2；AI 拿不准的 × 0.5
        boost = 2.0 if v.get("negated") else (0.5 if verdict == "unclear" and v.get("by") else 1.0)
        score = (vol or 1) * max(rel, 0.05) * (1 + 0.3 * cover) * (100 if verified else 1) * boost
        scored.append({**r, "rel": rel, "cov": cov, "group": group, "verified": verified, "score": score,
                       "accessory": accessory, "theme": v.get("theme") or "", "fit": verdict or "",
                       "fit_reason": v.get("reason") or "",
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

    # 逐词核对判掉的词 → 否定词（放最前：属性冲突是最确定的浪费）
    placed = [r["keyword"] for rows in groups.values() for r in rows]
    volumes = {k: (pool.rows.get(k) or {}).get("volume") for k in list(rejected) + placed}
    fit_negs = KF.negatives(rejected, placed, volumes, limit=MAX_NEGATIVES)
    merged: List[Dict[str, Any]] = []
    seen_neg: Set[Tuple[str, str]] = set()
    for n in fit_negs + negatives:
        key = (n["keyword"], n["match"])
        if key not in seen_neg:
            seen_neg.add(key)
            merged.append(n)
    negatives[:] = merged[:MAX_NEGATIVES]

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
            "adjacent": sorted(adjacent, key=lambda x: -(x["volume"] or 0))[:20], "skipped_alien": skipped["alien"],
            "rejected": sorted([{"keyword": k, "volume": (pool.rows.get(k) or {}).get("volume"), **v} for k, v in rejected.items()],
                               key=lambda x: -(x["volume"] or 0)),
            "disputed": disputed}


jobs.register(jobs.Kind(
    key="keyword_strategy", label="关键词策略", group="keywords",
    steps=[("product", "读懂产品"), ("position", "市场定位"), ("collect", "多源取词"), ("cross", "交叉验证"),
           ("fit", "逐词核对产品"), ("compute", "打分分组"), ("ai", "AI 写上线说明")],
    run=run, estimate=_estimate, validate=_validate,
    title=lambda p: f"{p['query']} · {p['site']}" + (f" · 竞品 {len(p['competitors'])}" if p.get("competitors") else ""),
    ready=lambda p: keyword_sources.get(p.get("source") or keyword_sources.DEFAULT).ready(),
))
