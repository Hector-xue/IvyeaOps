"""关键词策略的数据源：协议 + 注册表 + Sorftime 适配器。

关键词策略只认 ``KeywordSource`` 这几个动作，不知道背后是哪家 —— 换数据源 = 加一个适配器、登记一行。
一家要当**主数据源**，得把这几样都给全（缺一样，策略就少一块依据）：

    product(asin)        Listing 原文（标题 / 五点 / 描述 / 参数）+ 买家评价主题 —— 读懂产品靠它
    own_terms(asin)      反查 ASIN：本品拿到流量的词（带搜索量 / 推荐出价 / 转化率 / 自然位）+ 核心词
    keyword(kw)          一个词的指标 + 拓展词 + 首页自然位商品
    rival_terms(asins)   竞品的流量词
    extends(seeds)       再拓展几个种子词

目前只有 Sorftime 五样都实测核对过（2026-12-02 / 12-03 契约审计，见 sorftime_service）。卖家精灵、
自定义源（如 Helium 10）只接了「拓展词」这一样，所以只能当**补充词源**（keywords.extra_sources），
不在这里登记 —— 登记了却给不全，策略会悄悄少一块依据。

适配器返回的都是统一字段（metrics.* 归一过），不把某一家的字段名漏到策略里。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from app.services.insight import fetch, metrics as M


class KeywordSession(Protocol):
    calls: List[Dict[str, Any]]

    async def product(self, asin: str, site: str) -> Dict[str, Any]: ...
    async def own_terms(self, asin: str, site: str) -> Dict[str, Any]: ...
    async def keyword(self, kw: str, site: str) -> Dict[str, Any]: ...
    async def rival_terms(self, asins: Sequence[str], site: str) -> Dict[str, List[Dict[str, Any]]]: ...
    async def extends(self, seeds: Sequence[str], site: str) -> List[Dict[str, Any]]: ...
    def spent(self) -> int: ...
    def unreachable(self, *errors: Optional[str]) -> Optional[str]: ...


class KeywordSource(Protocol):
    id: str
    label: str

    def ready(self) -> Tuple[bool, str]: ...
    def estimate(self, mode: str, rivals: int, seeds: int) -> int: ...
    def open(self, on_spent: Optional[Callable[[int], None]] = None) -> Any: ...   # async context → KeywordSession


# ── Sorftime ────────────────────────────────────────────────────────────────

class _SorftimeSession:
    """把 Sorftime 的工具名 / 参数名 / 字段名关在这里。"""

    def __init__(self, s: fetch.Session) -> None:
        self._s = s

    @property
    def calls(self) -> List[Dict[str, Any]]:
        return self._s.calls

    def spent(self) -> int:
        return self._s.spent()

    def unreachable(self, *errors: Optional[str]) -> Optional[str]:
        return self._s.unreachable(*errors)

    async def product(self, asin: str, site: str) -> Dict[str, Any]:
        a = {"asin": asin, "amz_site": site}
        (det, e1), (content, e2), (say, e3) = await self._s.many([
            ("product_detail", a), ("product_content", a),
            # product_customers_say 的站点参数叫 site，不叫 amz_site（契约登记见 source_health）
            ("product_customers_say", {"asin": asin, "site": site})])
        c = fetch.rec(content)
        # product_content 偶尔回别的 ASIN 的内容（2026-12-02 审计记过）：对不上就当没拿到
        if c and fetch.text(c.get("asin")).strip('"').upper() not in ("", asin.upper()):
            c, e2 = {}, f"product_content 回的是 {c.get('asin')} 的内容"
        return {"detail": fetch.rec(det), "content": c, "customers_say": fetch.rec(say),
                "errors": {"detail": e1, "content": e2, "customers_say": e3}}

    async def own_terms(self, asin: str, site: str) -> Dict[str, Any]:
        a = {"asin": asin, "amz_site": site}
        (t1, e1), (t2, _e2), (core, _e3) = await self._s.many([
            ("product_traffic_terms", a), ("product_traffic_terms", {**a, "page": 2}),
            ("competitor_product_keywords", {"asin": asin, "keyword_support_site": site})])
        core_rows = [{"keyword": fetch.text(r.get("keyword")), "search_volume": fetch.val(r.get("monthly_search_volume")),
                      "kind": fetch.text(r.get("keyword_category"))}
                     for r in fetch.lst(core) if fetch.text(r.get("keyword"))]
        return {"terms": M.traffic_rows((t1 or []) + (t2 or [])), "core": core_rows, "error": e1}

    async def keyword(self, kw: str, site: str) -> Dict[str, Any]:
        k = {"keyword": kw, "keyword_support_site": site}
        (detail, e1), (ext, e2), (serp, e3) = await self._s.many([
            ("keyword_detail", k), ("keyword_extends", k), ("keyword_search_results", k)])
        d = fetch.rec(detail)
        return {"metrics": {"search_volume": fetch.val(d.get("monthly_search_volume")), "bid": fetch.val(d.get("cpc")),
                            "click_conversion": M.click_conversion(d.get("sales_volume_90d"), d.get("click_90d"))}
                if d else None,
                "extends": M.extend_rows(ext), "serp": M.search_rows(serp), "errors": (e1, e2, e3),
                "empty": not detail and not serp and not ext}

    async def rival_terms(self, asins: Sequence[str], site: str) -> Dict[str, List[Dict[str, Any]]]:
        got = await self._s.many([("product_traffic_terms", {"asin": a, "amz_site": site}) for a in asins])
        return {a: M.traffic_rows(data or []) for a, (data, _err) in zip(asins, got)}

    async def extends(self, seeds: Sequence[str], site: str) -> List[Dict[str, Any]]:
        got = await self._s.many([("keyword_extends", {"keyword": sd, "keyword_support_site": site}) for sd in seeds])
        return [r for data, _err in got for r in M.extend_rows(data or [])]


class SorftimeSource:
    id = "sorftime"
    label = "Sorftime"
    CALLS_PRODUCT = ["product_detail", "product_content", "product_customers_say"]
    CALLS_OWN = ["product_traffic_terms", "product_traffic_terms", "competitor_product_keywords"]
    CALLS_KEYWORD = ["keyword_detail", "keyword_extends", "keyword_search_results"]

    def ready(self) -> Tuple[bool, str]:
        return (True, "") if fetch.configured() else (False, "到「系统配置 → 市场数据」填 Sorftime Key")

    def estimate(self, mode: str, rivals: int, seeds: int) -> int:
        calls = self.CALLS_KEYWORD + ["product_traffic_terms"] * rivals + ["keyword_extends"] * seeds
        if mode == "asin":
            calls += self.CALLS_PRODUCT + self.CALLS_OWN
        return fetch.cost_of(calls)

    @asynccontextmanager
    async def open(self, on_spent: Optional[Callable[[int], None]] = None) -> AsyncIterator[_SorftimeSession]:
        async with fetch.Session.open(on_spent=on_spent) as s:
            yield _SorftimeSession(s)


# ── 注册表 ──────────────────────────────────────────────────────────────────

SOURCES: Dict[str, KeywordSource] = {"sorftime": SorftimeSource()}
DEFAULT = "sorftime"


def get(source_id: str) -> KeywordSource:
    src = SOURCES.get(source_id or DEFAULT)
    if src is None:
        raise ValueError(f"关键词策略不支持数据源「{source_id}」：主数据源要能反查 ASIN 流量词、给词的搜索量和出价，"
                         f"目前只有 {'、'.join(s.label for s in SOURCES.values())}")
    return src


def options() -> List[Dict[str, Any]]:
    """页面上「主数据源」的选项。"""
    out = []
    for s in SOURCES.values():
        ok, why = s.ready()
        out.append({"id": s.id, "label": s.label, "ready": ok, "note": why})
    return out
