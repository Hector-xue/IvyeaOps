"""Home dashboard router — competitor / own-ASIN watchlist + snapshots + alerts.

Live version: each ``/pulse`` fetches the ASIN now, stores a snapshot, and
returns the change vs the previous stored snapshot. The watchlist and snapshot
tables live server-side specifically so a future scheduled poller can reuse
them (read the watchlist, write snapshots) with zero client changes.
"""
from __future__ import annotations

import asyncio
import logging
import json
import re
import math
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.security import require_user
from app.services import (
    asin_pulse_service, category_service, custom_source_provider,
    custom_source_registry, market_traffic_service, sellersprite_service,
)
from app.services.asin_pulse_service import SNAPSHOT_METRICS

logger = logging.getLogger("ivyea.routers.home")

router = APIRouter()

_SNAPSHOT_MAX_PER_ASIN = 200
_INITED: set = set()
_DATA_SOURCES = {"sorftime", "sellersprite"}


def _data_source(value: str | None) -> str:
    source = (value or "sorftime").strip().lower()
    if source not in _DATA_SOURCES and not custom_source_registry.is_custom(source):
        raise HTTPException(400, f"unsupported data_source: {source}")
    return source


def _custom(source: str):
    """已注册的自定义 MCP 数据源 → provider；内置三家一律返回 None。

    内置分支一行没动：自定义源只在它们**前面**短路。这样换源出问题时，
    排查范围永远只在新加的那一条路上。
    """
    return custom_source_provider.provider_for(source)


def _source_key(source: str, value: str) -> str:
    """Preserve legacy Sorftime keys; namespace all other provider caches."""
    return value if source == "sorftime" else f"{source}:{value}"


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    columns = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _db_path() -> str:
    from app.core.security import user_data_dir
    return str(user_data_dir() / "home_monitor.sqlite3")


def _connect() -> sqlite3.Connection:
    path = _db_path()
    conn = sqlite3.connect(path, isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    if path not in _INITED:
        _ensure_schema(conn)
        _INITED.add(path)
    return conn


def _init_db() -> None:
    # Initialize the admin (shared) DB at startup; per-user DBs are created
    # lazily on first connect.
    _connect().close()


def _ensure_schema(conn: sqlite3.Connection) -> None:
    if True:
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
            _ensure_column(conn, table, "data_source", "TEXT NOT NULL DEFAULT 'sorftime'")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshot_source_asin "
            "ON home_snapshot(data_source, asin, marketplace, ts DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cat_snapshot_source "
            "ON home_category_snapshot(data_source, node_id, marketplace, ts DESC)"
        )


# ── 监控清单与数据源无关 ─────────────────────────────────────────────────────
#
# 清单（盯哪些 ASIN / 关键词 / 大盘词）是「我关心什么」，换个数据源不该清空——以前
# 每张清单都按 data_source 过滤，切到卖家精灵就得把 ASIN 重新加一遍。快照、走势这些
# **数据**仍按数据源分开存（两家的数字本来就不一样），只有清单本身是共享的。
#
# 老数据里同一个 ASIN 可能在两个源下各有一行：列表按 (类型, 站点, ASIN) 去重，
# 优先留当前数据源那一行（id 稳定）；删除时所有源下的同一项一起删。

def _dedup_rows(rows: List[Any], key, source: str) -> List[dict]:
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


def _remember_watch_source(conn: sqlite3.Connection, asin: str, marketplace: str, kind: str,
                           source: str, label: str = "") -> None:
    """记一笔「这一项在这个数据源下也在用」。后台每天按每一行的数据源记录走势：只留最初那一行的话，
    在另一家看过 / 加过的项，那一家的日线就断了。列表照样去重，删除照样一起删。"""
    conn.execute(
        "INSERT OR IGNORE INTO home_watch (id,asin,marketplace,data_source,kind,label,ts) VALUES (?,?,?,?,?,?,?)",
        (_source_key(source, f"{kind}:{marketplace}:{asin}"), asin, marketplace, source, kind, label,
         int(time.time() * 1000)),
    )


def _watch_key(r: dict) -> tuple:
    return (r["kind"], r["marketplace"], str(r["asin"]).upper())


def _market_key(r: dict) -> tuple:
    return (r["marketplace"], str(r["query"]).strip().lower())


def _kw_key(r: dict) -> tuple:
    return (r["marketplace"], str(r["keyword"]).strip().lower())


def _today_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _day_of(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")


# ── Watchlist CRUD ────────────────────────────────────────────────────────────

class WatchIn(BaseModel):
    asin: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    kind: str = "competitor"          # "competitor" | "own"
    label: str = ""


@router.get("/watch")
def list_watch(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    source = _data_source(data_source)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,asin,marketplace,data_source,kind,label,ts FROM home_watch ORDER BY ts ASC",
        ).fetchall()
    # 返回给界面的 data_source 是「现在按哪家取数」，不是这一项当初在哪家加的
    return [{**r, "data_source": source} for r in _dedup_rows(rows, _watch_key, source)]


@router.post("/watch")
def add_watch(item: WatchIn, _user: str = Depends(require_user)) -> dict:
    asin = item.asin.strip().upper()
    source = _data_source(item.data_source)
    if not asin:
        raise HTTPException(400, "asin cannot be empty")
    if item.kind not in ("competitor", "own"):
        raise HTTPException(400, "kind must be competitor or own")
    wid = _source_key(source, f"{item.kind}:{item.marketplace}:{asin}")
    with _connect() as conn:
        # 别的数据源下已经在盯：沿用那一行，不再复制一份（清单是共享的）
        existing = conn.execute(
            "SELECT id FROM home_watch WHERE asin=? AND marketplace=? AND kind=? "
            "ORDER BY (data_source=?) DESC, ts ASC LIMIT 1",
            (asin, item.marketplace, item.kind, source),
        ).fetchone()
        if existing:
            if item.label.strip():
                conn.execute("UPDATE home_watch SET label=? WHERE asin=? AND marketplace=? AND kind=?",
                             (item.label.strip(), asin, item.marketplace, item.kind))
            _remember_watch_source(conn, asin, item.marketplace, item.kind, source, item.label.strip())
            return {"id": existing["id"]}
        conn.execute(
            "INSERT OR REPLACE INTO home_watch (id,asin,marketplace,data_source,kind,label,ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (wid, asin, item.marketplace, source, item.kind, item.label.strip(), int(time.time() * 1000)),
        )
    return {"id": wid}


@router.delete("/watch/{wid}")
def delete_watch(wid: str, _user: str = Depends(require_user)) -> dict:
    with _connect() as conn:
        row = conn.execute("SELECT asin,marketplace,kind FROM home_watch WHERE id=?", (wid,)).fetchone()
        if row:   # 所有数据源下的同一项一起删，不然换个源它又冒出来
            conn.execute("DELETE FROM home_watch WHERE asin=? AND marketplace=? AND kind=?",
                         (row["asin"], row["marketplace"], row["kind"]))
        else:
            conn.execute("DELETE FROM home_watch WHERE id=?", (wid,))
    return {"ok": True}


# ── Snapshots + delta ─────────────────────────────────────────────────────────

def _latest_metrics(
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


def _known_image(asin: str, marketplace: str, data_source: str) -> Optional[str]:
    """上一次快照里的商品图。Sorftime 的商品详情不带图，要额外搜一次才拿得到 ——
    拿到过一次就一直用，不为同一张图反复花调用。"""
    try:
        with _connect() as conn:
            prev = _latest_metrics(conn, asin, marketplace, data_source)
    except Exception:  # noqa: BLE001 —— 读不到缓存就当没有
        return None
    img = (prev or {}).get("image")
    return str(img) if img else None


def _remember_images(conn: sqlite3.Connection, items: List[Dict[str, Any]], marketplace: str) -> None:
    """把拿到过的商品主图记下来（ASIN → 图）。搜索排行的接口不带图，靠它补；
    图只跟 ASIN 走，不跟数据源走 —— 同一个 ASIN 的主图在哪个数据源都一样。"""
    now = int(time.time() * 1000)
    rows_ = [(str(p["asin"]).upper(), marketplace, p["image"], now)
             for p in items if p.get("asin") and isinstance(p.get("image"), str) and p["image"].startswith("http")]
    if rows_:
        conn.executemany("INSERT OR REPLACE INTO home_asin_image (asin,marketplace,image,ts) VALUES (?,?,?,?)", rows_)


def _fill_images(conn: sqlite3.Connection, items: List[Dict[str, Any]], marketplace: str) -> None:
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


def _compute_delta(curr: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-metric numeric delta (curr - prev). Missing/None on either side → None."""
    out: Dict[str, Any] = {}
    if not prev:
        return out
    for m in SNAPSHOT_METRICS:
        c, p = curr.get(m), prev.get(m)
        if isinstance(c, (int, float)) and isinstance(p, (int, float)):
            out[m] = round(c - p, 4)
    return out


def _trim_snapshots(
    conn: sqlite3.Connection, asin: str, marketplace: str, data_source: str = "sorftime",
) -> None:
    conn.execute(
        "DELETE FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? AND id NOT IN "
        "(SELECT id FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
        "ORDER BY ts DESC LIMIT ?)",
        (asin, marketplace, data_source, asin, marketplace, data_source, _SNAPSHOT_MAX_PER_ASIN),
    )


class PulseReq(BaseModel):
    asin: str
    marketplace: str = "US"
    data_source: str = "sorftime"


@router.post("/pulse")
async def pulse(req: PulseReq, _user: str = Depends(require_user)) -> dict:
    asin = req.asin.strip().upper()
    source = _data_source(req.data_source)
    if not asin:
        raise HTTPException(400, "asin cannot be empty")

    custom = _custom(source)
    pulse_data = (
        await custom.home_asin_pulse(asin, req.marketplace) if custom
        else await sellersprite_service.home_asin_pulse(asin, req.marketplace)
        if source == "sellersprite"
        else await asin_pulse_service.fetch_asin_pulse(
            asin, req.marketplace, known_image=_known_image(asin, req.marketplace, source))
    )
    pulse_data["data_source"] = source

    # Persist a snapshot only when the core fetch succeeded.
    metrics = asin_pulse_service.snapshot_payload(pulse_data)

    delta: Dict[str, Any] = {}
    prev_ts: Optional[int] = None
    if not pulse_data.get("error"):
        with _connect() as conn:
            # 用这家成功拉过一次：清单里有这个 ASIN 的话，记下这家也要每天记录
            for k in conn.execute("SELECT DISTINCT kind, label FROM home_watch WHERE asin=? AND marketplace=?",
                                  (asin, req.marketplace)).fetchall():
                _remember_watch_source(conn, asin, req.marketplace, k["kind"], source, k["label"] or "")
            prev = _latest_metrics(conn, asin, req.marketplace, source)
            delta = _compute_delta(metrics, prev)
            now = int(time.time() * 1000)
            conn.execute(
                "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
                (asin, req.marketplace, source, now, json.dumps(metrics, ensure_ascii=False)),
            )
            _trim_snapshots(conn, asin, req.marketplace, source)
            prow = conn.execute(
                "SELECT ts FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 1 OFFSET 1",
                (asin, req.marketplace, source),
            ).fetchone()
            prev_ts = prow["ts"] if prow else None

    return {"current": pulse_data, "delta": delta, "prev_ts": prev_ts}


@router.get("/watch-snapshots")
def watch_snapshots(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    """Latest stored snapshot per watched ASIN — no provider call. Powers the
    cache-first card render so opening a tab costs zero API quota."""
    source = _data_source(data_source)
    out: List[dict] = []
    with _connect() as conn:
        watch = _dedup_rows(conn.execute(
            "SELECT id,asin,marketplace,data_source,kind,label,ts FROM home_watch ORDER BY ts ASC",
        ).fetchall(), _watch_key, source)
        for w in watch:
            row = conn.execute(
                "SELECT ts,metrics FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 1",
                (w["asin"], w["marketplace"], source),
            ).fetchone()
            metrics = {}
            ts = None
            if row:
                try:
                    metrics = json.loads(row["metrics"])
                except Exception:
                    metrics = {}
                ts = row["ts"]
            out.append({
                "id": w["id"], "asin": w["asin"], "marketplace": w["marketplace"],
                "data_source": source, "kind": w["kind"], "label": w["label"],
                "ts": ts, "metrics": metrics,
            })
    return out


# ── Alerts (recent significant changes across the watchlist) ──────────────────

# Minimum absolute change for a metric to count as an alert-worthy move.
_ALERT_THRESHOLD = {
    "price": 0.01,
    "bsr": 1,
    "est_sales": 1,
    "review_count": 1,
    "rating": 0.1,
    "inventory": 1,
}


@router.get("/alerts")
def alerts(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    """For each watched ASIN, diff its two most recent snapshots and surface
    metrics that moved beyond their threshold. Sparse until ≥2 snapshots
    exist per ASIN — that's expected in the live (no background poller) mode."""
    source = _data_source(data_source)
    out: List[dict] = []
    with _connect() as conn:
        watch = _dedup_rows(conn.execute(
            "SELECT asin,marketplace,kind,label,data_source FROM home_watch ORDER BY ts ASC",
        ).fetchall(), _watch_key, source)
        for w in watch:
            rows = conn.execute(
                "SELECT ts,metrics FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 2",
                (w["asin"], w["marketplace"], source),
            ).fetchall()
            if len(rows) < 2:
                continue
            try:
                curr = json.loads(rows[0]["metrics"])
                prev = json.loads(rows[1]["metrics"])
            except Exception:
                continue
            for m in SNAPSHOT_METRICS:
                c, p = curr.get(m), prev.get(m)
                if not (isinstance(c, (int, float)) and isinstance(p, (int, float))):
                    continue
                diff = c - p
                if abs(diff) < _ALERT_THRESHOLD.get(m, 0):
                    continue
                out.append({
                    "asin": w["asin"],
                    "marketplace": w["marketplace"],
                    "kind": w["kind"],
                    "label": w["label"],
                    "metric": m,
                    "from": p,
                    "to": c,
                    "diff": round(diff, 4),
                    "ts": rows[0]["ts"],
                })
            # Coupon / deal appearing or disappearing.
            for flag in ("coupon", "deal"):
                cf, pf = bool(curr.get(flag)), bool(prev.get(flag))
                if cf != pf:
                    out.append({
                        "asin": w["asin"], "marketplace": w["marketplace"],
                        "kind": w["kind"], "label": w["label"],
                        "metric": flag, "from": pf, "to": cf, "diff": None,
                        "ts": rows[0]["ts"],
                    })
    out.sort(key=lambda a: a["ts"], reverse=True)
    return out[:30]


# ── Category dashboard ────────────────────────────────────────────────────────

_MOVER_THRESHOLD = 5          # min rank positions changed to count as a mover
_CAT_SNAPSHOT_MAX = 60


class CategoryReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    mode: str = "category"        # "category" | "keyword"


def _category_movers(
    conn: sqlite3.Connection, node_id: str, marketplace: str, curr: Dict[str, int],
    data_source: str = "sorftime",
) -> Dict[str, Any]:
    """Diff current {asin: rank} against the last stored snapshot."""
    row = conn.execute(
        "SELECT ranks FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? "
        "ORDER BY ts DESC LIMIT 1",
        (node_id, marketplace, data_source),
    ).fetchone()
    if not row:
        return {"new_entrants": [], "movers": [], "has_baseline": False}
    try:
        prev: Dict[str, int] = json.loads(row["ranks"])
    except Exception:
        return {"new_entrants": [], "movers": [], "has_baseline": False}

    new_entrants = [a for a in curr if a not in prev][:15]
    movers: List[Dict[str, Any]] = []
    for asin, rank in curr.items():
        if asin in prev:
            diff = rank - prev[asin]          # negative = climbed (lower rank #)
            if abs(diff) >= _MOVER_THRESHOLD:
                movers.append({"asin": asin, "from": prev[asin], "to": rank, "diff": diff})
    movers.sort(key=lambda m: abs(m["diff"]), reverse=True)
    return {"new_entrants": new_entrants, "movers": movers[:15], "has_baseline": True}


@router.post("/category")
async def category(req: CategoryReq, _user: str = Depends(require_user)) -> dict:
    if not req.query.strip():
        raise HTTPException(400, "query cannot be empty")

    source = _data_source(req.data_source)
    mode = req.mode if req.mode in ("category", "keyword") else "category"
    custom = _custom(source)
    data = (
        await custom.home_category(req.query, req.marketplace, mode) if custom
        else await sellersprite_service.home_category(req.query, req.marketplace, mode)
        if source == "sellersprite"
        else await category_service.fetch_category(req.query, req.marketplace, mode)
    )
    data["data_source"] = source

    # Rank movers only make sense for a stable category node (category mode).
    changes: Dict[str, Any] = {"new_entrants": [], "movers": [], "has_baseline": False}
    if mode == "category" and not data.get("error") and data.get("top") and data.get("node_id"):
        node_id = data["node_id"]
        curr = category_service.rank_map(data["top"])
        with _connect() as conn:
            changes = _category_movers(conn, node_id, req.marketplace, curr, source)
            conn.execute(
                "INSERT INTO home_category_snapshot (node_id,marketplace,data_source,ts,ranks) "
                "VALUES (?,?,?,?,?)",
                (node_id, req.marketplace, source, int(time.time() * 1000), json.dumps(curr, ensure_ascii=False)),
            )
            conn.execute(
                "DELETE FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? AND id NOT IN "
                "(SELECT id FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT ?)",
                (node_id, req.marketplace, source, node_id, req.marketplace, source, _CAT_SNAPSHOT_MAX),
            )

    pool = data.pop("image_pool", None) or []       # 全部商品的主图（不只前 30）：只记进本地，不进结果缓存
    if not data.get("error") and (data.get("top") or pool):
        top = data.get("top") or []
        with _connect() as conn:
            _remember_images(conn, [*pool, *top], req.marketplace)
            _fill_images(conn, top, req.marketplace)
        # 搜索排行的接口不带图：本地也没记过的，按 ASIN 补一次（Sorftime 每个 1 点，记下后不再花）
        missing = [p["asin"] for p in top if p.get("asin") and not p.get("image")]
        if missing and source == "sorftime":
            try:
                found = await category_service.fetch_images(missing, req.marketplace)
            except Exception as exc:  # noqa: BLE001 —— 补图失败不影响榜单本身
                logger.warning("TOP 榜补图失败: %s", exc)
                found = {}
            if found:
                for p in top:
                    img = found.get(str(p.get("asin") or "").upper())
                    if img and not p.get("image"):
                        p["image"] = img
                with _connect() as conn:
                    _remember_images(conn, [{"asin": a, "image": u} for a, u in found.items()], req.marketplace)

    result = {**data, "changes": changes}
    # Cache per (mode, query) so reopening shows it without re-analyzing.
    if not data.get("error"):
        with _connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO home_category_result "
                "(query_key,marketplace,data_source,ts,data) VALUES (?,?,?,?,?)",
                (_source_key(source, f"{mode}:{req.query.strip().lower()}"), req.marketplace,
                 source, int(time.time() * 1000), json.dumps(result, ensure_ascii=False)),
            )
    return result


@router.get("/category-result")
def category_result(
    query: str, marketplace: str = "US", mode: str = "category",
    data_source: str = "sorftime", _user: str = Depends(require_user),
) -> dict:
    """Last cached category analysis — no provider call."""
    source = _data_source(data_source)
    with _connect() as conn:
        row = conn.execute(
            "SELECT ts,data FROM home_category_result WHERE query_key=? AND marketplace=? AND data_source=?",
            (_source_key(source, f"{mode}:{query.strip().lower()}"), marketplace, source),
        ).fetchone()
    if not row:
        return {"cached": None, "ts": None}
    try:
        cached = json.loads(row["data"])
    except Exception:
        return {"cached": None, "ts": None}
    # 老缓存的 TOP 榜没存图（2026-12 之前类目榜不取图）：读出来时从本地记过的主图补一遍
    if isinstance(cached, dict) and isinstance(cached.get("top"), list):
        try:
            with _connect() as conn:
                _fill_images(conn, cached["top"], marketplace)
        except sqlite3.Error:
            pass
    return {"cached": cached, "ts": row["ts"]}


# ── Market (大盘) traffic: watchlist + daily series + recording ───────────────

class MarketWatchIn(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    label: str = ""


@router.get("/market-watch")
def list_market_watch(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    source = _data_source(data_source)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,query,marketplace,data_source,label,ts FROM home_market_watch ORDER BY ts ASC",
        ).fetchall()
    return [{**r, "data_source": source} for r in _dedup_rows(rows, _market_key, source)]


@router.post("/market-watch")
async def add_market_watch(item: MarketWatchIn, _user: str = Depends(require_user)) -> dict:
    query = item.query.strip()
    source = _data_source(item.data_source)
    if not query:
        raise HTTPException(400, "query cannot be empty")
    mid = _source_key(source, f"{item.marketplace}:{query.lower()}")
    with _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM home_market_watch WHERE marketplace=? AND lower(trim(query))=? "
            "ORDER BY (data_source=?) DESC, ts ASC LIMIT 1",
            (item.marketplace, query.lower(), source),
        ).fetchone()
    if existing:
        # 已经在盯（可能是别的数据源下加的）：沿用；记下这家也要每天记录，并补一个今天的点
        with _connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO home_market_watch (id,query,marketplace,data_source,label,ts) VALUES (?,?,?,?,?,?)",
                (mid, query, item.marketplace, source, item.label.strip(), int(time.time() * 1000)),
            )
        try:
            await _record_market_one(query, item.marketplace, source)
        except Exception:
            logger.debug("_record_market_one 失败（旁路，已忽略）", exc_info=True)
        return {"id": existing["id"]}
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_market_watch "
            "(id,query,marketplace,data_source,label,ts) VALUES (?,?,?,?,?,?)",
            (mid, query, item.marketplace, source, item.label.strip(), int(time.time() * 1000)),
        )
    # Record an initial point immediately so the chart isn't empty on day one.
    try:
        await _record_market_one(query, item.marketplace, source)
    except Exception:
        logger.debug("_record_market_one 失败（旁路，已忽略）", exc_info=True)
    return {"id": mid}


@router.delete("/market-watch/{mid}")
def delete_market_watch(mid: str, _user: str = Depends(require_user)) -> dict:
    with _connect() as conn:
        row = conn.execute("SELECT query,marketplace FROM home_market_watch WHERE id=?", (mid,)).fetchone()
        if row:
            conn.execute("DELETE FROM home_market_watch WHERE marketplace=? AND lower(trim(query))=?",
                         (row["marketplace"], str(row["query"]).strip().lower()))
        else:
            conn.execute("DELETE FROM home_market_watch WHERE id=?", (mid,))
    return {"ok": True}


def _asin_daily_series(
    conn: sqlite3.Connection, asins: List[str], marketplace: str, data_source: str = "sorftime",
) -> List[dict]:
    """Daily series = average est_sales across the given ASINs, one point per
    day (using each ASIN's last snapshot that day)."""
    if not asins:
        return []
    placeholders = ",".join("?" * len(asins))
    rows = conn.execute(
        f"SELECT asin,ts,metrics FROM home_snapshot "
        f"WHERE marketplace=? AND data_source=? AND asin IN ({placeholders}) ORDER BY ts ASC",
        (marketplace, data_source, *asins),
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
        by_day.setdefault(_day_of(r["ts"]), {})[r["asin"]] = float(es)
    out: List[dict] = []
    for day in sorted(by_day):
        vals = list(by_day[day].values())
        if vals:
            out.append({"day": day, "value": round(sum(vals) / len(vals), 1)})
    return out


@router.get("/market-series")
def market_series(
    query: str, marketplace: str = "US", data_source: str = "sorftime",
    _user: str = Depends(require_user),
) -> dict:
    source = _data_source(data_source)
    qk = _source_key(source, query.strip().lower())
    with _connect() as conn:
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
        own = _asin_daily_series(conn, own_asins, marketplace, source)
        competitor = _asin_daily_series(conn, comp_asins, marketplace, source)
    return {
        "query": query,
        "marketplace": marketplace,
        "data_source": source,
        "market": [dict(r) for r in mrows],
        "own": own,
        "competitor": competitor,
    }


# ── Recording (used by the daily scheduler + manual / external trigger) ───────

async def _record_market_one(query: str, marketplace: str, data_source: str = "sorftime") -> bool:
    source = _data_source(data_source)
    custom = _custom(source)
    m = (
        await custom.home_market_metrics(query, marketplace) if custom
        else await sellersprite_service.home_market_metrics(query, marketplace)
        if source == "sellersprite"
        else await market_traffic_service.fetch_market_metrics(query, marketplace)
    )
    if m.get("search_volume") is None and m.get("total_sales") is None and m.get("avg_price") is None:
        return False
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_market_snapshot "
            "(query_key,marketplace,data_source,day,ts,search_volume,total_sales,avg_price) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (_source_key(source, query.strip().lower()), marketplace, source, _today_key(), int(time.time() * 1000),
             m.get("search_volume"), m.get("total_sales"), m.get("avg_price")),
        )
    return True


async def _record_asin_one(asin: str, marketplace: str, data_source: str = "sorftime") -> bool:
    source = _data_source(data_source)
    custom = _custom(source)
    pulse_data = (
        await custom.home_asin_pulse(asin, marketplace) if custom
        else await sellersprite_service.home_asin_pulse(asin, marketplace)
        if source == "sellersprite"
        else await asin_pulse_service.fetch_asin_pulse(
            asin, marketplace, known_image=_known_image(asin, marketplace, source))
    )
    if pulse_data.get("error"):
        return False
    metrics = asin_pulse_service.snapshot_payload(pulse_data)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
            (asin, marketplace, source, int(time.time() * 1000), json.dumps(metrics, ensure_ascii=False)),
        )
        _trim_snapshots(conn, asin, marketplace, source)
    return True


async def run_due_recordings(data_source: str | None = None) -> dict:
    """Record today's point for any market baseline / watched ASIN that doesn't
    have one yet. Best-effort: individual failures are swallowed. Returns a
    small summary for logging / the manual-trigger response."""
    day = _today_key()
    recorded_market = 0
    recorded_asin = 0

    selected_source = _data_source(data_source) if data_source is not None else None
    with _connect() as conn:
        if selected_source:
            # 手动「立即记录」按当前数据源记清单里的每一项（清单共享，记到哪家由这次选的源决定）
            baselines = [(r["query"], r["marketplace"], selected_source) for r in _dedup_rows(conn.execute(
                "SELECT query,marketplace,data_source FROM home_market_watch ORDER BY ts ASC",
            ).fetchall(), _market_key, selected_source)]
            watched = sorted({(str(r["asin"]).upper(), r["marketplace"], selected_source) for r in conn.execute(
                "SELECT asin,marketplace FROM home_watch",
            ).fetchall()})
            # 在这家点了「立即记录」= 这家也要每天记：补上记录意图，后台循环才会接着记，日线不会只有这一个点
            for r in _dedup_rows(conn.execute(
                    "SELECT asin,marketplace,kind,label,data_source FROM home_watch ORDER BY ts ASC").fetchall(),
                    _watch_key, selected_source):
                _remember_watch_source(conn, str(r["asin"]).upper(), r["marketplace"], r["kind"],
                                       selected_source, r["label"] or "")
            for q, mkt, _src in baselines:
                conn.execute(
                    "INSERT OR IGNORE INTO home_market_watch (id,query,marketplace,data_source,label,ts) "
                    "VALUES (?,?,?,?,?,?)",
                    (_source_key(selected_source, f"{mkt}:{q.strip().lower()}"), q, mkt, selected_source, "",
                     int(time.time() * 1000)),
                )
        else:
            baselines = [(r["query"], r["marketplace"], r["data_source"]) for r in
                         conn.execute("SELECT query,marketplace,data_source FROM home_market_watch").fetchall()]
            watched = [(r["asin"], r["marketplace"], r["data_source"]) for r in
                       conn.execute("SELECT asin,marketplace,data_source FROM home_watch").fetchall()]

    for query, mkt, source in baselines:
        with _connect() as conn:
            done = conn.execute(
                "SELECT 1 FROM home_market_snapshot WHERE query_key=? AND marketplace=? "
                "AND data_source=? AND day=?",
                (_source_key(source, query.strip().lower()), mkt, source, day),
            ).fetchone()
        if done:
            continue
        try:
            if await _record_market_one(query, mkt, source):
                recorded_market += 1
        except Exception:
            logger.debug("recorded_market += 1 失败（旁路，已忽略）", exc_info=True)

    for asin, mkt, source in watched:
        with _connect() as conn:
            row = conn.execute(
                "SELECT ts FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 1",
                (asin, mkt, source),
            ).fetchone()
        if row and _day_of(row["ts"]) == day:
            continue
        try:
            if await _record_asin_one(asin, mkt, source):
                recorded_asin += 1
        except Exception:
            logger.debug("recorded_asin += 1 失败（旁路，已忽略）", exc_info=True)

    return {"day": day, "recorded_market": recorded_market, "recorded_asin": recorded_asin}


@router.post("/market-record")
async def market_record(data_source: str = "sorftime", _user: str = Depends(require_user)) -> dict:
    """Manual 'record now' — also suitable for an external cron / systemd timer."""
    return await run_due_recordings(data_source)


# ── Historical backfill via trend tools (monthly points) ──────────────────────

def _ts_for_day(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").timestamp() * 1000)


async def backfill_history(
    query: str, marketplace: str, data_source: str = "sorftime",
) -> dict:
    """Seed monthly history for one baseline: keyword_trend → market search
    volume; product_trend → est_sales for each watched ASIN (for attribution).
    Idempotent: replaces market points by (key,day) and re-inserts ASIN history
    after clearing pre-today snapshots."""
    source = _data_source(data_source)
    qk = _source_key(source, query.strip().lower())
    today = _today_key()

    custom = _custom(source)
    if custom:
        sv_series, sv_err = await custom.home_keyword_trend_series(query, marketplace)
    elif source == "sellersprite":
        sv_series, sv_err = await sellersprite_service.home_keyword_trend_series(query, marketplace)
    else:
        sv_series, sv_err = await market_traffic_service.fetch_keyword_trend_series(query, marketplace)
    market_points = 0
    with _connect() as conn:
        for day, sv in sv_series:
            if day == today:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO home_market_snapshot "
                "(query_key,marketplace,data_source,day,ts,search_volume,total_sales,avg_price) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (qk, marketplace, source, day, _ts_for_day(day), sv, None, None),
            )
            market_points += 1

    with _connect() as conn:
        watched = [r["asin"] for r in conn.execute(
            "SELECT DISTINCT asin FROM home_watch WHERE marketplace=?",
            (marketplace,),
        ).fetchall()]

    start_today = _ts_for_day(today)
    asin_points = 0
    asin_errors = 0
    for asin in watched:
        if custom:
            series, err = await custom.home_product_trend_series(asin, marketplace)
        elif source == "sellersprite":
            series, err = await sellersprite_service.home_product_trend_series(asin, marketplace)
        else:
            series, err = await market_traffic_service.fetch_product_trend_series(asin, marketplace)
        if err or not series:
            asin_errors += 1
            continue
        with _connect() as conn:
            conn.execute(
                "DELETE FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? AND ts < ?",
                (asin, marketplace, source, start_today),
            )
            for day, sales in series:
                if day == today:
                    continue
                conn.execute(
                    "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
                    (asin, marketplace, source, _ts_for_day(day),
                     json.dumps({"est_sales": sales}, ensure_ascii=False)),
                )
                asin_points += 1

    return {"market_points": market_points, "asin_points": asin_points,
            "asin_errors": asin_errors, "sv_error": sv_err}


class BackfillReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"


def _hist_products(report: Any) -> List[dict]:
    """Top-100 rows of a category_report_from_history answer."""
    from app.services.sorftime_service import record
    root = record(report)
    lst = root.get("top100_products") or root.get("Top100产品") or []
    return [p for p in lst if isinstance(p, dict)]


def _hist_day_metrics(report: Any) -> tuple:
    """From a single-day category_report_from_history → (total_sales, avg_price)."""
    from app.services.sorftime_service import record
    root = record(report)
    rep = root.get("category_stats_report") or root.get("类目统计报告") or {}
    total = _kx_num(
        _kx_pick(rep, "top100_monthly_sales_volume", "top100产品月销量")
    ) if isinstance(rep, dict) else None
    prices = [_kx_num(_kx_pick(p, "price", "价格")) for p in _hist_products(report)]
    prices = [x for x in prices if x]
    avg = round(sum(prices) / len(prices), 2) if prices else None
    return total, avg


class DailyBackfillReq(BaseModel):
    query: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    category: str = ""          # ASIN / nodeId / category name to resolve the node
    days: int = 31


@router.post("/market-daily-backfill")
async def market_daily_backfill(req: DailyBackfillReq, _user: str = Depends(require_user)) -> dict:
    """Backfill the last N days (≤31) of *daily* category total-sales / avg-price
    via category_report_from_history (per-day snapshots). Requires resolving the
    category node from `category` (ASIN reverse-lookup recommended). Search volume
    has no daily equivalent on Sorftime, so only sales/price get daily points."""
    source = _data_source(req.data_source)
    custom = _custom(source)
    if custom:
        # 日粒度类目历史依赖 Sorftime 的 category_report_from_history 这一个专用工具，
        # 没有通用等价物。自定义源走「导入历史」按月回填，不要在这里假装能填。
        return {
            "error": f"「{custom.name}」不支持近 31 天类目日历史回填；请使用“导入历史”按月回填",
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
    from app.services.sorftime_service import _make_client, _safe_call

    qk = _source_key(source, req.query.strip().lower())
    days = max(1, min(req.days, 31))
    async with _make_client() as client:
        node, name, source, rerr = await CS._resolve_node(client, (req.category or req.query), req.marketplace)
        if not node:
            return {"error": rerr or "无法解析类目节点（请提供该品类真实 ASIN 或 nodeId）",
                    "filled": 0, "node_id": "", "category_name": name}
        with _connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO home_market_node "
                "(mid,data_source,node_id,category_name,ts) VALUES (?,?,?,?,?)",
                (_source_key(source, f"{req.marketplace}:{req.query.strip().lower()}"), source,
                 node, name or "", int(time.time() * 1000)),
            )
            # Watched ASINs (own + competitor) in this marketplace — we'll fill
            # their daily sales from the same per-day Top100 (no extra calls).
            watched = {r["asin"] for r in conn.execute(
                "SELECT DISTINCT asin FROM home_watch WHERE marketplace=?",
                (req.marketplace,),
            ).fetchall()}
        filled = 0
        asin_daily = 0
        today = date.today()
        for i in range(days):
            d = (today - timedelta(days=i)).isoformat()
            _, rep, e = await _safe_call(client, "category_report_from_history",
                                         {"node_id": node, "start_date": d, "end_date": d, "amz_site": req.marketplace}, 1)
            if e or not isinstance(rep, dict):
                continue
            total, avg = _hist_day_metrics(rep)
            ts_d = _ts_for_day(d)
            with _connect() as conn:
                if total is not None or avg is not None:
                    row = conn.execute(
                        "SELECT search_volume FROM home_market_snapshot WHERE query_key=? AND marketplace=? "
                        "AND data_source=? AND day=?",
                        (qk, req.marketplace, source, d)).fetchone()
                    sv = row["search_volume"] if row else None
                    conn.execute(
                        "INSERT OR REPLACE INTO home_market_snapshot "
                        "(query_key,marketplace,data_source,day,ts,search_volume,total_sales,avg_price) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (qk, req.marketplace, source, d, int(time.time() * 1000), sv, total, avg))
                    filled += 1
                # Per-ASIN daily sales for any watched ASIN present in the Top100.
                if watched:
                    for p in _hist_products(rep):
                        a = p.get("ASIN") or p.get("asin")
                        if a in watched:
                            es = _kx_num(_kx_pick(p, "monthly_sales_volume", "月销量"))
                            if es is not None:
                                conn.execute(
                                    "DELETE FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                                    "AND ts>=? AND ts<?",
                                    (a, req.marketplace, source, ts_d, ts_d + 86400000))
                                conn.execute(
                                    "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) "
                                    "VALUES (?,?,?,?,?)",
                                    (a, req.marketplace, source, ts_d,
                                     json.dumps({"est_sales": es}, ensure_ascii=False)))
                                asin_daily += 1
    return {"error": None, "filled": filled, "asin_daily": asin_daily,
            "node_id": node, "category_name": name, "days": days, "data_source": source}


@router.post("/market-backfill")
async def market_backfill(req: BackfillReq, _user: str = Depends(require_user)) -> dict:
    if not req.query.strip():
        raise HTTPException(400, "query cannot be empty")
    return await backfill_history(req.query, req.marketplace, req.data_source)


# ── Keyword watchlist (server-side, synced across devices, cache-first) ───────

class KeywordIn(BaseModel):
    keyword: str
    marketplace: str = "US"
    data_source: str = "sorftime"
    label: str = ""


def _kw_id(keyword: str, marketplace: str, data_source: str = "sorftime") -> str:
    return _source_key(data_source, f"{marketplace}:{keyword.strip().lower()}")


@router.get("/keywords")
def list_keywords(data_source: str = "sorftime", _user: str = Depends(require_user)) -> List[dict]:
    source = _data_source(data_source)
    out: List[dict] = []
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,keyword,marketplace,data_source,label,ts,data,data_ts FROM home_keyword ORDER BY ts ASC",
        ).fetchall()
    for r in _dedup_rows(rows, _kw_key, source):
        # 缓存的数是哪家取的就只在哪家显示：当前源没有缓存时给空，界面会按当前源现取
        if r["data_source"] != source:
            r = {**r, "id": _kw_id(r["keyword"], r["marketplace"], source), "data": "", "data_ts": None}
        data = None
        if r["data"]:
            try:
                data = json.loads(r["data"])
            except Exception:
                data = None
        out.append({
            "id": r["id"], "keyword": r["keyword"], "marketplace": r["marketplace"],
            "data_source": source, "label": r["label"], "ts": r["ts"],
            "data": data, "data_ts": r["data_ts"],
        })
    return out


@router.post("/keyword")
def add_keyword(item: KeywordIn, _user: str = Depends(require_user)) -> dict:
    kw = item.keyword.strip()
    source = _data_source(item.data_source)
    if not kw:
        raise HTTPException(400, "keyword cannot be empty")
    kid = _kw_id(kw, item.marketplace, source)
    with _connect() as conn:
        # Don't clobber existing cached data on re-add. 别的数据源下已经有这个词也算已加
        exists = conn.execute(
            "SELECT 1 FROM home_keyword WHERE marketplace=? AND lower(trim(keyword))=?",
            (item.marketplace, kw.lower()),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO home_keyword (id,keyword,marketplace,data_source,label,ts,data,data_ts) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (kid, kw, item.marketplace, source, item.label.strip(), int(time.time() * 1000), "", None),
            )
    return {"id": kid}


@router.delete("/keyword/{kid}")
def delete_keyword(kid: str, _user: str = Depends(require_user)) -> dict:
    with _connect() as conn:
        row = conn.execute("SELECT keyword,marketplace FROM home_keyword WHERE id=?", (kid,)).fetchone()
        if row:
            conn.execute("DELETE FROM home_keyword WHERE marketplace=? AND lower(trim(keyword))=?",
                         (row["marketplace"], str(row["keyword"]).strip().lower()))
        else:
            # 界面拿到的可能是「当前源下还没缓存」时合成的 id（[源:]站点:词）：按里面的站点和词删
            m = re.search(r"(?:^|:)([A-Z]{2,3}):(.+)$", kid)
            if m:
                conn.execute("DELETE FROM home_keyword WHERE marketplace=? AND lower(trim(keyword))=?",
                             (m.group(1), m.group(2).strip().lower()))
            conn.execute("DELETE FROM home_keyword WHERE id=?", (kid,))
    return {"ok": True}


class KeywordPulseReq(BaseModel):
    keyword: str
    marketplace: str = "US"
    data_source: str = "sorftime"


@router.post("/keyword-pulse")
async def keyword_pulse(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    """Live keyword_detail + keyword_trend, cached server-side so subsequent
    tab opens read from cache (GET /keywords) without spending API quota."""
    kw = req.keyword.strip()
    source = _data_source(req.data_source)
    if not kw:
        raise HTTPException(400, "keyword cannot be empty")

    custom = _custom(source)
    if custom:
        result = await custom.home_keyword_pulse(kw, req.marketplace)
        detail = result.get("detail")
        detail_err = result.get("detail_error")
    elif source == "sellersprite":
        result = await sellersprite_service.home_keyword_pulse(kw, req.marketplace)
        detail = result.get("detail")
        detail_err = result.get("detail_error")
    else:
        from app.services.sorftime_service import _make_client, _safe_call
        async with _make_client() as client:
            detail_task = _safe_call(client, "keyword_detail",
                                     {"keyword": kw, "keyword_support_site": req.marketplace}, 1)
            trend_task = _safe_call(client, "keyword_trend",
                                    {"keyword": kw, "keyword_support_site": req.marketplace}, 2)
            (_, detail, detail_err), (_, trend, trend_err) = await asyncio.gather(detail_task, trend_task)
        result = {
            "keyword": kw, "marketplace": req.marketplace, "data_source": source,
            "detail": detail, "detail_error": detail_err,
            "trend": trend, "trend_error": trend_err,
        }
    # Cache only when we actually got the core detail.
    if detail and not detail_err:
        with _connect() as conn:
            kid = _kw_id(kw, req.marketplace, source)
            now = int(time.time() * 1000)
            exists = conn.execute("SELECT 1 FROM home_keyword WHERE id=?", (kid,)).fetchone()
            if exists:
                conn.execute("UPDATE home_keyword SET data=?, data_ts=? WHERE id=?",
                             (json.dumps(result, ensure_ascii=False), now, kid))
            else:
                conn.execute(
                    "INSERT INTO home_keyword (id,keyword,marketplace,data_source,label,ts,data,data_ts) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (kid, kw, req.marketplace, source, "", now,
                     json.dumps(result, ensure_ascii=False), now),
                )
    return result


# ── Expanded keywords (拓展词): related keywords + opportunity score ──────────

def _kx_num(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        s = str(v).replace(",", "").replace("$", "").replace("%", "").strip()
        return float(s) if s else None
    except Exception:
        return None


def _kx_pick(d: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, "", []):
            return d[k]
    return None


def _score_extends(items: List[dict], base: str) -> None:
    """Opportunity score 0-100 = 0.7·demand(log) + 0.3·CPC intent (relative to set).
    Marks `related` = shares a token with the base keyword."""
    vols = [i["monthly_search"] for i in items if isinstance(i.get("monthly_search"), (int, float))]
    cpcs = [i["cpc"] for i in items if isinstance(i.get("cpc"), (int, float))]
    maxv = max(vols) if vols else 1.0
    maxc = max(cpcs) if cpcs else 1.0
    base_tokens = {t for t in base.lower().split() if t}
    for i in items:
        v = i.get("monthly_search") or 0
        c = i.get("cpc") or 0
        voln = (math.log10(v + 1) / math.log10(maxv + 1)) if maxv > 1 else 0.0
        cpcn = (c / maxc) if maxc else 0.0
        i["score"] = round(100 * (0.7 * voln + 0.3 * cpcn))
        i["related"] = bool(base_tokens & {t for t in str(i.get("keyword", "")).lower().split() if t})


@router.post("/keyword-extends")
async def keyword_extends(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    """Fetch related/extended keywords (keyword_extends) + compute opportunity
    score. Cached server-side so reopening costs no quota."""
    kw = req.keyword.strip()
    source = _data_source(req.data_source)
    if not kw:
        raise HTTPException(400, "keyword cannot be empty")
    custom = _custom(source)
    if custom:
        items, err = await custom.home_keyword_extends(kw, req.marketplace)
    elif source == "sellersprite":
        items, err = await sellersprite_service.home_keyword_extends(kw, req.marketplace)
    else:
        from app.services.sorftime_service import _make_client, _safe_call, rows
        async with _make_client() as client:
            _, res, err = await _safe_call(client, "keyword_extends",
                                           {"keyword": kw, "keyword_support_site": req.marketplace}, 1)
        items = []
        if not err:
            for x in rows(res):
                k = _kx_pick(x, "关键词", "keyword")
                if not k or str(k).strip().lower() == kw.lower():
                    continue
                items.append({
                    "keyword": k,
                    "monthly_search": _kx_num(_kx_pick(x, "月搜索量", "monthly_search_volume",
                                                       "monthlySearches")),
                    "cpc": _kx_num(_kx_pick(x, "cpc推荐竞价", "推荐cpc竞价",
                                            "recommended_cpc_bid", "cpc")),
                    "seasonality": _kx_pick(x, "季节性", "seasonality"),
                    "evidence_sales": None,
                })
    if err or not items:
        return {
            "keyword": kw, "marketplace": req.marketplace, "data_source": source,
            "error": err or "无拓展词", "items": [], "ts": None,
        }
    _score_extends(items, kw)
    items.sort(key=lambda i: i.get("score", 0), reverse=True)

    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_keyword_extends "
            "(id,keyword,marketplace,data_source,ts,data) VALUES (?,?,?,?,?,?)",
            (_kw_id(kw, req.marketplace, source), kw, req.marketplace, source, now,
             json.dumps(items, ensure_ascii=False)),
        )
    return {
        "keyword": kw, "marketplace": req.marketplace, "data_source": source,
        "error": None, "items": items, "ts": now,
    }


@router.get("/keyword-extends")
def keyword_extends_cached(
    keyword: str, marketplace: str = "US", data_source: str = "sorftime",
    _user: str = Depends(require_user),
) -> dict:
    """Cached extended keywords — no provider call."""
    source = _data_source(data_source)
    with _connect() as conn:
        row = conn.execute(
            "SELECT ts,data FROM home_keyword_extends WHERE id=? AND data_source=?",
            (_kw_id(keyword, marketplace, source), source),
        ).fetchone()
    if not row:
        return {"keyword": keyword, "marketplace": marketplace, "items": [], "ts": None}
    try:
        return {"keyword": keyword, "marketplace": marketplace, "items": json.loads(row["data"]), "ts": row["ts"]}
    except Exception:
        return {"keyword": keyword, "marketplace": marketplace, "items": [], "ts": None}


@router.post("/keyword-extends-sales")
async def keyword_extends_sales(req: KeywordPulseReq, _user: str = Depends(require_user)) -> dict:
    """Deep order-evidence: for the top extended keywords (by score) lacking it,
    pull keyword_search_results and record the median monthly sales of the top
    products — an evidence that the keyword actually drives orders. Up to 8
    extra Sorftime calls."""
    kw = req.keyword.strip()
    source = _data_source(req.data_source)
    kid = _kw_id(kw, req.marketplace, source)
    with _connect() as conn:
        row = conn.execute(
            "SELECT data FROM home_keyword_extends WHERE id=? AND data_source=?", (kid, source),
        ).fetchone()
    if not row:
        raise HTTPException(400, "先拉取拓展词")
    try:
        items: List[dict] = json.loads(row["data"])
    except Exception:
        items = []

    targets = [i for i in sorted(items, key=lambda x: x.get("score", 0), reverse=True)
               if i.get("evidence_sales") is None][:8]

    custom = _custom(source)
    if custom:
        for it in targets:
            evidence = await custom.home_keyword_purchase_evidence(
                str(it.get("keyword") or ""), req.marketplace,
            )
            if evidence is not None:
                it["evidence_sales"] = round(evidence)
    elif source == "sellersprite":
        for it in targets:
            evidence = await sellersprite_service.home_keyword_purchase_evidence(
                str(it.get("keyword") or ""), req.marketplace,
            )
            if evidence is not None:
                it["evidence_sales"] = round(evidence)
    else:
        from app.services.sorftime_service import _make_client, _safe_call, rows
        async with _make_client() as client:
            for it in targets:
                try:
                    _, sr, err = await _safe_call(
                        client, "keyword_search_results",
                        {"keyword": it["keyword"], "keyword_support_site": req.marketplace}, 1,
                    )
                    if not err:
                        sales = sorted(
                            [s for s in (
                                _kx_num(_kx_pick(p, "本产品月销量", "monthly_sales_volume"))
                                for p in rows(sr)
                            ) if s],
                            reverse=True,
                        )[:10]
                        if sales:
                            mid = (
                                sales[len(sales) // 2]
                                if len(sales) % 2
                                else (sales[len(sales) // 2 - 1] + sales[len(sales) // 2]) / 2
                            )
                            it["evidence_sales"] = round(mid)
                except Exception:
                    logger.debug("_ 失败（旁路，已忽略）", exc_info=True)

    now = int(time.time() * 1000)
    with _connect() as conn:
        conn.execute("UPDATE home_keyword_extends SET data=?, ts=? WHERE id=?",
                     (json.dumps(items, ensure_ascii=False), now, kid))
    return {
        "keyword": kw, "marketplace": req.marketplace, "data_source": source,
        "error": None, "items": items, "ts": now,
    }
