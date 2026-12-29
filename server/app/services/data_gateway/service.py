"""统一按需网关。缓存和并发请求均按实际源、配置版本、方法、站点和对象隔离。"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy, store
from . import cache, member, providers, routing, shop as store_item, sprite_fields

_inflight = {}


def catalog():
    days = cache.schedule()
    configs = providers.registry("stored")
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
            for key, cfg in configs.items() if key not in member.ALL
        ],
        "enabled": warehouse.enabled(),
        "recent": _recent(configs, days) if warehouse.enabled() else [],
    }


def _recent(configs, days):
    rows = []
    listed = set()
    now = time.time()
    for ns, method, raw, stamp in store.gateway_index():
        source = ns.removesuffix("#gateway")
        cfg = configs.get(source)
        if not cfg or method not in cfg["caps"] or method not in days:
            continue
        try:
            args = json.loads(raw)
            if not isinstance(args, dict) or args.get("revision") != cfg["rev"]:
                continue
            if method == routing.SHOP:
                store_item.validate(args.get("shop"))
                # 一次列表同步只占一个最近记录位置，避免挤走正在看的市场查询。
                if (source, stamp) in listed:
                    continue
                listed.add((source, stamp))
            # 一张卡可能还有更长有效期的细分指标。此处标注的是整张卡的时间。
            rows.append({
                "source": source, "name": cfg["name"], "site": args["site"], "query": args["query"],
                "capability": method, "shop": args.get("shop", ""),
                "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                "fresh": policy.fresh(stamp, days[method] * policy.DAY, now),
            })
        except (ServiceError, ValueError, TypeError, KeyError):
            continue
        if len(rows) >= 12:
            break
    return rows


def overview():
    data = member.overview()
    data["bridge"] = store_item.status()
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


def _sorftime_detail(data, query):
    detail = providers.sorftime.unwrap(data.get("detail"))
    if isinstance(detail, dict) and "keyword" in detail:
        term = detail["keyword"]
        if not isinstance(term, str) or not isinstance(query, str) or term.strip().casefold() != query.strip().casefold():
            raise ServiceError(422, "来源返回的关键词与查询不符")
    return detail


def project(name, data):
    if name == routing.KEYWORD and data.get("data_source") == "sorftime":
        _sorftime_detail(data, data.get("keyword"))
    if name == routing.SHOP and "skus" in data:
        raise ServiceError(409, "这个 ASIN 在该店铺有多个 MSKU，请在「我的店铺」按商家 SKU 查看")
    if name == "monthly_sales":
        if data.get("data_source") == "web:sellersprite":
            keys = {"brand", "price", "title", "bsr", "review_count", "rating", *sprite_fields.EXTRA["asin"]}
            out = {"asin": data["asin"], **{k: v for k, v in data.items() if k in keys and v is not None}}
            if data.get("est_sales") is not None:
                out["monthly_sales"] = _metric(data["est_sales"])
            elif data.get("est_sales_min") is not None:
                out["monthly_sales_min"] = _metric(data["est_sales_min"])
            elif "parent_units_30d" not in out:
                raise ServiceError(422, "卖家精灵未显示可核实的销量，已保留商品详情")
            return out
        return {"asin": data["asin"], "monthly_sales": _metric(data.get("est_sales"))}
    if name == "search_volume":
        detail = data.get("detail")
        if data.get("data_source") == "sorftime":
            detail = _sorftime_detail(data, data.get("keyword"))
        if isinstance(detail, dict):
            for field in ("monthly_search_volume", "月搜索量", "searchVolume", "search_volume"):
                if detail.get(field) is not None:
                    extras = {k: v for k, v in detail.items() if k in sprite_fields.EXTRA["keyword"]} if data.get("data_source") == "web:sellersprite" else {}
                    return {"keyword": data["keyword"], "search_volume": _metric(detail[field]), **extras}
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
    _check_grant(source, cfg)
    if source == "sorftime" and method == routing.KEYWORD:
        _sorftime_detail(result["data"], query)
    saved = not result["warnings"] and cache.remember(addr, result, now)
    return result, now, saved


def _check_grant(source, cfg):
    if source == "helium10" and providers.h10_revision() != cfg["rev"]:
        raise ServiceError(409, "账号授权已变化，请重新查询")
    if source.startswith("custom:") and (cfg["provider"].cfg.get("auth") or {}).get("mode") == "oauth":
        if providers.registry(source).get(source, {}).get("rev") != cfg["rev"]:
            raise ServiceError(409, "账号授权已变化，请重新查询")
    if source in member.ALL and member.permission(source)["rev"] != cfg["rev"]:
        raise ServiceError(409, "通道授权已变化，请重新查询")
    if source == routing.BRIDGE and store_item.revision() != cfg["rev"]:
        raise ServiceError(409, "自建接口已变更，结果已丢弃")


async def lookup(name, *, asin="", keyword="", site="US", source="auto", actor="", cache_only=False,
                 shop="", workbench=False, count_reuse=True, revision=None, force=False):
    query, site = routing.normalize(name, asin, keyword, site)
    spec = routing.CATALOG[name]
    source = source.lower().strip()
    if source == "stored":
        cache_only = True
    if force and (cache_only or source not in routing.WEB | {routing.LX} or not actor):
        raise ServiceError(422, "刷新需要明确选择已授权的网页账号")
    if name == routing.SHOP:
        if source not in routing.PRIVATE | {"stored"}:
            raise ServiceError(422, "请明确选择领星网页、领星自建 API 或只查仓内")
        store_item.validate(shop)
    elif shop or source in routing.PRIVATE:
        raise ServiceError(422, "店铺查询与市场数据分开，请选择领星店铺商品")
    if source in routing.WEB | routing.PRIVATE and not cache_only and not actor:
        raise ServiceError(403, "网页或店铺查询需由工作台明确发起")
    if workbench and (source not in routing.WEB or not warehouse.enabled()):
        raise ServiceError(409, "请先开启本机数据仓并选择已授权的市场网页")
    configs = providers.registry(source)
    if revision is not None and (source not in {routing.LX, member.SPRITE} or configs.get(source, {}).get("rev") != revision
                                 or not warehouse.enabled()):
        raise ServiceError(409, "本机数据仓或网页账号已变化，请刷新后再试")
    days = cache.schedule()[name]
    hits, addresses = {}, {}
    for key, cfg in configs.items():
        if spec.method not in cfg["caps"]:
            continue
        addr = cache.address(key, cfg["rev"], spec.method, query, site, shop)
        addresses[key] = addr
        stored = None if force else cache.get(addr, days * policy.DAY)
        if stored:
            try:
                if key == "sorftime" and spec.method == routing.KEYWORD:
                    _sorftime_detail(stored[0]["data"], query)
                project(name, stored[0]["data"])
            except ServiceError:
                if source in {"auto", "stored"} or (not cache_only and source in routing.WEB):
                    continue
                raise
            hits[key] = stored
    if source == "stored":
        if not hits:
            raise ServiceError(404, "数据仓里没有有效的查询结果。请选择已授权的来源按需查询，当前未联系任何网站或接口")
        chosen = max(hits, key=lambda key: hits[key][1])
    else:
        chosen = routing.choose(spec.method, source, {k: v["caps"] for k, v in configs.items()}, hits)
    cfg, addr = {**configs[chosen], "shop": shop}, addresses[chosen]
    cached = chosen in hits
    joined = False
    if cached:
        payload, stamp = hits[chosen]
        persisted = True
    else:
        if cache_only:
            raise ServiceError(404, "数据仓里没有有效的查询结果。请到「本机数据仓」选择来源按需取数")
        if workbench and not (cfg["grant"]["on_demand"] or member.direct(chosen, cfg["grant"])):
            raise ServiceError(403, "请在本机数据仓的「我的账号」允许看板和报告手动查单条")
        key = (asyncio.get_running_loop(), addr[0])
        task = _inflight.get(key)
        if task is None:
            task = asyncio.create_task(_load(addr, chosen, cfg, spec.method, query, site, actor))
            _inflight[key] = task
            task.add_done_callback(lambda done: _inflight.pop(key, None))
        else:
            joined = True
        payload, stamp, persisted = await asyncio.shield(task)
    _check_grant(chosen, cfg)
    data = project(name, payload["data"])
    reused = count_reuse and (cached or joined)
    saved = _points(chosen, spec.method) if reused else 0
    if reused:
        cache.hit(chosen, saved)
    return {
        "source": chosen,
        "source_name": cfg["name"],
        "channel": payload["channel"],
        "capability": name,
        "site": site,
        "query": query,
        "definition": ("近 30 天父体销量覆盖所有变体。子体购买量带加号时仅显示下限。" if name == "monthly_sales"
                       and "parent_units_30d" in data else "卖家精灵显示的近 30 天子体购买量下限"
                       if name == "monthly_sales" and "monthly_sales_min" in data and "parent_units_30d" not in data
                       else spec.definition),
        "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
        "ttl_days": days,
        "cached": cached,
        "persisted": persisted,
        "coalesced": joined,
        "saved": saved,
        "warnings": payload["warnings"],
        "mapping_revision": payload.get("revision"),
        "data": data,
    }
