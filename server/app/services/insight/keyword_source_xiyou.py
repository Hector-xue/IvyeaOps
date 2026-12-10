"""关键词策略的西柚适配器（走用户已接入的西柚 MCP，Header 鉴权）。

字段契约 2026-12-09 实调核对：
  · 外层 ``{"cost_credits": n, "data": …}``，cost_credits 就是这次真扣的积分（花费照它记，不估）。
  · 每个工具都要带 intent_summary / user_task（对方用来记审计，不影响结果）。
  · get_asin_keywords（近 7 天反查）→ data.list[]：searchTerm、ranks[{position, page, pageRank}]
    （position：or 自然 / sp 商品广告 / sb、sbv 品牌广告 / ac、oor、sor 推荐位）；**不带搜索量**，
    要拿 get_keyword_info 再补。每 20 行扣 1 积分。
  · get_keyword_info（≤100 个词一批，每 10 个词 1 积分）→ data.list[]：searchTerm、abaReport.weeklySearchVolume（**周**）、
    costPerClick.value、clickConversionRate（小数）。
  · find_related_keywords → data.list[]：searchTerm、searchTermInfo.{abaReport.weeklySearchVolume, cpc.value,
    adjustedClickConversionRate}。
  · get_keyword_asin_analysis → data.list[]：asin、asinInfo.{title, price, stars, ratings}、ranks、sales（近 30 天订单）；
    **没有品牌**。
  · get_asin_info → data.entities[]：title、brand、price、stars、ratings、bulletPoint[]（字符串数字）。
  · 没有评价主题工具：买家评价这一块空着，报告里照实写。

周搜索量 × 52/12 折成月搜索量，和其它数据源的「月搜索」放在同一列可比。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.insight import fetch
from app.services.insight.keyword_source_mcp import McpSession, find_config, open_session

HOST = "mcp.xydc.com"
WEEK_TO_MONTH = 52 / 12
TERMS_PAGE = 100
INFO_BATCH = 100
SERP_PAGE = 40
SERP_LIMIT = 20
_AUDIT = {"intent_summary": "IvyeaOps 关键词策略取数", "user_task": "生成亚马逊广告关键词策略"}


def unwrap(payload: Any) -> Tuple[Any, Optional[str]]:
    if not isinstance(payload, dict) or "data" not in payload:
        return None, f"返回的不是数据：{str(payload)[:120]}"
    if payload.get("error"):
        return None, str(payload["error"])[:200]
    return payload["data"], None


def cost(_tool: str, payload: Any) -> int:
    v = fetch.val((payload or {}).get("cost_credits")) if isinstance(payload, dict) else None
    return int(v) if v else 0


def _monthly(weekly: Any) -> Optional[float]:
    w = fetch.val(weekly)
    return round(w * WEEK_TO_MONTH) if w is not None else None


def _pct(ratio: Any) -> Optional[float]:
    r = fetch.val(ratio)
    return round(r * 100, 2) if r is not None else None


def _rank(ranks: Any, *positions: str) -> Optional[Dict[str, Any]]:
    for r in ranks or []:
        if isinstance(r, dict) and r.get("position") in positions and fetch.val(r.get("pageRank")):
            return {"page": int(fetch.val(r.get("page")) or 1), "pos": int(fetch.val(r.get("pageRank")) or 0), "of": None}
    return None


def info_map(data: Any) -> Dict[str, Dict[str, Any]]:
    """get_keyword_info → {小写词: {search_volume, bid, click_conversion}}。"""
    out = {}
    for r in (data or {}).get("list") or []:
        kw = fetch.text(r.get("searchTerm")) if isinstance(r, dict) else ""
        if kw:
            out[kw.lower()] = {"search_volume": _monthly((r.get("abaReport") or {}).get("weeklySearchVolume")),
                               "bid": fetch.val((r.get("costPerClick") or {}).get("value")),
                               "click_conversion": _pct(r.get("clickConversionRate"))}
    return out


def term_rows(data: Any, info: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in (data or {}).get("list") or []:
        kw = fetch.text(r.get("searchTerm")) if isinstance(r, dict) else ""
        if not kw:
            continue
        m = info.get(kw.lower()) or {}
        out.append({"keyword": kw, "kind": "", "search_volume": m.get("search_volume"), "bid": m.get("bid"),
                    "bid_range": "", "organic": _rank(r.get("ranks"), "or"), "ad": _rank(r.get("ranks"), "sp"),
                    "organic_time": "", "ad_time": "", "growth_12m": None, "growth_3m": None,
                    "click_conversion": m.get("click_conversion"), "acos": None})
    return out


def extend_rows(data: Any) -> List[Dict[str, Any]]:
    out = []
    for r in (data or {}).get("list") or []:
        kw = fetch.text(r.get("searchTerm")) if isinstance(r, dict) else ""
        if not kw:
            continue
        info = r.get("searchTermInfo") or {}
        out.append({"keyword": kw, "kind": "", "words": len(kw.split()),
                    "search_volume": _monthly((info.get("abaReport") or {}).get("weeklySearchVolume")),
                    "bid": fetch.val((info.get("cpc") or {}).get("value")),
                    "click_conversion": _pct(info.get("adjustedClickConversionRate")),
                    "acos": None, "growth_12m": None, "growth_3m": None, "peak": []})
    return out


def serp_rows(data: Any) -> List[Dict[str, Any]]:
    prods = [(r, _rank(r.get("ranks"), "or")) for r in (data or {}).get("list") or [] if isinstance(r, dict)]
    prods = sorted([(r, p) for r, p in prods if p], key=lambda x: (x[1]["page"], x[1]["pos"]))[:SERP_LIMIT]
    total = sum(fetch.val(r.get("sales")) or 0 for r, _ in prods)
    out = []
    for i, (r, _p) in enumerate(prods):
        a = r.get("asinInfo") or {}
        u = fetch.val(r.get("sales"))
        out.append({"rank": i + 1, "asin": fetch.text(r.get("asin")).upper(), "title": fetch.text(a.get("title")),
                    "brand": "", "seller": "", "price": fetch.val(a.get("price")), "units": u,
                    "share": round(u / total * 100, 2) if total and u is not None else None,
                    "rating": fetch.val(a.get("stars")), "reviews": fetch.val(a.get("ratings"))})
    return out


def _chunks(words: Iterable[str], n: int) -> List[List[str]]:
    uniq = list(dict.fromkeys(w for w in words if w))
    return [uniq[i:i + n] for i in range(0, len(uniq), n)]


class XiyouSession:
    def __init__(self, s: McpSession) -> None:
        self._s = s

    @property
    def calls(self) -> List[Dict[str, Any]]:
        return self._s.calls

    def spent(self) -> int:
        return self._s.spent()

    def unreachable(self, *errors: Optional[str]) -> Optional[str]:
        return self._s.unreachable(*errors)

    async def _info(self, words: Iterable[str], site: str) -> Dict[str, Dict[str, Any]]:
        got = await self._s.many([("get_keyword_info", {"keywords": c, "country": site, **_AUDIT})
                                  for c in _chunks(words, INFO_BATCH)])
        out: Dict[str, Dict[str, Any]] = {}
        for data, _err in got:
            out.update(info_map(data))
        return out

    async def _asin_terms(self, asins: Sequence[str], site: str) -> Tuple[Dict[str, Any], Dict[str, Optional[str]]]:
        got = await self._s.many([("get_asin_keywords", {"asin": a, "country": site, "page_size": TERMS_PAGE, **_AUDIT})
                                  for a in asins])
        return {a: d for a, (d, _e) in zip(asins, got)}, {a: e for a, (_d, e) in zip(asins, got)}

    async def product(self, asin: str, site: str) -> Dict[str, Any]:
        data, err = await self._s.call("get_asin_info", {"asins": [asin], "country": site, **_AUDIT})
        e = next((x for x in (data or {}).get("entities") or [] if isinstance(x, dict)), None) or {}
        detail = {"title": fetch.text(e.get("title")), "brand": fetch.text(e.get("brand")),
                  "price": fetch.val(e.get("price")), "review_count": fetch.val(e.get("ratings")),
                  "star_rating": fetch.val(e.get("stars"))} if e else {}
        bullets = [str(b) for b in e.get("bulletPoint") or [] if str(b).strip()]
        content = {"title": detail.get("title", ""), "description": "\n".join(bullets)} if bullets else {}
        return {"detail": detail, "content": content, "customers_say": {}, "category": "",
                "errors": {"detail": err, "content": None if bullets else (err or "西柚没回五点"),
                           "customers_say": "西柚没有评价主题数据"}}

    async def own_terms(self, asin: str, site: str) -> Dict[str, Any]:
        data, errs = await self._asin_terms([asin], site)
        words = [fetch.text(r.get("searchTerm")) for r in (data[asin] or {}).get("list") or [] if isinstance(r, dict)]
        info = await self._info(words, site)
        return {"terms": term_rows(data[asin], info), "core": [], "error": errs[asin]}

    async def keyword(self, kw: str, site: str) -> Dict[str, Any]:
        (det, e1), (ext, e2), (serp, e3) = await self._s.many([
            ("get_keyword_info", {"keywords": [kw], "country": site, **_AUDIT}),
            ("find_related_keywords", {"keyword": kw, "country": site, "pageSize": 100, **_AUDIT}),
            ("get_keyword_asin_analysis", {"keyword": kw, "country": site, "page_size": SERP_PAGE, **_AUDIT})])
        m = info_map(det).get(kw.lower())
        extends, srows = extend_rows(ext), serp_rows(serp)
        return {"metrics": m, "extends": extends, "serp": srows, "errors": (e1, e2, e3),
                "empty": m is None and not extends and not srows}

    async def rival_terms(self, asins: Sequence[str], site: str) -> Dict[str, List[Dict[str, Any]]]:
        data, _errs = await self._asin_terms(asins, site)
        words = [fetch.text(r.get("searchTerm")) for d in data.values() for r in (d or {}).get("list") or []
                 if isinstance(r, dict)]
        info = await self._info(words, site)
        return {a: term_rows(data[a], info) for a in asins}

    async def extends(self, seeds: Sequence[str], site: str) -> List[Dict[str, Any]]:
        got = await self._s.many([("find_related_keywords", {"keyword": sd, "country": site, "pageSize": 100, **_AUDIT})
                                  for sd in seeds])
        return [r for data, _err in got for r in extend_rows(data)]


class XiyouSource:
    id = "xiyou"
    host = HOST
    label = "西柚"
    unit = "积分"

    def ready(self) -> Tuple[bool, str]:
        return (True, "") if find_config(HOST) else (False, "到「系统配置 → 数据源」添加西柚（填 MCP Token）")

    def estimate(self, mode: str, rivals: int, seeds: int) -> int:
        # 实测单价（2026-12-09）：词指标每 10 词 1、拓展 100 行约 2~5、首页商品 40 行 2、反查 100 行 5、ASIN 详情 2
        per_asin = 5 + TERMS_PAGE // 10           # 反查 100 行 + 给这 100 个词补指标
        est = 1 + 5 + 2 + rivals * per_asin + seeds * 5
        return est + (2 + per_asin if mode == "asin" else 0)

    def estimate_asin(self, products: int, terms: int) -> int:
        return 2 * products + (5 + TERMS_PAGE // 10) * terms   # 详情 2；反查 100 行 5 + 补词指标

    @asynccontextmanager
    async def open(self, on_spent: Optional[Callable[[int], None]] = None) -> AsyncIterator[XiyouSession]:
        async with open_session(HOST, self.label, cost, unwrap, on_spent) as s:
            yield XiyouSession(s)
