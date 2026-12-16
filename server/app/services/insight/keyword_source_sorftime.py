"""关键词策略的 Sorftime 适配器：把 Sorftime 的工具名 / 参数名 / 字段名关在这里。

五样都实测核对过（2026-12-02 / 12-03 契约审计，见 sorftime_service / source_health）。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple

from app.services.insight import fetch, metrics as M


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
        d = fetch.rec(det)
        category = " > ".join(str(x[0]) for x in (d.get("sub_category") or []) if isinstance(x, list) and x)
        return {"detail": d, "content": c, "customers_say": fetch.rec(say), "category": category,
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
    unit = "点"
    host = ""
    CALLS_PRODUCT = ["product_detail", "product_content", "product_customers_say"]
    CALLS_OWN = ["product_traffic_terms", "product_traffic_terms", "competitor_product_keywords"]
    CALLS_KEYWORD = ["keyword_detail", "keyword_extends", "keyword_search_results"]
    # 深度分析的关键词竞争 / 流量异动走 Sorftime 自己更全的取法（deep_inputs._OWN），不走这几个通用能力
    CAPS: frozenset = frozenset()

    def ready(self) -> Tuple[bool, str]:
        return (True, "") if fetch.configured() else (False, "到「系统配置 → 市场数据」填 Sorftime Key")

    def estimate(self, mode: str, rivals: int, seeds: int) -> int:
        calls = self.CALLS_KEYWORD + ["product_traffic_terms"] * rivals + ["keyword_extends"] * seeds
        if mode == "asin":
            calls += self.CALLS_PRODUCT + self.CALLS_OWN
        return fetch.cost_of(calls)

    def estimate_asin(self, products: int, terms: int) -> int:
        """只按 ASIN 取数（深度分析）：products 个 product()、terms 个 own_terms()。"""
        return fetch.cost_of(self.CALLS_PRODUCT * products + self.CALLS_OWN * terms)

    @asynccontextmanager
    async def open(self, on_spent: Optional[Callable[[int], None]] = None) -> AsyncIterator[_SorftimeSession]:
        async with fetch.Session.open(on_spent=on_spent) as s:
            yield _SorftimeSession(s)
