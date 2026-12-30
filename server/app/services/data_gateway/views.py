"""现有看板、市场调研和打法推荐只读已核对的网页查询结果，不在后台唤醒电脑。"""

from __future__ import annotations

from app.core.errors import ServiceError
from app.services.custom_source_provider import CustomProvider
from . import cache, local_history, member, routing, service
from app.services.warehouse import policy


class Preview:
    """列表页只看本次授权的卡片，绝不把复用时间当作新抓取时间写回监控表。"""

    def __init__(self, source, method):
        self.source = source
        self.method = method
        self.revision = ""
        self.history = False
        try:
            self.revision = member.permission(source)["rev"]
            self.ttl = cache.schedule()[method] * policy.DAY
        except ServiceError:
            if source == member.SPRITE:
                with member._db() as db:
                    cfg = member._get(db, source)
                    if local_history.sprite_available(db, cfg):
                        self.revision = cfg["rev"]
                        self.history = True

    def verify(self):
        if self.history:
            # 同一次页面请求在响应前再验证授权、账号及工作台会话。
            if not local_history.sprite_bound(self.revision):
                raise ServiceError(409, "会员账号已变更，请刷新列表")
        elif self.revision and member.permission(self.source)["rev"] != self.revision:
            raise ServiceError(409, "会员账号已变更，请刷新列表")

    def read(self, query, site):
        if self.revision:
            address = cache.address(self.source, self.revision, self.method, query, site)
            if self.history:
                saved = cache.saved_sprite(address, self.revision)
                hit = saved[0] if saved else None
            else:
                hit = cache.get(address, self.ttl)
            if hit:
                self.verify()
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

    async def _read(self, method, query, marketplace, *, count_reuse=True, revision=None):
        field = routing.CATALOG[method].kind
        return await service.lookup(method, **{field: query}, site=marketplace, source=self.id,
                                    cache_only=True, count_reuse=count_reuse, revision=revision)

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
            grant = member.permission(self.id) if self.id == member.SPRITE else None
            # 页面在生成前已查过这条，报告内部再读一次不代表又省了一次取数。
            r = await self._read(method, query, marketplace, count_reuse=False,
                                 revision=grant["rev"] if grant else None)
        except ServiceError as exc:
            return {}, [str(exc)]
        pack = {routing.CATALOG[method].label:r["data"],
                "数据声明":f"{self.name} · {r['fetched_at']} · 仅单项，不能推断市场总量"}
        if grant:
            if member.permission(self.id)["rev"] != grant["rev"]:
                raise ServiceError(409, "账号已变化，请重试")
            if member.direct(self.id, grant):
                name="web_reverse" if method==routing.ASIN else "web_mining"
                addr=cache.address(self.id,grant["rev"],name,r["query"].casefold(),r["site"])
                hit=cache.get(addr,cache.schedule()[method]*policy.DAY)
                if hit:
                    data=hit[0]["data"]
                    rows=sorted(data["rows"],key=lambda item:-(item.get("search_volume") or 0))
                    pack["词表依据"]={"已入库":len(rows),"网页总数":data.get("total"),
                                    "取数时间戳":hit[1],"完整":data.get("complete"),
                                    "供报告核对的搜索量前列词":[{k:v[k] for k in ("keyword","search_volume","bid","organic","ad","purchases")
                                                   if v.get(k) is not None} for v in rows[:60]]}
                    pack["数据声明"]=f"{self.name} · {r['fetched_at']} · 商品或关键词卡片和网页词表样本，不能据此推断市场总量"
                if member.permission(self.id)["rev"]!=grant["rev"]:
                    raise ServiceError(409,"账号已变化，请重试")
        return pack, []

    async def keyword_pipeline(self, query, marketplace, progress=None):
        return await self._pack(routing.KEYWORD, query, marketplace, progress)

    async def asin_pipeline(self, asin, marketplace, progress=None):
        return await self._pack(routing.ASIN, asin, marketplace, progress)
