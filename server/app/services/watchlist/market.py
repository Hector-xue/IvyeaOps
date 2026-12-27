"""大盘（类目 / 关键词流量）：关注清单、日线、每日记录、历史回填。"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import sqlite3
import time
from typing import Dict, List, Tuple

from app.core.errors import ServiceError
from app.services import market_traffic_service, sellersprite_service
from app.services.watchlist import asins, auto_record, store
from app.services.watchlist.sources import custom, data_source

logger = logging.getLogger("ivyea.services.watchlist.market")


# ── 关注清单 ──────────────────────────────────────────────────────────────────

def list_market_watch(source_value: str = "sorftime") -> List[dict]:
    source = data_source(source_value)
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,query,marketplace,data_source,label,ts FROM home_market_watch ORDER BY ts ASC",
        ).fetchall()
    return [{**r, "data_source": source} for r in store.dedup_rows(rows, store.market_key, source)]


async def add_market_watch(query: str, marketplace: str = "US", source_value: str = "sorftime",
                           label: str = "") -> dict:
    query = query.strip()
    source = data_source(source_value)
    if not query:
        raise ServiceError(400, "query cannot be empty")
    mid = store.source_key(source, f"{marketplace}:{query.lower()}")
    with store.connect() as conn:
        existing = conn.execute(
            "SELECT id FROM home_market_watch WHERE marketplace=? AND watch_text(query)=? "
            "ORDER BY (data_source=?) DESC, ts ASC LIMIT 1",
            (marketplace, query.lower(), source),
        ).fetchone()
    if existing:
        # 已经在盯（可能是别的数据源下加的）：沿用；记下这家也要每天记录，并补一个今天的点
        with store.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO home_market_watch (id,query,marketplace,data_source,label,ts) VALUES (?,?,?,?,?,?)",
                (mid, query, marketplace, source, label.strip(), int(time.time() * 1000)),
            )
        try:
            await record_market_one(query, marketplace, source)
        except Exception:
            logger.debug("record_market_one 失败（旁路，已忽略）", exc_info=True)
        return {"id": existing["id"]}
    with store.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_market_watch "
            "(id,query,marketplace,data_source,label,ts) VALUES (?,?,?,?,?,?)",
            (mid, query, marketplace, source, label.strip(), int(time.time() * 1000)),
        )
    # Record an initial point immediately so the chart isn't empty on day one.
    try:
        await record_market_one(query, marketplace, source)
    except Exception:
        logger.debug("record_market_one 失败（旁路，已忽略）", exc_info=True)
    return {"id": mid}


def delete_market_watch(mid: str) -> dict:
    with store.connect() as conn:
        row = conn.execute("SELECT query,marketplace FROM home_market_watch WHERE id=?", (mid,)).fetchone()
        if row:
            conn.execute("DELETE FROM home_market_watch WHERE marketplace=? AND watch_text(query)=?",
                         (row["marketplace"], str(row["query"]).strip().lower()))
        else:
            conn.execute("DELETE FROM home_market_watch WHERE id=?", (mid,))
    return {"ok": True}


# ── 日线 ──────────────────────────────────────────────────────────────────────

def asin_daily_series(
    conn: sqlite3.Connection, asin_list: List[str], marketplace: str, data_source_: str = "sorftime",
) -> List[dict]:
    """Daily series = average est_sales across the given ASINs, one point per
    day (using each ASIN's last snapshot that day)."""
    if not asin_list:
        return []
    placeholders = ",".join("?" * len(asin_list))
    rows = conn.execute(
        f"SELECT asin,ts,metrics FROM home_snapshot "
        f"WHERE marketplace=? AND data_source=? AND asin IN ({placeholders}) ORDER BY ts ASC",
        (marketplace, data_source_, *asin_list),
    ).fetchall()
    # day -> asin -> est_sales (last wins because rows are ts-ascending)
    by_day: Dict[str, Dict[str, float]] = {}
    for r in rows:
        try:
            m = json.loads(r["metrics"])
        except Exception:
            continue
        es = m.get("est_sales")
        if not isinstance(es, (int, float)):
            continue
        by_day.setdefault(store.day_of(r["ts"]), {})[r["asin"]] = float(es)
    out: List[dict] = []
    for day in sorted(by_day):
        vals = list(by_day[day].values())
        if vals:
            out.append({"day": day, "value": round(sum(vals) / len(vals), 1)})
    return out


def market_series(query: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    source = data_source(source_value)
    qk = store.source_key(source, query.strip().lower())
    with store.connect() as conn:
        mrows = conn.execute(
            "SELECT day,search_volume,total_sales,avg_price FROM home_market_snapshot "
            "WHERE query_key=? AND marketplace=? AND data_source=? ORDER BY day ASC",
            (qk, marketplace, source),
        ).fetchall()
        own_asins = [r["asin"] for r in conn.execute(
            "SELECT DISTINCT asin FROM home_watch WHERE kind='own' AND marketplace=?",
            (marketplace,),
        ).fetchall()]
        comp_asins = [r["asin"] for r in conn.execute(
            "SELECT DISTINCT asin FROM home_watch WHERE kind='competitor' AND marketplace=?",
            (marketplace,),
        ).fetchall()]
        own = asin_daily_series(conn, own_asins, marketplace, source)
        competitor = asin_daily_series(conn, comp_asins, marketplace, source)
    return {
        "query": query,
        "marketplace": marketplace,
        "data_source": source,
        "market": [dict(r) for r in mrows],
        "own": own,
        "competitor": competitor,
    }


# ── Recording (used by the daily scheduler + manual / external trigger) ───────

async def record_market_one(query: str, marketplace: str, source_value: str = "sorftime") -> bool:
    source = data_source(source_value)
    if source.startswith("web:"):
        return False  # 内置网页由数据仓队列按授权记录，不能走 API 或定时器的默认源。
    provider = custom(source)
    m = (
        await provider.home_market_metrics(query, marketplace) if provider
        else await sellersprite_service.home_market_metrics(query, marketplace)
        if source == "sellersprite"
        else await market_traffic_service.fetch_market_metrics(query, marketplace)
    )
    if m.get("search_volume") is None and m.get("total_sales") is None and m.get("avg_price") is None:
        return False
    with store.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_market_snapshot "
            "(query_key,marketplace,data_source,day,ts,search_volume,total_sales,avg_price) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (store.source_key(source, query.strip().lower()), marketplace, source, store.today_key(),
             int(time.time() * 1000), m.get("search_volume"), m.get("total_sales"), m.get("avg_price")),
        )
    return True


async def run_due_recordings(source_value: str | None = None) -> dict:
    """Record today's point for any market baseline / watched ASIN that doesn't
    have one yet. Best-effort: individual failures are swallowed. Returns a
    small summary for logging / the manual-trigger response."""
    day = store.today_key()
    recorded_market = 0
    recorded_asin = 0

    # 后台循环（不带数据源）先看总开关；手动「立即记录」是人点的，不受它管
    if source_value is None and not auto_record.enabled():
        return {"day": day, "recorded_market": 0, "recorded_asin": 0, "paused": True}

    selected_source = data_source(source_value) if source_value is not None else None
    with store.connect() as conn:
        if selected_source:
            # 手动「立即记录」按当前数据源记清单里的每一项（清单共享，记到哪家由这次选的源决定）
            baselines = [(r["query"], r["marketplace"], selected_source) for r in store.dedup_rows(conn.execute(
                "SELECT query,marketplace,data_source FROM home_market_watch ORDER BY ts ASC",
            ).fetchall(), store.market_key, selected_source)]
            watched = sorted({(str(r["asin"]).upper(), r["marketplace"], selected_source) for r in conn.execute(
                "SELECT asin,marketplace FROM home_watch",
            ).fetchall()})
            # 在这家点了「立即记录」= 这家也要每天记：补上记录意图，后台循环才会接着记，日线不会只有这一个点
            for r in store.dedup_rows(conn.execute(
                    "SELECT asin,marketplace,kind,label,data_source FROM home_watch ORDER BY ts ASC").fetchall(),
                    store.watch_key, selected_source):
                store.remember_watch_source(conn, str(r["asin"]).upper(), r["marketplace"], r["kind"],
                                            selected_source, r["label"] or "")
            for q, mkt, _src in baselines:
                conn.execute(
                    "INSERT OR IGNORE INTO home_market_watch (id,query,marketplace,data_source,label,ts) "
                    "VALUES (?,?,?,?,?,?)",
                    (store.source_key(selected_source, f"{mkt}:{q.strip().lower()}"), q, mkt, selected_source, "",
                     int(time.time() * 1000)),
                )
        else:
            baselines = [(r["query"], r["marketplace"], r["data_source"]) for r in
                         conn.execute("SELECT query,marketplace,data_source FROM home_market_watch").fetchall()]
            watched = [(r["asin"], r["marketplace"], r["data_source"]) for r in
                       conn.execute("SELECT asin,marketplace,data_source FROM home_watch").fetchall()]

    for query, mkt, source in baselines:
        with store.connect() as conn:
            done = conn.execute(
                "SELECT 1 FROM home_market_snapshot WHERE query_key=? AND marketplace=? "
                "AND data_source=? AND day=?",
                (store.source_key(source, query.strip().lower()), mkt, source, day),
            ).fetchone()
        if done:
            continue
        try:
            if await record_market_one(query, mkt, source):
                recorded_market += 1
        except Exception:
            logger.debug("recorded_market += 1 失败（旁路，已忽略）", exc_info=True)

    for asin, mkt, source in watched:
        with store.connect() as conn:
            row = conn.execute(
                "SELECT ts FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 1",
                (asin, mkt, source),
            ).fetchone()
        if row and store.day_of(row["ts"]) == day:
            continue
        try:
            if await asins.record_asin_one(asin, mkt, source):
                recorded_asin += 1
        except Exception:
            logger.debug("recorded_asin += 1 失败（旁路，已忽略）", exc_info=True)

    return {"day": day, "recorded_market": recorded_market, "recorded_asin": recorded_asin}


# ── Historical backfill via trend tools (monthly points) ──────────────────────

def _put_trend(conn, asin, marketplace, source, day, sales, first, last):
    """Only replace a backfilled midnight sales point, never delete other observations."""
    try:
        ts = store.ts_for_day(day)
    except (ValueError, TypeError, OverflowError, OSError):
        return False
    if (store.day_of(ts) != day or not first <= day <= last or type(sales) not in (int, float)
            or not math.isfinite(sales)):
        return False
    key = (asin, marketplace, source, ts)
    metrics = json.dumps({"est_sales": sales}, ensure_ascii=False)
    for row in conn.execute("SELECT id,metrics FROM home_snapshot "
                            "WHERE asin=? AND marketplace=? AND data_source=? AND ts=?", key):
        try:
            old = json.loads(row["metrics"])
        except (ValueError, TypeError):
            continue
        if isinstance(old, dict) and set(old) == {"est_sales"}:
            conn.execute("UPDATE home_snapshot SET metrics=? WHERE id=?", (metrics, row["id"]))
            return True
    conn.execute("INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
                 (*key, metrics))
    return True


async def backfill_history(query: str, marketplace: str, source_value: str = "sorftime") -> dict:
    """Seed monthly history for one baseline: keyword_trend → market search
    volume; product_trend → est_sales for each watched ASIN (for attribution).
    Update only the historical values returned by the source."""
    if not query.strip():
        raise ServiceError(400, "query cannot be empty")
    source = data_source(source_value)
    qk = store.source_key(source, query.strip().lower())
    today = store.today_key()

    provider = custom(source)
    if provider:
        sv_series, sv_err = await provider.home_keyword_trend_series(query, marketplace)
    elif source == "sellersprite":
        sv_series, sv_err = await sellersprite_service.home_keyword_trend_series(query, marketplace)
    else:
        sv_series, sv_err = await market_traffic_service.fetch_keyword_trend_series(query, marketplace)
    # 类目总销量的历史：只有声明了「市场销量走势」的源有（西柚的类目月度销量）；Sorftime 走 daily_backfill
    sales_series: List[Tuple[str, float]] = []
    sales_err = None
    if provider and provider.has("home_market_sales_series"):
        sales_series, sales_err = await provider.home_market_sales_series(query, marketplace)

    market_points = 0
    with store.connect() as conn:
        # 按列写（UPSERT），不用 INSERT OR REPLACE：后者会把同一天已经记下的类目总销量 / 均价整行清成空
        for column, series in (("search_volume", sv_series), ("total_sales", sales_series)):
            for day, value in series:
                if day == today:
                    continue
                conn.execute(
                    "INSERT INTO home_market_snapshot "
                    f"(query_key,marketplace,data_source,day,ts,{column}) VALUES (?,?,?,?,?,?) "
                    f"ON CONFLICT(query_key,marketplace,day) DO UPDATE SET {column}=excluded.{column}",
                    (qk, marketplace, source, day, store.ts_for_day(day), value),
                )
                market_points += 1

    with store.connect() as conn:
        watched = [r["asin"] for r in conn.execute(
            "SELECT DISTINCT asin FROM home_watch WHERE marketplace=?",
            (marketplace,),
        ).fetchall()]

    asin_points = 0
    asin_errors = 0
    for asin in watched:
        if provider:
            series, err = await provider.home_product_trend_series(asin, marketplace)
        elif source == "sellersprite":
            series, err = await sellersprite_service.home_product_trend_series(asin, marketplace)
        else:
            series, err = await market_traffic_service.fetch_product_trend_series(asin, marketplace)
        if err or not series:
            asin_errors += 1
            continue
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for day, sales in series:
                if day == today:
                    continue
                if _put_trend(conn, asin, marketplace, source, day, sales, "", today):
                    asin_points += 1
                else:
                    asin_errors += 1

    return {"market_points": market_points, "asin_points": asin_points,
            "asin_errors": asin_errors, "sv_error": sv_err, "sales_error": sales_err}


async def daily_backfill(query: str, marketplace: str = "US", source_value: str = "sorftime",
                         category: str = "", days_wanted: int = 31) -> dict:
    """按日补近 N 天（≤31）的类目 Top100 月销 / 均价，以及监控 ASIN 的近 30 天销量。

    类目：每天一次 category_report（query_start~query_date 取截至这天的 3 天区间，约 2 点/天）；
    ASIN：每个监控 ASIN 一次 product_trend(period=Daily)（10 点，2026-12-03 实测）。
    2026-12 起 Sorftime 下线了单日快照 category_report_from_history，改成这样。
    搜索量 Sorftime 只有月度，没有按日的点。"""
    source = data_source(source_value)
    provider = custom(source)
    if provider:
        # 日粒度类目历史依赖 Sorftime 的类目报告区间查询，没有通用等价物。自定义源走「导入历史」按月回填，不要在这里假装能填。
        return {
            "error": f"「{provider.name}」不支持近 31 天类目日历史回填；请使用“导入历史”按月回填",
            "filled": 0, "asin_daily": 0, "node_id": "", "category_name": None,
            "days": 0, "data_source": source,
        }
    if source == "sellersprite":
        return {
            "error": "卖家精灵当前提供月度趋势，不提供近 31 天类目日历史；可使用“导入历史”回填月度数据",
            "filled": 0, "asin_daily": 0, "node_id": "", "category_name": None,
            "days": 0, "data_source": source,
        }

    from datetime import date, timedelta
    from app.services import category_service as CS
    from app.services import market_traffic_service as MTS
    from app.services import source_health
    from app.services.selection import parse as SP
    from app.services.sorftime_service import _make_client, _safe_call

    qk = store.source_key(source, query.strip().lower())
    days = max(1, min(days_wanted, 31))
    # Sorftime 的历史数据最新只到「今天往前 2 天」；每天取「截至这天的 3 天区间」的类目报告
    # （区间最短 3 天，2026-12 起没有单日快照了），值是这段时间折算的 Top100 月销，和原来单日快照同口径。
    last = date.today() - timedelta(days=2)
    day_list = [last - timedelta(days=i) for i in range(days)]
    errors: List[str] = []
    async with _make_client() as client:
        node, name, source_kind, rerr = await CS._resolve_node(client, (category or query), marketplace)
        if not node:
            return {"error": rerr or "无法解析类目节点（请提供该品类真实 ASIN 或 nodeId）",
                    "filled": 0, "asin_daily": 0, "node_id": "", "category_name": name}
        mid = store.source_key(source, f"{marketplace}:{query.strip().lower()}")
        with store.connect() as conn:
            if not name:
                # 直接给 nodeId 时解析不出类目名：沿用上次记下的，别把它覆盖成空
                old = conn.execute("SELECT category_name FROM home_market_node WHERE mid=? AND node_id=?",
                                   (mid, node)).fetchone()
                name = (old["category_name"] if old else "") or None
            conn.execute(
                "INSERT OR REPLACE INTO home_market_node "
                "(mid,data_source,node_id,category_name,ts) VALUES (?,?,?,?,?)",
                (mid, source, node, name or "", int(time.time() * 1000)),
            )
            watched = sorted({r["asin"] for r in conn.execute(
                "SELECT DISTINCT asin FROM home_watch WHERE marketplace=? AND data_source=?",
                (marketplace, source),
            ).fetchall()})

        gate = asyncio.Semaphore(4)

        async def one_day(d: date):
            async with gate:
                _, rep, e = await _safe_call(client, "category_report", {
                    "node_id": node, "amz_site": marketplace,
                    "query_start": (d - timedelta(days=2)).isoformat(), "query_date": d.isoformat()}, 1)
            return d, rep, e
        reports = await asyncio.gather(*(one_day(d) for d in day_list))

    filled = 0
    for d, rep, e in reports:
        if e:
            errors.append(f"{d.isoformat()}：{e}")
            continue
        m = SP.category_report(rep)
        total, avg = m.get("top100_units"), m.get("avg_price")
        if total is None and avg is None:
            source_health.drift("sorftime", "category_report", "历史区间报告读不出 Top100 月销 / 均价")
            errors.append(f"{d.isoformat()}：返回里没有 Top100 月销")
            continue
        source_health.ok("sorftime", "category_report")
        ds = d.isoformat()
        with store.connect() as conn:
            row = conn.execute(
                "SELECT search_volume FROM home_market_snapshot WHERE query_key=? AND marketplace=? "
                "AND data_source=? AND day=?", (qk, marketplace, source, ds)).fetchone()
            conn.execute(
                "INSERT OR REPLACE INTO home_market_snapshot "
                "(query_key,marketplace,data_source,day,ts,search_volume,total_sales,avg_price) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (qk, marketplace, source, ds, int(time.time() * 1000),
                 row["search_volume"] if row else None, total, avg))
        filled += 1

    # 监控的 ASIN：按日销量走势一次拉回整段（每个 ASIN 一次调用），值是截至当天的近 30 天销量，
    # 和监控快照里的「预估月销」同口径。原来靠单日类目快照里的 Top100 顺带拿，现在那个接口没了。
    asin_daily = 0
    start, end = day_list[-1].isoformat(), day_list[0].isoformat()
    for a in watched:
        series, e = await MTS.fetch_product_trend_series(a, marketplace, daily_from=start, daily_to=end)
        if e:
            errors.append(f"{a}：{e}")
            continue
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for ds, v in series:
                if _put_trend(conn, a, marketplace, source, ds, v, start, end):
                    asin_daily += 1
                else:
                    errors.append(f"{a} 历史销量或日期无效，已保留原快照")
    error = None
    if not filled:
        error = "一天都没拉到：" + ("；".join(errors[:3]) if errors else "数据源没有返回数据")
    return {"error": error, "filled": filled, "asin_daily": asin_daily, "asins": len(watched),
            "warnings": errors[:10], "node_id": node, "category_name": name, "days": days,
            "range": [start, end], "data_source": source}
