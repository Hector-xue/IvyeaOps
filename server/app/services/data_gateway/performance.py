"""产品表现按授权版本、币种和日期保存。BI 查询复用聚合层，全程不打开 API 数据仓。"""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import sqlite3
import time
import zlib

from app.core.errors import ServiceError
from app.services.bi import business_time, fx, precision, query, sync as bi_sync, values, warehouse as bi_store
from app.services.warehouse import policy, store
from . import accounts, cache, member, performance_grid, report_ledger, routing, shop_reports, site_browser, state
from .web_query import ReadUnavailable

SCOPE = "performance"
METHOD = "web_product_performance"
LX = routing.LX
TTL = 730 * policy.DAY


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


def _check_rows(rows, currency, day=None):
    """验证整批后才允许覆盖。旧日表也必须满足相同的店铺、日期和商品边界。"""
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) and row[k] and row[k].strip() == row[k]
            for k in ("shop", "country", "day", "asin")
        ):
            raise ServiceError(409, "产品表现归属信息缺失，请重新核对日表")
        shop, country = row["shop"], row["country"]
        key = (row["day"], shop, row["asin"].upper())
        if (day and day != row["day"]) or key in seen or ("-" in shop and shop.rsplit("-", 1)[1] != country):
            raise ServiceError(409, "产品表现店铺、站点或商品归属异常，保留上次记录")
        seen.add(key)
        try:
            if currency not in values.CURRENCIES or values.currency_code(row) not in ("", currency):
                raise ValueError("产品表现币种冲突，保留上次记录")
            if row.get("amount") is None:
                raise ValueError("产品表现销售额缺失，保留上次记录")
            for field in (*bi_store.SUM_METRICS, *bi_store.POINT_METRICS, "promotion_volume", "promotion_orders"):
                if field not in row or row[field] is None:
                    continue
                value = row[field]
                if type(value) not in (int, float):
                    raise ValueError(f"产品表现 {field} 并非有效数字，保留上次记录")
                values.number(value, field)
                if field == "buy_box_percentage" and value > 1:
                    raise ValueError("Buybox 比例超出有效范围")
        except ValueError as exc:
            raise ServiceError(409, str(exc)) from None


def snapshot(revision, currency):
    cfg = shop_reports.check_history(revision) or {}
    result = {}
    if cache.history_view(cfg):
        _, records = cache.saved_lingxing(revision, METHOD, site=currency)
    else:
        records = store.gateway_rows(LX + "#gateway", METHOD, 0, {"revision": revision, "site": currency})
    for key, args, payload, stamp in records:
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
            ):
                continue
            _check_rows(rows, currency, day)
            # 旧缓存的地址仅能证明请求币种，不能替代已复核的输出币种。
            if payload.get("currency_evidence") not in ("local", "verified_export"):
                continue
            if payload.get("currency") != currency:
                raise ServiceError(409, "报表币种与日表记录不符，请重新核对")
            result[day] = (rows, stamp)
        except (KeyError, ValueError, TypeError):
            continue
    if (shop_reports.check_history(revision) or {}).get("changed") != cfg.get("changed"):
        raise ServiceError(409, "领星网页授权已变化，请刷新后核对日表")
    return result


def missing(revision, value, force):
    requested_days = requested(value)
    if force:
        return requested_days
    saved = snapshot(revision, bi_sync.currency())
    stores = list(stores_for(saved, bi_sync.currency()).values())
    now = time.time()
    return [d for d in requested_days if d not in saved or
            business_time.needs_refresh(d, saved[d][1], stores, now)]


def batch(conn, job, now):
    """按需与定时只排日期，领取时从最近一天向前连续取最多 30 天。"""
    rev = job["rev"]
    if job["enabled"] and job["due"] <= now:
        # 计划时区只管什么时候触发，读取范围以店铺日结为准。首次无样本沿用用户所选时区。
        currency = bi_sync.currency()
        sites = list(stores_for(snapshot(rev, currency), currency).values())
        current = business_time.today(sites, now) if sites else datetime.fromtimestamp(now, ZoneInfo(job["zone"])).date()
        end = current - timedelta(days=1)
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


def save(revision, currency, start, end, rows, *, verified_export=False, grant=None):
    if grant is None:
        grant = shop_reports.check_grant(revision)
    groups = {d: [] for d in days(start, end)}
    _check_rows(rows, currency)
    for row in rows:
        if row["day"] not in groups:
            raise ServiceError(409, "领星产品表现日期超出所选范围，保留上次记录")
        groups[row["day"]].append(row)
    if not any(groups.values()) or (not verified_export and not all(groups.values())):
        raise ServiceError(409, "当期没有可核对的领星产品表现，保留上次记录")
    def verify(key, prior):
        d, group = by_key[key]
        old = {(r["shop"], r["asin"]): r for r in prior.get("rows", [])}
        if old and not group:
            raise ServiceError(409, f"产品表现 {d} 从非空变为空，已保留上次记录")
        if old.keys() - {(r["shop"], r["asin"]) for r in group}:
            raise ServiceError(409, f"产品表现 {d} 缺少已有商品，请核对范围，已保留上次记录")
        for row in group:
            previous = old.get((row["shop"], row["asin"]), {})
            for field in (*bi_store.SUM_METRICS, *bi_store.POINT_METRICS):
                if previous.get(field) is not None and row.get(field) is None:
                    raise ServiceError(409, f"产品表现 {d} 缺少 {field}，已保留上次记录")

    by_key = {}
    writes = []
    for d, group in groups.items():
        payload = {"rows": group, "channel": "daily-xlsx", "currency": currency,
                   "currency_evidence": "verified_export" if verified_export else "local"}
        if not group:
            # 仅完整核对过的导出可确认无活动日。无标记的空缓存仍需补采。
            payload["verified_empty"] = True
        if verified_export and rows[0].get("export_sha256", ""):
            payload.update(export_sha256=rows[0]["export_sha256"], export_period=[start, end])
        address = cache.address(LX, revision, METHOD, d, currency)
        by_key[address[0]] = (d, group)
        writes.append((*address, payload))
    shop_reports.check_grant(revision)
    with member.report_write(revision, grant):
        store.put_many(writes, TTL, verify_entry=verify if verified_export else None)
    store.count(LX, hit=False)
    if shop_reports.check_grant(revision)["changed"] != grant["changed"]:
        raise ServiceError(409, "领星网页授权已变化，请重新核对日表")


async def sync(revision, dates, progress, *, resume=""):
    grant = shop_reports.check_grant(revision)
    currency = bi_sync.currency()
    start, end = dates

    def read(session, check):
        saved = json.loads(session)
        try:
            with site_browser.window(LX, storage=saved["storage"], report_download=True) as page:
                data = performance_grid.read_pages(page, start, end, currency, check, progress, transfer)
                check()
                saved["storage"] = site_browser.capture_session("lingxing", page)
                renewed = json.dumps(saved, ensure_ascii=False)
                identity = accounts.identity(LX, renewed)
                if not identity or identity != accounts.identity(LX, session):
                    raise site_browser.SessionReview(409, "账号已变化，已暂停报表处理")
                transfer.preserve(data)
                return None, renewed
        except ServiceError:
            raise
        except Exception as exc:
            raise ReadUnavailable(409, "领星产品表现加载中断，已保留原报表和登录状态", type(exc).__name__) from None

    with report_ledger.lease(revision) as owner:
        transfer = report_ledger.Transfer(revision, owner, start, end, currency, resume)
        job = transfer.job
        rows = None
        try:
            if not job["sha256"]:
                # 手动恢复留出代理响应和浏览器清理时间。后台日常刷新仍使用完整窗口。
                timeout = min(member.REPORT_TIMEOUT, 120) if resume else member.REPORT_TIMEOUT
                rows = await member.listing_page(grant, read, timeout=timeout)
            if job["sha256"]:
                progress(4, 5)
                rows = transfer.parse()
                if job["attempts"] > 1:
                    saved = snapshot(revision, currency)
                    populated = {row["day"] for row in rows}
                    for day in days(start, end):
                        if day not in saved or saved[day][1] <= job["created"]:
                            continue
                        newer = saved[day][0]
                        # 核实过的空表也是一次有效发布。中断重放只允许相同原件或仍为空的日期。
                        if bool(newer) != (day in populated) or any(
                                row.get("export_sha256") != job["sha256"] for row in newer):
                            raise ReadUnavailable(409, "已有更新的日表，禁止用旧报表覆盖")
            progress(5, 5)
            if currency != bi_sync.currency():
                raise ServiceError(409, "经营币种已变化，请重新同步")
            save(revision, currency, start, end, rows, verified_export=True, grant=grant)
            transfer.save(status="imported", imported=len(rows), shops=sorted({r["shop"] for r in rows}))
        except ServiceError as exc:
            paused = not member.shop_status()["enabled"] or getattr(exc, "stage", "") == "stopped"
            detail = exc.detail if not job["sha256"] or paused else "已保留原件，" + exc.detail
            if resume and exc.status_code == 504:
                paused = True
                detail = "等待超时，已保留原任务编号和下载进度，请稍后恢复"
            transfer.save(status="paused" if paused else "failed", detail=detail[:300])
            if detail != exc.detail:
                raise ReadUnavailable(exc.status_code, detail, "timeout" if paused else "parse") from None
            raise
        except Exception:
            transfer.save(status="failed", detail="报表处理失败，已保留进度，请稍后重试")
            raise
    counts = dict.fromkeys(days(start, end), 0)
    for row in rows:
        counts[row["day"]] += 1
    return {"imported": len(rows), "day_counts": counts, "origin": "daily-xlsx",
            "export_period": [start, end], "export_sha256": rows[0].get("export_sha256", "")}


def stores_for(saved, currency):
    stores = {}
    for rows, _ in saved.values():
        for row in rows:
            name = row["shop"]
            if name in stores and stores[name]["country"] != row["country"]:
                raise ServiceError(409, "同名店铺对应多个站点，请先核对领星店铺名称")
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


def requested_period(mode, revision, start, end, ids):
    # 已在所有站点结束的显式历史区间，无须为校验日期再次解压历史日表。
    if start and end and end < datetime.now(timezone.utc).date().isoformat():
        return query.business_range(start, end, [])
    stores = status(revision)["stores"] if mode == "web" else bi_store.stores().values()
    return query.business_range(start, end, [s for s in stores if not ids or s["sid"] in ids])


def _reports(revision):
    preferred = bi_sync.currency()
    # 网页导出覆盖所有店铺。同一天存在两份报表时只取优先报表，绝不相加。
    sources = {code: snapshot(revision, code) for code in values.CURRENCIES}
    sources = {k: v for k, v in sources.items() if v}
    return sources, preferred if preferred in sources else next(iter(sources), preferred)


def status(revision):
    sources, currency = _reports(revision)
    saved = {day: data for records in sources.values() for day, data in records.items()}
    saved.update(sources.get(currency, {}))
    stores = list(stores_for(saved, currency).values())
    stamps = [v[1] for v in saved.values()]
    pending = _pending(revision)
    coverage = {
        "currency": currency,
        "last_error": _failure(revision),
        "rows": sum(len(v[0]) for v in saved.values()),
        "stores": [
            {"sid": s["sid"], "first": min(saved), "last": max(saved), "days": len(saved), "synced_at": max(stamps)}
            for s in stores
        ],
    }
    return {
        "source": "web",
        "currencies": list(sources),
        "currency_dates": {code: sorted(records) for code, records in sources.items()},
        "currency": currency,
        "coverage": coverage,
        "stores": stores,
        "fetched": max(stamps, default=0),
        "dates": sorted(saved),
        "business_end": (business_time.today(stores) - timedelta(days=1)).isoformat() if stores else "",
        "pending_dates": [d for d, (_, stamp) in saved.items()
                          if d in pending or business_time.quality(d, stamp, stores) != "complete"],
    }


def _failure(revision):
    with state.db() as conn:
        row = conn.execute("SELECT updated,detail FROM web_refresh WHERE rev=? AND scope=? AND status='failed'",
                           (revision, SCOPE)).fetchone()
        return {"day": "产品表现", "error": row[1] or "请核对账号和覆盖日期", "synced_at": row[0]} if row else None


def _pending(revision):
    # 同步失败后排队日期仍保留，禁止把旧快照重新标为完整。
    with state.db() as conn:
        return {r[0] for r in conn.execute("SELECT day FROM web_bi_days WHERE rev=?", (revision,))}


class View:
    def __init__(self, conn, saved, currency, start, end, *, pending=(), codes=None):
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
        precision.register(conn)
        conn.execute("CREATE TABLE bi_asin_daily (" + ",".join(columns) + ", PRIMARY KEY(day,sid,asin))")
        conn.execute("CREATE TABLE bi_sync_days(day,sid,currency,status,synced_at,error)")
        conn.execute("CREATE INDEX idx_web_shop ON bi_asin_daily(sid,day)")
        first, _ = query.prev_range(start, end)
        for day, (rows, stamp) in saved.items():
            if not first <= day <= end:
                continue
            code = codes[day] if codes else currency
            # 网页已经选中全部店铺，所有页通过核对后，未发生业务的店铺也算当日已同步。
            conn.executemany(
                "INSERT INTO bi_sync_days VALUES(?,?,?,'ok',?,?)",
                [(day, sid, code, stamp, "等待重新核对" if day in pending else "") for sid in self._stores]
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
                        code,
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
def source(mode, revision, start, end, *, scope_id="", currency="", report_currency=""):
    with fx.display(currency, report_currency) as display:
        with _source(mode, revision, start, end, scope_id, display):
            yield


@contextmanager
def _source(mode, revision, start, end, scope_id, display):
    if mode == "api":
        if revision:
            raise ServiceError(422, "API 数据不能携带网页授权版本")
        with bi_store.read_snapshot(scope_id), bi_store.connect() as db:
            if not display.original and not display.target:
                codes = bi_store.report_currencies()
                if codes and bi_sync.currency() not in codes:
                    display.original = codes[0]
            if display.target:
                db.create_function("fx_amount", 3, display.convert, deterministic=True)
            yield
        return
    if scope_id or mode != "web":
        raise ServiceError(422, "请核对经营数据来源和授权版本")
    currency = bi_sync.currency()
    selected = display.original or currency
    codes = {}
    if display.target:
        sources, selected = _reports(revision)
        saved = {}
        for code in sorted(sources, key=lambda k: k == selected):
            saved.update(sources[code])
            codes.update(dict.fromkeys(sources[code], code))
    else:
        saved = snapshot(revision, selected)
        if not saved and not display.original:
            for other in values.CURRENCIES:
                if other != selected and (saved := snapshot(revision, other)):
                    selected = other
                    break
    with closing(sqlite3.connect(":memory:")) as conn:
        if display.target:
            conn.create_function("fx_amount", 3, display.convert, deterministic=True)
        with query.use_view(View(conn, saved, selected, start, end, pending=_pending(revision), codes=codes)):
            yield
    shop_reports.check_history(revision)
    if currency != bi_sync.currency():
        raise ServiceError(409, "经营币种已变化，请刷新页面")
