"""从本机卖家精灵网页选品。一次查货架样本，评估直接复用这批记录。"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import cache, member, routing, service, sprite_research
from app.services.warehouse import policy
from . import topn

SOURCE = member.SPRITE
SAMPLE = "web_product_sample"
NOTE = "仅统计卖家精灵当前页可核对的父体，价格和费用来自展示的子体。不能推算全类目销量。"


def sample_address(rev, query, site):
    return cache.address(SOURCE, rev, "web_product_sample_index", query.strip().casefold(), site)


def configured():
    if not warehouse.enabled() or SOURCE not in member.configured():
        return False
    try:
        return member.direct(SOURCE, member.permission(SOURCE))
    except ServiceError:
        return False


def cost_rules():
    return {"base": 1, "voc_each": 0, "patents": 0, "discover_page": 1}


def products(rows, node, name):
    grouped = {}
    conflict = set()
    for r in rows:
        parent = r.get("parent_asin") or (r["asin"] if r.get("variations") == 1 else None)
        if not parent or r.get("parent_units_30d") is None:
            continue
        if parent in grouped and grouped[parent]["parent_units_30d"] != r["parent_units_30d"]:
            conflict.add(parent)
        grouped.setdefault(parent, r)
    result = []
    for parent, r in sorted(grouped.items(), key=lambda pair: -pair[1]["parent_units_30d"]):
        if parent in conflict:
            continue
        result.append({
            "rank": len(result)+1, "asin": r["asin"], "parent_asin": parent, "title": r.get("title", ""),
            "brand": r.get("brand", ""), "image": "", "price": r.get("price"), "units": r["parent_units_30d"],
            "child_units": r.get("est_sales"), "revenue": r.get("parent_revenue_30d"),
            "rating": r.get("rating"), "reviews": r.get("review_count"), "online_date": r.get("listed_on", ""),
            "fba_fee": r.get("fba_fee"), "delivery": r.get("fulfillment", ""), "variations": r.get("variations"),
            "sellers": None, "a_plus": None, "video": None, "badges": [], "seller": "",
            "node_id": node, "node_name": name,
        })
    return result


def candidates(sample):
    rows = topn.group_candidates(sample)
    for row in rows:
        if any(p["revenue"] is None for p in sample):
            row["top100_revenue"] = None
        if any(not p["online_date"] for p in sample):
            row["new3m_share"] = None
    return rows


class WarehouseSelection:
    def __init__(self):
        self.grant = member.permission(SOURCE)
        self.calls = []
        self._used = 0
        self._nodes = {}

    @classmethod
    @asynccontextmanager
    async def session(cls, options=()):
        if not configured():
            raise ServiceError(409, "请在本机数据仓连接卖家精灵")
        yield cls()

    def spent(self):
        return self._used

    async def credit_left(self):
        return None

    def _current(self):
        if not warehouse.enabled() or member.permission(SOURCE)["rev"] != self.grant["rev"]:
            raise ServiceError(409, "卖家精灵授权或数据仓设置已变化，请重新筛选")

    def _remember(self, rows, query, site, *, category=False):
        self._current()
        stamp = time.time()
        node = "sample-" + policy.key(SOURCE, SAMPLE, {"rev": self.grant["rev"], "site": site,
                                                     "query": query, "stamp": stamp})[:28]
        sample = products(rows, node, query)
        if not sample:
            raise ServiceError(409, "本页没有能确认父体和销量的商品，未将下限作为月销量")
        addr = cache.address(SOURCE, self.grant["rev"], SAMPLE, node, site)
        # 只有按类目词读取的完整当前页才可以供大盘复用，单个 ASIN 的标题不能变成类目样本。
        related = []
        if category:
            index = sample_address(self.grant["rev"], query, site)
            related.append((*index, {"node": node, "units": sum(row["units"] for row in sample)}))
        if not cache.remember(addr, {"data": sample, "channel": "visible-grid", "warnings": [], "revision": 1},
                              stamp, related=related):
            raise ServiceError(503, "无法保存本次选品样本")
        return node, sample

    def _read(self, node, site):
        self._current()
        key = cache.address(SOURCE, self.grant["rev"], SAMPLE, node, site)
        hit = cache.get(key, cache.schedule()[routing.ASIN]*policy.DAY)
        if not hit:
            raise ServiceError(409, "选品样本已过期或账号已变化，请重新筛选")
        return hit[0]["data"]

    async def sample(self, query, site):
        self._current()
        query = query.strip()
        rows = await sprite_research.research(self.grant, query, site)
        self._used += 1
        node, sample = self._remember(rows, query, site, category=True)
        self._nodes[site, query] = node
        return node, sample, len(rows)

    async def top_node_id(self, query, site):
        """网页按品类词生成仓内样本编号，只在当前授权和站点内复用。"""
        query = query.strip()
        if not query:
            return "", "请输入品类词"
        node = self._nodes.get((site, query))
        if node:
            self._read(node, site)
        else:
            node, _, _ = await self.sample(query, site)
        return node, None

    async def discover(self, mode, query, site, filters, pages=1):
        if mode != "name" or pages != 1 or filters:
            raise ServiceError(422, "本机卖家精灵支持按品类词筛选当前页，或从单个 ASIN 开始")
        _, sample, count = await self.sample(query, site)
        return candidates(sample), [f"读取 {count} 条，核对并去重后有 {len(sample)} 个父体。{NOTE}"]

    async def resolve_asin(self, asin, site):
        response = await service.lookup("product_detail", asin=asin, site=site, source=SOURCE, actor="selection",
                                        workbench=True, revision=self.grant["rev"])
        self._used += int(not response["cached"])
        title = f"{asin} 单品样本"
        node, _ = self._remember([response["data"]], title, site)
        return node, title, None

    async def candidate_for(self, node, name, site):
        rows = candidates(self._read(node, site))
        return rows[0] if rows else None

    async def market(self, node, site):
        rows = self._read(node, site)
        report = topn.report(rows)
        if len(rows) <= 3:
            report.update(top3_product_share=None, top3_brand_share=None)
        if not all(p["revenue"] is not None for p in rows):
            report["top100_revenue"] = None
        return {"report": report, "trend": [], "extended": topn.tiers(rows)}, [f"本次为 {len(rows)} 个父体样本。{NOTE}"]

    async def competitors(self, node, site):
        return self._read(node, site), None

    async def category_keywords(self, node, site):
        self._read(node, site)
        return [], "网页样本不含类目关键词分布"

    async def keyword(self, keyword, site):
        if keyword.endswith(" 单品样本"):
            return {}, [], ["未填写主关键词"]
        self._current()
        args = {"keyword": keyword, "site": site, "source": SOURCE, "revision": self.grant["rev"]}
        try:
            try:
                result = await service.lookup(routing.KEYWORD, cache_only=True, **args)
            except ServiceError as exc:
                if exc.status_code != 404:
                    raise
                pause = max(0, member.permission(SOURCE)["next"] - time.time())
                if pause:
                    await asyncio.sleep(min(pause + 0.1, 41))
                self._current()
                result = await service.lookup(routing.KEYWORD, actor="selection", workbench=True, **args)
                self._used += int(not result["cached"])
        except ServiceError as exc:
            self._current()
            return {}, [], [exc.detail]
        d = result["data"]["detail"]
        return {"search_volume": d.get("monthly_search_volume"), "cpc": d.get("ppc_bid"),
                "products": d.get("product_count"), "purchases": d.get("purchases")}, [], ["网页未提供逐月趋势"]
