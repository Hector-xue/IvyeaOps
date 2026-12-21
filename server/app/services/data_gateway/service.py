"""统一按需网关。缓存和并发请求均按实际源、配置版本、方法、站点和对象隔离。"""

from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy, store
from . import cache, member, providers, routing

_inflight = {}


def catalog():
    days = cache.schedule()
    return {
        "capabilities": [
            {"key": key, "kind": v.kind, "label": v.label, "definition": v.definition, "days": days[key]}
            for key, v in routing.CATALOG.items()
        ],
        "sources": [
            {
                "id": key,
                "name": cfg["name"],
                "capabilities": [k for k, v in routing.CATALOG.items() if v.method in cfg["caps"]],
            }
            for key, cfg in providers.registry().items()
        ],
        "enabled": warehouse.enabled(),
    }


def overview():
    data = member.overview()
    stats = {s["source"]: s for s in store.stats()}
    for row in data["channels"]:
        usage = stats.get(row["source"], {})
        row["reused"] = usage.get("hits", 0)
        row["saved"] = usage.get("saved", 0)
    return data


def _metric(v):
    if isinstance(v, str) and re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.0+)?", v.strip()):
        v = float(v.strip().replace(",", ""))
    if type(v) not in {int, float} or not 0 <= v <= 10**12 or not math.isfinite(v) or v != int(v):
        raise ServiceError(422, "来源没有返回可核实的该项指标，未将空值当作零")
    return int(v)


def project(name, data):
    if name == "monthly_sales":
        return {"asin": data["asin"], "monthly_sales": _metric(data.get("est_sales"))}
    if name == "search_volume":
        detail = data.get("detail")
        if isinstance(detail, dict):
            for field in ("monthly_search_volume", "月搜索量", "searchVolume", "search_volume"):
                if detail.get(field) is not None:
                    return {"keyword": data["keyword"], "search_volume": _metric(detail[field])}
        raise ServiceError(422, "来源没有返回月搜索量")
    return data


def _points(source, method):
    # 只对与 Sorftime 有明确等价的单次查询给保守估算。实际账单取决于选用的接口。
    if source not in {"sorftime", *routing.WEB}:
        return 0
    return 1 if method in {routing.ASIN, routing.KEYWORD} else 0


async def _load(addr, source, cfg, method, query, site, actor):
    try:
        result = await providers.load(source, cfg, method, query, site, actor)
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(502, "数据来源暂时不可用，请核对连接或查询对象。未改用其他来源") from None
    now = time.time()
    if not result["warnings"]:
        cache.remember(addr, result, now)
    return result, now


async def lookup(name, *, asin="", keyword="", site="US", source="auto", actor="", cache_only=False):
    query, site = routing.normalize(name, asin, keyword, site)
    spec = routing.CATALOG[name]
    source = source.lower().strip()
    if source in routing.WEB and not cache_only and not actor:
        raise ServiceError(403, "网页查询需由工作台明确发起")
    configs = providers.registry(source)
    days = cache.schedule()[name]
    hits, addresses = {}, {}
    for key, cfg in configs.items():
        if spec.method not in cfg["caps"]:
            continue
        addr = cache.address(key, cfg["rev"], spec.method, query, site)
        addresses[key] = addr
        stored = cache.get(addr, days * policy.DAY)
        if stored:
            try:
                project(name, stored[0]["data"])
            except ServiceError:
                if source == "auto":
                    continue
                raise
            hits[key] = stored
    chosen = routing.choose(spec.method, source, {k: v["caps"] for k, v in configs.items()}, hits)
    cfg, addr = configs[chosen], addresses[chosen]
    cached = chosen in hits
    joined = False
    if cached:
        payload, stamp = hits[chosen]
    else:
        if cache_only:
            raise ServiceError(404, "数据仓里没有有效的查询结果。请在系统配置的市场数据页按需取数")
        key = (asyncio.get_running_loop(), addr[0])
        task = _inflight.get(key)
        if task is None:
            task = asyncio.create_task(_load(addr, chosen, cfg, spec.method, query, site, actor))
            _inflight[key] = task
            task.add_done_callback(lambda done: _inflight.pop(key, None))
        else:
            joined = True
        payload, stamp = await asyncio.shield(task)
    if chosen in routing.WEB and member.permission(chosen)["rev"] != cfg["rev"]:
        raise ServiceError(409, "通道授权已变化，请重新查询")
    data = project(name, payload["data"])
    saved = _points(chosen, spec.method) if cached or joined else 0
    if cached or joined:
        cache.hit(chosen, saved)
    return {
        "source": chosen,
        "source_name": cfg["name"],
        "channel": payload["channel"],
        "capability": name,
        "site": site,
        "query": query,
        "definition": spec.definition,
        "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
        "ttl_days": days,
        "cached": cached,
        "coalesced": joined,
        "saved": saved,
        "warnings": payload["warnings"],
        "mapping_revision": payload.get("revision"),
        "data": data,
    }
