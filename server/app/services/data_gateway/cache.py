"""网关与原始工具共用数据仓、月度统计和总开关，保留来源的最近每日观测。"""

from __future__ import annotations

from contextlib import closing
import json
import logging
import sqlite3
import time
import zlib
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


def history_view(cfg):
    """只有绑定本机存档的管理员 GET 可以查看超出原缓存时效的记录。"""
    from . import local_history
    return bool(cfg and cfg.get("history_reason") and local_history.bound_view())


def saved_lingxing(revision, method, *, key="", site=""):
    """登录暂停时只读当前分区。无库不建库，不登记命中，也不启动在线读取。"""
    from . import member, routing

    cfg = member.history_permission()
    if (not history_view(cfg) or not warehouse.enabled() or cfg["enabled"] or not revision or cfg["rev"] != revision
            or method not in (routing.SHOP, "web_shop_report", "web_product_performance")):
        raise ServiceError(409, "领星历史授权已变化，请刷新后再试")
    path = store.db_path()
    days = CATALOG[routing.SHOP].days
    if not path.is_file():
        return days, []
    source = routing.LX + "#gateway"
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if method == routing.SHOP and "gateway_ttls" in tables:
            record = db.execute("SELECT days FROM gateway_ttls WHERE capability=?", (method,)).fetchone()
            if record:
                days = record[0]
        if "entries" not in tables:
            return days, []
        where = "source=? AND tool=?" + (" AND k=?" if key else "")
        args = (source, method, key) if key else (source, method)
        sql = "SELECT k,args,body,fetched_at FROM entries WHERE " + where
        # 旧短期缓存被清理后，每个业务键只投影最后一份已保留观测。绝不跨账号回退。
        if "gateway_history" in tables and method != "web_product_performance":
            sql += """ UNION ALL SELECT h.k,h.args,h.body,h.fetched_at FROM gateway_history h
                        JOIN (SELECT k,max(day) day FROM gateway_history WHERE """ + where + """
                              GROUP BY k) last USING(k,day)
                        WHERE NOT EXISTS (SELECT 1 FROM entries e WHERE e.k=h.k)
                        AND h.source=? AND h.tool=?"""
            args += (*args, source, method)
        rows = []
        now = time.time()
        for k, meta, body, stamp in db.execute(sql + " ORDER BY fetched_at DESC,k", args):
            try:
                info = json.loads(meta)
                if (not isinstance(info, dict) or info.get("revision") != revision
                        or (site and info.get("site") != site) or policy.key(source, method, info) != k
                        or not 0 < stamp <= now):
                    continue
                rows.append((k, info, json.loads(zlib.decompress(body)), stamp))
            except (TypeError, ValueError, zlib.error):
                continue
    return days, rows


def saved_sprite(address, revision, *, series=False):
    """只回读当前账号的已存观测。按键、来源和原始参数核对，过期数据不参与在线命中。"""
    from . import local_history, routing, state

    key, ns, method, args = address
    if (not local_history.sprite_bound(revision) or not warehouse.enabled() or ns != state.SPRITE + "#gateway"
            or method not in {routing.ASIN, routing.KEYWORD, "market_category_bsr_v2", "market_title_exact_v2"}
            or json.loads(args).get("revision") != revision):
        raise ServiceError(409, "卖家精灵历史授权已变化，请刷新后再试")
    path = store.db_path()
    if not path.is_file():
        return []
    now = time.time()
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        queries = [f"SELECT body,fetched_at FROM {table} WHERE k=? AND source=? AND tool=? AND args=?"
                   for table in ("gateway_history", "entries") if table in tables]
        if not queries:
            return []
        sql = "SELECT body,fetched_at FROM (" + " UNION ALL ".join(queries) + ") WHERE fetched_at>? AND fetched_at<=?"
        sql += " ORDER BY fetched_at" if series else " ORDER BY fetched_at DESC LIMIT 1"
        rows = []
        params = address * len(queries) + (now - 365 * policy.DAY if series else 0, now)
        for blob, stamp in db.execute(sql, params):
            if rows and stamp == rows[-1][1]:
                continue
            try:
                payload = json.loads(zlib.decompress(blob))
            except (TypeError, ValueError, zlib.error):
                continue
            if isinstance(payload, dict):
                rows.append((payload, stamp))
        return rows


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
