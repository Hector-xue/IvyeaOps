"""只读数据体检。只检查本机快照，不为打开健康页向数据提供方发请求。"""
from __future__ import annotations

from contextlib import closing
from datetime import timedelta
from decimal import Decimal
import json
import shutil
import sqlite3
import time
import zipfile

from app.core.config import settings
from app.core.errors import ServiceError
from app.core import marketplaces
from app.services import brain_files, cockpit_sync, lingxing_openapi, lingxing_service
from app.services.bi import query, sync, warehouse, business_time
from app.services.data_gateway import member, state, store_scope, performance, shop_reports, routing
from app.services.warehouse import store


def _read(name, sql):
    f = settings.data_dir / name
    if not f.is_file():
        return []
    with closing(sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql)]


def _resources():
    from app.services import resource_links
    rows = resource_links.summary()
    root = brain_files._brain_root()
    uploads = _read("brain_chat.sqlite3", "SELECT saved_path FROM brain_uploads")
    missing = sum(not (root / r["saved_path"]).is_file() for r in uploads)
    approvals = _read("console_sessions.sqlite3", """
        SELECT COUNT(*) AS n FROM console_approvals a WHERE session_id != '' AND NOT EXISTS
        (SELECT 1 FROM console_sessions s WHERE a.session_id=s.session_id)""")
    return {**rows, "missing": missing, "approvals": approvals[0]["n"] if approvals else 0}


def _last_backup():
    folder = settings.data_dir / "backups"
    archives = sorted(folder.glob("ivyea-ops-backup-*.zip"), key=lambda p: p.stat().st_mtime)
    if not archives:
        return {}
    latest = archives[-1]
    try:
        with zipfile.ZipFile(latest) as z:
            meta = json.loads(z.read("manifest.json"))
        return {"created": meta["created_ts"], "media": meta.get("include_media", False),
                "key": meta.get("master_key_included", False), "verified": meta.get("snapshot_check", False),
                "count": len(archives)}
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return {"error": "最近的备份无法读取，请重新备份"}


def reconcile(mode, rev, start, end):
    """对最近一周按日、按商品与总览交叉核对。金额精度为分。"""
    with performance.source(mode, rev, start, end):
        days = query.series(start, end, None)
        diff = [d["day"] for d in days if not d["complete"]]
        check = "待补齐"
        checked_previous = False
        if not diff:
            totals = query.totals(start, end, None)
            checked_previous = query._can_compare(start, end)
            check = "一致"
            expected = {k: totals.get(k) for k in ("amount", "volume", "order_items", "spend",
                                                   "predict_gross_profit", "gross_profit")}
            if checked_previous:
                previous = query.totals(*query.prev_range(start, end), None).get("amount") or 0
                expected.update(amount_prev=previous, amount_delta=round((totals.get("amount") or 0)-previous, 2))
            for dim in ("day", "store", "asin", "parent"):
                rows = days if dim == "day" else query._table_rows(dim, start, end, None, compare=checked_previous)
                for key, value in expected.items():
                    if value is None or (dim == "day" and key in ("amount_prev", "amount_delta")):
                        continue
                    measured = sum(Decimal(str(row.get(key) or 0)) for row in rows)
                    if abs(measured - Decimal(str(value))) >= Decimal(".01"):
                        check = "存在差异"
        return {"missing": diff, "start": start, "end": end, "check": check, "compared": checked_previous}


def daily_reconciliation():
    """独立核对本机经营数据，任务记录只写检查状态及缺失天数。"""
    import logging
    result = {}
    lx = member.shop_status()
    for mode, revision in (("api", ""), ("web", lx["rev"])):
        if mode == "web" and not lx["enabled"]:
            continue
        try:
            batch = _dataset(mode, revision)
            result[mode] = {"check": batch["check"], "missing_days": len(batch["missing"]),
                            "compared": batch["compared"], "end": batch["end"]}
        except Exception as exc:
            logging.getLogger(__name__).warning("日对账 %s 失败 %s", mode, type(exc).__name__)
            result[mode] = {"check": "核对失败"}
    return result


def _dataset(mode, rev):
    status = performance.status(rev) if rev else sync.status()
    stores = status["stores"]
    coverage = status["coverage"]
    today = business_time.today(stores)
    start, end = (today - timedelta(days=7)).isoformat(), (today - timedelta(days=1)).isoformat()
    batches = coverage["stores"]
    by_id = {s["sid"]: s for s in batches}
    shops = []
    for shop in stores:
        country = shop.get("country") or ""
        site = marketplaces.lookup(country=country, code=country)
        stats = by_id.get(shop["sid"], {})
        shops.append({"name": shop["name"], "site": site["code"] or country,
                      "first": stats.get("first"), "last": stats.get("last"), "days": stats.get("days", 0),
                      "group": shop.get("group_name", ""),
                      "currency": site["currency"] or shop["currency"], "sid": shop["sid"]})
    return {"stores": shops, "rows": coverage["rows"], "revision": rev, "currency": status["currency"],
            "first": min((b["first"] for b in batches), default=""),
            "last": max((b["last"] for b in batches), default=""),
            "fetched": max((b["synced_at"] for b in batches), default=0),
            "progress": status.get("progress") if mode == "api" else None,
            "error": (coverage.get("last_error") or {}).get("error") or "",
            **reconcile(mode, rev, start, end)}


def overview(principal):
    import logging
    now = time.time()
    with state.db() as conn:
        grants = [member._status(conn, src) for src in member.ALL]
        plans = [dict(r) for r in conn.execute("""
            SELECT w.scope,w.site,w.source,w.rev,w.enabled,w.status,w.updated,w.detail,w.done,w.total,w.failed,
                   w.clock,w.zone,w.due,r.attempt,r.retry_at
              FROM web_refresh w JOIN permissions p ON p.rev=w.rev AND p.source=w.source
              LEFT JOIN web_retries r ON r.rev=w.rev AND r.scope=w.scope ORDER BY w.updated DESC""")]
    channels = []
    datasets = {}
    for grant in grants:
        if grant["enabled"] or grant["rev"]:
            # 本地授权和配对记录只代表登记情况，无法据此判断网站在线状态或会员权益。
            local = grant["grant_state"]
            channels.append({"name": grant["label"], "account": grant["rev"][:6], "grant_state": local,
                             "ready": None if local in ("saved", "paired") else False,
                             "reason": grant["reason"], "at": grant["changed"]})
    connection = lingxing_openapi.connection_state()
    api_ready = lingxing_service.is_master_enabled() and lingxing_openapi.is_configured()
    channels.append({"name": "领星 API", "ready": connection.get("ok") if api_ready else False,
                     "reason": connection.get("error") if api_ready else "未启用或未配置",
                     "at": connection.get("checked_at")})
    if api_ready and connection.get("accounts"):
        channels.pop()
        for account in connection["accounts"]:
            channels.append({"name": "领星 API · " + account["name"], "ready": account.get("ok"),
                             "reason": account.get("error"), "at": account.get("checked_at")})
    lx = next(g for g in grants if g["source"] == routing.LX)
    reports = []
    for mode in ("web", "api"):
        if mode == "web" and not lx["enabled"]:
            continue
        try:
            datasets[mode] = _dataset(mode, lx["rev"] if mode == "web" else "")
            if mode == "web":
                for kind in shop_reports.SYNC_KINDS:
                    snap = shop_reports.snapshot(lx["rev"], kind)
                    if snap["fetched"]:
                        reports.append({"scope": kind, "period": snap.get("period"), "rows": len(snap["rows"]),
                                        "fetched": snap["fetched"], "origin": snap.get("origin"),
                                        "stale": snap.get("stale"), "skipped": snap.get("skipped", 0)})
        except ServiceError as exc:
            datasets[mode] = {"error": exc.detail}
        except (sqlite3.Error, ValueError, OSError, KeyError, TypeError):
            logging.getLogger(__name__).exception("无法读取本地快照 %s", mode)
            datasets[mode] = {"error": "本机快照读取失败，请检查数据库"}
    disk = shutil.disk_usage(settings.data_dir)
    out = {"as_of": now, "channels": channels, "plans": plans, "datasets": datasets, "reports": reports,
           "preferred": store_scope.preferred(principal), "preheat": cockpit_sync.status(),
           "space": {"free": disk.free, "size": disk.total, "warehouse": store.db_path().stat().st_size
                     if store.db_path().is_file() else 0, "bi": warehouse.db_path().stat().st_size
                     if warehouse.db_path().is_file() else 0}}
    for label, fn in (("resources", _resources), ("backup", _last_backup)):
        try:
            out[label] = fn()
        except (sqlite3.Error, ValueError, OSError):
            out[label] = {"error": "未能核对本机记录"}
    return out
