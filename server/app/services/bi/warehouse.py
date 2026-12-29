"""BI 数据仓：一张事实表（日 × 店 × ASIN）+ 一张同步状态表。

为什么落本地库而不是每次现查领星
--------------------------------
领星「产品表现」的令牌桶容量是 1、必须串行、单店间隔 ≥1 秒，而且这个桶是**整个领星
账号所有应用共享**的。看一眼「近 90 天趋势」如果现查，就是 11 店 × 90 天 ≈ 990 次调用、
十几分钟，还会挤掉用户别的系统的配额。所以后台慢慢攒，页面只读本地库。

日表按返回的币种和证据来源入库。没有汇率明细时不得推断原币金额或折算过程。
同一天同一店只能有一种币种：换了折算币种，同步层会把那些天标成需要重拉。
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.bi import ownership, precision, values

#: 可求和的指标（金额 / 数量）。列名直接用领星字段名，对照文档不用再翻译一层。
SUM_METRICS = (
    "volume", "order_items", "amount", "net_amount",
    "b2b_amount", "promotion_amount", "promotion_discount",
    "sessions_total", "page_views_total",
    "impressions", "clicks", "spend", "ad_sales_amount", "ad_order_quantity",
    "ads_sp_cost", "ads_sd_cost", "shared_ads_sb_cost",
    "gross_profit", "predict_gross_profit",
    "return_count", "return_goods_count",
)

#: 时点型指标（不能求和）：区间内取最后一天的值；Buybox 按 Sessions 加权。
POINT_METRICS = (
    "buy_box_percentage", "avg_star", "reviews_count", "cate_rank",
    "afn_fulfillable_quantity", "available_days",
)

_SCHEMA = [
    f"""
    CREATE TABLE IF NOT EXISTS bi_asin_daily (
        day        TEXT NOT NULL,
        sid        INTEGER NOT NULL,
        asin       TEXT NOT NULL,
        parent_asin TEXT NOT NULL DEFAULT '',
        item_name  TEXT NOT NULL DEFAULT '',
        image      TEXT NOT NULL DEFAULT '',
        currency   TEXT NOT NULL DEFAULT '',
        currency_evidence TEXT NOT NULL DEFAULT ''
            CHECK(owner='' OR currency_evidence IN ('local','row','report')),
        {", ".join(f"{m} REAL" for m in SUM_METRICS)},
        {", ".join(f"{m} REAL" for m in POINT_METRICS)},
        owner      TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (owner, day, sid, asin)
    )""",
    """CREATE TABLE IF NOT EXISTS bi_prior_reports AS
        SELECT CAST(0 AS REAL) AS archived, * FROM bi_asin_daily WHERE 0""",
    "CREATE INDEX IF NOT EXISTS idx_bi_daily_sid_day ON bi_asin_daily(sid, day)",
    "CREATE INDEX IF NOT EXISTS idx_bi_daily_asin ON bi_asin_daily(asin, day)",
    """
    CREATE TABLE IF NOT EXISTS bi_sync_days (
        sid       INTEGER NOT NULL,
        day       TEXT NOT NULL,
        currency  TEXT NOT NULL DEFAULT '',
        status    TEXT NOT NULL DEFAULT '',      -- ok / error
        rows      INTEGER NOT NULL DEFAULT 0,
        error     TEXT NOT NULL DEFAULT '',
        synced_at REAL NOT NULL DEFAULT 0,
        failed_at REAL NOT NULL DEFAULT 0,
        owner     TEXT NOT NULL DEFAULT '',
        verified INTEGER NOT NULL DEFAULT 0 CHECK(owner='' OR verified=1),
        PRIMARY KEY (owner, sid, day)
    )""",
    """
    CREATE TABLE IF NOT EXISTS bi_stores (
        sid      INTEGER NOT NULL,
        owner    TEXT NOT NULL DEFAULT '',
        name     TEXT NOT NULL DEFAULT '',
        country  TEXT NOT NULL DEFAULT '',
        currency TEXT NOT NULL DEFAULT '',
        updated  REAL NOT NULL DEFAULT 0,
        seller_ref TEXT NOT NULL DEFAULT '',
        group_key TEXT NOT NULL DEFAULT '',
        group_name TEXT NOT NULL DEFAULT '',
        erp_name TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (owner, sid)
    )""",
]

_inited: set = set()
_read = ContextVar("bi_read", default=None)
_review = ContextVar("bi_legacy_review", default=False)


def _daily_tables(conn):
    """上一版 scoped 仓缺少来源证据，求和列 NOT NULL。保留原表，另建可空日表。"""
    columns = {r[1] for r in conn.execute("PRAGMA main.table_info(bi_asin_daily)")}
    if columns and "currency_evidence" not in columns:
        return "bi_asin_daily_v3", "bi_sync_days_v3"
    return "bi_asin_daily", "bi_sync_days"


def current_currency():
    """一次读取只用一种币种，离开事务时再核实授权和设置。"""
    if _read.get():
        return _read.get()[2]
    from app.core import hub_settings
    currency = str(hub_settings.get("bi_currency") or "CNY").upper()
    return currency if currency in values.CURRENCIES else "CNY"


@contextmanager
def review_legacy():
    """仅供离线副本核对。没有 HTTP 或工具入口，不能用此模式启动业务读事务。"""
    if _read.get() or db_path().name != "bi.sqlite3":
        raise ServiceError(409, "仅可离线核对未启用新版经营仓的旧库副本")
    token = _review.set(True)
    try:
        yield
    finally:
        _review.reset(token)


def db_path() -> Path:
    # 老库没有授权证据。仅在尚未启用新版授权仓的离线升级时允许核对旧金额。
    base = Path(settings.data_dir)
    bound = base / "bi-scoped.sqlite3"
    legacy = base / "bi.sqlite3"
    if legacy.exists() and not bound.exists() and ownership.identities() == {0: "offline"}:
        return legacy
    return bound


def owner_filter(prefix="", *, metadata=False, scopes=None):
    if scopes is None:
        scopes = _read.get()[0] if _read.get() else ownership.identities()
    owners = list(scopes.values())
    if owners == ["offline"] and not metadata and _review.get():
        owners.append("")  # 历史离线核对，不能把未验证的日表视为已同步
    return f"{prefix}owner IN ({','.join('?' * len(owners))})" if owners else "0", owners


def result_scope(scopes):
    """分页与异步任务只绑定有效店铺身份。这里不能建库、升级表或读未绑定的旧库。"""
    path = db_path()
    if not scopes or path.name == "bi.sqlite3" or not path.is_file():
        return []
    clause, owners = owner_filter(metadata=True, scopes=scopes)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        columns = {r[1] for r in db.execute("PRAGMA table_info(bi_stores)")}
        if not {"owner", "sid", "country", "seller_ref", "group_key", "updated"} <= columns:
            return []
        return db.execute("SELECT owner,sid,country,seller_ref,group_key FROM bi_stores "
                          "WHERE updated>=0 AND " + clause + " ORDER BY owner,sid", owners).fetchall()


def scope_id():
    rows = [(s["sid"], s["country"], s["group_key"]) for s in stores().values()]
    scopes = _read.get()[0] if _read.get() else ownership.identities()
    return ownership.digest([scopes, rows, current_currency()])


@contextmanager
def read_snapshot(expected=""):
    """同次查询复用一个读事务。读取后再次核对当前授权及有效店铺清单。"""
    scopes = ownership.identities()
    with connect(operational=True) as db:
        db.execute("BEGIN")
        token = _read.set((scopes, db, current_currency()))
        try:
            actual = scope_id()
            if expected and expected != actual:
                raise ServiceError(409, "API 授权、店铺或币种已变化，请刷新页面")
            yield
        finally:
            _read.reset(token)
    if actual != scope_id():
        raise ServiceError(409, "API 授权、店铺或币种已变化，请刷新页面")


@contextmanager
def connect(*, operational=False) -> Iterator[sqlite3.Connection]:
    if _read.get():
        yield _read.get()[1]
        return
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    legacy = path.name == "bi.sqlite3"
    # 无凭据的旧库无法区分首次离线核对和已撤权。面向业务的读事务不能借用旧账。
    if _review.get() and not legacy:
        raise ServiceError(409, "经营库已变化，请停止离线核对")
    if legacy and (operational or not _review.get()):
        raise ServiceError(403, "旧经营库的店铺归属未经核实，原数据已保留。无法重新取得的历史可按《旧经营仓离线核对》逐日核账，不计入经营统计。")
    conn = (sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0) if legacy
            else sqlite3.connect(str(path), timeout=15.0))
    conn.row_factory = sqlite3.Row
    try:
        precision.register(conn)
        if legacy:
            # 临时视图只给老数据加上「未经核对」，不追认、改表或写回任何历史行。
            for table in ("bi_stores", "bi_sync_days", "bi_asin_daily"):
                columns = {r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")}
                extra = ["'' AS owner"]
                if table == "bi_sync_days" and "failed_at" not in columns:
                    extra.append("0 AS failed_at")
                if table == "bi_stores":
                    extra.extend(f"'' AS {c}" for c in ("group_key", "group_name", "erp_name") if c not in columns)
                conn.execute(f"CREATE TEMP VIEW {table} AS SELECT {','.join(extra)}, * FROM main.{table}")
            yield conn
            return
        conn.execute("PRAGMA journal_mode=WAL")
        daily, states = _daily_tables(conn)
        key = (str(path), daily)
        if key not in _inited:
            conn.execute("BEGIN IMMEDIATE")
            for ddl in _SCHEMA:
                if daily != "bi_asin_daily":
                    ddl = (ddl.replace("bi_asin_daily", daily).replace("bi_sync_days", states)
                           .replace("idx_bi_daily_", "idx_bi_daily_v3_"))
                conn.execute(ddl)
            conn.commit()
            _inited.add(key)
        if daily != "bi_asin_daily":
            # 仍使用同一套聚合 SQL。视图只在本次连接有效，不给旧库补写币种。
            conn.execute(f"CREATE TEMP VIEW bi_asin_daily AS SELECT * FROM main.{daily}")
            conn.execute(f"CREATE TEMP VIEW bi_sync_days AS SELECT * FROM main.{states}")
        yield conn
    finally:
        conn.close()


def replace_day(sid: int, day: str, currency: str, rows: List[Dict[str, Any]], *, scopes=None) -> None:
    """整天整店在同一事务替换。在线复采丢失已有商品时等待核对。"""
    owner = ownership.owner(sid, ownership.identities() if scopes is None else scopes)
    if currency not in values.CURRENCIES:
        raise ValueError("经营日表币种无效")
    cols = ["owner", "day", "sid", "asin", "parent_asin", "item_name", "image", "currency",
            "currency_evidence", *SUM_METRICS, *POINT_METRICS]
    with connect() as conn:
        daily, states = _daily_tables(conn)
        sql = f"INSERT INTO {daily} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        conn.execute("BEGIN IMMEDIATE")
        key = (owner, sid, day)
        previous = {}
        if scopes is not None:
            # 只比对同账号同店同日。历史非空日突然为空需人工复核。
            previous = {r["asin"]: r for r in conn.execute(
                f"SELECT * FROM {daily} WHERE owner=? AND sid=? AND day=?", key)}
            if rows and any(r["currency"] != currency for r in previous.values()):
                # 只有主动更改采集单位且全日通过校验才替换。旧报表同事务保留，不进入本期求和。
                names = ", ".join(cols)
                conn.execute(f"INSERT INTO bi_prior_reports (archived, {names}) "
                             f"SELECT ?, {names} FROM {daily} WHERE owner=? AND sid=? AND day=?",
                             (time.time(), *key))
            if previous and not rows:
                raise ValueError("已有记录的产品表现日表突然为空，保留上次记录")
            if previous.keys() - {r["asin"] for r in rows}:
                raise ValueError("产品表现日表缺少已有商品，请核对范围，保留上次记录")
        conn.execute(f"DELETE FROM {daily} WHERE owner=? AND sid=? AND day=?", key)
        for r in rows:
            if "sid" in r and str(r["sid"]) != str(sid):
                raise ValueError("商品归属不符，已保留原日表")
            # 只有显式的本地结构化调用可由调用方声明币种。在线同步须有供应商凭据。
            code = values.currency_code(r)
            evidence = r.get("currency_evidence", "local")
            if ((scopes is not None and evidence not in ("row", "report"))
                    or evidence not in ("local", "row", "report")
                    or (not code and (evidence != "local" or any(k in r for k in values.CURRENCY_KEYS)))
                    or (code and currency != code)):
                raise ValueError("经营日表币种证据缺失或不符，已保留原日表")
            metrics = {m: values.number(r.get(m), m) for m in (*SUM_METRICS, *POINT_METRICS)}
            if metrics["amount"] is None:
                raise ValueError("产品表现销售额缺失，已保留原日表")
            if metrics["buy_box_percentage"] is not None and metrics["buy_box_percentage"] > 1:
                raise ValueError("Buybox 比例超出有效范围")
            old = previous.get(r["asin"])
            if old is not None:
                for m, value in metrics.items():
                    if value is None and old[m] is not None:
                        raise ValueError(f"产品表现本次缺少 {m}，已保留原日表")
            vals = [owner, day, sid, r["asin"], r.get("parent_asin") or "", r.get("item_name") or "",
                    r.get("image") or "", currency, evidence, *metrics.values()]
            conn.execute(sql, vals)
        conn.execute(
            f"INSERT OR REPLACE INTO {states} (owner, sid, day, currency, status, rows, error, synced_at, verified)"
            " VALUES (?,?,?,?,?,?,?,?,1)", (owner, sid, day, currency, "ok", len(rows), "", time.time()))
        conn.commit()


def mark_error(sid: int, day: str, currency: str, error: str, *, scopes=None) -> None:
    owner = ownership.owner(sid, ownership.identities() if scopes is None else scopes)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _, states = _daily_tables(conn)
        # 已经成功过的天不被一次失败覆盖成「没数据」：只更新错误信息，状态保持 ok。
        row = conn.execute("SELECT status FROM bi_sync_days WHERE owner=? AND sid=? AND day=?", (owner, sid, day)).fetchone()
        if row and row["status"] == "ok":
            conn.execute(f"UPDATE {states} SET error=?, failed_at=? WHERE owner=? AND sid=? AND day=?",
                         (error[:300], time.time(), owner, sid, day))
        else:
            conn.execute(
                f"INSERT OR REPLACE INTO {states} (owner, sid, day, currency, status, rows, error, synced_at, verified)"
                " VALUES (?,?,?,?,?,?,?,?,1)", (owner, sid, day, currency, "error", 0, error[:300], time.time()))
        conn.commit()


def sync_states(sids: Iterable[int], days: Iterable[str]) -> Dict[tuple, Dict[str, Any]]:
    sids, days = list(sids), list(days)
    if not sids or not days:
        return {}
    clause, owners = owner_filter(metadata=True)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM bi_sync_days WHERE sid IN ({','.join('?' * len(sids))})"
            f" AND day >= ? AND day <= ? AND {clause}", [*sids, min(days), max(days), *owners]).fetchall()
    return {(r["sid"], r["day"]): dict(r) for r in rows}


def save_stores(stores: List[Dict[str, Any]], *, snapshot=False, scopes=None) -> None:
    scopes = ownership.identities() if scopes is None else scopes
    clause, owners = owner_filter(scopes=scopes)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if snapshot:
            # 保留旧店铺及日表供以后恢复，在完整获取店铺清单后收窄当前统计范围。
            conn.execute("UPDATE bi_stores SET updated=-1 WHERE " + clause, owners)
        for s in stores:
            sid = int(s["sid"])
            owner = ownership.owner(sid, scopes)
            seller_ref = ownership.seller_ref(s)
            if owner != "offline":
                previous = conn.execute("SELECT country, seller_ref, group_key FROM bi_stores WHERE sid=? AND owner=?",
                                        (sid, owner)).fetchone()
                if previous and (previous["seller_ref"] != seller_ref
                                 or (previous["group_key"] and previous["group_key"] != (s.get("group") or ""))):
                    raise ValueError("店铺对应的卖家身份变化，请核对授权范围")
                if not ownership.site(s) or (previous and ownership.site(dict(previous)) != ownership.site(s)):
                    raise ValueError("店铺站点缺失或发生变化，请核对授权范围")
            conn.execute(
                "INSERT OR REPLACE INTO bi_stores (owner, sid, name, country, currency, updated, seller_ref, group_key, group_name, erp_name)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (owner, sid, s.get("name") or "", s.get("country") or s.get("code") or "",
                 s.get("currency") or "", time.time(), seller_ref, s.get("group") or "",
                 s.get("account_name") or "", s.get("erp_account_name") or ""))
        conn.commit()


def stores(*, internal=False) -> Dict[int, Dict[str, Any]]:
    clause, owners = owner_filter()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM bi_stores WHERE updated>=0 AND " + clause + " ORDER BY sid", owners)
        return {r["sid"]: {k: r[k] for k in r.keys() if k != "owner" and (internal or k != "seller_ref")} for r in rows}


def report_currencies():
    # 限当前名册内的可读成功日。切换采集设置不能改变已入仓日表的原币。
    with connect() as db:
        clause, owners = owner_filter(metadata=True)
        codes = {r[0] for r in db.execute(
            "SELECT DISTINCT currency FROM bi_sync_days WHERE status='ok' AND (owner,sid) IN "
            "(SELECT owner,sid FROM bi_stores WHERE updated>=0 AND " + clause + ")", owners)}
        return [c for c in values.CURRENCIES if c in codes]


def coverage(cur: str = "") -> Dict[str, Any]:
    """数据仓里有什么：每店最早 / 最晚的成功日、成功天数、最近一次错误。"""
    with connect() as conn:
        clause, owners = owner_filter(metadata=True)
        scope = ("(owner,sid) IN (SELECT owner,sid FROM bi_stores WHERE updated>=0 AND "
                 + clause + ") AND (?='' OR currency=?)")
        params = (*owners, cur, cur)
        per = conn.execute(
            "SELECT sid, MIN(day) AS first, MAX(day) AS last, COUNT(*) AS days,"
            " MAX(synced_at) AS synced_at FROM bi_sync_days WHERE status='ok' AND " + scope + " GROUP BY sid",
            params).fetchall()
        errs = conn.execute(
            "SELECT sid, day, error, MAX(synced_at, failed_at) AS synced_at FROM bi_sync_days WHERE error != '' AND "
            + scope + " ORDER BY synced_at DESC LIMIT 1", params).fetchone()
        total_rows = conn.execute("SELECT COUNT(*) FROM bi_asin_daily WHERE " + scope, params).fetchone()[0]
        currency = conn.execute("SELECT currency FROM bi_asin_daily WHERE " + scope + " LIMIT 1", params).fetchone()
    return {
        "stores": [dict(r) for r in per],
        "rows": int(total_rows),
        "currency": currency[0] if currency else "",
        "last_error": dict(errs) if errs else None,
    }


def query(sql: str, params: Optional[List[Any]] = None) -> List[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(sql, params or []).fetchall()
