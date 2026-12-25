"""产品表现按授权版本、币种和日期保存。BI 查询复用聚合层，全程不打开 API 数据仓。"""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import json
import sqlite3
import time
import zlib

from app.core.errors import ServiceError
from app.services.bi import query, sync as bi_sync, warehouse as bi_store
from app.services.warehouse import policy, store
from . import cache, member, performance_grid, routing, shop_reports, site_browser
from .web_query import ReadUnavailable

SCOPE = "performance"
METHOD = "web_product_performance"
LX = routing.LX
TTL = 90 * policy.DAY


def days(start, end):
    current, last = date.fromisoformat(start), date.fromisoformat(end)
    while current <= last:
        yield current.isoformat()
        if current == last:
            break
        current += timedelta(days=1)


def requested(value):
    try:
        start, end, compare = value.split("/")
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        if not (0 <= (b - a).days <= 365 and compare in ("0", "1") and a.isoformat() == start and b.isoformat() == end):
            raise ValueError
        if compare == "1":
            start, _ = query.prev_range(start, end)
        return list(days(start, end))
    except (ValueError, OverflowError):
        raise ServiceError(422, "请选择有效的产品表现日期") from None


def snapshot(revision, currency):
    shop_reports.check_grant(revision)
    result = {}
    for key, args, payload, stamp in store.gateway_rows(LX + "#gateway", METHOD, time.time() - TTL):
        if not isinstance(args, dict) or args.get("revision") != revision or args.get("site") != currency:
            continue
        day = args.get("query")
        try:
            if (
                date.fromisoformat(day).isoformat() != day
                or key != cache.address(LX, revision, METHOD, day, currency)[0]
            ):
                continue
            rows = payload["rows"]
            if (
                payload["channel"] != "daily-xlsx"
                or not isinstance(rows, list)
                or (not rows and payload.get("verified_empty") is not True)
                or (rows and payload.get("verified_empty"))
                or not all(r["day"] == day and r["shop"] and r["asin"] and r["country"] for r in rows)
            ):
                continue
            result[day] = (rows, stamp)
        except (KeyError, ValueError, TypeError):
            continue
    shop_reports.check_grant(revision)
    return result


def missing(revision, value, force):
    requested_days = requested(value)
    if force:
        return requested_days
    saved = snapshot(revision, bi_sync.currency())
    return [day for day in requested_days if day not in saved or saved[day][1] + policy.DAY <= time.time()]


def batch(conn, job, now):
    """按需与定时只排日期，领取时从最近一天向前连续取最多 30 天。"""
    rev = job["rev"]
    if job["enabled"] and job["due"] <= now:
        end = datetime.fromtimestamp(now, ZoneInfo(job["zone"])).date() - timedelta(days=1)
        queue(conn, rev, list(days((end - timedelta(days=6)).isoformat(), end.isoformat())))
    pending = conn.execute("SELECT day FROM web_bi_days WHERE rev=? ORDER BY day DESC LIMIT 30", (rev,)).fetchall()
    if not pending:
        return
    end = start = date.fromisoformat(pending[0][0])
    for row in pending[1:]:
        day = date.fromisoformat(row[0])
        if day != start - timedelta(days=1):
            break
        start = day
    job["dates"] = (start.isoformat(), end.isoformat())


def queue(conn, rev, dates):
    conn.executemany("INSERT OR IGNORE INTO web_bi_days(rev,day) VALUES(?,?)", [(rev, day) for day in dates])


def save(revision, currency, start, end, rows, *, verified_export=False):
    groups = {d: [] for d in days(start, end)}
    for row in rows:
        if row["day"] not in groups:
            raise ServiceError(409, "领星产品表现日期超出所选范围，保留上次记录")
        groups[row["day"]].append(row)
    if not any(groups.values()) or (not verified_export and not all(groups.values())):
        raise ServiceError(409, "当期没有可核对的领星产品表现，保留上次记录")
    writes = []
    for d, group in groups.items():
        payload = {"rows": group, "channel": "daily-xlsx"}
        if not group:
            # 仅完整核对过的导出可确认无活动日。无标记的空缓存仍需补采。
            payload["verified_empty"] = True
        writes.append((*cache.address(LX, revision, METHOD, d, currency), payload))
    shop_reports.check_grant(revision)
    store.put_many(writes, TTL)
    store.count(LX, hit=False)
    shop_reports.check_grant(revision)


async def sync(revision, dates, progress):
    grant = shop_reports.check_grant(revision)
    currency = bi_sync.currency()
    start, end = dates

    def read(session, check):
        saved = json.loads(session)
        try:
            with site_browser.window(LX, storage=saved["storage"], report_download=True) as page:
                rows = performance_grid.read_pages(page, start, end, currency, check, progress)
                check()
                saved["storage"] = site_browser.capture_session("lingxing", page)
                return rows, json.dumps(saved, ensure_ascii=False)
        except ReadUnavailable:
            raise
        except Exception as exc:
            raise ReadUnavailable(409, "领星产品表现未能完整读取，已保留原报表和登录状态", type(exc).__name__) from None

    rows = await member.listing_page(grant, read, timeout=member.REPORT_TIMEOUT)
    progress(3, 3)
    save(revision, currency, start, end, rows, verified_export=True)
    return {"imported": len(rows)}


def stores_for(saved, currency):
    stores = {}
    for rows, _ in saved.values():
        for row in rows:
            name = row["shop"]
            if name not in stores:
                stores[name] = {
                    "name": name,
                    "country": row["country"],
                    "currency": currency,
                    "sid": -1 - zlib.crc32(name.encode()),
                }
    if len({s["sid"] for s in stores.values()}) != len(stores):
        raise ServiceError(409, "店铺标识重复，请检查店铺")
    return stores


def status(revision):
    currency = bi_sync.currency()
    saved = snapshot(revision, currency)
    stores = list(stores_for(saved, currency).values())
    stamps = [v[1] for v in saved.values()]
    coverage = {
        "currency": currency,
        "last_error": None,
        "rows": sum(len(v[0]) for v in saved.values()),
        "stores": [
            {"sid": s["sid"], "first": min(saved), "last": max(saved), "days": len(saved), "synced_at": max(stamps)}
            for s in stores
        ],
    }
    return {
        "source": "web",
        "currency": currency,
        "coverage": coverage,
        "stores": stores,
        "fetched": max(stamps, default=0),
        "dates": sorted(saved),
    }


class View:
    def __init__(self, conn, saved, currency, start, end):
        self.currency = currency
        self.db = conn
        self.dates = set(saved)
        stores = stores_for(saved, currency)
        self._stores = {s["sid"]: s for s in stores.values()}
        columns = [
            "day",
            "sid",
            "asin",
            "parent_asin",
            "item_name",
            "image",
            "currency",
            *bi_store.SUM_METRICS,
            *bi_store.POINT_METRICS,
        ]
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE bi_asin_daily (" + ",".join(columns) + ", PRIMARY KEY(day,sid,asin))")
        conn.execute("CREATE TABLE bi_sync_days(day,sid,currency,status)")
        first, _ = query.prev_range(start, end)
        for day, (rows, _) in saved.items():
            if not first <= day <= end:
                continue
            # 网页已经选中全部店铺，所有页通过核对后，未发生业务的店铺也算当日已同步。
            conn.executemany(
                "INSERT INTO bi_sync_days VALUES(?,?,?,'ok')", [(day, sid, currency) for sid in self._stores]
            )
            conn.executemany(
                "INSERT INTO bi_asin_daily VALUES(" + ",".join("?" for _ in columns) + ")",
                [
                    (
                        day,
                        stores[r["shop"]]["sid"],
                        r["asin"],
                        r.get("parent_asin", ""),
                        r.get("item_name", ""),
                        "",
                        currency,
                        *(r.get(k) for k in columns[7:]),
                    )
                    for r in rows
                ],
            )

    def complete(self, start, end):
        return all(d in self.dates for d in days(start, end))

    def stores(self):
        return self._stores

    def query(self, sql, params):
        return self.db.execute(sql, params).fetchall()


@contextmanager
def source(mode, revision, start, end):
    if mode == "api":
        if revision:
            raise ServiceError(422, "API 数据不能携带网页授权版本")
        yield
        return
    currency = bi_sync.currency()
    saved = snapshot(revision, currency)
    with closing(sqlite3.connect(":memory:")) as conn:
        with query.use_view(View(conn, saved, currency, start, end)):
            yield
    shop_reports.check_grant(revision)
