"""AI 用量汇总：实时扫描（token_usage）+ 归档回填（token_archive）合成监控页那份报表。

原来 ``summary`` 写在 token_usage 里，它要读归档、归档又要调 token_usage 的扫描器，
两个模块绕成一个循环（2026-12-08 解耦整改，见 ADR-0062）。现在依赖是单向的：
token_report → token_usage / token_archive，token_archive → token_usage。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime as _datetime

from app.services import token_archive
from app.services import token_usage as usage

logger = logging.getLogger("ivyea.services.token_report")


def summary() -> dict:
    """Token usage stats from ALL sources on this server."""
    now = time.time()
    today_key = _datetime.fromtimestamp(now, tz=usage._LOCAL_TZ).strftime("%Y-%m-%d")
    daily_map: dict = {}
    weekly_map: dict = {}
    monthly_map: dict = {}
    model_map: dict = {}
    agent_map: dict = {}
    today_agent_map: dict = {}
    coverage: list = []
    # Running grand totals across ALL ingested rows (full window, every source).
    totals = {"sessions": 0, "input_tokens": 0, "output_tokens": 0,
              "cache_read_tokens": 0, "cache_write_tokens": 0,
              "total_tokens": 0, "cost_usd": 0.0}

    def _bump(m: dict, key: str, inp: int, out: int, cost: float, source: str | None = None,
              credits: float = 0.0, cache_read: int = 0, cache_write: int = 0, sessions: int = 1):
        if key not in m:
            m[key] = {
                "sessions": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "credits": 0.0,
                "sources": set(),
            }
        m[key]["sessions"] += sessions
        m[key]["input_tokens"] += inp
        m[key]["output_tokens"] += out
        m[key]["cache_read_tokens"] += cache_read
        m[key]["cache_write_tokens"] += cache_write
        m[key]["total_tokens"] += inp + out + cache_read + cache_write
        m[key]["cost_usd"] = round(m[key]["cost_usd"] + cost, 4)
        m[key]["credits"] = round(m[key]["credits"] + credits, 6)
        if source:
            m[key]["sources"].add(source)

    def _add(ts: float, model: str, inp: int, out: int, agent: str, source: str, credits: float = 0.0, cache_read: int = 0, cache_write: int = 0, sessions: int = 1):
        dt = _datetime.fromtimestamp(ts, tz=usage._LOCAL_TZ)
        day = dt.strftime("%Y-%m-%d")
        week = dt.strftime("%Y-W%W")
        month = dt.strftime("%Y-%m")
        # **缓存也是 token。** 少算它就没法跨工具比：Claude Code 每次请求的裸
        # input_tokens 只有几个 token，整段上下文都记在 cache_read 里；而 Codex 上报的
        # input_tokens 本身就含 cached_input_tokens（实测 96.5% 是缓存）。只算 in+out
        # 等于把 Claude 的量抹成 0、把 Codex 的照单全收 —— 排行榜会整个反过来。
        total = inp + out + cache_read + cache_write
        cost = usage._estimate_cost(model, inp, out, cache_read, cache_write)
        for key, m in [(day, daily_map), (week, weekly_map), (month, monthly_map)]:
            if key not in m:
                m[key] = {"sessions": 0, "input_tokens": 0, "output_tokens": 0,
                          "cache_read_tokens": 0, "cache_write_tokens": 0,
                          "total_tokens": 0, "cost_usd": 0.0}
            m[key]["sessions"] += sessions
            m[key]["input_tokens"] += inp
            m[key]["output_tokens"] += out
            m[key]["cache_read_tokens"] += cache_read
            m[key]["cache_write_tokens"] += cache_write
            m[key]["total_tokens"] += total
            m[key]["cost_usd"] = round(m[key]["cost_usd"] + cost, 4)
        _bump(agent_map, agent, inp, out, cost, source, credits, cache_read, cache_write, sessions)
        if day == today_key:
            _bump(today_agent_map, agent, inp, out, cost, source, credits, cache_read, cache_write, sessions)
        # Model breakdown — same full window as agents (口径统一).
        if model:
            if model not in model_map:
                model_map[model] = {"sessions": 0, "total_tokens": 0, "cost_usd": 0.0}
            model_map[model]["sessions"] += sessions
            model_map[model]["total_tokens"] += total
            model_map[model]["cost_usd"] = round(model_map[model]["cost_usd"] + cost, 4)
        # Grand totals.
        totals["sessions"] += sessions
        totals["input_tokens"] += inp
        totals["output_tokens"] += out
        totals["cache_read_tokens"] += cache_read
        totals["cache_write_tokens"] += cache_write
        totals["total_tokens"] += total
        totals["cost_usd"] = round(totals["cost_usd"] + cost, 4)

    # Full lookback window — 2 years covers all current data with headroom.
    since = now - 730 * 86400

    # --- Live scan: every registered source (single source of truth) ---
    live_records, coverage = usage.iter_all_records(since)
    seen_live_day_source = set()  # (day, source) present in live data
    for r in live_records:
        day = _datetime.fromtimestamp(r["ts"], tz=usage._LOCAL_TZ).strftime("%Y-%m-%d")
        seen_live_day_source.add((day, r["source"]))
        _add(r["ts"], r["model"], r["input"], r["output"], r["agent"], r["source"],
             r["credits"], r["cache_read"], r["cache_write"])

    # --- Archive backfill: replay archived rows for (day, source) pairs the
    # live scan did NOT cover, so history survives even after a tool is deleted.
    try:
        backfill_sources: dict = {}
        for ar in token_archive.load_records(since):
            if (ar["day"], ar["source"]) in seen_live_day_source:
                continue  # live data wins for days still readable
            # 归档行的用量是整组的总量，仅会话计数需要按原始条数累计。
            count = ar.get("sessions", 1)
            credits = ar.get("credits", 0.0)
            _add(ar["ts"], ar["model"], ar["input"], ar["output"], ar["agent"],
                 ar["source"], credits, ar.get("cache_read", 0), ar.get("cache_write", 0), count)
            agg = backfill_sources.setdefault(ar["source"], {"sessions": 0, "total_tokens": 0, "credits": 0.0})
            agg["sessions"] += count
            agg["total_tokens"] += ar["input"] + ar["output"] + ar.get("cache_read", 0) + ar.get("cache_write", 0)
            agg["credits"] = round(agg["credits"] + credits, 6)
        for src, data in sorted(backfill_sources.items()):
            coverage.append({"source": f"{src} (归档)", "path": "token_archive.sqlite3",
                             "status": "from-archive", **data})
    except Exception:
        logger.debug("backfill_sources: dict = {} 失败（旁路，已忽略）", exc_info=True)

    # Format output
    def _to_list(m, key_name):
        return sorted([{key_name: k, **v} for k, v in m.items()], key=lambda x: x[key_name], reverse=True)

    def _agent_list(m: dict):
        rows = []
        for k, v in m.items():
            row = {kk: vv for kk, vv in v.items() if kk != "sources"}
            row["agent"] = k
            row["sources"] = sorted(v.get("sources") or [])
            rows.append(row)
        return sorted(rows, key=lambda x: x["total_tokens"], reverse=True)

    # 前端日历热力图要画满 26 周（182 天），截到 90 条就有一半格子是空的。
    daily = _to_list(daily_map, "day")[:400]
    weekly = _to_list(weekly_map, "week")[:26]
    monthly = _to_list(monthly_map, "month")[:12]
    models = sorted(
        [{"model": k, **v} for k, v in model_map.items()],
        key=lambda x: x["total_tokens"], reverse=True
    )[:30]

    return {
        "totals": totals,
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "models": models,
        "agents": _agent_list(agent_map),
        "today_agents": _agent_list(today_agent_map),
        "coverage": coverage,
        "timezone": "Asia/Shanghai",
    }
