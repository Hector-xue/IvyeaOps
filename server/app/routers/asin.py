"""ASIN 详情：同一个 ASIN 散在各板块的东西收到一页。

体检时数过：一个 ASIN 的信息分散在 自有 ASIN / 竞品监控 / Listing 工作台 /
ASIN 深度审计 / 深度分析历史 五个地方，再加上领星那边的利润和库存。这里**只读
已有的存储**，不发起任何新的外部调用 —— 打开一个详情页不该替用户烧 Sorftime
或领星的配额。要最新数据，详情页上有「刷新」按钮，走的是原来那条按需拉取的接口。

各来源读失败互不影响：哪一块读不到就把那一块的错误放进 ``errors``，其余照常返回。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import current_user, require_user

logger = logging.getLogger("ivyea.routers.asin")
router = APIRouter()

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")

#: 折线图要的指标。和 home 监控里 Sorftime 快照的字段名一致。
_SERIES_KEYS = ("price", "bsr", "est_sales", "rating", "review_count")
#: 视为「变化」的最小幅度（与 home 告警阈值同一口径）。
_CHANGE_MIN = {"price": 0.01, "bsr": 1, "est_sales": 1, "review_count": 1, "rating": 0.1}


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x


def _is_admin() -> bool:
    cu = current_user.get()
    return bool(cu and cu.get("role") == "admin")


def _monitor(asin: str, marketplace: str) -> Dict[str, Any]:
    from app.routers import home as _home
    with _home._connect() as conn:
        watch = [dict(r) for r in conn.execute(
            "SELECT id, asin, marketplace, data_source, kind, label, ts FROM home_watch "
            "WHERE asin=? ORDER BY ts ASC", (asin,)).fetchall()]
        params: List[Any] = [asin]
        sql = ("SELECT ts, marketplace, data_source, metrics FROM home_snapshot WHERE asin=?")
        if marketplace:
            sql += " AND marketplace=?"
            params.append(marketplace)
        sql += " ORDER BY ts DESC LIMIT 180"
        snaps = conn.execute(sql, params).fetchall()

    history: List[Dict[str, Any]] = []
    latest: Dict[str, Any] = {}
    for row in reversed(snaps):
        try:
            m = json.loads(row["metrics"] or "{}")
        except Exception:
            m = {}
        point = {"ts": row["ts"], "marketplace": row["marketplace"], "data_source": row["data_source"]}
        for k in _SERIES_KEYS:
            point[k] = _num(m.get(k))
        history.append(point)
        latest = {"ts": row["ts"], "marketplace": row["marketplace"],
                  "data_source": row["data_source"], "metrics": m}

    # 相邻两次快照之间的明显变化，最新的在前。
    changes: List[Dict[str, Any]] = []
    for prev, cur in zip(history, history[1:]):
        if prev["marketplace"] != cur["marketplace"]:
            continue
        for k in _SERIES_KEYS:
            a, b = prev.get(k), cur.get(k)
            if a is None or b is None or abs(b - a) < _CHANGE_MIN[k]:
                continue
            changes.append({"ts": cur["ts"], "metric": k, "from": a, "to": b})
    changes.reverse()
    return {"watch": watch, "history": history, "latest": latest, "changes": changes[:20]}


def _listing(asin: str) -> List[Dict[str, Any]]:
    from app.routers.listing.common import _db
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT id, asin, marketplace, status, title, created_at, updated_at "
            "FROM listing_projects WHERE upper(asin)=? ORDER BY updated_at DESC LIMIT 20",
            (asin,)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _analyses(asin: str) -> List[Dict[str, Any]]:
    from app.routers import deep_analysis as _da
    conn = _da._history_connect()
    try:
        rows = conn.execute(
            "SELECT id, tool, title, query, country, ts FROM deep_history "
            "WHERE upper(query) LIKE ? ORDER BY ts DESC LIMIT 20", (f"%{asin}%",)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _audits(asin: str) -> List[Dict[str, Any]]:
    from app.services import asin_audit
    out = []
    for j in asin_audit.list_jobs(limit=100):
        if str(j.get("asin") or "").upper() != asin:
            continue
        out.append({k: j.get(k) for k in ("job_id", "asin", "marketplace", "status",
                                           "created_at", "finished_at", "mode")})
        if len(out) >= 10:
            break
    return out


@router.get("/{asin}")
def asin_detail(asin: str, marketplace: str = "", _user: Any = Depends(require_user)) -> Dict[str, Any]:
    asin = (asin or "").strip().upper()
    if not ASIN_RE.match(asin):
        raise HTTPException(400, "ASIN 应为 10 位字母或数字，例如 B0CB3Y1C5J")
    marketplace = (marketplace or "").strip().upper()

    errors: Dict[str, str] = {}
    result: Dict[str, Any] = {"asin": asin, "marketplace": marketplace}

    def run(key: str, fn, default):
        try:
            result[key] = fn()
        except Exception as exc:   # 一块读不到不拖垮整页
            logger.warning("asin %s: %s 读取失败：%s", asin, key, exc)
            errors[key] = str(exc)
            result[key] = default

    run("monitor", lambda: _monitor(asin, marketplace),
        {"watch": [], "history": [], "latest": {}, "changes": []})
    run("listing", lambda: _listing(asin), [])
    run("analyses", lambda: _analyses(asin), [])
    run("audits", lambda: _audits(asin), [])
    # 店铺经营数据（领星）只给管理员 —— 与 /api/cockpit、/api/store 同一道闸。
    if _is_admin():
        from app.services import store_insights_service as _store
        run("store", lambda: _store.cached_for_asin(asin),
            {"inventory": [], "profit": [], "inventory_synced_at": "", "profit_synced_at": ""})
    result["errors"] = errors
    return result
