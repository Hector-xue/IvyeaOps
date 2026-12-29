"""类目大盘分析：TOP 榜 + 排名异动 + 结果缓存 + 商品主图补全。"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from typing import Any, Dict, List

from app.core.errors import ServiceError
from app.services import category_service, sellersprite_service
from app.services.watchlist import store
from app.services.watchlist.sources import custom, data_source

logger = logging.getLogger("ivyea.services.watchlist.category")

MOVER_THRESHOLD = 5          # min rank positions changed to count as a mover
CAT_SNAPSHOT_MAX = 60


def category_movers(
    conn: sqlite3.Connection, node_id: str, marketplace: str, curr: Dict[str, int],
    data_source_: str = "sorftime",
) -> Dict[str, Any]:
    """Diff current {asin: rank} against the last stored snapshot."""
    row = conn.execute(
        "SELECT ranks FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? "
        "ORDER BY ts DESC LIMIT 1",
        (node_id, marketplace, data_source_),
    ).fetchone()
    if not row:
        return {"new_entrants": [], "movers": [], "has_baseline": False}
    try:
        prev: Dict[str, int] = json.loads(row["ranks"])
    except Exception:
        return {"new_entrants": [], "movers": [], "has_baseline": False}

    return rank_changes(prev, curr)


def rank_changes(prev: Dict[str, int], curr: Dict[str, int]) -> Dict[str, Any]:
    """同一来源、同一观察范围的两次排行比较。"""
    if not prev:
        return {"new_entrants": [], "movers": [], "has_baseline": False}
    new_entrants = [a for a in curr if a not in prev][:15]
    movers: List[Dict[str, Any]] = []
    for asin, rank in curr.items():
        if asin in prev:
            diff = rank - prev[asin]          # negative = climbed (lower rank #)
            if abs(diff) >= MOVER_THRESHOLD:
                movers.append({"asin": asin, "from": prev[asin], "to": rank, "diff": diff})
    movers.sort(key=lambda m: abs(m["diff"]), reverse=True)
    return {"new_entrants": new_entrants, "movers": movers[:15], "has_baseline": True}


async def analyze(query: str, marketplace: str = "US", source_value: str = "sorftime",
                  mode: str = "category") -> dict:
    if not query.strip():
        raise ServiceError(400, "query cannot be empty")

    source = data_source(source_value)
    mode = mode if mode in ("category", "keyword") else "category"
    provider = custom(source)
    data = (
        await provider.home_category(query, marketplace, mode) if provider
        else await sellersprite_service.home_category(query, marketplace, mode)
        if source == "sellersprite"
        else await category_service.fetch_category(query, marketplace, mode)
    )
    data["data_source"] = source

    # Rank movers only make sense for a stable category node (category mode).
    changes: Dict[str, Any] = {"new_entrants": [], "movers": [], "has_baseline": False}
    if mode == "category" and not data.get("error") and data.get("top") and data.get("node_id"):
        node_id = data["node_id"]
        curr = category_service.rank_map(data["top"])
        with store.connect() as conn:
            changes = category_movers(conn, node_id, marketplace, curr, source)
            conn.execute(
                "INSERT INTO home_category_snapshot (node_id,marketplace,data_source,ts,ranks) "
                "VALUES (?,?,?,?,?)",
                (node_id, marketplace, source, int(time.time() * 1000), json.dumps(curr, ensure_ascii=False)),
            )
            conn.execute(
                "DELETE FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? AND id NOT IN "
                "(SELECT id FROM home_category_snapshot WHERE node_id=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT ?)",
                (node_id, marketplace, source, node_id, marketplace, source, CAT_SNAPSHOT_MAX),
            )

    pool = data.pop("image_pool", None) or []       # 全部商品的主图（不只前 30）：只记进本地，不进结果缓存
    if not data.get("error") and (data.get("top") or pool):
        top = data.get("top") or []
        with store.connect() as conn:
            store.remember_images(conn, [*pool, *top], marketplace)
            store.fill_images(conn, top, marketplace)
        # 搜索排行的接口不带图：本地也没记过的，按 ASIN 补一次（Sorftime 每个 1 点，记下后不再花）
        missing = [p["asin"] for p in top if p.get("asin") and not p.get("image")]
        if missing and source == "sorftime":
            try:
                found = await category_service.fetch_images(missing, marketplace)
            except Exception as exc:  # noqa: BLE001 —— 补图失败不影响榜单本身
                logger.warning("TOP 榜补图失败: %s", exc)
                found = {}
            if found:
                for p in top:
                    img = found.get(str(p.get("asin") or "").upper())
                    if img and not p.get("image"):
                        p["image"] = img
                with store.connect() as conn:
                    store.remember_images(conn, [{"asin": a, "image": u} for a, u in found.items()], marketplace)

    result = {**data, "changes": changes}
    # Cache per (mode, query) so reopening shows it without re-analyzing.
    if not data.get("error"):
        with store.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO home_category_result "
                "(query_key,marketplace,data_source,ts,data) VALUES (?,?,?,?,?)",
                (store.source_key(source, f"{mode}:{query.strip().lower()}"), marketplace,
                 source, int(time.time() * 1000), json.dumps(result, ensure_ascii=False)),
            )
    return result


def cached_result(query: str, marketplace: str = "US", mode: str = "category",
                  source_value: str = "sorftime") -> dict:
    """Last cached category analysis — no provider call."""
    source = data_source(source_value)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT ts,data FROM home_category_result WHERE query_key=? AND marketplace=? AND data_source=?",
            (store.source_key(source, f"{mode}:{query.strip().lower()}"), marketplace, source),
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
            with store.connect() as conn:
                store.fill_images(conn, cached["top"], marketplace)
        except sqlite3.Error:
            pass
    return {"cached": cached, "ts": row["ts"]}
