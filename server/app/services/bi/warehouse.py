"""BI 数据仓：一张事实表（日 × 店 × ASIN）+ 一张同步状态表。

为什么落本地库而不是每次现查领星
--------------------------------
领星「产品表现」的令牌桶容量是 1、必须串行、单店间隔 ≥1 秒，而且这个桶是**整个领星
账号所有应用共享**的。看一眼「近 90 天趋势」如果现查，就是 11 店 × 90 天 ≈ 990 次调用、
十几分钟，还会挤掉用户别的系统的配额。所以后台慢慢攒，页面只读本地库。

金额字段统一存折算后的币种（``currency`` 列，默认 CNY，由领星按它的汇率折算）。
同一天同一店只能有一种币种：换了折算币种，同步层会把那些天标成需要重拉。
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from app.core.config import settings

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
        {", ".join(f"{m} REAL NOT NULL DEFAULT 0" for m in SUM_METRICS)},
        {", ".join(f"{m} REAL" for m in POINT_METRICS)},
        PRIMARY KEY (day, sid, asin)
    )""",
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
        PRIMARY KEY (sid, day)
    )""",
    """
    CREATE TABLE IF NOT EXISTS bi_stores (
        sid      INTEGER PRIMARY KEY,
        name     TEXT NOT NULL DEFAULT '',
        country  TEXT NOT NULL DEFAULT '',
        currency TEXT NOT NULL DEFAULT '',
        updated  REAL NOT NULL DEFAULT 0
    )""",
]

_inited: set = set()


def db_path() -> Path:
    return Path(settings.data_dir) / "bi.sqlite3"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        key = str(path)
        if key not in _inited:
            for ddl in _SCHEMA:
                conn.execute(ddl)
            # 2026-12-03：店铺分组（卖家账号 / ERP 账号）。老库补列，旧行默认空 = 界面不分组
            have = {r[1] for r in conn.execute("PRAGMA table_info(bi_stores)").fetchall()}
            for col in ("group_key", "group_name", "erp_name"):
                if col not in have:
                    conn.execute(f"ALTER TABLE bi_stores ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            conn.commit()
            _inited.add(key)
        yield conn
    finally:
        conn.close()


def replace_day(sid: int, day: str, currency: str, rows: List[Dict[str, Any]]) -> None:
    """整天整店替换：先删后插，同一事务。重拉时 ASIN 少了（下架）也不会留下旧行。"""
    cols = ["day", "sid", "asin", "parent_asin", "item_name", "image", "currency",
            *SUM_METRICS, *POINT_METRICS]
    sql = f"INSERT INTO bi_asin_daily ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM bi_asin_daily WHERE sid=? AND day=?", (sid, day))
        for r in rows:
            vals = [day, sid, r["asin"], r.get("parent_asin") or "", r.get("item_name") or "",
                    r.get("image") or "", currency]
            vals += [float(r.get(m) or 0) for m in SUM_METRICS]
            vals += [r.get(m) for m in POINT_METRICS]
            conn.execute(sql, vals)
        conn.execute(
            "INSERT OR REPLACE INTO bi_sync_days (sid, day, currency, status, rows, error, synced_at)"
            " VALUES (?,?,?,?,?,?,?)", (sid, day, currency, "ok", len(rows), "", time.time()))
        conn.commit()


def mark_error(sid: int, day: str, currency: str, error: str) -> None:
    with connect() as conn:
        # 已经成功过的天不被一次失败覆盖成「没数据」：只更新错误信息，状态保持 ok。
        row = conn.execute("SELECT status FROM bi_sync_days WHERE sid=? AND day=?", (sid, day)).fetchone()
        if row and row["status"] == "ok":
            conn.execute("UPDATE bi_sync_days SET error=? WHERE sid=? AND day=?", (error[:300], sid, day))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO bi_sync_days (sid, day, currency, status, rows, error, synced_at)"
                " VALUES (?,?,?,?,?,?,?)", (sid, day, currency, "error", 0, error[:300], time.time()))
        conn.commit()


def sync_states(sids: Iterable[int], days: Iterable[str]) -> Dict[tuple, Dict[str, Any]]:
    sids, days = list(sids), list(days)
    if not sids or not days:
        return {}
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM bi_sync_days WHERE sid IN ({','.join('?' * len(sids))})"
            f" AND day >= ? AND day <= ?", [*sids, min(days), max(days)]).fetchall()
    return {(r["sid"], r["day"]): dict(r) for r in rows}


def save_stores(stores: List[Dict[str, Any]]) -> None:
    with connect() as conn:
        for s in stores:
            conn.execute(
                "INSERT OR REPLACE INTO bi_stores (sid, name, country, currency, updated, group_key, group_name, erp_name)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (int(s["sid"]), s.get("name") or "", s.get("country") or s.get("code") or "",
                 s.get("currency") or "", time.time(), s.get("group") or "",
                 s.get("account_name") or "", s.get("erp_account_name") or ""))
        conn.commit()


def stores() -> Dict[int, Dict[str, Any]]:
    with connect() as conn:
        return {r["sid"]: dict(r) for r in conn.execute("SELECT * FROM bi_stores ORDER BY sid").fetchall()}


def coverage() -> Dict[str, Any]:
    """数据仓里有什么：每店最早 / 最晚的成功日、成功天数、最近一次错误。"""
    with connect() as conn:
        per = conn.execute(
            "SELECT sid, MIN(day) AS first, MAX(day) AS last, COUNT(*) AS days,"
            " MAX(synced_at) AS synced_at FROM bi_sync_days WHERE status='ok' GROUP BY sid").fetchall()
        errs = conn.execute(
            "SELECT sid, day, error, synced_at FROM bi_sync_days WHERE error != ''"
            " ORDER BY synced_at DESC LIMIT 1").fetchone()
        total_rows = conn.execute("SELECT COUNT(*) FROM bi_asin_daily").fetchone()[0]
        currency = conn.execute("SELECT currency FROM bi_asin_daily LIMIT 1").fetchone()
    return {
        "stores": [dict(r) for r in per],
        "rows": int(total_rows),
        "currency": currency[0] if currency else "",
        "last_error": dict(errs) if errs else None,
    }


def query(sql: str, params: Optional[List[Any]] = None) -> List[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(sql, params or []).fetchall()
