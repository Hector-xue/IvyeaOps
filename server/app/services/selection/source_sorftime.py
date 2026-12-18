"""选品数据源：Sorftime（类目报告 / 趋势 / 长尾分层 / Top100 / 关键词 / 买家声音 / 1688 / 专利，八项全有）。

2026-12-02 实测；每个工具扣几点见 :data:`COST`（用 common_usage_query 前后对比实测）。
"""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.services import sorftime_service as st
from app.services.selection import parse

logger = logging.getLogger("ivyea.services.selection.source_sorftime")

#: 每次调用扣的点数（2026-12-02 用 common_usage_query 前后对比实测）
COST = {
    "category_search_from_product_name": 1, "category_search_from_top_node": 1, "search_categories_broadly": 1,
    "product_detail": 1, "category_report": 2, "category_trend": 1, "category_products_extended_report": 2,
    "category_products": 10, "category_keywords": 1, "keyword_detail": 1, "keyword_trend": 5,
    "product_customers_say": 1, "ali1688_similar_product": 1, "patent_search_from_keyword": 60, "category_tree": 1,
}

#: 中立筛选项 → Sorftime 参数（百分数口径一致，实测 10 = 10%）
_SORFTIME_FILTERS = {
    "price_min": "price_min", "price_max": "price_max",
    "units_min": "month_sales_volume_min", "units_max": "month_sales_volume_max",
    "top3_max": "top3_product_sales_share_max", "amazon_max": "amazon_owned_sales_share_max",
    "new_min": "newproduct_sales_share_min", "reviews_max": "ratings_count_max",
}

def configured() -> bool:
    return bool(st.api_key())


_BASE_TOOLS = ("category_report", "category_trend", "category_products_extended_report", "category_products",
               "category_keywords", "keyword_detail", "keyword_trend", "ali1688_similar_product")


def cost_rules() -> Dict[str, int]:
    """扣点规则（界面按它随画像实时估算，不在前端另写一份）。"""
    return {"base": sum(COST[k] for k in _BASE_TOOLS), "voc_each": COST["product_customers_say"],
            "patents": COST["patent_search_from_keyword"], "discover_page": COST["search_categories_broadly"]}


class SorftimeSelection:
    """一次会话共用一个 MCP 连接。每个方法失败不抛，返回 (数据, 错误)。"""

    source = "sorftime"

    def __init__(self, client: Any, warehouse: Optional[Any] = None) -> None:
        self._client = client
        self._wh = warehouse            # 数据仓：只有 session() 注入（见 services/warehouse）
        self._ids = 100
        self.calls: List[Dict[str, Any]] = []     # 本次会话每一次调用：工具、成败、扣点（估）

    @classmethod
    @asynccontextmanager
    async def session(cls, options: Tuple[str, ...] = ()) -> AsyncIterator["SorftimeSelection"]:
        from app.services import warehouse
        async with st._make_client() as client:
            yield cls(client, warehouse.for_source("sorftime"))

    async def _call(self, tool: str, args: Dict[str, Any]) -> Tuple[Any, Optional[str]]:
        if self._wh is not None:
            hit = self._wh.lookup(tool, args, COST.get(tool, 0))
            if hit is not None:
                self.calls.append({"tool": tool, "ok": True, "cost": 0, "cached": True, "age_s": round(hit.age_s),
                                   "saved": COST.get(tool, 0)})
                return hit.data, None
        self._ids += 1
        _, data, err = await st._safe_call(self._client, tool, args, self._ids)
        if err is None and self._wh is not None and not isinstance(data, str):
            self._wh.remember(tool, args, data, COST.get(tool, 0))
        self.calls.append({"tool": tool, "ok": err is None, "cost": COST.get(tool, 0) if err is None else 0})
        if err is None and isinstance(data, str):
            # 拿到一段说明文字而不是数据（product_financial_analysis / category_voc 就是这样）
            return None, f"{tool} 返回的不是数据"
        return data, err

    async def credit_left(self) -> Optional[int]:
        data, err = await self._call("common_usage_query", {})
        if err:
            return None
        value = parse.num(st.record(data).get("credit_left"))
        return int(value) if value is not None else None

    # ── 机会池 ──
    async def discover(self, mode: str, query: str, site: str, filters: Dict[str, float],
                       pages: int = 1) -> Tuple[List[Dict[str, Any]], List[str]]:
        args: Dict[str, Any] = {"amz_site": site}
        for key, value in filters.items():
            param = _SORFTIME_FILTERS.get(key)
            if param:
                args[param] = int(value) if float(value).is_integer() else value
        if mode == "name":
            tool, args["product_name"] = "category_search_from_product_name", query
        elif mode == "top":
            slug, err = await self.top_node_id(query, site)
            if err:
                return [], [err]
            tool, args["top_node"] = "category_search_from_top_node", slug
        else:
            tool = "search_categories_broadly"
        out: List[Dict[str, Any]] = []
        errors: List[str] = []
        for page in range(1, max(1, min(pages, 5)) + 1):
            data, err = await self._call(tool, {**args, "page": page})
            if err:
                errors.append(err)
                break
            got = parse.candidates(data)
            if not got:
                break
            out.extend(got)
            if len(got) < 20:      # 一页 20 条，不满就是最后一页
                break
        seen, uniq = set(), []
        for c in out:
            if c["node_id"] not in seen:
                seen.add(c["node_id"])
                uniq.append(c)
        return uniq, errors

    async def top_node_id(self, query: str, site: str) -> Tuple[str, Optional[str]]:
        """大类名 → category_search_from_top_node 要的标识（Kitchen & Dining → kitchen）。

        这个接口只认 category_tree 里的标识；直接传名称**不报错、返回 0 条**，用户只会看到「没有机会」。
        已经是标识就原样用；名称按不分大小写、去掉标点比对，也认包含关系（kitchen 能对上 Kitchen & Dining）。"""
        q = query.strip()
        data, err = await self._call("category_tree", {"amz_site": site})
        if err:
            return "", f"读不到大类清单：{err}"
        tops = [(parse.text(r.get("category_name")), parse.text(r.get("node_id"))) for r in st.rows(data)]
        tops = [(n, i) for n, i in tops if n and i]
        if not tops:
            from app.services import source_health
            source_health.drift("sorftime", "category_tree", "类目树为空")
            return "", "数据源的大类清单是空的"

        def norm(x: str) -> str:
            return re.sub(r"[^a-z0-9]+", "", x.lower())
        nq = norm(q)
        for name, slug in tops:
            if q == slug or nq in (norm(name), norm(slug)):
                return slug, None
        hits = [(n, i) for n, i in tops if nq and (nq in norm(n) or norm(n) in nq)]
        if len(hits) == 1:
            return hits[0][1], None
        names = "、".join(n for n, _ in (hits or tops))
        return "", (f"「{q}」对上了好几个大类：{names}，写全一点" if hits else f"没有叫「{q}」的大类。可选：{names}")

    async def resolve_asin(self, asin: str, site: str) -> Tuple[str, str, Optional[str]]:
        data, err = await self._call("product_detail", {"asin": asin, "amz_site": site})
        if err:
            return "", "", err
        node, name = parse.node_of_product_detail(data)
        if not node:
            return "", "", "这个 ASIN 的详情里没有细分类目"
        return node, name, None

    async def candidate_for(self, node: str, name: str, site: str) -> Optional[Dict[str, Any]]:
        """按类目名搜一次，挑 node_id 对得上的那行（ASIN 入口要一行完整的候选数据）。"""
        data, err = await self._call("category_search_from_product_name", {"product_name": name, "amz_site": site})
        if err:
            return None
        for c in parse.candidates(data):
            if c["node_id"] == node:
                return c
        return None

    # ── 深度评估 ──
    async def market(self, node: str, site: str) -> Tuple[Dict[str, Any], List[str]]:
        (rep, e1), (trend, e2), (ext, e3) = await asyncio.gather(
            self._call("category_report", {"node_id": node, "amz_site": site}),
            self._call("category_trend", {"node_id": node, "amz_site": site}),
            self._call("category_products_extended_report", {"node_id": node, "amz_site": site}),
        )
        return ({"report": parse.category_report(rep) if rep else {},
                 "trend": parse.category_trend(trend) if trend else [],
                 "extended": parse.extended_report(ext) if ext else {}},
                [e for e in (e1, e2, e3) if e])

    async def competitors(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data, err = await self._call("category_products", {"node_id": node, "amz_site": site})
        return (parse.products(data) if data else []), err

    async def category_keywords(self, node: str, site: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data, err = await self._call("category_keywords", {"node_id": node, "amz_site": site})
        return (parse.category_keywords(data) if data else []), err

    async def keyword(self, keyword: str, site: str) -> Tuple[Dict[str, Any], List[Tuple[str, float]], List[str]]:
        (detail, e1), (trend, e2) = await asyncio.gather(
            self._call("keyword_detail", {"keyword": keyword, "keyword_support_site": site}),
            self._call("keyword_trend", {"keyword": keyword, "keyword_support_site": site}),
        )
        return ((parse.keyword_detail(detail) if detail else {}),
                (parse.keyword_trend(trend) if trend else []),
                [e for e in (e1, e2) if e])

    async def voc(self, asins: List[str], site: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        sem = asyncio.Semaphore(4)

        async def one(asin: str) -> Tuple[Dict[str, Any], Optional[str]]:
            async with sem:
                data, err = await self._call("product_customers_say", {"asin": asin, "site": site})
            got = parse.customers_say(data) if data else {"summary": "", "topics": []}
            return {"asin": asin, **got}, err

        results = await asyncio.gather(*(one(a) for a in asins))
        return [r for r, _ in results], [e for _, e in results if e]

    async def sourcing(self, term: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data, err = await self._call("ali1688_similar_product", {"search_name": term})
        return (parse.sourcing(data) if data else []), err

    async def patents(self, keyword: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        # 实测：带 country 参数会报错，不带才能查（默认覆盖全部法域）
        data, err = await self._call("patent_search_from_keyword", {"keyword": keyword})
        return (parse.patents(data) if data else []), err

    def spent(self) -> int:
        return sum(c["cost"] for c in self.calls)
