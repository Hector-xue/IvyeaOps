"""数据仓的存储：一个 SQLite 文件（``<data_dir>/warehouse.db``），整机共用（市场数据不分用户，Key 也是整机一份）。

表 ``entries``：一次查询一行（按 policy.key 去重，新取的覆盖旧的），返回体 zlib 压缩后存。
表 ``stats``：按月、按数据源记「复用了几次、省了多少」，数据源页面显示。
"""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.db_migrations import checked_connect

_lock = threading.Lock()
_ready: Dict[str, bool] = {}

#: 过期多久以后真正删掉（留一段，排查「刚才那份数据是什么」用得上）
KEEP_AFTER_EXPIRE = 7 * 24 * 3600
PRUNE_EVERY = 200          # 每写这么多次顺手清一次过期的


def _prune_history(conn, now):
    # 网页采集的按日历史用于长期趋势和工单复盘，保留至用户主动清理。
    return conn.execute(
        "DELETE FROM gateway_history WHERE fetched_at<? AND source NOT IN "
        "('web:lingxing#gateway','web:sellersprite#gateway','web:helium10#gateway')",
        (now - 90 * 86400,),
    )


def db_path() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "warehouse.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = checked_connect(str(path), 0, timeout=10)
    if not _ready.get(str(path)):
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS entries (
                k TEXT PRIMARY KEY, source TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL,
                body BLOB NOT NULL, fetched_at REAL NOT NULL, ttl INTEGER NOT NULL, cost INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS entries_report ON entries(source,tool,fetched_at);
            CREATE INDEX IF NOT EXISTS entries_expire ON entries (fetched_at);
            CREATE TABLE IF NOT EXISTS gateway_ttls (capability TEXT PRIMARY KEY, days INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS gateway_history (
                k TEXT, day TEXT, source TEXT, tool TEXT, args TEXT, body BLOB, fetched_at REAL,
                PRIMARY KEY(k,day)
            );
            CREATE TABLE IF NOT EXISTS stats (
                month TEXT NOT NULL, source TEXT NOT NULL, hits INTEGER NOT NULL DEFAULT 0,
                fetches INTEGER NOT NULL DEFAULT 0, saved INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (month, source)
            );
        """)
        _ready[str(path)] = True
    return conn


_writes = 0


def get(k: str) -> Optional[Tuple[Any, float, int]]:
    """(数据, 取数时间, 有效期)；没有返回 None。过没过期由调用方按 policy.fresh 判。"""
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT body, fetched_at, ttl FROM entries WHERE k=?", (k,)).fetchone()
        finally:
            conn.close()
    if not row:
        return None
    try:
        return json.loads(zlib.decompress(row[0]).decode("utf-8")), float(row[1]), int(row[2])
    except (zlib.error, ValueError):
        return None


def put(k: str, source: str, tool: str, args: str, data: Any, ttl: int, cost: int = 0, *,
        archive_day: str = "", fetched_at: Optional[float] = None) -> None:
    put_many([(k, source, tool, args, data)], ttl, cost, archive_day=archive_day, fetched_at=fetched_at)


def put_many(rows, ttl, cost=0, *, archive_day="", fetched_at=None, verify_previous=None, verify_entry=None):
    """一次网页读取可能核对到多个商品。当前值和日观测一起提交，避免只写进半页。"""
    global _writes
    now = time.time()
    stamp = now if fetched_at is None else fetched_at
    entries = []
    for k, source, tool, args, data in rows:
        body = zlib.compress(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"), 6)
        entries.append((k, source, tool, args, body, stamp, int(ttl), int(cost)))
    with _lock:
        conn = _connect()
        try:
            if verify_previous is not None or verify_entry is not None:
                # 回调只比较本事务中读取的旧记录，不能再次打开数据仓。
                conn.execute("BEGIN IMMEDIATE")
            if verify_entry is not None:
                for entry in entries:
                    prior = conn.execute("SELECT body FROM entries WHERE k=?", (entry[0],)).fetchone()
                    if prior:
                        verify_entry(entry[0], json.loads(zlib.decompress(prior[0]).decode("utf-8")))
            if verify_previous is not None:
                prior = conn.execute("SELECT body FROM entries WHERE k=?", (entries[0][0],)).fetchone()
                if prior:
                    verify_previous(json.loads(zlib.decompress(prior[0]).decode("utf-8")))
            conn.executemany("INSERT OR REPLACE INTO entries (k, source, tool, args, body, fetched_at, ttl, cost) "
                             "VALUES (?,?,?,?,?,?,?,?)", entries)
            if archive_day:
                conn.executemany("INSERT OR REPLACE INTO gateway_history VALUES(?,?,?,?,?,?,?)",
                                 [(r[0], archive_day, *r[1:6]) for r in entries])
            _writes += 1
            if _writes % PRUNE_EVERY == 0:
                _prune_history(conn, now)
                conn.execute("DELETE FROM entries WHERE tool NOT IN ('web_product_performance','openapi_report_day') AND fetched_at + ttl + ? < ?", (KEEP_AFTER_EXPIRE, now))
            conn.commit()
        finally:
            conn.close()


def prune_expired() -> int:
    """每日维护。只清理超过既有保留期的压缩缓存及观测，不影响月度统计或授权。"""
    if not db_path().exists():
        return 0
    now = time.time()
    with _lock:
        conn = _connect()
        try:
            n = conn.execute("DELETE FROM entries WHERE tool NOT IN ('web_product_performance','openapi_report_day') AND fetched_at + ttl + ? < ?", (KEEP_AFTER_EXPIRE, now)).rowcount
            n += _prune_history(conn, now).rowcount
            conn.commit()
            return n
        finally:
            conn.close()


def _month(ts: Optional[float] = None) -> str:
    return time.strftime("%Y-%m", time.localtime(ts or time.time()))


def count(source: str, *, hit: bool, saved: int = 0) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute("INSERT OR IGNORE INTO stats (month, source) VALUES (?, ?)", (_month(), source))
            if hit:
                conn.execute("UPDATE stats SET hits = hits + 1, saved = saved + ? WHERE month=? AND source=?",
                             (int(saved), _month(), source))
            else:
                conn.execute("UPDATE stats SET fetches = fetches + 1 WHERE month=? AND source=?", (_month(), source))
            conn.commit()
        finally:
            conn.close()


def stats(month: Optional[str] = None) -> List[Dict[str, Any]]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute("SELECT source, hits, fetches, saved FROM stats WHERE month=? ORDER BY source",
                                (month or _month(),)).fetchall()
            size = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(body)), 0) + "
                "(SELECT COALESCE(SUM(LENGTH(body)), 0) FROM gateway_history) FROM entries"
            ).fetchone()
        finally:
            conn.close()
    return [{"source": r[0], "hits": r[1], "fetches": r[2], "saved": r[3], "entries": size[0], "bytes": size[1]}
            for r in rows] or [{"source": "", "hits": 0, "fetches": 0, "saved": 0, "entries": size[0], "bytes": size[1]}]


def result_epoch() -> str:
    """清理前的任务和大结果不能继续读取。普通读取不创建仓库或变更表。"""
    path = db_path()
    if not path.is_file():
        return ""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        if not db.execute("PRAGMA table_info(result_epoch)").fetchone():
            return ""
        return db.execute("SELECT epoch FROM result_epoch WHERE id=1").fetchone()[0]


def clear(source: Optional[str] = None) -> int:
    with _lock:
        conn = _connect()
        try:
            clause = " WHERE source IN (?,?)" if source else ""
            args = (source,source+"#gateway") if source else ()
            conn.execute("DELETE FROM gateway_history"+clause,args)
            cur = conn.execute("DELETE FROM entries"+clause,args)
            # 与删除共用提交点。重新采集同一批数据也不能复活清理前的任务号。
            conn.execute("CREATE TABLE IF NOT EXISTS result_epoch(id INTEGER PRIMARY KEY, epoch TEXT NOT NULL)")
            conn.execute("INSERT OR REPLACE INTO result_epoch VALUES(1, hex(randomblob(16)))")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

def gateway_rows(source, tool, since, scope=None):
    """按来源、能力和时间读取缓存。配置版本和内容由消费方核对。"""
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT k, args, body, fetched_at FROM entries WHERE source=? AND tool=? AND fetched_at>? "
                "ORDER BY fetched_at DESC, k", (source, tool, since)
            ).fetchall()
        finally:
            conn.close()
    for key, args, body, stamp in rows:
        try:
            info = json.loads(args)
            if scope is not None and (not isinstance(info, dict) or any(info.get(k) != v for k, v in scope.items())):
                continue
            yield key, info, json.loads(zlib.decompress(body)), stamp
        except (ValueError, TypeError, zlib.error):
            continue


def gateway_index(limit: int = 100) -> list:
    """只读查询的元数据。由网关再按当前配置和权限版本筛选，不解压结果正文。"""
    with _lock:
        conn = _connect()
        try:
            return conn.execute(
                "SELECT source, tool, args, fetched_at FROM entries WHERE source LIKE '%#gateway' "
                "ORDER BY fetched_at DESC LIMIT ?", (limit,)
            ).fetchall()
        finally:
            conn.close()


def gateway_ttls() -> Dict[str,int]:
    with _lock:
        conn = _connect()
        try:
            return dict(conn.execute("SELECT capability,days FROM gateway_ttls"))
        finally:
            conn.close()


def set_gateway_ttls(days: Dict[str,int]) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.executemany("INSERT OR REPLACE INTO gateway_ttls VALUES(?,?)",days.items())
            conn.commit()
        finally:
            conn.close()


def observation_groups(keys: List[str], days: int):
    """同一看板的多条日历史共用一次连接，按批查询，控制同时解压的行数。"""
    since = time.time() - days * 86400
    with _lock:
        conn = _connect()
    try:
        for offset in range(0, len(keys), 100):
            chunk = keys[offset:offset+100]
            marks = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT k,body,fetched_at FROM gateway_history WHERE k IN ({marks}) AND fetched_at>=? ORDER BY day",
                (*chunk, since),
            )
            for key, blob, stamp in rows:
                yield key, json.loads(zlib.decompress(blob)), stamp
    finally:
        conn.close()


def observations(key: str, days: int = 30) -> List[Tuple[Any,float]]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute("SELECT body,fetched_at FROM gateway_history WHERE k=? AND fetched_at>=? "
                                "ORDER BY day", (key,time.time()-days*86400)).fetchall()
        finally:
            conn.close()
    return [(json.loads(zlib.decompress(blob)),stamp) for blob,stamp in rows]


def entry_times(keys):
    """分批核对回补键，避免一次读出全年正文。"""
    if not keys or not db_path().exists():
        return []
    with _lock:
        conn = _connect()
        try:
            rows = []
            for i in range(0, len(keys), 400):
                part = keys[i:i+400]
                marks = ",".join("?" for _ in part)
                rows.extend(conn.execute(f"SELECT k,fetched_at FROM entries WHERE k IN ({marks})", part))
            return rows
        finally:
            conn.close()
