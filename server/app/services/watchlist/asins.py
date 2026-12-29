"""ASIN 监控：清单增删、拉一次最新快照（pulse）、快照列表、异动提醒、后台记录一笔。

Live version: each pulse fetches the ASIN now, stores a snapshot, and returns the
change vs the previous stored snapshot. The watchlist and snapshot tables live
server-side so the scheduled recorder reuses them with zero client changes.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from app.core.errors import ServiceError
from app.services import asin_pulse_service, sellersprite_service
from app.services.asin_pulse_service import SNAPSHOT_METRICS
from app.services.watchlist import store
from app.services.watchlist.sources import custom, data_source


# ── Watchlist CRUD ────────────────────────────────────────────────────────────

def list_watch(source_value: str = "sorftime") -> List[dict]:
    source = data_source(source_value)
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,asin,marketplace,data_source,kind,label,ts FROM home_watch ORDER BY ts ASC",
        ).fetchall()
    # 返回给界面的 data_source 是「现在按哪家取数」，不是这一项当初在哪家加的
    return [{**r, "data_source": source} for r in store.dedup_rows(rows, store.watch_key, source)]


def add_watch(asin: str, marketplace: str = "US", source_value: str = "sorftime",
              kind: str = "competitor", label: str = "") -> dict:
    asin = asin.strip().upper()
    source = data_source(source_value)
    if not asin:
        raise ServiceError(400, "asin cannot be empty")
    if kind not in ("competitor", "own"):
        raise ServiceError(400, "kind must be competitor or own")
    label = label.strip()
    wid = store.source_key(source, f"{kind}:{marketplace}:{asin}")
    with store.connect() as conn:
        # 别的数据源下已经在盯：沿用那一行，不再复制一份（清单是共享的）
        existing = conn.execute(
            "SELECT id FROM home_watch WHERE asin=? AND marketplace=? AND kind=? "
            "ORDER BY (data_source=?) DESC, ts ASC LIMIT 1",
            (asin, marketplace, kind, source),
        ).fetchone()
        if existing:
            if label:
                conn.execute("UPDATE home_watch SET label=? WHERE asin=? AND marketplace=? AND kind=?",
                             (label, asin, marketplace, kind))
            store.remember_watch_source(conn, asin, marketplace, kind, source, label)
            return {"id": existing["id"]}
        conn.execute(
            "INSERT OR REPLACE INTO home_watch (id,asin,marketplace,data_source,kind,label,ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (wid, asin, marketplace, source, kind, label, int(time.time() * 1000)),
        )
    return {"id": wid}


def delete_watch(wid: str) -> dict:
    with store.connect() as conn:
        row = conn.execute("SELECT asin,marketplace,kind FROM home_watch WHERE id=?", (wid,)).fetchone()
        if row:   # 所有数据源下的同一项一起删，不然换个源它又冒出来
            conn.execute("DELETE FROM home_watch WHERE asin=? AND marketplace=? AND kind=?",
                         (row["asin"], row["marketplace"], row["kind"]))
        else:
            conn.execute("DELETE FROM home_watch WHERE id=?", (wid,))
    return {"ok": True}


# ── Snapshots + delta ─────────────────────────────────────────────────────────

def compute_delta(curr: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-metric numeric delta (curr - prev). Missing/None on either side → None."""
    out: Dict[str, Any] = {}
    if not prev:
        return out
    for m in SNAPSHOT_METRICS:
        c, p = curr.get(m), prev.get(m)
        if isinstance(c, (int, float)) and isinstance(p, (int, float)):
            out[m] = round(c - p, 4)
    return out


async def _fetch_pulse(asin: str, marketplace: str, source: str) -> dict:
    provider = custom(source)
    if provider:
        return await provider.home_asin_pulse(asin, marketplace)
    if source == "sellersprite":
        return await sellersprite_service.home_asin_pulse(asin, marketplace)
    return await asin_pulse_service.fetch_asin_pulse(
        asin, marketplace, known_image=store.known_image(asin, marketplace, source))


async def pulse(asin: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    asin = asin.strip().upper()
    source = data_source(source_value)
    if not asin:
        raise ServiceError(400, "asin cannot be empty")

    pulse_data = await _fetch_pulse(asin, marketplace, source)
    pulse_data["data_source"] = source

    # Persist a snapshot only when the core fetch succeeded.
    metrics = asin_pulse_service.snapshot_payload(pulse_data)

    delta: Dict[str, Any] = {}
    prev_ts: Optional[int] = None
    from app.services.data_gateway import routing
    if source not in routing.WEB and not pulse_data.get("error"):
        with store.connect() as conn:
            # 用这家成功拉过一次：清单里有这个 ASIN 的话，记下这家也要每天记录
            for k in conn.execute("SELECT DISTINCT kind, label FROM home_watch WHERE asin=? AND marketplace=?",
                                  (asin, marketplace)).fetchall():
                store.remember_watch_source(conn, asin, marketplace, k["kind"], source, k["label"] or "")
            prev = store.latest_metrics(conn, asin, marketplace, source)
            delta = compute_delta(metrics, prev)
            now = int(time.time() * 1000)
            conn.execute(
                "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
                (asin, marketplace, source, now, json.dumps(metrics, ensure_ascii=False)),
            )
            store.trim_snapshots(conn, asin, marketplace, source)
            prow = conn.execute(
                "SELECT ts FROM home_snapshot WHERE asin=? AND marketplace=? AND data_source=? "
                "ORDER BY ts DESC LIMIT 1 OFFSET 1",
                (asin, marketplace, source),
            ).fetchone()
            prev_ts = prow["ts"] if prow else None

    return {"current": pulse_data, "delta": delta, "prev_ts": prev_ts}


async def record_asin_one(asin: str, marketplace: str, source_value: str = "sorftime") -> bool:
    """后台每日记录：拉一次、存一笔快照。失败返回 False，不抛。"""
    source = data_source(source_value)
    from app.services.data_gateway.member import LABELS
    if source in LABELS:
        # 不能把旧的会员数据记作今天刚采集的新样本。
        return False
    pulse_data = await _fetch_pulse(asin, marketplace, source)
    if pulse_data.get("error"):
        return False
    metrics = asin_pulse_service.snapshot_payload(pulse_data)
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO home_snapshot (asin,marketplace,data_source,ts,metrics) VALUES (?,?,?,?,?)",
            (asin, marketplace, source, int(time.time() * 1000), json.dumps(metrics, ensure_ascii=False)),
        )
        store.trim_snapshots(conn, asin, marketplace, source)
    return True


def watch_snapshots(source_value: str = "sorftime") -> List[dict]:
    """Latest stored snapshot per watched ASIN — no provider call. Powers the
    cache-first card render so opening a tab costs zero API quota."""
    source = data_source(source_value)
    from app.services.data_gateway import routing, views
    preview = views.Preview(source, routing.ASIN) if source in routing.WEB else None
    out: List[dict] = []
    with store.connect() as conn:
        watch = store.dedup_rows(conn.execute(
            "SELECT id,asin,marketplace,data_source,kind,label,ts FROM home_watch ORDER BY ts ASC",
        ).fetchall(), store.watch_key, source)
        for w in watch:
            if preview:
                card, stamp = preview.read(w["asin"], w["marketplace"])
                out.append({
                    "id": w["id"], "asin": w["asin"], "marketplace": w["marketplace"],
                    "data_source": source, "kind": w["kind"], "label": w["label"],
                    "ts": stamp, "metrics": {k: v for k, v in card.items()
                                              if k not in {"error", "marketplace", "data_source", "raw_report"}
                                              and v is not None} if card else {},
                })
                continue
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
    if preview:
        preview.verify()
    return out


# ── Alerts (recent significant changes across the watchlist) ──────────────────

# Minimum absolute change for a metric to count as an alert-worthy move.
ALERT_THRESHOLD = {
    "price": 0.01,
    "bsr": 1,
    "est_sales": 1,
    "review_count": 1,
    "rating": 0.1,
    "inventory": 1,
}


def alerts(source_value: str = "sorftime") -> List[dict]:
    """For each watched ASIN, diff its two most recent snapshots and surface
    metrics that moved beyond their threshold. Sparse until ≥2 snapshots
    exist per ASIN — that's expected in the live (no background poller) mode."""
    source = data_source(source_value)
    out: List[dict] = []
    with store.connect() as conn:
        watch = store.dedup_rows(conn.execute(
            "SELECT asin,marketplace,kind,label,data_source FROM home_watch ORDER BY ts ASC",
        ).fetchall(), store.watch_key, source)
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
                if abs(diff) < ALERT_THRESHOLD.get(m, 0):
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


# ── ASIN 详情页：一个 ASIN 的监控全貌 ────────────────────────────────────────

#: 折线图要的指标。和 Sorftime 快照的字段名一致。
SERIES_KEYS = ("price", "bsr", "est_sales", "rating", "review_count")
#: 视为「变化」的最小幅度（与告警阈值同一口径）。
CHANGE_MIN = {"price": 0.01, "bsr": 1, "est_sales": 1, "review_count": 1, "rating": 0.1}


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x


def asin_history(asin: str, marketplace: str = "") -> Dict[str, Any]:
    """一个 ASIN 在监控里的全部记录：清单行、快照折线、最新值、相邻快照间的明显变化。
    只读本地库，不发起外部调用（ASIN 详情页用）。"""
    with store.connect() as conn:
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
        for k in SERIES_KEYS:
            point[k] = _num(m.get(k))
        history.append(point)
        latest = {"ts": row["ts"], "marketplace": row["marketplace"],
                  "data_source": row["data_source"], "metrics": m}

    # 相邻两次快照之间的明显变化，最新的在前。
    changes: List[Dict[str, Any]] = []
    for prev, cur in zip(history, history[1:]):
        if prev["marketplace"] != cur["marketplace"]:
            continue
        for k in SERIES_KEYS:
            a, b = prev.get(k), cur.get(k)
            if a is None or b is None or abs(b - a) < CHANGE_MIN[k]:
                continue
            changes.append({"ts": cur["ts"], "metric": k, "from": a, "to": b})
    changes.reverse()
    return {"watch": watch, "history": history, "latest": latest, "changes": changes[:20]}


#: 异动指标的中文名（收件箱、自动化页、报告引擎同一份）
METRIC_ZH = {"price": "价格", "bsr": "大类排名", "est_sales": "预估月销",
             "rating": "评分", "review_count": "评论数", "inventory": "库存"}


def _ms(ts: Any) -> int:
    """秒（float）或毫秒（int）统一成毫秒。"""
    try:
        x = float(ts)
    except (TypeError, ValueError):
        return 0
    return int(x if x > 1e12 else x * 1000)


def recent_alert_items(window_s: float = 7 * 86400) -> List[Dict[str, Any]]:
    """近 ``window_s`` 秒的 ASIN 异动，整理成收件箱条目的形状（id / kind / level / title / body / ts / link）。

    原是 inbox_service._alerts；自动化页和报告引擎也要同一份口径，却不该为此依赖收件箱
    （收件箱聚合它们，反过来就绕成循环。2026-12-08 解耦整改，见 ADR-0062）。"""
    out = []
    cutoff = (time.time() - window_s) * 1000
    for src in ("sorftime", "sellersprite"):
        try:
            rows = alerts(src)
        except Exception:   # noqa: BLE001 — 某个数据源没配过，跳过即可
            continue
        for a in rows:
            ts = _ms(a.get("ts"))
            if ts and ts < cutoff:
                continue
            metric = str(a.get("metric") or "")
            asin = str(a.get("asin") or "")
            own = a.get("kind") == "own"
            out.append({
                "id": f"alert:{src}:{asin}:{a.get('marketplace')}:{metric}:{ts}",
                "kind": "alert", "level": "warn" if own else "info",
                "title": f"{'自有' if own else '竞品'} {a.get('label') or asin} · {METRIC_ZH.get(metric, metric)}变了",
                "body": f"{a.get('from')} → {a.get('to')}（{a.get('marketplace')}）",
                "ts": ts,
                "link": f"/asin/{asin}?marketplace={a.get('marketplace') or ''}",
            })
    return out
