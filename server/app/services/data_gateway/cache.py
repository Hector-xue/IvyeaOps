"""网关与原始工具共用数据仓、月度统计和总开关，保留来源的最近每日观测。"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy, store
from .routing import CATALOG, KEYWORD, WEB

logger = logging.getLogger(__name__)


def _days():
    return {k: v.days for k, v in CATALOG.items()}


def schedule():
    defaults = _days()
    return {**defaults, **{k: v for k, v in store.gateway_ttls().items() if k in defaults}}


def update(days):
    if set(days) - CATALOG.keys() or not all(type(v) is int and 1 <= v <= 90 for v in days.values()):
        raise ServiceError(422, "有效期必须为 1 至 90 天的整数")
    store.set_gateway_ttls(days)
    return schedule()


def address(source, revision, method, query, site, shop=""):
    if source in WEB and method == KEYWORD:
        query = query.casefold()  # 看板保存小写关键词，匹配规则与本机浏览器相同。
    params = {"query": query, "site": site, "revision": revision}
    if shop:
        params["shop"] = shop
    ns = source + "#gateway"
    return policy.key(ns, method, params), ns, method, policy.canonical(params)


def get(addr, ttl):
    if not warehouse.enabled():
        return None
    try:
        row = store.get(addr[0])
        if row and policy.fresh(row[1], ttl, time.time()):
            return row[0], row[1]
    except Exception:
        logger.warning("数据仓暂时无法读取", exc_info=True)
    return None


def remember(addr, payload, fetched, *, related=(), verify_previous=None):
    """同一次读取的正文和附属索引一起存储，只登记一次网站访问。"""
    if not warehouse.enabled():
        return False
    try:
        key, ns, method, args = addr
        date = datetime.fromtimestamp(fetched, timezone.utc).date().isoformat()
        store.put_many([(key, ns, method, args, payload), *related], 90 * policy.DAY,
                       archive_day=date, fetched_at=fetched, verify_previous=verify_previous)
    except ServiceError:
        raise
    except Exception:
        logger.warning("未能写入数据仓，本次取数仍然有效", exc_info=True)
        return False
    try:
        store.count(ns.split("#")[0], hit=False)
    except Exception:
        logger.warning("未能登记数据仓统计", exc_info=True)
    return True


def hit(source, points):
    try:
        store.count(source, hit=True, saved=points)
    except Exception:
        logger.warning("未能登记数据仓统计", exc_info=True)
