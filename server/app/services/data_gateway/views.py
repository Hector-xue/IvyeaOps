"""现有看板、市场调研和打法推荐只读已核对的网页查询结果，不在后台唤醒电脑。"""

from __future__ import annotations

from app.core.errors import ServiceError
from app.services.custom_source_provider import CustomProvider
from . import cache, member, routing, service
from app.services.warehouse import policy


class Preview:
    """列表页只看本次授权的卡片，绝不把复用时间当作新抓取时间写回监控表。"""

    def __init__(self, source, method):
        self.source = source
        self.method = method
        self.revision = ""
        try:
            self.revision = member.permission(source)["rev"]
            self.ttl = cache.schedule()[method] * policy.DAY
        except ServiceError:
            pass

    def read(self, query, site):
        if self.revision:
            address = cache.address(self.source, self.revision, self.method, query, site)
            hit = cache.get(address, self.ttl)
            if hit:
                return hit[0]["data"], int(hit[1] * 1000)
        return None, None


class Stored(CustomProvider):
    def __init__(self, source):
        super().__init__({"id": source, "name": member.LABELS[source], "capabilities": {}})
        self.id = source

    def has(self, capability):
        return capability in {routing.ASIN, routing.KEYWORD, "asin_pipeline", "keyword_pipeline"}

    def _missing(self, capability):
        return f"「{self.name}」仅提供已查过的单品与关键词数据，不会自动追加查询"

    async def _read(self, method, query, marketplace, *, count_reuse=True):
        field = routing.CATALOG[method].kind
        return await service.lookup(method, **{field: query}, site=marketplace, source=self.id,
                                    cache_only=True, count_reuse=count_reuse)

    async def home_asin_pulse(self, asin, marketplace):
        try:
            r = await self._read(routing.ASIN, asin, marketplace)
        except ServiceError as exc:
            return self._empty_pulse(asin, marketplace, str(exc))
        return {**r["data"], "fetched_at": r["fetched_at"]}

    async def home_keyword_pulse(self, keyword, marketplace):
        try:
            r = await self._read(routing.KEYWORD, keyword, marketplace)
        except ServiceError as exc:
            return {
                "keyword": keyword,
                "marketplace": marketplace,
                "data_source": self.id,
                "detail": None,
                "detail_error": str(exc),
                "trend": None,
                "trend_error": self._missing(""),
            }
        return {**r["data"], "fetched_at": r["fetched_at"]}

    async def _pack(self, method, query, marketplace, progress):
        if progress:
            await progress("读取已核对的会员数据", 1, 1)
        try:
            # 页面在生成前已查过这条，报告内部再读一次不代表又省了一次取数。
            r = await self._read(method, query, marketplace, count_reuse=False)
        except ServiceError as exc:
            return {}, [str(exc)]
        return {
            routing.CATALOG[method].label: r["data"],
            "数据声明": f"{self.name} · {r['fetched_at']} · 仅单项，不能推断市场总量",
        }, []

    async def keyword_pipeline(self, query, marketplace, progress=None):
        return await self._pack(routing.KEYWORD, query, marketplace, progress)

    async def asin_pipeline(self, asin, marketplace, progress=None):
        return await self._pack(routing.ASIN, asin, marketplace, progress)
