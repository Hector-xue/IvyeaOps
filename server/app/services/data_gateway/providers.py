"""能力适配器。保留既有监控卡片的字段名，缺字段不猜值。"""

from __future__ import annotations

import asyncio

from app.services import (
    asin_pulse_service,
    custom_source_provider,
    custom_source_registry,
    sellersprite_service as seller,
    sorftime_service as sorftime,
)
from app.services.selection import source_helium10 as h10
from app.services.warehouse import policy
from app.core.errors import ServiceError
from . import member, shop
from .routing import ASIN, KEYWORD, SOURCES, NAMES, WEB, BRIDGE, LX, SHOP


def registry(source="auto"):
    if source == "stored":
        available = registry("auto")
        for key in [*member.configured(), LX, BRIDGE]:
            try:
                available.update(registry(key))
            except ServiceError:
                continue  # 未授权来源连同旧版本缓存一起隐藏。
        return available
    available = {}
    for key, configured in (
        ("sorftime", sorftime.api_key),
        ("sellersprite", seller._key),
        ("helium10", h10.configured),
    ):
        if source not in {"auto", key}:
            continue
        try:
            if configured():
                available[key] = {"caps": SOURCES[key], "name": NAMES[key], "rev": "v1"}
        except Exception:
            continue
    if source == "auto" or source.startswith("custom:"):
        for cfg in custom_source_registry.list_all(redact=False):
            key = custom_source_registry.full_id(cfg["id"])
            if source not in {"auto", key} or not cfg.get("enabled", True):
                continue
            provider = custom_source_provider.CustomProvider(cfg)
            caps = {k for k in custom_source_registry.CAPABILITIES if provider.has(k)}
            if caps:
                available[key] = {
                    "caps": caps,
                    "name": provider.name,
                    "rev": policy.key(key, "spec", cfg),
                    "provider": provider,
                }
    if source in WEB or source == LX:
        grant = member.permission(source)
        available[source] = {
            "caps": SOURCES[source],
            "name": member.ALL[source],
            "rev": grant["rev"],
            "grant": grant,
        }
    if source == BRIDGE and (rev := shop.revision()):
        available[source] = {"caps": SOURCES[source], "name": shop.LABEL, "rev": rev}
    return available


def card(source, method, query, site, values):
    base = {"marketplace": site, "data_source": source}
    if method == ASIN:
        return {
            **base,
            "asin": query,
            "error": None,
            **dict.fromkeys(asin_pulse_service.SNAPSHOT_FIELDS),
            **values,
        }
    n = values.get("monthly_search_volume")
    return {
        **base,
        "keyword": query,
        "detail": {"keyword": query, "月搜索量": n, "searchVolume": n, "provider": source, **values},
        "detail_error": None,
        "trend": None,
        "trend_error": None,
    }


async def _h10(method, query, site):
    async with h10.Helium10Selection.session() as provider:
        if method == ASIN:
            rows, err = await provider._products({"identifiers": [query]}, site, 1)
            row = next((r for r in rows if r["asin"] == query), {})
            if err or not row:
                raise ServiceError(502, "Helium 10 未返回匹配的商品")
            values = {k: row.get(k) for k in ("title", "brand", "image", "price", "rating", "variations")}
            values.update(review_count=row.get("reviews"), est_sales=row.get("child_units"))
            return card("helium10", method, query, site, values)
        detail, trend, _ = await provider.keyword(query, site)
        if not detail:
            raise ServiceError(502, "Helium 10 未返回匹配的关键词")
        result = card(
            "helium10",
            method,
            query,
            site,
            {"monthly_search_volume": detail.get("search_volume"), "recommended_cpc_bid": detail.get("cpc")},
        )
        result["trend"] = {
            "data": [{"day": d, "value": v, "searchVolume": v} for d, v in trend],
            "provider": "helium10",
        }
        return result


async def _sorftime_keyword(query, site):
    async with sorftime._make_client() as client:
        args = {"keyword": query, "keyword_support_site": site}
        (_, detail, err), (_, trend, te) = await asyncio.gather(
            sorftime._safe_call(client, "keyword_detail", args, 1),
            sorftime._safe_call(client, "keyword_trend", args, 2),
        )
    return {
        "keyword": query,
        "marketplace": site,
        "data_source": "sorftime",
        "detail": detail,
        "detail_error": err,
        "trend": trend,
        "trend_error": te,
    }


async def _progress(*_):
    pass


async def load(source, cfg, method, query, site, actor):
    """仅调用登记表的方法名。REST 端点模板和映射只能由管理员在原配置页登记。"""
    errors = []
    meta = {"channel": "api"}
    if method == SHOP:
        store = cfg["shop"]
        if source == LX:
            response = await member.fetch(source, cfg["grant"], "asin", query, site, actor, store)
            values = response.pop("values")
            meta.update(response)
        elif source == BRIDGE:
            values = await shop.fetch(cfg["rev"], store, site, query)
            meta["channel"] = "rest"
        else:
            raise ServiceError(409, "店铺商品只支持已授权的领星网页或自建 API")
        data = {"asin": query, "site": site, "shop": store, **values}
    elif source in WEB:
        response = await member.fetch(
            source, cfg["grant"], "asin" if method == ASIN else "keyword", query, site, actor
        )
        data = card(source, method, query, site, response.pop("values"))
        meta.update(response)
    elif source == "helium10":
        data = await _h10(method, query, site)
    elif source == "sorftime" and method == ASIN:
        data = await asin_pulse_service.fetch_asin_pulse(query, site)
    elif source == "sorftime" and method == KEYWORD:
        data = await _sorftime_keyword(query, site)
    else:
        provider = cfg.get("provider") or (seller if source == "sellersprite" else sorftime)
        fn = getattr(provider, method)
        if method in {"keyword_pipeline", "asin_pipeline"}:
            data, errors = await fn(query, site, _progress)
        else:
            data = await fn(query, site)
            if isinstance(data, tuple):
                data, err = data
                errors = [err] if err else []
    if method in (ASIN, KEYWORD):
        if (
            not isinstance(data, dict)
            or data.get("error")
            or data.get("detail_error")
            or (method == KEYWORD and not data.get("detail"))
        ):
            raise ServiceError(502, f"{cfg['name']} 未返回匹配数据，请核对来源授权和查询对象")
        data["data_source"] = source
        if method == ASIN and source == "sellersprite":
            points = (data.get("raw_report") or {}).get("salesTrendPoints") or []
            if points and isinstance(points[-1], dict):
                data["est_sales"] = points[-1].get("childUnitSales")
    if data is None or data == [] or data == {} or (isinstance(data, dict) and data.get("error")):
        raise ServiceError(502, f"{cfg['name']} 没有可用数据")
    return {"data": data, **meta, "warnings": ["部分步骤未返回有效数据"] if errors else []}
