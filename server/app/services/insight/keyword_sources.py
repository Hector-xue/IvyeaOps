"""关键词策略的数据源：协议 + 注册表。各家适配器在 keyword_source_<家>.py。

关键词策略只认 ``KeywordSession`` 这几个动作，不知道背后是哪家 —— 换数据源 = 加一个适配器、登记一行。
一家要当**主数据源**，得把这几样都给全（缺一样，策略就少一块依据）：

    product(asin)        {"detail": {title, brand, price, review_count, star_rating},
                          "content": {title, description（五点 / 描述，换行分隔）, property / feature（可选）},
                          "customers_say": {"details": [{keyword, mention, positive, negative, content}]},
                          "category": "类目路径", "errors": {detail, content, customers_say}}
    own_terms(asin)      {"terms": [metrics.traffic_rows 那套字段], "core": [{keyword, search_volume, kind}], "error"}
    keyword(kw)          {"metrics": {search_volume（月）, bid（站点币种）, click_conversion（%）} | None,
                          "extends": [metrics.extend_rows 那套], "serp": [metrics.search_rows 那套],
                          "errors": (指标, 拓展, 首页), "empty": bool}
    rival_terms(asins)   {asin: [traffic_rows 那套]}
    extends(seeds)       [extend_rows 那套]

数据源没有的字段给 None（「—」），不编。适配器返回统一字段，不把某一家的字段名漏到策略里。
源本身还要给：id、label（报告里的名字）、unit（花费单位：点 / 次额度 / 积分）、ready()、estimate()、open()。

登记的三家：Sorftime（API Key）、Helium 10（官方 MCP，登录授权）、西柚（MCP Token）。后两家是用户在
「数据源」里接入的 MCP —— 按端点域名认，不按用户起的名字认。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from app.services.insight.keyword_source_helium10 import Helium10Source
from app.services.insight.keyword_source_sorftime import SorftimeSource
from app.services.insight.keyword_source_xiyou import XiyouSource
from app.services.insight.keyword_source_warehouse import WarehouseSource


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
    unit: str
    host: str        # 主数据源本身是哪个 MCP 端点（Sorftime 走自己的 Key，空）
    # 深度分析的可选能力（会话上多出来的方法）：keyword_trend(kw) → {series: [(YYYY-MM, 月搜索量)], error}；
    # asin_daily(asin) → {metric, series, organic, ad, prices, bsr, errors, error}。没有的能力页面上把那项分析灰掉。
    CAPS: frozenset

    def ready(self) -> Tuple[bool, str]: ...
    def estimate(self, mode: str, rivals: int, seeds: int) -> int: ...
    def estimate_asin(self, products: int, terms: int) -> int: ...      # 只按 ASIN 取数（深度分析）
    def open(self, on_spent: Optional[Callable[[int], None]] = None) -> Any: ...   # async context → KeywordSession


# ── 注册表 ──────────────────────────────────────────────────────────────────

SOURCES: Dict[str, KeywordSource] = {s.id: s for s in (SorftimeSource(), Helium10Source(), XiyouSource(), WarehouseSource())}
DEFAULT = "sorftime"


def get(source_id: str) -> KeywordSource:
    src = SOURCES.get(source_id or DEFAULT)
    if src is None:
        raise ValueError(f"关键词策略不支持数据源「{source_id}」：主数据源要能反查 ASIN 流量词、给词的搜索量和出价，"
                         f"可选 {'、'.join(s.label for s in SOURCES.values())}")
    return src


def default_ready() -> str:
    """「全部已接的」时谁出报告：默认那家配好了就是它，否则按登记顺序第一家配好的（都没配好仍回默认，让就绪检查去报缺什么）。"""
    if SOURCES[DEFAULT].ready()[0]:
        return DEFAULT
    return next((s.id for s in SOURCES.values() if not getattr(s, "explicit_only", False) and s.ready()[0]), DEFAULT)


def with_cap(cap: str) -> List[str]:
    """会某项深度分析能力的数据源（按登记顺序）。"""
    return [s.id for s in SOURCES.values() if cap in s.CAPS]


def options() -> List[Dict[str, Any]]:
    """页面上「主数据源」的选项。"""
    out = []
    for s in SOURCES.values():
        ok, why = s.ready()
        out.append({"id": s.id, "label": s.label, "ready": ok, "note": why, "unit": s.unit})
    return out
