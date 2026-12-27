"""关键词监控：清单、详情+趋势（带缓存）、拓展词与机会分、出单证据。"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional

from app.core.errors import ServiceError
from app.services import sellersprite_service
from app.services.watchlist import store
from app.services.watchlist.sources import custom, data_source

logger = logging.getLogger("ivyea.services.watchlist.keywords")


# ── Keyword watchlist (server-side, synced across devices, cache-first) ───────

def list_keywords(source_value: str = "sorftime") -> List[dict]:
    source = data_source(source_value)
    from app.services.data_gateway import routing, views
    preview = views.Preview(source, routing.KEYWORD) if source in routing.WEB else None
    out: List[dict] = []
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,keyword,marketplace,data_source,label,ts,data,data_ts FROM home_keyword ORDER BY ts ASC",
        ).fetchall()
    for r in store.dedup_rows(rows, store.kw_key, source):
        # 缓存的数是哪家取的就只在哪家显示：当前源没有缓存时给空，界面会按当前源现取
        if r["data_source"] != source:
            r = {**r, "id": store.kw_id(r["keyword"], r["marketplace"], source), "data": "", "data_ts": None}
        data = None
        if preview:
            data, stamp = preview.read(r["keyword"], r["marketplace"])
            r = {**r, "data_ts": stamp}
        elif r["data"]:
            try:
                data = json.loads(r["data"])
            except Exception:
                data = None
        out.append({
            "id": r["id"], "keyword": r["keyword"], "marketplace": r["marketplace"],
            "data_source": source, "label": r["label"], "ts": r["ts"],
            "data": data, "data_ts": r["data_ts"],
        })
    if preview:
        preview.verify()
    return out


def add_keyword(keyword: str, marketplace: str = "US", source_value: str = "sorftime", label: str = "") -> dict:
    kw = keyword.strip()
    source = data_source(source_value)
    if not kw:
        raise ServiceError(400, "keyword cannot be empty")
    kid = store.kw_id(kw, marketplace, source)
    with store.connect() as conn:
        # Don't clobber existing cached data on re-add. 别的数据源下已经有这个词也算已加
        exists = conn.execute(
            "SELECT 1 FROM home_keyword WHERE marketplace=? AND watch_text(keyword)=?",
            (marketplace, kw.lower()),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO home_keyword (id,keyword,marketplace,data_source,label,ts,data,data_ts) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                (kid, kw, marketplace, source, label.strip(), int(time.time() * 1000), "", None),
            )
    return {"id": kid}


def delete_keyword(kid: str) -> dict:
    with store.connect() as conn:
        row = conn.execute("SELECT keyword,marketplace FROM home_keyword WHERE id=?", (kid,)).fetchone()
        if row:
            conn.execute("DELETE FROM home_keyword WHERE marketplace=? AND watch_text(keyword)=?",
                         (row["marketplace"], str(row["keyword"]).strip().lower()))
        else:
            # 界面拿到的可能是「当前源下还没缓存」时合成的 id（[源:]站点:词）：按里面的站点和词删
            m = re.search(r"(?:^|:)([A-Z]{2,3}):(.+)$", kid)
            if m:
                conn.execute("DELETE FROM home_keyword WHERE marketplace=? AND watch_text(keyword)=?",
                             (m.group(1), m.group(2).strip().lower()))
            conn.execute("DELETE FROM home_keyword WHERE id=?", (kid,))
    return {"ok": True}


async def keyword_pulse(keyword: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    """Live keyword_detail + keyword_trend, cached server-side so subsequent
    tab opens read from cache (list_keywords) without spending API quota."""
    kw = keyword.strip()
    source = data_source(source_value)
    if not kw:
        raise ServiceError(400, "keyword cannot be empty")

    provider = custom(source)
    if provider:
        result = await provider.home_keyword_pulse(kw, marketplace)
        detail = result.get("detail")
        detail_err = result.get("detail_error")
    elif source == "sellersprite":
        result = await sellersprite_service.home_keyword_pulse(kw, marketplace)
        detail = result.get("detail")
        detail_err = result.get("detail_error")
    else:
        from app.services.sorftime_service import _make_client, _safe_call
        async with _make_client() as client:
            detail_task = _safe_call(client, "keyword_detail",
                                     {"keyword": kw, "keyword_support_site": marketplace}, 1)
            trend_task = _safe_call(client, "keyword_trend",
                                    {"keyword": kw, "keyword_support_site": marketplace}, 2)
            (_, detail, detail_err), (_, trend, trend_err) = await asyncio.gather(detail_task, trend_task)
        result = {
            "keyword": kw, "marketplace": marketplace, "data_source": source,
            "detail": detail, "detail_error": detail_err,
            "trend": trend, "trend_error": trend_err,
        }
    # Cache only when we actually got the core detail.
    from app.services.data_gateway import routing
    if source not in routing.WEB and detail and not detail_err:
        with store.connect() as conn:
            kid = store.kw_id(kw, marketplace, source)
            now = int(time.time() * 1000)
            exists = conn.execute("SELECT 1 FROM home_keyword WHERE id=?", (kid,)).fetchone()
            if exists:
                conn.execute("UPDATE home_keyword SET data=?, data_ts=? WHERE id=?",
                             (json.dumps(result, ensure_ascii=False), now, kid))
            else:
                conn.execute(
                    "INSERT INTO home_keyword (id,keyword,marketplace,data_source,label,ts,data,data_ts) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (kid, kw, marketplace, source, "", now,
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


def score_extends(items: List[dict], base: str) -> None:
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


async def refresh_extends(keyword: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    """Fetch related/extended keywords (keyword_extends) + compute opportunity
    score. Cached server-side so reopening costs no quota."""
    kw = keyword.strip()
    source = data_source(source_value)
    if not kw:
        raise ServiceError(400, "keyword cannot be empty")
    provider = custom(source)
    if provider:
        items, err = await provider.home_keyword_extends(kw, marketplace)
    elif source == "sellersprite":
        items, err = await sellersprite_service.home_keyword_extends(kw, marketplace)
    else:
        from app.services.sorftime_service import _make_client, _safe_call, rows
        async with _make_client() as client:
            _, res, err = await _safe_call(client, "keyword_extends",
                                           {"keyword": kw, "keyword_support_site": marketplace}, 1)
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
            "keyword": kw, "marketplace": marketplace, "data_source": source,
            "error": err or "无拓展词", "items": [], "ts": None,
        }
    score_extends(items, kw)
    items.sort(key=lambda i: i.get("score", 0), reverse=True)

    now = int(time.time() * 1000)
    with store.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO home_keyword_extends "
            "(id,keyword,marketplace,data_source,ts,data) VALUES (?,?,?,?,?,?)",
            (store.kw_id(kw, marketplace, source), kw, marketplace, source, now,
             json.dumps(items, ensure_ascii=False)),
        )
    return {
        "keyword": kw, "marketplace": marketplace, "data_source": source,
        "error": None, "items": items, "ts": now,
    }


def cached_extends(keyword: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    """Cached extended keywords — no provider call."""
    source = data_source(source_value)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT ts,data FROM home_keyword_extends WHERE id=? AND data_source=?",
            (store.kw_id(keyword, marketplace, source), source),
        ).fetchone()
    if not row:
        return {"keyword": keyword, "marketplace": marketplace, "items": [], "ts": None}
    try:
        return {"keyword": keyword, "marketplace": marketplace, "items": json.loads(row["data"]), "ts": row["ts"]}
    except Exception:
        return {"keyword": keyword, "marketplace": marketplace, "items": [], "ts": None}


async def extends_sales_evidence(keyword: str, marketplace: str = "US", source_value: str = "sorftime") -> dict:
    """Deep order-evidence: for the top extended keywords (by score) lacking it,
    pull keyword_search_results and record the median monthly sales of the top
    products — an evidence that the keyword actually drives orders. Up to 8
    extra Sorftime calls."""
    kw = keyword.strip()
    source = data_source(source_value)
    kid = store.kw_id(kw, marketplace, source)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT data FROM home_keyword_extends WHERE id=? AND data_source=?", (kid, source),
        ).fetchone()
    if not row:
        raise ServiceError(400, "先拉取拓展词")
    try:
        items: List[dict] = json.loads(row["data"])
    except Exception:
        items = []

    targets = [i for i in sorted(items, key=lambda x: x.get("score", 0), reverse=True)
               if i.get("evidence_sales") is None][:8]

    provider = custom(source)
    if provider:
        for it in targets:
            evidence = await provider.home_keyword_purchase_evidence(
                str(it.get("keyword") or ""), marketplace,
            )
            if evidence is not None:
                it["evidence_sales"] = round(evidence)
    elif source == "sellersprite":
        for it in targets:
            evidence = await sellersprite_service.home_keyword_purchase_evidence(
                str(it.get("keyword") or ""), marketplace,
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
                        {"keyword": it["keyword"], "keyword_support_site": marketplace}, 1,
                    )
                    if not err:
                        sales = sorted(
                            [s for s in (
                                _kx_num(_kx_pick(p, "本产品月销量", "monthly_sales_volume"))
                                for p in rows(sr)
                            ) if s is not None],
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
    with store.connect() as conn:
        conn.execute("UPDATE home_keyword_extends SET data=?, ts=? WHERE id=?",
                     (json.dumps(items, ensure_ascii=False), now, kid))
    return {
        "keyword": kw, "marketplace": marketplace, "data_source": source,
        "error": None, "items": items, "ts": now,
    }
