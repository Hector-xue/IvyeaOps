"""关键词策略和专项分析共用卖家精灵网页，按当前管理员授权读取本机记录。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from app.core import security
from app.core.errors import ServiceError
from app.services.data_gateway import cache, member, routing, service, sprite_terms
from app.services.warehouse import store

SOURCE = member.SPRITE


def observations(rev, tool, query, site):
    addr = cache.address(SOURCE, rev, tool, query, site)
    return [
        (datetime.fromtimestamp(ts, timezone.utc).date().isoformat(), result["data"])
        for result, ts in store.observations(addr[0], 730)
    ]


class WarehouseSession:
    def __init__(self, grant, on_spent):
        self.grant = grant
        self.on_spent = on_spent
        self.calls = []

    def spent(self):
        return sum(not x["cached"] for x in self.calls)

    def unreachable(self, *errors):
        return next((str(e) for e in errors if e), None)

    def record(self, tool, response):
        call = {
            "tool": tool,
            "ok": True,
            "error": "",
            "cached": response["cached"],
            "cost": 0,
            "source": SOURCE,
            "fetched_at": response["fetched_at"] if "fetched_at" in response else response["fetched"],
        }
        if "rows" in response:
            call.update(rows=len(response["rows"]), total=response["total"], complete=response["complete"])
        self.calls.append(call)
        if self.on_spent:
            self.on_spent(self.spent())

    async def product(self, asin, site):
        args = {"asin": asin, "site": site, "source": SOURCE, "revision": self.grant["rev"]}
        try:
            r = await service.lookup("product_detail", cache_only=True, **args)
        except ServiceError as exc:
            if exc.status_code != 404:
                raise
            await sprite_terms.ready(self.grant)
            r = await service.lookup("product_detail", actor="insight", workbench=True, **args)
        self.record("查竞品", r)
        d = r["data"]
        detail = {
            "title": d.get("title") or "",
            "brand": d.get("brand") or "",
            "price": d.get("price"),
            "review_count": d.get("review_count"),
            "star_rating": d.get("rating"),
            "monthly_sales_volume": d.get("est_sales"),
            "monthly_sales": d.get("est_sales"),
            "online_date": d.get("listed_on"),
        }
        return {
            "detail": detail,
            "content": {"title": detail["title"], "description": ""} if detail["title"] else {},
            "category": "",
            "customers_say": {},
            "errors": {
                "detail": None,
                "content": "网页商品卡不含五点和完整描述",
                "customers_say": "网页商品卡不含评论原文",
            },
        }

    async def own_terms(self, asin, site):
        result = await sprite_terms.get(self.grant, asin, site, reverse=True)
        self.record("关键词反查", result)
        # 反查页只给排名观测，搜索量不能还原该商品的自然或广告实访。
        self.calls[-1]["rank_observation"] = True
        return {
            "terms": result["rows"],
            "core": [],
            "error": None
            if result["complete"]
            else f"已读取 {len(result['rows'])} 条可核对的反查记录，未覆盖完整词表",
        }

    async def keyword(self, kw, site):
        result = await sprite_terms.get(self.grant, kw, site)
        self.record("关键词挖掘", result)
        main = next(x for x in result["rows"] if x["keyword"].casefold() == kw.casefold())
        return {
            "metrics": main,
            "extends": result["rows"],
            "serp": [],
            "errors": (
                None,
                None if result["complete"] else f"挖掘样本为当前页 {len(result['rows'])} 条",
                "挖掘页没有可验证的搜索首页自然排序，未将选产品结果用作首页",
            ),
            "empty": False,
        }

    async def rival_terms(self, asins, site):
        return {a: (await self.own_terms(a, site))["terms"] for a in dict.fromkeys(asins)}

    async def extends(self, seeds, site):
        rows = []
        for q in seeds:
            try:
                rows.extend((await self.keyword(q, site))["extends"])
            except ServiceError as exc:
                if exc.detail != "未找到与输入完全相同的关键词，请核对原词":
                    raise
                self.calls.append(
                    {"tool": "拓展词", "source": SOURCE, "error": exc.detail, "cached": False, "cost": 0}
                )
        return rows

    def _history(self, capability, query, site):
        sprite_terms._require_current(self.grant, member.permission(SOURCE))
        series = observations(self.grant["rev"], capability, query, site)
        sprite_terms._require_current(self.grant, member.permission(SOURCE))
        return series

    async def keyword_trend(self, kw, site):
        samples = self._history(routing.KEYWORD, kw, site)
        months = {
            d[:7]: r["detail"]["monthly_search_volume"]
            for d, r in samples
            if (r.get("detail") or {}).get("monthly_search_volume") is not None
        }
        return {"series": list(months.items()), "error": "按月取本机最后一次月搜索量观测，缺失月份不补零"}

    async def asin_daily(self, asin, site):
        from datetime import date

        data = self._history(routing.ASIN, asin, site)
        # 仅选相邻日的滚动观察，不把月销量换算成某天的销量。
        daily = []
        for d, r in data:
            if r.get("est_sales") is None:
                daily = []
                continue
            if daily and (date.fromisoformat(d) - date.fromisoformat(daily[-1][0])).days != 1:
                daily = []
            daily.append((d, r["est_sales"]))
        if len(daily) < 14 or not data or daily[-1][0] != data[-1][0]:
            raise ValueError(
                f"本机仅有 {len(daily)} 天连续子体月销量观测，至少需要 14 天。可在市场看板开启每日刷新，未切换接口"
            )
        return {
            "metric": {
                "label": "滚动月销量",
                "unit": "件",
                "what": "每日观察到的近 30 天子体销量，不能当作当日销量",
            },
            "series": daily,
            "prices": [(d, r["price"]) for d, r in data if r.get("price") is not None],
            "bsr": [{"name": "大类排名", "series": [(d, r["bsr"]) for d, r in data if r.get("bsr")]}],
            "errors": ["对比的是本机逐日观测的滚动月销量"],
        }


class WarehouseSource:
    id = SOURCE
    label = "本机数据仓 · 卖家精灵"
    unit = "次网页读取"
    host = ""
    explicit_only = True
    CAPS = frozenset({"keyword_trend", "asin_daily"})

    def ready(self):
        from app.services.selection.source_warehouse import configured

        if not security.is_admin():
            return False, "仅管理员可使用已授权网页"
        return (True, "") if configured() else (False, "请在本机数据仓连接卖家精灵")

    def estimate(self, mode, rivals, seeds):
        return (2 if mode == "asin" else 0) + 1 + rivals + seeds

    def estimate_asin(self, products, terms):
        return products + terms

    def estimate_trend(self):
        return 0

    def estimate_daily(self):
        return 0

    @asynccontextmanager
    async def open(self, on_spent=None):
        ok, why = self.ready()
        if not ok:
            raise ValueError(why)
        grant = member.permission(SOURCE)
        if not member.direct(SOURCE, grant):
            raise ValueError("配对电脑只支持单品、单词查询，批量分析需工作台网页登录")
        yield WarehouseSession(grant, on_spent)
        sprite_terms._require_current(grant, member.permission(SOURCE))
