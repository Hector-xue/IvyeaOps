"""选品数据源：西柚（市场洞察类目搜索 + 商品库 + 关键词周趋势）。

默认只用**不用先生成类目洞察资源**的接口（生成一次 500 积分）：
- 找细分市场 / ASIN 反查类目：``search_market_insight_categories`` —— 按品类词或 ASIN 找类目，
  每行带整个类目的月销量、销售额、商品数和近三年的按月销量走势（2026-12-10 实调：
  一个品类词对上它的细分类目，带 35 个月）；
- Top100 竞品：``search_products`` 按类目过滤，默认按销量从高到低（实调核对过顺序），每 5 条 5 积分；
- 关键词：``get_keyword_info`` + ``get_keyword_aba_trends``（一次最多 52 周，两年分两段取）。

附加项「类目洞察」（勾上才花，``sources.REGISTRY`` 里登记）：每个类目先 ``generate_category_insight_resource``
（500 积分，服务端最长等 5 分钟，同一会话同一类目只生成一次），再拿资源 ID 查五项 —— 商品竞争（CR10 / K80）、
品牌竞争（CR5 / K80）、新品机会、评价分析（评分数 / 星级分布）、季节性；类目关键词也换成按类目相关度的那份
（``get_category_keywords``，每 20 个词 1 积分，和原来拓词差不多）。2026-12-10 实调：生成 500、竞争各 5、
评价 5、季节 5、新品按历史月数每 6 个月 5（三年约 30）。价格带也是按月数收（约 30），Top100 已经能算，不取。

做不到的如实说：买家声音（**西柚没有评论内容**：评价分析只有星级 / 评分数分布，对方指南原话
「分布数据不能说明具体差评原因」）、1688 货源、专利。
商品行是**父体**（primaryAsin，销量已含全部变体），直接加不会重复计。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.services.insight import keyword_source_mcp as km
from app.services.insight import keyword_source_xiyou as kx
from app.services.selection import parse, topn

LABEL = "西柚"
HOST = "mcp.xydc.com"
TOP_N = 100
DISCOVER_PAGE = 20
WEEK_TO_MONTH = 52 / 12
_AUDIT = {"intent_summary": "IvyeaOps 选品评估取数", "user_task": "评估亚马逊细分类目能不能做"}

#: 补 FBA 费的竞品数（商品库不带 FBA 费，商品信息里有，每个 ASIN 2 积分；取销量最高的这几个够算中位数）
FBA_TOP = 20
#: 每次评估大约扣多少积分（2026-12-10 实调：类目 1 行 1、Top100 100、FBA 费 20×2、关键词指标 1、周趋势 3×2、拓词约 5）
COST = {"category_row": 1, "top100": 100, "fba": FBA_TOP * 2, "keyword": 1 + 3 * 2, "category_keywords": 5,
        "discover_page": 20}

#: 生成类目洞察资源时单独放宽的超时（对方说内部最长等 5 分钟）
INSIGHT_TIMEOUT_S = 330.0
#: 附加项的 key（与 sources.REGISTRY 里登记的一致）
OPT_INSIGHT = "category_insight"

#: 中立筛选项 → 类目搜索的区间筛选（只有销量能直接交给对方）
_RANGE_FILTERS = {"units_min": ("sales", "min"), "units_max": ("sales", "max")}
#: 对方没有、但拿到的行里算得出来的：取回来再过滤
_POST_FILTERS = {"price_min": ("avg_price", "min"), "price_max": ("avg_price", "max")}


def configured() -> bool:
    return km.find_config(HOST) is not None


def cost_rules() -> Dict[str, int]:
    return {"base": COST["category_row"] + COST["top100"] + COST["fba"] + COST["keyword"] + COST["category_keywords"],
            "voc_each": 0, "patents": 0, "discover_page": COST["discover_page"]}


def _month_first() -> str:
    first = date.today().replace(day=1)
    return (first - timedelta(days=1)).replace(day=1).isoformat()   # 最近一个完结月的 1 号


def _name(row: Dict[str, Any]) -> str:
    n = row.get("categoryName") or {}
    en, zh = parse.text(n.get("original")), parse.text(n.get("translated"))
    return f"{en}（{zh}）" if en and zh and zh != en else (en or zh)


def _prev_month_first(first: str) -> str:
    d = date.fromisoformat(first)
    return (d - timedelta(days=1)).replace(day=1).isoformat()


def _month_last(first: str) -> str:
    d = date.fromisoformat(first)
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (nxt - timedelta(days=1)).isoformat()


def _pct(v: Any) -> Optional[float]:
    x = parse.num(v)
    return round(x * 100, 1) if x is not None else None


def competition_part(data: Any, count_key: str, share_key: str, share_name: str) -> Dict[str, Any]:
    """商品 / 品牌竞争分析的 summary（实调：每项 {value, mom{amount,rate}, yoy{amount,rate}}，份额是 0~1 小数）。"""
    s = (data or {}).get("summary") or {}
    if not s:
        return {}
    cnt, sh, k, ks = (s.get(x) or {} for x in (count_key, share_key, "k80", "k80Share"))
    return {"count": parse.num(cnt.get("value")), "count_yoy": _pct((cnt.get("yoy") or {}).get("rate")),
            share_name: _pct(sh.get("value")), f"{share_name}_yoy_pp": _pct((sh.get("yoy") or {}).get("amount")),
            "k80": parse.num(k.get("value")), "k80_share": _pct(ks.get("value")), "month": parse.text(s.get("month"))}


def _age_months(street: str, today: date) -> Optional[int]:
    try:
        d = date.fromisoformat(street[:10])
    except ValueError:
        return None
    return (today.year - d.year) * 12 + today.month - d.month - (1 if today.day < d.day else 0)


def new_release_part(data: Any, today: date) -> Dict[str, Any]:
    """新品机会（实调：summary.salesRatio / asinCountRatio 是字符串小数，list[] 带每个新品的 streetDate）。
    对方没写「新品」怎么定义，就照这批新品的上架时长写口径。"""
    s = (data or {}).get("summary") or {}
    if not s:
        return {}
    sr, cr, cnt = (s.get(x) or {} for x in ("salesRatio", "asinCountRatio", "asinCount"))
    ages = [a for a in (_age_months(parse.text(r.get("streetDate")), today)
                        for r in (data or {}).get("list") or [] if isinstance(r, dict)) if a is not None]
    basis = f"按西柚的新品口径（这批新品上架 {min(ages)}~{max(ages)} 个月）" if ages else "按西柚的新品口径"
    return {"count": parse.num(cnt.get("value")), "count_share": _pct(cr.get("value")),
            "sales_share": _pct(sr.get("value")), "sales_share_mom_pp": _pct((sr.get("mom") or {}).get("amount")),
            "basis": basis}


def ratings_part(data: Any) -> List[Dict[str, Any]]:
    """评价分析的 ratingsTrends（实调：评分数分档 {ratings{min,max}, primaryAsinCount{ratio}, sales{ratio}}，max=None 表示以上）。"""
    out = []
    for r in (data or {}).get("ratingsTrends") or []:
        if not isinstance(r, dict):
            continue
        band = r.get("ratings") or {}
        out.append({"lo": parse.num(band.get("min")), "hi": parse.num(band.get("max")),
                    "count_share": _pct((r.get("primaryAsinCount") or {}).get("ratio")),
                    "sales_share": _pct((r.get("sales") or {}).get("ratio"))})
    return out


def stars_part(data: Any) -> Dict[str, Any]:
    """星级分布（starsTrends：1.0~5.0 每 0.1 一档，sales.ratio）→ 高分 / 低分商品拿走的销量。"""
    ge45 = lt40 = 0.0
    seen = False
    for r in (data or {}).get("starsTrends") or []:
        if not isinstance(r, dict):
            continue
        star, share = parse.num(r.get("stars")), parse.num((r.get("sales") or {}).get("ratio"))
        if star is None or share is None:
            continue
        seen = True
        ge45 += share if star >= 4.5 else 0
        lt40 += share if star < 4.0 else 0
    return {"ge45_sales_share": round(ge45 * 100, 1), "lt40_sales_share": round(lt40 * 100, 1)} if seen else {}


def season_part(data: Any) -> Dict[str, Any]:
    """季节性（实调：isSeasonal、monthInfos[{month, seasonType: peak/shoulder/off}]、avgMonthlySales.peakToOffRatio）。"""
    if not isinstance(data, dict) or "isSeasonal" not in data:
        return {}
    months = [m for m in data.get("monthInfos") or [] if isinstance(m, dict)]
    pick = lambda kind: [int(m["month"]) for m in months if m.get("seasonType") == kind and parse.num(m.get("month"))]  # noqa: E731
    return {"seasonal": bool(data.get("isSeasonal")), "peak_months": pick("peak"), "off_months": pick("off"),
            "peak_off_ratio": parse.num((data.get("avgMonthlySales") or {}).get("peakToOffRatio"))}


def insight_from(asin: Any, brand: Any, newrel: Any, review: Any, season: Any, today: date) -> Dict[str, Any]:
    """五个返回 → ``category_insight`` 的中立形状。"""
    product = competition_part(asin, "activePrimaryAsinCount", "cr10", "cr10")
    br = competition_part(brand, "activeBrandCount", "cr5", "cr5")
    month = product.pop("month", "") or br.pop("month", "")
    br.pop("month", None)
    br.pop("k80_share", None)
    return {"month": month, "product": product, "brand": br, "new_release": new_release_part(newrel, today),
            "ratings": ratings_part(review), "stars": stars_part(review), "season": season_part(season)}


def category_keyword_rows(data: Any) -> List[Dict[str, Any]]:
    """类目关键词列表（实调：searchTerm{original,translated}、searchVolume 月搜索量、cpc.value、
    adjustedClickConversionRate 小数、categoryRelevance）→ ``category_keywords`` 的行。"""
    out = []
    for r in (data or {}).get("list") or []:
        if not isinstance(r, dict):
            continue
        term = r.get("searchTerm") or {}
        kw = parse.text(term.get("original") if isinstance(term, dict) else term)
        if not kw:
            continue
        cv = parse.num(r.get("adjustedClickConversionRate"))
        out.append({"keyword": kw, "keyword_cn": parse.text(term.get("translated")) if isinstance(term, dict) else "",
                    "kind": "", "search_volume": parse.num(r.get("searchVolume")),
                    "cpc": parse.num((r.get("cpc") or {}).get("value")),
                    "click_conversion": round(cv * 100, 2) if cv is not None else None, "acos": None,
                    "words": float(len(kw.split())), "product_count": None, "peak_season": ""})
    return out


def candidate_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """类目搜索的一行 → 机会池候选。月销量是**整个类目**的（不只 Top100），界面上照实标。"""
    node = parse.text(row.get("categoryId"))
    if not node:
        return None
    units = parse.num((row.get("sales") or {}).get("value"))
    revenue = parse.num((row.get("salesRevenue") or {}).get("value"))
    return {
        "node_id": node, "name": _name(row) or node,
        "top100_units": units, "top100_revenue": revenue,
        "avg_price": round(revenue / units, 2) if revenue and units else None,
        "avg_rating": None, "avg_reviews": None, "peak_season": "",
        "top3_product_share": None, "top3_brand_share": None, "top3_seller_share": None,
        "new3m_share": None, "china_share": None, "amazon_share": None,
        "product_total": parse.num(row.get("primaryAsinCount")),
        "units_yoy": _rate((row.get("sales") or {}).get("yoy")),
    }


def _rate(node: Any) -> Optional[float]:
    v = parse.num((node or {}).get("rate")) if isinstance(node, dict) else None
    return round(v * 100, 1) if v is not None else None


def trend_of(row: Dict[str, Any]) -> List[Tuple[str, float]]:
    out = []
    for p in ((row.get("salesTrend") or {}).get("trends") or []):
        if not isinstance(p, dict):
            continue
        v = parse.num((p.get("sales") or {}).get("value"))
        day = parse.text(p.get("localDate"))
        if v is not None and len(day) >= 7:
            out.append((day[:7], v))
    return sorted(out)


def product_rows(data: Any) -> List[Dict[str, Any]]:
    """商品库的行 → ``parse.products`` 的形状。"""
    out = []
    for r in (data or {}).get("list") or []:
        if not isinstance(r, dict):
            continue
        asin = parse.text(r.get("primaryAsin")).upper()
        if not asin:
            continue
        out.append({
            "rank": len(out) + 1, "asin": asin, "title": parse.text(r.get("title")), "brand": parse.text(r.get("brand")),
            "image": parse.text(r.get("imageUrl")),
            "price": parse.num((r.get("priceDistribution") or {}).get("value")),
            "units": parse.num((r.get("sales") or {}).get("value")),
            "revenue": parse.num((r.get("salesRevenue") or {}).get("value")),
            "rating": parse.num(r.get("stars")), "reviews": parse.num(r.get("ratings")),
            "online_date": parse.text(r.get("streetDate")), "fba_fee": None,
            "delivery": parse.text(r.get("fulfillmentType")), "variations": None, "sellers": None,
            "a_plus": False, "video": False, "badges": [],
        })
    return out


def fba_fees(data: Any) -> Dict[str, float]:
    """商品信息（data.entities[]，实调）→ {ASIN: FBA 配送费}。0 / 空 = 不走 FBA 或没算出来，不收。"""
    out: Dict[str, float] = {}
    for r in (data or {}).get("entities") or []:
        if isinstance(r, dict):
            fee = parse.num(r.get("fbaFee"))
            if fee:
                out[parse.text(r.get("asin")).upper()] = fee
    return out


class XiyouSelection:
    """一次会话共用一个 MCP 连接。方法签名、返回形状与 ``source_sorftime.SorftimeSelection`` 一致。"""

    source = "xiyou"

    def __init__(self, s: km.McpSession, options: Tuple[str, ...] = ()) -> None:
        self._s = s
        self._options = set(options)
        self._res: Dict[Tuple[str, str], Tuple[str, Optional[str]]] = {}
        self._rows: Dict[Tuple[str, str], Tuple[Dict[str, Any], Optional[str]]] = {}
        self._top: Dict[Tuple[str, str], Tuple[List[Dict[str, Any]], Optional[str]]] = {}
        self._names: Dict[str, str] = {}

    @classmethod
    @asynccontextmanager
    async def session(cls, options: Tuple[str, ...] = ()) -> AsyncIterator["XiyouSelection"]:
        async with km.open_session(HOST, LABEL, kx.cost, kx.unwrap) as s:
            yield cls(s, options)

    @property
    def calls(self) -> List[Dict[str, Any]]:
        return self._s.calls

    def spent(self) -> int:
        return self._s.spent()

    async def credit_left(self) -> Optional[int]:
        data, err = await self._s.call("get_account_credit_quota", {})
        v = parse.num((data or {}).get("totalAvailable")) if not err else None
        return int(v) if v is not None else None

    async def _categories(self, query: str, site: str, page: int = 1, size: int = DISCOVER_PAGE,
                          node: str = "", ranges: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        args: Dict[str, Any] = {"country": site, "query": query, "page": page, "pageSize": size,
                                "cycleFilter": {"cycle": "monthly", "startDate": _month_first()}, **_AUDIT}
        if node:
            args["filters"] = {"categoryIds": [node]}
        if ranges:
            args["rangeFilters"] = ranges
        data, err = await self._s.call("search_market_insight_categories", args)
        rows = [r for r in (data or {}).get("list") or [] if isinstance(r, dict)]
        for r in rows:
            if r.get("categoryId"):
                self._names[str(r["categoryId"])] = parse.text((r.get("categoryName") or {}).get("original"))
        return rows, err

    async def _row(self, node: str, site: str) -> Tuple[Dict[str, Any], Optional[str]]:
        key = (node, site)
        if key not in self._rows:
            rows, err = await self._categories("", site, size=1, node=node)
            row = next((r for r in rows if str(r.get("categoryId")) == node), {})
            self._rows[key] = (row, err or (None if row else "西柚的类目搜索里没有这个类目"))
        return self._rows[key]

    async def _top100(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        key = (node, site)
        if key not in self._top:
            data, err = await self._s.call("search_products", {
                "country": site, "filters": {"categoryIds": [node]}, "page": 1, "pageSize": TOP_N, **_AUDIT})
            rows = product_rows(data) if data else []
            await self._fill_fba(rows, site)
            self._top[key] = (rows, err)
        return self._top[key]

    async def _fill_fba(self, rows: List[Dict[str, Any]], site: str) -> None:
        """商品库不带 FBA 费：给销量最高的 FBA_TOP 个补上（利润测算取中位数，没有它就缺一行成本）。补不上不报错。"""
        top = [r["asin"] for r in sorted(rows, key=lambda r: r.get("units") or 0, reverse=True)[:FBA_TOP]]
        if not top:
            return
        data, _err = await self._s.call("get_asin_info", {"asins": top, "country": site, **_AUDIT})
        fees = fba_fees(data)
        for r in rows:
            if fees.get(r["asin"]):
                r["fba_fee"] = fees[r["asin"]]

    # ── 机会池 ──
    async def discover(self, mode: str, query: str, site: str, filters: Dict[str, float],
                       pages: int = 1) -> Tuple[List[Dict[str, Any]], List[str]]:
        ranges: Dict[str, List[Dict[str, Any]]] = {}
        for key, value in filters.items():
            if key in _RANGE_FILTERS:
                field, side = _RANGE_FILTERS[key]
                bound = ranges.setdefault(field, [{}])[0]
                bound[side] = int(value)
        out: List[Dict[str, Any]] = []
        errors: List[str] = []
        for page in range(1, max(1, min(pages, 5)) + 1):
            rows, err = await self._categories(query if mode in ("name", "top") else "", site, page, ranges=ranges)
            if err:
                errors.append(err)
                break
            out.extend(c for c in (candidate_row(r) for r in rows) if c)
            if len(rows) < DISCOVER_PAGE:
                break
        kept = []
        for c in out:
            ok = True
            for key, value in filters.items():
                rule = _POST_FILTERS.get(key)
                if rule and (c.get(rule[0]) is None or (c[rule[0]] < value if rule[1] == "min" else c[rule[0]] > value)):
                    ok = False
            if ok:
                kept.append(c)
        unused = [k for k in filters if k not in _RANGE_FILTERS and k not in _POST_FILTERS]
        if unused:
            errors.append("西柚的类目搜索没有 Top3 集中度 / 亚马逊自营 / 新品占比 / 评论数这几项，这些条件没用上；"
                          "深度评估会从 Top100 竞品里算出来")
        return kept, errors

    async def top_node_id(self, query: str, site: str) -> Tuple[str, Optional[str]]:
        return query.strip(), None             # 类目搜索直接认大类名

    async def resolve_asin(self, asin: str, site: str) -> Tuple[str, str, Optional[str]]:
        rows, err = await self._categories(asin, site, size=1)     # 类目搜索的 query 也认单个 ASIN
        if err:
            return "", "", err
        if not rows or not rows[0].get("categoryId"):
            return "", "", "西柚没认出这个 ASIN 属于哪个类目"
        self._rows[(str(rows[0]["categoryId"]), site)] = (rows[0], None)
        return str(rows[0]["categoryId"]), _name(rows[0]), None

    async def candidate_for(self, node: str, name: str, site: str) -> Optional[Dict[str, Any]]:
        row, err = await self._row(node, site)
        return candidate_row(row) if row and not err else None

    # ── 深度评估 ──
    async def market(self, node: str, site: str) -> Tuple[Dict[str, Any], List[str]]:
        (row, e1), (top, e2) = await self._row(node, site), await self._top100(node, site)
        rep = topn.report(top, parse.num(row.get("primaryAsinCount")) if row else None)
        return {"report": rep, "trend": trend_of(row) if row else [], "extended": topn.tiers(top)}, \
            [e for e in (e1, e2) if e]

    async def competitors(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        return await self._top100(node, site)

    # ── 类目洞察（附加项，勾上才走）──
    async def _resource(self, node: str, site: str) -> Tuple[str, Optional[str]]:
        """生成（并在本会话里复用）类目洞察资源。每次成功生成都扣 500，所以同一类目只生成一次。"""
        key = (node, site)
        if key not in self._res:
            data, err = await self._s.call("generate_category_insight_resource",
                                           {"country": site, "categoryId": node, **_AUDIT}, timeout=INSIGHT_TIMEOUT_S)
            rid = parse.text((data or {}).get("resourceId"))
            status = parse.text((data or {}).get("status"))
            if not err and (not rid or status not in ("", "success")):
                err = "西柚没生成出类目洞察资源：" + (parse.text((data or {}).get("errorMessage")) or status or "没返回资源 ID")
            self._res[key] = ("" if err else rid, err)
        return self._res[key]

    async def _monthly(self, tool: str, base: Dict[str, Any], with_end: bool) -> Tuple[Any, Optional[str]]:
        """按最近一个完结月查；月初那个月对方可能还没出数，报错就退一个月再试一次。"""
        first = _month_first()
        data, err = None, None
        for month in (first, _prev_month_first(first)):
            cyc = {"cycle": "monthly", "startDate": month, **({"endDate": _month_last(month)} if with_end else {})}
            data, err = await self._s.call(tool, {**base, "cycleFilter": cyc})
            if not err:
                break
        return data, err

    async def category_insight(self, node: str, site: str) -> Tuple[Dict[str, Any], List[str]]:
        if OPT_INSIGHT not in self._options:
            return {}, ["没勾选「类目洞察」"]
        rid, err = await self._resource(node, site)
        if err:
            return {}, [err]
        base = {"country": site, "categoryId": node, "resourceId": rid, **_AUDIT}
        (asin, e1), (brand, e2), (season, e3) = await self._s.many([
            ("get_category_asin_competition", base), ("get_category_brand_competition", base),
            ("get_category_seasonality", base)])
        newrel, e4 = await self._monthly("get_category_new_release_opportunity_trends", base, with_end=False)
        review, e5 = await self._monthly("get_category_review_analysis", base, with_end=True)
        data = insight_from(asin, brand, newrel, review, season, date.today())
        return data, [e for e in (e1, e2, e3, e4, e5) if e]

    async def category_keywords(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        if OPT_INSIGHT in self._options:
            # 勾了类目洞察：用按类目相关度的类目关键词（高 + 中相关），比拿类目名去拓词准；失败退回拓词
            rid, err = await self._resource(node, site)
            if not err:
                data, err = await self._s.call("get_category_keywords", {
                    "country": site, "categoryId": node, "resourceId": rid, "pageSize": 100, "includeTrend": False,
                    "filters": {"correlationTypes": ["high", "medium"]}, **_AUDIT})
                rows = category_keyword_rows(data)
                if rows:
                    rows.sort(key=lambda k: k["search_volume"] or 0, reverse=True)
                    return rows, None
        seed = self._names.get(node) or ""
        if not seed:
            return [], "没拿到类目名，没法按类目拓词"
        data, err = await self._s.call("find_related_keywords", {"keyword": seed, "country": site, "pageSize": 100,
                                                                 **_AUDIT})
        rows = [{"keyword": r["keyword"], "keyword_cn": "", "kind": "", "search_volume": r["search_volume"],
                 "cpc": r["bid"], "click_conversion": r["click_conversion"], "acos": None, "words": float(r["words"]),
                 "product_count": None, "peak_season": ""} for r in kx.extend_rows(data)]
        rows.sort(key=lambda k: k["search_volume"] or 0, reverse=True)
        return rows, err

    async def keyword(self, keyword: str, site: str) -> Tuple[Dict[str, Any], List[Tuple[str, float]], List[str]]:
        today = date.today()
        spans = [(today - timedelta(weeks=51), today), (today - timedelta(weeks=103), today - timedelta(weeks=52))]
        got = await self._s.many([("get_keyword_info", {"keywords": [keyword], "country": site, **_AUDIT})] + [
            ("get_keyword_aba_trends", {"keywords": [keyword], "country": site, "start_week": a.isoformat(),
                                        "end_week": b.isoformat(), **_AUDIT}) for a, b in spans])
        (info, e1), trends = got[0], got[1:]
        m = kx.info_map(info).get(keyword.lower()) or {}
        weeks: List[Dict[str, Any]] = []
        zh = ""
        for data, _err in trends:
            for ent in (data or {}).get("entities") or []:
                if isinstance(ent, dict) and parse.text(ent.get("searchTerm")).lower() == keyword.lower():
                    zh = zh or parse.text(ent.get("searchTermZh"))
                    weeks += [w for w in ent.get("trends") or [] if isinstance(w, dict)]
        weeks.sort(key=lambda w: parse.text(w.get("reportFromDate")))
        last = next((w for w in reversed(weeks) if w.get("weeklySearchVolume") is not None), {})
        top3 = [t for t in (last.get("topAsins") or [])[:3] if isinstance(t, dict)]

        def share(key: str) -> Optional[float]:
            vals = [parse.num(t.get(key)) for t in top3]
            return round(sum(v for v in vals if v is not None) * 100, 2) if any(v is not None for v in vals) else None
        detail = {"keyword": keyword, "keyword_cn": zh, "search_volume": m.get("search_volume"),
                  "weekly_rank": parse.num(last.get("searchFrequencyRank")), "cpc": m.get("bid"),
                  "cpc_range": "", "cpo": None, "acos": None, "click_conversion": m.get("click_conversion"),
                  "search_conversion": None, "top3_click_share": share("clickShare"),
                  "top3_conversion_share": share("conversionShare"), "peak_season": "", "top3_brands": []} if m else {}
        points = [(parse.text(w.get("reportFromDate")), parse.num(w.get("weeklySearchVolume"))) for w in weeks]
        errs = [e for e in [e1, *(e for _d, e in trends)] if e]
        return detail, topn.monthly(points, "mean", WEEK_TO_MONTH), errs
