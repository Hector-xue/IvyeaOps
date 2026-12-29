"""监控清单的数据层：建表、连库、各种键、图片记忆、快照工具。

原来全部写在 ``routers/home.py`` 里，于是 asin_pulse_service、auto_reports、
inbox、source_health、Agent 工具都得反过来 import 路由才能碰到这份库
（2026-12-08 解耦整改，见 docs/decisions/0062）。现在路由、服务、自动化都从这里拿。

库文件按用户分：``<user_data_dir>/home_monitor.sqlite3``。表名沿用 ``home_*``，
不改，老数据原样可用。
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

SNAPSHOT_MAX_PER_ASIN = 200
#: 已经建过表的库文件路径。测试换库时要 discard 掉对应路径。
INITED: set = set()


def db_path() -> str:
    from app.core.security import user_data_dir
    return str(user_data_dir() / "home_monitor.sqlite3")


def connect() -> sqlite3.Connection:
    path = db_path()
    conn = sqlite3.connect(path, isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    # 和 kw_key / market_key 的站点内去重规则保持一致，SQLite lower 只处理 ASCII。
    conn.create_function("watch_text", 1, lambda text: str(text).strip().lower())
    conn.execute("PRAGMA journal_mode=WAL")
    if path not in INITED:
        ensure_schema(conn)
        INITED.add(path)
    return conn


def init_db() -> None:
    # Initialize the admin (shared) DB at startup; per-user DBs are created
    # lazily on first connect.
    connect().close()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    columns = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_watch (
            id          TEXT PRIMARY KEY,
            asin        TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            kind        TEXT NOT NULL DEFAULT 'competitor',
            label       TEXT NOT NULL DEFAULT '',
            ts          INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_snapshot (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            asin        TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            ts          INTEGER NOT NULL,
            metrics     TEXT NOT NULL DEFAULT '{}'
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_snapshot_asin "
        "ON home_snapshot(asin, marketplace, ts DESC)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_category_snapshot (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id     TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            ts          INTEGER NOT NULL,
            ranks       TEXT NOT NULL DEFAULT '{}'
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cat_snapshot "
        "ON home_category_snapshot(node_id, marketplace, ts DESC)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_market_watch (
            id          TEXT PRIMARY KEY,
            query       TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            label       TEXT NOT NULL DEFAULT '',
            ts          INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_market_snapshot (
            query_key     TEXT NOT NULL,
            marketplace   TEXT NOT NULL,
            data_source   TEXT NOT NULL DEFAULT 'sorftime',
            day           TEXT NOT NULL,
            ts            INTEGER NOT NULL,
            search_volume REAL,
            total_sales   REAL,
            avg_price     REAL,
            PRIMARY KEY (query_key, marketplace, day)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_asin_image (
            asin        TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            image       TEXT NOT NULL,
            ts          INTEGER NOT NULL,
            PRIMARY KEY (asin, marketplace)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_category_result (
            query_key   TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            ts          INTEGER NOT NULL,
            data        TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (query_key, marketplace)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_market_node (
            mid           TEXT PRIMARY KEY,
            data_source   TEXT NOT NULL DEFAULT 'sorftime',
            node_id       TEXT NOT NULL,
            category_name TEXT NOT NULL DEFAULT '',
            ts            INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_keyword (
            id          TEXT PRIMARY KEY,
            keyword     TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            label       TEXT NOT NULL DEFAULT '',
            ts          INTEGER NOT NULL,
            data        TEXT NOT NULL DEFAULT '',
            data_ts     INTEGER
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_keyword_extends (
            id          TEXT PRIMARY KEY,
            keyword     TEXT NOT NULL,
            marketplace TEXT NOT NULL,
            data_source TEXT NOT NULL DEFAULT 'sorftime',
            ts          INTEGER NOT NULL,
            data        TEXT NOT NULL DEFAULT '[]'
        )
    """)
    # Existing installations predate source selection.  Preserve all rows
    # as Sorftime and namespace new SellerSprite IDs/cache keys.
    for table in (
        "home_watch", "home_snapshot", "home_category_snapshot",
        "home_market_watch", "home_market_snapshot", "home_category_result",
        "home_market_node", "home_keyword", "home_keyword_extends",
    ):
        ensure_column(conn, table, "data_source", "TEXT NOT NULL DEFAULT 'sorftime'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_snapshot_source_asin "
        "ON home_snapshot(data_source, asin, marketplace, ts DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cat_snapshot_source "
        "ON home_category_snapshot(data_source, node_id, marketplace, ts DESC)"
    )


# ── 键与日期 ──────────────────────────────────────────────────────────────────

def source_key(source: str, value: str) -> str:
    """Preserve legacy Sorftime keys; namespace all other provider caches."""
    return value if source == "sorftime" else f"{source}:{value}"


def kw_id(keyword: str, marketplace: str, data_source: str = "sorftime") -> str:
    return source_key(data_source, f"{marketplace}:{keyword.strip().lower()}")


def watch_key(r: dict) -> tuple:
    return (r["kind"], r["marketplace"], str(r["asin"]).upper())


def market_key(r: dict) -> tuple:
    return (r["marketplace"], str(r["query"]).strip().lower())


def kw_key(r: dict) -> tuple:
    return (r["marketplace"], str(r["keyword"]).strip().lower())


def today_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def day_of(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")


def ts_for_day(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").timestamp() * 1000)


# ── 监控清单与数据源无关 ─────────────────────────────────────────────────────
#
# 清单（盯哪些 ASIN / 关键词 / 大盘词）是「我关心什么」，换个数据源不该清空——以前
# 每张清单都按 data_source 过滤，切到卖家精灵就得把 ASIN 重新加一遍。快照、走势这些
# **数据**仍按数据源分开存（两家的数字本来就不一样），只有清单本身是共享的。
#
# 老数据里同一个 ASIN 可能在两个源下各有一行：列表按 (类型, 站点, ASIN) 去重，
# 优先留当前数据源那一行（id 稳定）；删除时所有源下的同一项一起删。

def dedup_rows(rows: List[Any], key, source: str) -> List[dict]:
    best: Dict[Any, dict] = {}
    order: List[Any] = []
    for r in rows:
        r = dict(r)
        k = key(r)
        if k not in best:
            best[k] = r
            order.append(k)
        elif r.get("data_source") == source and best[k].get("data_source") != source:
            best[k] = r
    return [best[k] for k in order]


def remember_watch_source(conn: sqlite3.Connection, asin: str, marketplace: str, kind: str,
                          source: str, label: str = "") -> None:
    """记一笔「这一项在这个数据源下也在用」。后台每天按每一行的数据源记录走势：只留最初那一行的话，
    在另一家看过 / 加过的项，那一家的日线就断了。列表照样去重，删除照样一起删。"""
    conn.execute(
        "INSERT OR IGNORE INTO home_watch (id,asin,marketplace,data_source,kind,label,ts) VALUES (?,?,?,?,?,?,?)",
        (source_key(source, f"{kind}:{marketplace}:{asin}"), asin, marketplace, source, kind, label,
         int(time.time() * 1000)),
    )


# ── 快照与图片 ────────────────────────────────────────────────────────────────

def latest_metrics(
    conn: sqlite3.Connection, asin: str, marketplace: str, data_source: str = "sorftime",
) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT metrics FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
        "ORDER BY ts DESC LIMIT 1",
        (asin, marketplace, data_source),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["metrics"])
    except Exception:
        return None


def known_image(asin: str, marketplace: str, data_source: str) -> Optional[str]:
    """上一次快照里的商品图。Sorftime 的商品详情不带图，要额外搜一次才拿得到 ——
    拿到过一次就一直用，不为同一张图反复花调用。"""
    try:
        with connect() as conn:
            prev = latest_metrics(conn, asin, marketplace, data_source)
    except Exception:  # noqa: BLE001 —— 读不到缓存就当没有
        return None
    img = (prev or {}).get("image")
    return str(img) if img else None


def remember_images(conn: sqlite3.Connection, items: List[Dict[str, Any]], marketplace: str) -> None:
    """把拿到过的商品主图记下来（ASIN → 图）。搜索排行的接口不带图，靠它补；
    图只跟 ASIN 走，不跟数据源走 —— 同一个 ASIN 的主图在哪个数据源都一样。"""
    now = int(time.time() * 1000)
    rows_ = [(str(p["asin"]).upper(), marketplace, p["image"], now)
             for p in items if p.get("asin") and isinstance(p.get("image"), str) and p["image"].startswith("http")]
    if rows_:
        conn.executemany("INSERT OR REPLACE INTO home_asin_image (asin,marketplace,image,ts) VALUES (?,?,?,?)", rows_)


def fill_images(conn: sqlite3.Connection, items: List[Dict[str, Any]], marketplace: str) -> None:
    """没带图的行，从本地记过的主图里补（不花数据源调用）。补不上就留空，前端显示占位。"""
    need = [str(p.get("asin") or "").upper() for p in items if p.get("asin") and not p.get("image")]
    if not need:
        return
    marks = ",".join("?" * len(need))
    found = {r["asin"]: r["image"] for r in conn.execute(
        f"SELECT asin,image FROM home_asin_image WHERE marketplace=? AND asin IN ({marks})", (marketplace, *need))}
    for p in items:
        if not p.get("image"):
            img = found.get(str(p.get("asin") or "").upper())
            if img:
                p["image"] = img


def trim_snapshots(
    conn: sqlite3.Connection, asin: str, marketplace: str, data_source: str = "sorftime",
) -> None:
    conn.execute(
        "DELETE FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? AND id NOT IN "
        "(SELECT id FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
        "ORDER BY ts DESC LIMIT ?)",
        (asin, marketplace, data_source, asin, marketplace, data_source, SNAPSHOT_MAX_PER_ASIN),
    )
